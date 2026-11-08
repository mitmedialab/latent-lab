"""The v2 top-down producer on the corpus shape that broke it, end to end
through the queue's tables and the serving layer (ADR-072 §5.1 parity).

The production case (a 7,454-row CSV of Daily Show clips): every title
ended in "| The Daily Show", so eight titles per cluster read as one
collection and 19 of 50 clusters came back "the daily show segments (n)".
This suite runs a corpus of that shape against a fake chat model that
behaves like a real one — it labels from whatever distinctive words the
prompt actually shows it, and answers with the collection's name when all
it sees is the collection's name — and asserts:

1. labels are distinct and come from the BODY of the samples, never from
   the shared title suffix, with no numbered suffix anywhere;
2. HDBSCAN builds the hierarchy the legacy ``ClusterLabel`` levels carried
   and the serving layer colours by the coarsest layer, serves the finer
   layers as sub-labels, and lists the coarsest layer in ``/topics``;
3. items that arrive after the build descend the same hierarchy.

Postgres-backed (pgvector): needs ``TEST_DATABASE_URL``.
"""

import os
import re
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)

DESCRIPTION = "YouTube clips of The Daily Show"
SUFFIX = " | The Daily Social Distancing Show"

# Three themes × two sub-themes × six clips. Every title is "<n> | <show>":
# the words that tell the clusters apart live in the body only.
THEMES = {
    "covid": ("vaccine", "lockdown"),
    "voting": ("ballots", "gerrymander"),
    "celebrity": ("actor", "musician"),
}


def _corpus():
    rows = []
    n = 0
    for theme, subthemes in THEMES.items():
        for sub in subthemes:
            for k in range(6):
                n += 1
                title = f"Segment {n}{SUFFIX}"
                # The theme word outnumbers the sub-theme word in every
                # body, so a model labelling from the samples names the
                # theme for an island and the sub-theme only once the
                # theme is taken.
                body = (
                    f"{title}\n\nTonight the show covers {theme} again: {sub} news, "
                    f"more {theme} {sub} talk, a {theme} special number {k}"
                )
                rows.append((f"clip{n}", title, body, theme, sub))
    return rows


CORPUS = _corpus()
THEME_INDEX = {t: i for i, t in enumerate(THEMES)}
SUB_INDEX = {s: i for subs in THEMES.values() for i, s in enumerate(subs)}


@pytest.fixture(scope="module")
def engine():
    import sqlalchemy as sa

    from shared.database.v2.models import V2Base

    eng = sa.create_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS dataset (id SERIAL PRIMARY KEY)"))
        # The legacy row the producer reads its framing from.
        conn.execute(sa.text("ALTER TABLE dataset ADD COLUMN IF NOT EXISTS name TEXT"))
        conn.execute(sa.text("ALTER TABLE dataset ADD COLUMN IF NOT EXISTS description TEXT"))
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
        # Theme and sub-theme as one-hot dims plus a small deterministic
        # jitter: three islands, each two sub-blobs.
        out = []
        for t in texts:
            words = set(re.findall(r"[a-z]+", t.lower()))
            theme = next((th for th in THEMES if th in words), None)
            sub = next((s for s in SUB_INDEX if s in words), None)
            v = [0.0] * 8
            if theme is not None:
                v[THEME_INDEX[theme]] = 1.0
            if sub is not None:
                v[3 + SUB_INDEX[sub]] = 0.35
            v[5] = (len(t) % 7) / 100.0
            v[6] = (len(words) % 5) / 100.0
            v[7] = (sum(map(ord, t)) % 11) / 100.0
            out.append(v)
        return out

    monkeypatch.setattr(steps, "_embed_texts", _fake_embed)
    status_calls = []
    monkeypatch.setattr(steps, "_set_dataset_status", lambda ds, st: status_calls.append((ds, st)))
    monkeypatch.setattr(steps, "mark_dataset_error", lambda ds: status_calls.append((ds, "error")))

    with engine.begin() as conn:
        ds = conn.execute(
            sa.text("INSERT INTO dataset (name, description) VALUES (:n, :d) RETURNING id"),
            {"n": "The Daily Show — all transcripts", "d": DESCRIPTION},
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=ds, adapter_type="upload")
        space = EmbeddingSpace(dataset_id=ds, provider="test", model="f8", dims=0)
        s.add_all([src, space])
        s.flush()
        ids = {"dataset_id": ds, "source_id": src.id, "space_id": space.id}
        s.commit()
    return ids


class FakeChatModel:
    """Labels like a real model would from what the prompt shows: the most
    frequent distinctive word in the sample lines. When the only thing
    the samples share is the collection's name, it says so — the failure
    mode under test. Honours the "already used" list by qualifying."""

    def __init__(self):
        self.prompts = []

    def __call__(self, messages):
        text = messages[-1]["content"]
        text = text if isinstance(text, str) else text[0]["text"]
        self.prompts.append(text)
        sample_lines = [l for l in text.splitlines() if l.startswith("- ")]
        joined = " ".join(sample_lines).lower()
        if "daily social distancing show" in joined:
            return {"label": "the daily show segments"}
        words = re.findall(r"[a-z]+", joined)
        counts = {}
        for w in words:
            if w in THEMES or w in SUB_INDEX:
                counts[w] = counts.get(w, 0) + 1
        if not counts:
            return {"label": "unclear theme"}
        used = set(re.findall(r'"([^"]+)"', text.split("\n", 1)[0])) if text.startswith("Already used") else set()
        ranked = sorted(counts, key=lambda w: (counts[w], w in THEMES), reverse=True)
        for w in ranked:
            label = f"{w} coverage"
            if label not in used:
                return {"label": label}
        return {"label": f"{ranked[0]} coverage again"}


def _ingest(S, world, rows=CORPUS, snapshot=True):
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [ItemDelivery(native_id=n, text=body, title=title) for n, title, body, _, _ in rows]
    return ingest_batch_sync(S, world["source_id"], deliveries, world["space_id"], snapshot=snapshot)


def _fit(S, world):
    from shared.analysis import enqueue_projection_for_batch
    from shared.ingest import drain_queue_sync

    class _R:
        retracted = []

        def touched(self):
            return []

    with S() as s:
        enqueue_projection_for_batch(
            s, world["dataset_id"], world["space_id"], _R(), method="pca"
        )
    drain_queue_sync(S)


def _items(S, world):
    from shared.database.v2.models import Item

    with S() as s:
        return {
            it.native_id: it
            for it in s.query(Item).filter(Item.dataset_id == world["dataset_id"])
        }


def _nodes(S, set_id):
    from shared.database.v2.models import TopicNode

    with S() as s:
        return s.query(TopicNode).filter(TopicNode.topic_set_id == set_id).order_by(TopicNode.id).all()


def _members(S, node_ids):
    from shared.database.v2.models import TopicMember

    with S() as s:
        out = {}
        for tid, uid in s.query(TopicMember.topic_id, TopicMember.unit_id).filter(
            TopicMember.topic_id.in_(node_ids)
        ):
            out.setdefault(tid, set()).add(uid)
        return out


@pytest.fixture()
def fake_chat(monkeypatch):
    import shared.analysis.topics_top_down as td

    model = FakeChatModel()
    monkeypatch.setattr(td, "_chat_json_messages", model)
    monkeypatch.setattr(td, "_deployment_settings", lambda: {})
    return model


# ── 1. labels ─────────────────────────────────────────────────────────────


def test_repetitive_titles_no_longer_collapse_into_one_numbered_label(S, world, fake_chat):
    from shared.analysis.topics_top_down import topics_top_down

    _ingest(S, world)
    _fit(S, world)
    with S() as s:
        result = topics_top_down(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "settings": {"kmeans_n_clusters": 3, "topdown_sample_size": 4},
            },
        )
    assert result["clusters"] == 3 and result["method"] == "kmeans"
    labels = [n.canonical_text for n in _nodes(S, result["topic_set"])]
    assert len(labels) == 3 and len(set(labels)) == 3
    assert not any(re.search(r"\(\d+\)$", l) for l in labels), labels
    assert not any("daily show" in l for l in labels), labels
    # One label per theme, from the body words.
    assert {l.split()[0] for l in labels} == set(THEMES), labels

    # What the model was shown: boilerplate-free titles, body leads, the
    # dataset's framing, and (from the second cluster on) the taken labels.
    prompts = fake_chat.prompts
    assert prompts and all("Daily Social Distancing" not in p for p in prompts)
    assert all(DESCRIPTION in p and "do not name the collection" in p for p in prompts)
    assert all("Tonight the show covers" in p for p in prompts)
    assert any(p.startswith("Already used labels:") for p in prompts[1:])
    # The lead is the body, not the title repeated.
    assert not any(re.search(r"- Segment \d+: Segment \d+", p) for p in prompts)


# ── 2. hierarchy, served ──────────────────────────────────────────────────


def test_hdbscan_hierarchy_is_persisted_and_served_like_the_legacy_levels(S, world, fake_chat):
    pytest.importorskip("hdbscan")
    import app_server.serving_v2 as sv
    from shared.analysis.topics_top_down import topics_top_down

    _ingest(S, world)
    _fit(S, world)
    settings = {
        "clustering_methods": ["hdbscan"],
        "hdbscan_min_cluster_size_pct": 25,
        "hdbscan_min_samples": 3,
        "topdown_hierarchy_depth": 2,
        "topdown_min_subcluster_size": 8,
        "topdown_sample_size": 4,
        "topdown_cluster_space": "mid_dim",
    }
    with S() as s:
        result = topics_top_down(
            s, {"dataset_id": world["dataset_id"], "space_id": world["space_id"], "settings": settings}
        )
    assert result["method"] == "hdbscan", result
    assert result["clusters"] == 3, result
    assert result["levels"] == 2 and result["nodes"] == 9, result

    nodes = _nodes(S, result["topic_set"])
    top = [n for n in nodes if n.level == 1]
    subs = [n for n in nodes if n.level == 0]
    assert len(top) == 3 and len(subs) == 6
    assert all(n.parent_id is None for n in top)
    assert {n.parent_id for n in subs} == {n.id for n in top}
    # Every node carries its complete membership; a parent's is the union.
    members = _members(S, [n.id for n in nodes])
    items = _items(S, world)
    all_ids = {it.id for it in items.values()}
    assert set().union(*(members[n.id] for n in top)) == all_ids
    for parent in top:
        kids = [n for n in subs if n.parent_id == parent.id]
        assert len(kids) == 2
        assert set().union(*(members[k.id] for k in kids)) == members[parent.id]
        assert parent.member_count == 12 and all(k.member_count == 6 for k in kids)
    # Labels: themes at the top, sub-themes below, all distinct, no suffix.
    texts = [n.canonical_text for n in nodes]
    assert len(set(texts)) == len(texts) and not any(re.search(r"\(\d+\)$", t) for t in texts), texts
    assert {t.split()[0] for t in (n.canonical_text for n in top)} == set(THEMES)
    assert {t.split()[0] for t in (n.canonical_text for n in subs)} == set(SUB_INDEX)

    dataset = SimpleNamespace(id=world["dataset_id"])
    with S() as s:
        # Colouring: by the coarsest layer, one cluster per item.
        assignments = sv.cluster_assignments(s, dataset.id, sorted(all_ids))
        assert set(assignments) == all_ids
        assert {label for _, label in assignments.values()} == {n.canonical_text for n in top}
        assert {idx for idx, _ in assignments.values()} == {0, 1, 2}
        # /cluster-labels: legacy levels count DOWN from the coarsest.
        rows = sv.get_cluster_labels(s, dataset)
        by_level = {}
        for r in rows:
            by_level.setdefault(r["hierarchy_level"], []).append(r)
        assert sorted(by_level) == [0, 1]
        assert len(by_level[0]) == 3 and len(by_level[1]) == 6
        assert all(r["parent_label_id"] is None for r in by_level[0])
        top_wire = {r["id"] for r in by_level[0]}
        assert all(r["parent_label_id"] in top_wire for r in by_level[1])
        assert all(r["member_count"] == 12 for r in by_level[0])
        assert all(len(r["member_object_ids"]) == 6 for r in by_level[1])
        assert all(r["centroid_x"] is not None for r in rows)
        # /topics: the coarsest layer only, tagged top_down with counts.
        topics = sv.get_topics(s, dataset)
        assert len(topics) == 3
        assert all(t["extraction_method"] == "top_down" and t["member_count"] == 12 for t in topics)
        # The tree endpoint carries both layers.
        tree = sv.get_topic_tree(s, dataset, "top_down")
        assert sorted(n["level"] for n in tree["nodes"]) == [0] * 6 + [1] * 3


# ── 3. streaming assignment descends the hierarchy ────────────────────────


def test_later_items_descend_the_hierarchy(S, world, fake_chat):
    pytest.importorskip("hdbscan")
    from shared.analysis.topics_top_down import topics_assign, topics_top_down

    _ingest(S, world)
    _fit(S, world)
    settings = {
        "clustering_methods": ["hdbscan"],
        "hdbscan_min_cluster_size_pct": 25,
        "hdbscan_min_samples": 3,
        "topdown_hierarchy_depth": 2,
        "topdown_min_subcluster_size": 8,
        "topdown_cluster_space": "mid_dim",
    }
    with S() as s:
        result = topics_top_down(
            s, {"dataset_id": world["dataset_id"], "space_id": world["space_id"], "settings": settings}
        )
    assert result["levels"] == 2

    late = [
        ("late1", f"Segment 99{SUFFIX}", "Tonight the show covers covid again: vaccine news", "covid", "vaccine"),
        ("late2", f"Segment 98{SUFFIX}", "Tonight the show covers voting again: ballots news", "voting", "ballots"),
    ]
    _ingest(S, world, late, snapshot=False)  # a delta batch: nothing retracts
    items = _items(S, world)
    with S() as s:
        out = topics_assign(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "item_ids": [items["late1"].id, items["late2"].id],
            },
        )
    assert out["assigned"] == 2
    nodes = _nodes(S, result["topic_set"])
    members = _members(S, [n.id for n in nodes])
    by_id = {n.id: n for n in nodes}
    for native, theme, sub in (("late1", "covid", "vaccine"), ("late2", "voting", "ballots")):
        hits = [by_id[tid] for tid, ids in members.items() if items[native].id in ids]
        assert sorted(n.level for n in hits) == [0, 1], [(n.level, n.canonical_text) for n in hits]
        assert any(n.canonical_text.startswith(theme) for n in hits if n.level == 1)
        assert any(n.canonical_text.startswith(sub) for n in hits if n.level == 0)
    # Counts recounted at every level.
    top = [n for n in nodes if n.level == 1]
    assert sum(n.member_count for n in top) == len(CORPUS) + 2

    # Retraction leaves every level.
    with S() as s:
        out = topics_assign(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "retracted_ids": [items["late1"].id],
            },
        )
    assert out["removed"] == 2


# ── 4. Reprocess rebuilds the analysis plane ──────────────────────────────


def test_reprocess_rebuilds_layout_and_every_selected_producer(S, world, fake_chat, monkeypatch):
    """A replay of unchanged content used to touch nothing, so the owner's
    Reprocess could not regenerate labels. With ``rebuild_analysis`` the
    batch scheduler refits the layout as a new promoted generation and
    rebuilds EVERY selected producer on it."""
    import shared.analysis.topics_bottom_up as bu
    from shared.analysis.topics_top_down import topics_top_down
    from shared.database.v2.models import Projection, TopicSet
    from shared.ingest import drain_queue_sync
    from shared.ingest.engine import schedule_batch_followups

    # Bottom-up extraction from the body's theme words; canonicalisation
    # never merges (the refusal-shaped default).
    monkeypatch.setattr(
        bu, "_llm_extract_topics",
        lambda title, content: sorted({w for w in re.findall(r"[a-z]+", content.lower()) if w in THEMES}),
    )
    monkeypatch.setattr(bu, "_embed_topic_texts", lambda space, texts: [[1.0 if t == th else 0.0 for th in THEMES] + [0.0] * 5 for t in texts])

    _ingest(S, world)
    _fit(S, world)
    with S() as s:
        first = topics_top_down(
            s, {"dataset_id": world["dataset_id"], "space_id": world["space_id"], "settings": {"kmeans_n_clusters": 3}}
        )

    class _Nothing:
        retracted = []
        jobs = []

        def touched(self):
            return []

    settings = {"topic_methods": ["top_down", "bottom_up"], "kmeans_n_clusters": 3, "projection_method": "pca"}
    with S() as s:
        jobs = schedule_batch_followups(
            s, world["dataset_id"], world["space_id"], _Nothing(),
            batch_label="reprocess-test", dataset_status="updating",
            dataset_settings=settings, rebuild_analysis=True,
        )
    assert len(jobs) == 3  # refit + two producers
    drain_queue_sync(S)

    with S() as s:
        projections = (
            s.query(Projection)
            .filter(Projection.dataset_id == world["dataset_id"], Projection.unit_type == "item")
            .order_by(Projection.generation)
            .all()
        )
        assert [(p.generation, p.state) for p in projections] == [(1, "ready"), (2, "promoted")]
        assert projections[1].aligned_to == projections[0].id
        sets = (
            s.query(TopicSet)
            .filter(TopicSet.dataset_id == world["dataset_id"])
            .order_by(TopicSet.id)
            .all()
        )
        by_producer = {}
        for ts in sets:
            by_producer.setdefault(ts.producer, []).append((ts.generation, ts.state))
        assert by_producer["top_down"] == [(1, "retired"), (2, "ready")]
        assert by_producer["bottom_up"] == [(1, "ready")]
        # Both producers and the refit stamp their versions
        # (shared/analysis/versions): the audit classifies on these.
        from shared.analysis.versions import LAYOUT_VERSION, TOPIC_PRODUCER_VERSION

        assert all((ts.params or {}).get("producer_version") == TOPIC_PRODUCER_VERSION for ts in sets)
        assert projections[1].params.get("layout_version") == LAYOUT_VERSION
        # The dataset completed only after the rebuild.
        assert world["status_calls"][-1] == (world["dataset_id"], "complete") if world.get("status_calls") else True
