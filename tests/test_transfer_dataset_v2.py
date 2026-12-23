"""scripts/transfer_dataset.py — the v2-engine lane, on two scratch
pgvector Postgres databases (the content, embedding, projection and topic
planes need real ``vector`` columns). Skips without TEST_DATABASE_URL.

A v2 dataset is seeded through the real ORM models (every table a complete
v2 dataset owns, plus the legacy-shaped rows v2 also writes: a reducer, a
concept projection with its variant projection, and cluster labels with
WIRE member ids), copied to the second database, and checked field by
field: vectors round-trip as text, every id-bearing column and JSON key is
rewritten (sources, spaces, items, chunk sets, chunks, projections incl.
``aligned_to`` / ``params`` / ``model_ref``, topic parents and members,
wire ids in labels and exemplars), the id-keyed bucket prefixes move with
the dataset, the per-item thumbnails are renamed to the new wire ids, a
re-run is a bucket re-sync, and a move purges the source in the order of
``shared/database/v2/purge.py``.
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

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("transfer_dataset_v2mod", os.path.join(ROOT, "scripts", "transfer_dataset.py"))
td = importlib.util.module_from_spec(_spec)
sys.modules["transfer_dataset_v2mod"] = td
_spec.loader.exec_module(td)  # type: ignore[union-attr]

from shared.database.database import (  # noqa: E402
    Base, ClusterLabel, ConceptProjection, ConceptProjectionVariant, Dataset, Reducer, reducer_association_table,
)
from shared.database.models.auth import User  # noqa: E402
from shared.database.v2.models import (  # noqa: E402
    Chunk, ChunkEmbedding, ChunkSet, EmbeddingSpace, Item, ItemEmbedding, ItemTopicExtraction, ItemVersion,
    MetadataField, Projection, ProjectionPoint, Source, SpaceAlignment, TopicMember, TopicNode, TopicSet, V2Base,
)

WIRE = td.WIRE_ID_OFFSET
OWNER = "v2owner@example.com"
CREATED = dt.datetime(2026, 1, 2, 3, 4, 5)


def _scratch(name: str) -> str:
    base, _, _db = TEST_DB_URL.rpartition("/")
    return f"{base}/{name}"


def _fresh_db(name: str) -> sa.Engine:
    admin = sa.create_engine(TEST_DB_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(sa.text(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{name}' AND pid <> pg_backend_pid()"))
        c.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}"'))
        c.execute(sa.text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    eng = sa.create_engine(_scratch(name))
    with eng.begin() as c:
        c.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(eng)
    V2Base.metadata.create_all(eng)
    return eng


def _deployment(tmp_path, label: str, dbname: str, bucket_dir: str, bucket_name: str) -> td.Deployment:
    url = _scratch(dbname)
    engine = _fresh_db(dbname)
    bucket = td.LocalBucket(str(tmp_path / bucket_dir), bucket_name, public_base=f"https://store.test/{bucket_name}/")
    return td.Deployment(label=label, env={"DATABASE_URL": url}, engine=engine, bucket=bucket)


def _seed_v2(dep: td.Deployment, slug: str = "v2demo") -> dict:
    from sqlalchemy.orm import Session

    with Session(dep.engine) as s:
        user = User(email=OWNER, hashed_password="argon2$v2", settings={})
        s.add(user)
        s.flush()
        ds = Dataset(
            name="V2 demo", slug=slug, description="", owner_id=str(user.id), owner_email=OWNER, public=False,
            data_type="csv", status="complete", created_at=CREATED,
            settings={"engine": "v2", "embedding_provider": "openai", "embedding_model": "fake", "topic_mode": "top_down"},
        )
        s.add(ds)
        s.flush()
        sid = ds.id
        source = Source(dataset_id=sid, adapter_type="upload", config={"field_map": {"title": "Title"}}, paused=False)
        s.add(source)
        s.flush()
        space = EmbeddingSpace(dataset_id=sid, name="primary", provider="openai", model="fake", dims=3, is_primary=True,
                               signature={"provider": "openai", "model": "fake", "dims": 3})
        space2 = EmbeddingSpace(dataset_id=sid, name="secondary", provider="openai", model="fake2", dims=3, is_primary=False)
        s.add_all([space, space2])
        s.flush()
        items = []
        for i in range(3):
            it = Item(dataset_id=sid, source_id=source.id, native_id=f"row-{i}", content_hash=f"h{i}" * 8, title=f"Item {i}",
                      link=f"https://example.org/{i}", event_date=dt.datetime(2025, 1, i + 1), item_metadata={"n": i},
                      raw_ref=f"v2/raw/{sid}/batch-0001.json#{i}", lifecycle="active")
            items.append(it)
        s.add_all(items)
        s.flush()
        chunks = []
        for i, it in enumerate(items):
            s.add(ItemVersion(item_id=it.id, version=1, content_hash=it.content_hash, raw_ref=it.raw_ref))
            cs = ChunkSet(item_id=it.id, item_version=1, strategy="whole", params={})
            s.add(cs)
            s.flush()
            for j in range(2 if i == 0 else 1):
                ch = Chunk(chunk_set_id=cs.id, ordinal=j, text=f"text {i}.{j}", content_hash=f"c{i}{j}" * 8, span={"field": "text"})
                s.add(ch)
                chunks.append((it, ch))
        s.flush()
        for it, ch in chunks:
            s.add(ChunkEmbedding(chunk_id=ch.id, space_id=space.id, vector=[float(ch.ordinal), float(it.id % 7), 0.5]))
        for i, it in enumerate(items):
            s.add(ItemEmbedding(item_id=it.id, space_id=space.id, vector=[float(i), 1.0, -0.25], method="mean"))
        s.add_all([MetadataField(dataset_id=sid, name="n", value_type="number", stats={"min": 0, "max": 2}),
                   MetadataField(dataset_id=sid, name="Title", value_type="string", is_categorical=True)])
        s.add(SpaceAlignment(space_a_id=space.id, space_b_id=space2.id, method="procrustes", quality={"r2": 0.9}))
        promoted = Projection(dataset_id=sid, space_id=space.id, unit_type="item", method="pca", params={"fitted_units": 3},
                              generation=1, state="promoted", promoted_at=CREATED)
        s.add(promoted)
        s.flush()
        promoted.model_ref = f"v2/projections/{sid}/{promoted.id}/model.pkl"
        for i, it in enumerate(items):
            s.add(ProjectionPoint(projection_id=promoted.id, unit_id=it.id, x=float(i), y=float(-i)))
        reducer = Reducer()
        s.add(reducer)
        s.flush()
        s.execute(reducer_association_table.insert(), [{"dataset_id": sid, "reducer_id": reducer.id}])
        concept = ConceptProjection(dataset_id=sid, name="c", description="concept", direction_vector=[1.0, 0.0, 0.0],
                                    exemplar_spec={"mode": "real_item_centroid", "object_ids": [WIRE + items[0].id, WIRE + items[2].id]},
                                    source="user_defined", status="ready", embedding_model="fake")
        s.add(concept)
        s.flush()
        s.add(ConceptProjectionVariant(concept_projection_id=concept.id, k=1.5, reducer_id=reducer.id))
        reducer.projection_variant_metadata = {"concept_projection_id": concept.id, "k": 1.5}
        variant = Projection(dataset_id=sid, space_id=space.id, unit_type="item", method="concept_variant",
                             params={"concept_projection_id": concept.id, "k": 1.5, "reducer_id": reducer.id, "fitted_units": 3},
                             generation=0, state="variant", aligned_to=promoted.id)
        s.add(variant)
        s.flush()
        for i, it in enumerate(items):
            s.add(ProjectionPoint(projection_id=variant.id, unit_id=it.id, x=float(i) * 2, y=0.0))
        tset = TopicSet(dataset_id=sid, producer="top_down", projection_id=promoted.id, generation=1, state="active", params={"k": 2})
        s.add(tset)
        s.flush()
        root = TopicNode(topic_set_id=tset.id, canonical_text="root", level=1, member_count=3, embedding=[0.1, 0.2, 0.3], rank=0)
        s.add(root)
        s.flush()
        leaf = TopicNode(topic_set_id=tset.id, canonical_text="leaf", level=0, parent_id=root.id, member_count=2,
                         aliases=["l", "leafy"], embedding=[0.3, 0.2, 0.1], rank=1)
        s.add(leaf)
        s.flush()
        s.add_all([TopicMember(topic_id=leaf.id, unit_id=items[0].id, provenance="assign"),
                   TopicMember(topic_id=leaf.id, unit_id=items[1].id, provenance="assign"),
                   TopicMember(topic_id=root.id, unit_id=items[2].id, provenance="assign")])
        for it in items:
            s.add(ItemTopicExtraction(item_id=it.id, content_hash=it.content_hash, topics=["a", "b"]))
        label_root = ClusterLabel(dataset_id=sid, clustering_method="hdbscan", hierarchy_level=0, cluster_id=0, label="all",
                                  member_object_ids=[WIRE + it.id for it in items], reducer_id=reducer.id)
        s.add(label_root)
        s.flush()
        s.add(ClusterLabel(dataset_id=sid, clustering_method="hdbscan", hierarchy_level=1, cluster_id=1, label="some",
                           parent_label_id=label_root.id, member_object_ids=[WIRE + items[0].id, WIRE + 424242], reducer_id=reducer.id))
        s.commit()
        out = {"id": sid, "items": [it.id for it in items], "promoted": promoted.id, "variant": variant.id,
               "reducer": reducer.id, "concept": concept.id, "space": space.id}

    b = dep.bucket
    b.put(f"data/{slug}/converted_data.csv", b"Title\na\nb\nc\n", "text/csv")
    for wid in (WIRE + out["items"][0], WIRE + out["items"][1]):
        b.put(f"thumbnails/{slug}/{wid}.png", b"PNG" + str(wid).encode(), "image/png")
    b.put(f"thumbnails/{slug}/atlas_0.png", b"ATLAS", "image/png")
    meta = {"atlas_0": {f"{WIRE + out['items'][0]}.png": {"x": 0, "y": 0, "width": 0.1, "height": 0.1},
                        f"{WIRE + out['items'][1]}.png": {"x": 0.1, "y": 0, "width": 0.1, "height": 0.1},
                        "default": {"x": 0, "y": 0, "width": 0.001, "height": 0.001}}}
    b.put(f"thumbnails/{slug}/atlas_metadata.json", json.dumps(meta).encode(), "application/json")
    b.put(f"v2/raw/{out['id']}/batch-0001.json", b'{"deliveries": []}', "application/json")
    b.put(f"v2/projections/{out['id']}/{out['promoted']}/model.pkl", b"PICKLE", "application/octet-stream")
    return out


def _seed_noise(dep: td.Deployment) -> None:
    """Rows on the target so every sequence is past the source's ids."""
    from sqlalchemy.orm import Session

    with Session(dep.engine) as s:
        u = User(email="noise@example.com", settings={})
        s.add(u)
        s.flush()
        ds = Dataset(name="noise", slug="noise", description="", owner_id=str(u.id), owner_email=u.email, public=True,
                     data_type="csv", status="complete", settings={"engine": "v2"})
        s.add(ds)
        s.flush()
        src = Source(dataset_id=ds.id, adapter_type="upload")
        sp = EmbeddingSpace(dataset_id=ds.id, provider="openai", model="fake", dims=3)
        s.add_all([src, sp])
        s.flush()
        for i in range(5):
            it = Item(dataset_id=ds.id, source_id=src.id, native_id=f"n{i}", content_hash="n" * 64)
            s.add(it)
            s.flush()
            cs = ChunkSet(item_id=it.id, item_version=1, strategy="whole")
            s.add(cs)
            s.flush()
            s.add(Chunk(chunk_set_id=cs.id, ordinal=0, text="noise"))
        pr = Projection(dataset_id=ds.id, space_id=sp.id, method="pca", state="promoted")
        ts = TopicSet(dataset_id=ds.id, producer="top_down", state="active")
        s.add_all([pr, ts, Reducer(), Reducer()])
        s.flush()
        s.add(TopicNode(topic_set_id=ts.id, canonical_text="noise"))
        s.commit()


def _run(src, dst, **kw) -> td.Result:
    opts = td.Options(dataset=kw.pop("dataset", "v2demo"), **kw)
    return td.Transfer(src, dst, opts, td.Log(names=True, out=io.StringIO())).run()


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("v2xfer")
    src = _deployment(tmp, "src", "latentlab_transfer_v2_src", "bucket-src", "src-bucket")
    dst = _deployment(tmp, "dst", "latentlab_transfer_v2_dst", "bucket-dst", "dst-bucket")
    seed = _seed_v2(src)
    _seed_noise(dst)
    yield src, dst, seed
    for dep in (src, dst):
        dep.engine.dispose()


def test_v2_copy_rewrites_every_plane(world):
    from sqlalchemy.orm import Session

    src, dst, seed = world
    res = _run(src, dst)
    assert res.engine == "v2" and res.verified and res.created_rows
    assert all(a == b for a, b in res.counts.values()), res.counts
    assert res.counts["item"] == (3, 3) and res.counts["chunk"] == (4, 4) and res.counts["chunk_embedding"] == (4, 4)
    assert res.counts["projection"] == (2, 2) and res.counts["projection_point"] == (6, 6)
    assert res.counts["topic_node"] == (2, 2) and res.counts["topic_member"] == (3, 3)
    assert res.counts["space_alignment"] == (1, 1) and res.counts["metadata_field"] == (2, 2)
    assert res.counts["cluster_label"] == (2, 2) and res.counts["concept_projection_variant"] == (1, 1)
    new_id = res.target_id

    with Session(dst.engine) as s:
        ds = s.get(Dataset, new_id)
        assert ds.slug == "v2demo" and ds.settings["engine"] == "v2"
        assert ds.settings["copied_from"] == {"deployment": "src", "dataset_id": seed["id"], "slug": "v2demo", "at": ds.settings["copied_from"]["at"]}
        owner = s.query(User).filter(User.email == OWNER).one()
        # Identity fields only by default: the password hash is not copied
        # unless --copy-password is passed.
        assert ds.owner_id == str(owner.id) and owner.hashed_password is None

        items = s.query(Item).filter(Item.dataset_id == new_id).order_by(Item.id).all()
        assert [i.native_id for i in items] == ["row-0", "row-1", "row-2"]
        assert all(i.id not in seed["items"] for i in items)  # fresh ids (the noise rows pushed the sequence)
        imap = dict(zip(seed["items"], [i.id for i in items]))
        source = s.query(Source).filter(Source.dataset_id == new_id).one()
        assert all(i.source_id == source.id for i in items) and source.paused is False
        assert [i.raw_ref for i in items] == [f"v2/raw/{new_id}/batch-0001.json#{k}" for k in range(3)]
        versions = s.query(ItemVersion).filter(ItemVersion.item_id.in_(imap.values())).all()
        assert len(versions) == 3 and all(v.raw_ref.startswith(f"v2/raw/{new_id}/") for v in versions)

        spaces = {sp.name: sp for sp in s.query(EmbeddingSpace).filter(EmbeddingSpace.dataset_id == new_id)}
        assert set(spaces) == {"primary", "secondary"} and spaces["primary"].signature["dims"] == 3
        iemb = {e.item_id: e.vector for e in s.query(ItemEmbedding).filter(ItemEmbedding.item_id.in_(imap.values()))}
        assert iemb[imap[seed["items"][1]]] == [1.0, 1.0, -0.25]  # vectors round-trip through text
        assert all(e.space_id == spaces["primary"].id for e in s.query(ItemEmbedding).filter(ItemEmbedding.item_id.in_(imap.values())))
        chunk_sets = s.query(ChunkSet).filter(ChunkSet.item_id.in_(imap.values())).all()
        chunks = s.query(Chunk).filter(Chunk.chunk_set_id.in_([c.id for c in chunk_sets])).order_by(Chunk.id).all()
        assert sorted(c.text for c in chunks) == ["text 0.0", "text 0.1", "text 1.0", "text 2.0"]
        cemb = s.query(ChunkEmbedding).filter(ChunkEmbedding.chunk_id.in_([c.id for c in chunks])).all()
        assert len(cemb) == 4 and all(len(e.vector) == 3 for e in cemb)
        align = s.query(SpaceAlignment).filter(SpaceAlignment.space_a_id == spaces["primary"].id).one()
        assert align.space_b_id == spaces["secondary"].id and align.quality == {"r2": 0.9}

        projections = {p.method: p for p in s.query(Projection).filter(Projection.dataset_id == new_id)}
        promoted, variant = projections["pca"], projections["concept_variant"]
        assert promoted.state == "promoted" and promoted.space_id == spaces["primary"].id
        assert promoted.model_ref == f"v2/projections/{new_id}/{promoted.id}/model.pkl"
        assert variant.aligned_to == promoted.id
        reducer_id = s.execute(sa.select(reducer_association_table.c.reducer_id).where(reducer_association_table.c.dataset_id == new_id)).scalar()
        concept = s.query(ConceptProjection).filter(ConceptProjection.dataset_id == new_id).one()
        assert variant.params["reducer_id"] == reducer_id and variant.params["concept_projection_id"] == concept.id
        assert reducer_id != seed["reducer"]  # the noise reducers pushed the sequence; concept ids may coincide
        pts = {(p.projection_id, p.unit_id): (p.x, p.y) for p in s.query(ProjectionPoint).filter(ProjectionPoint.projection_id.in_([promoted.id, variant.id]))}
        assert pts[(promoted.id, imap[seed["items"][2]])] == (2.0, -2.0) and pts[(variant.id, imap[seed["items"][1]])] == (2.0, 0.0)
        assert len(pts) == 6

        tset = s.query(TopicSet).filter(TopicSet.dataset_id == new_id).one()
        assert tset.projection_id == promoted.id and tset.params == {"k": 2}
        nodes = {n.canonical_text: n for n in s.query(TopicNode).filter(TopicNode.topic_set_id == tset.id)}
        assert nodes["leaf"].parent_id == nodes["root"].id and nodes["leaf"].aliases == ["l", "leafy"]
        assert nodes["root"].embedding == [0.1, 0.2, 0.3]
        members = {(m.topic_id, m.unit_id) for m in s.query(TopicMember).filter(TopicMember.topic_id.in_([n.id for n in nodes.values()]))}
        assert members == {(nodes["leaf"].id, imap[seed["items"][0]]), (nodes["leaf"].id, imap[seed["items"][1]]), (nodes["root"].id, imap[seed["items"][2]])}
        ext = s.query(ItemTopicExtraction).filter(ItemTopicExtraction.item_id.in_(imap.values())).all()
        assert len(ext) == 3 and all(e.topics == ["a", "b"] for e in ext)

        labels = {l.label: l for l in s.query(ClusterLabel).filter(ClusterLabel.dataset_id == new_id)}
        assert labels["some"].parent_label_id == labels["all"].id and labels["all"].reducer_id == reducer_id
        assert labels["all"].member_object_ids == [WIRE + imap[i] for i in seed["items"]]
        assert labels["some"].member_object_ids == [WIRE + imap[seed["items"][0]]]  # unknown wire id dropped
        assert concept.exemplar_spec["object_ids"] == [WIRE + imap[seed["items"][0]], WIRE + imap[seed["items"][2]]]
        variant_row = s.query(ConceptProjectionVariant).filter(ConceptProjectionVariant.concept_projection_id == concept.id).one()
        assert variant_row.reducer_id == reducer_id
        red = s.get(Reducer, reducer_id)
        assert red.projection_variant_metadata == {"concept_projection_id": concept.id, "k": 1.5}

    b = dst.bucket
    assert b.get("data/v2demo/converted_data.csv") == b"Title\na\nb\nc\n"
    for old in seed["items"][:2]:
        assert b.get(f"thumbnails/v2demo/{WIRE + imap[old]}.png") == b"PNG" + str(WIRE + old).encode()
    atlas = json.loads(b.get("thumbnails/v2demo/atlas_metadata.json"))
    assert set(atlas["atlas_0"]) == {f"{WIRE + imap[seed['items'][0]]}.png", f"{WIRE + imap[seed['items'][1]]}.png", "default"}
    assert b.get(f"v2/raw/{new_id}/batch-0001.json") == b'{"deliveries": []}'
    assert b.get(f"v2/projections/{new_id}/{promoted.id}/model.pkl") == b"PICKLE"
    assert res.bucket["v2_raw"] == (1, 1) and res.bucket["v2_projections"] == (1, 1) and res.bucket["thumbnails"] == (3, 3)


def test_v2_rerun_resyncs_then_move_purges_source(world):
    from sqlalchemy.orm import Session

    src, dst, seed = world
    first = _run(src, dst)
    assert first.already_present and not first.created_rows
    new_id = first.target_id
    dst.bucket.delete(f"v2/raw/{new_id}/batch-0001.json")
    again = _run(src, dst)
    assert again.already_present and again.verified and dst.bucket.get(f"v2/raw/{new_id}/batch-0001.json") is not None

    moved = _run(src, dst, mode="move", confirm_move=str(seed["id"]))
    assert moved.moved and moved.target_id == new_id
    with Session(src.engine) as s:
        assert s.get(Dataset, seed["id"]) is None
        for model in (Item, Source, EmbeddingSpace, Projection, TopicSet, MetadataField):
            assert s.query(model).filter(model.dataset_id == seed["id"]).count() == 0, model
        assert s.query(ItemVersion).count() == 0 and s.query(Chunk).count() == 0 and s.query(ChunkEmbedding).count() == 0
        assert s.query(ProjectionPoint).count() == 0 and s.query(TopicNode).count() == 0 and s.query(TopicMember).count() == 0
        assert s.query(ItemTopicExtraction).count() == 0 and s.query(SpaceAlignment).count() == 0
        assert s.query(ClusterLabel).count() == 0 and s.query(ConceptProjection).count() == 0 and s.query(Reducer).count() == 0
    assert list(src.bucket.list(f"v2/raw/{seed['id']}/")) == [] and list(src.bucket.list(f"v2/projections/{seed['id']}/")) == []
    assert list(src.bucket.list("data/v2demo/")) == [] and list(src.bucket.list("thumbnails/v2demo/")) == []
    with Session(dst.engine) as s:
        assert s.query(Item).filter(Item.dataset_id == new_id).count() == 3


def test_v2_plan_covers_every_v2_table():
    """Every v2 table with a dataset_id (or hanging off one) must be in the
    script's known-table list, so a new plane fails here, not in a copy."""
    skip = {"job", "dataset_event", "dataset_event_seq",  # execution history: deliberately not copied
            "generation_conversation", "generation_message", "generation_credential"}  # chat history
    for t in V2Base.metadata.tables.values():
        if t.name in skip:
            continue
        assert t.name in td.V2_TABLES, f"new v2 table {t.name!r}: extend scripts/transfer_dataset.py"
