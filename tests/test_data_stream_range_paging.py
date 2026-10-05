"""Keyset range paging for the progressive-load stream (``after`` / ``until``
on ``get_stream_page`` / ``get_stream_page_map_rows``), the cluster-aware
overview and the median centre that feed ``/data/bounds``.

The client plans ranges ahead from ``stream_max`` — ``(k*size, (k+1)*size]``
— and fetches several at once, so the pages must be disjoint and complete
for ANY range partition of ``[0, stream_max]``, including one with gaps
(rows deleted after the backfill) where a range page comes back short.
Tested against in-memory SQLite like the sibling stream_order suites.
"""

import types

import pytest

from tests.conftest import evict_pathless_shared_stubs


@pytest.fixture(autouse=True, scope="module")
def _real_shared_modules():
    evict_pathless_shared_stubs()


def _seed(session, n, dataset_id=1, reducer_id=1):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i), y=float(-i), title=f"t{i}", group=f"g{i % 3}",
                object_id=i + 1, dataset_id=dataset_id, reducer_id=reducer_id,
                kmeans_cluster=i % 4, hdbscan_cluster=(i % 5) - 1,
                cluster_topic=f"topic {i % 4}",
                kmeans_cluster_topic=f"ktopic {i % 4}",
                hdbscan_cluster_topic=None if (i % 5) == 0 else f"htopic {i % 5}",
                sister_points=[[1.0, 2.0]], centroid_point=[0.5, 0.5],
            )
        )
    session.commit()


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _ds_rd():
    return types.SimpleNamespace(id=1), types.SimpleNamespace(id=1)


def test_range_pages_match_offset_pages(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=23)
    ds, rd = _ds_rd()
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    by_offset = []
    for off in range(0, 23, 5):
        by_offset += [r.id for r in dt.get_stream_page(session, ds, rd, limit=5, offset=off)]

    by_range = []
    for lo in range(0, 23, 5):
        page = dt.get_stream_page(session, ds, rd, limit=5, offset=0, after=lo, until=lo + 5)
        assert [r.stream_order for r in page] == list(range(lo + 1, min(lo + 5, 23) + 1))
        by_range += [r.id for r in page]

    assert by_range == by_offset
    assert len(set(by_range)) == 23


def test_range_ignores_offset_and_bounds_are_exclusive_inclusive(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=10)
    ds, rd = _ds_rd()
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    page = dt.get_stream_page(session, ds, rd, limit=100, offset=7, after=2, until=4)
    assert [r.stream_order for r in page] == [3, 4]
    # limit still caps a wide range
    page = dt.get_stream_page(session, ds, rd, limit=2, offset=0, after=0, until=10)
    assert [r.stream_order for r in page] == [1, 2]
    # an open-ended range runs to the end
    page = dt.get_stream_page(session, ds, rd, limit=None, offset=0, after=8)
    assert [r.stream_order for r in page] == [9, 10]


def test_range_pages_stay_disjoint_and_complete_with_gaps(session):
    """Deleted rows leave holes in stream_order; range pages come back short
    but a walk over [0, stream_max] still yields every surviving row once."""
    from sqlalchemy import func
    from shared.database.database import ReducedObject
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=30)
    ds, rd = _ds_rd()
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    # Punch holes: drop the rows holding stream_order 5..12 and 29.
    session.query(ReducedObject).filter(
        ReducedObject.stream_order.in_(list(range(5, 13)) + [29])
    ).delete(synchronize_session=False)
    session.commit()
    assert dt.count_missing_stream_order(session, ds, rd) == 0
    stream_max = session.query(func.max(ReducedObject.stream_order)).scalar()
    assert stream_max == 30  # gaps don't shrink the key space

    seen = []
    sizes = []
    lo = 0
    while lo < stream_max:
        page = dt.get_stream_page_map_rows(
            session, ds, rd, limit=8, offset=0, after=lo, until=lo + 8
        )
        sizes.append(len(page))
        seen += [row["id"] for row in page]
        lo += 8
    survivors = sorted(r.id for r in session.query(ReducedObject).all())
    assert sorted(seen) == survivors
    assert len(seen) == len(set(seen)) == 21
    assert sizes == [4, 4, 8, 5]  # (0,8]→4 left, (8,16]→4, (16,24]→8, (24,32]→5


def test_map_rows_carry_only_map_fields(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=3)
    ds, rd = _ds_rd()
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    rows = dt.get_stream_page_map_rows(session, ds, rd, limit=10, offset=0)
    assert len(rows) == 3
    expected_keys = {
        "id", "x", "y", "title", "group", "date", "cluster_topic", "cluster",
        "hdbscan_cluster", "kmeans_cluster_topic", "hdbscan_cluster_topic",
        "sisters", "dataset_id", "object_id", "reducer_id",
    }
    for row in rows:
        assert set(row) == expected_keys
        assert "sister_points" not in row and "centroid_point" not in row
    # Same ordering + values as the ORM page (kmeans_cluster → "cluster").
    orm = dt.get_stream_page(session, ds, rd, limit=10, offset=0)
    assert [r["id"] for r in rows] == [o.id for o in orm]
    assert [r["cluster"] for r in rows] == [o.kmeans_cluster for o in orm]
    assert [r["hdbscan_cluster_topic"] for r in rows] == [o.hdbscan_cluster_topic for o in orm]


def test_map_rows_fall_back_to_id_order_like_the_orm_page(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=12)
    ds, rd = _ds_rd()
    dt = DatasetTable()
    # No backfill: id-ordered fallback must page identically in both readers.
    a = [r["id"] for r in dt.get_stream_page_map_rows(session, ds, rd, limit=5, offset=5, by_stream_order=False)]
    b = [o.id for o in dt.get_stream_page(session, ds, rd, limit=5, offset=5, by_stream_order=False)]
    assert a == b and len(a) == 5


def test_overview_with_clusters_indexes_distinct_cluster_records(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=25)
    ds, rd = _ds_rd()
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    points, clusters = dt.build_overview(
        session, ds, rd, limit=1000, by_stream_order=True, with_clusters=True
    )
    assert len(points) == 25
    assert all(len(p) == 4 for p in points)
    # Every index resolves; records are distinct over the five cluster columns.
    assert all(0 <= p[3] < len(clusters) for p in points)
    sigs = [
        (c["cluster"], c["hdbscan_cluster"], c["cluster_topic"],
         c["kmeans_cluster_topic"], c["hdbscan_cluster_topic"])
        for c in clusters
    ]
    assert len(sigs) == len(set(sigs))
    # And each point's record matches the row it came from.
    page = {r.id: r for r in dt.get_stream_page(session, ds, rd, limit=1000, offset=0)}
    assert [p[0] for p in points] == list(page)  # same order as the stream
    for pid, _x, _y, c in points:
        row = page[pid]
        rec = clusters[c]
        assert rec["cluster"] == row.kmeans_cluster
        assert rec["hdbscan_cluster"] == row.hdbscan_cluster
        assert rec["cluster_topic"] == row.cluster_topic
        assert rec["hdbscan_cluster_topic"] == row.hdbscan_cluster_topic
    # The legacy triple shape is unchanged.
    triples = dt.build_overview(session, ds, rd, limit=1000, by_stream_order=True)
    assert all(len(t) == 3 for t in triples)
    assert [t[0] for t in triples] == [p[0] for p in points]


def test_stream_center_is_the_median(session):
    from shared.database.dataset_table import DatasetTable

    ds, rd = _ds_rd()
    dt = DatasetTable()
    assert dt.get_stream_center(session, ds, rd) == (None, None)

    _seed(session, n=9)  # x = 0..8, y = 0..-8
    assert dt.get_stream_center(session, ds, rd) == (4.0, -4.0)

    _seed(session, n=1, dataset_id=1, reducer_id=1)  # one more x=0 → even count
    assert dt.get_stream_center(session, ds, rd) == (3.5, -3.5)
    # Scoped to the (dataset, reducer) pair.
    other = types.SimpleNamespace(id=2)
    assert dt.get_stream_center(session, other, rd) == (None, None)


def test_overview_cluster_records_are_capped(session):
    from shared.database.database import ReducedObject
    from shared.database.dataset_table import DatasetTable

    ds, rd = _ds_rd()
    # 12 rows, every one a distinct cluster signature.
    for i in range(12):
        session.add(
            ReducedObject(
                x=float(i), y=float(i), title=f"t{i}", object_id=i + 1,
                dataset_id=1, reducer_id=1, kmeans_cluster=i,
                hdbscan_cluster=i, cluster_topic=f"topic {i}",
            )
        )
    session.commit()
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)
    dt.OVERVIEW_CLUSTER_CAP = 5  # instance override
    points, clusters = dt.build_overview(session, ds, rd, with_clusters=True)
    assert len(clusters) == 5
    assert len(points) == 12
    indexed = [p for p in points if p[3] is not None]
    assert len(indexed) == 5 and all(0 <= p[3] < 5 for p in indexed)
    assert sum(1 for p in points if p[3] is None) == 7


def test_map_json_falls_back_off_postgres(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=3)
    ds, rd = _ds_rd()
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)
    assert dt.get_stream_page_map_json(session, ds, rd, limit=10, offset=0) is None
