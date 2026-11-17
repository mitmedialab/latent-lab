"""Remaining P2 front doors on the v2 engine: local folder, push,
and Google Drive.

Same harness as the other redesign suites: live pgvector Postgres, real
queue + real handlers in-process. The folder door runs against a real
directory; the push door against the real PushSourceAdapter's on-disk
batch store; the gdrive door against the real adapter with only the Drive
REST calls stubbed (listing + download served from an in-test dict) — the
manifest diff, rename handling, and recovery logic under test are the real
code paths.

Pinned here:
- folder: allowlist enforcement, initial full-state sync, add/modify/
  delete deltas, token-mismatch recovery; documents as items, per-file
  metadata, the full re-read refreshing unchanged items (ADR-081),
- push: provided-vector lane (provider NEVER called), whole-chunk sets,
  deletion → retraction, dims-mismatch quarantine, at-least-once across a
  crashed (unacknowledged) drain,
- gdrive: first-sync full state, delta legs, rename retracts the old
  path, token-mismatch recovery.
"""

import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)


@pytest.fixture(scope="module")
def engine():
    import sqlalchemy as sa

    from shared.database.v2.models import V2Base

    eng = sa.create_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(
            sa.text("CREATE TABLE IF NOT EXISTS dataset (id SERIAL PRIMARY KEY)")
        )
    V2Base.metadata.drop_all(eng)
    V2Base.metadata.create_all(eng)
    yield eng
    V2Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def S(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine)


@pytest.fixture()
def fake_embedder(monkeypatch):
    calls = []

    def _fake(space, texts):
        calls.append(list(texts))
        return [[float(len(t)), float(len(t.split())), 1.0] for t in texts]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)
    return calls


class _DatasetStub:
    def __init__(self, dataset_id, source_type, source_url, settings=None):
        self.id = dataset_id
        self.source_type = source_type
        self.source_url = str(source_url)
        self.source_ref = None
        self.auth_secret_ciphertext = None
        self.settings = settings or {}
        self.status = "complete"
        self.sync_paused = False
        self.last_synced_sha = None
        self.last_synced_at = None


def _mk_world(engine, S, source_type, source_url, monkeypatch):
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    ps_dir = os.path.join(os.path.dirname(__file__), "..", "processing_server")
    if ps_dir not in sys.path:
        sys.path.insert(0, ps_dir)

    with engine.begin() as conn:
        ds_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=ds_id, adapter_type=source_type)
        space = EmbeddingSpace(dataset_id=ds_id, provider="test", model="f3", dims=0)
        s.add_all([src, space])
        s.flush()
        ids = {"dataset_id": ds_id, "source_id": src.id, "space_id": space.id}
        s.commit()

    dataset = _DatasetStub(ds_id, source_type, source_url)

    import ingest_v2

    monkeypatch.setattr(
        ingest_v2,
        "_persist_token",
        lambda session, d, token: setattr(dataset, "last_synced_sha", token),
    )
    ids["dataset"] = dataset
    return ids


def _sync(S, world, adapter, drain=True):
    import ingest_v2
    from shared.ingest import drain_queue_sync

    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(s, world["dataset"], adapter=adapter)
    if drain:
        drain_queue_sync(S)
    return result


# ─────────────────────────────────────────────────────────────────────
# Local folder door
# ─────────────────────────────────────────────────────────────────────

def _folder_adapter(world, root):
    from live_sources.folder_adapter import FolderSourceAdapter

    return FolderSourceAdapter(
        dataset_id=world["dataset_id"],
        source_url=str(root),
        is_processable=lambda p: p.endswith((".md", ".txt")),
    )


@needs_pg
def test_folder_allowlist_is_enforced(tmp_path, monkeypatch):
    from shared.live_sources import resolve_local_folder

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    # Disabled entirely without any configured root.
    monkeypatch.delenv("LATENTLAB_LOCAL_FOLDER_ROOTS", raising=False)
    monkeypatch.delenv("DATASETS_PATH", raising=False)
    with pytest.raises(ValueError, match="disabled"):
        resolve_local_folder(str(allowed))

    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(allowed))
    assert resolve_local_folder(str(allowed / "sub")) == str(allowed / "sub")
    with pytest.raises(ValueError, match="outside the allowed roots"):
        resolve_local_folder(str(outside))
    # Traversal out of the root is caught after realpath resolution.
    with pytest.raises(ValueError, match="outside the allowed roots"):
        resolve_local_folder(str(allowed / ".." / "outside"))

    # DATASETS_PATH is the fallback root (the legacy picker's convention).
    monkeypatch.delenv("LATENTLAB_LOCAL_FOLDER_ROOTS")
    monkeypatch.setenv("DATASETS_PATH", str(tmp_path))
    assert resolve_local_folder(str(outside)) == str(outside)


@needs_pg
def test_folder_door_full_lifecycle(engine, S, tmp_path, monkeypatch, fake_embedder):
    from shared.database.v2.models import Item, Projection

    root = tmp_path / "watched"
    root.mkdir()
    (root / "a.md").write_text("first document about maps and spaces")
    (root / "b.txt").write_text("second document, entirely different topic")
    (root / "skip.bin").write_text("not processable")
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state"))

    world = _mk_world(engine, S, "folder", root, monkeypatch)
    world["dataset"].status = "processing"  # initial ingest flips it

    # Initial sync: full state (first sync has no manifest → recovery leg).
    result = _sync(S, world, _folder_adapter(world, root))
    assert result["created"] == 2
    assert world["dataset"].last_synced_sha

    with S() as s:
        items = {
            i.native_id: i
            for i in s.query(Item).filter(Item.dataset_id == world["dataset_id"])
        }
        assert set(items) == {"a.md", "b.txt"}  # repo-relative native ids
        assert (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .count()
            == 1
        )

    # Delta legs: modify one, add one, delete one.
    import time as _time

    _time.sleep(0.01)  # mtime_ns granularity guard
    (root / "a.md").write_text("first document EDITED with new content now")
    (root / "c.md").write_text("a third document arrives")
    (root / "b.txt").unlink()
    result = _sync(S, world, _folder_adapter(world, root))
    assert result["modified"] == 1
    assert result["created"] == 1
    assert result["retracted"] == 1

    # Token-mismatch recovery: lost token → full-state snapshot, and content
    # hashes make re-delivery a no-op.
    world["dataset"].last_synced_sha = None
    result = _sync(S, world, _folder_adapter(world, root))
    assert result["created"] == 0 and result["retracted"] == 0
    assert result["unchanged"] == 2  # a.md + c.md


@needs_pg
def test_folder_door_documents_metadata_and_full_reread(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    """The file lane (ADR-081): an Office document becomes an item, every
    item carries the file's metadata (``group`` = MIME type, mapped by the
    source's field map), what the lane cannot read is reported, and a full
    re-read (what /reprocess sends) brings a dataset ingested by an older
    release up to date without re-embedding anything."""
    from shared.database.v2.models import Item, Job, Source

    from tests.test_v2_file_lane import write_docx

    root = tmp_path / "landscape"
    (root / "work").mkdir(parents=True)
    (root / "a.md").write_text("notes about maps and spaces")
    write_docx(root / "work" / "plan.docx", ["Quarterly plan", "ship the folder lane"])
    (root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state3"))

    world = _mk_world(engine, S, "folder", root, monkeypatch)
    world["dataset"].status = "processing"
    # Images are their own lane (the test below); here they are switched
    # off, which is also how a skip is reported.
    world["dataset"].settings = {"include_images": False}

    def _adapter():
        from live_sources.folder_adapter import FolderSourceAdapter

        return FolderSourceAdapter(
            dataset_id=world["dataset_id"],
            source_url=str(root),
            is_processable=lambda p: p.endswith((".md", ".docx", ".png")),
        )

    import ingest_v2

    result = _sync(S, world, _adapter())
    assert result["created"] == 2
    assert result["skipped_files"] == {ingest_v2.SKIP_IMAGE: 1}

    def _items():
        with S() as s:
            return {
                i.native_id: i
                for i in s.query(Item).filter(
                    Item.dataset_id == world["dataset_id"], Item.lifecycle == "active"
                )
            }

    items = _items()
    assert set(items) == {"a.md", "work/plan.docx"}
    doc = items["work/plan.docx"]
    assert doc.title == "plan.docx" and doc.link.startswith("file://")
    assert doc.mime.endswith("wordprocessingml.document")
    assert doc.item_metadata["group"] == doc.mime
    assert doc.item_metadata["folder"] == "work"
    assert doc.item_metadata["parser"] == "docx"
    assert items["a.md"].item_metadata["group"] == "text/markdown"
    assert items["a.md"].event_date is not None
    # The document's text is what was embedded (the fake embedder saw it).
    assert any("Quarterly plan" in t for call in fake_embedder for t in call)

    # ── a dataset ingested by an older release: no metadata on its items,
    # no field map on its source row ─────────────────────────────────────
    with S() as s:
        for item in s.query(Item).filter(Item.dataset_id == world["dataset_id"]):
            item.item_metadata = None
        src = s.get(Source, world["source_id"])
        src.config = {"source_type": "folder"}
        s.commit()
        jobs_before = s.query(Job).filter(Job.dataset_id == world["dataset_id"]).count()
    embed_calls = len(fake_embedder)

    # A delta sync sees no change (the manifest is current): nothing heals.
    result = _sync(S, world, _adapter())
    assert result.get("changes") == 0
    assert _items()["a.md"].item_metadata is None

    # The full re-read delivers every file again: content hashes say
    # "unchanged", the metadata is refreshed, the source's field map healed.
    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(
            s, world["dataset"], adapter=_adapter(), full_state=True
        )
    from shared.ingest import drain_queue_sync

    drain_queue_sync(S)
    assert result["created"] == 0 and result["modified"] == 0
    assert result["unchanged"] == 2 and result["refreshed"] == 2
    items = _items()
    assert items["work/plan.docx"].item_metadata["group"].endswith("wordprocessingml.document")
    assert items["a.md"].item_metadata["top_folder"] == "/"
    assert all(i.version == 1 for i in items.values())  # no new versions
    assert len(fake_embedder) == embed_calls            # nothing re-embedded
    with S() as s:
        assert s.get(Source, world["source_id"]).config["field_map"] == {"group": "group"}
        item_jobs = (
            s.query(Job)
            .filter(
                Job.dataset_id == world["dataset_id"],
                Job.kind.in_(("parse", "chunk", "embed", "item_embed")),
            )
            .count()
        )
    assert item_jobs == 8  # the first sync's two item DAGs, nothing since
    assert jobs_before >= item_jobs

    # A second full re-read is a fixpoint: nothing left to refresh.
    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(
            s, world["dataset"], adapter=_adapter(), full_state=True
        )
    assert result["refreshed"] == 0 and result["unchanged"] == 2

    # The document losing its text (replaced by an unreadable file) retracts
    # the item instead of serving the old content.
    import time as _time

    _time.sleep(0.01)
    (root / "work" / "plan.docx").write_bytes(b"no longer an archive")
    result = _sync(S, world, _adapter())
    assert result["retracted"] == 1
    assert result["skipped_files"] == {ingest_v2.SKIP_NO_TEXT: 1}
    assert set(_items()) == {"a.md"}


@needs_pg
def test_folder_door_parser_lane_soft_failure_and_recovery(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    """ADR-081 phase 2: a file only the parser service can read is an item
    whose ``parse`` job calls the parser. A parser miss is a per-item soft
    failure (the dataset still completes, the other items are placed); the
    full re-read retries it; an unchanged parsed file is never parsed
    twice; an edit re-parses."""
    from shared.database.v2.models import (
        Chunk, ChunkSet, Item, ItemEmbedding, ItemVersion, Job,
    )
    from shared.ingest import drain_queue_sync, steps

    root = tmp_path / "scans"
    root.mkdir()
    (root / "a.md").write_text("plain notes about archives")
    (root / "memo.doc").write_bytes(b"\xd0\xcf\x11\xe0 legacy word bytes")
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state4"))

    world = _mk_world(engine, S, "folder", root, monkeypatch)
    world["dataset"].status = "processing"

    import ingest_v2

    monkeypatch.setattr(ingest_v2, "_parser_enabled", lambda: True)
    parser = {"answer": (None, None, "parser service call failed (ConnectError)"), "calls": []}

    def _fake_parse(raw_ref, mime, name):
        parser["calls"].append((raw_ref, mime, name))
        return parser["answer"]

    monkeypatch.setattr(steps, "_parse_raw", _fake_parse)

    def _adapter():
        from live_sources.folder_adapter import FolderSourceAdapter

        return FolderSourceAdapter(
            dataset_id=world["dataset_id"],
            source_url=str(root),
            is_processable=lambda p: p.endswith((".md", ".doc")),
        )

    def _state():
        with S() as s:
            items = {
                i.native_id: i
                for i in s.query(Item).filter(
                    Item.dataset_id == world["dataset_id"], Item.lifecycle == "active"
                )
            }
            embedded = {
                native: s.query(ItemEmbedding).filter(ItemEmbedding.item_id == i.id).count()
                for native, i in items.items()
            }
            failed = (
                s.query(Job)
                .filter(Job.dataset_id == world["dataset_id"], Job.state == "failed")
                .count()
            )
            return items, embedded, failed

    # ── the parser is down: the scan is a soft failure, nothing errors ──
    result = _sync(S, world, _adapter())
    assert result["created"] == 2 and result["skipped_files"] == {}
    items, embedded, failed = _state()
    assert set(items) == {"a.md", "memo.doc"}
    assert items["memo.doc"].raw_ref == f"file://{root / 'memo.doc'}"
    assert items["memo.doc"].item_metadata["parser"] == "parser-service"
    assert embedded == {"a.md": 1, "memo.doc": 0}
    assert failed == 0
    assert parser["calls"] == [(f"file://{root / 'memo.doc'}", "application/msword", "memo.doc")]
    with S() as s:
        parse_job = (
            s.query(Job)
            .filter(Job.dataset_id == world["dataset_id"], Job.kind == "parse")
            .order_by(Job.id.desc())
            .all()
        )
        soft = [j for j in parse_job if (j.result or {}).get("parse_failed")]
        assert len(soft) == 1 and "ConnectError" in soft[0].result["parse_failed"]

    # A delta sync does not retry (nothing changed on disk).
    _sync(S, world, _adapter())
    assert len(parser["calls"]) == 1

    # ── the parser is back: the full re-read heals the item ─────────────
    parser["answer"] = ("Recognised memo text about budgets", "parser-service", None)
    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(
            s, world["dataset"], adapter=_adapter(), full_state=True
        )
    drain_queue_sync(S)
    assert result["created"] == 0 and len(parser["calls"]) == 2
    items, embedded, failed = _state()
    assert embedded == {"a.md": 1, "memo.doc": 1} and failed == 0
    with S() as s:
        memo = items["memo.doc"]
        row = (
            s.query(ItemVersion)
            .filter(ItemVersion.item_id == memo.id, ItemVersion.version == memo.version)
            .one()
        )
        assert row.parser_id == "parser-service" and row.raw_ref == memo.raw_ref
        texts = [
            c.text
            for c in s.query(Chunk)
            .join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
            .filter(ChunkSet.item_id == memo.id)
        ]
        assert texts == ["Recognised memo text about budgets"]
    assert any("Recognised memo text" in t for call in fake_embedder for t in call)

    # ── parsed once: another full re-read does not call the parser ──────
    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(
            s, world["dataset"], adapter=_adapter(), full_state=True
        )
    drain_queue_sync(S)
    assert result["unchanged"] == 2 and len(parser["calls"]) == 2

    # ── an edit is new bytes: a new version, parsed again ───────────────
    import time as _time

    _time.sleep(0.01)
    (root / "memo.doc").write_bytes(b"\xd0\xcf\x11\xe0 edited legacy word bytes")
    parser["answer"] = ("Second edition of the memo", "parser-service", None)
    result = _sync(S, world, _adapter())
    assert result["modified"] == 1 and len(parser["calls"]) == 3
    items, embedded, failed = _state()
    assert items["memo.doc"].version == 2 and embedded["memo.doc"] == 1 and failed == 0
    with S() as s:
        texts = [
            c.text
            for c in s.query(Chunk)
            .join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
            .filter(
                ChunkSet.item_id == items["memo.doc"].id,
                ChunkSet.item_version == 2,
            )
        ]
        assert texts == ["Second edition of the memo"]


@needs_pg
def test_folder_door_image_files_embed_and_get_tile_sources(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    """ADR-081 phase 3: an image file in a watched folder is an image item.
    The embed step reads the LOCAL file (allowed only because the item's
    source is a file source and the path is under an allowed root) and
    embeds it through the media lane (caption lane stubbed); an in-place
    edit is a new version that is captioned again, never served the old
    vector; the tile job sees the image and the PDF as local sources."""
    import hashlib

    from shared.analysis import thumbnails as thumbs
    from shared.database.v2.models import Chunk, ChunkSet, Item, ItemEmbedding, Source
    from shared.ingest import steps

    root = tmp_path / "pictures"
    root.mkdir()
    (root / "a.md").write_text("notes about a harbour town")
    png_one = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
    (root / "harbour.png").write_bytes(png_one)
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state5"))

    world = _mk_world(engine, S, "folder", root, monkeypatch)
    world["dataset"].status = "processing"
    world["dataset"].settings = {"include_images": True}

    monkeypatch.setattr(
        steps, "_space_capabilities",
        lambda space, settings: {
            "images": "caption", "vision_provider": None, "chat_provider": "stub",
            "chat_model": "vision", "method": "caption", "reason": "stub",
        },
    )
    seen_images = []

    def _caption(caps, images):
        seen_images.extend(images)
        return [f"a photo of boats ({len(data)} bytes)" for data, _ in images]

    monkeypatch.setattr(steps, "_caption_images", _caption)

    import ingest_v2

    # No image lane (this harness's space: a text-only provider, no vision
    # chat model): image files are skipped with the reason, not turned into
    # items without a point.
    assert ingest_v2._image_policy(None, {"include_images": False}) == (False, ingest_v2.SKIP_IMAGE)
    monkeypatch.setattr(
        "shared.ingest.media.space_capabilities", lambda space, settings: {"images": "none"}
    )
    assert ingest_v2._image_policy(None, {"include_images": True}) == (
        False, ingest_v2.SKIP_IMAGE_NO_LANE,
    )
    monkeypatch.setattr(
        "shared.ingest.media.space_capabilities", lambda space, settings: {"images": "caption"}
    )
    assert ingest_v2._image_policy(None, {"include_images": True})[0] is True

    def _adapter():
        from live_sources.folder_adapter import FolderSourceAdapter

        return FolderSourceAdapter(
            dataset_id=world["dataset_id"],
            source_url=str(root),
            is_processable=lambda p: p.endswith((".md", ".png")),
        )

    result = _sync(S, world, _adapter())
    assert result["created"] == 2 and result["skipped_files"] == {}

    def _photo():
        with S() as s:
            item = (
                s.query(Item)
                .filter(Item.dataset_id == world["dataset_id"], Item.native_id == "harbour.png")
                .one()
            )
            chunks = (
                s.query(Chunk)
                .join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
                .filter(ChunkSet.item_id == item.id, ChunkSet.item_version == item.version)
                .all()
            )
            vectors = s.query(ItemEmbedding).filter(ItemEmbedding.item_id == item.id).count()
            s.expunge_all()
            return item, chunks, vectors

    item, chunks, vectors = _photo()
    assert item.modality == "image" and item.mime == "image/png"
    assert item.item_metadata["group"] == "image/png"
    [chunk] = chunks
    assert chunk.modality == "image"
    assert chunk.media_ref == f"file://{root / 'harbour.png'}"
    assert chunk.content_hash == hashlib.sha256(png_one).hexdigest()
    assert chunk.chunk_metadata["caption"].startswith("a photo of boats")
    assert vectors == 1                                   # the image is on the map
    assert seen_images == [(png_one, "image/png")]        # the real local read

    # The tile job's local sources: the image (and a PDF whose link is the
    # local file) — for file sources only.
    with S() as s:
        pdf = Item(
            dataset_id=world["dataset_id"], source_id=world["source_id"],
            native_id="paper.pdf", content_hash="0" * 64, mime="application/pdf",
            link=f"file://{root / 'paper.pdf'}",
        )
        s.add(pdf)
        s.commit()
        pdf_id = pdf.id
        assert thumbs._local_tile_items(s, world["dataset_id"]) == [
            (item.id, f"file://{root / 'harbour.png'}", "image/png"),
            (pdf_id, f"file://{root / 'paper.pdf'}", "application/pdf"),
        ]
        # The same rows under a non-file source yield nothing, and the embed
        # step refuses their file:// refs.
        src = s.get(Source, world["source_id"])
        src.adapter_type = "csv"
        s.commit()
        assert thumbs._local_tile_items(s, world["dataset_id"]) == []
        data, reason = steps._fetch_item_media(
            s, s.get(Item, item.id), f"file://{root / 'harbour.png'}"
        )
        assert data is None and "not fetched for this source" in reason
        src.adapter_type = "folder"
        s.delete(s.get(Item, pdf_id))
        s.commit()
        # A file source's ref outside the allowed roots is refused too.
        monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path / "elsewhere"))
        data, reason = steps._fetch_item_media(
            s, s.get(Item, item.id), f"file://{root / 'harbour.png'}"
        )
        assert data is None and "outside every allowed source root" in reason
        monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))

    # An unchanged image is not captioned again on a full re-read.
    from shared.ingest import drain_queue_sync

    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(
            s, world["dataset"], adapter=_adapter(), full_state=True
        )
    drain_queue_sync(S)
    assert result["unchanged"] == 2 and len(seen_images) == 1

    # Edited in place: same path, new bytes → a new version, captioned
    # again (the old vector is not reused), and its tile is named for a
    # redraw.
    import time as _time

    _time.sleep(0.01)
    png_two = b"\x89PNG\r\n\x1a\n" + b"\x02" * 80
    (root / "harbour.png").write_bytes(png_two)
    result = _sync(S, world, _adapter())
    assert result["modified"] == 1
    edited, chunks, vectors = _photo()
    assert edited.version == 2 and vectors == 1
    assert chunks[0].content_hash == hashlib.sha256(png_two).hexdigest()
    assert seen_images[-1] == (png_two, "image/png") and len(seen_images) == 2


@needs_pg
def test_paired_space_declaration_is_decided_only_while_nothing_is_embedded(
    engine, S, monkeypatch
):
    """The paired-lane marker (ADR-081): a Nomic text space declared where
    the Nomic vision backend runs records ``task_type='search_query'``. A
    never-embedded space is re-declared when the worker's environment
    differs from the door's; a frozen space is never touched."""
    import sqlalchemy as sa

    from shared.ingest import ensure_primary_space

    settings = {"embedding_provider": "ollama", "embedding_model": "nomic-embed-text"}

    def _new_dataset():
        with engine.begin() as conn:
            return conn.execute(
                sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
            ).scalar_one()

    # The door's process has no parser environment: declared plain.
    monkeypatch.delenv("OCR_PARSING", raising=False)
    monkeypatch.delenv("PARSER_VISION_EMBEDS", raising=False)
    ds = _new_dataset()
    with S() as s:
        space = ensure_primary_space(s, ds, settings)
        assert space.task_type is None and space.modality_coverage == ["text"]

    # The worker's process has it, and nothing is embedded yet: re-declared.
    monkeypatch.setenv("OCR_PARSING", "true")
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "true")
    with S() as s:
        space = ensure_primary_space(s, ds, settings)  # no heal: untouched
        assert space.task_type is None
        space = ensure_primary_space(s, ds, settings, heal_unfrozen=True)
        assert space.task_type == "search_query"
        assert space.modality_coverage == ["text", "image"]
        # Frozen with vectors: the declaration is final, whatever the env.
        space.dims = 768
        s.commit()
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "false")
    with S() as s:
        space = ensure_primary_space(s, ds, settings, heal_unfrozen=True)
        assert space.task_type == "search_query" and space.dims == 768

    # A new dataset where the backend runs is paired from the start; a
    # frozen plain Nomic space stays plain when the backend appears later.
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "true")
    ds2 = _new_dataset()
    with S() as s:
        assert ensure_primary_space(s, ds2, settings).task_type == "search_query"
        other = ensure_primary_space(
            s, _new_dataset(),
            {"embedding_provider": "openai", "embedding_model": "text-embedding-3-small"},
        )
        assert other.task_type is None
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "false")
    ds3 = _new_dataset()
    with S() as s:
        plain = ensure_primary_space(s, ds3, settings)
        plain.dims = 768
        s.commit()
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "true")
    with S() as s:
        assert ensure_primary_space(s, ds3, settings, heal_unfrozen=True).task_type is None


@needs_pg
def test_folder_door_paired_lane_places_images_and_survives_a_parser_outage(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    """The desktop default (Nomic text + the parser's Nomic vision
    embedder) end to end on the folder source: image files are delivered,
    embedded by the paired backend from the local file and placed; a parser
    outage is a per-image soft miss that never errors the dataset and that
    the full re-read heals."""
    from shared.database.v2.models import EmbeddingSpace, Item, ItemEmbedding, Job
    from shared.ingest import drain_queue_sync, media

    root = tmp_path / "album"
    root.mkdir()
    (root / "a.md").write_text("notes about a harbour town")
    one = b"\x89PNG\r\n\x1a\n" + b"\x01" * 30
    (root / "one.png").write_bytes(one)
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state6"))
    monkeypatch.setenv("OCR_PARSING", "true")
    monkeypatch.setenv("PARSER_VISION_EMBEDS", "true")

    world = _mk_world(engine, S, "folder", root, monkeypatch)
    world["dataset"].status = "processing"
    world["dataset"].settings = {"include_images": True}
    with S() as s:
        space = s.get(EmbeddingSpace, world["space_id"])
        space.provider, space.model = "ollama", "nomic-embed-text"
        space.task_type = media.PAIRED_TEXT_TASK
        s.commit()

    import ingest_v2

    monkeypatch.setattr(ingest_v2, "_parser_enabled", lambda: False)  # no .doc here anyway
    backend = {"up": True, "seen": []}

    def _post(images):
        if not backend["up"]:
            raise ConnectionError("parser service unreachable")
        backend["seen"].extend(data for data, _ in images)
        return [[float(len(data)), 2.0, 1.0] for data, _ in images]

    monkeypatch.setattr(media, "_post_parser_vision_batch", _post)

    def _adapter():
        from live_sources.folder_adapter import FolderSourceAdapter

        return FolderSourceAdapter(
            dataset_id=world["dataset_id"],
            source_url=str(root),
            is_processable=lambda p: p.endswith((".md", ".png")),
        )

    def _vectors():
        with S() as s:
            rows = (
                s.query(Item.native_id, ItemEmbedding.vector)
                .outerjoin(ItemEmbedding, ItemEmbedding.item_id == Item.id)
                .filter(Item.dataset_id == world["dataset_id"], Item.lifecycle == "active")
                .all()
            )
            failed = (
                s.query(Job)
                .filter(Job.dataset_id == world["dataset_id"], Job.state == "failed")
                .count()
            )
            return {n: (None if v is None else [float(x) for x in v]) for n, v in rows}, failed

    result = _sync(S, world, _adapter())
    assert result["created"] == 2 and result["skipped_files"] == {}
    vectors, failed = _vectors()
    assert failed == 0
    assert vectors["one.png"] == [float(len(one)), 2.0, 1.0]   # the vision vector
    assert vectors["a.md"] is not None
    assert backend["seen"] == [one]                             # the real local read

    # The parser goes down; a new image arrives.
    backend["up"] = False
    two = b"\x89PNG\r\n\x1a\n" + b"\x02" * 50
    (root / "two.png").write_bytes(two)
    result = _sync(S, world, _adapter())
    assert result["created"] == 1
    vectors, failed = _vectors()
    assert failed == 0 and vectors["two.png"] is None and vectors["one.png"] is not None

    # Back up: the full re-read heals the vector-less image only.
    backend["up"] = True
    with S() as s:
        ingest_v2.sync_dataset_to_v2(s, world["dataset"], adapter=_adapter(), full_state=True)
    drain_queue_sync(S)
    vectors, failed = _vectors()
    assert failed == 0 and vectors["two.png"] == [float(len(two)), 2.0, 1.0]
    assert backend["seen"] == [one, two]


@needs_pg
def test_apple_mail_door_maps_messages_and_follows_refiling(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    """ADR-082: an Apple Mail store as a live source. Each message is an
    item tagged with its mailbox; a message MOVED to another mailbox keeps
    its item and vector and takes the new tag; a flag change refreshes the
    metadata without re-embedding; a deleted message is retracted; a store
    that becomes unreadable fails the sync instead of emptying the map."""
    import shutil

    from shared.database.v2.models import Item, ItemEmbedding
    from tests.test_apple_mail import ACCOUNT, STORE_ID, emlx_bytes, message, put

    root = tmp_path / "Mail"
    root.mkdir()
    one = put(root, ["INBOX"], "1.emlx", emlx_bytes(message(subject="Budget", body="numbers for the year")))
    put(root, ["Archive", "projects"], "2.emlx", emlx_bytes(message(subject="Project paper", body="a draft of the paper")))
    put(root, ["Junk"], "3.emlx", emlx_bytes(message(subject="Win a prize", body="spam")))
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state7"))

    world = _mk_world(engine, S, "apple_mail", root, monkeypatch)
    world["dataset"].status = "processing"

    def _adapter():
        from live_sources.apple_mail_adapter import AppleMailSourceAdapter

        return AppleMailSourceAdapter(dataset_id=world["dataset_id"], source_url=str(root))

    def _items():
        with S() as s:
            rows = (
                s.query(Item)
                .filter(Item.dataset_id == world["dataset_id"], Item.lifecycle == "active")
                .all()
            )
            vectors = {
                i.id: s.query(ItemEmbedding).filter(ItemEmbedding.item_id == i.id).count()
                for i in rows
            }
            s.expunge_all()
            return {i.title: i for i in rows}, vectors

    result = _sync(S, world, _adapter())
    assert result["created"] == 2
    items, vectors = _items()
    assert set(items) == {"Budget", "Project paper"}          # Junk is not filed mail
    budget = items["Budget"]
    assert budget.item_metadata["group"] == "INBOX"
    assert items["Project paper"].item_metadata["mailbox"] == "Archive/projects"
    assert budget.item_metadata["sender_email"] == "ada@example.org"
    assert budget.mime == "message/rfc822" and budget.link == f"file://{one}"
    assert budget.event_date is not None and budget.event_date.year == 2026
    assert all(v == 1 for v in vectors.values())
    embed_calls = len(fake_embedder)

    # ── refiled: INBOX → Archive/projects (Mail renumbers the file) ────────
    import time as _time

    _time.sleep(0.01)
    data = open(one, "rb").read()
    os.remove(one)
    moved = put(root, ["Archive", "projects"], "9.emlx", data)
    result = _sync(S, world, _adapter())
    assert result["renamed"] == 1 and result["created"] == 0 and result["retracted"] == 0
    items, vectors = _items()
    same = items["Budget"]
    assert same.id == budget.id and same.version == 1       # the same item
    assert same.item_metadata["group"] == "projects"            # …with the new tag
    assert same.item_metadata["mailbox"] == "Archive/projects"
    assert same.link == f"file://{moved}"
    assert vectors[same.id] == 1 and len(fake_embedder) == embed_calls   # not re-embedded

    # ── read → flagged: Mail rewrites the file's plist, the text is the same
    _time.sleep(0.01)
    from utils import emlx as emlx_mod

    with open(moved, "wb") as fh:
        fh.write(emlx_bytes(
            message(subject="Budget", body="numbers for the year"),
            flags=emlx_mod.FLAG_READ | emlx_mod.FLAG_FLAGGED,
        ))
    result = _sync(S, world, _adapter())
    assert result["modified"] == 0 and result["refreshed"] == 1
    items, _ = _items()
    assert items["Budget"].item_metadata["flagged"] == "yes"
    assert len(fake_embedder) == embed_calls

    # ── the store becomes unreadable: the sync fails, the map is intact ─
    from live_sources import apple_mail_adapter as mod

    def _denied(path):
        raise PermissionError(1, "Operation not permitted", path)

    with monkeypatch.context() as m:
        m.setattr(mod, "apple_mail_store", _denied)
        with pytest.raises(RuntimeError, match="Full Disk Access"):
            _sync(S, world, _adapter())
    assert set(_items()[0]) == {"Budget", "Project paper"}

    # ── a mailbox deleted in Mail: its messages leave the map ───────────
    shutil.rmtree(os.path.join(str(root), "V10", ACCOUNT, "Archive.mbox", "projects.mbox", STORE_ID))
    put(root, ["INBOX"], "10.emlx", emlx_bytes(message(subject="New arrival", body="fresh mail")))
    result = _sync(S, world, _adapter())
    assert result["retracted"] == 2 and result["created"] == 1
    assert set(_items()[0]) == {"New arrival"}


@needs_pg
def test_folder_cleanup_never_touches_the_watched_tree(
    engine, S, tmp_path, monkeypatch
):
    root = tmp_path / "watched2"
    root.mkdir()
    (root / "keep.md").write_text("user data")
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "state2"))

    world = _mk_world(engine, S, "folder", root, monkeypatch)
    adapter = _folder_adapter(world, root)
    asyncio.run(adapter.ensure_ready())
    asyncio.run(adapter.fetch_changes_v2(None))
    assert os.path.isfile(adapter._manifest_path)

    adapter.cleanup()
    assert not os.path.isdir(adapter._state_dir)  # state gone
    assert (root / "keep.md").exists()            # user data untouched


# ─────────────────────────────────────────────────────────────────────
# Push door
# ─────────────────────────────────────────────────────────────────────

def _push_batch(adapter, items, batch_id=None):
    payload = {"items": items}
    if batch_id:
        payload["batch_id"] = batch_id
    return asyncio.run(adapter.ingest_batch(payload))


def _push_adapter(world):
    from live_sources.push_adapter import PushSourceAdapter

    return PushSourceAdapter(dataset_id=world["dataset_id"])


@needs_pg
def test_push_door_provided_vectors_never_call_the_provider(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    from shared.database.v2.models import Chunk, ChunkSet, Item, ItemEmbedding

    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "push"))
    world = _mk_world(engine, S, "push", "user-1", monkeypatch)

    adapter = _push_adapter(world)
    _push_batch(adapter, [
        {"dedupKey": "post-1", "text": "a reddit post about embeddings",
         "url": "https://r/1", "embedding": [1.0, 2.0, 3.0],
         "createdAt": 1700000000000,
         "authorMetadata": {"subredditPrefixed": "r/maps"}},
        {"dedupKey": "post-2", "text": "another post, different content",
         "url": "https://r/2", "embedding": [4.0, 5.0, 6.0]},
    ])

    result = _sync(S, world, adapter)
    assert result["created"] == 2
    assert result["quarantined"] == 0
    assert fake_embedder == []  # the provider was NEVER called

    with S() as s:
        items = {
            i.native_id: i
            for i in s.query(Item).filter(Item.dataset_id == world["dataset_id"])
        }
        assert set(items) == {"post-1", "post-2"}
        # Whole-chunk lane: exactly one text chunk per item, carrying the
        # provided vector; the item-level embedding IS that vector.
        for native_id, vec in (("post-1", [1.0, 2.0, 3.0]),
                               ("post-2", [4.0, 5.0, 6.0])):
            item = items[native_id]
            cs = (
                s.query(ChunkSet)
                .filter(ChunkSet.item_id == item.id,
                        ChunkSet.item_version == item.version)
                .one()
            )
            assert cs.strategy == "whole"
            text_chunks = [
                c for c in s.query(Chunk).filter(Chunk.chunk_set_id == cs.id)
                if c.modality == "text"
            ]
            assert len(text_chunks) == 1
            ie = (
                s.query(ItemEmbedding)
                .filter(ItemEmbedding.item_id == item.id)
                .one()
            )
            assert ie.vector == pytest.approx(vec)
        # Group metadata flows for the serving layer's group column.
        assert items["post-1"].item_metadata["group"] == "r/maps"


@needs_pg
def test_push_door_soft_delete_retracts_and_mismatch_quarantines(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    from shared.database.v2.models import Item

    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "push2"))
    world = _mk_world(engine, S, "push", "user-2", monkeypatch)

    adapter = _push_adapter(world)
    _push_batch(adapter, [
        {"dedupKey": "p1", "text": "keeper post", "embedding": [1.0, 1.0, 1.0]},
        {"dedupKey": "p2", "text": "doomed post", "embedding": [2.0, 2.0, 2.0]},
    ])
    result = _sync(S, world, adapter)
    assert result["created"] == 2  # freezes the space at 3 dims

    # Soft delete + a mismatched-dims item in the next batch.
    _push_batch(adapter, [
        {"dedupKey": "p2", "activeCollected": False},
        {"dedupKey": "p3", "text": "wrong dims post",
         "embedding": [1.0, 2.0, 3.0, 4.0]},
    ])
    result = _sync(S, world, adapter)
    assert result["retracted"] == 1
    assert result["quarantined"] == 1
    assert fake_embedder == []  # quarantine, never provider fallback

    with S() as s:
        by_native = {
            i.native_id: i.lifecycle
            for i in s.query(Item).filter(Item.dataset_id == world["dataset_id"])
        }
        assert by_native == {"p1": "active", "p2": "retracted"}  # no p3


@needs_pg
def test_push_door_is_at_least_once_across_a_crashed_drain(
    engine, S, tmp_path, monkeypatch, fake_embedder
):
    """The legacy gap: fetch moves pending→processed, then the process dies
    before the DB commit — that batch was lost forever. fetch_changes_v2
    re-enumerates every batch newer than the caller's token, so the retry
    re-delivers it."""
    from shared.database.v2.models import Item

    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path / "push3"))
    world = _mk_world(engine, S, "push", "user-3", monkeypatch)

    adapter = _push_adapter(world)
    _push_batch(adapter, [
        {"dedupKey": "x1", "text": "batch content", "embedding": [1.0, 0.0, 0.0]},
    ])

    # Crash simulation: the drain runs (pending → processed) but nothing
    # downstream commits and the token never persists.
    cs = asyncio.run(adapter.fetch_changes_v2(None))
    assert cs.new_files == ["x1"]
    assert os.listdir(adapter.pending_dir) == []  # moved

    # Retry from the un-advanced token: the batch re-delivers.
    result = _sync(S, world, adapter)
    assert result["created"] == 1
    with S() as s:
        assert (
            s.query(Item)
            .filter(Item.dataset_id == world["dataset_id"],
                    Item.native_id == "x1", Item.lifecycle == "active")
            .count()
            == 1
        )

    # And once the token HAS advanced, old batches stay acknowledged.
    result = _sync(S, world, adapter)
    assert result.get("changes", 0) == 0 or result.get("unchanged", 0) >= 0
    token = world["dataset"].last_synced_sha
    cs = asyncio.run(adapter.fetch_changes_v2(token))
    assert cs.is_empty()


# ─────────────────────────────────────────────────────────────────────
# Google Drive door (Drive REST stubbed; manifest/diff logic real)
# ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def fake_drive(monkeypatch, tmp_path):
    """Serve the adapter's listing + download from an in-test dict, leaving
    every other code path (manifest diff, renames, recovery) real."""
    from live_sources import google_drive_adapter as mod

    state = {"entries": {}}  # fid → {filename, version, name, content}

    def _list(self):
        return [
            {"id": fid, "filename": e["filename"], "version": e["version"],
             "name": e["filename"]}
            for fid, e in state["entries"].items()
        ]

    def _download(self, entry, dest_abs):
        os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
        with open(dest_abs, "w") as f:
            f.write(state["entries"][entry["id"]]["content"])

    monkeypatch.setattr(mod.GDriveSourceAdapter, "_list_folder_blocking", _list)
    monkeypatch.setattr(mod.GDriveSourceAdapter, "_download_blocking", _download)
    return state


def _gdrive_adapter(world):
    from live_sources.google_drive_adapter import GDriveSourceAdapter

    return GDriveSourceAdapter(
        dataset_id=world["dataset_id"],
        source_url="https://drive.google.com/drive/folders/FAKEFOLDERID",
        refresh_token=None,
        is_processable=lambda p: p.endswith((".md", ".txt")),
    )


@needs_pg
def test_gdrive_door_first_sync_deltas_and_rename(
    engine, S, tmp_path, monkeypatch, fake_drive, fake_embedder
):
    from shared.database.v2.models import Item

    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "trees"))
    world = _mk_world(engine, S, "gdrive", "https://drive.google.com/drive/folders/FAKEFOLDERID", monkeypatch)
    world["dataset"].status = "processing"

    fake_drive["entries"] = {
        "fid1": {"filename": "doc-a.md", "version": "1",
                 "content": "drive document alpha content"},
        "fid2": {"filename": "doc-b.txt", "version": "1",
                 "content": "drive document beta content"},
    }

    # First sync: ensure_ready pre-downloads and writes the manifest; the
    # v2 fetch must STILL deliver everything (full-state recovery) — the
    # legacy fetch would return an empty diff here and ingest nothing.
    adapter = _gdrive_adapter(world)
    asyncio.run(adapter.ensure_ready())
    result = _sync(S, world, adapter)
    assert result["created"] == 2

    with S() as s:
        natives = {
            i.native_id
            for i in s.query(Item).filter(
                Item.dataset_id == world["dataset_id"],
                Item.lifecycle == "active",
            )
        }
    assert natives == {"fid1/doc-a.md", "fid2/doc-b.txt"}

    # Delta: content change bumps the version.
    fake_drive["entries"]["fid1"]["version"] = "2"
    fake_drive["entries"]["fid1"]["content"] = "drive document alpha EDITED"
    result = _sync(S, world, _gdrive_adapter(world))
    assert result["modified"] == 1 and result["created"] == 0

    # Rename: same fid, new filename → old path retracted, content relinks
    # via the hash rescue (rename+edit would decompose honestly).
    fake_drive["entries"]["fid2"]["filename"] = "doc-b-renamed.txt"
    fake_drive["entries"]["fid2"]["version"] = "3"
    result = _sync(S, world, _gdrive_adapter(world))
    assert result["renamed"] == 1
    assert result["retracted"] == 0

    with S() as s:
        active = {
            i.native_id
            for i in s.query(Item).filter(
                Item.dataset_id == world["dataset_id"],
                Item.lifecycle == "active",
            )
        }
    assert active == {"fid1/doc-a.md", "fid2/doc-b-renamed.txt"}

    # Deletion.
    del fake_drive["entries"]["fid1"]
    result = _sync(S, world, _gdrive_adapter(world))
    assert result["retracted"] == 1

    # Token-mismatch recovery: lost token → full state, no-op re-delivery.
    world["dataset"].last_synced_sha = "bogus-token"
    result = _sync(S, world, _gdrive_adapter(world))
    assert result["created"] == 0 and result["unchanged"] == 1
