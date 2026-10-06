"""shared/storage/bootstrap.py — the bucket + public-read policy every
self-hosted service applies at start-up (ADR-076).

Pure-logic tests against a fake client; the same module runs for real in
``tests/test_object_store_live.py`` when ``TEST_S3_ENDPOINT`` is set.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shared.storage import bootstrap  # noqa: E402


class _FakeClient:
    def __init__(self, existing=(), fail_times=0):
        self.buckets = set(existing)
        self.policies = {}
        self.fail_times = fail_times
        self.calls = []

    def _maybe_fail(self):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("store still starting")

    def bucket_exists(self, name):
        self._maybe_fail()
        self.calls.append(("exists", name))
        return name in self.buckets

    def make_bucket(self, name):
        self.calls.append(("make", name))
        self.buckets.add(name)

    def set_bucket_policy(self, name, policy):
        self.calls.append(("policy", name))
        self.policies[name] = json.loads(policy)


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setenv("OBJECT_STORAGE_TYPE", "minio")
    monkeypatch.setenv("STORAGE_NAME", "unit-bucket")
    monkeypatch.setenv("STORAGE_HOST", "localhost:59999")
    monkeypatch.delenv(bootstrap.WAIT_ENV, raising=False)

    class _Connector:
        def __init__(self, client):
            self.client = client

        def get_storage_client(self):
            return self.client

    def use(client):
        monkeypatch.setattr(bootstrap, "get_connector", lambda: _Connector(client))
        return client

    return use


def test_policy_grants_anonymous_get_object_only():
    policy = bootstrap.public_read_policy("b")
    assert policy["Version"] == "2012-10-17"
    (stmt,) = policy["Statement"]
    assert stmt["Effect"] == "Allow"
    assert stmt["Principal"] == "*"
    assert stmt["Action"] == ["s3:GetObject"]          # no ListBucket, no writes
    assert stmt["Resource"] == ["arn:aws:s3:::b/*"]    # objects, not the bucket itself


def test_creates_missing_bucket_and_sets_policy(store):
    client = store(_FakeClient())
    assert bootstrap.ensure_bucket() is True
    assert client.calls == [("exists", "unit-bucket"), ("make", "unit-bucket"), ("policy", "unit-bucket")]
    assert client.policies["unit-bucket"] == bootstrap.public_read_policy("unit-bucket")


def test_is_idempotent_on_an_existing_bucket(store):
    client = store(_FakeClient(existing={"unit-bucket"}))
    assert bootstrap.ensure_bucket() is True
    assert ("make", "unit-bucket") not in client.calls
    assert client.policies["unit-bucket"]["Statement"][0]["Principal"] == "*"


def test_gcp_is_a_no_op(store, monkeypatch):
    client = store(_FakeClient())
    monkeypatch.setenv("OBJECT_STORAGE_TYPE", "gcp")
    assert bootstrap.ensure_bucket() is True
    assert client.calls == []


def test_s3_is_a_synonym_for_the_minio_path(store, monkeypatch):
    client = store(_FakeClient())
    monkeypatch.setenv("OBJECT_STORAGE_TYPE", "s3")
    assert bootstrap.is_self_hosted()
    assert bootstrap.ensure_bucket() is True
    assert ("policy", "unit-bucket") in client.calls


def test_without_a_wait_a_failure_is_logged_not_raised(store):
    store(_FakeClient(fail_times=5))
    assert bootstrap.ensure_bucket() is False


def test_with_a_wait_it_retries_until_the_store_answers(store, monkeypatch):
    client = store(_FakeClient(fail_times=2))
    monkeypatch.setattr(bootstrap.time, "sleep", lambda s: None)
    assert bootstrap.ensure_bucket(wait_seconds=30) is True
    assert ("policy", "unit-bucket") in client.calls


def test_with_a_wait_a_store_that_never_answers_raises(store, monkeypatch):
    store(_FakeClient(fail_times=10_000))
    monkeypatch.setattr(bootstrap.time, "sleep", lambda s: None)
    clock = iter(range(0, 100_000))
    monkeypatch.setattr(bootstrap.time, "monotonic", lambda: float(next(clock)))
    with pytest.raises(RuntimeError, match="not ready after 3s"):
        bootstrap.ensure_bucket(wait_seconds=3)


def test_wait_comes_from_the_environment(store, monkeypatch):
    client = store(_FakeClient(fail_times=1))
    monkeypatch.setenv(bootstrap.WAIT_ENV, "5")
    monkeypatch.setattr(bootstrap.time, "sleep", lambda s: None)
    assert bootstrap.ensure_bucket() is True
    assert client.buckets == {"unit-bucket"}


def test_cli_reports_nothing_to_do_on_gcp(monkeypatch, capsys):
    monkeypatch.setenv("OBJECT_STORAGE_TYPE", "gcp")
    assert bootstrap.main([]) == 0
    assert "nothing to do" in capsys.readouterr().out
