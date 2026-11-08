"""Refreshing the v2 analysis plane without re-embedding (ADR-072
follow-up), end to end through the queue's tables.

A dataset built the way the first v2 datasets were — a PCA layout and a
placeholder top-down set (``kmeans_mid_dim``, numbered-suffix labels, no
hierarchy, no version stamp) — is audited as stale, refreshed by the
driver (inline, against the real job handlers with a fake chat model and
a fake embedder), and comes out with a new promoted generation, both
producers ``ready`` and stamped, the old set retired, every embedding
byte-identical, the status restored, and a second run a no-op.

Postgres-backed (pgvector): needs ``TEST_DATABASE_URL``.
"""

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)

SUFFIX = " | The Daily Social Distancing Show"
THEMES = {
    "covid": ("vaccine", "lockdown"),
    "voting": ("ballots", "gerrymander"),
    "celebrity": ("actor", "musician"),
}
THEME_INDEX = {t: i for i, t in enumerate(THEMES)}
SUB_INDEX = {s: i for subs in THEMES.values() for i, s in enumerate(subs)}


def _corpus():
    rows, n = [], 0
    for theme, subthemes in THEMES.items():
        for sub in subthemes:
            for k in range(6):
                n += 1
                title = f"Segment {n}{SUFFIX}"
                body = (
                    f"{title}\n\nTonight the show covers {theme} again: {sub} news, "
                    f"more {theme} {sub} talk, a {theme} special number {k}"
                )
                rows.append((f"clip{n}", title, body))
    return rows


CORPUS = _corpus()


def _fake_embed(space, texts):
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


class FakeChatModel:
    """Labels from the most frequent distinctive word the prompt shows."""

    def __init__(self):
        self.calls = 0

    def __call__(self, messages):
        self.calls += 1
        text = messages[-1]["content"]
        text = text if isinstance(text, str) else text[0]["text"]
        sample_lines = [l for l in text.splitlines() if l.startswith("- ")]
        words = re.findall(r"[a-z]+", " ".join(sample_lines).lower())
        counts = {}
        for w in words:
            if w in THEMES or w in SUB_INDEX:
                counts[w] = counts.get(w, 0) + 1
        if not counts:
            return {"label": "unclear theme"}
        used = set(re.findall(r'"([^"]+)"', text.split("\n", 1)[0])) if text.startswith("Already used") else set()
        for w in sorted(counts, key=lambda w: (counts[w], w in THEMES), reverse=True):
            if f"{w} coverage" not in used:
                return {"label": f"{w} coverage"}
        return {"label": "coverage again"}


@pytest.fixture(scope="module")
def engine():
    import sqlalchemy as sa

    from shared.database.v2.models import V2Base

    eng = sa.create_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS dataset (id SERIAL PRIMARY KEY)"))
        # The legacy columns the audit / driver read and write.
        for column in (
            "name TEXT", "description TEXT", "slug TEXT", "status TEXT",
            "data_type TEXT", "source_type TEXT", "public BOOLEAN", "settings JSON",
        ):
            conn.execute(sa.text(f"ALTER TABLE dataset ADD COLUMN IF NOT EXISTS {column}"))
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
    import json

    import sqlalchemy as sa

    import shared.analysis.generations as gens
    import shared.analysis.topics_bottom_up as bu
    import shared.analysis.topics_top_down as td
    from shared.analysis import refresh
    from shared.database.v2.models import EmbeddingSpace, Source
    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake_embed)
    # finalize writes the legacy status through this seam; here it lands on
    # the test's dataset table so the driver's re-audit sees it.
    status_calls = []

    def _set_status(ds, st):
        status_calls.append((ds, st))
        with S() as s:
            refresh.set_status(s, ds, st)

    monkeypatch.setattr(steps, "_set_dataset_status", _set_status)
    monkeypatch.setattr(steps, "mark_dataset_error", lambda ds: _set_status(ds, "error"))
    # A UMAP refit pickles its model to object storage; none here.
    monkeypatch.setattr(gens, "_store_umap_model", lambda reducer, ds, pid: f"test://umap/{ds}/{pid}")
    chat = FakeChatModel()
    monkeypatch.setattr(td, "_chat_json_messages", chat)
    monkeypatch.setattr(td, "_deployment_settings", lambda: {})
    monkeypatch.setattr(
        bu, "_llm_extract_topics",
        lambda title, content: sorted({w for w in re.findall(r"[a-z]+", content.lower()) if w in THEMES}),
    )
    monkeypatch.setattr(
        bu, "_embed_topic_texts",
        lambda space, texts: [[1.0 if t == th else 0.0 for th in THEMES] + [0.0] * 5 for t in texts],
    )

    with engine.begin() as conn:
        ds = conn.execute(
            sa.text(
                "INSERT INTO dataset (name, description, slug, status, data_type, public, settings) "
                "VALUES (:n, :d, :s, 'complete', 'sheet', TRUE, CAST(:j AS JSON)) RETURNING id"
            ),
            {"n": "The Daily Show", "d": "YouTube clips of The Daily Show", "s": "daily-show",
             "j": json.dumps({"engine": "v2", "topic_mode": "top_down"})},
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=ds, adapter_type="upload")
        space = EmbeddingSpace(dataset_id=ds, provider="test", model="f8", dims=0)
        s.add_all([src, space])
        s.flush()
        ids = {"dataset_id": ds, "source_id": src.id, "space_id": space.id,
               "status_calls": status_calls, "chat": chat}
        s.commit()
    return ids


# ── building the pre-parity shape ───────────────────────────────────────


def _ingest(S, world):
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [ItemDelivery(native_id=n, text=body, title=title) for n, title, body in CORPUS]
    return ingest_batch_sync(S, world["source_id"], deliveries, world["space_id"], snapshot=True)


def _fit_pca_unstamped(S, world):
    from shared.analysis import enqueue_projection_for_batch
    from shared.database.v2.models import Projection
    from shared.ingest import drain_queue_sync

    class _R:
        retracted = []

        def touched(self):
            return []

    with S() as s:
        enqueue_projection_for_batch(s, world["dataset_id"], world["space_id"], _R(), method="pca")
    drain_queue_sync(S)
    with S() as s:
        gen1 = s.query(Projection).filter(Projection.dataset_id == world["dataset_id"]).one()
        gen1.params = {k: v for k, v in (gen1.params or {}).items() if k != "layout_version"}
        s.commit()
        return gen1.id


def _placeholder_top_down_set(S, world, k=3):
    """What the pre-parity producer wrote: k-means in mid-dim, labels from
    the first members (all "the daily show segments"), numbered on
    collision, one level, no stamp."""
    from shared.database.v2.models import Item, TopicMember, TopicNode, TopicSet

    with S() as s:
        item_ids = [i for (i,) in s.query(Item.id).filter(Item.dataset_id == world["dataset_id"]).order_by(Item.id)]
        ts = TopicSet(
            dataset_id=world["dataset_id"], producer="top_down", generation=1, state="ready",
            params={"method": "kmeans_mid_dim", "k": k, "mid_dims": 8},
        )
        s.add(ts)
        s.flush()
        for c in range(k):
            members = item_ids[c::k]
            node = TopicNode(
                topic_set_id=ts.id,
                canonical_text="the daily show segments" + (f" ({c + 1})" if c else ""),
                aliases=[], level=0, member_count=len(members), rank=c + 1,
            )
            s.add(node)
            s.flush()
            s.bulk_save_objects([TopicMember(topic_id=node.id, unit_id=i, provenance="assign") for i in members])
        s.commit()
        return ts.id


def _embeddings(S, world):
    from shared.database.v2.models import ChunkEmbedding, ItemEmbedding

    with S() as s:
        items = sorted(
            (int(e.item_id), int(e.space_id), [round(float(x), 9) for x in e.vector], e.method)
            for e in s.query(ItemEmbedding).filter(ItemEmbedding.space_id == world["space_id"])
        )
        chunks = s.query(ChunkEmbedding).filter(ChunkEmbedding.space_id == world["space_id"]).count()
        return items, chunks


def _rows(S, world):
    from shared.database.v2.models import Job, Projection, TopicSet

    with S() as s:
        projections = [
            (p.generation, p.method, p.state, dict(p.params or {}), p.aligned_to, p.id)
            for p in s.query(Projection)
            .filter(Projection.dataset_id == world["dataset_id"], Projection.unit_type == "item")
            .order_by(Projection.generation)
        ]
        sets = {}
        for ts in s.query(TopicSet).filter(TopicSet.dataset_id == world["dataset_id"]).order_by(TopicSet.id):
            sets.setdefault(ts.producer, []).append((ts.generation, ts.state, dict(ts.params or {}), ts.id))
        jobs = s.query(Job).filter(Job.dataset_id == world["dataset_id"]).count()
    return projections, sets, jobs


def _row(S, world):
    import sqlalchemy as sa

    with S() as s:
        return s.execute(
            sa.text("SELECT status, settings FROM dataset WHERE id = :id"), {"id": world["dataset_id"]}
        ).mappings().one()


def _audit(S, world, **kw):
    from shared.analysis.audit import audit_dataset, list_datasets

    with S() as s:
        row = list_datasets(s, ids=[world["dataset_id"]])[0]
        return audit_dataset(s, row, **kw)


def _options(world, **over):
    from shared.analysis.refresh import RefreshOptions

    base = dict(ids=[world["dataset_id"]], producers=["top_down", "bottom_up"], apply=True, inline=True)
    base.update(over)
    return RefreshOptions(**base)


# ── the test ────────────────────────────────────────────────────────────


def test_placeholder_dataset_is_refreshed_to_current_without_touching_embeddings(S, world):
    from shared.analysis import refresh
    from shared.analysis.projection import resolve_projection_method
    from shared.analysis.versions import LAYOUT_VERSION, TOPIC_PRODUCER_VERSION
    from shared.database.v2.models import TopicNode

    _ingest(S, world)
    gen1_id = _fit_pca_unstamped(S, world)
    placeholder_id = _placeholder_top_down_set(S, world)
    embeddings_before, chunk_count_before = _embeddings(S, world)
    assert len(embeddings_before) == len(CORPUS) and chunk_count_before > 0
    _, _, jobs_before = _rows(S, world)
    world["status_calls"].clear()

    # 1. The audit names the placeholder shape.
    before = _audit(S, world)
    assert before.engine == "v2" and before.status == "complete"
    assert before.item_count == len(CORPUS)
    assert before.layout.method == "pca" and before.layout.version == 1
    assert before.selected_producers == ("top_down",)  # the row's topic_mode
    td = before.latest_ready("top_down")
    assert td.placeholder and td.version == 1 and td.node_count == 3 and td.suffixed_labels == 2
    assert "stale_topics" in before.flags
    assert before.needs_refresh
    if resolve_projection_method({}) == "umap":
        assert before.classification == "stale_topics" and "stale_layout" in before.flags
    # Judged against both producers, bottom-up is missing too.
    both = _audit(S, world, producers=["top_down", "bottom_up"])
    assert "missing_producer" in both.flags
    assert both.estimated_chat_calls["bottom_up"] == len(CORPUS) + 10
    assert both.estimated_chat_calls["top_down"] > 0

    # 2. Dry run writes nothing.
    log = []
    outcomes = refresh.run(S, _options(world, apply=False), log=log.append)
    assert [o.action for o in outcomes] == ["planned"]
    assert _rows(S, world)[2] == jobs_before
    assert dict(_row(S, world))["status"] == "complete"
    assert any("would refresh" in line for line in log)

    # 3. The refresh, inline against the real handlers.
    log = []
    outcomes = refresh.run(S, _options(world), log=log.append)
    assert [o.action for o in outcomes] == ["refreshed"], log
    outcome = outcomes[0]
    assert outcome.classification_before in ("stale_topics", "missing_producer")
    assert outcome.classification_after == "current"
    assert len(outcome.jobs) == 4  # refit + two producers + finalize

    projections, sets, _ = _rows(S, world)
    assert [(g, m, st) for g, m, st, *_ in projections] == [
        (1, "pca", "ready"),
        (2, resolve_projection_method({}), "promoted"),
    ]
    gen2 = projections[1]
    assert gen2[3].get("layout_version") == LAYOUT_VERSION
    assert gen2[4] == gen1_id  # Procrustes-aligned to the frame it replaces
    assert [(g, st) for g, st, *_ in sets["top_down"]] == [(1, "retired"), (2, "ready")]
    new_td = sets["top_down"][1][2]
    assert new_td["producer_version"] == TOPIC_PRODUCER_VERSION
    assert new_td["method"] in ("hdbscan", "kmeans")
    assert [(g, st) for g, st, *_ in sets["bottom_up"]] == [(1, "ready")]
    assert sets["bottom_up"][0][2]["producer_version"] == TOPIC_PRODUCER_VERSION
    with S() as s:
        labels = [n.canonical_text for n in s.query(TopicNode).filter(TopicNode.topic_set_id == sets["top_down"][1][3])]
    assert labels and not any(re.search(r" \(\d+\)$", l) for l in labels)
    assert world["chat"].calls > 0

    # Embeddings: same rows, same vectors.
    assert _embeddings(S, world) == (embeddings_before, chunk_count_before)

    # The row: producers pinned, topic_mode cleared, status restored.
    row = dict(_row(S, world))
    assert row["status"] == "complete"
    assert row["settings"]["topic_methods"] == ["top_down", "bottom_up"]
    assert "topic_mode" not in row["settings"]
    assert (world["dataset_id"], "updating") not in world["status_calls"]  # the driver, not finalize, set it
    assert world["status_calls"][-1] == (world["dataset_id"], "complete")

    # 4. A second run is a no-op.
    after = _audit(S, world)
    assert after.classification == "current" and set(after.selected_producers) == {"top_down", "bottom_up"}
    _, _, jobs_after = _rows(S, world)
    log = []
    outcomes = refresh.run(S, _options(world), log=log.append)
    assert [(o.action, o.reason) for o in outcomes] == [("skipped", "current")]
    assert _rows(S, world)[0] == projections
    assert _rows(S, world)[2] == jobs_after
    assert _embeddings(S, world) == (embeddings_before, chunk_count_before)

    # 5. ``force`` rebuilds anyway — another generation, still current.
    outcomes = refresh.run(S, _options(world, force=True), log=log.append)
    assert [o.action for o in outcomes] == ["refreshed"]
    projections, sets, _ = _rows(S, world)
    assert [g for g, *_ in projections] == [1, 2, 3] and projections[-1][2] == "promoted"
    assert [(g, st) for g, st, *_ in sets["top_down"]] == [(1, "retired"), (2, "retired"), (3, "ready")]
    assert _embeddings(S, world) == (embeddings_before, chunk_count_before)


def test_busy_and_live_datasets_are_skipped(S, world):
    import sqlalchemy as sa

    from shared.analysis import refresh
    from shared.database.v2.models import Source

    _ingest(S, world)
    _fit_pca_unstamped(S, world)
    _placeholder_top_down_set(S, world)
    rows_before = _rows(S, world)

    with S() as s:
        refresh.set_status(s, world["dataset_id"], "updating")
    outcomes = refresh.run(S, _options(world), log=lambda *_: None)
    assert outcomes[0].action == "skipped" and outcomes[0].reason.startswith("busy: status is 'updating'")

    with S() as s:
        refresh.set_status(s, world["dataset_id"], "complete")
        s.query(Source).filter(Source.id == world["source_id"]).update({"adapter_type": "git"})
        s.commit()
    outcomes = refresh.run(S, _options(world, apply=False), log=lambda *_: None)
    assert outcomes[0].action == "skipped" and "include_live=1" in outcomes[0].reason
    outcomes = refresh.run(S, _options(world, apply=False, include_live=True), log=lambda *_: None)
    assert outcomes[0].action == "planned"

    # Nothing was written by the skips or the dry runs.
    with S() as s:
        row = s.execute(sa.text("SELECT status FROM dataset WHERE id = :id"), {"id": world["dataset_id"]}).scalar_one()
    assert row == "complete"
    assert _rows(S, world) == rows_before


def test_boot_hint_sees_the_stale_dataset(S, world):
    from shared.analysis import audit

    _ingest(S, world)
    _fit_pca_unstamped(S, world)
    _placeholder_top_down_set(S, world)

    lines = []

    class _Log:
        def info(self, m):
            lines.append(("info", m))

        def debug(self, m):
            lines.append(("debug", m))

    summary = audit.log_stale_analysis_hint(_Log(), session_factory=S)
    assert summary["stale"] >= 1 and world["dataset_id"] in summary["stale_ids"]
    assert lines and lines[-1][0] == "info" and "make audit-analysis" in lines[-1][1]
