"""Phase 2 front door: multi-field items (spec §2.3) + CSV door.

Same harness as test_redesign_p2_ingest: real queue + real handlers against
a live pgvector Postgres, only the provider call faked.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)


# ─────────────────────────────────────────────────────────────────────
# csv_door unit tests (no DB)
# ─────────────────────────────────────────────────────────────────────

ROWS = [
    {
        "Project Title": "Latent Lab",
        "Description": "An AI-powered knowledge exploration engine " * 8,
        "Header Image": "https://img.example/ll.png",
        "URL": "https://example.com/projects/latent-lab",
        "Started": "2023-04-01",
        "Group": "Example Group",
        "Long Notes": "Extended narrative about the project's origins " * 10,
        "Team Size": "4",
    },
    {
        "Project Title": "Other Project",
        "Description": "Something else entirely " * 12,
        "Header Image": "",
        "URL": "https://example.com/projects/other",
        "Started": "2022-01-15",
        "Group": "Example Group",
        "Long Notes": "",
        "Team Size": "2",
    },
]

FIELD_MAP = {
    "title": "Project Title",
    "text": "Description",
    "image": "Header Image",
    "link": "URL",
    "date": "Started",
    "group": "Group",
}


def test_resolve_content_columns_auto_detects_long_text():
    from shared.ingest import resolve_content_columns

    cols = resolve_content_columns(ROWS, FIELD_MAP)
    # title + text first, then long unmapped columns; structural and short
    # columns excluded.
    assert cols == ["Project Title", "Description", "Long Notes"]


def test_build_deliveries_parts_metadata_and_identity():
    from shared.ingest import build_deliveries

    deliveries = build_deliveries(ROWS, FIELD_MAP)
    assert len(deliveries) == 2

    d = deliveries[0]
    assert d.native_id == "link:https://example.com/projects/latent-lab"
    fields = [(p.field, p.modality) for p in d.parts]
    assert fields == [
        ("Project Title", "text"),
        ("Description", "text"),
        ("Long Notes", "text"),
        ("Header Image", "image"),
    ]
    assert d.parts[-1].media_ref == "https://img.example/ll.png"
    assert d.title == "Latent Lab"
    assert d.event_date is not None and d.event_date.year == 2023
    # Content columns excluded from metadata; structural/short kept.
    assert "Description" not in (d.metadata or {})
    assert d.metadata["Group"] == "Example Group"
    assert d.metadata["Team Size"] == "4"

    # Row 2 has an empty image cell → no media part.
    assert all(p.modality == "text" for p in deliveries[1].parts)


def test_build_deliveries_key_column_and_hash_fallback():
    from shared.ingest import build_deliveries

    by_key = build_deliveries(ROWS, FIELD_MAP, key_column="Project Title")
    assert by_key[0].native_id == "key:Latent Lab"

    no_link_map = {k: v for k, v in FIELD_MAP.items() if k != "link"}
    hashed = build_deliveries(ROWS, no_link_map)
    assert hashed[0].native_id.startswith("row:")
    # Same row → same identity (stable across re-uploads).
    hashed_again = build_deliveries(ROWS, no_link_map)
    assert hashed[0].native_id == hashed_again[0].native_id


def test_content_hash_changes_only_with_changed_part():
    from shared.ingest import build_deliveries

    base = build_deliveries(ROWS, FIELD_MAP)[0].resolved_hash()
    edited_rows = [dict(ROWS[0]), dict(ROWS[1])]
    edited_rows[0]["Description"] = "totally new description " * 10
    edited = build_deliveries(edited_rows, FIELD_MAP)[0].resolved_hash()
    assert base != edited

    same = build_deliveries([dict(ROWS[0]), dict(ROWS[1])], FIELD_MAP)[0]
    assert same.resolved_hash() == base


# ─────────────────────────────────────────────────────────────────────
# Postgres-backed: fields strategy + per-field reuse end-to-end
# ─────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def engine():
    if not TEST_DB_URL:
        pytest.skip("TEST_DATABASE_URL not set")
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
        return [[float(len(t) % 7), float(len(t.split())), 1.0] for t in texts]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)
    return calls


@pytest.fixture()
def world(engine, S):
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    with engine.begin() as conn:
        dataset_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=dataset_id, adapter_type="upload")
        space = EmbeddingSpace(
            dataset_id=dataset_id, provider="test", model="fake-3d", dims=0
        )
        s.add_all([src, space])
        s.commit()
        return {"dataset_id": dataset_id, "source_id": src.id, "space_id": space.id}


def _ingest_rows(S, world, rows, field_map=None):
    from shared.ingest import build_deliveries, ingest_batch_sync

    deliveries = build_deliveries(rows, field_map or FIELD_MAP)
    return ingest_batch_sync(
        S, world["source_id"], deliveries, world["space_id"], snapshot=True
    )


@needs_pg
def test_fields_strategy_end_to_end(S, world, fake_embedder):
    from shared.database.v2.models import (
        Chunk,
        ChunkEmbedding,
        ChunkSet,
        Item,
        ItemEmbedding,
    )

    result = _ingest_rows(S, world, ROWS)
    assert len(result.created) == 2

    with S() as s:
        item = (
            s.query(Item)
            .filter(
                Item.source_id == world["source_id"],
                Item.title == "Latent Lab",
            )
            .one()
        )
        cs = s.query(ChunkSet).filter(ChunkSet.item_id == item.id).one()
        assert cs.strategy == "fields"
        chunks = (
            s.query(Chunk)
            .filter(Chunk.chunk_set_id == cs.id)
            .order_by(Chunk.ordinal)
            .all()
        )
        by_field = {}
        for c in chunks:
            by_field.setdefault(c.span["field"], []).append(c)
        assert set(by_field) == {
            "Project Title", "Description", "Long Notes", "Header Image",
        }
        # The image column is a media chunk: present, field-tagged, not text.
        img = by_field["Header Image"][0]
        assert img.modality == "image"
        assert img.media_ref == "https://img.example/ll.png"
        assert img.text is None

        # Every text field-chunk has its own embedding row (per-column
        # embedding representation per row); the media chunk has none yet.
        text_ids = [c.id for f, cl in by_field.items() for c in cl if c.modality == "text"]
        embedded = (
            s.query(ChunkEmbedding)
            .filter(ChunkEmbedding.chunk_id.in_(text_ids))
            .count()
        )
        assert embedded == len(text_ids) >= 3
        assert (
            s.query(ChunkEmbedding).filter(ChunkEmbedding.chunk_id == img.id).count()
            == 0
        )
        # Doc-level aggregate exists.
        assert (
            s.query(ItemEmbedding).filter(ItemEmbedding.item_id == item.id).count()
            == 1
        )


@needs_pg
def test_sibling_field_edit_reembeds_only_that_field(S, world, fake_embedder):
    _ingest_rows(S, world, ROWS)
    calls_before = len(fake_embedder)

    edited = [dict(ROWS[0]), dict(ROWS[1])]
    edited[0]["Project Title"] = "Latent Lab Renamed"  # title changes …
    # … Description and Long Notes stay identical.
    result = _ingest_rows(S, world, edited)
    assert len(result.modified) == 1

    new_calls = fake_embedder[calls_before:]
    embedded_texts = [t for call in new_calls for t in call]
    # Provider was charged for exactly the changed field.
    assert embedded_texts == ["Latent Lab Renamed"]


@needs_pg
def test_identical_field_values_across_rows_embed_once(S, world, fake_embedder):
    rows = [
        {
            "Project Title": "P1",
            "Description": "shared boilerplate description " * 8,
            "Header Image": "",
            "URL": "https://x/1",
            "Started": "",
            "Group": "g",
            "Long Notes": "",
            "Team Size": "1",
        },
        {
            "Project Title": "P2",
            "Description": "shared boilerplate description " * 8,
            "Header Image": "",
            "URL": "https://x/2",
            "Started": "",
            "Group": "g",
            "Long Notes": "",
            "Team Size": "1",
        },
    ]
    _ingest_rows(S, world, rows)
    embedded_texts = [t for call in fake_embedder for t in call]
    # The identical description crossed the provider exactly once; both rows
    # still have their own chunk_embedding row for it.
    assert sum(1 for t in embedded_texts if t.startswith("shared boilerplate")) == 1

    from shared.database.v2.models import Chunk, ChunkEmbedding

    with S() as s:
        desc_chunks = (
            s.query(Chunk)
            .filter(Chunk.text.like("shared boilerplate%"))
            .all()
        )
        assert len(desc_chunks) == 2
        for c in desc_chunks:
            assert (
                s.query(ChunkEmbedding)
                .filter(ChunkEmbedding.chunk_id == c.id)
                .count()
                == 1
            )


@needs_pg
def test_superseded_sets_are_gcd_after_reuse(S, world, fake_embedder):
    from shared.database.v2.models import ChunkSet, Item

    _ingest_rows(S, world, ROWS)
    edited = [dict(ROWS[0]), dict(ROWS[1])]
    edited[0]["Description"] = "brand new description " * 10
    _ingest_rows(S, world, edited)

    with S() as s:
        item = (
            s.query(Item)
            .filter(Item.source_id == world["source_id"], Item.title == "Latent Lab")
            .one()
        )
        sets = s.query(ChunkSet).filter(ChunkSet.item_id == item.id).all()
        # Only the current version's set remains after item_embed GC.
        assert len(sets) == 1
        assert sets[0].item_version == item.version == 2
        assert sets[0].status == "active"


@needs_pg
def test_finalize_ingest_flips_status_after_dag_drains(S, world, fake_embedder, monkeypatch):
    """The full v2 front-door flow: deliveries → upsert → finalize job gated
    on the whole DAG → status flip + ingest_complete event."""
    from shared.database.v2.models import DatasetEvent
    from shared.ingest import build_deliveries, drain_queue_sync, upsert_batch
    from shared.ingest import steps
    from shared.jobs import enqueue

    status_calls = []
    monkeypatch.setattr(
        steps, "_set_dataset_status", lambda ds, st: status_calls.append((ds, st))
    )

    from shared.database.v2.models import Source

    deliveries = build_deliveries(ROWS, FIELD_MAP)
    with S() as s:
        source = s.get(Source, world["source_id"])
        result = upsert_batch(s, source, deliveries, world["space_id"], snapshot=True)
        enqueue(
            s,
            "finalize_ingest",
            dataset_id=world["dataset_id"],
            payload={"dataset_id": world["dataset_id"], "batch": "initial"},
            key_inputs={"dataset_id": world["dataset_id"], "batch": "initial"},
            depends_on=result.jobs,
            force=True,
        )

    drain_queue_sync(S)

    assert status_calls == [(world["dataset_id"], "complete")]
    with S() as s:
        events = (
            s.query(DatasetEvent)
            .filter(DatasetEvent.dataset_id == world["dataset_id"])
            .order_by(DatasetEvent.seq)
            .all()
        )
        types = [e.type for e in events]
        assert types[-1] == "ingest_complete"
        assert "items_changed" in types
