"""Memory-bounded embedding loading for the legacy pipeline.

A 109k-row top-down ingest (1536-dim Cohere vectors) peaked at ~15 GB RSS,
enough to take a 16 GB host down with a global OOM. The vectors were held as
Python-float lists (~49 KB/row) several times over: the step-5 dict for the
whole run, a full-ORM DataFrame per UMAP / clustering load, and a float64
flattening. ``get_object_embedding_matrix`` streams them into one float32
matrix instead; these tests pin its row set, order and validation so the
reducer and clustering keep seeing exactly what the DataFrame path gave
them. No Postgres — the row source is monkeypatched.
"""

import os
import sys
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import evict_pathless_shared_stubs

os.environ.setdefault("DB_LOCAL", "true")

_PS_DIR = str(Path(__file__).resolve().parents[1] / "processing_server")
if _PS_DIR not in sys.path:
    sys.path.insert(0, _PS_DIR)


@pytest.fixture(autouse=True, scope="module")
def _real_shared_modules():
    evict_pathless_shared_stubs()


class _CountQuery:
    def __init__(self, n):
        self._n = n

    def filter(self, *a, **k):
        return self

    def scalar(self):
        return self._n


class _FakeSession:
    def __init__(self, n):
        self._n = n

    def query(self, *a, **k):
        return _CountQuery(self._n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _patch_rows(monkeypatch, ps_database, rows):
    monkeypatch.setattr(ps_database, "get_database", lambda: iter([_FakeSession(len(rows))]))
    monkeypatch.setattr(
        ps_database, "_object_embedding_rows", lambda session, dataset_id, batch_size=None: iter(rows)
    )


def test_matrix_is_float32_and_keeps_row_order(monkeypatch):
    from processing_server.utils import database as ps_database

    rows = [
        (5, [0.1, 0.2, 0.3], 1),
        (7, "[0.4, 0.5, 0.6]", None),  # JSON-string embedding still parses
        (9, [1, 2, 3], None),  # ints are valid
    ]
    _patch_rows(monkeypatch, ps_database, rows)
    ids, sisters, matrix = ps_database.get_object_embedding_matrix(1)

    assert ids == [5, 7, 9]
    assert sisters == [1, None, None]
    assert matrix.dtype == np.float32
    assert matrix.shape == (3, 3)
    np.testing.assert_allclose(matrix[1], [0.4, 0.5, 0.6], rtol=1e-6)


def test_invalid_and_mismatched_embeddings_are_skipped(monkeypatch):
    from processing_server.utils import database as ps_database

    rows = [
        (1, None, None),
        (2, [], None),
        (3, "Error: rate limited", None),  # failed-call string stored as embedding
        (4, ["a", "b"], None),
        (5, [0.1, 0.2], None),  # first valid row fixes dim = 2
        (6, [0.1, 0.2, 0.3], None),  # wrong length
        (7, [float("nan"), 0.5], None),  # NaN -> 0, as the old fillna intended
    ]
    _patch_rows(monkeypatch, ps_database, rows)
    ids, _sisters, matrix = ps_database.get_object_embedding_matrix(1)

    assert ids == [5, 7]
    assert matrix.shape == (2, 2)
    assert matrix[1, 0] == 0.0


def test_no_valid_rows_returns_empty(monkeypatch):
    from processing_server.utils import database as ps_database

    _patch_rows(monkeypatch, ps_database, [(1, None, None)])
    ids, sisters, matrix = ps_database.get_object_embedding_matrix(1)
    assert ids == [] and sisters == [] and matrix.size == 0


def test_clustering_intersects_points_with_embeddings(monkeypatch):
    from processing_server.utils import clustering

    matrix = np.arange(8, dtype=np.float32).reshape(4, 2)
    monkeypatch.setattr(clustering, "get_primary_reducer_id", lambda dataset_id: 1)
    monkeypatch.setattr(
        clustering,
        "get_reduced_object_points",
        lambda dataset_id, reducer_id=None: {10: [0.0, 0.0], 30: [1.0, 1.0], 40: [2.0, 2.0]},
    )
    monkeypatch.setattr(
        clustering,
        "get_object_embedding_matrix",
        lambda dataset_id: ([10, 20, 30, 40], [None] * 4, matrix),
    )
    object_ids, points_2d, embeddings_hd = clustering._get_2d_points_and_embeddings(1)

    assert object_ids == [10, 30, 40]
    assert points_2d.shape == (3, 2)
    np.testing.assert_array_equal(embeddings_hd, matrix[[0, 2, 3]])


# ---------------------------------------------------------------------------
# Statement-timeout regressions: every whole-dataset read must
# be many short keyset pages, never one statement over all rows. Postgres
# counts the client's time draining a result against statement_timeout, and
# pg8000 has no true server-side cursor — `populate_centroid_embeddings`
# loading 109k full Object rows in one SELECT was cancelled at 10 min.
# Runs against a real Postgres with a page size of 2, so every loop crosses
# page boundaries.
# ---------------------------------------------------------------------------

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")
needs_pg = pytest.mark.skipif(not TEST_DB_URL, reason="TEST_DATABASE_URL not set")

_DS = 424242


@pytest.fixture(scope="module")
def pg_engine():
    import sqlalchemy as sa
    from shared.database.database import CentroidEmbedding, Object, ReducedObject

    # Own scratch database: the legacy tables here must not collide with
    # other suites sharing TEST_DATABASE_URL.
    scratch_db = "latentlab_ingest_memory_test"
    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{scratch_db}"'))
        conn.execute(sa.text(f'CREATE DATABASE "{scratch_db}"'))
    eng = sa.create_engine(sa.engine.make_url(TEST_DB_URL).set(database=scratch_db))
    tables = [ReducedObject.__table__, CentroidEmbedding.__table__, Object.__table__]
    with eng.begin() as conn:
        for t in tables:
            conn.execute(sa.text(f'DROP TABLE IF EXISTS "{t.name}" CASCADE'))
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS dataset (id SERIAL PRIMARY KEY)"))
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS reducer (id SERIAL PRIMARY KEY)"))
        conn.execute(sa.text(f"INSERT INTO dataset (id) VALUES ({_DS}) ON CONFLICT DO NOTHING"))
        conn.execute(sa.text("INSERT INTO reducer (id) VALUES (1) ON CONFLICT DO NOTHING"))
    Object.metadata.create_all(eng, tables=list(reversed(tables)))
    yield eng
    eng.dispose()
    with admin.connect() as conn:
        conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{scratch_db}"'))
    admin.dispose()


@pytest.fixture()
def pg(pg_engine, monkeypatch):
    """Point processing_server's database module at the test Postgres, empty
    the tables, page size 2, and record every SELECT against `object`."""
    import sqlalchemy as sa
    from sqlalchemy.orm import Session
    from processing_server.utils import database as ps_database

    with pg_engine.begin() as conn:
        conn.execute(sa.text("TRUNCATE reduced_object, centroid_embedding, object CASCADE"))
    monkeypatch.setattr(
        ps_database, "get_database",
        lambda: iter([Session(pg_engine, expire_on_commit=False)]),
    )
    monkeypatch.setattr(ps_database, "OBJECT_PAGE_SIZE", 2)

    selects = []

    def _record(conn, cursor, statement, params, context, executemany):
        s = " ".join(statement.split())
        if s.startswith("SELECT") and "FROM object" in s:
            selects.append(s)

    sa.event.listen(pg_engine, "before_cursor_execute", _record)
    yield ps_database, pg_engine, selects
    sa.event.remove(pg_engine, "before_cursor_execute", _record)


def _add_objects(engine, rows):
    """rows: (id, sisters, embedding, group, kmeans_cluster)"""
    from sqlalchemy.orm import Session
    from shared.database.database import Object

    with Session(engine) as s:
        for oid, sisters, emb, group, km in rows:
            s.add(Object(
                id=oid, identifier=str(oid), title=f"t{oid}", text="x" * 50,
                embedding=emb, group=group, kmeans_cluster=km,
                sisters=sisters, dataset_id=_DS,
            ))
        s.commit()


def _centroids(engine):
    from sqlalchemy.orm import Session
    from shared.database.database import CentroidEmbedding

    with Session(engine) as s:
        return {
            c.sister_group_id: (c.embedding, c.group, c.kmeans_cluster)
            for c in s.query(CentroidEmbedding).filter(CentroidEmbedding.dataset_id == _DS)
        }


def _object_rows_statements_are_paged(selects):
    # Every row-returning read of `object` is a LIMITed keyset page; only
    # aggregate/count queries may go unpaged.
    heavy = [s for s in selects if "count(" not in s.lower()]
    assert heavy, "expected object reads"
    assert all("LIMIT" in s for s in heavy), heavy


@needs_pg
def test_centroids_stream_across_pages_with_interleaved_groups(pg):
    ps_database, engine, selects = pg
    # Group 10: chunks 1 and 4 (interleaved with 20); group 20: one chunk;
    # group 30: three chunks straddling page boundaries; 6 has no group.
    _add_objects(engine, [
        (1, 10, [1.0, 0.0], "a", 1),
        (2, 20, [0.0, 2.0], "b", 2),
        (3, 30, [3.0, 3.0], "c", 3),
        (4, 10, [3.0, 2.0], "a", 1),
        (5, 30, [0.0, 0.0], "d", 3),
        (6, None, [9.0, 9.0], "z", 9),
        (7, 30, [0.0, 3.0], "c", 4),
    ])
    ps_database.populate_centroid_embeddings(_DS)
    got = _centroids(engine)

    assert set(got) == {10, 20, 30}
    np.testing.assert_allclose(got[10][0], [2.0, 1.0])
    assert got[10][1:] == ("a", 1)
    assert got[20] == ([0.0, 2.0], "b", 2)  # single chunk: its own embedding
    np.testing.assert_allclose(got[30][0], [1.0, 2.0])
    assert got[30][1:] == ("c", 3)
    _object_rows_statements_are_paged(selects)

    # Re-running upserts in place (reprocess).
    ps_database.populate_centroid_embeddings(_DS)
    assert set(_centroids(engine)) == {10, 20, 30}


@needs_pg
def test_embedding_matrix_is_paged_and_ordered(pg):
    ps_database, engine, selects = pg
    _add_objects(engine, [
        (1, None, [1.0, 1.0], None, None),
        (2, 5, [2.0, 2.0], None, None),
        (3, None, [3.0, 3.0], None, None),
        (4, 6, [4.0, 4.0], None, None),
        (5, 6, "not a vector", None, None),
    ])
    ids, sisters, matrix = ps_database.get_object_embedding_matrix(_DS)
    # chunks first, then normal objects, each in id order; invalid skipped
    assert ids == [2, 4, 1, 3]
    assert sisters == [5, 6, None, None]
    np.testing.assert_allclose(matrix[:, 0], [2.0, 4.0, 1.0, 3.0])
    _object_rows_statements_are_paged(selects)


@needs_pg
def test_centroid_kmeans_update_is_bulk(pg):
    ps_database, engine, selects = pg
    _add_objects(engine, [
        (1, 10, [1.0, 0.0], "a", None),
        (2, 20, [0.0, 1.0], "b", None),
        (3, 10, [1.0, 1.0], "a", None),
    ])
    ps_database.populate_centroid_embeddings(_DS)
    with engine.begin() as conn:
        import sqlalchemy as sa
        conn.execute(sa.text("UPDATE object SET kmeans_cluster = 7 WHERE id IN (1, 3)"))
    selects.clear()
    ps_database.update_centroid_kmeans_clusters(_DS)
    got = _centroids(engine)
    assert got[10][2] == 7
    assert got[20][2] is None
    _object_rows_statements_are_paged(selects)


@needs_pg
def test_noise_fallback_pages_and_labels_unassigned_only(pg):
    import sqlalchemy as sa
    ps_database, engine, selects = pg
    _add_objects(engine, [
        (1, None, [1.0, 0.0], None, None),
        (2, None, [0.0, 1.0], None, None),
        (3, None, [0.9, 0.1], None, None),  # noise, nearest "east"
        (4, None, [0.1, 0.9], None, None),  # noise, nearest "north"
        (5, None, None, None, None),        # no embedding: left alone
    ])
    with engine.begin() as conn:
        for oid in range(1, 6):
            conn.execute(sa.text(
                "INSERT INTO reduced_object (x, y, title, object_id, reducer_id, dataset_id) "
                f"VALUES (0, 0, 't', {oid}, 1, {_DS})"
            ))
    topic_data = {
        "east": {"member_ids": [1], "centroid_embedding": [1.0, 0.0]},
        "north": {"member_ids": [2], "centroid_embedding": [0.0, 1.0]},
    }
    ps_database.update_cluster_topic_from_membership(_DS, topic_data, "hdbscan")
    _object_rows_statements_are_paged(selects)

    with engine.connect() as conn:
        topics = dict(conn.execute(sa.text("SELECT id, cluster_topic FROM object")).all())
        ro = dict(conn.execute(sa.text(
            "SELECT object_id, hdbscan_cluster_topic FROM reduced_object"
        )).all())
    assert topics == {1: "east", 2: "north", 3: "east", 4: "north", 5: None}
    assert ro == {1: "east", 2: "north", 3: "east", 4: "north", 5: None}


@needs_pg
def test_reduced_objects_batch_transform_multi_chunk_centroids_only(pg):
    import sqlalchemy as sa
    ps_database, engine, _selects = pg
    _add_objects(engine, [
        (1, 10, [1.0, 0.0], "a", None),
        (2, 20, [0.0, 1.0], "b", None),  # single-chunk group
        (3, 10, [1.0, 1.0], "a", None),
        (4, None, [5.0, 5.0], "z", None),
    ])
    ps_database.populate_centroid_embeddings(_DS)

    class _Reducer:
        calls = []

        def transform(self, arr):
            self.calls.append(np.asarray(arr).shape)
            return np.full((len(arr), 2), 42.0)

    reducer = _Reducer()
    points = {1: [0.1, 0.1], 2: [0.2, 0.2], 3: [0.3, 0.3], 4: [0.4, 0.4]}
    ps_database.add_reduced_objects_to_database(points, _DS, 1, reducer)

    with engine.connect() as conn:
        rows = {
            oid: (x, cp)
            for oid, x, cp in conn.execute(sa.text(
                "SELECT object_id, x, centroid_point FROM reduced_object"
            )).all()
        }
    # One batched transform, only for the multi-chunk group.
    assert reducer.calls == [(1, 2)]
    assert rows[1] == (0.1, [42.0, 42.0])
    assert rows[3] == (0.3, [42.0, 42.0])
    assert rows[2] == (0.2, [0.2, 0.2])  # single chunk: its own point
    assert rows[4] == (0.4, None)
