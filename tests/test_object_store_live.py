"""The self-hosted object store, end to end (ADR-076, private since ADR-083).

Runs ``shared.storage`` — the bootstrap and every operation in
``operations.py`` — against a REAL S3-compatible server, the way the services
use it, plus what the services never call but the security of a private
dataset rests on: an anonymous GET of an object's URL is refused, and a
bucket an older release left anonymously readable is made private again at
the next start. CI points this at a ``versity/versitygw`` service container
(tests.yml, job ``object-store``); locally, start the dev stack's store and
export the endpoint:

    docker compose --profile local-storage -f docker-compose.yaml up -d object-store
    TEST_S3_ENDPOINT=localhost:9000 pytest tests/test_object_store_live.py

Skipped without ``TEST_S3_ENDPOINT``.
"""

import io
import os
import sys
import urllib.error
import urllib.request
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

ENDPOINT = os.getenv("TEST_S3_ENDPOINT")
pytestmark = pytest.mark.skipif(not ENDPOINT, reason="TEST_S3_ENDPOINT not set (needs a live S3-compatible store)")

pytest.importorskip("minio")


@pytest.fixture(scope="module")
def ops():
    os.environ["OBJECT_STORAGE_TYPE"] = "minio"
    os.environ["STORAGE_HOST"] = ENDPOINT
    os.environ["STORAGE_USER"] = os.getenv("TEST_S3_ACCESS_KEY", "minioadmin")
    os.environ["STORAGE_PASSWORD"] = os.getenv("TEST_S3_SECRET_KEY", "minioadmin")
    os.environ["STORAGE_SSL_MODE"] = "false"
    os.environ["STORAGE_NAME"] = f"live-test-{uuid.uuid4().hex[:8]}"
    os.environ.pop("LATENTLAB_OBJECT_STORE_WAIT", None)

    import shared.storage.connector as connector
    connector._connector_instance = None  # a fresh client for this endpoint
    from shared.storage import bootstrap, operations

    assert bootstrap.ensure_bucket(wait_seconds=60), "bootstrap could not prepare the bucket"
    yield operations
    client = connector.get_connector().get_storage_client()
    bucket = os.environ["STORAGE_NAME"]
    for obj in client.list_objects(bucket, recursive=True):
        client.remove_object(bucket, obj.object_name)
    client.remove_bucket(bucket)


def test_bootstrap_is_idempotent(ops):
    from shared.storage import bootstrap
    assert bootstrap.ensure_bucket() is True
    assert bootstrap.ensure_bucket() is True


def test_csv_round_trip_and_listing(ops):
    assert ops.upload_csv("title,text\nA,hello\n", "data/demo/converted_data.csv")
    assert ops.file_exists("data/demo/converted_data.csv")
    assert not ops.file_exists("data/demo/missing.csv")
    assert ops.get_file("data/demo/converted_data.csv") == b"title,text\nA,hello\n"
    assert ops.list_files_in_folder("data/demo/") == ["data/demo/converted_data.csv"]
    assert ops.list_files_in_folder("data/nothing-here/") == []


def test_binary_file_with_content_type_and_metadata(ops):
    png = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4
    assert ops.upload_file(png, "thumbnails/demo/1.png", "image/png")
    meta = ops.get_file_metadata_only("thumbnails/demo/1.png")
    assert meta["size"] == len(png)
    got = ops.get_file_with_metadata("thumbnails/demo/1.png")
    assert got["content"] == png
    assert got["type"] == "image/png"


def test_pickle_round_trip(ops):
    assert ops.upload_pickle({"reducer": [1.0, 2.0, 3.0]}, "reducers/reducer_1.pkl")
    import pickle
    assert pickle.loads(ops.get_file("reducers/reducer_1.pkl")) == {"reducer": [1.0, 2.0, 3.0]}


def test_large_object(ops):
    blob = os.urandom(6 * 1024 * 1024)  # past the SDK's 5 MiB part size
    assert ops.upload_file(blob, "data/demo/raw/big.bin", "application/octet-stream")
    assert ops.get_file("data/demo/raw/big.bin") == blob


def test_non_ascii_and_spaced_keys(ops):
    for key in ("data/demo/content/a b.txt", "data/demo/content/ü – é.txt", "data/demo/content/x%20y.txt"):
        assert ops.upload_file(b"1", key, "text/plain"), key
        assert ops.get_file(key) == b"1", key


def _object_url(key):
    """The plain URL of an object — what a browser would have been handed
    before ADR-083 — on the store under test."""
    return f"http://{ENDPOINT}/{os.environ['STORAGE_NAME']}/{key}"


def _anonymous_status(url, method="GET", data=None):
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_nothing_in_the_bucket_is_readable_listable_or_writable_anonymously(ops):
    # the dataset CSV, a tile and an atlas: every key a private dataset owns
    assert ops.upload_file(b"\x89PNG\r\n\x1a\nfake", "thumbnails/demo/atlas_0.png", "image/png")
    for key in ("data/demo/converted_data.csv", "thumbnails/demo/1.png", "thumbnails/demo/atlas_0.png"):
        assert ops.file_exists(key), key                       # the services read it with credentials …
        assert _anonymous_status(_object_url(key)) == 403, key  # … a browser cannot
    bucket_url = _object_url("")
    assert _anonymous_status(bucket_url) == 403                                      # no listing
    assert _anonymous_status(_object_url("data/demo/intruder.txt"), "PUT", b"x") == 403  # no writes


def test_bootstrap_makes_a_bucket_left_anonymously_readable_private_again(ops):
    """A deployment upgraded from a release before ADR-083 carries the
    anonymous-read policy that release applied; the first start removes it."""
    import json

    import shared.storage.connector as connector
    from shared.storage import bootstrap

    client = connector.get_connector().get_storage_client()
    bucket = os.environ["STORAGE_NAME"]
    client.set_bucket_policy(bucket, json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow", "Principal": "*", "Action": ["s3:GetObject"],
            "Resource": [f"arn:aws:s3:::{bucket}/*"],
        }],
    }))
    url = _object_url("data/demo/converted_data.csv")
    assert _anonymous_status(url) == 200  # the old state, reproduced
    assert bootstrap.ensure_bucket() is True
    assert _anonymous_status(url) == 403
    assert bootstrap.ensure_bucket() is True  # and it stays that way
    assert _anonymous_status(url) == 403
    assert ops.get_file("data/demo/converted_data.csv") == b"title,text\nA,hello\n"  # credentials still read


def test_delete(ops):
    assert ops.upload_file(b"gone", "thumbnails/demo/2.png", "image/png")
    assert ops.delete_file("thumbnails/demo/2.png")
    assert not ops.file_exists("thumbnails/demo/2.png")
    assert "thumbnails/demo/2.png" not in ops.list_files_in_folder("thumbnails/demo/")


def test_get_file_of_a_missing_key_is_none_not_an_exception(ops):
    assert ops.get_file("data/demo/does-not-exist") is None
