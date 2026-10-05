"""v2 legs of the agentic system-access work
(docs/spec-agentic-system-access-v2.md):

- serving_v2.search_items — pgvector ANN in the dataset's frozen primary
  space (query embedded via the space's own provider/model), wire ids out;
  V2SearchNotReady / dims-drift errors; retracted items excluded.
- serving_v2.get_first_chunk_texts — current-version ordinal-0 snippets.
- shared.jobs.status.dataset_job_summary — per-kind/state counts + recent
  failures for get_processing_status's v2 branch.
- shared.events.latest_events — the event-feed tail, ascending.

Same harness as the redesign suites: live pgvector Postgres via
TEST_DATABASE_URL, skipped otherwise.
"""

import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))

pytest.importorskip("pgvector")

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


@pytest.fixture(scope="module")
def S(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine)


DATASET_ID = 5252
OTHER_DATASET_ID = 5253


@pytest.fixture()
def fake_embedder(monkeypatch):
    """Route _embed_texts to a deterministic 3-d vector per known query —
    search_items imports it late (steps._embed_texts), so patching the
    module attribute takes effect."""
    vectors = {
        "whales": [1.0, 0.0, 0.0],
        "climate": [0.0, 1.0, 0.0],
    }
    calls = []

    def _fake(space, texts):
        calls.append((space.id, list(texts)))
        return [vectors.get(t, [0.0, 0.0, 1.0]) for t in texts]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)
    return calls


def _mk_item(session, source_id, title, text, vector, space_id, lifecycle="active"):
    from shared.database.v2.models import Chunk, ChunkSet, Item, ItemEmbedding

    item = Item(
        dataset_id=DATASET_ID,
        source_id=source_id,
        native_id=f"native-{title}",
        content_hash=f"hash-{title}",
        title=title,
        lifecycle=lifecycle,
    )
    session.add(item)
    session.flush()
    cs = ChunkSet(item_id=item.id, item_version=item.version, strategy="whole")
    session.add(cs)
    session.flush()
    session.add(
        Chunk(
            chunk_set_id=cs.id,
            ordinal=0,
            modality="text",
            text=text,
            content_hash=f"chash-{title}",
        )
    )
    session.add(
        ItemEmbedding(item_id=item.id, space_id=space_id, vector=vector, method="mean")
    )
    return item


@pytest.fixture(scope="module")
def corpus(S):
    """A frozen 3-d primary space with three active items on distinct
    directions plus one retracted item sitting exactly on the query vector
    (it must never surface). Module-scoped: the schema lives for the whole
    module, so a per-test corpus would accumulate duplicate rows."""
    from shared.database.v2.models import Chunk, ChunkSet, EmbeddingSpace, Source

    with S() as session:
        source = Source(dataset_id=DATASET_ID, adapter_type="upload")
        session.add(source)
        session.flush()
        space = EmbeddingSpace(
            dataset_id=DATASET_ID, name="primary", provider="test", model="f3", dims=3
        )
        session.add(space)
        session.flush()

        whale = _mk_item(
            session, source.id, "Moby Dick", "Call me Ishmael.",
            [1.0, 0.0, 0.0], space.id,
        )
        near = _mk_item(
            session, source.id, "Whale watching", "Boats and binoculars.",
            [0.9, 0.1, 0.0], space.id,
        )
        far = _mk_item(
            session, source.id, "Climate report", "Warming oceans.",
            [0.0, 1.0, 0.0], space.id,
        )
        retracted = _mk_item(
            session, source.id, "Old whale essay", "whales whales",
            [1.0, 0.0, 0.0], space.id, lifecycle="retracted",
        )

        # A chunk set for a superseded version of `whale` — snippets must
        # come from the CURRENT version only.
        stale = ChunkSet(
            item_id=whale.id, item_version=whale.version + 1, strategy="whole"
        )
        session.add(stale)
        session.flush()
        session.add(
            Chunk(
                chunk_set_id=stale.id,
                ordinal=0,
                modality="text",
                text="stale whale text",
                content_hash="chash-stale",
            )
        )
        session.commit()
        return {
            "space": space.id,
            "whale": whale.id,
            "near": near.id,
            "far": far.id,
            "retracted": retracted.id,
        }


# --- serving_v2.search_items --------------------------------------------------

def test_search_items_ranks_by_cosine_with_wire_ids(S, corpus, fake_embedder):
    import serving_v2

    with S() as session:
        rows = serving_v2.search_items(session, DATASET_ID, "whales", k=3)
    assert [r["item_id"] for r in rows] == [
        corpus["whale"], corpus["near"], corpus["far"]
    ]
    assert rows[0]["wire_id"] == serving_v2.to_wire_id(corpus["whale"])
    assert rows[0]["title"] == "Moby Dick"
    scores = [r["score"] for r in rows]
    assert scores == sorted(scores, reverse=True)
    assert scores[0] == pytest.approx(1.0)
    # The query was embedded in THIS dataset's frozen space.
    assert fake_embedder == [(corpus["space"], ["whales"])]


def test_search_items_excludes_retracted_and_respects_k(S, corpus, fake_embedder):
    import serving_v2

    with S() as session:
        rows = serving_v2.search_items(session, DATASET_ID, "whales", k=10)
    ids = {r["item_id"] for r in rows}
    assert corpus["retracted"] not in ids  # sits ON the query vector
    with S() as session:
        top1 = serving_v2.search_items(session, DATASET_ID, "whales", k=1)
    assert len(top1) == 1


def test_search_items_not_ready_without_frozen_space(S, fake_embedder):
    import serving_v2
    from shared.database.v2.models import EmbeddingSpace

    with S() as session:
        with pytest.raises(serving_v2.V2SearchNotReady):
            serving_v2.search_items(session, OTHER_DATASET_ID, "whales")
        # dims=0 = space created but not frozen yet — same error.
        session.add(
            EmbeddingSpace(
                dataset_id=OTHER_DATASET_ID, name="primary",
                provider="test", model="f3", dims=0,
            )
        )
        session.commit()
        with pytest.raises(serving_v2.V2SearchNotReady):
            serving_v2.search_items(session, OTHER_DATASET_ID, "whales")


def test_search_items_dims_drift_is_value_error(S, corpus, monkeypatch):
    import serving_v2
    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", lambda space, texts: [[1.0, 0.0]])
    with S() as session:
        with pytest.raises(ValueError, match="dims"):
            serving_v2.search_items(session, DATASET_ID, "whales")


def test_get_first_chunk_texts_current_version_only(S, corpus):
    import serving_v2

    with S() as session:
        texts = serving_v2.get_first_chunk_texts(
            session, [corpus["whale"], corpus["far"]]
        )
    assert texts[corpus["whale"]] == "Call me Ishmael."  # not the stale set
    assert texts[corpus["far"]] == "Warming oceans."
    with S() as session:
        assert serving_v2.get_first_chunk_texts(session, []) == {}


# --- shared.jobs.status.dataset_job_summary -----------------------------------

def test_dataset_job_summary_counts_and_recent_failures(S):
    import datetime

    from shared.database.v2.models import Job
    from shared.jobs.status import dataset_job_summary

    now = datetime.datetime.utcnow()
    with S() as session:
        session.add_all([
            Job(dataset_id=DATASET_ID, kind="embed", key="e1", state="running"),
            Job(dataset_id=DATASET_ID, kind="embed", key="e2", state="running"),
            Job(dataset_id=DATASET_ID, kind="embed", key="e3", state="queued"),
            Job(dataset_id=DATASET_ID, kind="parse", key="p1", state="done"),
            Job(
                dataset_id=DATASET_ID, kind="chunk", key="c1", state="failed",
                error="boom-old", finished_at=now - datetime.timedelta(hours=2),
            ),
            Job(
                dataset_id=DATASET_ID, kind="embed", key="e4", state="failed",
                error="x" * 500, finished_at=now,
            ),
            # Another dataset's jobs must be invisible.
            Job(dataset_id=OTHER_DATASET_ID, kind="embed", key="o1", state="failed",
                error="other"),
        ])
        session.commit()
        summary = dataset_job_summary(session, DATASET_ID)

    assert summary["counts"]["embed"] == {"running": 2, "queued": 1, "failed": 1}
    assert summary["counts"]["parse"] == {"done": 1}
    assert (summary["queued"], summary["running"], summary["failed"], summary["done"]) \
        == (1, 2, 2, 1)
    failures = summary["recent_failures"]
    assert [f["kind"] for f in failures] == ["embed", "chunk"]  # newest first
    assert len(failures[0]["error"]) == 200  # truncated
    assert "other" not in str(summary)


# --- shared.events.latest_events ----------------------------------------------

def test_latest_events_returns_ascending_tail(S):
    from shared.events import append_event, latest_events

    with S() as session:
        for i in range(8):
            append_event(session, DATASET_ID, f"type_{i}", commit=False)
        session.commit()
        tail = latest_events(session, DATASET_ID, limit=5)
        assert [e.type for e in tail] == [f"type_{i}" for i in range(3, 8)]
        assert [e.seq for e in tail] == sorted(e.seq for e in tail)
        assert latest_events(session, OTHER_DATASET_ID, limit=5) == []
