"""Tests for ``processing_server.utils.file_io``.

Backs the streaming behaviour described in ADR-050: file bytes for folder
uploads are read on demand (path or cloud_key sources) so peak memory during
``DOWNLOADING_DATA`` is bounded by the active parser batch instead of the full
dataset. The helpers under test are intentionally dependency-light so this
test module imports cleanly without PyMuPDF / google-cloud-storage / minio.

Covered:

- :func:`_read_path_bytes` — happy path, missing file, oversized file, the
  ``max_bytes=0`` "disabled" sentinel.
- :func:`_fetch_cloud_bytes` — happy path and oversized guard, with the
  storage SDK monkey-patched into ``sys.modules`` so we never touch real
  cloud infrastructure.
- :func:`_resolve_to_bytes` — every recognised source shape (bytes, path,
  ``("cloud", key)`` tuple, ``None``).
- :func:`_get_item_bytes` — precedence order (path > cloud_key > content).
"""

from __future__ import annotations

import sys
import types

import pytest

from processing_server.utils.file_io import (
    MAX_FILE_BYTES_FOR_PROCESSING,
    _fetch_cloud_bytes,
    _get_item_bytes,
    _read_path_bytes,
    _resolve_to_bytes,
    get_file_bytes_from_blob,
)


# ---------------------------------------------------------------------------
# _read_path_bytes
# ---------------------------------------------------------------------------


class TestReadPathBytes:
    def test_reads_existing_file(self, tmp_path):
        f = tmp_path / "x.txt"
        f.write_bytes(b"hello-disk")
        assert _read_path_bytes(str(f)) == b"hello-disk"

    def test_returns_none_for_missing_file(self, tmp_path):
        assert _read_path_bytes(str(tmp_path / "does-not-exist.txt")) is None

    def test_skips_oversized_file(self, tmp_path):
        f = tmp_path / "big.bin"
        f.write_bytes(b"x" * 100)
        assert _read_path_bytes(str(f), max_bytes=50) is None

    def test_zero_max_bytes_disables_limit(self, tmp_path):
        f = tmp_path / "any.bin"
        payload = b"x" * 1024
        f.write_bytes(payload)
        # max_bytes=0 turns the size guard off — the leak fix preserves this
        # so operators can opt out via env var.
        assert _read_path_bytes(str(f), max_bytes=0) == payload

    def test_default_max_bytes_is_generous(self):
        # Sanity check that we don't ship an absurdly small default.
        assert MAX_FILE_BYTES_FOR_PROCESSING >= 64 * 1024 * 1024


# ---------------------------------------------------------------------------
# _fetch_cloud_bytes
# ---------------------------------------------------------------------------


def _install_fake_storage_ops(monkeypatch, get_file_impl):
    """Inject a stub ``shared.storage.operations`` into ``sys.modules``.

    ``_fetch_cloud_bytes`` defers the import so we can replace the module
    before it's needed without dragging in the real MinIO/GCS SDKs.
    """
    fake = types.ModuleType("shared.storage.operations")
    fake.get_file = get_file_impl
    monkeypatch.setitem(sys.modules, "shared.storage.operations", fake)


class TestFetchCloudBytes:
    def test_returns_bytes_on_success(self, monkeypatch):
        _install_fake_storage_ops(monkeypatch, lambda key: b"cloud-payload")
        assert _fetch_cloud_bytes("some/key") == b"cloud-payload"

    def test_returns_none_when_get_file_returns_none(self, monkeypatch):
        _install_fake_storage_ops(monkeypatch, lambda key: None)
        assert _fetch_cloud_bytes("missing") is None

    def test_size_guard_skips_oversized_object(self, monkeypatch):
        _install_fake_storage_ops(monkeypatch, lambda key: b"x" * 1024)
        assert _fetch_cloud_bytes("big", max_bytes=10) is None

    def test_zero_max_bytes_disables_size_guard(self, monkeypatch):
        payload = b"x" * 1024
        _install_fake_storage_ops(monkeypatch, lambda key: payload)
        assert _fetch_cloud_bytes("big", max_bytes=0) == payload

    def test_swallows_exceptions_and_returns_none(self, monkeypatch):
        def raise_(_):
            raise RuntimeError("network boom")

        _install_fake_storage_ops(monkeypatch, raise_)
        assert _fetch_cloud_bytes("k") is None


# ---------------------------------------------------------------------------
# _resolve_to_bytes
# ---------------------------------------------------------------------------


class TestResolveToBytes:
    def test_passthrough_bytes(self):
        assert _resolve_to_bytes(b"raw") == b"raw"

    def test_string_treated_as_filesystem_path(self, tmp_path):
        f = tmp_path / "file.txt"
        f.write_bytes(b"path-bytes")
        assert _resolve_to_bytes(str(f)) == b"path-bytes"

    def test_none_input_returns_none(self):
        assert _resolve_to_bytes(None) is None

    def test_cloud_tuple_dispatches_to_fetch_cloud_bytes(self, monkeypatch):
        import processing_server.utils.file_io as mod

        seen = {}

        def fake(key, max_bytes=None):
            seen["key"] = key
            return b"from-cloud"

        monkeypatch.setattr(mod, "_fetch_cloud_bytes", fake)
        assert _resolve_to_bytes(("cloud", "data/x.pdf")) == b"from-cloud"
        assert seen["key"] == "data/x.pdf"

    def test_non_cloud_tuple_falls_through_to_blob_handler(self):
        # Tuples that don't start with "cloud" should NOT dispatch to the
        # cloud fetcher — they'd hit get_file_bytes_from_blob, which warns
        # and returns None for unknown types.
        assert _resolve_to_bytes(("not-cloud", "x")) is None

    def test_file_like_blob_is_read(self):
        class FakeBlob:
            def read(self):
                return b"file-like-bytes"

        assert _resolve_to_bytes(FakeBlob()) == b"file-like-bytes"


# ---------------------------------------------------------------------------
# get_file_bytes_from_blob
# ---------------------------------------------------------------------------


class TestGetFileBytesFromBlob:
    def test_bytes_passthrough(self):
        assert get_file_bytes_from_blob(b"abc") == b"abc"

    def test_string_encoded_utf8(self):
        assert get_file_bytes_from_blob("héllo") == "héllo".encode("utf-8")

    def test_file_like_object_read(self):
        class Reader:
            def __init__(self):
                self.calls = 0

            def read(self):
                self.calls += 1
                return b"data"

        r = Reader()
        assert get_file_bytes_from_blob(r) == b"data"
        assert r.calls == 1

    def test_unknown_type_returns_none(self):
        assert get_file_bytes_from_blob(12345) is None


# ---------------------------------------------------------------------------
# _get_item_bytes
# ---------------------------------------------------------------------------


class TestGetItemBytes:
    def test_path_takes_precedence_over_cloud_and_content(self, tmp_path, monkeypatch):
        import processing_server.utils.file_io as mod

        # Cloud should never be touched when path is set.
        def boom(*_a, **_kw):
            pytest.fail("_fetch_cloud_bytes should not be called when path is set")

        monkeypatch.setattr(mod, "_fetch_cloud_bytes", boom)

        f = tmp_path / "a.txt"
        f.write_bytes(b"from-path")
        item = {
            "path": str(f),
            "cloud_key": "ignored/key",
            "content": b"ignored-content",
        }
        assert _get_item_bytes(item) == b"from-path"

    def test_cloud_key_used_when_no_path(self, monkeypatch):
        import processing_server.utils.file_io as mod
        monkeypatch.setattr(mod, "_fetch_cloud_bytes", lambda k: b"from-cloud:" + k.encode())
        item = {"cloud_key": "data/y", "content": b"ignored"}
        assert _get_item_bytes(item) == b"from-cloud:data/y"

    def test_content_fallback_when_no_path_or_cloud_key(self):
        assert _get_item_bytes({"content": b"raw"}) == b"raw"

    def test_empty_item_returns_none(self):
        assert _get_item_bytes({}) is None

    def test_empty_path_falls_through(self, monkeypatch):
        # path="" should not be treated as a valid path; fall through to
        # cloud_key / content.
        import processing_server.utils.file_io as mod
        monkeypatch.setattr(mod, "_fetch_cloud_bytes", lambda k: b"cloud-fallback")
        item = {"path": "", "cloud_key": "k"}
        assert _get_item_bytes(item) == b"cloud-fallback"
