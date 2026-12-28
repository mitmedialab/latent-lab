"""PDF tiles render without poppler (``processing_server/utils/thumbnail.py``).

The desktop app bundles no poppler, so ``pdf2image.convert_from_path`` failed
on every PDF there ("Unable to get page count. Is poppler installed and in
PATH?") and a folder of PDFs produced no atlas at all — "Show Thumbnails" and
zooming in both drew nothing. ``render_pdf_page`` now rasterises with
pypdfium2 (PDFium inside the wheel) and keeps poppler as the fallback.

Loads the module the way tests/test_thumbnail_source.py does — the shared.*
and storage imports are stubbed so no database is needed — but with the REAL
Pillow and pypdfium2, and a pdf2image stub that records whether the fallback
was reached.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import types

import pytest

Image = pytest.importorskip("PIL.Image")
pytest.importorskip("pypdfium2")

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_thumbnail(monkeypatch, poppler_pages=None, poppler_error=None):
    """The thumbnail module with stubbed shared.* imports; ``calls`` records
    every pdf2image fallback call."""
    calls = []

    def _convert_from_path(path, **kwargs):
        calls.append((path, kwargs))
        if poppler_error is not None:
            raise poppler_error
        return list(poppler_pages or [])

    def stub(name, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        monkeypatch.setitem(sys.modules, name, m)
        return m

    stub("pdf2image", convert_from_path=_convert_from_path)
    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)
    stub("shared")
    # The renderer's local-file containment check needs the real (stdlib-only) module.
    ls_spec = importlib.util.spec_from_file_location(
        "shared.live_sources", os.path.join(REPO_ROOT, "shared", "live_sources.py")
    )
    ls_mod = importlib.util.module_from_spec(ls_spec)
    monkeypatch.setitem(sys.modules, "shared.live_sources", ls_mod)
    ls_spec.loader.exec_module(ls_mod)
    stub("shared.utils")
    stub("shared.utils.logging", get_logger=lambda: logging.getLogger("thumbnail-under-test"))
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
        "thumbnail_pdf_under_test",
        os.path.join(REPO_ROOT, "processing_server", "utils", "thumbnail.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "thumbnail_pdf_under_test", mod)
    spec.loader.exec_module(mod)
    return mod, calls


def _two_page_pdf(tmp_path):
    """Page 1: a tall red page; page 2: a wide blue page (PIL writes them as
    JPEG-compressed images, so colours come back within a few units)."""
    path = tmp_path / "doc.pdf"
    p1 = Image.new("RGB", (300, 400), (220, 20, 20))
    p2 = Image.new("RGB", (400, 300), (20, 20, 220))
    p1.save(path, "PDF", save_all=True, append_images=[p2], resolution=72)
    return str(path)


def _centre(img):
    return img.getpixel((img.width // 2, img.height // 2))


def _close(a, b, tol=40):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def test_renders_the_requested_page_at_the_tile_size(monkeypatch, tmp_path):
    mod, calls = _load_thumbnail(monkeypatch)
    pdf = _two_page_pdf(tmp_path)

    page1 = mod.render_pdf_page(pdf, 1)
    assert page1 is not None and page1.mode == "RGB"
    assert max(page1.size) == mod.PDF_THUMBNAIL_MAX_PX == 512
    assert page1.height > page1.width, "page 1 is portrait"
    assert _close(_centre(page1), (220, 20, 20)), _centre(page1)

    page2 = mod.render_pdf_page(pdf, 2)
    assert page2 is not None and page2.width > page2.height, "page 2 is landscape"
    assert _close(_centre(page2), (20, 20, 220)), _centre(page2)

    assert mod.render_pdf_page(pdf, 3) is None
    assert mod.render_pdf_page(pdf, 0) is None
    assert calls == [], "pypdfium2 rendered; poppler was never asked"


def test_pdf_thumbnail_goes_through_pypdfium2(monkeypatch, tmp_path):
    mod, calls = _load_thumbnail(monkeypatch)
    pdf = _two_page_pdf(tmp_path)
    img = mod.generate_individual_thumbnail_in_memory(
        f"file://{pdf}", 42, "demo", "application/pdf", local_roots=[str(tmp_path)]
    )
    assert img is not None and max(img.size) == 512
    assert _close(_centre(img), (220, 20, 20)), _centre(img)
    assert calls == []


def test_poppler_is_the_fallback_when_pypdfium2_is_absent(monkeypatch, tmp_path):
    mod, calls = _load_thumbnail(monkeypatch, poppler_pages=[Image.new("RGB", (640, 480), (30, 200, 30))])
    monkeypatch.setattr(mod, "pdfium", None)
    pdf = _two_page_pdf(tmp_path)
    img = mod.render_pdf_page(pdf, 2)
    assert img is not None and img.size == (512, 384)
    assert calls == [(pdf, {"first_page": 2, "last_page": 2})]


def test_no_renderer_at_all_is_none_not_an_exception(monkeypatch, tmp_path):
    poppler_missing = RuntimeError("Unable to get page count. Is poppler installed and in PATH?")
    mod, calls = _load_thumbnail(monkeypatch, poppler_error=poppler_missing)
    monkeypatch.setattr(mod, "pdfium", None)
    pdf = _two_page_pdf(tmp_path)
    assert mod.render_pdf_page(pdf, 1) is None
    assert len(calls) == 1
    monkeypatch.setattr(mod, "convert_from_path", None)
    assert mod.render_pdf_page(pdf, 1) is None
    assert len(calls) == 1


def test_an_unreadable_pdf_falls_through_to_none(monkeypatch, tmp_path):
    mod, calls = _load_thumbnail(monkeypatch)
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"this is not a pdf")
    assert mod.render_pdf_page(str(bad), 1) is None
    # pypdfium2 failed, so the poppler fallback was tried (and found nothing).
    assert len(calls) == 1


def test_zero_tiles_for_supported_files_is_an_error(monkeypatch, caplog):
    mod, _ = _load_thumbnail(monkeypatch)
    stats = {"total_items": 5, "supported_items": 3, "thumbnail_success": 0, "thumbnail_failed": 3}
    with caplog.at_level(logging.INFO, logger="thumbnail-under-test"):
        mod._log_thumbnail_stats("demo", stats)
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1 and "3 supported file(s) in demo" in errors[0] and "no tiles" in errors[0]

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="thumbnail-under-test"):
        mod._log_thumbnail_stats("demo", {**stats, "thumbnail_success": 1, "thumbnail_failed": 2})
        mod._log_thumbnail_stats("demo", {**stats, "supported_items": 0, "thumbnail_failed": 0})
    assert not [r for r in caplog.records if r.levelno == logging.ERROR]
    assert sum("Thumbnail stats for demo" in r.getMessage() for r in caplog.records) == 2
