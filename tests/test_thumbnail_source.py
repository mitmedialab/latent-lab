"""thumbnail._thumbnail_source: prefer the local work-tree file
(`_thumb_path`) over a public `link`, and fall back to `link` for
cloud / CSV / local-folder items (no `_thumb_path`) so their behavior
is unchanged.

thumbnail.py pulls in pdf2image / PIL / pypandoc / shared.* at import
time, none of which are in the unit-test image, so we stub them before
loading the module (``shared.live_sources``, which the renderer's local-file
containment check needs, is the real module — it is stdlib-only).
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_thumbnail(monkeypatch):
    def stub(name, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        monkeypatch.setitem(sys.modules, name, m)
        return m

    stub("pdf2image", convert_from_path=lambda *a, **k: [])
    # `Image.Image` is used in def annotations evaluated at import, so the
    # stubbed Image needs an `.Image` attribute.
    stub(
        "PIL",
        Image=types.SimpleNamespace(Image=object, new=lambda *a, **k: None, open=lambda *a, **k: None),
        ImageDraw=types.SimpleNamespace(),
        ImageFont=types.SimpleNamespace(),
    )
    stub("pypandoc", convert_text=lambda *a, **k: "")
    stub("sqlalchemy", select=lambda *a, **k: None, update=lambda *a, **k: None)

    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)
    stub("shared")
    ls_spec = importlib.util.spec_from_file_location(
        "shared.live_sources", os.path.join(REPO_ROOT, "shared", "live_sources.py")
    )
    ls_mod = importlib.util.module_from_spec(ls_spec)
    monkeypatch.setitem(sys.modules, "shared.live_sources", ls_mod)
    ls_spec.loader.exec_module(ls_mod)
    # Remote fetches must never run in these tests.
    stub(
        "shared.safe_http",
        safe_get=lambda *a, **k: (_ for _ in ()).throw(AssertionError("safe_get must not run")),
        SafeHttpError=AssertionError,
        ResponseTooLarge=AssertionError,
        UnsafeUrl=AssertionError,
    )
    stub("shared.utils")
    stub("shared.utils.logging", get_logger=lambda: logging.getLogger("t"))
    stub("shared.database", get_database=lambda: None, Object=object, Dataset=object)
    stub("shared.storage")
    stub(
        "shared.storage.operations",
        upload_file=lambda *a, **k: None,
        get_file=lambda *a, **k: None,
        delete_file=lambda *a, **k: None,
        list_files_in_folder=lambda *a, **k: [],
    )

    spec = importlib.util.spec_from_file_location(
        "thumbnail",
        os.path.join(REPO_ROOT, "processing_server", "utils", "thumbnail.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "thumbnail", mod)
    spec.loader.exec_module(mod)
    return mod


def test_prefers_local_thumb_path(monkeypatch):
    t = _load_thumbnail(monkeypatch)
    item = {
        "link": "https://drive.google.com/file/d/abc/view",
        "_thumb_path": "file:///var/lib/latentlab/repos/635/abc/paper.pdf",
    }
    assert t._thumbnail_source(item) == "file:///var/lib/latentlab/repos/635/abc/paper.pdf"


def test_falls_back_to_link_without_thumb_path(monkeypatch):
    t = _load_thumbnail(monkeypatch)
    # Cloud / CSV item: only a link, no _thumb_path → unchanged behavior.
    cloud = {"link": "https://storage.googleapis.com/bucket/x.pdf"}
    assert t._thumbnail_source(cloud) == "https://storage.googleapis.com/bucket/x.pdf"
    # Local folder: file:// link, no _thumb_path.
    local = {"link": "file:///app/datasets/f/x.pdf"}
    assert t._thumbnail_source(local) == "file:///app/datasets/f/x.pdf"


def test_none_thumb_path_falls_back(monkeypatch):
    t = _load_thumbnail(monkeypatch)
    item = {"link": "file:///app/datasets/f/x.pdf", "_thumb_path": None}
    assert t._thumbnail_source(item) == "file:///app/datasets/f/x.pdf"


def test_no_source_returns_falsy(monkeypatch):
    t = _load_thumbnail(monkeypatch)
    assert not t._thumbnail_source({})
    assert not t._thumbnail_source({"link": None, "_thumb_path": None})


class _FakeImg:
    """Minimal stand-in for a PIL image returned by Image.open."""

    def __init__(self):
        self.thumbed = False

    def thumbnail(self, size):
        self.thumbed = True


def test_storage_key_reads_via_authenticated_client(monkeypatch):
    """When a storage_key is given and the object exists, render from the
    authenticated storage client — never the unauthenticated requests.get."""
    t = _load_thumbnail(monkeypatch)
    calls = {}

    def fake_get_file(key):
        calls["get_file"] = key
        return b"\x89PNG\r\n\x1a\n"  # bytes are irrelevant; Image.open is stubbed

    fake = _FakeImg()

    def fake_open(path):
        calls["open"] = path
        return fake

    t.get_file = fake_get_file
    t.Image.open = fake_open

    result = t.generate_individual_thumbnail_in_memory(
        file_path=None,
        object_id=1,
        dataset_slug="s",
        file_type="image/png",
        storage_key="data/s/content/x.png",
    )

    assert result is fake
    assert calls["get_file"] == "data/s/content/x.png"
    # Rendered from a materialized temp file carrying the storage_key suffix.
    assert calls.get("open", "").endswith(".png")


def test_storage_miss_falls_back_to_file_path(monkeypatch, tmp_path):
    """If the object is not in storage (get_file → None), fall back to the
    existing file_path rendering — preserving live-folder / local behavior."""
    t = _load_thumbnail(monkeypatch)
    real = tmp_path / "local.png"
    real.write_bytes(b"data")
    calls = {}

    def fake_get_file(key):
        calls["get_file"] = key
        return None

    fake = _FakeImg()

    def fake_open(path):
        calls["open"] = path
        return fake

    t.get_file = fake_get_file
    t.Image.open = fake_open

    result = t.generate_individual_thumbnail_in_memory(
        file_path=f"file://{real}",
        object_id=2,
        dataset_slug="s",
        file_type="image/png",
        storage_key="data/s/content/missing.png",
        local_roots=[str(tmp_path)],  # the file is inside the dataset's roots
    )

    assert result is fake
    assert calls["get_file"] == "data/s/content/missing.png"  # storage was attempted
    assert calls["open"] == os.path.realpath(str(real))        # then fell back to file_path
