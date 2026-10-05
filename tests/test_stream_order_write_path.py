"""Tests for the stream_order backfill write path and its fallbacks.

The backfill used to write the permutation with bulk_update_mappings, which
pg8000 turns into one UPDATE round trip per row — ~60-90 s against Cloud SQL
for a ~26k-point dataset, inline in the SSR-blocking /data/bounds request.
These tests pin the replacement behavior:

- ``_bulk_write_stream_order`` issues ceil(n / chunk) statements, not n.
- ``ensure_stream_order`` end-to-end stays within a constant statement
  budget (guards against regressing to per-row ORM writes).
- ``count_missing_stream_order`` reports the backfill state cheaply.
- The ``by_stream_order=False`` fallback (used while a large dataset's
  backfill runs in the background) pages by primary key: deterministic,
  disjoint, complete, and consistent with the id-ordered overview.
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


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(session, n, dataset_id=1, reducer_id=1):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i), y=float(-i), title=f"t{i}",
                object_id=i + 1, dataset_id=dataset_id, reducer_id=reducer_id,
            )
        )
    session.commit()


def _ids_in_stream_order(session, dataset_id=1, reducer_id=1):
    from shared.database.database import ReducedObject

    return [
        r.id
        for r in session.query(ReducedObject)
        .filter(
            ReducedObject.dataset_id == dataset_id,
            ReducedObject.reducer_id == reducer_id,
        )
        .order_by(ReducedObject.stream_order)
        .all()
    ]


def test_bulk_write_chunks_and_writes_all_rows(session):
    from shared.database.database import ReducedObject
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=25)
    dt = DatasetTable()
    ids = [r.id for r in session.query(ReducedObject).all()]
    mappings = [
        {"id": rid, "stream_order": i + 1} for i, rid in enumerate(reversed(ids))
    ]

    dt.STREAM_ORDER_WRITE_CHUNK = 10  # instance override, class default untouched
    statements = dt._bulk_write_stream_order(session, mappings)
    session.commit()

    assert statements == 3  # ceil(25 / 10)
    got = {
        r.id: r.stream_order for r in session.query(ReducedObject).all()
    }
    assert got == {m["id"]: m["stream_order"] for m in mappings}


def test_ensure_stream_order_statement_budget(session):
    """The whole backfill must be O(1) statements, never O(rows)."""
    from sqlalchemy import event
    from shared.database.dataset_table import DatasetTable

    n = 1000
    _seed(session, n=n)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()

    statements = []
    engine = session.get_bind()

    def _count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _count)
    try:
        dt.ensure_stream_order(session, ds, rd)
    finally:
        event.remove(engine, "before_cursor_execute", _count)

    # count-missing + select-null-rows + max + one UPDATE per 10k chunk.
    # The exact number may drift by a statement or two; the point is it
    # must not scale with row count.
    assert len(statements) <= 8, statements

    from shared.database.database import ReducedObject

    orders = sorted(r.stream_order for r in session.query(ReducedObject).all())
    assert orders == list(range(1, n + 1))


def test_count_missing_stream_order(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=7)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()

    assert dt.count_missing_stream_order(session, ds, rd) == 7
    dt.ensure_stream_order(session, ds, rd)
    assert dt.count_missing_stream_order(session, ds, rd) == 0
    # Scoped: another (dataset, reducer) pair is unaffected.
    other = types.SimpleNamespace(id=2)
    assert dt.count_missing_stream_order(session, other, rd) == 0


def test_fallback_pages_by_id_disjoint_and_complete(session):
    from shared.database.database import ReducedObject
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=23)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()

    # No backfill has run — stream_order is entirely NULL.
    assert dt.count_missing_stream_order(session, ds, rd) == 23

    pages = []
    offset = 0
    while True:
        page = dt.get_stream_page(
            session, ds, rd, limit=10, offset=offset, by_stream_order=False
        )
        if not page:
            break
        pages.append([r.id for r in page])
        offset += len(page)

    streamed = [rid for page in pages for rid in page]
    all_ids = sorted(r.id for r in session.query(ReducedObject).all())
    assert streamed == all_ids  # id-ordered, disjoint, complete
    assert [len(p) for p in pages] == [10, 10, 3]


def test_fallback_overview_matches_fallback_stream_prefix(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=15)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()

    overview = dt.build_overview(session, ds, rd, limit=10, by_stream_order=False)
    page = dt.get_stream_page(
        session, ds, rd, limit=10, offset=0, by_stream_order=False
    )
    # The client replaces overview points with streamed points
    # index-for-index, so the two orderings must agree.
    assert [t[0] for t in overview] == [r.id for r in page]


def test_ensure_is_noop_after_fallback_session(session):
    """A fallback (id-ordered) streaming session must not block a later
    backfill: ensure_stream_order still assigns a complete permutation."""
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=12)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()

    # Simulate the fallback session reads.
    dt.build_overview(session, ds, rd, limit=5, by_stream_order=False)
    dt.get_stream_page(session, ds, rd, limit=5, offset=0, by_stream_order=False)

    dt.ensure_stream_order(session, ds, rd)
    assert dt.count_missing_stream_order(session, ds, rd) == 0
    ids = _ids_in_stream_order(session)
    assert len(ids) == 12
