"""The v2 thumbnail job (``shared/analysis/thumbnails.py``) without a
database: the item query and the event feed are replaced, the toolkit is a
fake. The Postgres suite (``test_v2_viewer_parity.py``) pins the end-to-end
numbers; this pins the mechanics:

- downloads overlap (a thread pool sized by ``THUMBNAIL_WORKERS``) — the
  serial loop used to pay its 10 s timeout per unreachable host, row after
  row, for a job that runs after the dataset is already "complete";
- tiles already in storage are not fetched again;
- the outcome is one INFO line (tiles, downloaded, failed), a skipped run
  says why at INFO, and a process without the toolkit warns ONCE with the
  import error instead of skipping silently;
- the result dict keeps its shape.
"""

from __future__ import annotations

import logging
import threading
import time

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("pgvector")

from shared.analysis import thumbnails as thumbs  # noqa: E402

WIRE = thumbs.WIRE_ID_OFFSET


class _Img:
    def __init__(self, url):
        self.url = url
        self.size = None

    def thumbnail(self, size):
        self.size = size


class _Toolkit:
    """Records what the step asks of it; downloads can be slow and can fail."""

    def __init__(self, delay=0.0, fail=(), stored=()):
        self.delay = delay
        self.fail = set(fail)
        self.stored = {k: _Img(k) for k in stored}
        self.downloads = []
        self.atlas_calls = []
        self._lock = threading.Lock()
        self.in_flight = 0
        self.max_in_flight = 0

    def get_thumbnails_in_storage(self, slug):
        return [k for k in self.stored if k.startswith(f"thumbnails/{slug}/")]

    def download_and_validate_image(self, url):
        with self._lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.downloads.append(url)
        try:
            if self.delay:
                time.sleep(self.delay)
            return None if url in self.fail else _Img(url)
        finally:
            with self._lock:
                self.in_flight -= 1

    def upload_thumbnail_to_storage(self, img, object_id, slug, file_type):
        assert file_type == "image/url" and img.size == (thumbs.THUMBNAIL_PX, thumbs.THUMBNAIL_PX)
        key = f"thumbnails/{slug}/{object_id}.png"
        with self._lock:
            self.stored[key] = img
        return key

    def load_image_from_storage(self, key):
        return self.stored.get(key)

    def generate_texture_atlas_from_images(self, slug, tiles):
        self.atlas_calls.append([name for _, name in tiles])
        return ([f"thumbnails/{slug}/atlas_0.png"], f"thumbnails/{slug}/atlas_metadata.json")


class _Session:
    def rollback(self):
        pass


@pytest.fixture
def run(monkeypatch):
    events = []
    monkeypatch.setattr(
        thumbs, "append_event", lambda session, dataset_id, kind, payload: events.append((dataset_id, kind, payload))
    )

    def _run(toolkit, items, workers=None, unmapped_column=None):
        monkeypatch.setattr(thumbs, "_backend", lambda: toolkit)
        monkeypatch.setattr(thumbs, "_image_items", lambda session, dataset_id: list(items))
        monkeypatch.setattr(thumbs, "_unmapped_image_column", lambda session, dataset_id: unmapped_column)
        if workers is None:
            monkeypatch.delenv(thumbs.THUMBNAIL_WORKERS_ENV, raising=False)
        else:
            monkeypatch.setenv(thumbs.THUMBNAIL_WORKERS_ENV, str(workers))
        return thumbs.thumbnails_v2(_Session(), {"dataset_id": 7, "dataset_slug": "demo"})

    _run.events = events
    return _run


ITEMS = [(i, f"https://img.example/{i}.png") for i in range(1, 9)]


def test_downloads_overlap_and_the_result_counts_every_outcome(run):
    toolkit = _Toolkit(delay=0.15, fail={"https://img.example/3.png", "https://img.example/6.png"})
    t0 = time.monotonic()
    out = run(toolkit, ITEMS)
    elapsed = time.monotonic() - t0

    assert out == {
        "thumbnails": 6, "downloaded": 6, "failed": 2, "atlases": 1,
        "metadata_key": "thumbnails/demo/atlas_metadata.json",
    }
    assert toolkit.max_in_flight >= 2, "downloads ran one at a time"
    assert elapsed < 8 * 0.15, f"serial timing ({elapsed:.2f}s)"
    assert sorted(toolkit.downloads) == sorted(url for _, url in ITEMS)
    # Tiles are keyed by WIRE id, and the atlas is packed from every stored tile.
    assert sorted(toolkit.stored) == sorted(f"thumbnails/demo/{WIRE + i}.png" for i in (1, 2, 4, 5, 7, 8))
    assert toolkit.atlas_calls == [[f"{WIRE + i}.png" for i in (1, 2, 4, 5, 7, 8)]]
    assert run.events == [(7, "thumbnails_updated", {"thumbnails": 6, "downloaded": 6, "failed": 2, "atlases": 1})]


def test_worker_count_follows_the_env_and_the_item_count(monkeypatch):
    monkeypatch.delenv(thumbs.THUMBNAIL_WORKERS_ENV, raising=False)
    assert thumbs.thumbnail_workers(0) == 1
    assert thumbs.thumbnail_workers(5) == 5
    assert thumbs.thumbnail_workers(50) == thumbs.DEFAULT_THUMBNAIL_WORKERS == 10
    monkeypatch.setenv(thumbs.THUMBNAIL_WORKERS_ENV, "3")
    assert thumbs.thumbnail_workers(50) == 3
    monkeypatch.setenv(thumbs.THUMBNAIL_WORKERS_ENV, "0")
    assert thumbs.thumbnail_workers(50) == 1
    monkeypatch.setenv(thumbs.THUMBNAIL_WORKERS_ENV, "many")
    assert thumbs.thumbnail_workers(50) == 10


def test_one_worker_means_serial_downloads(run):
    toolkit = _Toolkit(delay=0.02)
    out = run(toolkit, ITEMS[:4], workers=1)
    assert out["downloaded"] == 4 and toolkit.max_in_flight == 1


def test_stored_tiles_are_not_fetched_again(run):
    toolkit = _Toolkit(stored=[f"thumbnails/demo/{WIRE + 1}.png", f"thumbnails/demo/{WIRE + 2}.png"])
    out = run(toolkit, ITEMS[:3])
    assert toolkit.downloads == ["https://img.example/3.png"]
    assert out["downloaded"] == 1 and out["failed"] == 0 and out["thumbnails"] == 3
    assert toolkit.atlas_calls == [[f"{WIRE + 1}.png", f"{WIRE + 2}.png", f"{WIRE + 3}.png"]]


def test_a_download_that_raises_counts_as_failed_and_is_logged(run, caplog):
    class _Raising(_Toolkit):
        def download_and_validate_image(self, url):
            if url.endswith("/2.png"):
                raise RuntimeError("boom")
            return super().download_and_validate_image(url)

    toolkit = _Raising()
    with caplog.at_level(logging.INFO, logger=thumbs.__name__):
        out = run(toolkit, ITEMS[:3])
    assert out["downloaded"] == 2 and out["failed"] == 1
    assert any("item 2 (https://img.example/2.png): boom" in r.getMessage() for r in caplog.records)


def test_outcome_is_one_info_line(run, caplog):
    toolkit = _Toolkit(fail={"https://img.example/2.png"})
    with caplog.at_level(logging.INFO, logger=thumbs.__name__):
        run(toolkit, ITEMS[:3])
    lines = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert any(line == "thumbnails_v2[7] (demo): 2 tiles (2 downloaded now, 1 failed), 1 atlas(es)" for line in lines), lines
    assert any("fetching 3 image(s)" in line for line in lines), lines


def test_skipped_runs_say_why(run, caplog):
    with caplog.at_level(logging.INFO, logger=thumbs.__name__):
        out = run(_Toolkit(), [])
    assert out == {"skipped": "no image chunks", "thumbnails": 0}
    assert any("skipped — no image chunks" in r.getMessage() for r in caplog.records)
    assert run.events == []


def test_missing_toolkit_warns_once_with_the_import_error(monkeypatch, caplog):
    monkeypatch.setattr(thumbs, "_backend", lambda: None)
    monkeypatch.setattr(thumbs, "_backend_error", "ModuleNotFoundError: No module named 'utils'")
    monkeypatch.setattr(thumbs, "_warned_no_backend", False)
    payload = {"dataset_id": 7, "dataset_slug": "demo"}
    with caplog.at_level(logging.WARNING, logger=thumbs.__name__):
        first = thumbs.thumbnails_v2(_Session(), payload)
        second = thumbs.thumbnails_v2(_Session(), payload)
    assert first == second == {"skipped": "thumbnail toolkit unavailable in this process"}
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "No module named 'utils'" in warnings[0]
    assert "run the job workers inside the processing server" in warnings[0].lower()


def test_backend_records_why_the_import_failed(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def _no_utils(name, *args, **kwargs):
        if name == "utils.thumbnail":
            raise ModuleNotFoundError("No module named 'utils'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_utils)
    monkeypatch.setattr(thumbs, "_backend_error", None)
    assert thumbs._backend() is None
    assert thumbs._backend_error == "ModuleNotFoundError: No module named 'utils'"


def test_a_skip_names_the_image_column_the_upload_never_mapped(run, caplog):
    """The emoji dataset: every row's image URL sat in a metadata column
    called `image` because the upload's field map never mapped it, and the
    job's "no image chunks" skip gave no clue. Now it names the column and
    the fix, at WARNING, and the result carries it."""
    toolkit = _Toolkit()
    with caplog.at_level(logging.INFO, logger=thumbs.logger.name):
        out = run(toolkit, [], unmapped_column="image")

    assert out == {"skipped": "no image chunks", "thumbnails": 0, "unmapped_image_column": "image"}
    assert toolkit.downloads == [] and toolkit.atlas_calls == []
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "metadata column 'image' holds http(s) URLs" in warnings[0].getMessage()
    assert "field_map['image'] = 'image'" in warnings[0].getMessage()


def test_a_text_only_dataset_still_skips_quietly(run, caplog):
    toolkit = _Toolkit()
    with caplog.at_level(logging.INFO, logger=thumbs.logger.name):
        out = run(toolkit, [], unmapped_column=None)
    assert out == {"skipped": "no image chunks", "thumbnails": 0}
    assert [r.levelno for r in caplog.records if "skipped" in r.getMessage()] == [logging.INFO]


# ── local files of file sources (ADR-081 phase 3) ────────────────────

class _LocalToolkit(_Toolkit):
    """Also renders local files, and accepts any file type on upload."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.rendered = []
        self.uploaded_types = {}

    def generate_individual_thumbnail_in_memory(self, file_path, object_id, slug, file_type):
        with self._lock:
            self.rendered.append((file_path, object_id, file_type))
        return _Img(file_path)

    def upload_thumbnail_to_storage(self, img, object_id, slug, file_type):
        key = f"thumbnails/{slug}/{object_id}.png"
        with self._lock:
            self.stored[key] = img
            self.uploaded_types[object_id] = file_type
        return key


@pytest.fixture
def local_files(tmp_path, monkeypatch):
    root = tmp_path / "watched"
    root.mkdir()
    (root / "photo.png").write_bytes(b"png")
    (root / "paper.pdf").write_bytes(b"%PDF")
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"png")
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(root))
    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "repos"))
    return root, outside


def _run_local(monkeypatch, toolkit, local_items, http_items=(), payload=None):
    monkeypatch.setattr(thumbs, "append_event", lambda *a, **k: None)
    monkeypatch.setattr(thumbs, "_backend", lambda: toolkit)
    monkeypatch.setattr(thumbs, "_image_items", lambda session, dataset_id: list(http_items))
    monkeypatch.setattr(thumbs, "_local_tile_items", lambda session, dataset_id: list(local_items))
    monkeypatch.setattr(thumbs, "_unmapped_image_column", lambda session, dataset_id: None)
    return thumbs.thumbnails_v2(_Session(), {"dataset_id": 7, "dataset_slug": "demo", **(payload or {})})


def test_local_images_and_pdfs_are_rendered_from_the_file(monkeypatch, local_files):
    import os

    root, _ = local_files
    toolkit = _LocalToolkit()
    out = _run_local(
        monkeypatch, toolkit,
        [(20, f"file://{root / 'photo.png'}", "image/png"),
         (21, f"file://{root / 'paper.pdf'}", "application/pdf")],
        http_items=[(1, "https://img.example/1.png")],
    )
    assert out["thumbnails"] == 3 and out["downloaded"] == 3 and out["failed"] == 0
    real = os.path.realpath(root)
    assert sorted(toolkit.rendered) == [
        (f"file://{real}/paper.pdf", WIRE + 21, "application/pdf"),
        (f"file://{real}/photo.png", WIRE + 20, "image/png"),
    ]
    assert toolkit.downloads == ["https://img.example/1.png"]  # http still downloads
    assert toolkit.uploaded_types == {
        WIRE + 1: "image/url", WIRE + 20: "image/png", WIRE + 21: "application/pdf",
    }
    assert sorted(toolkit.atlas_calls[0]) == [f"{WIRE + i}.png" for i in (1, 20, 21)]


def test_a_local_ref_outside_the_source_roots_is_never_opened(monkeypatch, local_files):
    root, outside = local_files
    toolkit = _LocalToolkit()
    out = _run_local(
        monkeypatch, toolkit,
        [(20, f"file://{root / 'photo.png'}", "image/png"),
         (30, f"file://{outside}", "image/png"),
         (31, f"file://{root}/../secret.png", "image/png")],
    )
    assert out["thumbnails"] == 1 and out["failed"] == 2
    assert [object_id for _, object_id, _ in toolkit.rendered] == [WIRE + 20]


def test_a_stored_local_tile_is_redrawn_only_for_items_the_batch_touched(monkeypatch, local_files):
    root, _ = local_files
    stored = [f"thumbnails/demo/{WIRE + i}.png" for i in (1, 20, 21)]
    local = [(20, f"file://{root / 'photo.png'}", "image/png"),
             (21, f"file://{root / 'paper.pdf'}", "application/pdf")]
    http = [(1, "https://img.example/1.png")]

    # Nothing touched: every stored tile is kept.
    toolkit = _LocalToolkit(stored=stored)
    out = _run_local(monkeypatch, toolkit, local, http)
    assert out["downloaded"] == 0 and toolkit.rendered == [] and toolkit.downloads == []

    # Item 20 was edited in place (same path, new bytes): only its tile is
    # redrawn. A touched http item keeps its tile, as before.
    toolkit = _LocalToolkit(stored=stored)
    out = _run_local(monkeypatch, toolkit, local, http, payload={"refresh_items": [1, 20]})
    assert out["downloaded"] == 1 and out["thumbnails"] == 3
    assert [object_id for _, object_id, _ in toolkit.rendered] == [WIRE + 20]
    assert toolkit.downloads == []


def test_a_toolkit_that_cannot_render_local_files_fails_softly(monkeypatch, local_files):
    root, _ = local_files
    toolkit = _Toolkit()  # no generate_individual_thumbnail_in_memory
    out = _run_local(monkeypatch, toolkit, [(20, f"file://{root / 'photo.png'}", "image/png")])
    assert out["thumbnails"] == 0 and out["failed"] == 1
