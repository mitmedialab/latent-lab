"""``/dataset/slug/{slug}/data?sort=stream`` keyset ranges + compact fields
and the ``/data/bounds`` additions (``stream_max``, ``median_x/y``,
cluster-indexed ``overview``), against the REAL app on a scratch Postgres —
same harness as test_app_server_auth (which also owns the stubs).

Requires TEST_DATABASE_URL (pgvector Postgres with CREATE DATABASE); run one
file per pytest process like the other DB-backed suites.
"""

import datetime
import gzip
import json
import os

import pytest

# Reuse the module-scoped world (scratch DB + real app + users) and helpers.
from tests.test_app_server_auth import (  # noqa: F401  (fixture import)
    _h,
    _make_v2_dataset,
    world,
)

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="TEST_DATABASE_URL not set (needs pgvector Postgres)",
)

N_POINTS = 1200
SLUG = "streamy"


@pytest.fixture(scope="module")
def streamy(world):
    """A private dataset of N_POINTS reduced objects with clusters/topics."""
    from shared.database.database import (
        Dataset,
        Object,
        ReducedObject,
        Reducer,
        reducer_association_table,
    )

    with world["S"]() as s:
        ds = Dataset(
            name="streamy", slug=SLUG, description="d",
            owner_id=str(world["u1"]["id"]), owner_email=world["u1"]["email"],
            public=False, data_type="csv", status="complete",
        )
        s.add(ds)
        s.flush()
        reducer = Reducer()
        s.add(reducer)
        s.flush()
        s.execute(
            reducer_association_table.insert().values(
                dataset_id=ds.id, reducer_id=reducer.id
            )
        )
        objects = [
            Object(title=f"patent {i}", text=f"text {i}", dataset_id=ds.id,
                   embedding=[0.0, 0.0, 0.0])
            for i in range(N_POINTS)
        ]
        s.add_all(objects)
        s.flush()
        rows = []
        for i in range(N_POINTS):
            k = i % 12
            h = (i % 30) - 1
            rows.append(
                ReducedObject(
                    x=float((i * 7919) % 1000) / 50.0 - 10.0,
                    y=float((i * 104729) % 1000) / 50.0 - 10.0,
                    title=f"patent {i}", group=f"g{i % 5}",
                    object_id=objects[i].id, dataset_id=ds.id, reducer_id=reducer.id,
                    kmeans_cluster=k, hdbscan_cluster=h,
                    cluster_topic=f"topic {k}", kmeans_cluster_topic=f"ktopic {k}",
                    hdbscan_cluster_topic=None if h == -1 else f"htopic {h}",
                    sister_points=[[0.0, 1.0]], centroid_point=[0.1, 0.2],
                )
            )
        s.add_all(rows)
        s.commit()
        return {"id": ds.id, "reducer_id": reducer.id}


def _bounds(world):
    r = world["client"].get(f"/dataset/slug/{SLUG}/data/bounds", headers=_h(world, "u1"))
    assert r.status_code == 200, r.text
    return r.json()


def test_bounds_carry_stream_max_median_and_cluster_indexed_overview(world, streamy):
    b = _bounds(world)
    assert b["total"] == N_POINTS
    # ≤ STREAM_ORDER_INLINE_BACKFILL_MAX → backfilled inline, topic order.
    assert b["stream_key"] == "topic"
    assert b["stream_max"] == N_POINTS
    assert b["x_min"] <= b["median_x"] <= b["x_max"]
    assert b["y_min"] <= b["median_y"] <= b["y_max"]
    assert len(b["overview"]) == 1000
    assert all(len(p) == 4 for p in b["overview"])
    clusters = b["overview_clusters"]
    assert clusters, "expected distinct cluster records"
    for rec in clusters:
        assert set(rec) == {
            "cluster", "hdbscan_cluster", "cluster_topic",
            "kmeans_cluster_topic", "hdbscan_cluster_topic",
        }
    assert all(0 <= p[3] < len(clusters) for p in b["overview"])
    # The record a point indexes is that point's own cluster data.
    from shared.database.database import ReducedObject

    with world["S"]() as s:
        by_id = {
            r.id: r for r in s.query(ReducedObject)
            .filter(ReducedObject.dataset_id == streamy["id"]).all()
        }
    for pid, _x, _y, c in b["overview"][:50]:
        rec = clusters[c]
        assert rec["cluster"] == by_id[pid].kmeans_cluster
        assert rec["hdbscan_cluster_topic"] == by_id[pid].hdbscan_cluster_topic


def test_range_walk_is_disjoint_complete_and_index_paired_with_overview(world, streamy):
    c = world["client"]
    b = _bounds(world)
    size = 256
    streamed = []
    lo = 0
    while lo < b["stream_max"]:
        r = c.get(
            f"/dataset/slug/{SLUG}/data",
            params={
                "sort": "stream", "key": b["stream_key"], "fields": "map",
                "after": lo, "until": lo + size, "limit": size,
            },
            headers=_h(world, "u1"),
        )
        assert r.status_code == 200, r.text
        page = r.json()
        assert isinstance(page, list)
        for row in page:
            assert "sister_points" not in row and "centroid_point" not in row
            assert {"id", "x", "y", "title", "cluster", "hdbscan_cluster",
                    "hdbscan_cluster_topic", "object_id", "dataset_id"} <= set(row)
        streamed += [row["id"] for row in page]
        lo += size
    assert len(streamed) == N_POINTS
    assert len(set(streamed)) == N_POINTS
    # Index pairing: the overview is the stream's prefix, in order.
    assert streamed[:1000] == [p[0] for p in b["overview"]]


def test_ranges_fetched_out_of_order_or_concurrently_are_stable(world, streamy):
    """Pages are a pure function of (after, until) — the client applies
    concurrently fetched ranges in planned order, which only works if a
    range's content doesn't depend on which pages were read before it."""
    c = world["client"]
    first = c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "fields": "map", "after": 512, "until": 768, "limit": 256},
        headers=_h(world, "u1"),
    ).json()
    c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "fields": "map", "after": 0, "until": 256, "limit": 256},
        headers=_h(world, "u1"),
    )
    again = c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "fields": "map", "after": 512, "until": 768, "limit": 256},
        headers=_h(world, "u1"),
    ).json()
    assert [r["id"] for r in first] == [r["id"] for r in again]
    assert len(first) == 256


def test_legacy_offset_paging_and_full_row_shape_unchanged(world, streamy):
    c = world["client"]
    p0 = c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "limit": 500, "offset": 0},
        headers=_h(world, "u1"),
    ).json()
    p1 = c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "limit": 500, "offset": 500},
        headers=_h(world, "u1"),
    ).json()
    assert len(p0) == 500 and len(p1) == 500
    assert {r["id"] for r in p0}.isdisjoint({r["id"] for r in p1})
    # Full (non-map) rows keep every legacy key, JSON blobs included.
    for key in ("sister_points", "centroid_point", "reducer_id", "sisters"):
        assert key in p0[0]
    assert p0[0]["sister_points"] == [[0.0, 1.0]]
    # Offset pages and range pages agree.
    r0 = c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "after": 0, "until": 500, "limit": 500},
        headers=_h(world, "u1"),
    ).json()
    assert [r["id"] for r in r0] == [r["id"] for r in p0]
    # The whole-dataset fetch (no sort) still works and returns everything.
    full = c.get(f"/dataset/slug/{SLUG}/data", headers=_h(world, "u1")).json()
    assert len(full) == N_POINTS


def test_json_responses_are_gzipped_when_accepted(world, streamy):
    c = world["client"]
    # httpx advertises gzip by default and decodes transparently; look at
    # the header to prove the middleware ran, and at the raw bytes once.
    r = c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "fields": "map", "after": 0, "until": 500, "limit": 500},
        headers={**_h(world, "u1"), "Accept-Encoding": "gzip"},
    )
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"
    assert "Accept-Encoding" in r.headers.get("vary", "")
    assert len(r.json()) == 500
    # Compressed length really is what the header claims, and it decodes.
    raw = r.content  # decoded by httpx
    assert len(raw) > int(r.headers["content-length"])
    # The identity path is untouched.
    r2 = c.get(
        f"/dataset/slug/{SLUG}/data",
        params={"sort": "stream", "key": "topic", "fields": "map", "after": 0, "until": 500, "limit": 500},
        headers={**_h(world, "u1"), "Accept-Encoding": "identity"},
    )
    assert r2.status_code == 200
    assert "content-encoding" not in r2.headers
    assert r2.json() == r.json()
    # Small bodies stay uncompressed.
    r3 = c.get(f"/dataset/slug/{SLUG}", headers={**_h(world, "u1"), "Accept-Encoding": "gzip"})
    assert r3.status_code == 200
    if int(r3.headers.get("content-length", "0")) < 1024:
        assert "content-encoding" not in r3.headers


def test_new_params_keep_the_acl(world, streamy):
    c = world["client"]
    params = {"sort": "stream", "key": "topic", "fields": "map", "after": 0, "until": 100, "limit": 100}
    assert c.get(f"/dataset/slug/{SLUG}/data", params=params).status_code == 401
    assert c.get(f"/dataset/slug/{SLUG}/data", params=params, headers=_h(world, "u2")).status_code == 403
    assert c.get(f"/dataset/slug/{SLUG}/data/bounds").status_code == 401


def test_v2_bounds_carry_median_and_no_stream_max(world, monkeypatch):
    _make_v2_dataset(world, monkeypatch, "v2-bounds-median")
    b = world["client"].get(
        "/dataset/slug/v2-bounds-median/data/bounds", headers=_h(world, "u1")
    ).json()
    assert b["total"] == 3 and b["stream_key"] == "id"
    assert b["stream_max"] is None
    # ADR-078 phase B: v2 bounds carry the first-paint overview in the /data
    # stream order (unit id) with cluster records (none here: no topic set).
    assert [p[0] for p in b["overview"]] == sorted(p[0] for p in b["overview"])
    assert len(b["overview"]) == 3 and all(len(p) == 4 for p in b["overview"])
    assert all(b["overview_clusters"][p[3]] is not None for p in b["overview"])
    assert b["x_min"] <= b["median_x"] <= b["x_max"]
    assert b["y_min"] <= b["median_y"] <= b["y_max"]


def test_pg_json_stream_page_matches_python_rows(world, streamy):
    """fields=map is served by json_agg on PostgreSQL; it must be the exact
    document the Python rows path produces (keys, order, dates, floats)."""
    from shared.database.dataset_table import DatasetTable

    dt = DatasetTable()
    ds = type("D", (), {"id": streamy["id"]})()
    rd = type("R", (), {"id": streamy["reducer_id"]})()
    with world["S"]() as s:
        for kwargs in (
            {"limit": 300, "offset": 0, "after": 0, "until": 300},
            {"limit": 300, "offset": 600},
            {"limit": 50, "offset": 0, "after": 1150, "until": 1500},
        ):
            as_json = dt.get_stream_page_map_json(s, ds, rd, by_stream_order=True, **kwargs)
            as_rows = dt.get_stream_page_map_rows(s, ds, rd, by_stream_order=True, **kwargs)
            parsed = json.loads(as_json)
            assert parsed == as_rows, kwargs
            assert [list(r) for r in parsed] == [list(r) for r in as_rows]  # key order too
        # Empty range → an empty JSON array, not null.
        assert json.loads(dt.get_stream_page_map_json(s, ds, rd, limit=10, offset=0, after=5000, until=5010)) == []
        # Dates render ISO 8601 exactly like datetime.isoformat().
        from shared.database.database import ReducedObject

        row = s.query(ReducedObject).filter(ReducedObject.dataset_id == streamy["id"]).first()
        row.date = datetime.datetime(2021, 3, 4, 5, 6, 7)
        s.commit()
        page = json.loads(dt.get_stream_page_map_json(s, ds, rd, limit=2000, offset=0, after=0, until=2000))
        dated = next(r for r in page if r["id"] == row.id)
        assert dated["date"] == "2021-03-04T05:06:07"


def test_pg_json_metadata_fields_match_python_classification(world, streamy):
    """The PostgreSQL metadata serializer must classify and emit exactly what
    get_metadata_fields_for_dataset does, over the awkward shapes real CSVs
    produce: numeric strings with whitespace/exponents, mixed columns (any
    numeric value wins), NaN/inf in float columns, null-ish tokens, booleans,
    and a column with nothing usable."""
    import sqlalchemy as sa

    ds_id = streamy["id"]
    with world["S"]() as s:
        ids = [
            r[0] for r in s.execute(sa.text(
                f"SELECT object_id FROM reduced_object WHERE dataset_id = {ds_id} ORDER BY object_id LIMIT 8"
            ))
        ]
        s.execute(sa.text(
            f'CREATE TABLE "metadata-table-{ds_id}" ('
            "object_id integer, dataset_id integer, sisters integer, "
            '"year" varchar, "mixed" varchar, "score" double precision, '
            '"label" varchar, "flag" boolean, "empty" varchar, "stamp" timestamp)'
        ))
        rows = [
            (ids[0], "2001", "12", 0.5, "apple", True, "", "2020-01-01 00:00:00"),
            (ids[1], " 2005 ", "x", "NaN", " Banana ", False, "nan", None),
            (ids[2], "1e3", "", "Infinity", "NULL", None, "  ", None),
            (ids[3], "nan", None, 9.25, "cherry", True, "None", "2021-06-15 12:30:00"),
            (ids[4], "+.5", "7.", -3.0, "apple", None, None, None),
            (ids[5], None, "inf", None, "αβγ", False, "null", None),
            (ids[6], "abc", "-2e-3", 1e20, "Apple", True, None, None),
            (ids[7], "", ".25", None, "a b", None, "inf", None),
        ]
        for oid, year, mixed, score, label, flag, empty, stamp in rows:
            s.execute(
                sa.text(
                    f'INSERT INTO "metadata-table-{ds_id}" VALUES '
                    "(:oid, :ds, NULL, :year, :mixed, :score, :label, :flag, :empty, :stamp)"
                ),
                {"oid": oid, "ds": ds_id, "year": year, "mixed": mixed,
                 "score": None if score is None else float(score), "label": label,
                 "flag": flag, "empty": empty, "stamp": stamp},
            )
        s.commit()

    try:
        import main as app_main

        with world["S"]() as s:
            py = app_main.get_metadata_fields_for_dataset(s, ds_id)
            js = json.loads(app_main.get_metadata_fields_json(s, ds_id))

        def norm(fields):
            out = []
            for f in fields:
                g = dict(f)
                g["values"] = sorted(
                    ({"object_id": v["object_id"], "value": v["value"]} for v in f["values"]),
                    key=lambda v: (v["object_id"], str(v["value"])),
                )
                out.append(g)
            return out

        assert [f["name"] for f in js] == [f["name"] for f in py]
        assert norm(js) == norm(py)
        by_name = {f["name"]: f for f in js}
        assert by_name["year"]["is_numeric"] and len(by_name["year"]["values"]) == 4
        assert by_name["mixed"]["is_numeric"] and len(by_name["mixed"]["values"]) == 4
        assert by_name["score"]["is_numeric"] and len(by_name["score"]["values"]) == 4
        assert by_name["label"]["is_categorical"]
        assert by_name["label"]["unique_values"] == sorted({"apple", "Banana", "cherry", "Apple", "αβγ", "a b"})
        assert by_name["flag"]["is_numeric"] and {v["value"] for v in by_name["flag"]["values"]} == {0, 1}
        assert by_name["empty"] == {"name": "empty", "type": "VARCHAR", "values": [], "is_numeric": False, "is_categorical": False}
        assert by_name["stamp"]["is_categorical"] and len(by_name["stamp"]["values"]) == 2

        # And the endpoint serves this document, gzipped.
        c = world["client"]
        r = c.get(f"/dataset/slug/{SLUG}/metadata", headers=_h(world, "u1"))
        assert r.status_code == 200
        assert r.headers.get("content-encoding") == "gzip"
        assert [f["name"] for f in r.json()] == [f["name"] for f in py]
        assert norm(r.json()) == norm(py)
    finally:
        with world["S"]() as s:
            s.execute(sa.text(f'DROP TABLE IF EXISTS "metadata-table-{ds_id}"'))
            s.commit()


def test_metadata_summary_and_single_field_views(world, streamy):
    """?fields=summary and ?field=<name> are derived from the same columns
    as the full document — on PostgreSQL by SQL, elsewhere by
    metadata_summary.py — and agree with it."""
    import sqlalchemy as sa
    from metadata_summary import summarize_fields, SAMPLE_SIZE

    ds_id = streamy["id"]
    with world["S"]() as s:
        ids = [
            r[0] for r in s.execute(sa.text(
                f"SELECT object_id FROM reduced_object WHERE dataset_id = {ds_id} ORDER BY object_id LIMIT 300"
            ))
        ]
        s.execute(sa.text(
            f'CREATE TABLE "metadata-table-{ds_id}" ('
            'object_id integer, dataset_id integer, "year" varchar, "score" double precision, '
            '"label" varchar, "empty" varchar)'
        ))
        for i, oid in enumerate(ids):
            s.execute(
                sa.text(
                    f'INSERT INTO "metadata-table-{ds_id}" VALUES (:oid, :ds, :year, :score, :label, NULL)'
                ),
                {"oid": oid, "ds": ds_id, "year": str(1990 + i % 30),
                 "score": i / 7.0, "label": f"L{i % 9}"},
            )
        s.commit()
    try:
        c = world["client"]
        full = c.get(f"/dataset/slug/{SLUG}/metadata", headers=_h(world, "u1")).json()
        summary = c.get(f"/dataset/slug/{SLUG}/metadata", params={"fields": "summary"},
                        headers=_h(world, "u1")).json()
        expected = summarize_fields(full)
        assert [f["name"] for f in summary] == [f["name"] for f in expected]
        for got, exp in zip(summary, expected):
            assert got["values"] == [] and got["count"] == exp["count"], got["name"]
            assert got["is_numeric"] == exp["is_numeric"] and got["is_categorical"] == exp["is_categorical"]
            if exp["is_numeric"]:
                assert got["min"] == exp["min"] and got["max"] == exp["max"]
                assert got["all_integers"] == exp["all_integers"]
                assert len(got["sample"]) == min(SAMPLE_SIZE, exp["count"])
                assert set(got["sample"]) <= {v["value"] for v in next(f for f in full if f["name"] == got["name"])["values"]}
            elif exp["is_categorical"]:
                assert got["unique_values"] == exp["unique_values"]
                assert len(got["sample"]) == min(SAMPLE_SIZE, exp["count"])
            else:
                assert "sample" not in got
        by_name = {f["name"]: f for f in summary}
        assert by_name["year"]["all_integers"] is True and by_name["year"]["min"] == 1990.0
        assert by_name["score"]["all_integers"] is False
        assert by_name["empty"] == {"name": "empty", "type": "VARCHAR", "values": [], "count": 0,
                                     "is_numeric": False, "is_categorical": False}
        # A summary is a fraction of the full document.
        assert len(json.dumps(summary)) < len(json.dumps(full)) / 5

        one = c.get(f"/dataset/slug/{SLUG}/metadata", params={"field": "label"},
                    headers=_h(world, "u1")).json()
        assert len(one) == 1 and one[0]["name"] == "label"
        assert one[0] == next(f for f in full if f["name"] == "label")
        assert c.get(f"/dataset/slug/{SLUG}/metadata", params={"field": "nope"},
                     headers=_h(world, "u1")).json() == []
        # field wins over fields=summary; the id-based endpoint matches.
        both = c.get(f"/dataset/slug/{SLUG}/metadata", params={"field": "year", "fields": "summary"},
                     headers=_h(world, "u1")).json()
        assert len(both) == 1 and both[0]["values"]
        by_id = c.get(f"/dataset/{ds_id}/metadata", params={"fields": "summary"},
                      headers=_h(world, "u1")).json()
        assert by_id == summary
    finally:
        with world["S"]() as s:
            s.execute(sa.text(f'DROP TABLE IF EXISTS "metadata-table-{ds_id}"'))
            s.commit()


def test_v2_metadata_views(world, monkeypatch):
    _make_v2_dataset(world, monkeypatch, "v2-meta-views")
    c = world["client"]
    full = c.get("/dataset/slug/v2-meta-views/metadata", headers=_h(world, "u1")).json()
    summary = c.get("/dataset/slug/v2-meta-views/metadata", params={"fields": "summary"},
                    headers=_h(world, "u1")).json()
    assert [f["name"] for f in summary] == [f["name"] for f in full]
    team = next(f for f in summary if f["name"] == "Team")
    assert team["values"] == [] and team["count"] == 3 and team["min"] == 4.0 and team["max"] == 7.0
    one = c.get("/dataset/slug/v2-meta-views/metadata", params={"field": "Team"},
                headers=_h(world, "u1")).json()
    assert len(one) == 1 and len(one[0]["values"]) == 3


def test_metadata_unique_values_capped_in_sql_and_python(world, streamy, monkeypatch):
    """A high-cardinality text column (ids, titles) ships at most
    MAX_UNIQUE_VALUES distinct values — the first N in "C" order — plus the
    true unique_count and a truncated flag, identically from the SQL path
    (summary, single-field and full views) and from metadata_summary.py."""
    import sqlalchemy as sa
    import metadata_summary
    from metadata_summary import summarize_fields

    monkeypatch.setattr(metadata_summary, "MAX_UNIQUE_VALUES", 50)
    ds_id = streamy["id"]
    with world["S"]() as s:
        ids = [
            r[0] for r in s.execute(sa.text(
                f"SELECT object_id FROM reduced_object WHERE dataset_id = {ds_id} ORDER BY object_id LIMIT 300"
            ))
        ]
        s.execute(sa.text(
            f'CREATE TABLE "metadata-table-{ds_id}" ('
            'object_id integer, dataset_id integer, "pid" varchar, "label" varchar)'
        ))
        for i, oid in enumerate(ids):
            s.execute(
                sa.text(f'INSERT INTO "metadata-table-{ds_id}" VALUES (:oid, :ds, :pid, :label)'),
                {"oid": oid, "ds": ds_id, "pid": f"US{i:07d}", "label": f"L{i % 9}"},
            )
        s.commit()
    n = len(ids)
    assert n > 50
    try:
        c = world["client"]
        full = c.get(f"/dataset/slug/{SLUG}/metadata", headers=_h(world, "u1")).json()
        summary = c.get(f"/dataset/slug/{SLUG}/metadata", params={"fields": "summary"},
                        headers=_h(world, "u1")).json()
        one = c.get(f"/dataset/slug/{SLUG}/metadata", params={"field": "pid"},
                    headers=_h(world, "u1")).json()
        for doc in (full, summary, one):
            pid = next(f for f in doc if f["name"] == "pid")
            assert pid["is_categorical"] and pid["unique_count"] == n
            assert pid["unique_values_truncated"] is True
            assert pid["unique_values"] == [f"US{i:07d}" for i in range(50)]
        label = next(f for f in summary if f["name"] == "label")
        assert label["unique_count"] == 9 and "unique_values_truncated" not in label
        assert label["unique_values"] == sorted(f"L{i}" for i in range(9))
        # The full view keeps every value; only the distinct list is capped.
        assert len(next(f for f in full if f["name"] == "pid")["values"]) == n
        # Python derivation of the summary from the full document agrees.
        py = {f["name"]: f for f in summarize_fields(full)}
        for got in summary:
            exp = py[got["name"]]
            assert got["unique_values"] == exp["unique_values"]
            assert got.get("unique_count") == exp.get("unique_count")
            assert got.get("unique_values_truncated") == exp.get("unique_values_truncated")
    finally:
        with world["S"]() as s:
            s.execute(sa.text(f'DROP TABLE IF EXISTS "metadata-table-{ds_id}"'))
            s.commit()
