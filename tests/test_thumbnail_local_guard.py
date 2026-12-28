"""The legacy thumbnail renderer (``processing_server/utils/thumbnail.py``)
opens a ``file://`` source only for an item of a FILE source, only inside
the dataset's own local roots, and decides the file's type from the file:

- ``_local_ref_refusal``: a CSV row's ``link`` is never read from disk; a
  ``_thumb_path`` (set by the folder / live ingest) and a live-folder
  dataset's own link may be;
- ``generate_individual_thumbnail_in_memory``: a path outside the roots
  (a traversal, a symlink to an outside file) is refused; inside, the type
  comes from the magic bytes / extension, not from the caller's ``group``;
- ``download_and_validate_image`` / the remote branch go through
  ``shared.safe_http`` and refuse what the guard refuses;
- ``shared.live_sources.dataset_local_roots`` / ``contained_local_file``:
  which datasets have roots at all, and the host ↔ container mapping.

thumbnail.py pulls in PIL / pdf2image / shared.* at import; the heavy ones
are stubbed as in test_thumbnail_source.py, ``shared.live_sources`` is the
real module.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import types

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"


class _FakeImg:
    def __init__(self, path=None):
        self.path = path
        self.size = (1, 1)

    def thumbnail(self, size):
        pass


def _load_thumbnail(monkeypatch):
    def stub(name, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        monkeypatch.setitem(sys.modules, name, m)
        return m

    opened = []

    def fake_open(path):
        opened.append(path)
        return _FakeImg(path)

    stub("pdf2image", convert_from_path=lambda *a, **k: [])
    stub(
        "PIL",
        Image=types.SimpleNamespace(Image=object, new=lambda *a, **k: _FakeImg(), open=fake_open),
        ImageDraw=types.SimpleNamespace(Draw=lambda img: types.SimpleNamespace(text=lambda *a, **k: None)),
        ImageFont=types.SimpleNamespace(load_default=lambda: None),
    )
    stub("pypandoc", convert_file=lambda *a, **k: "")
    stub("sqlalchemy", select=lambda *a, **k: None, update=lambda *a, **k: None)

    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)
    shared_pkg = stub("shared")
    shared_pkg.__path__ = [os.path.join(REPO_ROOT, "shared")]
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
    for name, rel in (
        ("shared.live_sources", os.path.join("shared", "live_sources.py")),
        ("shared.safe_http", os.path.join("shared", "safe_http.py")),
    ):
        spec = importlib.util.spec_from_file_location(name, os.path.join(REPO_ROOT, rel))
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, mod)
        spec.loader.exec_module(mod)

    spec = importlib.util.spec_from_file_location(
        "thumbnail", os.path.join(REPO_ROOT, "processing_server", "utils", "thumbnail.py")
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "thumbnail", mod)
    spec.loader.exec_module(mod)
    mod._test_opened = opened
    return mod


def _dataset(**kw):
    base = {"id": 42, "slug": "demo", "data_type": "live_folder", "source_type": None, "folder_path": None, "source_url": None}
    base.update(kw)
    return types.SimpleNamespace(**base)


# ─────────────────────────────────────────────────────────────────────
# Which items may name a local file at all
# ─────────────────────────────────────────────────────────────────────


def test_csv_rows_never_read_from_disk_even_with_a_thumb_path(monkeypatch):
    t = _load_thumbnail(monkeypatch)
    csv = _dataset(data_type="csv")
    assert t._local_ref_refusal(csv, {"link": "file:///etc/passwd"})
    assert t._local_ref_refusal(csv, {"link": "https://x", "_thumb_path": "file:///etc/passwd"})
    assert t._local_ref_refusal(_dataset(data_type="folder"), {"link": "file:///etc/passwd"})
    # The folder / live ingest's own pointer, and a live folder's own links, pass this gate
    # (the renderer then holds them inside the roots).
    assert t._local_ref_refusal(_dataset(data_type="folder"), {"link": "https://x", "_thumb_path": "file:///app/tmp/x.png"}) is None
    assert t._local_ref_refusal(_dataset(data_type="live_folder"), {"link": "file:///data/f/x.pdf"}) is None


def test_dataset_roots_exist_only_for_file_sources(monkeypatch, tmp_path):
    t = _load_thumbnail(monkeypatch)
    ls = sys.modules["shared.live_sources"]
    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "repos"))
    monkeypatch.delenv("DATASETS_PATH", raising=False)
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path / "allowed"))
    (tmp_path / "allowed" / "f").mkdir(parents=True)

    assert ls.dataset_local_roots(_dataset(data_type="csv")) == []
    assert ls.dataset_local_roots(_dataset(data_type="live_folder", source_type="push")) == []
    assert ls.dataset_local_roots(_dataset(source_type="git")) == [os.path.realpath(str(tmp_path / "repos" / "42"))]
    assert ls.dataset_local_roots(_dataset(source_type="gdrive")) == [os.path.realpath(str(tmp_path / "repos" / "42"))]
    assert ls.dataset_local_roots(_dataset(source_type="folder", source_url=str(tmp_path / "allowed" / "f"))) == [
        os.path.realpath(str(tmp_path / "allowed" / "f"))
    ]
    assert ls.dataset_local_roots(_dataset(source_type="folder", source_url=str(tmp_path / "elsewhere"))) == []
    assert ls.dataset_local_roots(_dataset(data_type="live_folder", folder_path=str(tmp_path / "watched"))) == [
        os.path.realpath(str(tmp_path / "watched"))
    ]
    # The parser's extracted-images directory is always a thumbnail root.
    roots = t._local_thumbnail_roots(_dataset(data_type="csv"))
    assert roots == [os.path.realpath("tmp/demo_extracted_images")]


def test_contained_local_file_resolves_symlinks_and_the_container_mapping(monkeypatch, tmp_path):
    _load_thumbnail(monkeypatch)
    ls = sys.modules["shared.live_sources"]
    root = tmp_path / "watched"
    root.mkdir()
    (root / "a.png").write_bytes(PNG)
    outside = tmp_path / "secret.png"
    outside.write_bytes(PNG)
    os.symlink(outside, root / "link.png")

    path, reason = ls.contained_local_file(f"file://{root / 'a.png'}", [str(root)])
    assert path == os.path.realpath(str(root / "a.png")) and reason is None
    assert ls.contained_local_file(str(root / "a.png"), [str(root)])[0] == path  # bare path too
    assert ls.contained_local_file(f"file://{root}/../secret.png", [str(root)]) == (None, "the file is outside the dataset's local roots")
    assert ls.contained_local_file(f"file://{root / 'link.png'}", [str(root)])[0] is None  # a link out of the tree
    assert ls.contained_local_file(f"file://{root / 'missing.png'}", [str(root)]) == (None, "no such file")
    assert ls.contained_local_file(f"file://{root / 'a.png'}", []) == (None, "this dataset has no local file root")
    assert ls.contained_local_file("https://x/a.png", [str(root)]) == (None, "not a local file reference")
    assert ls.contained_local_file("", [str(root)]) == (None, "empty ref")

    # A legacy live-folder link stores the HOST path; inside the container the
    # file sits under the mount. Both the roots and the ref map across.
    monkeypatch.setenv("DATASETS_PATH", "/Users/me/Desktop")
    monkeypatch.setattr(ls, "CONTAINER_DATASETS_MOUNT", str(tmp_path / "mount"))
    (tmp_path / "mount" / "folder").mkdir(parents=True)
    (tmp_path / "mount" / "folder" / "doc.png").write_bytes(PNG)
    ds = _dataset(data_type="live_folder", folder_path=str(tmp_path / "mount" / "folder"))
    roots = ls.dataset_local_roots(ds)
    assert os.path.realpath(str(tmp_path / "mount" / "folder")) in roots
    assert os.path.realpath("/Users/me/Desktop/folder") in roots
    path, reason = ls.contained_local_file("file:///Users/me/Desktop/folder/doc.png", roots)
    assert path == os.path.realpath(str(tmp_path / "mount" / "folder" / "doc.png")) and reason is None
    assert ls.contained_local_file("file:///Users/me/Desktop/other/doc.png", roots)[0] is None


# ─────────────────────────────────────────────────────────────────────
# The renderer
# ─────────────────────────────────────────────────────────────────────


def test_local_source_outside_the_roots_is_refused(monkeypatch, tmp_path, caplog):
    t = _load_thumbnail(monkeypatch)
    root = tmp_path / "tree"
    root.mkdir()
    secret = tmp_path / "secret.png"
    secret.write_bytes(PNG)
    os.symlink(secret, root / "link.png")
    with caplog.at_level(logging.WARNING, logger="t"):
        assert t.generate_individual_thumbnail_in_memory(f"file://{secret}", 1, "s", "image/png", local_roots=[str(root)]) is None
        assert t.generate_individual_thumbnail_in_memory(f"file://{root}/../secret.png", 1, "s", "image/png", local_roots=[str(root)]) is None
        assert t.generate_individual_thumbnail_in_memory(f"file://{root / 'link.png'}", 1, "s", "image/png", local_roots=[str(root)]) is None
        # No roots at all (a CSV dataset) refuses everything local.
        assert t.generate_individual_thumbnail_in_memory(f"file://{secret}", 1, "s", "image/png", local_roots=[]) is None
    assert t._test_opened == []
    assert any("Refusing local thumbnail source" in r.getMessage() for r in caplog.records)


def test_local_source_type_comes_from_the_file_not_the_row(monkeypatch, tmp_path):
    t = _load_thumbnail(monkeypatch)
    root = tmp_path / "tree"
    root.mkdir()
    (root / "photo.bin").write_bytes(PNG)         # a PNG with a misleading name and a "text/plain" group
    (root / "notes.txt").write_text("hello")      # a text file the row calls an image
    (root / "paper.pdf").write_bytes(PDF)
    rendered_pdfs = []
    monkeypatch.setattr(t, "render_pdf_page", lambda path, page_num=1, **k: rendered_pdfs.append(path) or _FakeImg(path))

    img = t.generate_individual_thumbnail_in_memory(f"file://{root / 'photo.bin'}", 1, "s", "text/plain", local_roots=[str(root)])
    assert isinstance(img, _FakeImg) and t._test_opened == [os.path.realpath(str(root / "photo.bin"))]
    img = t.generate_individual_thumbnail_in_memory(f"file://{root / 'notes.txt'}", 2, "s", "image/png", local_roots=[str(root)])
    assert isinstance(img, _FakeImg) and len(t._test_opened) == 1  # drawn as text, never Image.open'ed
    img = t.generate_individual_thumbnail_in_memory(f"file://{root / 'paper.pdf'}", 3, "s", "text/plain", local_roots=[str(root)])
    assert isinstance(img, _FakeImg) and rendered_pdfs == [os.path.realpath(str(root / "paper.pdf"))]


def test_default_roots_are_the_allowlist_and_the_working_trees(monkeypatch, tmp_path):
    """The v2 lane calls the renderer without roots after checking the path
    with ``local_source_file``; the renderer's own default is that same set."""
    t = _load_thumbnail(monkeypatch)
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path / "allowed"))
    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "repos"))
    (tmp_path / "allowed").mkdir()
    (tmp_path / "allowed" / "a.png").write_bytes(PNG)
    (tmp_path / "repos" / "5").mkdir(parents=True)
    (tmp_path / "repos" / "5" / "b.png").write_bytes(PNG)
    (tmp_path / "c.png").write_bytes(PNG)
    assert t.generate_individual_thumbnail_in_memory(f"file://{tmp_path / 'allowed' / 'a.png'}", 1, "s", "image/png") is not None
    assert t.generate_individual_thumbnail_in_memory(f"file://{tmp_path / 'repos' / '5' / 'b.png'}", 2, "s", "image/png") is not None
    assert t.generate_individual_thumbnail_in_memory(f"file://{tmp_path / 'c.png'}", 3, "s", "image/png") is None


def test_remote_sources_go_through_the_ssrf_guard(monkeypatch, tmp_path):
    t = _load_thumbnail(monkeypatch)
    sh = sys.modules["shared.safe_http"]
    calls = []

    def fake_safe_get(url, *, timeout=None, max_bytes=None, headers=None, max_redirects=None):
        calls.append({"url": url, "timeout": timeout, "max_bytes": max_bytes})
        if "internal" in url:
            raise sh.UnsafeUrl("'internal' resolves to non-public address 10.0.0.1 — refusing (SSRF guard)")
        if "huge" in url:
            raise sh.ResponseTooLarge("body exceeds the cap")
        if "html" in url:
            return 200, {"content-type": "text/html"}, b"<html>"
        return 200, {"content-type": "image/png"}, PNG

    monkeypatch.setattr(sh, "safe_get", fake_safe_get)
    assert t.download_and_validate_image("http://internal/x.png") is None
    assert t.download_and_validate_image("https://cdn.example/huge.png") is None
    assert t.download_and_validate_image("https://cdn.example/page.html") is None
    assert calls[-1]["max_bytes"] == t.THUMBNAIL_FETCH_MAX_BYTES
    # The generic remote branch: refused URL → None; a served file is typed by its bytes.
    assert t.generate_individual_thumbnail_in_memory("http://internal/x.pdf", 1, "s", "application/pdf") is None
    img = t.generate_individual_thumbnail_in_memory("https://cdn.example/x.pdf", 1, "s", "application/pdf")
    assert isinstance(img, _FakeImg)  # bytes said PNG → Image.open, not the PDF renderer
    assert calls[-1]["timeout"] == t.THUMBNAIL_FETCH_TIMEOUT and calls[-1]["max_bytes"] == t.THUMBNAIL_FETCH_MAX_BYTES
    assert t.is_valid_image_url("file:///etc/passwd") is False
