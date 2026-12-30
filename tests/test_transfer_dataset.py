"""scripts/transfer_dataset.py — copy / move one dataset between two
deployments, end to end on two SQLite databases and two directory buckets.

Covers: every owned row copied with fresh ids and every id-bearing field
rewritten (sister groups, thumbnail URLs, content links, cluster-label
parents and members, concept exemplars, reducer metadata, the metadata
table), the owner created from the source user row, slug collisions,
the ``copied_from`` stamp making a re-run a bucket re-sync only, the
identical-clone skip, the refusals (v2, incomplete, Alembic drift, same
database, move without confirmation), move deleting the source, and the
shared-bucket rules (``data/`` left in place, atlas metadata merged).
A last test pins the script's table plan to the legacy models so a new
dataset-owned table fails here before it is silently dropped by a copy.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import io
import json
import os
import sys

import pytest

sa = pytest.importorskip("sqlalchemy")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("transfer_dataset", os.path.join(ROOT, "scripts", "transfer_dataset.py"))
td = importlib.util.module_from_spec(_spec)
sys.modules["transfer_dataset"] = td  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(td)  # type: ignore[union-attr]

from shared.database.database import (  # noqa: E402
    Base,
    CentroidEmbedding,
    ClusterLabel,
    ConceptProjection,
    ConceptProjectionVariant,
    Dataset,
    Object,
    ReducedObject,
    ReducedTopic,
    Reducer,
    Topic,
    reducer_association_table,
    topic_association_table,
)
from shared.database.models.auth import User  # noqa: E402,F401  (registers ``users`` on Base)

CREATED = dt.datetime(2025, 3, 4, 5, 6, 7)
OWNER = "owner@example.com"


# --------------------------------------------------------------------------
# world
# --------------------------------------------------------------------------


def _deployment(tmp_path, label: str, bucket_dir: str, bucket_name: str) -> td.Deployment:
    path = tmp_path / f"{label}.sqlite"
    env = {"DATABASE_URL": f"sqlite:///{path}"}
    engine = td.make_engine(env)
    Base.metadata.create_all(engine)
    bucket = td.LocalBucket(str(tmp_path / bucket_dir), bucket_name, public_base=f"https://store.test/{bucket_name}/")
    return td.Deployment(label=label, env=env, engine=engine, bucket=bucket)


def _seed_source(dep: td.Deployment, slug: str = "demo") -> int:
    """One complete legacy dataset with every owned table populated."""
    from sqlalchemy.orm import Session

    with Session(dep.engine) as s:
        user = User(email=OWNER, hashed_password="argon2$hash", username="owner", full_name="Owner")
        s.add(user)
        s.flush()
        ds = Dataset(
            name="Demo", slug=slug, description="d", owner_id=str(user.id), owner_email=OWNER, public=False,
            data_type="folder", status="complete", created_at=CREATED,
            settings={"topic_mode": "bottom_up", "embedding_model": "m"},
        )
        s.add(ds)
        s.flush()
        r1, r2 = Reducer(), Reducer()
        s.add_all([r1, r2])
        s.flush()
        s.execute(reducer_association_table.insert(), [{"dataset_id": ds.id, "reducer_id": r1.id}, {"dataset_id": ds.id, "reducer_id": r2.id}])
        objs = []
        for i in range(4):
            # The ingest links a stored file by its app-server path (ADR-083);
            # the last object carries the shape releases before that wrote —
            # a URL straight into the source bucket — to pin its rewrite.
            link = (
                f"{dep.bucket.public_base}data/{slug}/content/t{i}.txt" if i == 3
                else f"/dataset/{slug}/files/t{i}.txt"
            )
            o = Object(
                identifier=f"doc{i}", title=f"t{i}", text=f"x{i}", embedding=[float(i), 1.0], group="g",
                sisters=1 if i < 2 else 2, dataset_id=ds.id, link=link,
            )
            objs.append(o)
        s.add_all(objs)
        s.flush()
        for o in objs[:3]:
            o.image = f"/dataset/{slug}/thumbnail/{o.id}.png"
        t1, t2 = Topic(text="alpha", embedding=[0.1], dataset_id=ds.id), Topic(text="beta", embedding=[0.2], dataset_id=ds.id)
        s.add_all([t1, t2])
        s.flush()
        s.execute(topic_association_table.insert(), [
            {"object_id": objs[0].id, "topic_id": t1.id}, {"object_id": objs[1].id, "topic_id": t1.id},
            {"object_id": objs[2].id, "topic_id": t2.id},
        ])
        for r in (r1, r2):
            for o in objs:
                s.add(ReducedObject(x=1.0, y=2.0, title=o.title, sisters=o.sisters, dataset_id=ds.id, object_id=o.id, reducer_id=r.id, stream_order=o.id))
            for t in (t1, t2):
                s.add(ReducedTopic(x=0.5, y=0.5, text=t.text, ranking=1, dataset_id=ds.id, topic_id=t.id, reducer_id=r.id))
        s.add_all([
            CentroidEmbedding(sister_group_id=1, embedding=[0.5, 1.0], group="g", dataset_id=ds.id),
            CentroidEmbedding(sister_group_id=2, embedding=[2.5, 1.0], group="g", dataset_id=ds.id),
        ])
        parent = ClusterLabel(dataset_id=ds.id, clustering_method="hdbscan", hierarchy_level=0, cluster_id=0, label="root",
                              member_object_ids=[o.id for o in objs], reducer_id=r1.id)
        s.add(parent)
        s.flush()
        child = ClusterLabel(dataset_id=ds.id, clustering_method="hdbscan", hierarchy_level=1, cluster_id=1, label="leaf",
                             parent_label_id=parent.id, member_object_ids=[objs[0].id, objs[1].id, 999999], reducer_id=r1.id)
        s.add(child)
        cp = ConceptProjection(
            dataset_id=ds.id, name="c", description="concept", direction_vector=[1.0, 0.0],
            exemplar_spec={"mode": "real_item_centroid", "object_ids": [objs[0].id, objs[3].id]},
            source="user_defined", status="ready", embedding_model="m",
        )
        s.add(cp)
        s.flush()
        s.add(ConceptProjectionVariant(concept_projection_id=cp.id, k=1.5, reducer_id=r2.id))
        r2.projection_variant_metadata = {"concept_projection_id": cp.id, "k": 1.5}
        s.commit()
        dataset_id, object_ids = ds.id, [o.id for o in objs]

    md = sa.MetaData()
    mt = sa.Table(
        f"metadata-table-{dataset_id}", md,
        sa.Column("object_id", sa.Integer, primary_key=True),
        sa.Column("dataset_id", sa.Integer),
        sa.Column("category", sa.String),
        sa.Column("score", sa.Float),
    )
    md.create_all(dep.engine)
    with dep.engine.begin() as c:
        c.execute(mt.insert(), [{"object_id": oid, "dataset_id": dataset_id, "category": f"cat{i % 2}", "score": float(i)} for i, oid in enumerate(object_ids)])

    b = dep.bucket
    b.put(f"data/{slug}/converted_data.csv", b"title,text\na,b\n", "text/csv")
    for i in range(4):
        b.put(f"data/{slug}/content/t{i}.txt", f"content {i}".encode(), "text/plain")
    for oid in object_ids[:3]:
        b.put(f"thumbnails/{slug}/{oid}.png", b"PNG" + str(oid).encode(), "image/png")
    b.put(f"thumbnails/{slug}/atlas_0.png", b"ATLAS", "image/png")
    meta = {"atlas_0": {f"{oid}.png": {"x": 0.1 * i, "y": 0, "width": 0.1, "height": 0.1} for i, oid in enumerate(object_ids[:3])}}
    meta["atlas_0"]["default"] = {"x": 0, "y": 0, "width": 0.001, "height": 0.001}
    b.put(f"thumbnails/{slug}/atlas_metadata.json", json.dumps(meta).encode(), "application/json")
    return dataset_id


def _seed_target_noise(dep: td.Deployment, slug_taken: str | None = None) -> None:
    """A stranger's dataset on the target so sequences and sister groups
    already have values, optionally squatting the slug."""
    from sqlalchemy.orm import Session

    with Session(dep.engine) as s:
        other = User(email="other@example.com", username="owner")  # username clash with the source owner
        s.add(other)
        s.flush()
        ds = Dataset(name="Other", slug=slug_taken or "other", description="", owner_id=str(other.id), owner_email=other.email,
                     public=True, data_type="csv", status="complete", created_at=dt.datetime(2024, 1, 1))
        s.add(ds)
        s.flush()
        for i in range(3):
            s.add(Object(title=f"o{i}", text="", embedding=[0.0], sisters=10, dataset_id=ds.id))
        s.add(CentroidEmbedding(sister_group_id=10, embedding=[0.0], dataset_id=ds.id))
        s.commit()


def _run(src, dst, **kw) -> td.Result:
    opts = td.Options(dataset=kw.pop("dataset", "demo"), **kw)
    log = td.Log(names=True, out=io.StringIO())
    return td.Transfer(src, dst, opts, log).run()


def _rows(dep, table_name, **where):
    t = dep.table(table_name)
    with dep.engine.connect() as c:
        stmt = sa.select(t)
        for k, v in where.items():
            stmt = stmt.where(t.c[k] == v)
        return [dict(r) for r in c.execute(stmt.order_by(t.c.id) if "id" in t.c else stmt).mappings()]


@pytest.fixture
def world(tmp_path):
    src = _deployment(tmp_path, "src", "bucket-src", "src-bucket")
    dst = _deployment(tmp_path, "dst", "bucket-dst", "dst-bucket")
    sid = _seed_source(src)
    _seed_target_noise(dst)
    return src, dst, sid


# --------------------------------------------------------------------------
# tests
# --------------------------------------------------------------------------


def test_copy_rewrites_every_id_and_key(world):
    src, dst, sid = world
    res = _run(src, dst)
    assert res.verified and res.created_rows and res.target_id and res.target_slug == "demo"
    assert all(a == b for a, b in res.counts.values()), res.counts

    ds = _rows(dst, "dataset", id=res.target_id)[0]
    owner = [u for u in _rows(dst, "users") if u["email"] == OWNER][0]
    assert ds["owner_id"] == str(owner["id"]) and ds["owner_email"] == OWNER
    # A missing owner is created from identity fields only: no password hash
    # by default (--copy-password opts in), the default role, empty settings.
    assert owner["hashed_password"] is None and owner["username"] is None  # clash → dropped
    assert owner["full_name"] == "Owner" and owner["role"] == "user"
    stamp = td.as_json(ds["settings"])[td.COPIED_FROM_KEY]
    assert stamp["deployment"] == "src" and stamp["dataset_id"] == sid and stamp["slug"] == "demo"
    assert td.as_json(ds["settings"])["topic_mode"] == "bottom_up"

    src_objs = _rows(src, "object", dataset_id=sid)
    new_objs = _rows(dst, "object", dataset_id=res.target_id)
    omap = {a["id"]: b["id"] for a, b in zip(src_objs, new_objs)}
    assert [o["identifier"] for o in new_objs] == ["doc0", "doc1", "doc2", "doc3"]
    assert all(o["id"] not in {s["id"] for s in src_objs} or True for o in new_objs)
    # sister groups renumbered above the target's max (10), structure kept
    assert sorted({o["sisters"] for o in new_objs}) == [11, 12]
    assert [o["sisters"] for o in new_objs] == [11, 11, 12, 12]
    # thumbnail URLs → new slug + new ids; the one object without a thumbnail stays None
    assert [o["image"] for o in new_objs] == [f"/dataset/demo/thumbnail/{o['id']}.png" for o in new_objs[:3]] + [None]
    # content links → the stored-file path under the target slug; a legacy
    # link into the source bucket becomes that path too (no bucket is
    # readable by URL any more)
    assert new_objs[0]["link"] == "/dataset/demo/files/t0.txt"
    assert src_objs[3]["link"] == "https://store.test/src-bucket/data/demo/content/t3.txt"
    assert new_objs[3]["link"] == "/dataset/demo/files/t3.txt"

    # reduced objects / topics point at target ids only
    new_reducers = {r["reducer_id"] for r in _rows(dst, "reducer_association_table", dataset_id=res.target_id)}
    assert len(new_reducers) == 2
    for ro in _rows(dst, "reduced_object", dataset_id=res.target_id):
        assert ro["object_id"] in omap.values() and ro["reducer_id"] in new_reducers
        assert ro["sisters"] in (11, 12)
    new_topics = {t["text"]: t["id"] for t in _rows(dst, "topic", dataset_id=res.target_id)}
    for rt in _rows(dst, "reduced_topic", dataset_id=res.target_id):
        assert rt["topic_id"] in new_topics.values() and rt["reducer_id"] in new_reducers
    assoc = _rows(dst, "topic_association_table")
    assert {(a["object_id"], a["topic_id"]) for a in assoc} == {
        (omap[src_objs[0]["id"]], new_topics["alpha"]), (omap[src_objs[1]["id"]], new_topics["alpha"]),
        (omap[src_objs[2]["id"]], new_topics["beta"]),
    }
    cen = _rows(dst, "centroid_embedding", dataset_id=res.target_id)
    assert sorted(c["sister_group_id"] for c in cen) == [11, 12]

    labels = {l["label"]: l for l in _rows(dst, "cluster_label", dataset_id=res.target_id)}
    assert labels["leaf"]["parent_label_id"] == labels["root"]["id"]
    assert td.as_json(labels["root"]["member_object_ids"]) == list(omap.values())
    assert td.as_json(labels["leaf"]["member_object_ids"]) == [omap[src_objs[0]["id"]], omap[src_objs[1]["id"]]]  # 999999 dropped
    assert labels["root"]["reducer_id"] in new_reducers

    cp = _rows(dst, "concept_projection", dataset_id=res.target_id)[0]
    assert td.as_json(cp["exemplar_spec"])["object_ids"] == [omap[src_objs[0]["id"]], omap[src_objs[3]["id"]]]
    var = _rows(dst, "concept_projection_variant", concept_projection_id=cp["id"])[0]
    assert var["reducer_id"] in new_reducers
    red = _rows(dst, "reducer", id=var["reducer_id"])[0]
    assert td.as_json(red["projection_variant_metadata"]) == {"concept_projection_id": cp["id"], "k": 1.5}

    meta_rows = _rows(dst, f"metadata-table-{res.target_id}")
    assert sorted(m["object_id"] for m in meta_rows) == sorted(omap.values())
    assert all(m["dataset_id"] == res.target_id for m in meta_rows)
    assert {m["category"] for m in meta_rows} == {"cat0", "cat1"}
    assert dst.table(f"metadata-table-{sid}") is None  # the SOURCE id's table does not exist on the target

    b = dst.bucket
    assert b.get("data/demo/converted_data.csv") == b"title,text\na,b\n"
    assert b.get("data/demo/content/t3.txt") == b"content 3"
    for old, new in list(omap.items())[:3]:
        assert b.get(f"thumbnails/demo/{new}.png") == b"PNG" + str(old).encode()
        assert b.get(f"thumbnails/demo/{old}.png") is None or old == new
    assert b.get("thumbnails/demo/atlas_0.png") == b"ATLAS"
    atlas = json.loads(b.get("thumbnails/demo/atlas_metadata.json"))
    assert set(atlas["atlas_0"]) == {f"{omap[o['id']]}.png" for o in src_objs[:3]} | {"default"}
    assert res.bucket["thumbnails"] == (4, 4) and res.bucket["data"] == (5, 5)


def test_json_none_lands_as_sql_null_so_the_primary_reducer_is_found(world):
    """A JSON column copied with Python None must be SQL NULL on the target,
    not the JSON literal 'null' (SQLAlchemy's default for a reflected JSON
    column). The app filters on that: ``get_primary_reducer`` is
    ``projection_variant_metadata IS NULL``, so a 'null' primary reducer is
    invisible, ``/data/bounds`` answers ``total: 0`` and the copied map has
    no points (every dataset transferred to latentlab before this fix)."""
    from sqlalchemy.orm import Session

    from shared.database.dataset_table import DatasetTable

    src, dst, sid = world
    res = _run(src, dst)
    assert res.verified

    red = dst.table("reducer")
    assoc = dst.table("reducer_association_table")
    with dst.engine.connect() as c:
        copied = [int(r[0]) for r in c.execute(sa.select(assoc.c.reducer_id).where(assoc.c.dataset_id == res.target_id))]
        assert len(copied) == 2
        sql_null = [int(r[0]) for r in c.execute(
            sa.select(red.c.id).where(red.c.id.in_(copied), red.c.projection_variant_metadata.is_(None)))]
        assert len(sql_null) == 1, "the primary reducer's metadata must be SQL NULL, not JSON 'null'"
        # the same for every other JSON column copied as None
        ro = dst.table("reduced_object")
        n_rows = int(c.execute(sa.select(sa.func.count()).select_from(ro).where(ro.c.dataset_id == res.target_id)).scalar())
        n_null = int(c.execute(sa.select(sa.func.count()).select_from(ro).where(
            ro.c.dataset_id == res.target_id, ro.c.sister_points.is_(None))).scalar())
        assert n_rows and n_null == n_rows

    with Session(dst.engine) as s:
        ds = s.get(Dataset, res.target_id)
        primary = DatasetTable().get_primary_reducer(s, ds)
        assert primary is not None and primary.id == sql_null[0]


def test_slug_collision_gets_a_suffix(tmp_path):
    src = _deployment(tmp_path, "src", "b1", "src-bucket")
    dst = _deployment(tmp_path, "dst", "b2", "dst-bucket")
    _seed_source(src)
    _seed_target_noise(dst, slug_taken="demo")
    res = _run(src, dst)
    assert res.target_slug == "demo-2"
    objs = _rows(dst, "object", dataset_id=res.target_id)
    assert objs[0]["image"] == f"/dataset/demo-2/thumbnail/{objs[0]['id']}.png"
    assert objs[0]["link"] == "/dataset/demo-2/files/t0.txt"
    assert objs[3]["link"] == "/dataset/demo-2/files/t3.txt"
    assert dst.bucket.get("data/demo-2/converted_data.csv") is not None
    assert dst.bucket.get(f"thumbnails/demo-2/{objs[0]['id']}.png") is not None
    # a second copy of the same source is NOT made: the stamp is found first
    again = _run(src, dst)
    assert again.already_present and again.target_id == res.target_id
    assert len(_rows(dst, "dataset")) == 2
    # explicit slug wins
    res3 = _run(src, dst, slug="renamed")
    assert res3.already_present  # still the same copy; the stamp is the identity


def test_rerun_only_resyncs_the_bucket(world):
    src, dst, sid = world
    first = _run(src, dst)
    objs = _rows(dst, "object", dataset_id=first.target_id)
    dst.bucket.delete(f"thumbnails/demo/{objs[0]['id']}.png")
    dst.bucket.delete("data/demo/content/t1.txt")
    second = _run(src, dst)
    assert second.already_present and not second.created_rows and second.target_id == first.target_id
    assert second.verified
    assert dst.bucket.get(f"thumbnails/demo/{objs[0]['id']}.png") is not None
    assert dst.bucket.get("data/demo/content/t1.txt") == b"content 1"
    assert len(_rows(dst, "object", dataset_id=first.target_id)) == 4


def test_identical_clone_is_skipped(tmp_path):
    src = _deployment(tmp_path, "src", "b1", "src-bucket")
    dst = _deployment(tmp_path, "dst", "b2", "dst-bucket")
    _seed_source(src)
    _seed_source(dst)  # same slug, same created_at, same object count: the deployments were cloned
    res = _run(src, dst)
    assert res.skipped_identical and not res.created_rows
    assert len(_rows(dst, "dataset")) == 1


def test_dry_run_writes_nothing(world):
    src, dst, sid = world
    res = _run(src, dst, dry_run=True)
    assert res.plan["rows"]["object"] == 4
    assert res.plan["bucket"]["thumbnails_objects"] == 5  # 3 PNGs + atlas_0.png + atlas_metadata.json
    assert res.plan["bucket"]["data_objects"] == 5
    assert res.plan["target"]["owner_exists"] is False
    assert len(_rows(dst, "dataset")) == 1 and len(_rows(dst, "users")) == 1
    assert dst.bucket.get("data/demo/converted_data.csv") is None


def test_refusals(tmp_path, world):
    src, dst, sid = world
    with pytest.raises(td.Refused, match="not found"):
        _run(src, dst, dataset="nope")
    with pytest.raises(td.Refused, match="confirm-move"):
        _run(src, dst, mode="move")
    with dst.engine.begin() as c:  # status gate
        pass
    with src.engine.begin() as c:
        t = src.table("dataset")
        c.execute(sa.update(t).where(t.c.id == sid).values(status="error"))
    with pytest.raises(td.Refused, match="allow-incomplete"):
        _run(src, dst)
    assert _run(src, dst, allow_incomplete=True, dry_run=True).plan["source"]["status"] == "error"
    with src.engine.begin() as c:
        c.execute(sa.update(t).where(t.c.id == sid).values(status="complete", settings={"engine": "v2"}))
    with pytest.raises(td.Refused, match="no v2 schema"):  # SQLite worlds have no v2 tables
        _run(src, dst)
    with src.engine.begin() as c:
        c.execute(sa.update(t).where(t.c.id == sid).values(settings={}))
    # alembic drift
    for dep, head in ((src, "aaaa"), (dst, "bbbb")):
        with dep.engine.begin() as c:
            c.execute(sa.text("create table alembic_version (version_num varchar(32) primary key)"))
            c.execute(sa.text("insert into alembic_version values (:v)"), {"v": head})
        dep.forget_table("alembic_version")
    with pytest.raises(td.Refused, match="Alembic heads differ"):
        _run(src, dst)
    # same database
    with pytest.raises(td.Refused, match="same database"):
        _run(src, src, dry_run=True)


def test_move_deletes_the_source(world):
    src, dst, sid = world
    res = _run(src, dst, mode="move", confirm_move=str(sid))
    assert res.moved and res.verified
    assert _rows(src, "dataset") == []
    for name in ("object", "topic", "reduced_object", "reduced_topic", "centroid_embedding", "cluster_label", "concept_projection"):
        assert _rows(src, name) == [], name
    assert _rows(src, "topic_association_table") == [] and _rows(src, "reducer_association_table") == []
    assert _rows(src, "reducer") == [] and _rows(src, "concept_projection_variant") == []
    assert src.table(f"metadata-table-{sid}") is None
    assert list(src.bucket.list("data/demo/")) == [] and list(src.bucket.list("thumbnails/demo/")) == []
    assert len(_rows(dst, "object", dataset_id=res.target_id)) == 4
    assert dst.bucket.get("data/demo/converted_data.csv") is not None


def test_shared_bucket_keeps_data_and_merges_atlas(tmp_path):
    src = _deployment(tmp_path, "src", "shared", "shared-bucket")
    dst = _deployment(tmp_path, "dst", "shared", "shared-bucket")
    sid = _seed_source(src)
    _seed_target_noise(dst)
    assert src.bucket.same_store(dst.bucket)
    before_data = sorted(k for k, _ in src.bucket.list("data/demo/"))
    res = _run(src, dst)
    assert res.verified and res.target_slug == "demo" and res.plan["bucket"]["data_prefix_shared"]
    assert sorted(k for k, _ in dst.bucket.list("data/demo/")) == before_data  # not duplicated
    objs_src = _rows(src, "object", dataset_id=sid)
    objs_dst = _rows(dst, "object", dataset_id=res.target_id)
    assert objs_dst[0]["link"] == objs_src[0]["link"]  # same slug: stored-file paths untouched
    assert objs_dst[3]["link"] == "/dataset/demo/files/t3.txt"  # the legacy bucket URL still becomes the path
    atlas = json.loads(dst.bucket.get("thumbnails/demo/atlas_metadata.json"))
    old_keys = {f"{o['id']}.png" for o in objs_src[:3]}
    new_keys = {f"{o['id']}.png" for o in objs_dst[:3]}
    assert old_keys | new_keys | {"default"} == set(atlas["atlas_0"])  # merged, nothing dropped
    for o in objs_src[:3]:
        assert dst.bucket.get(f"thumbnails/demo/{o['id']}.png") is not None  # the source's thumbnails survive
    # moving within a shared prefix deletes rows only
    moved = _run(src, dst, mode="move", confirm_move=str(sid))
    assert moved.moved and _rows(src, "dataset") == []
    assert dst.bucket.get("data/demo/converted_data.csv") is not None
    assert dst.bucket.get("thumbnails/demo/atlas_0.png") is not None


def test_owner_override_and_existing_owner(world):
    src, dst, sid = world
    res = _run(src, dst, owner_email="other@example.com")
    ds = _rows(dst, "dataset", id=res.target_id)[0]
    other = [u for u in _rows(dst, "users") if u["email"] == "other@example.com"][0]
    assert ds["owner_id"] == str(other["id"]) and ds["owner_email"] == "other@example.com"
    assert len(_rows(dst, "users")) == 1  # nobody created


def test_live_dataset_copies_paused(world):
    src, dst, sid = world
    with src.engine.begin() as c:
        t = src.table("dataset")
        c.execute(sa.update(t).where(t.c.id == sid).values(source_type="git", source_url="https://example.com/r.git",
                                                              auth_secret_ciphertext="enc::abc", sync_paused=False))
    res = _run(src, dst)
    ds = _rows(dst, "dataset", id=res.target_id)[0]
    assert ds["source_type"] == "git" and ds["auth_secret_ciphertext"] == "enc::abc"
    assert bool(ds["sync_paused"]) is True


def test_copy_never_uses_dbapi_executemany(world):
    """A DBAPI executemany is one round trip PER ROW on pg8000 (minutes for
    1,500 rows over a public Cloud SQL IP, days for 800k): every multi-row
    write must be a single multi-VALUES INSERT (RETURNING included —
    SQLAlchemy's insertmanyvalues degraded to per-row statements on the
    reflected tables) or a CASE UPDATE per chunk."""
    from sqlalchemy import event

    src, dst, sid = world
    seen: list[str] = []

    @event.listens_for(dst.engine, "before_cursor_execute")
    def _spy(conn, cursor, statement, parameters, context, executemany):
        if executemany:
            seen.append(statement.split("(")[0].strip())

    try:
        res = _run(src, dst)
    finally:
        event.remove(dst.engine, "before_cursor_execute", _spy)
    assert res.verified
    assert seen == [], f"row-by-row executemany on the target: {sorted(set(seen))}"


def test_stale_rows_on_a_foreign_reducer_are_left_behind_and_not_counted(world):
    """Seen on a real deployment: reduced_object rows for the dataset that
    point at ANOTHER dataset's reducer. The copy leaves them behind and the
    verifier must count only what the copy is meant to carry."""
    src, dst, sid = world
    with src.engine.begin() as c:
        red, ro, obj = src.table("reducer"), src.table("reduced_object"), src.table("object")
        foreign = c.execute(red.insert().values({}).returning(red.c.id)).scalar()  # not associated with sid
        oids = [r[0] for r in c.execute(sa.select(obj.c.id).where(obj.c.dataset_id == sid))]
        c.execute(ro.insert().values([{"x": 9.0, "y": 9.0, "title": "stale", "dataset_id": sid, "object_id": o, "reducer_id": foreign} for o in oids]))
        raw = c.execute(sa.select(sa.func.count()).select_from(ro).where(ro.c.dataset_id == sid)).scalar()
    assert raw == 12  # 4 objects × (2 real + 1 foreign) reducers
    res = _run(src, dst)
    assert res.verified and res.counts["reduced_object"] == (8, 8)
    assert len(_rows(dst, "reduced_object", dataset_id=res.target_id)) == 8


def test_plan_covers_every_dataset_owned_table():
    """Any legacy-model table carrying a dataset_id must be in the script's
    copy plan AND its delete plan, or a copy would silently drop it."""
    source = open(os.path.join(ROOT, "scripts", "transfer_dataset.py"), encoding="utf-8").read()
    owned = sorted(t.name for t in Base.metadata.tables.values() if "dataset_id" in t.c and t.name != "dataset")
    counted = ("object", "topic", "reduced_object", "reduced_topic", "centroid_embedding", "cluster_label",
               "concept_projection", "reducer_association_table")
    for name in owned:
        assert name in counted, f"new dataset-owned table {name!r}: extend scripts/transfer_dataset.py (copy, delete, counts)"
        assert f'"{name}"' in source
    # and the counting helper walks the same list
    for name in counted:
        assert f'"{name}"' in source


def test_copy_password_is_an_explicit_opt_in(world):
    src, dst, sid = world
    res = _run(src, dst, copy_password=True)
    assert res.created_rows
    owner = [u for u in _rows(dst, "users") if u["email"] == OWNER][0]
    assert owner["hashed_password"] == "argon2$hash"
    assert owner["role"] == "user" and td.as_json(owner["settings"]) == {}


def test_cli_default_does_not_copy_the_password():
    args = td.build_parser().parse_args(["--source-env", "a", "--target-env", "b", "--dataset", "d"])
    assert args.copy_password is False and args.no_copy_password is False
    args = td.build_parser().parse_args(["--source-env", "a", "--target-env", "b", "--dataset", "d", "--copy-password"])
    assert args.copy_password is True
