"""Phase 3: projection plane — generational fits, incremental transform.

Same harness as the P2 suites: live pgvector Postgres, real queue + real
handlers in-process, provider call faked.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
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
        # 4-dim, text-length dependent so items land at distinct positions.
        return [
            [float(len(t)), float(len(t.split())), float(len(t) % 5), 1.0]
            for t in texts
        ]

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
            dataset_id=dataset_id, provider="test", model="fake-4d", dims=0
        )
        s.add_all([src, space])
        s.commit()
        return {"dataset_id": dataset_id, "source_id": src.id, "space_id": space.id}


BATCH = [
    ("a", "alpha beta gamma delta epsilon zeta"),
    ("b", "the quick brown fox jumps over the lazy dog entirely"),
    ("c", "one two three four"),
    ("d", "completely different content about embeddings and maps"),
]


def _ingest(S, world, rows, snapshot=True):
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [ItemDelivery(native_id=n, text=t, title=n) for n, t in rows]
    return ingest_batch_sync(
        S, world["source_id"], deliveries, world["space_id"], snapshot=snapshot
    )


def _fit(S, world, drain=True):
    from shared.analysis import enqueue_projection_for_batch
    from shared.ingest import drain_queue_sync

    class _R:
        retracted = []

        def touched(self):
            return []

    with S() as s:
        job = enqueue_projection_for_batch(
            s, world["dataset_id"], world["space_id"], _R()
        )
    if drain:
        drain_queue_sync(S)
    return job


def test_fit_promotes_first_generation_and_is_deterministic(S, world, fake_embedder):
    from shared.database.v2.models import Projection, ProjectionPoint

    _ingest(S, world, BATCH)
    _fit(S, world)

    with S() as s:
        proj = (
            s.query(Projection)
            .filter(Projection.dataset_id == world["dataset_id"])
            .one()
        )
        assert proj.state == "promoted"
        assert proj.method == "pca"
        assert proj.model_blob and len(proj.model_blob["components"]) == 2
        points = (
            s.query(ProjectionPoint)
            .filter(ProjectionPoint.projection_id == proj.id)
            .order_by(ProjectionPoint.unit_id)
            .all()
        )
        assert len(points) == 4
        coords1 = [(p.x, p.y) for p in points]
        # Distinct items land at distinct positions.
        assert len(set(coords1)) == 4

    # A second explicit fit (generation 2) coexists as 'ready' and — over
    # identical data — reproduces the same geometry (deterministic PCA).
    from shared.analysis.projection import project_fit

    with S() as s:
        result = project_fit(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "method": "pca",
                "generation": 2,
            },
        )
        assert result["state"] == "ready"
        gen2 = s.get(Projection, result["projection_id"])
        promoted = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
        assert promoted.id != gen2.id  # coexistence, no overwrite (D8)
        gen2_points = (
            s.query(ProjectionPoint)
            .filter(ProjectionPoint.projection_id == gen2.id)
            .order_by(ProjectionPoint.unit_id)
            .all()
        )
        coords2 = [c for p in gen2_points for c in (p.x, p.y)]
        assert coords2 == pytest.approx([c for xy in coords1 for c in xy])


def test_incremental_transform_appends_without_moving_existing(S, world, fake_embedder):
    from shared.database.v2.models import Item, Projection, ProjectionPoint

    _ingest(S, world, BATCH)
    _fit(S, world)

    with S() as s:
        proj = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
        before = {
            p.unit_id: (p.x, p.y)
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == proj.id
            )
        }

    # Live delta: one new item, one deleted.
    _ingest(
        S, world,
        BATCH[:3] + [("e", "a brand new arrival appears on the map")],
        snapshot=True,  # drops 'd'
    )
    # The batch's projection follow-up runs a transform (not a refit).
    from shared.analysis import enqueue_projection_for_batch
    from shared.database.v2.models import Item as _Item
    from shared.ingest import drain_queue_sync

    with S() as s:
        new_item_id = (
            s.query(_Item.id)
            .filter(_Item.source_id == world["source_id"], _Item.native_id == "e")
            .scalar()
        )
        gone_item_id = (
            s.query(_Item.id)
            .filter(_Item.source_id == world["source_id"], _Item.native_id == "d")
            .scalar()
        )

        class _R:
            retracted = [gone_item_id]

            def touched(self, _ids=[new_item_id]):
                return _ids

        enqueue_projection_for_batch(
            s, world["dataset_id"], world["space_id"], _R()
        )
    drain_queue_sync(S)

    with S() as s:
        after = {
            p.unit_id: (p.x, p.y)
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == proj.id
            )
        }
        # New item placed; retracted item's point removed.
        assert new_item_id in after
        assert gone_item_id not in after
        # Every surviving pre-existing point is EXACTLY where it was —
        # the stable-layout invariant.
        for uid, xy in before.items():
            if uid == gone_item_id:
                continue
            assert after[uid] == pytest.approx(xy)


def test_transform_skips_gracefully_without_promoted_projection(S, world, fake_embedder):
    from shared.analysis.projection import project_transform

    _ingest(S, world, BATCH[:2])
    with S() as s:
        result = project_transform(
            s, {"dataset_id": world["dataset_id"], "item_ids": [1, 2]}
        )
        assert "skipped" in result
