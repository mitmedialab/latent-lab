"""Phase 2 ingest core: diff semantics + DAG end-to-end.

Runs the real queue + real handlers in-process against a live pgvector
Postgres (TEST_DATABASE_URL), with only the provider call monkeypatched.
Covers the legs the legacy system lacked: modified re-ingest, rename
preservation, snapshot retraction, unchanged no-op, and the space
signature lock.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)

pytestmark = needs_pg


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
    """Deterministic 4-dim embedder + call recorder."""
    calls = []

    def _fake(space, texts):
        calls.append(list(texts))
        return [
            [float(len(t) % 7), float(len(t.split())), 1.0, 0.5] for t in texts
        ]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)
    return calls


@pytest.fixture()
def world(engine, S):
    """A dataset + upload source + frozen space."""
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    with engine.begin() as conn:
        dataset_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=dataset_id, adapter_type="upload")
        space = EmbeddingSpace(
            dataset_id=dataset_id, provider="test", model="fake-4d", dims=0
        )
        s.add_all([src, space])
        s.commit()
        return {"dataset_id": dataset_id, "source_id": src.id, "space_id": space.id}


def _deliver(S, world, rows, snapshot=True):
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [
        ItemDelivery(native_id=nid, text=text, title=nid) for nid, text in rows
    ]
    return ingest_batch_sync(
        S, world["source_id"], deliveries, world["space_id"], snapshot=snapshot
    )


BATCH_V1 = [
    ("doc-a", "alpha beta gamma delta epsilon"),
    ("doc-b", "the quick brown fox jumps over the lazy dog"),
    ("doc-c", "one two three"),
]


def test_initial_ingest_builds_everything(S, world, fake_embedder):
    from shared.database.v2.models import (
        Chunk,
        ChunkEmbedding,
        DatasetEvent,
        EmbeddingSpace,
        Item,
        ItemEmbedding,
    )

    result = _deliver(S, world, BATCH_V1)
    assert len(result.created) == 3
    assert not result.modified and not result.retracted and not result.renamed

    with S() as s:
        items = s.query(Item).filter(Item.dataset_id == world["dataset_id"]).all()
        assert {i.native_id for i in items} == {"doc-a", "doc-b", "doc-c"}
        assert all(i.version == 1 and i.lifecycle == "active" for i in items)
        assert all(len(i.content_hash) == 64 for i in items)

        chunks = s.query(Chunk).count()
        assert chunks == 3  # short docs → one chunk each
        assert s.query(ChunkEmbedding).count() == 3
        assert s.query(ItemEmbedding).count() == 3

        # First batch froze the space signature.
        space = s.get(EmbeddingSpace, world["space_id"])
        assert space.dims == 4
        assert space.signature["dims"] == 4

        events = s.query(DatasetEvent).filter_by(dataset_id=world["dataset_id"]).all()
        assert any(e.type == "items_changed" for e in events)


def test_redelivery_is_a_complete_noop(S, world, fake_embedder):
    _deliver(S, world, BATCH_V1)
    calls_before = len(fake_embedder)

    result = _deliver(S, world, BATCH_V1)
    assert len(result.unchanged) == 3
    assert not result.created and not result.modified and not result.retracted
    assert result.jobs == []                      # nothing enqueued
    assert len(fake_embedder) == calls_before     # zero provider spend


def test_modified_item_reprocesses_only_itself(S, world, fake_embedder):
    from shared.database.v2.models import Item, ItemVersion

    _deliver(S, world, BATCH_V1)
    calls_before = len(fake_embedder)

    changed = [
        ("doc-a", "alpha beta gamma delta epsilon ZETA"),  # modified
        ("doc-b", BATCH_V1[1][1]),                          # unchanged
        ("doc-c", BATCH_V1[2][1]),                          # unchanged
    ]
    result = _deliver(S, world, changed)
    assert len(result.modified) == 1 and len(result.unchanged) == 2

    # Exactly one embed call, for exactly the modified doc's chunk.
    new_calls = fake_embedder[calls_before:]
    assert len(new_calls) == 1
    assert "ZETA" in new_calls[0][0]

    with S() as s:
        item = (
            s.query(Item)
            .filter(Item.source_id == world["source_id"], Item.native_id == "doc-a")
            .one()
        )
        assert item.version == 2
        versions = (
            s.query(ItemVersion).filter(ItemVersion.item_id == item.id).count()
        )
        assert versions == 2


def test_snapshot_retraction_cleans_derived_rows(S, world, fake_embedder):
    from shared.database.v2.models import Chunk, ChunkSet, Item, ItemEmbedding

    _deliver(S, world, BATCH_V1)
    result = _deliver(S, world, BATCH_V1[:2])  # doc-c missing from snapshot
    assert len(result.retracted) == 1

    with S() as s:
        item = (
            s.query(Item)
            .filter(Item.source_id == world["source_id"], Item.native_id == "doc-c")
            .one()
        )
        assert item.lifecycle == "retracted"
        assert (
            s.query(ChunkSet).filter(ChunkSet.item_id == item.id).count() == 0
        )
        assert (
            s.query(ItemEmbedding).filter(ItemEmbedding.item_id == item.id).count()
            == 0
        )
        # Other items untouched (scoped to this test's dataset).
        remaining = (
            s.query(Chunk)
            .join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
            .join(Item, ChunkSet.item_id == Item.id)
            .filter(Item.source_id == world["source_id"])
            .count()
        )
        assert remaining == 2


def test_rename_preserves_derived_rows_with_zero_recompute(S, world, fake_embedder):
    from shared.database.v2.models import Chunk, ChunkEmbedding, ChunkSet, Item

    _deliver(S, world, BATCH_V1)
    calls_before = len(fake_embedder)

    renamed = [
        ("doc-a-renamed", BATCH_V1[0][1]),  # same content, new native id
        ("doc-b", BATCH_V1[1][1]),
        ("doc-c", BATCH_V1[2][1]),
    ]
    result = _deliver(S, world, renamed)
    assert len(result.renamed) == 1
    assert not result.retracted and not result.created

    assert len(fake_embedder) == calls_before  # zero recompute

    with S() as s:
        item = (
            s.query(Item)
            .filter(
                Item.source_id == world["source_id"],
                Item.native_id == "doc-a-renamed",
            )
            .one()
        )
        assert item.lifecycle == "active" and item.version == 1
        intact = (
            s.query(ChunkEmbedding)
            .join(Chunk, ChunkEmbedding.chunk_id == Chunk.id)
            .join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
            .join(Item, ChunkSet.item_id == Item.id)
            .filter(Item.source_id == world["source_id"])
            .count()
        )
        assert intact == 3  # all embeddings intact


def test_rename_plus_edit_decomposes_into_retract_and_create(S, world, fake_embedder):
    from shared.database.v2.models import Item

    _deliver(S, world, BATCH_V1)
    moved_and_edited = [
        ("doc-a-moved", BATCH_V1[0][1] + " EDITED"),
        ("doc-b", BATCH_V1[1][1]),
        ("doc-c", BATCH_V1[2][1]),
    ]
    result = _deliver(S, world, moved_and_edited)
    # Different hash → honest decomposition (content delta is not lost).
    assert len(result.created) == 1 and len(result.retracted) == 1

    with S() as s:
        new = (
            s.query(Item)
            .filter(
                Item.source_id == world["source_id"], Item.native_id == "doc-a-moved"
            )
            .one()
        )
        assert "EDITED" not in (new.title or "")  # title is native id here
        assert new.version == 1 and new.lifecycle == "active"


def test_retracted_item_redelivery_reactivates(S, world, fake_embedder):
    from shared.database.v2.models import Item, ItemEmbedding

    _deliver(S, world, BATCH_V1)
    _deliver(S, world, BATCH_V1[:2])          # retract doc-c
    result = _deliver(S, world, BATCH_V1)     # deliver it again
    assert len(result.modified) == 1          # reactivation path

    with S() as s:
        item = (
            s.query(Item)
            .filter(Item.source_id == world["source_id"], Item.native_id == "doc-c")
            .one()
        )
        assert item.lifecycle == "active" and item.version == 2
        assert (
            s.query(ItemEmbedding).filter(ItemEmbedding.item_id == item.id).count()
            == 1
        )


def test_long_document_chunks_with_overlap_and_spans(S, world, fake_embedder):
    from shared.database.v2.models import Chunk, ChunkSet, Item

    words = " ".join(f"w{i}" for i in range(700))
    from shared.ingest import ItemDelivery, ingest_batch_sync

    ingest_batch_sync(
        S,
        world["source_id"],
        [ItemDelivery(native_id="long-doc", text=words)],
        world["space_id"],
        chunk_params={"target_words": 300, "overlap_words": 30},
    )
    with S() as s:
        item = (
            s.query(Item)
            .filter(Item.source_id == world["source_id"], Item.native_id == "long-doc")
            .one()
        )
        cs = s.query(ChunkSet).filter(ChunkSet.item_id == item.id).one()
        chunks = (
            s.query(Chunk)
            .filter(Chunk.chunk_set_id == cs.id)
            .order_by(Chunk.ordinal)
            .all()
        )
        assert len(chunks) == 3  # 700 words @ 300/30 → starts at 0, 270, 540
        assert [c.ordinal for c in chunks] == [0, 1, 2]
        # Spans reconstruct the source text (with overlap).
        for c in chunks:
            assert words[c.span["char_start"]:c.span["char_end"]] == c.text
        # Overlap: chunk 1 starts before chunk 0 ends.
        assert chunks[1].span["char_start"] < chunks[0].span["char_end"]


def test_space_signature_lock_rejects_mismatched_dims(S, world, monkeypatch):
    from shared.database.v2.models import Job
    from shared.ingest import steps

    def three_dim(space, texts):
        return [[1.0, 2.0, 3.0] for _ in texts]

    def five_dim(space, texts):
        return [[1.0, 2.0, 3.0, 4.0, 5.0] for _ in texts]

    monkeypatch.setattr(steps, "_embed_texts", three_dim)
    _deliver(S, world, [("d1", "first document")])

    monkeypatch.setattr(steps, "_embed_texts", five_dim)
    _deliver(S, world, [("d1", "first document"), ("d2", "second document")],
             snapshot=False)

    with S() as s:
        # The mismatched embed job must not have written anything and must be
        # retrying/failed with the signature error recorded.
        bad = (
            s.query(Job)
            .filter(Job.kind == "embed", Job.error.isnot(None))
            .order_by(Job.id.desc())
            .first()
        )
        assert bad is not None
        assert "locked to 3 dims" in bad.error


@needs_pg
def test_duplicate_native_ids_in_one_batch_collapse_to_first(S, world, fake_embedder):
    from shared.database.v2.models import Item
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [
        ItemDelivery(native_id="dup", text="first version wins"),
        ItemDelivery(native_id="dup", text="second version ignored"),
        ItemDelivery(native_id="other", text="unrelated"),
    ]
    result = ingest_batch_sync(S, world["source_id"], deliveries, world["space_id"])
    assert len(result.created) == 2  # dup collapsed, not crashed

    with S() as s:
        item = (
            s.query(Item)
            .filter(Item.source_id == world["source_id"], Item.native_id == "dup")
            .one()
        )
        from shared.ingest.hashing import content_hash_text
        from shared.ingest.engine import ContentPart

        first_hash = ItemDelivery(native_id="dup", text="first version wins").resolved_hash()
        assert item.content_hash == first_hash


@needs_pg
def test_delivery_without_content_raises(S, world):
    from shared.ingest import ItemDelivery

    with pytest.raises(ValueError):
        ItemDelivery(native_id="empty").resolved_hash()


@needs_pg
def test_ensure_primary_space_freezes_and_is_idempotent(S, world, monkeypatch):
    from shared.database.v2.models import EmbeddingSpace
    from shared.ingest import ensure_primary_space

    import sqlalchemy as sa

    # A fresh dataset with no space yet.
    with S() as s:
        new_ds = s.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
        s.commit()

    # Explicit dataset settings win outright — the resolver is not consulted.
    with S() as s:
        space = ensure_primary_space(
            s, new_ds, {"embedding_provider": "cohere", "embedding_model": "embed-v4"}
        )
        assert (space.provider, space.model, space.dims) == ("cohere", "embed-v4", 0)
        space_id = space.id

    # Second call returns the SAME frozen space even if settings changed —
    # the model lock survives later setting edits.
    with S() as s:
        again = ensure_primary_space(
            s, new_ds, {"embedding_provider": "openai", "embedding_model": "other"}
        )
        assert again.id == space_id
        assert again.provider == "cohere"

    # No settings and no resolvable deployment default → loud failure.
    with S() as s:
        another_ds = s.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
        s.commit()
    import shared.ingest.spaces as spaces_mod

    def _unresolvable():
        return ""

    monkeypatch.setattr(
        "shared.ai_client.settings.get_embedding_provider", _unresolvable
    )
    monkeypatch.setattr(
        "shared.ai_client.settings.get_embedding_model_name", _unresolvable
    )
    with S() as s:
        with pytest.raises(RuntimeError):
            ensure_primary_space(s, another_ds, {})
