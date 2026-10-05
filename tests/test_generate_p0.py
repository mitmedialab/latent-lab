"""Generate P0/P1 (ADR-073): registry, plan validation, item mapping,
kind isolation, SSRF/robots guards.

Postgres-backed parts (queue kind isolation, conversation/credential
service) run only when TEST_DATABASE_URL points at a pgvector Postgres:

    TEST_DATABASE_URL=postgresql+pg8000://postgres:test@localhost:55432/postgres \
        pytest tests/test_generate_p0.py

Pure-logic tests always run.
"""

import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DB_LOCAL", "true")

from shared.generate import (  # noqa: E402
    GENERATE_KINDS,
    PlanValidationError,
    all_collector_specs,
    deployment_caps,
    get_collector_spec,
    item_to_delivery,
    validate_plan,
)

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)


# ─────────────────────────────────────────────────────────────────────
# Registry
# ─────────────────────────────────────────────────────────────────────

def test_v1_palette_registered():
    kinds = {s.kind for s in all_collector_specs()}
    assert {"web_search", "web_fetch", "open_data", "data_provider"} <= kinds


def test_free_vs_credentialed_split():
    assert get_collector_spec("web_fetch").free
    assert get_collector_spec("open_data").free
    spec = get_collector_spec("data_provider")
    assert not spec.free
    assert spec.credential_schema is not None


def test_generate_kinds_registered_via_package_import():
    from shared.jobs.registry import registered_kinds

    kinds = registered_kinds()
    for kind in GENERATE_KINDS:
        assert kind in kinds
    # And the package import must NOT have dragged in the ingest DAG
    # handlers (they register only when shared.ingest is imported — the
    # steps module defers that to handler run time).
    # NOTE: other test modules may import shared.ingest first, so only
    # assert the direction that is stable: generate kinds present.


# ─────────────────────────────────────────────────────────────────────
# Plan validation
# ─────────────────────────────────────────────────────────────────────

def _minimal_plan(**overrides):
    plan = {
        "title": "HN AI posts",
        "sources": [
            {
                "collector": "open_data",
                "params": {"source": "hackernews", "query": "AI"},
                "estimated_items": 500,
            }
        ],
    }
    plan.update(overrides)
    return plan


def test_validate_plan_normalizes_and_defaults():
    p = validate_plan(_minimal_plan())
    assert p["title"] == "HN AI posts"
    assert p["refresh"] == {"mode": "one_shot"}
    assert p["caps"]["max_items"] == deployment_caps()["max_items"]
    assert p["sources"][0]["credential_id"] is None


def test_validate_plan_rejects_unregistered_collector():
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[{"collector": "nope"}]))
    assert "not a registered collector" in str(exc.value)


@pytest.fixture()
def data_provider_available():
    """data_provider is registered available=False until its P3 impl
    ships; flip it for the credential-gate tests, restore afterwards."""
    import dataclasses

    from shared.generate.collectors import register_collector

    spec = get_collector_spec("data_provider")
    register_collector(dataclasses.replace(spec, available=True))
    try:
        yield
    finally:
        register_collector(spec)


def test_validate_plan_refuses_unavailable_collector():
    # The worker-side data_provider is a stub: an approved plan would only
    # fail at build time, so validation refuses it up front.
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(
            _minimal_plan(sources=[{"collector": "data_provider", "credential_id": 7}]),
            supplied_credential_ids=[7],
        )
    assert "not available on this deployment yet" in str(exc.value)


def test_validate_plan_requires_credential_for_paid_source(data_provider_available):
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[{"collector": "data_provider"}]))
    assert "requires a credential" in str(exc.value)
    # A supplied credential id passes the gate.
    p = validate_plan(
        _minimal_plan(
            sources=[{"collector": "data_provider", "credential_id": 7}]
        ),
        supplied_credential_ids=[7],
    )
    assert p["sources"][0]["credential_id"] == 7
    # …but only when it belongs to this conversation.
    with pytest.raises(PlanValidationError):
        validate_plan(
            _minimal_plan(
                sources=[{"collector": "data_provider", "credential_id": 8}]
            ),
            supplied_credential_ids=[7],
        )


def test_validate_plan_enforces_collector_params_contract():
    # web_fetch needs the pages to fetch — the worker reads params.urls.
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[{"collector": "web_fetch"}]))
    assert "params.urls must be a non-empty list" in str(exc.value)
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[
            {"collector": "web_fetch", "params": {"urls": ["ftp://x", "https://ok.example/a"]}}
        ]))
    assert "non-http URL" in str(exc.value)
    # A single `url` is normalised to `urls`; duplicates collapse.
    p = validate_plan(_minimal_plan(sources=[
        {"collector": "web_fetch", "params": {"url": "https://ok.example/a "}},
        {"collector": "web_fetch", "params": {"urls": ["https://ok.example/b", "https://ok.example/b"]}},
    ]))
    assert p["sources"][0]["params"] == {"urls": ["https://ok.example/a"]}
    assert p["sources"][1]["params"]["urls"] == ["https://ok.example/b"]
    # open_data needs a known source and a query.
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[
            {"collector": "open_data", "params": {"source": "uspto", "query": ""}}
        ]))
    msg = str(exc.value)
    assert "params.source must be one of" in msg and "params.query is required" in msg
    p = validate_plan(_minimal_plan(sources=[
        {"collector": "open_data", "params": {"source": "ArXiv", "query": "patents"}}
    ]))
    assert p["sources"][0]["params"]["source"] == "arxiv"
    # web_search needs a query.
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[{"collector": "web_search", "params": {}}]))
    assert "params.query is required for web_search" in str(exc.value)


def test_validate_plan_web_fetch_refuses_pdfs_and_normalizes_paging():
    # A PDF link can never be collected (the worker cannot read PDFs) —
    # refuse at propose time instead of failing the build.
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[
            {"collector": "web_fetch",
             "params": {"urls": ["https://x.gov/bill.PDF", "https://x.gov/bill.pdf?dl=1", "https://x.gov/bills"]}}
        ]))
    msg = str(exc.value)
    assert "is a PDF" in msg and "web_fetch cannot read PDFs" in msg
    assert "https://x.gov/bills" not in msg

    p = validate_plan(_minimal_plan(sources=[
        {"collector": "web_fetch",
         "params": {"urls": ["https://api.x/v1"], "records_path": " data.results ",
                    "next_path": "links.next", "max_pages": "500"}}
    ]))
    assert p["sources"][0]["params"] == {
        "urls": ["https://api.x/v1"], "records_path": "data.results",
        "next_path": "links.next", "max_pages": 100,
    }

    with pytest.raises(PlanValidationError) as exc:
        validate_plan(_minimal_plan(sources=[
            {"collector": "web_fetch",
             "params": {"urls": ["https://api.x/v1"], "records_path": 7, "max_pages": 0}}
        ]))
    msg = str(exc.value)
    assert "params.records_path must be a non-empty string" in msg
    assert "params.max_pages must be an integer >= 1" in msg


def test_validate_plan_rejects_foreign_credential_on_free_source():
    # A FREE collector must not become a smuggling lane for another
    # conversation's credential id (the worker would decrypt it).
    with pytest.raises(PlanValidationError) as exc:
        validate_plan(
            _minimal_plan(
                sources=[{"collector": "web_fetch", "credential_id": 42}]
            ),
            supplied_credential_ids=[7],
        )
    assert "does not" in str(exc.value)
    # Non-numeric ids are a validation problem, not a crash.
    with pytest.raises(PlanValidationError):
        validate_plan(
            _minimal_plan(
                sources=[{"collector": "web_fetch", "credential_id": "abc"}]
            )
        )


def test_validate_plan_clamps_caps_to_deployment_maxima():
    hard = deployment_caps()
    p = validate_plan(
        _minimal_plan(caps={"max_items": hard["max_items"] * 100})
    )
    assert p["caps"]["max_items"] == hard["max_items"]
    p2 = validate_plan(_minimal_plan(caps={"max_items": 5}))
    assert p2["caps"]["max_items"] == 5


def test_validate_plan_live_needs_sane_interval():
    with pytest.raises(PlanValidationError):
        validate_plan(_minimal_plan(refresh={"mode": "live"}))
    with pytest.raises(PlanValidationError):
        validate_plan(
            _minimal_plan(refresh={"mode": "live", "interval_seconds": 5})
        )
    p = validate_plan(
        _minimal_plan(refresh={"mode": "live", "interval_seconds": 3600})
    )
    assert p["refresh"]["interval_seconds"] == 3600


def test_validate_plan_env_caps_override(monkeypatch):
    monkeypatch.setenv("LATENTLAB_GENERATE_MAX_ITEMS", "123")
    p = validate_plan(_minimal_plan(caps={"max_items": 999}))
    assert p["caps"]["max_items"] == 123


# ─────────────────────────────────────────────────────────────────────
# schema_hint → ItemDelivery mapping
# ─────────────────────────────────────────────────────────────────────

def test_item_to_delivery_full_mapping():
    d = item_to_delivery(
        {
            "native_id": "r1",
            "fields": {
                "review_body": "great dryer",
                "review_title": "Loved it",
                "rating": 5,
                "review_url": "https://x/1",
                "review_date": "2026-01-02",
            },
            "source_url": "https://x/1",
        },
        {
            "parts": ["review_body"],
            "title": "review_title",
            "link": "review_url",
            "date": "review_date",
            "metadata": ["rating"],
            "group": "rating",
        },
    )
    assert d.native_id == "r1"
    assert [p.field for p in d.parts] == ["review_body"]
    assert d.title == "Loved it"
    assert d.link == "https://x/1"
    assert d.event_date.date() == datetime.date(2026, 1, 2)
    assert d.metadata["rating"] == 5
    assert d.metadata["group"] == "5"


def test_item_to_delivery_skips_empty_content():
    # The parse step hard-fails on empty parts — the mapper must return
    # None instead of delivering a doomed item.
    assert item_to_delivery({"fields": {"body": "   "}}, {}) is None
    assert item_to_delivery({"fields": {}}, {}) is None


def test_item_to_delivery_content_hash_fallback_id_is_stable():
    item = {"fields": {"body": "same text"}}
    a = item_to_delivery(item, {})
    b = item_to_delivery(item, {})
    assert a.native_id == b.native_id
    assert a.native_id.startswith("row:")


def test_item_to_delivery_defaults_all_fields_to_parts():
    d = item_to_delivery(
        {"fields": {"b_col": "beta text", "a_col": "alpha text"}}, {}
    )
    assert [p.field for p in d.parts] == ["a_col", "b_col"]  # sorted, deterministic


def test_item_to_delivery_falls_back_when_hinted_parts_missing():
    # A plan-level field-name mismatch must not silently drop every item.
    d = item_to_delivery(
        {"fields": {"content": "real text"}}, {"parts": ["review_body"]}
    )
    assert d is not None
    assert [p.field for p in d.parts] == ["content"]


# ─────────────────────────────────────────────────────────────────────
# Chat-side guards (SSRF / robots / scheme)
# ─────────────────────────────────────────────────────────────────────

def test_fetch_guard_rejects_private_and_bad_schemes():
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))
    from generate_chat import _guard_url

    assert _guard_url("ftp://example.com/x") is not None
    assert _guard_url("http://127.0.0.1/meta") is not None
    assert _guard_url("http://169.254.169.254/latest") is not None
    assert _guard_url("http://10.1.2.3/") is not None
    assert _guard_url("http://[::1]/") is not None


def test_fetch_guard_accepts_public(monkeypatch):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))
    import generate_chat

    monkeypatch.setattr(
        generate_chat.socket,
        "getaddrinfo",
        lambda host, port: [(2, 1, 6, "", ("93.184.216.34", 0))],
    )
    assert generate_chat._guard_url("https://example.com/page") is None


# ─────────────────────────────────────────────────────────────────────
# Postgres-backed: queue kind isolation + conversation service
# ─────────────────────────────────────────────────────────────────────

@needs_pg
class TestQueueKindIsolation:
    @pytest.fixture()
    def session(self):
        import sqlalchemy as sa
        from sqlalchemy.orm import sessionmaker

        from shared.database.v2.models import V2Base

        engine = sa.create_engine(TEST_DB_URL)
        # Only the tables these tests touch — none carry pgvector columns,
        # so a plain Postgres works here (the full suite convention still
        # documents a pgvector Postgres for the other redesign suites).
        needed = [
            V2Base.metadata.tables[n]
            for n in (
                "job",
                "generation_conversation",
                "generation_message",
                "generation_credential",
            )
        ]
        V2Base.metadata.create_all(engine, tables=needed, checkfirst=True)
        Session = sessionmaker(bind=engine)
        s = Session()
        yield s
        s.rollback()
        s.execute(sa.text("DELETE FROM job"))
        s.execute(sa.text("DELETE FROM generation_message"))
        s.execute(sa.text("DELETE FROM generation_credential"))
        s.execute(sa.text("DELETE FROM generation_conversation"))
        s.commit()
        s.close()

    def test_generate_worker_never_claims_dag_kinds_and_vice_versa(self, session):
        from shared.jobs import claim, enqueue

        enqueue(session, "generate_collect", dataset_id=1,
                key_inputs={"dataset_id": 1, "kind": "generate_collect"})
        enqueue(session, "embed", dataset_id=1,
                key_inputs={"item": 1, "content_hash": "x", "space_id": 1})

        got = claim(session, "gen-worker", kinds=list(GENERATE_KINDS))
        assert got is not None and got.kind == "generate_collect"
        # A generate worker asking again gets nothing (the embed job is
        # invisible to its kinds filter).
        assert claim(session, "gen-worker", kinds=list(GENERATE_KINDS)) is None
        # The DAG worker sees only the embed job.
        got2 = claim(session, "dag-worker", kinds=["parse", "chunk", "embed",
                                                   "item_embed"])
        assert got2 is not None and got2.kind == "embed"

    def test_fail_without_retry_parks_immediately(self, session):
        from shared.jobs import claim, enqueue, fail

        enqueue(session, "generate_collect", dataset_id=3,
                key_inputs={"dataset_id": 3, "kind": "generate_collect"})
        job = claim(session, "gen-worker", kinds=list(GENERATE_KINDS))
        assert job is not None and job.attempts == 1
        # The default keeps the backoff ladder (attempt 1 of 3 → requeued)…
        assert fail(session, job.id, "transient", worker="gen-worker") == "queued"
        job = claim(session, "gen-worker", kinds=list(GENERATE_KINDS))
        assert job is None  # run_after is in the future (backoff)
        session.execute(__import__("sqlalchemy").text("UPDATE job SET run_after = now()"))
        session.commit()
        job = claim(session, "gen-worker", kinds=list(GENERATE_KINDS))
        assert job is not None and job.attempts == 2
        # …while retry=False parks at once, attempts unspent.
        assert fail(session, job.id, "deterministic", worker="gen-worker", retry=False) == "failed"
        assert claim(session, "gen-worker", kinds=list(GENERATE_KINDS)) is None

    def test_one_in_flight_generate_collect_per_dataset(self, session):
        from shared.jobs import enqueue

        first = enqueue(session, "generate_collect", dataset_id=2,
                        key_inputs={"dataset_id": 2, "kind": "generate_collect"},
                        force=True)
        second = enqueue(session, "generate_collect", dataset_id=2,
                         key_inputs={"dataset_id": 2, "kind": "generate_collect"},
                         force=True)
        assert first.id == second.id  # collapsed into the active job

    def test_conversation_service_roundtrip(self, session):
        from shared.generate import (
            append_message,
            chat_history_for_agent,
            create_conversation,
            credential_ids_for_conversation,
            get_conversation_for_owner,
            store_credential,
        )
        from shared.generate.service import decrypt_credential

        conv = create_conversation(session, "42", title="t")
        assert get_conversation_for_owner(session, conv.id, "42") is not None
        # Existence masking: wrong owner reads as missing.
        assert get_conversation_for_owner(session, conv.id, "43") is None

        append_message(session, conv.id, "user", {"text": "hi"})
        append_message(session, conv.id, "assistant", {"text": "hello"})
        append_message(session, conv.id, "tool", {"text": "internal"})
        history = chat_history_for_agent(session, conv.id)
        assert history == [{"query": "hi", "answer": "hello"}]

        cred = store_credential(session, conv.id, "42", "apify", "api_key",
                                "sekrit-token")
        assert cred.secret_ciphertext != "sekrit-token"
        assert cred.secret_ciphertext.startswith("enc::")
        assert decrypt_credential(session, cred.id) == "sekrit-token"
        assert credential_ids_for_conversation(session, conv.id) == [cred.id]

    def test_dispatch_honors_the_agent_loop_contract(self, session):
        """run_agent_loop invokes dispatch(ToolCall) -> ToolResult; a
        mismatched dispatch signature makes every tool call fail at
        runtime while all import checks pass — pin the contract."""
        sys.path.insert(
            0, os.path.join(os.path.dirname(__file__), "..", "app_server")
        )
        # ToolCall/ToolResult come from generate_chat's own namespace: when
        # several test files share a process, a run-time import of
        # shared.ai_client.tools can be a different module copy than the
        # one generate_chat is bound to, and isinstance would then fail.
        from generate_chat import ToolCall, ToolResult, build_generate_tools
        from shared.generate import create_conversation

        conv = create_conversation(session, "42", title="contract")
        specs, dispatch, state = build_generate_tools(conv, session, user=None)
        assert {s.name for s in specs} >= {"list_collectors", "propose_plan"}

        result = dispatch(ToolCall(id="t1", name="list_collectors", input={}))
        assert isinstance(result, ToolResult)
        assert result.tool_call_id == "t1"
        assert not result.is_error
        assert "web_fetch" in result.content

        unknown = dispatch(ToolCall(id="t2", name="nope", input={}))
        assert isinstance(unknown, ToolResult) and unknown.is_error

        # propose_plan through the real dispatch stores the plan.
        good = dispatch(
            ToolCall(
                id="t3",
                name="propose_plan",
                input={
                    "plan": {
                        "title": "contract corpus",
                        "sources": [
                            {"collector": "open_data",
                             "params": {"source": "hackernews", "query": "x"}}
                        ],
                    }
                },
            )
        )
        assert not good.is_error
        session.refresh(conv)
        assert conv.status == "plan_proposed"
        assert conv.plan and conv.plan["title"] == "contract corpus"
