"""Generate planning-turn hardening (ADR-073 follow-up).

Pins the behaviour that keeps the chat transcript honest when a turn goes
wrong: the consulted-source list derived from the tool trace, the
user-facing error classification, the persisted failed turn (partial
text + error marker) that replays cleanly, the never-blank answer
fallback, the soft deadline wrap-up, and the SSE stream's keepalives,
hard timeout, and structured error frames.

Postgres-backed parts run only when TEST_DATABASE_URL points at a
Postgres (no pgvector needed — only the generation_* and job tables):

    TEST_DATABASE_URL=postgresql+pg8000://postgres:test@localhost:55432/postgres \
        pytest tests/test_generate_turn_hardening.py
"""

import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))
os.environ.setdefault("DB_LOCAL", "true")

_modules_before = set(sys.modules)
import generate_chat  # noqa: E402
from generate_chat import (  # noqa: E402
    GenerateTurnError,
    classify_turn_error,
    sources_from_trace,
)
from shared.ai_client.tools import ToolCall, ToolCallResponse  # noqa: E402

# Leave sys.modules as this module found it for the shared.ai_client tree.
# Several later-collected test modules stub that tree at import time,
# guarded by "not already loaded"; a real package left behind here would
# make those stubs silently skip and their tests run against real
# providers (EMBEDDING_MODEL errors). The objects imported above stay
# bound; later modules that need the real package re-import it.
for _name in [
    n for n in list(sys.modules)
    if n not in _modules_before and (n == "shared.ai_client" or n.startswith("shared.ai_client."))
]:
    del sys.modules[_name]
del _modules_before

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")
needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs Postgres)"
)


# ─────────────────────────────────────────────────────────────────────
# Pure logic
# ─────────────────────────────────────────────────────────────────────

def test_sources_from_trace_pages_searches_open_data():
    trace = [
        {"name": "list_collectors", "input": {}, "ok": True, "result_preview": "- web_fetch"},
        {
            "name": "fetch_url",
            "input": {"url": "https://developer.uspto.gov/api-catalog"},
            "ok": True,
            "result_preview": "# USPTO API Catalog\nhttps://developer.uspto.gov/api-catalog\n\nbody",
        },
        {  # duplicate page → deduped
            "name": "fetch_url",
            "input": {"url": "https://developer.uspto.gov/api-catalog"},
            "ok": True,
            "result_preview": "# again",
        },
        {
            "name": "fetch_url",
            "input": {"url": "https://patentsview.org/apis"},
            "ok": False,
            "result_preview": "Error: HTTP 403 for https://patentsview.org/apis.",
        },
        {
            "name": "web_search",
            "input": {"query": "USPTO 2026 patent abstracts"},
            "ok": False,
            "result_preview": "Error: no search API key is configured on this deployment (LATENTLAB_SEARCH_API_KEY). Use query_open_dataset…",
        },
        {
            "name": "query_open_dataset",
            "input": {"source": "arxiv", "query": "patent abstracts"},
            "ok": True,
            "result_preview": "~12 total matches",
        },
        {"name": "propose_plan", "input": {"plan": {"title": "x"}}, "ok": True, "result_preview": "Plan stored"},
    ]
    sources = sources_from_trace(trace)
    assert [s["kind"] for s in sources] == ["page", "page", "search", "open_data"]
    page, bad_page, search, open_data = sources
    assert page == {
        "kind": "page",
        "url": "https://developer.uspto.gov/api-catalog",
        "title": "USPTO API Catalog",
        "ok": True,
        "note": None,
    }
    assert bad_page["ok"] is False
    assert bad_page["note"].startswith("Error: HTTP 403")
    assert bad_page["title"] is None
    assert search["title"] == "USPTO 2026 patent abstracts" and search["url"] is None
    assert "no search API key" in search["note"]
    assert open_data["url"].startswith("https://arxiv.org/search/?query=patent%20abstracts")
    assert open_data["title"] == "arxiv: patent abstracts"


def test_sources_from_trace_caps_entries(monkeypatch):
    monkeypatch.setattr(generate_chat, "MAX_SOURCE_ENTRIES", 3)
    trace = [
        {"name": "fetch_url", "input": {"url": f"https://x.example/{i}"}, "ok": True, "result_preview": ""}
        for i in range(10)
    ]
    assert len(sources_from_trace(trace)) == 3


def test_classify_turn_error_maps_provider_failures():
    class Busy(Exception):
        status_code = 529

    class Forbidden(Exception):
        status_code = 401

    class Rejected(Exception):
        status_code = 400

    code, msg, status, recoverable = classify_turn_error(Busy("overloaded"))
    assert (code, status, recoverable) == ("provider_busy", 503, True)
    assert "send your message again" in msg

    code, msg, status, recoverable = classify_turn_error(Forbidden("bad key"))
    assert (code, status, recoverable) == ("provider_auth", 502, False)

    code, msg, status, recoverable = classify_turn_error(Rejected("tools must be defined"))
    assert (code, status, recoverable) == ("provider_rejected", 502, True)
    assert "tools must be defined" in msg

    code, msg, status, recoverable = classify_turn_error(NotImplementedError("no tools"))
    assert (code, status, recoverable) == ("not_supported", 501, False)

    code, msg, status, recoverable = classify_turn_error(RuntimeError("boom at postgresql://u:p@db/x"))
    assert (code, status, recoverable) == ("agent_error", 500, True)
    # Unexpected errors name the class only — never the raw text.
    assert "RuntimeError" in msg and "boom" not in msg and "postgresql" not in msg


def test_sanitize_error_text_redacts_secrets_and_flattens():
    from generate_chat import sanitize_error_text

    raw = (
        "Error   code: 400\n  api_key=sk-ant-abcdefghijklmnop bearer AbCdEfGhIjKl "
        "dsn postgresql+pg8000://user:pw@db.internal:5432/latent "
        "request_id 0123456789abcdef0123456789abcdef"
    )
    out = sanitize_error_text(raw, limit=400)
    assert "\n" not in out and "  " not in out
    assert "sk-ant-abcdefghijklmnop" not in out and "AbCdEfGhIjKl" not in out
    assert "user:pw@db.internal" not in out
    assert "0123456789abcdef0123456789abcdef" not in out
    assert "[redacted]" in out and out.startswith("Error code: 400")
    assert len(sanitize_error_text("x" * 1000)) == 200


def test_sources_from_trace_filters_schemes_and_lets_a_retry_supersede():
    trace = [
        {"name": "fetch_url", "input": {"url": "javascript:alert(1)"}, "ok": False, "result_preview": "Error: refused"},
        {"name": "fetch_url", "input": {"url": "file:///etc/passwd"}, "ok": False, "result_preview": "Error: refused"},
        {"name": "fetch_url", "input": {"url": "https://a.example/p"}, "ok": False, "result_preview": "Error: fetch failed: timeout"},
        {"name": "fetch_url", "input": {"url": "https://b.example/q"}, "ok": True, "result_preview": "# B"},
        {"name": "fetch_url", "input": {"url": "https://a.example/p"}, "ok": True, "result_preview": "# A retried"},
    ]
    sources = sources_from_trace(trace)
    assert [s["url"] for s in sources] == ["https://a.example/p", "https://b.example/q"]
    assert sources[0] == {"kind": "page", "url": "https://a.example/p", "title": "A retried", "ok": True, "note": None}


def test_pinned_get_stops_a_drip_feeding_server(monkeypatch):
    """httpx's read timeout is per chunk; the wall-clock cap is what ends a
    fetch against a server that trickles a byte at a time."""
    import time as _time

    monkeypatch.setattr(generate_chat, "_resolve_public_addr", lambda host: "93.184.216.34")
    monkeypatch.setattr(generate_chat, "FETCH_TOTAL_SECONDS", 0.05)

    class _Resp:
        status_code = 200
        headers = {"content-type": "text/html"}
        encoding = "utf-8"
        closed = False

        def iter_bytes(self):
            while True:
                _time.sleep(0.01)
                yield b"x"

        def close(self):
            self.closed = True

    class _Client:
        def __init__(self, timeout, follow_redirects):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def build_request(self, method, url, headers=None, extensions=None):
            return ("req", url, headers, extensions)

        def send(self, request, stream=False):
            return _Resp()

    monkeypatch.setattr(generate_chat.httpx, "Client", _Client)
    started = _time.monotonic()
    resp, err = generate_chat._pinned_get("https://drip.example/", timeout=1, stream_cap=10_000)
    assert err is None and resp is not None
    assert _time.monotonic() - started < 2
    assert 1 <= len(resp._content) < 100
    assert resp.closed


def test_in_flight_claims_expire(monkeypatch):
    conv_id = 987654
    generate_chat._release_turn(conv_id)
    assert generate_chat._claim_turn(conv_id)
    assert generate_chat.turn_in_flight(conv_id) is not None
    assert not generate_chat._claim_turn(conv_id)
    # An abandoned claim (older than the turn's maximum lifetime) frees up.
    monkeypatch.setattr(generate_chat, "turn_max_age_seconds", lambda: -1.0)
    assert generate_chat.turn_in_flight(conv_id) is None
    assert generate_chat._claim_turn(conv_id)
    generate_chat._release_turn(conv_id)


def test_turn_error_payload_shape():
    err = GenerateTurnError(
        "nope", code="provider_busy", status=503, recoverable=True,
        partial_answer="so far", sources=[{"kind": "page"}],
    )
    assert err.payload() == {
        "message": "nope",
        "code": "provider_busy",
        "recoverable": True,
        "partial_answer": "so far",
        "sources": [{"kind": "page"}],
        "status": 503,
    }
    assert "status" not in GenerateTurnError("x").payload()


def test_env_seconds_parsing(monkeypatch):
    monkeypatch.setenv("LATENTLAB_GENERATE_TURN_SOFT_SECONDS", "0")
    assert generate_chat.turn_soft_deadline_seconds() is None
    monkeypatch.setenv("LATENTLAB_GENERATE_TURN_SOFT_SECONDS", "junk")
    assert generate_chat.turn_soft_deadline_seconds() == 480.0
    monkeypatch.setenv("LATENTLAB_GENERATE_TURN_TIMEOUT_SECONDS", "0")
    assert generate_chat.turn_hard_timeout_seconds() == 600.0
    monkeypatch.setenv("LATENTLAB_GENERATE_TURN_TIMEOUT_SECONDS", "90")
    assert generate_chat.turn_hard_timeout_seconds() == 90.0


# ─────────────────────────────────────────────────────────────────────
# Discovery tools: fetch_url rendering, page cap, search gating
# ─────────────────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status=200, ctype="text/html; charset=utf-8", body=b"", location=None):
        self.status_code = status
        self.headers = {"content-type": ctype}
        if location:
            self.headers["location"] = location
        self.content = body
        self.encoding = "utf-8"


HTML = b"""<html><head><title>USPTO Developer Hub</title></head><body>
<nav><a href="#top">top</a><a href="mailto:x@y">mail</a></nav>
<p>Bulk data products.</p>
<a href="/api-catalog">API catalog</a>
<a href="https://patentsview.org/apis">PatentsView</a>
<a href="/api-catalog">API catalog again</a>
<a href="/bulk/2026?x=1#frag">2026 bulk</a>
<script>ignored()</script></body></html>"""


@pytest.fixture()
def fake_web(monkeypatch):
    """Route fetch_url through canned responses: no DNS, no network."""
    pages = {}
    robots_calls = []

    def _pinned_get(url, timeout, stream_cap=None):
        return pages[url], None

    def _robots(url):
        robots_calls.append(url)
        return "blocked" not in url

    monkeypatch.setattr(generate_chat, "_guard_url", lambda url: None)
    monkeypatch.setattr(generate_chat, "_robots_allows", _robots)
    monkeypatch.setattr(generate_chat, "_pinned_get", _pinned_get)
    return pages, robots_calls


def test_fetch_url_appends_navigable_links_same_site_first(fake_web):
    pytest.importorskip("bs4")  # html extraction needs beautifulsoup4
    pages, _ = fake_web
    pages["https://developer.uspto.gov/"] = _Resp(body=HTML)
    out = generate_chat.fetch_url_text("https://developer.uspto.gov/")

    assert out.startswith("# USPTO Developer Hub\nhttps://developer.uspto.gov/\n\n")
    assert "Bulk data products." in out and "ignored()" not in out
    links_part = out.split("Links (", 1)[1]
    assert links_part.startswith("3):")
    lines = [l for l in links_part.splitlines() if l.startswith("- ")]
    assert lines == [
        "- API catalog — https://developer.uspto.gov/api-catalog",
        "- 2026 bulk — https://developer.uspto.gov/bulk/2026?x=1",
        "- PatentsView — https://patentsview.org/apis",
    ]


def test_fetch_url_reads_json_and_names_pdfs(fake_web):
    pytest.importorskip("bs4")  # html extraction needs beautifulsoup4
    pages, _ = fake_web
    pages["https://api.example/v1"] = _Resp(
        ctype="application/json", body=b'{"total": 12, "items": [{"id": 1}]}'
    )
    out = generate_chat.fetch_url_text("https://api.example/v1")
    # The collection preview leads: what the worker's web_fetch would take
    # from this exact response (here: a record list with no text field).
    assert out.startswith("Collection preview: web_fetch found 1 record(s) at items")
    assert "JSON response from https://api.example/v1\n\n{" in out
    assert '"total": 12' in out

    pages["https://x.example/doc.pdf"] = _Resp(ctype="application/pdf", body=b"%PDF")
    out = generate_chat.fetch_url_text("https://x.example/doc.pdf")
    assert out.startswith("Error:") and "PDF" in out

    pages["https://x.example/blob"] = _Resp(ctype="application/octet-stream", body=b"..")
    assert generate_chat.fetch_url_text("https://x.example/blob").startswith("Error: unsupported content-type")


def test_fetch_url_previews_what_web_fetch_would_collect(fake_web):
    pytest.importorskip("bs4")
    pages, _ = fake_web
    pages["https://api.example/bills"] = _Resp(
        ctype="application/json",
        body=b'{"results": [{"id": 1, "title": "HB 1", "abstract": "An act"}], "next": "/bills?page=2"}',
    )
    out = generate_chat.fetch_url_text("https://api.example/bills")
    assert out.startswith(
        "Collection preview: web_fetch would collect 1 record(s) from this JSON "
        "response (records_path: results; fields: id, title, abstract)."
    )
    assert "set params.max_pages" in out
    assert "\n\nJSON response from https://api.example/bills\n\n{" in out

    pages["https://x.example/rows.csv"] = _Resp(ctype="text/csv", body=b"id,text\n1,hello\n")
    out = generate_chat.fetch_url_text("https://x.example/rows.csv")
    assert out.startswith("Collection preview: web_fetch would collect 1 record(s) from this CSV response")
    assert "CSV response from https://x.example/rows.csv\n\nid,text" in out

    pages["https://x.example/feed"] = _Resp(
        ctype="application/rss+xml",
        body=b"<rss><channel><item><title>A</title><description>a</description></item></channel></rss>",
    )
    out = generate_chat.fetch_url_text("https://x.example/feed")
    assert out.startswith("Collection preview: web_fetch would collect 1 record(s) from this XML/feed response (records_path: item")


def test_propose_plan_notes_web_fetch_urls_never_read():
    plan = {
        "sources": [
            {"collector": "web_fetch", "params": {"urls": ["https://a/1", " https://a/2 ", "https://a/1"]}},
            {"collector": "open_data", "params": {"source": "arxiv", "query": "x"}},
        ]
    }
    assert generate_chat.unverified_fetch_urls(plan, {"https://a/1"}) == ["https://a/2"]
    assert generate_chat.unverified_fetch_urls(plan, {"https://a/1", "https://a/2"}) == []
    note = generate_chat.unverified_urls_note(["https://a/2"])
    assert note.startswith("\nNote: 1 web_fetch URL(s) in this plan were never read with fetch_url")
    assert "https://a/2" in note
    assert generate_chat.unverified_urls_note([]) == ""
    many = generate_chat.unverified_urls_note([f"https://a/{i}" for i in range(7)])
    assert "https://a/4, …" in many and "https://a/5" not in many


def test_verified_page_urls_merges_this_turn_with_stored_sources():
    class _Msg:
        def __init__(self, role, content):
            self.role, self.content = role, content

    class _S:
        pass

    rows = [
        _Msg("user", {"text": "hi"}),
        _Msg("assistant", {"text": "…", "sources": [
            {"kind": "page", "url": "https://old/ok", "ok": True},
            {"kind": "page", "url": "https://old/bad", "ok": False},
            {"kind": "search", "url": None, "ok": True},
        ]}),
    ]
    import unittest.mock as um

    with um.patch.object(generate_chat, "get_messages", lambda session, cid: rows):
        verified = generate_chat.verified_page_urls(_S(), 1, ["https://now/1 "])
    assert verified == {"https://now/1", "https://old/ok"}


def test_fetch_url_checks_robots_on_every_redirect_hop(fake_web):
    pages, robots_calls = fake_web
    pages["https://a.example/"] = _Resp(status=302, location="https://blocked.example/x")
    out = generate_chat.fetch_url_text("https://a.example/")
    assert out == (
        "Error: robots.txt disallows fetching https://blocked.example/x. "
        "Choose another source or a licensed provider."
    )
    assert robots_calls == ["https://a.example/", "https://blocked.example/x"]


def test_fetch_url_fits_links_inside_the_read_budget(fake_web, monkeypatch):
    pytest.importorskip("bs4")  # html extraction needs beautifulsoup4
    pages, _ = fake_web
    monkeypatch.setattr(generate_chat, "MAX_READ_CHARS", 2600)
    body = b"<html><title>T</title><body>" + b"x" * 5000 + b'<a href="/p1">p1</a></body></html>'
    pages["https://big.example/"] = _Resp(body=body)
    out = generate_chat.fetch_url_text("https://big.example/")
    assert "… [truncated]" in out
    assert out.rstrip().endswith("- p1 — https://big.example/p1")
    assert len(out) <= 2600 + len("\n… [truncated]")


def _tools(monkeypatch):
    import types

    conv = types.SimpleNamespace(id=1)
    return generate_chat.build_generate_tools(conv, session=None, user=None)


def test_fetch_url_page_cap_and_memo(monkeypatch):
    monkeypatch.setattr(generate_chat, "max_pages_per_turn", lambda: 2)
    monkeypatch.setattr(generate_chat, "fetch_url_text", lambda url: f"# page\n{url}\n\nbody")
    _specs, dispatch, state = _tools(monkeypatch)

    first = dispatch(ToolCall("1", "fetch_url", {"url": "https://a.example/1"}))
    second = dispatch(ToolCall("2", "fetch_url", {"url": "https://a.example/2"}))
    third = dispatch(ToolCall("3", "fetch_url", {"url": "https://a.example/3"}))
    again = dispatch(ToolCall("4", "fetch_url", {"url": "https://a.example/1"}))

    assert not first.is_error and not second.is_error
    assert third.content.startswith("Error: page limit for this turn reached (2 pages)")
    assert "ask the user which source" in third.content
    # A page already read is served from memory and does not count.
    assert again.content == first.content
    assert [t["ok"] for t in state["trace"]] == [True, True, False, True]


def test_web_search_tool_only_advertised_with_a_key(monkeypatch):
    monkeypatch.delenv("LATENTLAB_SEARCH_API_KEY", raising=False)
    specs, _, _ = _tools(monkeypatch)
    assert "web_search" not in {s.name for s in specs}
    assert {"fetch_url", "query_open_dataset", "propose_plan", "list_collectors"} <= {s.name for s in specs}

    monkeypatch.setenv("LATENTLAB_SEARCH_API_KEY", "k")
    specs, _, _ = _tools(monkeypatch)
    assert "web_search" in {s.name for s in specs}


def test_list_collectors_flags_unavailable_collectors(monkeypatch):
    monkeypatch.setattr(generate_chat, "_credentials_on_file_probe", None, raising=False)
    _specs, dispatch, _state = _tools(monkeypatch)
    # list_collectors queries credentials through the session; give it a
    # session-less path by stubbing the query.
    monkeypatch.setattr(generate_chat, "deployment_caps", lambda: {"max_items": 1, "max_bytes": 2, "max_cost_usd": 3.0})

    class _Q:
        def filter(self, *a, **k):
            return self

        def all(self):
            return []

    class _S:
        def query(self, *a, **k):
            return _Q()

    _specs, dispatch, _state = generate_chat.build_generate_tools(
        __import__("types").SimpleNamespace(id=1), session=_S(), user=None
    )
    out = dispatch(ToolCall("1", "list_collectors", {})).content
    assert "data_provider" in out and "NOT AVAILABLE on this deployment yet" in out


# ─────────────────────────────────────────────────────────────────────
# Fake provider (scripted, streaming)
# ─────────────────────────────────────────────────────────────────────

class FakeProvider:
    provider_name = "fake"

    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def supports_tool_use(self):
        return True

    def chat_with_tools(self, model, messages, tools, system=None, **kwargs):
        self.requests.append({"tools": list(tools), "system": system, "kwargs": kwargs})
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def chat_with_tools_streaming(self, model, messages, tools, on_text_delta, system=None, **kwargs):
        resp = self.chat_with_tools(model, messages, tools, system=system, **kwargs)
        if resp.text:
            on_text_delta(resp.text)
        return resp

    def tool_result_message(self, results):
        return {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": r.tool_call_id, "content": r.content}
                for r in results
            ],
        }


def _tool_turn(name, inp, text=None, call_id="c1"):
    return ToolCallResponse(
        text=text,
        tool_calls=[ToolCall(id=call_id, name=name, input=inp)],
        stop_reason="tool_use",
        usage={"input_tokens": 10, "output_tokens": 1},
        raw_assistant_message={"role": "assistant", "content": [{"type": "tool_use", "id": call_id, "name": name, "input": inp}]},
    )


def _answer(text):
    return ToolCallResponse(
        text=text,
        tool_calls=[],
        stop_reason="end_turn",
        usage={"input_tokens": 10, "output_tokens": 1},
        raw_assistant_message={"role": "assistant", "content": [{"type": "text", "text": text}]},
    )


class Rejected(Exception):
    status_code = 400


# ─────────────────────────────────────────────────────────────────────
# Postgres-backed: persisted turns + the SSE stream
# ─────────────────────────────────────────────────────────────────────

_SESSION_FACTORY = {}


@needs_pg
class TestTurnPersistence:
    @pytest.fixture()
    def session(self):
        import sqlalchemy as sa
        from sqlalchemy.orm import sessionmaker

        from shared.database.v2.models import V2Base

        engine = sa.create_engine(TEST_DB_URL)
        needed = [
            V2Base.metadata.tables[n]
            for n in ("job", "generation_conversation", "generation_message", "generation_credential")
        ]
        V2Base.metadata.create_all(engine, tables=needed, checkfirst=True)
        Session = sessionmaker(bind=engine)
        _SESSION_FACTORY["make"] = Session
        s = Session()
        yield s
        s.rollback()
        s.execute(sa.text("DELETE FROM generation_message"))
        s.execute(sa.text("DELETE FROM generation_credential"))
        s.execute(sa.text("DELETE FROM generation_conversation"))
        s.commit()
        s.close()
        engine.dispose()

    @pytest.fixture()
    def wire(self, monkeypatch):
        """Install a scripted provider and a canned fetch_url page."""

        def _install(script):
            provider = FakeProvider(script)
            monkeypatch.setattr(generate_chat, "get_chat_client", lambda: provider)
            monkeypatch.setattr(generate_chat, "get_chat_model", lambda: "fake-model")
            monkeypatch.setattr(
                generate_chat,
                "fetch_url_text",
                lambda url: f"# USPTO Developer Hub\n{url}\n\nAPI catalog body",
            )
            return provider

        return _install

    def test_turn_persists_answer_sources_and_stop(self, session, wire):
        from shared.generate import chat_history_for_agent, create_conversation, get_messages

        wire([
            _tool_turn("fetch_url", {"url": "https://developer.uspto.gov/"}, text="Reading the USPTO developer hub."),
            _answer("USPTO offers bulk data; here is what is collectable."),
        ])
        conv = create_conversation(session, "42")
        events = []
        out = generate_chat.run_generate_turn(
            conv, "all USPTO patent abstracts filed within 2026", session, None,
            on_event=lambda n, p: events.append((n, p)),
        )

        # The narration the user watched stream stays in front of the answer.
        assert out["answer"] == (
            "Reading the USPTO developer hub.\n\n"
            "USPTO offers bulk data; here is what is collectable."
        )
        assert out["stop"] == "answered" and out["truncated"] is False
        assert out["sources"] == [
            {"kind": "page", "url": "https://developer.uspto.gov/", "title": "USPTO Developer Hub", "ok": True, "note": None}
        ]
        # tool_start / tool_end carry the URL the user should see.
        starts = [p for n, p in events if n == "tool_start"]
        assert starts and starts[0]["preview"] == "https://developer.uspto.gov/"
        ends = [p for n, p in events if n == "tool_end"]
        assert ends and ends[0]["ok"] is True and ends[0]["preview"] == "https://developer.uspto.gov/"

        rows = get_messages(session, conv.id)
        assert [r.role for r in rows] == ["user", "assistant"]
        stored = rows[1].content
        assert stored["sources"] == out["sources"]
        assert stored["stop"] == "answered"
        assert stored["tool_trace"][0]["name"] == "fetch_url"
        assert chat_history_for_agent(session, conv.id) == [
            {"query": "all USPTO patent abstracts filed within 2026", "answer": out["answer"]}
        ]

    def test_failed_turn_is_persisted_with_partial_text_and_error(self, session, wire):
        from shared.generate import chat_history_for_agent, create_conversation, get_messages

        wire([
            _tool_turn("fetch_url", {"url": "https://developer.uspto.gov/"}, text="I will read the API docs."),
            Rejected("Requests which include tool_use blocks must define tools"),
        ])
        conv = create_conversation(session, "42")
        with pytest.raises(GenerateTurnError) as exc:
            generate_chat.run_generate_turn(conv, "USPTO abstracts", session, None, on_event=lambda n, p: None)

        err = exc.value
        assert err.code == "provider_rejected" and err.recoverable is True
        assert err.partial_answer == "I will read the API docs."
        assert err.sources[0]["url"] == "https://developer.uspto.gov/"
        assert "must define tools" in str(err)

        rows = get_messages(session, conv.id)
        assert [r.role for r in rows] == ["user", "assistant"]
        stored = rows[1].content
        assert stored["text"] == "I will read the API docs."
        assert stored["error"]["code"] == "provider_rejected"
        assert stored["sources"] == err.sources
        # The partial text is what the next turn replays.
        assert chat_history_for_agent(session, conv.id) == [
            {"query": "USPTO abstracts", "answer": "I will read the API docs."}
        ]

    def test_failed_turn_with_no_text_replays_as_interrupted_note(self, session, wire):
        from shared.generate import chat_history_for_agent, create_conversation

        class Busy(Exception):
            status_code = 529

        conv = create_conversation(session, "42")
        # Retries are exhausted instantly in tests. Patch the loop's own
        # globals (the module object generate_chat is bound to), not a
        # fresh import of shared.ai_client.agent — this file restores
        # sys.modules after import, so a run-time import may be a copy.
        loop_globals = generate_chat.run_agent_loop.__globals__
        saved = loop_globals["_RETRY_DELAYS"]
        loop_globals["_RETRY_DELAYS"] = (0.0,)
        try:
            wire([Busy("overloaded"), Busy("overloaded")])
            with pytest.raises(GenerateTurnError) as exc:
                generate_chat.run_generate_turn(conv, "hi", session, None, on_event=lambda n, p: None)
        finally:
            loop_globals["_RETRY_DELAYS"] = saved
        assert exc.value.code == "provider_busy"
        history = chat_history_for_agent(session, conv.id)
        assert len(history) == 1
        assert history[0]["query"] == "hi"
        # Only the stable code is replayed into model context, never the
        # user-facing message (which may quote provider text).
        assert history[0]["answer"] == "[Reply interrupted: provider_busy]"

    def test_empty_wrapup_answer_gets_a_fallback(self, session, wire, monkeypatch):
        from shared.generate import create_conversation, get_messages

        monkeypatch.setattr(generate_chat, "MAX_ITERATIONS", 1)
        wire([
            _tool_turn("fetch_url", {"url": "https://developer.uspto.gov/"}),
            _answer("   \n"),  # the wrap-up call says nothing
        ])
        conv = create_conversation(session, "42")
        out = generate_chat.run_generate_turn(conv, "USPTO", session, None, on_event=lambda n, p: None)

        assert out["stop"] == "max_iterations" and out["truncated"] is True
        assert out["answer"].startswith("I used up this turn's tool calls")
        assert "sources I consulted are listed below" in out["answer"]
        assert get_messages(session, conv.id)[1].content["text"] == out["answer"]

    def test_narration_before_tool_calls_is_kept_in_the_answer(self, session, wire):
        from shared.generate import create_conversation, get_messages

        wire([
            _tool_turn("fetch_url", {"url": "https://developer.uspto.gov/"}, text="I'll check the USPTO developer hub first."),
            _answer("Applications filed in 2026 are mostly unpublished; here is what is collectable."),
        ])
        conv = create_conversation(session, "42")
        out = generate_chat.run_generate_turn(conv, "USPTO 2026", session, None, on_event=lambda n, p: None)

        assert out["answer"] == (
            "I'll check the USPTO developer hub first.\n\n"
            "Applications filed in 2026 are mostly unpublished; here is what is collectable."
        )
        assert get_messages(session, conv.id)[1].content["text"] == out["answer"]

    def test_system_prompt_says_when_search_is_unconfigured(self, session, wire, monkeypatch):
        from shared.generate import create_conversation

        monkeypatch.delenv("LATENTLAB_SEARCH_API_KEY", raising=False)
        provider = wire([_answer("ok")])
        conv = create_conversation(session, "42")
        generate_chat.run_generate_turn(conv, "hi", session, None, on_event=lambda n, p: None)
        req = provider.requests[0]
        assert "Web search is NOT configured" in req["system"]
        assert "web_search" not in {t.name for t in req["tools"]}
        assert "check the brief for blockers" in req["system"]

        monkeypatch.setenv("LATENTLAB_SEARCH_API_KEY", "k")
        provider = wire([_answer("ok")])
        generate_chat.run_generate_turn(conv, "again", session, None, on_event=lambda n, p: None)
        req = provider.requests[0]
        assert "Web search is NOT configured" not in req["system"]
        assert "web_search" in {t.name for t in req["tools"]}

    def test_propose_plan_merges_consulted_pages_into_provenance(self, session, wire):
        from shared.generate import create_conversation

        wire([])
        conv = create_conversation(session, "42")
        _specs, dispatch, _state = generate_chat.build_generate_tools(conv, session, None)
        dispatch(ToolCall("1", "fetch_url", {"url": "https://developer.uspto.gov/api-catalog"}))
        dispatch(ToolCall("2", "fetch_url", {"url": "https://developer.uspto.gov/bulk"}))
        result = dispatch(ToolCall("3", "propose_plan", {"plan": {
            "title": "USPTO 2026 publications",
            "sources": [{"collector": "web_fetch", "params": {"urls": ["https://developer.uspto.gov/bulk"]}}],
            "provenance": {"tos_note": "public", "sample_urls": ["https://developer.uspto.gov/bulk", "not a url"]},
        }}))
        assert not result.is_error and result.content.startswith("Plan stored")
        session.refresh(conv)
        prov = conv.plan["provenance"]
        assert prov["consulted_urls"] == [
            "https://developer.uspto.gov/api-catalog",
            "https://developer.uspto.gov/bulk",
        ]
        # The model's own list comes first; consulted pages fill in; junk is dropped.
        assert prov["sample_urls"] == [
            "https://developer.uspto.gov/bulk",
            "https://developer.uspto.gov/api-catalog",
        ]
        assert prov["tos_note"] == "public"

    def test_first_brief_titles_the_conversation_until_a_plan_names_it(self, session, wire):
        from shared.generate import create_conversation

        wire([_answer("ok")])
        conv = create_conversation(session, "42")
        long_brief = "all USPTO patent abstracts filed within 2026, with assignee and CPC class"
        generate_chat.run_generate_turn(conv, long_brief, session, None, on_event=lambda n, p: None)
        session.refresh(conv)
        assert conv.title == long_brief[:59] + "…"
        assert len(conv.title) == 60

        # The plan title replaces the automatic one…
        _specs, dispatch, _state = generate_chat.build_generate_tools(conv, session, None)
        dispatch(ToolCall("1", "propose_plan", {"plan": {
            "title": "USPTO 2026 publications",
            "sources": [{"collector": "open_data", "params": {"source": "arxiv", "query": "patents"}}],
        }}))
        session.refresh(conv)
        assert conv.title == "USPTO 2026 publications"

        # …but a title the user chose is left alone.
        conv.title = "My own title"
        session.commit()
        dispatch(ToolCall("2", "propose_plan", {"plan": {
            "title": "Another plan",
            "sources": [{"collector": "open_data", "params": {"source": "arxiv", "query": "x"}}],
        }}))
        session.refresh(conv)
        assert conv.title == "My own title"

    def test_turn_in_flight_db_sees_an_unpaired_recent_user_row(self, session):
        import datetime

        from shared.database.v2.models import GenerationMessage
        from shared.generate import append_message, create_conversation
        from shared.generate.service import turn_in_flight_db

        conv = create_conversation(session, "42")
        assert turn_in_flight_db(session, conv.id, 600) is False
        append_message(session, conv.id, "user", {"text": "hi"})
        assert turn_in_flight_db(session, conv.id, 600) is True
        append_message(session, conv.id, "assistant", {"text": "hello"})
        assert turn_in_flight_db(session, conv.id, 600) is False
        # A user row older than the turn's maximum lifetime is abandoned.
        row = append_message(session, conv.id, "user", {"text": "again"})
        row.created_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
        session.commit()
        assert turn_in_flight_db(session, conv.id, 600) is False
        assert turn_in_flight_db(session, conv.id, 7200) is True
        assert session.query(GenerationMessage).filter_by(conversation_id=conv.id).count() == 3

    def test_root_failure_skips_cascade_victims(self, session):
        import datetime

        from shared.database.v2.models import Job
        from shared.jobs.status import dataset_job_summary, root_failure

        now = datetime.datetime.now(datetime.timezone.utc)
        session.add_all([
            Job(kind="generate_collect", dataset_id=777, state="failed",
                error="no items collected — web_fetch: 0 items", finished_at=now,
                payload={}, key="k1"),
            Job(kind="parse", dataset_id=777, state="failed",
                error="upstream job(s) failed: [1]", finished_at=now + datetime.timedelta(seconds=1),
                payload={}, key="k2"),
            Job(kind="embed", dataset_id=777, state="failed",
                error="upstream job(s) failed: [2]", finished_at=now + datetime.timedelta(seconds=2),
                payload={}, key="k3"),
        ])
        session.commit()
        try:
            newest = dataset_job_summary(session, 777)["recent_failures"][0]
            assert newest["kind"] == "embed"  # newest-first hides the cause…
            root = root_failure(session, 777)
            assert root["kind"] == "generate_collect"  # …root_failure finds it
            assert root["error"].startswith("no items collected")
            assert root_failure(session, 778) == {}
        finally:
            session.query(Job).filter(Job.dataset_id == 777).delete()
            session.commit()

    def test_soft_deadline_forces_a_wrapup(self, session, wire, monkeypatch):
        from shared.generate import create_conversation

        monkeypatch.setattr(generate_chat, "turn_soft_deadline_seconds", lambda: 1e-9)
        provider = wire([_answer("Wrapping up on deadline.")])
        conv = create_conversation(session, "42")
        out = generate_chat.run_generate_turn(conv, "USPTO", session, None, on_event=lambda n, p: None)

        assert out["stop"] == "deadline" and out["truncated"] is True
        assert out["answer"] == "Wrapping up on deadline."
        assert provider.requests[-1]["kwargs"].get("tool_choice") == {"type": "none"}


def _frames(gen):
    return list(gen)


def _events(frames):
    out = []
    for f in frames:
        if f.startswith("event: "):
            name, data = f.split("\n", 1)
            out.append((name[7:], json.loads(data[6:].strip())))
    return out


@needs_pg
class TestStream:
    @pytest.fixture()
    def db(self, monkeypatch):
        import sqlalchemy as sa
        from sqlalchemy.orm import sessionmaker

        import shared.database as shared_db
        from shared.database.v2.models import V2Base

        engine = sa.create_engine(TEST_DB_URL)
        needed = [
            V2Base.metadata.tables[n]
            for n in ("job", "generation_conversation", "generation_message", "generation_credential")
        ]
        V2Base.metadata.create_all(engine, tables=needed, checkfirst=True)
        Session = sessionmaker(bind=engine)

        def fake_get_database():
            yield Session()

        # The stream opens its own session through shared.database.get_database.
        monkeypatch.setattr(shared_db, "get_database", fake_get_database)
        s = Session()
        yield s
        s.rollback()
        s.execute(sa.text("DELETE FROM generation_message"))
        s.execute(sa.text("DELETE FROM generation_conversation"))
        s.commit()
        s.close()
        engine.dispose()

    def test_keepalives_then_done(self, db, monkeypatch):
        from shared.generate import create_conversation

        conv = create_conversation(db, "42")
        monkeypatch.setattr(generate_chat, "KEEPALIVE_SECONDS", 0.05)

        def fake_turn(conversation, message, session, user, on_event=None):
            assert conversation.id == conv.id and message == "hi"
            on_event("tool_start", {"name": "fetch_url", "preview": "https://a.example"})
            time.sleep(0.25)
            on_event("text_delta", {"chunk": "hello"})
            return {"answer": "hello", "conversation_status": "scoping", "sources": []}

        monkeypatch.setattr(generate_chat, "run_generate_turn", fake_turn)
        frames = _frames(generate_chat.stream_generate_turn(conv.id, "hi", None))

        assert frames.count(": keepalive\n\n") >= 2
        events = _events(frames)
        assert events[0][0] == "tool_start" and events[0][1]["preview"] == "https://a.example"
        assert events[-1][0] == "done" and events[-1][1]["answer"] == "hello"

    def test_hard_timeout_closes_with_structured_error(self, db, monkeypatch):
        from shared.generate import create_conversation

        conv = create_conversation(db, "42")
        monkeypatch.setattr(generate_chat, "KEEPALIVE_SECONDS", 0.02)
        monkeypatch.setattr(generate_chat, "turn_hard_timeout_seconds", lambda: 0.1)

        def slow_turn(conversation, message, session, user, on_event=None):
            time.sleep(0.5)
            return {"answer": "late"}

        monkeypatch.setattr(generate_chat, "run_generate_turn", slow_turn)
        events = _events(_frames(generate_chat.stream_generate_turn(conv.id, "hi", None)))

        assert [n for n, _ in events] == ["error"]
        payload = events[0][1]
        assert payload["code"] == "timeout" and payload["recoverable"] is True
        assert "still running in the background" in payload["message"]

    def test_turn_error_becomes_structured_error_frame(self, db, monkeypatch):
        from shared.generate import create_conversation

        conv = create_conversation(db, "42")

        def failing_turn(conversation, message, session, user, on_event=None):
            on_event("text_delta", {"chunk": "partial"})
            raise GenerateTurnError(
                "The AI provider is busy.", code="provider_busy", status=503,
                recoverable=True, partial_answer="partial",
                sources=[{"kind": "page", "url": "https://a.example", "title": None, "ok": True, "note": None}],
            )

        monkeypatch.setattr(generate_chat, "run_generate_turn", failing_turn)
        events = _events(_frames(generate_chat.stream_generate_turn(conv.id, "hi", None)))

        assert [n for n, _ in events] == ["text_delta", "error"]
        err = events[1][1]
        assert err["code"] == "provider_busy" and err["status"] == 503
        assert err["partial_answer"] == "partial"
        assert err["sources"][0]["url"] == "https://a.example"

    def test_unexpected_crash_is_reported_not_swallowed(self, db, monkeypatch):
        from shared.generate import create_conversation

        conv = create_conversation(db, "42")

        def crashing_turn(*a, **k):
            raise RuntimeError("kaboom")

        monkeypatch.setattr(generate_chat, "run_generate_turn", crashing_turn)
        events = _events(_frames(generate_chat.stream_generate_turn(conv.id, "hi", None)))
        assert events[-1][0] == "error"
        msg = events[-1][1]["message"]
        # The class is named; the raw text stays in the server log only.
        assert events[-1][1]["code"] == "agent_error"
        assert "RuntimeError" in msg and "kaboom" not in msg

    def test_missing_conversation_is_not_found(self, db, monkeypatch):
        monkeypatch.setattr(generate_chat, "run_generate_turn", lambda *a, **k: pytest.fail("must not run"))
        events = _events(_frames(generate_chat.stream_generate_turn(987654321, "hi", None)))
        assert events == [("error", {
            "message": "This conversation no longer exists. Start a new one.",
            "code": "not_found",
            "recoverable": False,
            "partial_answer": "",
            "sources": [],
            "status": 404,
        })]
