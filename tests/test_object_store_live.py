"""The self-hosted object store, end to end (ADR-076).

Runs ``shared.storage`` — the bootstrap and every operation in
``operations.py`` — against a REAL S3-compatible server, the way the services
use it, plus the one thing the services never call but browsers rely on: an
anonymous GET of ``generate_public_url``'s link. CI points this at a
``versity/versitygw`` service container (tests.yml, job ``object-store``);
locally, start the dev stack's store and export the endpoint:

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


def _get(url):
    return urllib.request.urlopen(url, timeout=10)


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


def test_public_url_is_readable_anonymously_but_bucket_is_not(ops):
    url = ops.generate_public_url("data/demo/converted_data.csv")
    assert url.startswith("http://") and "/data/demo/converted_data.csv" in url
    assert _get(url).read() == b"title,text\nA,hello\n"
    bucket_url = url.split("/data/demo/")[0] + "/"
    with pytest.raises(urllib.error.HTTPError) as listing:
        _get(bucket_url)
    assert listing.value.code == 403
    req = urllib.request.Request(url.replace("converted_data.csv", "intruder.txt"), data=b"x", method="PUT")
    with pytest.raises(urllib.error.HTTPError) as put:
        urllib.request.urlopen(req, timeout=10)
    assert put.value.code == 403


def test_delete(ops):
    assert ops.upload_file(b"gone", "thumbnails/demo/2.png", "image/png")
    assert ops.delete_file("thumbnails/demo/2.png")
    assert not ops.file_exists("thumbnails/demo/2.png")
    assert "thumbnails/demo/2.png" not in ops.list_files_in_folder("thumbnails/demo/")


def test_get_file_of_a_missing_key_is_none_not_an_exception(ops):
    assert ops.get_file("data/demo/does-not-exist") is None
