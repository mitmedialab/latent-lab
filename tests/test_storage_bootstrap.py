"""shared/storage/bootstrap.py — the bucket every self-hosted service prepares
at start-up (ADR-076), private since ADR-083: a fresh bucket gets no policy,
and a bucket an older release left anonymously readable has that policy
removed.

Pure-logic tests against a fake client; the same module runs for real in
``tests/test_object_store_live.py`` when ``TEST_S3_ENDPOINT`` is set.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shared.storage import bootstrap  # noqa: E402


class _NoPolicy(Exception):
    """What the MinIO SDK raises for a bucket without a policy."""

    code = "NoSuchBucketPolicy"


def anonymous_read_policy(bucket):
    """The policy releases before ADR-083 applied."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": "*",
                "Action": ["s3:GetObject"],
                "Resource": [f"arn:aws:s3:::{bucket}/*"],
            }
        ],
    }


class _FakeClient:
    def __init__(self, existing=(), fail_times=0, policies=None):
        self.buckets = set(existing)
        self.policies = dict(policies or {})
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

    def get_bucket_policy(self, name):
        self.calls.append(("get_policy", name))
        if name not in self.policies:
            raise _NoPolicy("no policy")
        return json.dumps(self.policies[name])

    def set_bucket_policy(self, name, policy):
        self.calls.append(("set_policy", name))
        self.policies[name] = json.loads(policy)

    def delete_bucket_policy(self, name):
        self.calls.append(("delete_policy", name))
        self.policies.pop(name, None)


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


def test_a_wildcard_principal_is_recognised_in_every_spelling():
    for principal in ("*", {"AWS": "*"}, {"AWS": ["*"]}, ["*"]):
        policy = {"Statement": [{"Effect": "Allow", "Principal": principal, "Action": "s3:GetObject"}]}
        assert bootstrap.grants_anonymous_access(policy), principal
    for policy in (
        {"Statement": [{"Effect": "Deny", "Principal": "*", "Action": "s3:*"}]},          # a deny is not a grant
        {"Statement": [{"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::1:user/x"}, "Action": "s3:GetObject"}]},
        {"Statement": []},
        {},
        None,
        "not a policy",
    ):
        assert not bootstrap.grants_anonymous_access(policy), policy
    # a single statement object (not a list) is read too
    assert bootstrap.grants_anonymous_access({"Statement": {"Effect": "allow", "Principal": "*"}})


def test_creates_a_missing_bucket_with_no_policy(store):
    client = store(_FakeClient())
    assert bootstrap.ensure_bucket() is True
    assert client.calls == [
        ("exists", "unit-bucket"), ("make", "unit-bucket"), ("get_policy", "unit-bucket"),
    ]
    assert client.policies == {}  # private: nothing granted to anyone


def test_removes_the_anonymous_read_policy_of_an_older_release(store):
    client = store(_FakeClient(existing={"unit-bucket"}, policies={"unit-bucket": anonymous_read_policy("unit-bucket")}))
    assert bootstrap.ensure_bucket() is True
    assert ("delete_policy", "unit-bucket") in client.calls
    assert "unit-bucket" not in client.policies


def test_is_idempotent_on_a_private_bucket(store):
    client = store(_FakeClient(existing={"unit-bucket"}))
    assert bootstrap.ensure_bucket() is True
    assert bootstrap.ensure_bucket() is True
    assert ("make", "unit-bucket") not in client.calls
    assert ("delete_policy", "unit-bucket") not in client.calls
    assert ("set_policy", "unit-bucket") not in client.calls


def test_an_operators_own_policy_without_anonymous_grants_is_left_alone(store):
    own = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"AWS": "arn:aws:iam::123456789012:user/backup"},
            "Action": ["s3:GetObject", "s3:ListBucket"],
            "Resource": ["arn:aws:s3:::unit-bucket", "arn:aws:s3:::unit-bucket/*"],
        }],
    }
    client = store(_FakeClient(existing={"unit-bucket"}, policies={"unit-bucket": own}))
    assert bootstrap.ensure_bucket() is True
    assert client.policies["unit-bucket"] == own
    assert ("delete_policy", "unit-bucket") not in client.calls


def test_a_policy_mixing_a_named_principal_and_anyone_is_removed(store):
    mixed = {
        "Statement": [
            {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::1:user/x"}, "Action": "s3:GetObject"},
            {"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "s3:GetObject"},
        ]
    }
    client = store(_FakeClient(existing={"unit-bucket"}, policies={"unit-bucket": mixed}))
    assert bootstrap.ensure_bucket() is True
    assert "unit-bucket" not in client.policies


def test_a_policy_read_error_other_than_no_policy_is_a_failed_attempt(store):
    class _Broken(_FakeClient):
        def get_bucket_policy(self, name):
            raise RuntimeError("access denied")

    store(_Broken(existing={"unit-bucket"}))
    assert bootstrap.ensure_bucket() is False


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
    assert ("make", "unit-bucket") in client.calls


def test_without_a_wait_a_failure_is_logged_not_raised(store):
    store(_FakeClient(fail_times=5))
    assert bootstrap.ensure_bucket() is False


def test_with_a_wait_it_retries_until_the_store_answers(store, monkeypatch):
    client = store(_FakeClient(fail_times=2))
    monkeypatch.setattr(bootstrap.time, "sleep", lambda s: None)
    assert bootstrap.ensure_bucket(wait_seconds=30) is True
    assert ("make", "unit-bucket") in client.calls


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
