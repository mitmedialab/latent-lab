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


# ─────────────────────────────────────────────────────────────────────
# Media lane (ADR-080): image chunks through the embed step
# ─────────────────────────────────────────────────────────────────────


@pytest.fixture()
def media_lane(monkeypatch, fake_embedder):
    """A native image lane with every external edge stubbed: the dataset's
    settings (``state["settings"]``), the capability resolver
    (``state["caps"]``), the fetcher (refs containing ``broken`` fail) and
    the image embedder (4-dim, derived from the bytes, calls recorded)."""
    from shared.ingest import steps

    state = {
        "settings": {},
        "caps": {"images": "native", "vision_provider": None, "chat_provider": None, "chat_model": None, "method": "vision", "reason": "stub"},
        "fetches": [],
        "embeds": [],
        "captions": [],
        "texts": fake_embedder,
    }

    def _fetch(ref):
        state["fetches"].append(ref)
        if "broken" in ref:
            return None, "HTTP 404"
        return ref.encode(), "image/png"

    def _embed(space, caps, images):
        state["embeds"].append([img[0].decode() for img in images])
        return [[9.0, float(len(data) % 7), 0.0, 0.25] for data, _ in images]

    def _caption(caps, images):
        state["captions"].append([img[0].decode() for img in images])
        return [f"a picture from {img[0].decode().rsplit('/', 1)[-1]}" for img in images]

    monkeypatch.setattr(steps, "_dataset_settings", lambda session, dataset_id: dict(state["settings"]))
    monkeypatch.setattr(steps, "_space_capabilities", lambda space, settings: dict(state["caps"]))
    monkeypatch.setattr(steps, "_fetch_media", _fetch)
    monkeypatch.setattr(steps, "_embed_images", _embed)
    monkeypatch.setattr(steps, "_caption_images", _caption)
    return state


def _deliver_parts(S, world, rows, snapshot=True):
    """rows: (native_id, text | None, image_ref | None)."""
    from shared.ingest import ContentPart, ItemDelivery, ingest_batch_sync

    deliveries = []
    for nid, text, image in rows:
        parts = []
        if text:
            parts.append(ContentPart(field="text", text=text))
        if image:
            parts.append(ContentPart(field="image", media_ref=image, modality="image"))
        deliveries.append(ItemDelivery(native_id=nid, parts=parts, title=nid))
    return ingest_batch_sync(S, world["source_id"], deliveries, world["space_id"], snapshot=snapshot)


def _item(S, world, native_id):
    from shared.database.v2.models import Item

    with S() as s:
        return (
            s.query(Item)
            .filter(Item.source_id == world["source_id"], Item.native_id == native_id)
            .one()
        )


def _embed_results(S, world):
    """{native_id: latest embed job result} for the world's dataset."""
    from shared.database.v2.models import Item, Job

    with S() as s:
        by_id = {i.id: i.native_id for i in s.query(Item).filter(Item.dataset_id == world["dataset_id"])}
        out = {}
        for job in (
            s.query(Job)
            .filter(Job.dataset_id == world["dataset_id"], Job.kind == "embed")
            .order_by(Job.id)
        ):
            out[by_id.get(job.payload["item_id"])] = job.result
        return out


def _item_embedding(S, world, native_id):
    from shared.database.v2.models import ItemEmbedding

    item = _item(S, world, native_id)
    with S() as s:
        return (
            s.query(ItemEmbedding)
            .filter(ItemEmbedding.item_id == item.id, ItemEmbedding.space_id == world["space_id"])
            .first()
        )


def _chunk_vectors(S, world, native_id):
    """{modality: [vectors]} of the item's current chunk set."""
    from shared.database.v2.models import Chunk, ChunkEmbedding, ChunkSet

    item = _item(S, world, native_id)
    with S() as s:
        rows = (
            s.query(Chunk, ChunkEmbedding)
            .join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
            .outerjoin(ChunkEmbedding, (ChunkEmbedding.chunk_id == Chunk.id) & (ChunkEmbedding.space_id == world["space_id"]))
            .filter(ChunkSet.item_id == item.id, ChunkSet.item_version == item.version)
            .order_by(Chunk.ordinal)
            .all()
        )
        out = {}
        for c, ce in rows:
            out.setdefault(c.modality, []).append(list(ce.vector) if ce is not None else None)
        return out


IMG_A = "https://img.example/a.png"
IMG_B = "https://img.example/b.png"


def test_image_chunk_is_embedded_natively_and_coverage_is_stamped(S, world, media_lane):
    from shared.database.v2.models import EmbeddingSpace

    _deliver_parts(S, world, [("pic-a", "a red bicycle against a wall", IMG_A)])
    assert media_lane["fetches"] == [IMG_A]
    assert media_lane["embeds"] == [[IMG_A]]
    vectors = _chunk_vectors(S, world, "pic-a")
    assert vectors["text"][0] is not None and vectors["image"] == [[9.0, float(len(IMG_A) % 7), 0.0, 0.25]]
    result = _embed_results(S, world)["pic-a"]
    assert result["media_embedded"] == 1 and result["media_failed"] == [] and result["media_skipped"] == 0
    with S() as s:
        space = s.get(EmbeddingSpace, world["space_id"])
        assert space.dims == 4 and "image" in space.modality_coverage
    # The item vector blends the image like one full text chunk.
    ie = _item_embedding(S, world, "pic-a")
    assert ie is not None and ie.method == "blend"


def test_image_vector_is_reused_by_content_hash(S, world, media_lane):
    _deliver_parts(S, world, [("pic-a", "a red bicycle", IMG_A)])
    # A second row sharing the image URL (different text): no fetch, no
    # image embed call — the vector is reused by the ``image:<ref>`` hash.
    _deliver_parts(S, world, [("pic-a", "a red bicycle", IMG_A), ("pic-a2", "the same bicycle, other words", IMG_A)])
    assert media_lane["fetches"] == [IMG_A]
    assert media_lane["embeds"] == [[IMG_A]]
    assert _embed_results(S, world)["pic-a2"]["media_reused"] == 1
    assert _chunk_vectors(S, world, "pic-a2")["image"] == _chunk_vectors(S, world, "pic-a")["image"]
    # Re-delivering the row with an edited text re-embeds the text only.
    _deliver_parts(S, world, [("pic-a", "a red bicycle EDITED", IMG_A), ("pic-a2", "the same bicycle, other words", IMG_A)])
    assert media_lane["embeds"] == [[IMG_A]]
    assert _embed_results(S, world)["pic-a"] == {
        **_embed_results(S, world)["pic-a"], "embedded": 1, "media_reused": 1, "media_embedded": 0,
    }


def test_failed_image_fetch_leaves_the_text_placed_item_intact(S, world, media_lane):
    from shared.database.v2.models import Job

    broken = "https://img.example/broken.png"
    _deliver_parts(S, world, [("pic-x", "a row whose image host is down", broken)])
    result = _embed_results(S, world)["pic-x"]
    assert result["embedded"] == 1 and result["media_embedded"] == 0
    assert result["media_failed"] == [{"chunk_id": result["media_failed"][0]["chunk_id"], "ref": broken, "reason": "HTTP 404"}]
    assert media_lane["embeds"] == []
    vectors = _chunk_vectors(S, world, "pic-x")
    assert vectors["text"][0] is not None and vectors["image"] == [None]
    ie = _item_embedding(S, world, "pic-x")
    assert ie is not None and ie.method == "mean"  # placed from its text
    with S() as s:  # a soft failure: the job is done, not parked
        assert all(j.state == "done" for j in s.query(Job).filter(Job.dataset_id == world["dataset_id"]))


def test_image_only_row_gets_an_item_vector(S, world, media_lane):
    _deliver_parts(S, world, [("only-pic", None, IMG_B)])
    vectors = _chunk_vectors(S, world, "only-pic")
    assert "text" not in vectors and vectors["image"][0] is not None
    ie = _item_embedding(S, world, "only-pic")
    assert ie is not None and list(ie.vector) == vectors["image"][0]
    assert ie.method == "blend"


def test_image_only_row_with_failed_fetch_stays_vectorless_and_heals(S, world, media_lane):
    from shared.database.v2.models import Job, Source
    from shared.ingest import ContentPart, ItemDelivery, drain_queue_sync
    from shared.ingest.engine import BatchResult, heal_missing_embeddings, upsert_batch

    broken = "https://img.example/broken-only.png"
    _deliver_parts(S, world, [("only-broken", None, broken)])
    result = _embed_results(S, world)["only-broken"]
    assert result == {"embedded": 0, "reused": 0, "media_embedded": 0, "media_reused": 0,
                      "media_failed": result["media_failed"], "media_skipped": 0}
    assert _item_embedding(S, world, "only-broken") is None
    with S() as s:
        assert all(j.state == "done" for j in s.query(Job).filter(Job.dataset_id == world["dataset_id"]))

    # The host comes back: a reingest's heal pass force-re-enqueues the DAG
    # (content keys read 'done'), and the item gets its vector.
    media_lane["fetches"].clear()
    from shared.ingest import steps

    steps._fetch_media = lambda ref: (ref.encode(), "image/png")
    delivery = ItemDelivery(native_id="only-broken", parts=[ContentPart(field="image", media_ref=broken, modality="image")], title="only-broken")
    with S() as s:
        source = s.get(Source, world["source_id"])
        batch = upsert_batch(s, source, [delivery], world["space_id"], snapshot=False)
        assert batch.unchanged and not batch.jobs
        healed = heal_missing_embeddings(s, world["dataset_id"], world["space_id"], [delivery], batch)
        assert healed == 1 and batch.jobs
    drain_queue_sync(S)
    ie = _item_embedding(S, world, "only-broken")
    assert ie is not None and ie.method == "blend"


def test_include_images_false_skips_the_lane(S, world, media_lane):
    media_lane["settings"] = {"include_images": False}
    _deliver_parts(S, world, [("pic-a", "a red bicycle", IMG_A)])
    assert media_lane["fetches"] == [] and media_lane["embeds"] == []
    result = _embed_results(S, world)["pic-a"]
    assert result["media_skipped"] == 1 and result["embedded"] == 1 and "media_embedded" not in result or result.get("media_embedded", 0) == 0
    assert _chunk_vectors(S, world, "pic-a")["image"] == [None]
    assert _item_embedding(S, world, "pic-a").method == "mean"


def test_space_without_a_lane_keeps_image_chunks_as_thumbnails(S, world, media_lane):
    media_lane["caps"] = {"images": "none", "reason": "text only"}
    _deliver_parts(S, world, [("pic-a", "a red bicycle", IMG_A), ("only-pic", None, IMG_B)])
    assert media_lane["fetches"] == []
    results = _embed_results(S, world)
    assert results["pic-a"]["media_skipped"] == 1
    assert results["only-pic"] == {"embedded": 0, "media_skipped": 1}
    assert _item_embedding(S, world, "only-pic") is None  # no point: the legacy gap, now explicit


def test_image_only_policy_makes_the_item_vector_the_image_vector(S, world, media_lane):
    media_lane["settings"] = {"image_item_policy": "image_only"}
    _deliver_parts(S, world, [("pic-a", "a long caption that would otherwise dominate the mean", IMG_A)])
    vectors = _chunk_vectors(S, world, "pic-a")
    assert vectors["text"][0] is not None  # text chunks keep their vectors (per-field search)
    ie = _item_embedding(S, world, "pic-a")
    assert ie.method == "image_only" and list(ie.vector) == vectors["image"][0]


def test_caption_lane_embeds_the_caption_as_text(S, world, media_lane):
    from shared.database.v2.models import Chunk

    media_lane["caps"] = {"images": "caption", "chat_provider": "openai", "chat_model": "gpt-4o-mini", "method": "caption", "reason": "stub"}
    _deliver_parts(S, world, [("pic-a", "a red bicycle", IMG_A)])
    assert media_lane["captions"] == [[IMG_A]] and media_lane["embeds"] == []
    # The caption went through the TEXT seam of the frozen space.
    assert ["a picture from a.png"] in media_lane["texts"]
    result = _embed_results(S, world)["pic-a"]
    assert result["media_embedded"] == 1
    item = _item(S, world, "pic-a")
    with S() as s:
        from shared.database.v2.models import ChunkSet

        chunk = (
            s.query(Chunk).join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
            .filter(ChunkSet.item_id == item.id, Chunk.modality == "image").one()
        )
        assert chunk.chunk_metadata == {"caption": "a picture from a.png", "caption_model": "openai/gpt-4o-mini"}
    assert _item_embedding(S, world, "pic-a").method == "blend"


def test_mismatched_image_dims_hit_the_single_signature_gate(S, world, media_lane):
    from shared.database.v2.models import Job
    from shared.ingest import steps

    _deliver_parts(S, world, [("doc", "plain text first", None)])  # freezes 4 dims
    steps._embed_images = lambda space, caps, images: [[1.0, 2.0] for _ in images]
    _deliver_parts(S, world, [("doc", "plain text first", None), ("pic-a", "a red bicycle", IMG_A)], snapshot=False)
    with S() as s:
        bad = (
            s.query(Job)
            .filter(Job.dataset_id == world["dataset_id"], Job.kind == "embed", Job.error.isnot(None))
            .order_by(Job.id.desc())
            .first()
        )
        assert bad is not None and "locked to 4 dims" in bad.error
    assert _chunk_vectors(S, world, "pic-a") == {"text": [None], "image": [None]}  # nothing half-written


def test_top_down_samples_carry_the_items_image_refs(S, world, media_lane, monkeypatch):
    import shared.analysis.topics_top_down as td

    _deliver_parts(S, world, [
        ("pic-a", "a red bicycle against a wall", IMG_A),
        ("pic-b", "a blue boat on a lake", IMG_B),
        ("doc", "a plain text row with no picture", None),
    ])
    seen = []
    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: (seen.append(samples), f"cluster of {len(samples)}")[1])
    with S() as s:
        td.topics_top_down(s, {"dataset_id": world["dataset_id"], "space_id": world["space_id"], "settings": {"kmeans_n_clusters": 1}})
    by_title = {sample["title"]: sample.get("image") for samples in seen for sample in samples}
    assert by_title == {"pic-a": IMG_A, "pic-b": IMG_B, "doc": None}
