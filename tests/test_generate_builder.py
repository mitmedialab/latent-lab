"""Generate builder (ADR-073): run_collect end-to-end against Postgres.

Runs the REAL generate_collect handler in-process — plan → collectors →
schema_hint mapping → upsert_batch → followup scheduling — with only the
embedding provider monkeypatched (the P2-suite convention) and a
deterministic in-process FakeCollector (no network).

    TEST_DATABASE_URL=postgresql+pg8000://postgres@host:port/db \
        pytest tests/test_generate_builder.py
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DB_LOCAL", "true")

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs Postgres)"
)

pytestmark = needs_pg

from shared.generate.collectors import CollectorSpec, register_collector  # noqa: E402

register_collector(
    CollectorSpec(
        kind="fake",
        label="Fake",
        description="test-only",
        impl="tests.generate_fake_collector:FakeCollector",
        free=True,
    )
)

_ROWS = [
    {"native_id": "a", "fields": {"body": "alpha text one", "rating": 1},
     "link": "https://x/a", "date": "2026-01-01"},
    {"native_id": "b", "fields": {"body": "beta text two", "rating": 2},
     "link": "https://x/b"},
    {"native_id": "c", "fields": {"body": "gamma text three", "rating": 3}},
]

_SCHEMA = {"parts": ["body"], "metadata": ["rating"], "group": "rating",
           "link": "link", "date": "date", "native_id": "native_id"}


def _plan(rows=_ROWS, caps=None):
    return {
        "title": "fake corpus",
        "sources": [{"collector": "fake", "params": {"rows": rows},
                     "credential_id": None}],
        "schema_hint": _SCHEMA,
        "refresh": {"mode": "one_shot"},
        "caps": caps or {"max_items": 100, "max_bytes": 10_000_000,
                         "max_cost_usd": 1.0},
        "provenance": {},
    }


@pytest.fixture(scope="module")
def engine():
    import sqlalchemy as sa

    from shared.database.v2.models import V2Base

    eng = sa.create_engine(TEST_DB_URL)
    with eng.begin() as conn:
        # Minimal legacy anchor with exactly the columns the builder's
        # raw-SQL touches (the P2-suite pattern, extended).
        conn.execute(sa.text("DROP TABLE IF EXISTS dataset CASCADE"))
        conn.execute(
            sa.text(
                "CREATE TABLE dataset (id SERIAL PRIMARY KEY, "
                "status TEXT DEFAULT 'processing', settings JSONB, "
                "last_synced_at TIMESTAMPTZ, sync_paused BOOLEAN, "
                "sync_interval_seconds INTEGER)"
            )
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


@pytest.fixture(autouse=True)
def fake_embedder(monkeypatch):
    from shared.ingest import steps

    monkeypatch.setattr(
        steps,
        "_embed_texts",
        lambda space, texts: [[1.0, 0.5, float(len(t) % 5), 2.0] for t in texts],
    )


@pytest.fixture()
def world(engine, S):
    import sqlalchemy as sa

    from shared.database.v2.models import (
        EmbeddingSpace,
        GenerationConversation,
        Source,
    )

    with engine.begin() as conn:
        # The pair the space is declared with rides in the dataset settings
        # (every door stamps it at creation), so a re-collect's unfrozen-
        # space re-resolution is deterministic — the test/fake-4d space
        # below matches it.
        dataset_id = conn.execute(
            sa.text(
                "INSERT INTO dataset (status, settings) VALUES "
                "('processing', '{\"engine\": \"v2\", "
                "\"embedding_provider\": \"test\", \"embedding_model\": \"fake-4d\"}') "
                "RETURNING id"
            )
        ).scalar_one()
    with S() as s:
        conv = GenerationConversation(
            owner_id="1", status="approved", plan=_plan(), dataset_id=dataset_id
        )
        s.add(conv)
        s.flush()
        src = Source(
            dataset_id=dataset_id,
            adapter_type="generate",
            config={"plan": conv.plan, "conversation_id": conv.id,
                    "field_map": {"group": "group"}},
        )
        space = EmbeddingSpace(
            dataset_id=dataset_id, provider="test", model="fake-4d", dims=0
        )
        s.add_all([src, space])
        s.commit()
        return {"dataset_id": dataset_id, "conversation_id": conv.id}


def _run(S, world):
    from shared.generate.steps import run_collect

    with S() as s:
        return run_collect(
            s,
            {"dataset_id": world["dataset_id"],
             "conversation_id": world["conversation_id"]},
        )


def _drain_dag(S):
    """Drain ONLY the ingest DAG kinds (leave analysis followups queued —
    they need the full processing runtime)."""
    from shared.jobs import claim, complete, fail

    kinds = ["parse", "chunk", "embed", "item_embed"]
    from shared.jobs.registry import get_handler

    with S() as s:
        for _ in range(100):
            job = claim(s, "test-dag", kinds=kinds)
            if job is None:
                break
            try:
                result = get_handler(job.kind)(s, job.payload or {})
                complete(s, job.id, result=result, worker="test-dag")
            except Exception as exc:  # pragma: no cover
                fail(s, job.id, str(exc), worker="test-dag")


def test_collect_lands_items_and_schedules_followups(S, world):
    import sqlalchemy as sa

    from shared.database.v2.models import DatasetEvent, Item, Job

    out = _run(S, world)
    assert out["items_collected"] == 3
    assert out["items_delivered"] == 3
    assert out["created"] == 3
    assert "partial" not in out

    with S() as s:
        items = (
            s.query(Item).filter(Item.dataset_id == world["dataset_id"]).all()
        )
        assert {i.native_id for i in items} == {"a", "b", "c"}
        by_nid = {i.native_id: i for i in items}
        assert by_nid["a"].link == "https://x/a"
        assert by_nid["a"].item_metadata["rating"] == 1
        assert by_nid["a"].item_metadata["group"] == "1"
        assert by_nid["a"].event_date is not None

        kinds = {
            j.kind
            for j in s.query(Job).filter(Job.dataset_id == world["dataset_id"])
        }
        # Ingest DAG + the reconciliation-scheduled followups.
        assert {"parse", "chunk", "embed", "item_embed"} <= kinds
        assert "finalize_ingest" in kinds
        assert "project_fit" in kinds

        types = [
            e.type
            for e in s.query(DatasetEvent)
            .filter(DatasetEvent.dataset_id == world["dataset_id"])
            .order_by(DatasetEvent.seq)
        ]
        assert "items_changed" in types
        assert "generate_complete" in types

        # last_synced_at bookkeeping for the refresh due-scan.
        last = s.execute(
            sa.text("SELECT last_synced_at FROM dataset WHERE id = :id"),
            {"id": world["dataset_id"]},
        ).scalar_one()
        assert last is not None

    _drain_dag(S)
    with S() as s:
        from shared.database.v2.models import ItemEmbedding

        vecs = (
            s.query(ItemEmbedding)
            .join(Item, Item.id == ItemEmbedding.item_id)
            .filter(Item.dataset_id == world["dataset_id"])
            .count()
        )
        assert vecs == 3


def test_recollection_is_incremental_noop(S, world):
    first = _run(S, world)
    assert first["created"] == 3
    second = _run(S, world)
    assert second["created"] == 0
    assert second["unchanged"] == 3
    assert second["retracted"] == 0


def _set_plan(S, world, plan):
    from shared.database.v2.models import GenerationConversation, Source

    with S() as s:
        conv = s.get(GenerationConversation, world["conversation_id"])
        conv.plan = plan
        src = (
            s.query(Source)
            .filter(Source.dataset_id == world["dataset_id"])
            .first()
        )
        cfg = dict(src.config or {})
        cfg["plan"] = plan  # the approval-stamped copy the builder executes
        src.config = cfg
        from sqlalchemy.orm.attributes import flag_modified

        flag_modified(src, "config")
        s.commit()


def test_caps_land_partial_without_snapshot(S, world):
    out_full = _run(S, world)
    assert out_full["created"] == 3  # establish a corpus first

    _set_plan(S, world, _plan(caps={"max_items": 2, "max_bytes": 10_000_000,
                                    "max_cost_usd": 1.0}))
    out = _run(S, world)
    assert out.get("partial") is True
    assert "max_items" in out["reason"]
    assert out["items_delivered"] == 2  # what was collected still lands
    assert out["snapshot"] is False     # a truncated run never snapshots…
    assert out["retracted"] == 0        # …so the corpus is NOT shrunk

    from shared.database.v2.models import DatasetEvent, Item

    with S() as s:
        active = (
            s.query(Item)
            .filter(Item.dataset_id == world["dataset_id"])
            .filter(Item.lifecycle == "active")
            .count()
        )
        assert active == 3  # the item the cap skipped is untouched
        types = {
            e.type
            for e in s.query(DatasetEvent).filter(
                DatasetEvent.dataset_id == world["dataset_id"]
            )
        }
        assert "generate_partial" in types


def test_zero_emit_complete_run_never_wipes_corpus(S, world):
    out_full = _run(S, world)
    assert out_full["created"] == 3

    # A transiently-empty provider result (valid 200, zero items) must
    # not retract the previously built corpus.
    _set_plan(S, world, _plan(rows=[]))
    out = _run(S, world)
    assert out["items_delivered"] == 0
    assert out["snapshot"] is False
    assert out["retracted"] == 0

    from shared.database.v2.models import Item

    with S() as s:
        active = (
            s.query(Item)
            .filter(Item.dataset_id == world["dataset_id"])
            .filter(Item.lifecycle == "active")
            .count()
        )
        assert active == 3


def test_source_error_is_isolated_and_blocks_snapshot(S, world):
    plan = _plan()
    plan["sources"] = [
        {"collector": "fake", "params": {"explode": True}, "credential_id": None},
        {"collector": "fake", "params": {"rows": _ROWS}, "credential_id": None},
    ]
    _set_plan(S, world, plan)
    out = _run(S, world)
    # The exploding source is recorded, the good source still lands…
    assert out["items_delivered"] == 3
    errors = [s for s in out["sources"] if s.get("error")]
    assert len(errors) == 1 and "exploded" in errors[0]["error"]
    # …and an incomplete collection never claims snapshot semantics.
    assert out["snapshot"] is False


def test_cancel_issued_before_the_worker_claims_is_honoured(S, world):
    from shared.database.v2.models import GenerationConversation

    with S() as s:
        conv = s.get(GenerationConversation, world["conversation_id"])
        conv.cancel_requested = True
        s.commit()

    # Cancel clicked while the job was still waiting for a worker: the run
    # must stop before its first fetch, not after 50 items. Enqueue paths
    # (approve, due-scan, /reprocess) clear the flag, so a set flag at
    # entry always belongs to THIS run.
    out = _run(S, world)
    assert out["items_delivered"] == 0
    assert out["partial"] is True and out["reason"] == "cancelled by user"
    assert out["snapshot"] is False


def test_empty_first_collection_parks_immediately_when_deterministic(S, world):
    from shared.jobs import NonRetryableStepError

    # Every source ran to completion and matched nothing: retrying the
    # same plan cannot help, so the failure is non-retryable (the worker
    # parks the job at once and the dataset flips to error right away).
    plan = _plan()
    plan["sources"] = [{"collector": "fake", "params": {"rows": []}, "credential_id": None}]
    _set_plan(S, world, plan)
    with pytest.raises(NonRetryableStepError) as exc:
        _run(S, world)
    msg = str(exc.value)
    assert msg.startswith("no items collected — fake: 0 items")
    assert "params.urls" in msg  # the fix hint the status panel shows


def test_empty_first_collection_with_a_raising_source_keeps_the_retry(S, world):
    from shared.jobs import NonRetryableStepError

    plan = _plan()
    plan["sources"] = [
        {"collector": "fake", "params": {"explode": True}, "credential_id": None},
        {"collector": "fake", "params": {"rows": []}, "credential_id": None},
    ]
    _set_plan(S, world, plan)
    with pytest.raises(RuntimeError) as exc:
        _run(S, world)
    assert not isinstance(exc.value, NonRetryableStepError)  # may be transient
    msg = str(exc.value)
    assert msg.startswith("no items collected")
    assert "exploded" in msg and "0 items" in msg


def test_empty_recollection_over_a_corpus_is_not_a_failure(S, world):
    # First run lands 3 items; a later empty run keeps them (no-wipe) and
    # completes instead of raising — the corpus is intact.
    assert _run(S, world)["created"] == 3
    _set_plan(S, world, _plan(rows=[]))
    out = _run(S, world)
    assert out["items_delivered"] == 0 and out["snapshot"] is False


def test_foreign_credential_is_invisible(S, world):
    from shared.generate.service import decrypt_credential, store_credential

    with S() as s:
        cred = store_credential(
            s, world["conversation_id"], "1", "apify", "api_key", "sekrit"
        )
        # Correct conversation → plaintext; any other scope → None.
        assert decrypt_credential(
            s, cred.id, conversation_id=world["conversation_id"]
        ) == "sekrit"
        assert decrypt_credential(s, cred.id, conversation_id=999999) is None


def test_snapshot_retention_replaces_not_appends(S, world, monkeypatch):
    import shared.storage.operations as ops

    uploaded, deleted = [], []
    monkeypatch.setattr(ops, "upload_file", lambda body, key, ct: uploaded.append(key) or True)
    monkeypatch.setattr(ops, "delete_file", lambda key: deleted.append(key) or True)

    _run(S, world)  # complete run 1 → retained batch 1
    _set_plan(S, world, _plan(rows=_ROWS[:2]))  # complete run 2 (retracts c)
    _run(S, world)

    from shared.database.v2.models import Source

    with S() as s:
        src = (
            s.query(Source).filter(Source.dataset_id == world["dataset_id"]).first()
        )
        keys = (src.config or {}).get("raw_batches") or []
        # Snapshot sources retain exactly ONE batch — the latest state —
        # so reingest cannot resurrect retracted items and storage cannot
        # grow without bound on live refreshes.
        assert len(keys) == 1
        assert deleted  # the superseded blob was pruned


def test_deleting_dataset_skips_without_writes(S, world):
    import sqlalchemy as sa

    with S() as s:
        s.execute(
            sa.text("UPDATE dataset SET status='deleting' WHERE id=:id"),
            {"id": world["dataset_id"]},
        )
        s.commit()
    out = _run(S, world)
    assert out == {"skipped": "dataset deleting"}

    with S() as s:
        s.execute(
            sa.text("DELETE FROM dataset WHERE id=:id"),
            {"id": world["dataset_id"]},
        )
        s.commit()
    out2 = _run(S, world)
    assert out2["skipped"] == "dataset deleted"


def test_empty_text_items_are_skipped_not_delivered(S, world):
    rows = _ROWS + [{"native_id": "empty", "fields": {"body": "   "}}]
    _set_plan(S, world, _plan(rows=rows))

    out = _run(S, world)
    assert out["items_collected"] == 4
    assert out["items_delivered"] == 3  # the empty one never reaches parse


# ─────────────────────────────────────────────────────────────────────
# Recovery: a space declared under a bad pair, and embeds that failed
# ─────────────────────────────────────────────────────────────────────

def _drain_dag_with(S, monkeypatch, embedder):
    """Drain the ingest DAG with ``embedder`` standing in for the provider.
    A raising embedder parks its jobs FAILED outright (retry=False) — the
    state the real worker's retry ladder ends in after a deterministic
    provider error — instead of leaving them queued behind a backoff."""
    from shared.ingest import steps
    from shared.jobs import claim, complete, fail
    from shared.jobs.registry import get_handler

    monkeypatch.setattr(steps, "_embed_texts", embedder)
    kinds = ["parse", "chunk", "embed", "item_embed"]
    with S() as s:
        for _ in range(100):
            job = claim(s, "test-dag", kinds=kinds)
            if job is None:
                break
            try:
                result = get_handler(job.kind)(s, job.payload or {})
                complete(s, job.id, result=result, worker="test-dag")
            except Exception as exc:
                fail(s, job.id, str(exc), worker="test-dag", retry=False)


def test_recollect_heals_items_whose_embed_step_failed(S, world, monkeypatch):
    """The production shape of the Cohere/OpenAI mismatch: the first
    build collects and chunks everything, every embed job fails, the
    dataset flips to error. Once the pair is right, Re-collect must embed
    those (unchanged) items — the diff alone would leave them without
    vectors forever."""
    from shared.database.v2.models import Item, ItemEmbedding, Job

    def _boom(space, texts):
        raise RuntimeError("Cohere embed error: 404, model 'text-embedding-3-small' not found")

    out = _run(S, world)
    assert out["items_delivered"] == 3 and out["healed"] == 0
    _drain_dag_with(S, monkeypatch, _boom)
    with S() as s:
        assert s.query(ItemEmbedding).join(Item).filter(
            Item.dataset_id == world["dataset_id"]
        ).count() == 0
        assert s.query(Job).filter(
            Job.dataset_id == world["dataset_id"], Job.kind == "embed", Job.state == "failed"
        ).count() >= 1

    # The provider works now: the re-collect re-enqueues the three items'
    # DAGs (force — their content keys already read done/failed).
    out = _run(S, world)
    assert out["items_delivered"] == 3
    assert out["unchanged"] == 3
    assert out["healed"] == 3
    _drain_dag_with(
        S, monkeypatch, lambda space, texts: [[1.0, 0.5, float(len(t) % 5), 2.0] for t in texts]
    )
    with S() as s:
        assert s.query(ItemEmbedding).join(Item).filter(
            Item.dataset_id == world["dataset_id"]
        ).count() == 3

    # A third run has nothing to heal.
    assert _run(S, world)["healed"] == 0


def test_recollect_redeclares_an_unfrozen_space_from_fixed_settings(S, world):
    """A space that embedded nothing follows the dataset's settings on the
    next run (PATCH /dataset/{id}/settings is the recovery path); a space
    that already holds vectors never changes."""
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace

    def _space(s):
        return (
            s.query(EmbeddingSpace)
            .filter(EmbeddingSpace.dataset_id == world["dataset_id"], EmbeddingSpace.is_primary.is_(True))
            .one()
        )

    with S() as s:
        assert (_space(s).provider, _space(s).model, _space(s).dims) == ("test", "fake-4d", 0)
        s.execute(
            sa.text(
                "UPDATE dataset SET settings = '{\"engine\": \"v2\", "
                "\"embedding_provider\": \"test2\", \"embedding_model\": \"fake-4d-fixed\"}' "
                "WHERE id = :id"
            ),
            {"id": world["dataset_id"]},
        )
        s.commit()

    _run(S, world)
    with S() as s:
        space = _space(s)
        assert (space.provider, space.model) == ("test2", "fake-4d-fixed")
        # Freeze it (as the first successful embed batch would) and change
        # the settings again: the frozen pair is the truth.
        space.dims = 4
        s.execute(
            sa.text(
                "UPDATE dataset SET settings = '{\"engine\": \"v2\", "
                "\"embedding_provider\": \"test3\", \"embedding_model\": \"other\"}' "
                "WHERE id = :id"
            ),
            {"id": world["dataset_id"]},
        )
        s.commit()

    _run(S, world)
    with S() as s:
        assert (_space(s).provider, _space(s).model, _space(s).dims) == ("test2", "fake-4d-fixed", 4)


def test_collect_fails_loudly_on_an_incompatible_stored_pair(S, world):
    """A dataset whose stored settings pin a provider whose model belongs
    to another provider fails the collect job with the actionable message
    — never a 404 per embed request."""
    import sqlalchemy as sa

    from shared.ai_client.settings import EmbeddingConfigError

    with S() as s:
        s.execute(
            sa.text(
                "UPDATE dataset SET settings = '{\"engine\": \"v2\", "
                "\"embedding_provider\": \"cohere\", \"embedding_model\": \"text-embedding-3-small\"}' "
                "WHERE id = :id"
            ),
            {"id": world["dataset_id"]},
        )
        s.commit()
    with pytest.raises(EmbeddingConfigError) as exc:
        _run(S, world)
    msg = str(exc.value)
    assert "cannot run on the 'cohere' provider" in msg
    assert f"PATCH /dataset/{world['dataset_id']}/settings" in msg
