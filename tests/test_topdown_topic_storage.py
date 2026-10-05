"""Top-down/bottom-up topic storage separation (label/cluster offset fix).

The bug this guards: both topic pipelines write into the same ``topic`` /
``reduced_topic`` tables. Without an ``extraction_method`` tag and without a
purge on full reprocess, a dataset processed with both methods (or
reprocessed across methods) accumulated mixed topic generations, and the
reducer step re-projected stale top-down labels through UMAP — placing
labels far outside the clusters they name, while clicking one highlighted
its (correct) member objects elsewhere on the map.

These tests run the REAL ``processing_server.utils.database`` helpers and
the REAL ``shared.database`` models against an in-memory SQLite engine.
Heavy import-time dependencies that the exercised code paths don't touch
(numpy / sklearn / pandas / tqdm / the AI client / the pg connector) are
stubbed only when absent, following the conftest pattern.
"""

from __future__ import annotations

import importlib
import logging as _pylogging
import os
import sys
import types

import pytest

sqlalchemy = pytest.importorskip("sqlalchemy")

from sqlalchemy import create_engine, select  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_ENGINE = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


def _stub_module(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    sys.modules[name] = module
    return module


def _stub_if_missing(name, **attrs):
    try:
        importlib.import_module(name)
    except Exception:
        _stub_module(name, **attrs)


def _ensure_attrs(module, **attrs):
    for key, value in attrs.items():
        if not hasattr(module, key):
            setattr(module, key, value)


def _ensure_pkg(name, path):
    """Make ``name`` importable as a package rooted at ``path`` WITHOUT
    executing its __init__ (shared/__init__ pulls in the OpenAI SDK etc.).
    Earlier test files may have left a bare ModuleType stub here — give it a
    __path__ so real submodules still resolve underneath it."""
    module = sys.modules.get(name)
    if module is None:
        module = _stub_module(name)
    if not hasattr(module, "__path__"):
        module.__path__ = [path]
    return module


def _install_stubs():
    _ensure_pkg("shared", os.path.join(REPO_ROOT, "shared"))
    _ensure_pkg("shared.utils", os.path.join(REPO_ROOT, "shared", "utils"))

    # shared.database imports get_logger at module scope. Use the real
    # logging helper when importable, otherwise a plain-stdlib stand-in
    # (an earlier test file may have stubbed shared.utils.logging bare).
    if "shared.utils.logging" not in sys.modules:
        try:
            importlib.import_module("shared.utils.logging")
        except Exception:
            _stub_module("shared.utils.logging")
    _ensure_attrs(
        sys.modules["shared.utils.logging"],
        get_logger=lambda *a, **k: _pylogging.getLogger("test-topdown-storage"),
    )

    # shared.database.utils + processing_server.utils.database import these
    # names; the code paths under test never call them.
    if "shared.ai_client" not in sys.modules:
        try:
            importlib.import_module("shared.ai_client")
        except Exception:
            _stub_module("shared.ai_client")
    _ensure_attrs(
        sys.modules["shared.ai_client"],
        get_ai_client=lambda *a, **k: None,
        get_embedding_response=lambda *a, **k: [],
        get_embedding_model=lambda *a, **k: "stub-model",
    )

    # An earlier test file may have replaced shared.database with a bare
    # stub — drop it (and any sub-stubs) so the real package loads below.
    db_module = sys.modules.get("shared.database")
    if db_module is not None and not hasattr(db_module, "Base"):
        for key in [
            k
            for k in list(sys.modules)
            if k == "shared.database" or k.startswith("shared.database.")
        ]:
            del sys.modules[key]
    elif db_module is not None:
        # Real models already imported by another route. If they're bound to
        # a non-sqlite engine we can't safely re-point them — skip.
        if str(getattr(db_module, "engine", "")).find("sqlite") == -1:
            pytest.skip(
                "shared.database already imported with a non-sqlite engine",
                allow_module_level=True,
            )

    # The DB connector needs pg8000 + the Cloud SQL connector and would try
    # to build a postgres engine — swap in the shared sqlite engine.
    if "shared.database" not in sys.modules:
        _stub_module("shared.database.connector", connect=lambda: _ENGINE)

    _stub_if_missing("numpy", array=lambda x: x)
    _stub_if_missing("pandas")
    _stub_if_missing("tqdm", tqdm=lambda iterable, **k: iterable)
    _stub_if_missing("sklearn")
    _stub_if_missing("sklearn.metrics")
    _stub_if_missing(
        "sklearn.metrics.pairwise",
        cosine_similarity=lambda *a, **k: [[0.0]],
    )
    if "sklearn.metrics.pairwise" in sys.modules:
        _ensure_attrs(
            sys.modules["sklearn.metrics.pairwise"],
            cosine_similarity=lambda *a, **k: [[0.0]],
        )
    _stub_if_missing("sklearn.neighbors", NearestNeighbors=object)
    if "sklearn.neighbors" in sys.modules:
        _ensure_attrs(sys.modules["sklearn.neighbors"], NearestNeighbors=object)


_install_stubs()

import shared.database as sdb  # noqa: E402
import processing_server.utils.database as pud  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_schema():
    sdb.Base.metadata.drop_all(_ENGINE)
    sdb.Base.metadata.create_all(_ENGINE)
    yield


def _session():
    return next(sdb.get_database())


def _seed_dataset(session, dataset_id=1):
    session.add(
        sdb.Dataset(
            id=dataset_id,
            name="ds",
            slug=f"ds-{dataset_id}",
            description="items",
            owner_id="owner",
            owner_email="owner@example.com",
            api_key="key",
            public=True,
            data_type="csv",
        )
    )
    session.commit()


def _seed_object(session, object_id, dataset_id=1, embedding=None):
    session.add(
        sdb.Object(
            id=object_id,
            identifier=str(object_id),
            title=f"obj {object_id}",
            text=f"text {object_id}",
            embedding=embedding if embedding is not None else [0.0, 0.0],
            dataset_id=dataset_id,
        )
    )
    session.commit()


def _seed_reduced_object(session, object_id, reducer_id, x, y, dataset_id=1, date=None):
    session.add(
        sdb.ReducedObject(
            x=x,
            y=y,
            title=f"obj {object_id}",
            date=date,
            dataset_id=dataset_id,
            object_id=object_id,
            reducer_id=reducer_id,
        )
    )
    session.commit()


def _seed_reducer(session, reducer_id):
    session.add(sdb.Reducer(id=reducer_id))
    session.commit()


def _association_pairs(session):
    return set(
        session.execute(
            select(
                sdb.topic_association_table.c.topic_id,
                sdb.topic_association_table.c.object_id,
            )
        ).all()
    )


TOPIC_DATA = {
    "machine learning": {
        "cluster_id": 0,
        "member_ids": [11, 12],
        "centroid_embedding": [0.1, 0.2],
        "size": 2,
    }
}


def test_topdown_topics_are_tagged_and_own_their_associations():
    with _session() as session:
        _seed_dataset(session)
        _seed_object(session, 11)
        _seed_object(session, 12)
        # Same-text bottom-up topic from the same run — it must NOT capture
        # the cluster label's associations.
        session.add(
            sdb.Topic(
                dataset_id=1,
                text="machine learning",
                embedding=[0.9, 0.9],
                extraction_method="bottom_up",
            )
        )
        session.commit()

    pud.add_topdown_topics_to_database(TOPIC_DATA, dataset_id=1)

    with _session() as session:
        topics = session.query(sdb.Topic).filter(sdb.Topic.dataset_id == 1).all()
        by_method = {t.extraction_method: t for t in topics}
        assert set(by_method) == {"bottom_up", "top_down"}
        assert by_method["top_down"].text == "machine learning"

        pairs = _association_pairs(session)
        topdown_id = by_method["top_down"].id
        assert pairs == {(topdown_id, 11), (topdown_id, 12)}


def test_topdown_reduced_topics_sit_at_member_centroid_of_the_given_reducer():
    with _session() as session:
        _seed_dataset(session)
        _seed_object(session, 11)
        _seed_object(session, 12)
        _seed_reducer(session, 9)
        _seed_reducer(session, 10)
        # Stale layout rows under reducer 9 must not leak into the anchor.
        _seed_reduced_object(session, 11, reducer_id=9, x=100.0, y=100.0)
        _seed_reduced_object(session, 11, reducer_id=10, x=0.0, y=0.0)
        _seed_reduced_object(session, 12, reducer_id=10, x=2.0, y=4.0)

    pud.add_topdown_topics_to_database(TOPIC_DATA, dataset_id=1)
    pud.add_topdown_reduced_topics_to_database(TOPIC_DATA, dataset_id=1, reducer_id=10)

    with _session() as session:
        reduced = session.query(sdb.ReducedTopic).all()
        assert len(reduced) == 1
        rt = reduced[0]
        assert (rt.x, rt.y) == (1.0, 2.0)
        assert rt.reducer_id == 10
        topic = session.query(sdb.Topic).filter(sdb.Topic.id == rt.topic_id).one()
        assert topic.extraction_method == "top_down"


def test_full_reprocess_purge_removes_every_topic_generation():
    with _session() as session:
        _seed_dataset(session)
        _seed_dataset(session, dataset_id=2)
        _seed_object(session, 11)
        _seed_object(session, 21, dataset_id=2)
        _seed_reducer(session, 10)
        for method, text_ in (("bottom_up", "old bu"), ("top_down", "old td"), (None, "legacy")):
            session.add(
                sdb.Topic(dataset_id=1, text=text_, embedding=[0.1], extraction_method=method)
            )
        other = sdb.Topic(dataset_id=2, text="other ds", embedding=[0.1], extraction_method="bottom_up")
        session.add(other)
        session.commit()
        t1 = session.query(sdb.Topic).filter(sdb.Topic.dataset_id == 1).first()
        session.execute(
            sdb.topic_association_table.insert().values(
                [
                    {"topic_id": t1.id, "object_id": 11},
                    {"topic_id": other.id, "object_id": 21},
                ]
            )
        )
        session.add(
            sdb.ReducedTopic(
                x=1.0, y=1.0, text=t1.text, ranking=0,
                dataset_id=1, topic_id=t1.id, reducer_id=10,
            )
        )
        session.commit()

    pud.remove_topics_for_full_reprocess(1)

    with _session() as session:
        assert session.query(sdb.Topic).filter(sdb.Topic.dataset_id == 1).count() == 0
        assert session.query(sdb.ReducedTopic).filter(sdb.ReducedTopic.dataset_id == 1).count() == 0
        # Objects and the OTHER dataset's topics/associations are untouched.
        assert session.query(sdb.Object).filter(sdb.Object.dataset_id == 1).count() == 1
        assert session.query(sdb.Topic).filter(sdb.Topic.dataset_id == 2).count() == 1
        assert _association_pairs(session) == {(other.id, 21)}


def test_rebuild_reanchors_only_topdown_topics_in_the_new_layout():
    with _session() as session:
        _seed_dataset(session)
        _seed_object(session, 11)
        _seed_object(session, 12)
        _seed_reducer(session, 20)
        _seed_reduced_object(session, 11, reducer_id=20, x=10.0, y=0.0)
        _seed_reduced_object(session, 12, reducer_id=20, x=12.0, y=6.0)
        topdown = sdb.Topic(
            dataset_id=1, text="a cluster label", embedding=[0.1], extraction_method="top_down"
        )
        bottomup = sdb.Topic(
            dataset_id=1, text="a keyword", embedding=[0.1], extraction_method="bottom_up"
        )
        session.add_all([topdown, bottomup])
        session.commit()
        session.execute(
            sdb.topic_association_table.insert().values(
                [
                    {"topic_id": topdown.id, "object_id": 11},
                    {"topic_id": topdown.id, "object_id": 12},
                    {"topic_id": bottomup.id, "object_id": 11},
                ]
            )
        )
        session.commit()

    pud.rebuild_topdown_reduced_topics(1, reducer_id=20)

    with _session() as session:
        reduced = session.query(sdb.ReducedTopic).all()
        assert len(reduced) == 1
        rt = reduced[0]
        assert rt.text == "a cluster label"
        assert (rt.x, rt.y) == (11.0, 3.0)
        assert rt.reducer_id == 20


def test_rebuild_is_a_noop_without_topdown_topics():
    with _session() as session:
        _seed_dataset(session)
        _seed_object(session, 11)
        _seed_reducer(session, 20)
        bu = sdb.Topic(dataset_id=1, text="kw", embedding=[0.1], extraction_method="bottom_up")
        session.add(bu)
        session.commit()
        session.execute(
            sdb.topic_association_table.insert().values(
                [{"topic_id": bu.id, "object_id": 11}]
            )
        )
        session.commit()

    pud.rebuild_topdown_reduced_topics(1, reducer_id=20)

    with _session() as session:
        assert session.query(sdb.ReducedTopic).count() == 0


def test_bottomup_reduced_topics_anchor_on_member_median_with_date_span():
    from datetime import datetime

    with _session() as session:
        _seed_dataset(session)
        _seed_reducer(session, 10)
        for oid, (x, y, date) in {
            11: (0.0, 0.0, datetime(2010, 1, 1)),
            12: (2.0, 4.0, datetime(2020, 6, 1)),
            13: (40.0, -40.0, datetime(2015, 3, 1)),  # outlier member
        }.items():
            _seed_object(session, oid)
            _seed_reduced_object(session, oid, reducer_id=10, x=x, y=y, date=date)
        bu = sdb.Topic(dataset_id=1, text="a keyword", embedding=[0.1], extraction_method="bottom_up")
        session.add(bu)
        session.commit()
        session.execute(
            sdb.topic_association_table.insert().values(
                [{"topic_id": bu.id, "object_id": oid} for oid in (11, 12, 13)]
            )
        )
        session.commit()
        bu_id = bu.id

    # The UMAP-transform position lands far from every member — the label
    # must be anchored on the members' per-axis median instead.
    pud.add_reduced_topics_to_database({bu_id: [900.0, 900.0]}, 1, reducer_id=10)

    with _session() as session:
        rt = session.query(sdb.ReducedTopic).one()
        assert (rt.x, rt.y) == (2.0, 0.0)
        assert rt.start == datetime(2010, 1, 1)
        assert rt.end == datetime(2020, 6, 1)
        assert rt.ranking == 0


def test_bottomup_writer_skips_untransformed_topics_and_falls_back_without_members():
    with _session() as session:
        _seed_dataset(session)
        _seed_reducer(session, 10)
        td = sdb.Topic(dataset_id=1, text="a cluster label", embedding=[0.1], extraction_method="top_down")
        memberless = sdb.Topic(dataset_id=1, text="memberless", embedding=[0.2], extraction_method="bottom_up")
        session.add_all([td, memberless])
        session.commit()
        memberless_id = memberless.id

    # Top-down topics are absent from topic_id_to_point (they are anchored by
    # rebuild_topdown_reduced_topics) — the writer must skip them, not crash.
    # A bottom-up topic with no resolvable members keeps its transform point.
    pud.add_reduced_topics_to_database({memberless_id: [5.0, 6.0]}, 1, reducer_id=10)

    with _session() as session:
        rows = session.query(sdb.ReducedTopic).all()
        assert len(rows) == 1
        assert rows[0].text == "memberless"
        assert (rows[0].x, rows[0].y) == (5.0, 6.0)


def test_membership_updates_are_exact_with_similarity_fallback_for_noise(monkeypatch):
    with _session() as session:
        _seed_dataset(session)
        _seed_reducer(session, 10)
        for oid in (11, 12, 13):
            _seed_object(session, oid, embedding=[0.5, 0.5])
            _seed_reduced_object(session, oid, reducer_id=10, x=0.0, y=0.0)

    topic_data = {
        "label A": {"member_ids": [11], "centroid_embedding": [1.0, 0.0]},
        "label B": {"member_ids": [12], "centroid_embedding": [0.0, 1.0]},
    }

    # Object 13 is noise (in no member list): it must fall back to the most
    # similar of THIS run's labels — never to another topic generation.
    seen_candidates = {}

    def fake_most_similar(candidates, embedding):
        seen_candidates["texts"] = sorted(c["text"] for c in candidates)
        return {"text": "label B"}

    monkeypatch.setattr(pud, "find_most_similar_topic", fake_most_similar)

    pud.update_cluster_topic_from_membership(1, topic_data, "kmeans")

    with _session() as session:
        ro_by_oid = {
            ro.object_id: ro for ro in session.query(sdb.ReducedObject).all()
        }
        assert ro_by_oid[11].cluster_topic == "label A"
        assert ro_by_oid[11].kmeans_cluster_topic == "label A"
        assert ro_by_oid[12].cluster_topic == "label B"
        assert ro_by_oid[13].cluster_topic == "label B"
        assert ro_by_oid[13].kmeans_cluster_topic == "label B"
        # hdbscan's column is not the active method's — stays unset.
        assert ro_by_oid[11].hdbscan_cluster_topic is None

        obj_by_id = {o.id: o for o in session.query(sdb.Object).all()}
        assert obj_by_id[11].cluster_topic == "label A"
        assert obj_by_id[13].cluster_topic == "label B"

    assert seen_candidates["texts"] == ["label A", "label B"]
