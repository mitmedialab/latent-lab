"""upload_csv marks GCS objects uncacheable.

Dataset CSVs are rewritten in place and read straight back (Mirror
enrichment, append, reprocess). On a publicly readable bucket a read right
after an overwrite returned the previous version for at least 5 s — Cloud
Storage caches objects that carry no
Cache-Control. Uploading with ``no-store`` keeps them out of the cache.
"""
import pytest

ops = pytest.importorskip("shared.storage.operations")


class _Blob:
    def __init__(self, name):
        self.name = name
        self.cache_control = None
        self.uploads = []

    def upload_from_string(self, data, content_type):
        # Capture the metadata as it is at upload time — that is what GCS stores.
        self.uploads.append((data, content_type, self.cache_control))


class _Bucket:
    def __init__(self):
        self.blobs = {}

    def blob(self, name):
        return self.blobs.setdefault(name, _Blob(name))


class _Client:
    def __init__(self):
        self.bucket_obj = _Bucket()

    def bucket(self, name):
        return self.bucket_obj


def test_gcs_csv_uploads_are_no_store(monkeypatch):
    client = _Client()
    monkeypatch.setattr(ops, "get_storage_type", lambda: "gcp")
    monkeypatch.setattr(ops, "get_storage_client", lambda: client)
    monkeypatch.setattr(ops, "get_bucket_name", lambda: "bucket")

    assert ops.upload_csv("title,text\na,b\n", "data/slug/converted_data.csv") is True
    blob = client.bucket_obj.blobs["data/slug/converted_data.csv"]
    assert blob.uploads == [("title,text\na,b\n", "text/csv", "no-store")]


def test_minio_csv_uploads_are_unchanged(monkeypatch):
    puts = []

    class _Minio:
        def put_object(self, bucket, name, stream, length, content_type):
            puts.append((bucket, name, stream.read(), length, content_type))

    monkeypatch.setattr(ops, "get_storage_type", lambda: "minio")
    monkeypatch.setattr(ops, "get_storage_client", lambda: _Minio())
    monkeypatch.setattr(ops, "get_bucket_name", lambda: "bucket")

    assert ops.upload_csv("a\n1\n", "data/slug/converted_data.csv") is True
    assert puts == [("bucket", "data/slug/converted_data.csv", b"a\n1\n", 4, "text/csv")]
