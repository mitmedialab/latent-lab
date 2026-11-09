"""Recovery of a v2 dataset whose topic build failed (ADR-072 follow-up).

The production case: a top-down build hit ``uq_topic_canonical`` (two
clusters labelled "daily show segments"), the dataset went to ``error``,
``/reprocess`` replayed the retained CSV batches — unchanged content, so
nothing was "touched" and no topic job was scheduled — and the dataset
came back ``complete`` with no topic set: no labels, a grey map, an empty
legend. Pins the four fixes:

1. duplicate cluster labels are made unique instead of aborting the build
   (``topics_top_down``, and the depth tree's internal labels);
2. a build that raises parks its set as ``failed`` with the error and no
   nodes, never leaving a ``building`` set behind;
3. ``schedule_batch_followups`` (via ``schedule_missing_topic_sets``)
   enqueues a full topic build when the selected producer has no ready
   set, even for a batch that touched nothing — and does not when one
   exists;
4. ``get_progress`` on a complete dataset without topics says so, naming
   the root job failure.

Postgres-backed (pgvector): needs ``TEST_DATABASE_URL``.
"""

import os
import sys
from types import SimpleNamespace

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
def world(engine, S, monkeypatch):
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source
    from shared.ingest import steps

    def _fake_embed(space, texts):
        # Two clear groups: "show" docs vs "weather" docs, plus a per-text
        # jitter so k-means has something to split.
        out = []
        for t in texts:
            words = t.lower().split()
            a = 1.0 if "show" in words else 0.0
            b = 1.0 if "weather" in words else 0.0
            out.append([a, b, float(len(t) % 7) / 100.0, float(len(words) % 5) / 100.0])
        return out

    monkeypatch.setattr(steps, "_embed_texts", _fake_embed)
    # The legacy status seams (the minimal dataset table here has no status).
    status_calls = []
    monkeypatch.setattr(steps, "_set_dataset_status", lambda ds, st: status_calls.append((ds, st)))
    monkeypatch.setattr(steps, "mark_dataset_error", lambda ds: status_calls.append((ds, "error")))

    with engine.begin() as conn:
        ds = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=ds, adapter_type="upload")
        space = EmbeddingSpace(dataset_id=ds, provider="test", model="f4", dims=0)
        s.add_all([src, space])
        s.flush()
        ids = {
            "dataset_id": ds,
            "source_id": src.id,
            "space_id": space.id,
            "status_calls": status_calls,
        }
        s.commit()
    return ids


# Repetitive titles, the shape that produced identical cluster labels.
DOCS = [
    ("s1", "Episode A · 00:01", "the show opens with a monologue about the news"),
    ("s2", "Episode A · 00:02", "the show continues with a guest interview segment"),
    ("s3", "Episode A · 00:03", "the show closes with a correspondent piece"),
    ("w1", "Episode B · 00:01", "weather report covering the coastal storm"),
    ("w2", "Episode B · 00:02", "weather update on the inland flooding"),
    ("w3", "Episode B · 00:03", "weather outlook for the coming week"),
]


def _ingest(S, world, rows=DOCS):
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [ItemDelivery(native_id=n, text=t, title=ti) for n, ti, t in rows]
    return ingest_batch_sync(
        S, world["source_id"], deliveries, world["space_id"], snapshot=True
    )


def _fit(S, world):
    from shared.analysis import enqueue_projection_for_batch
    from shared.ingest import drain_queue_sync

    class _R:
        retracted = []

        def touched(self):
            return []

    with S() as s:
        enqueue_projection_for_batch(s, world["dataset_id"], world["space_id"], _R())
    drain_queue_sync(S)


def _sets(S, world, producer="top_down"):
    from shared.database.v2.models import TopicSet

    with S() as s:
        return [
            (ts.id, ts.state, ts.generation, ts.params)
            for ts in s.query(TopicSet)
            .filter(TopicSet.dataset_id == world["dataset_id"], TopicSet.producer == producer)
            .order_by(TopicSet.id)
        ]


def _run_top_down(S, world, k=2):
    from shared.analysis.topics_top_down import topics_top_down

    with S() as s:
        return topics_top_down(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "settings": {"kmeans_n_clusters": k},
            },
        )


# ── 1. duplicate labels ─────────────────────────────────────────────────


def test_identical_cluster_labels_no_longer_abort_the_build(S, world, monkeypatch):
    from shared.database.v2.models import TopicMember, TopicNode

    import shared.analysis.topics_top_down as td

    prompts = []

    def _same_label(samples):
        prompts.append(samples)
        return "daily show segments"

    monkeypatch.setattr(td, "_llm_label_cluster", _same_label)
    _ingest(S, world)
    _fit(S, world)

    result = _run_top_down(S, world, k=2)
    assert result["clusters"] == 2

    sets = _sets(S, world)
    assert [(st, gen) for _, st, gen, _ in sets] == [("ready", 1)]
    # Every set the parity producer writes is stamped (shared/analysis/versions).
    from shared.analysis.versions import TOPIC_PRODUCER_VERSION

    assert sets[0][3]["producer_version"] == TOPIC_PRODUCER_VERSION
    with S() as s:
        nodes = (
            s.query(TopicNode)
            .filter(TopicNode.topic_set_id == sets[0][0])
            .order_by(TopicNode.id)
            .all()
        )
        assert [n.canonical_text for n in nodes] == [
            "daily show segments",
            "daily show segments (2)",
        ]
        members = s.query(TopicMember).filter(
            TopicMember.topic_id.in_([n.id for n in nodes])
        ).count()
        assert members == len(DOCS)  # every item assigned exactly once
    # The prompt now carries each sample's lead text beside its title, so
    # labels depend on more than repetitive titles.
    assert prompts and all(s["text"] for batch in prompts for s in batch)
    assert any("weather" in s["text"] for batch in prompts for s in batch)


def test_blank_labels_fall_back_per_cluster_and_stay_unique(S, world, monkeypatch):
    from shared.database.v2.models import TopicNode

    import shared.analysis.topics_top_down as td

    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: "")
    _ingest(S, world)
    _fit(S, world)
    _run_top_down(S, world, k=2)
    with S() as s:
        texts = sorted(
            t for (t,) in s.query(TopicNode.canonical_text).filter(
                TopicNode.topic_set_id == _sets(S, world)[0][0]
            )
        )
    assert texts == ["cluster 1", "cluster 2"]


# ── 2. a failed build is parked, not left 'building' ────────────────────


def test_failed_build_parks_the_set_as_failed_with_its_error(S, world, monkeypatch):
    from shared.database.v2.models import TopicNode

    import shared.analysis.topics_top_down as td

    calls = {"n": 0}

    def _second_cluster_blows_up(samples):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("provider exploded mid-build")
        return f"label {calls['n']}"

    monkeypatch.setattr(td, "_llm_label_cluster", _second_cluster_blows_up)
    _ingest(S, world)
    _fit(S, world)

    with pytest.raises(RuntimeError, match="provider exploded"):
        _run_top_down(S, world, k=2)

    sets = _sets(S, world)
    assert len(sets) == 1
    set_id, state, generation, params = sets[0]
    assert state == "failed"
    assert generation == 1
    assert "provider exploded mid-build" in params["error"]
    with S() as s:
        # No half-built nodes survive (the first cluster's node was flushed).
        assert s.query(TopicNode).filter(TopicNode.topic_set_id == set_id).count() == 0

    # The next successful build is still generation 1 (off the last READY
    # set, of which there is none) and the failed set stays as the record.
    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: "fine")
    _run_top_down(S, world, k=2)
    assert [(st, gen) for _, st, gen, _ in _sets(S, world)] == [
        ("failed", 1),
        ("ready", 1),
    ]


def test_failed_bottom_up_rebuild_is_parked_too(S, world, monkeypatch):
    import shared.analysis.topics_bottom_up as bu
    from shared.analysis.topics_bottom_up import topics_rebuild

    _ingest(S, world)
    _fit(S, world)

    def _boom(title, content):
        raise RuntimeError("extraction provider down")

    monkeypatch.setattr(bu, "_llm_extract_topics", _boom)
    with pytest.raises(RuntimeError, match="extraction provider down"):
        with S() as s:
            topics_rebuild(
                s, {"dataset_id": world["dataset_id"], "space_id": world["space_id"]}
            )
    sets = _sets(S, world, producer="bottom_up")
    assert [(st, gen) for _, st, gen, _ in sets] == [("failed", 1)]
    assert "extraction provider down" in sets[0][3]["error"]


# ── 3. an unchanged replay rebuilds the missing set ─────────────────────


def _followups(S, world, status="updating", settings=None, label="reingest-1"):
    from shared.ingest.engine import BatchResult, schedule_batch_followups

    with S() as s:
        return schedule_batch_followups(
            s,
            world["dataset_id"],
            world["space_id"],
            BatchResult(),  # nothing created / modified / retracted
            batch_label=label,
            dataset_status=status,
            dataset_settings=settings if settings is not None else {"topic_mode": "top_down"},
        )


def _jobs(S, world, kinds=None):
    from shared.database.v2.models import Job

    with S() as s:
        q = s.query(Job).filter(Job.dataset_id == world["dataset_id"])
        if kinds:
            q = q.filter(Job.kind.in_(kinds))
        return [(j.id, j.kind, j.state, list(j.depends_on or [])) for j in q.order_by(Job.id)]


def test_unchanged_replay_schedules_the_missing_top_down_build(S, world, monkeypatch):
    """The dataset-455 sequence: items, embeddings and a promoted layout
    exist, the topic build failed (no ready set), a reingest replays the
    same content. Before: only finalize ran and the dataset 'completed'
    without topics. Now: topics_top_down is enqueued, finalize waits on
    it, and draining leaves a ready set."""
    import shared.analysis.topics_top_down as td

    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: "the same label")
    _ingest(S, world)
    _fit(S, world)
    assert _sets(S, world) == []

    followups = _followups(S, world)
    jobs = _jobs(S, world, kinds=["topics_top_down", "finalize_ingest", "topics_assign"])
    topic_jobs = [j for j in jobs if j[1] == "topics_top_down"]
    finalize = [j for j in jobs if j[1] == "finalize_ingest"]
    assert len(topic_jobs) == 1 and topic_jobs[0][0] in followups
    assert len(finalize) == 1 and topic_jobs[0][0] in finalize[0][3]
    assert not [j for j in jobs if j[1] == "topics_assign"]

    from shared.ingest import drain_queue_sync

    drain_queue_sync(S)
    assert [(st, gen) for _, st, gen, _ in _sets(S, world)] == [("ready", 1)]
    assert (world["dataset_id"], "complete") in world["status_calls"]
    assert (world["dataset_id"], "error") not in world["status_calls"]
    assert all(j[2] == "done" for j in _jobs(S, world))


def test_unchanged_replay_with_a_ready_set_schedules_no_topic_work(S, world, monkeypatch):
    import shared.analysis.topics_top_down as td

    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: "fine")
    _ingest(S, world)
    _fit(S, world)
    _run_top_down(S, world, k=2)
    before = _jobs(S, world)

    followups = _followups(S, world, status="complete")
    assert followups == []
    assert _jobs(S, world) == before  # idempotent: no topic job, no finalize


def test_unchanged_replay_schedules_the_missing_bottom_up_rebuild(S, world, monkeypatch):
    import shared.analysis.topics_bottom_up as bu

    monkeypatch.setattr(bu, "_llm_extract_topics", lambda title, content: [])
    _ingest(S, world)
    _fit(S, world)

    _followups(S, world, settings={"topic_mode": "bottom_up"})
    kinds = [j[1] for j in _jobs(S, world, kinds=["topics_rebuild", "topics_update", "topics_top_down"])]
    assert kinds == ["topics_rebuild"]

    from shared.ingest import drain_queue_sync

    drain_queue_sync(S)
    assert [(st, gen) for _, st, gen, _ in _sets(S, world, "bottom_up")] == [("ready", 1)]


def test_failed_build_then_replay_recovers_end_to_end(S, world, monkeypatch):
    """Failure, then recovery, through the real queue: the first build
    parks its set as failed and the dataset errors; the replay schedules a
    fresh build, which succeeds, and the dataset completes WITH topics."""
    import shared.analysis.topics_top_down as td
    from shared.ingest import drain_queue_sync
    from shared.jobs import enqueue

    monkeypatch.setattr(
        td, "_llm_label_cluster",
        lambda samples: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    _ingest(S, world)
    _fit(S, world)
    with S() as s:
        enqueue(
            s, "topics_top_down", dataset_id=world["dataset_id"],
            payload={"dataset_id": world["dataset_id"], "space_id": world["space_id"], "settings": {}},
            key_inputs={"dataset_id": world["dataset_id"], "kind": "topics_top_down", "batch": "first"},
            max_attempts=1, force=True,
        )
    drain_queue_sync(S)
    assert (world["dataset_id"], "error") in world["status_calls"]
    assert [st for _, st, _, _ in _sets(S, world)] == ["failed"]

    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: "recovered")
    _followups(S, world, label="reingest-2")
    drain_queue_sync(S)
    assert [st for _, st, _, _ in _sets(S, world)] == ["failed", "ready"]
    assert world["status_calls"][-1] == (world["dataset_id"], "complete")


# ── the depth tree dedupes its internal labels the same way ─────────────


def test_depth_tree_internal_labels_are_unique_within_the_set(S, world, monkeypatch):
    from shared.analysis.topics_tree import build_depth_tree
    from shared.database.v2.models import EmbeddingSpace, TopicNode, TopicSet

    import shared.analysis.topics_tree as tree_mod

    # Every group gets the SAME label, and that label also names a leaf.
    monkeypatch.setattr(tree_mod, "_llm_label_group", lambda names: "g0-topic-0")

    with S() as s:
        space = s.get(EmbeddingSpace, world["space_id"])
        ts = TopicSet(dataset_id=world["dataset_id"], producer="bottom_up", generation=1, state="ready")
        s.add(ts)
        s.flush()
        for g in range(4):
            for i in range(5):
                base = [0.0, 0.0, 0.0, 0.0]
                base[g] = 1.0
                base[(g + 1) % 4] = 0.05 * i
                s.add(TopicNode(
                    topic_set_id=ts.id, canonical_text=f"g{g}-topic-{i}",
                    level=0, embedding=base, member_count=i + 1,
                ))
        s.commit()
        created = build_depth_tree(s, ts, space)
        assert created >= 2
        texts = [t for (t,) in s.query(TopicNode.canonical_text).filter(TopicNode.topic_set_id == ts.id)]
        assert len(texts) == len(set(texts))
        internal = sorted(
            t for (t,) in s.query(TopicNode.canonical_text).filter(
                TopicNode.topic_set_id == ts.id, TopicNode.level > 0
            )
        )
        assert internal[0] == "g0-topic-0 (2)"


# ── 4. /progress says so when a complete dataset has no topics ──────────


def _serving_v2():
    import importlib

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))
    return importlib.import_module("serving_v2")


def test_progress_warns_when_a_complete_dataset_has_no_topics(S, world, monkeypatch):
    import shared.analysis.topics_top_down as td
    from shared.jobs import claim, enqueue, fail

    sv2 = _serving_v2()
    _ingest(S, world)
    _fit(S, world)
    dataset = SimpleNamespace(
        id=world["dataset_id"], status="complete", settings={"topic_mode": "top_down"}
    )

    # A parked root failure, as the production job table held.
    with S() as s:
        job = enqueue(
            s, "topics_top_down", dataset_id=world["dataset_id"],
            payload={}, key_inputs={"dataset_id": world["dataset_id"], "kind": "topics_top_down", "batch": "x"},
        )
        s.commit()
        claimed = claim(s, worker="w")
        assert claimed.id == job.id
        fail(
            s, job.id,
            'duplicate key value violates unique constraint "uq_topic_canonical"',
            worker="w", retry=False,
        )

    with S() as s:
        progress = sv2.get_progress(s, dataset)
    assert progress["step"] == sv2.V2_PROGRESS_TOTAL_STEPS and progress["progress"] == 100
    assert progress["message"].startswith("Complete, but no top-down topics were built")
    assert "topics_top_down failed" in progress["message"]
    assert "uq_topic_canonical" in progress["message"]
    assert progress["warnings"] == [progress["message"][len("Complete, but "):]]

    # Once a ready set exists the document is the plain success again.
    monkeypatch.setattr(td, "_llm_label_cluster", lambda samples: "fine")
    _run_top_down(S, world, k=2)
    with S() as s:
        progress = sv2.get_progress(s, dataset)
    assert progress["message"] == "Complete"
    assert "warnings" not in progress


def test_progress_does_not_warn_for_a_single_item_dataset(S, world):
    sv2 = _serving_v2()
    _ingest(S, world, rows=DOCS[:1])
    dataset = SimpleNamespace(
        id=world["dataset_id"], status="complete", settings={"topic_mode": "top_down"}
    )
    with S() as s:
        assert sv2.get_progress(s, dataset)["message"] == "Complete"
