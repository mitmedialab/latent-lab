"""Unit tests for DatasetTable.ensure_stream_order (progressive-load backfill).

Uses an in-memory SQLite DB. FK enforcement is off by default on SQLite, so we
insert reduced_object rows directly with scalar dataset_id/reducer_id/object_id
without materialising parent rows.
"""

import types

import pytest

from tests.conftest import evict_pathless_shared_stubs


@pytest.fixture(autouse=True, scope="module")
def _real_shared_modules():
    # Earlier test modules stub shared.* into sys.modules (see e.g.
    # test_agentic_ui_actions / test_api_key_helpers) and can leave
    # path-less stubs behind. These tests import the real package at
    # test time, so evict any stale stubs first.
    evict_pathless_shared_stubs()



def _seed(session, dataset_id, reducer_id, n):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i),
                y=float(-i),
                title=f"t{i}",
                object_id=i + 1,
                dataset_id=dataset_id,
                reducer_id=reducer_id,
            )
        )
    session.commit()


def _stream_orders(session, dataset_id, reducer_id):
    from shared.database.database import ReducedObject

    rows = (
        session.query(ReducedObject.stream_order)
        .filter(
            ReducedObject.dataset_id == dataset_id,
            ReducedObject.reducer_id == reducer_id,
        )
        .all()
    )
    return sorted(r[0] for r in rows)


def test_assigns_complete_permutation():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base
    from shared.database.dataset_table import DatasetTable

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    _seed(session, dataset_id=1, reducer_id=1, n=10)

    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    DatasetTable().ensure_stream_order(session, ds, rd)

    assert _stream_orders(session, 1, 1) == list(range(1, 11))


def test_is_idempotent_and_scoped():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base, ReducedObject
    from shared.database.dataset_table import DatasetTable

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    _seed(session, dataset_id=1, reducer_id=1, n=5)
    _seed(session, dataset_id=2, reducer_id=1, n=3)

    ds1 = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds1, rd)

    first = dict(
        session.query(ReducedObject.id, ReducedObject.stream_order)
        .filter(ReducedObject.dataset_id == 1)
        .all()
    )
    # Second call must not renumber (no NULLs remain → no-op).
    dt.ensure_stream_order(session, ds1, rd)
    second = dict(
        session.query(ReducedObject.id, ReducedObject.stream_order)
        .filter(ReducedObject.dataset_id == 1)
        .all()
    )
    assert first == second
    # dataset 2 was never touched.
    other = (
        session.query(ReducedObject.stream_order)
        .filter(ReducedObject.dataset_id == 2)
        .all()
    )
    assert all(o[0] is None for o in other)


def test_ensure_stream_order_covers_every_cluster_early():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base, ReducedObject
    from shared.database.dataset_table import DatasetTable

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()

    # 3 clusters, 3 members each, well separated in space.
    for cluster, (bx, by) in enumerate([(0, 0), (100, 100), (-100, 100)]):
        for j in range(3):
            session.add(
                ReducedObject(
                    x=bx + j * 0.1,
                    y=by + j * 0.1,
                    title=f"c{cluster}-{j}",
                    object_id=cluster * 10 + j + 1,
                    dataset_id=1,
                    reducer_id=1,
                    kmeans_cluster=cluster,
                )
            )
    session.commit()

    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    DatasetTable().ensure_stream_order(session, ds, rd)

    first_three = (
        session.query(ReducedObject.kmeans_cluster)
        .filter(ReducedObject.dataset_id == 1, ReducedObject.reducer_id == 1)
        .order_by(ReducedObject.stream_order)
        .limit(3)
        .all()
    )
    assert {r[0] for r in first_three} == {0, 1, 2}
