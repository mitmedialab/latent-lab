"""Unit tests for the chat agent's read-only system-wide access rules.

docs/spec-agentic-system-access-v2.md gives the in-chat agent read-only
tools that reach past the current dataset (dataset catalog, engine-aware
processing status, cross-dataset retrieval, panel/navigation directives —
NO mutation tools, per ADR-065). The access rules are pure helpers in
app_server/agentic_qa.py so they are testable without a DB:

  - `_can_view` mirrors the homescreen visibility filter
    (public OR owner OR ownerless legacy row for admins);
  - `_dataset_summary` / `_safe_settings` are the sanitization layer that
    keeps secrets (api_key, auth_secret_ciphertext, webhook_secret, …)
    away from the model.

Also covers tool gating (the chat-only kiosk mode must NOT gain any system
tool), the per-engine routing of get_processing_status / search_other_dataset
/ read_other_document (v2 legs exercised against a stubbed serving_v2 — the
real pgvector paths live in tests/test_v2_system_access.py), and the
invariant that foreign-dataset results never enter `cited`.

Heavy deps (sklearn, shared.*) are stubbed so these run in the lightweight
test environment. This file sorts AFTER test_agentic_ui_actions.py /
test_convergence_tool.py, so its stubs are installed defensively (hasattr
guards) — whichever stub file is collected first wins, and all of them
install the same attribute-preserving ToolSpec/ToolCall/ToolResult classes.
"""
from __future__ import annotations

import json
import sys
import types
import os

import pytest

# agentic_qa imports numpy + sqlalchemy at module scope (unstubbed, matching
# the other agentic test files) — skip rather than error where they're absent.
pytest.importorskip("numpy")
pytest.importorskip("sqlalchemy")

# --- Lightweight stubs for agentic_qa's heavy imports -----------------------

def _stub(name: str, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


def _mkmod(name: str, **attrs):
    """A module object NOT installed into sys.modules — for
    monkeypatch.setitem, whose teardown must restore the pre-test entry."""
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    return m

if "sklearn" not in sys.modules:
    _stub("sklearn")
    _stub("sklearn.metrics")
    _stub("sklearn.metrics.pairwise", cosine_similarity=lambda a, b: [[1.0]])

for _mod in (
    "shared", "shared.ai_client", "shared.ai_client.agent",
    "shared.ai_client.tools", "shared.database", "shared.database.object_table",
    "shared.utils", "shared.utils.logging",
):
    if _mod not in sys.modules:
        sys.modules[_mod] = types.ModuleType(_mod)

if not hasattr(sys.modules["shared.ai_client"], "get_chat_client"):
    sys.modules["shared.ai_client"].get_chat_client = lambda: None
    sys.modules["shared.ai_client"].get_chat_model = lambda: "stub"
    sys.modules["shared.ai_client"].get_embedding_response = lambda **kw: []
    sys.modules["shared.ai_client"].get_embedding_model = lambda: "stub"


class _Flex:
    def __init__(self, *a, **kw):
        pass


# Attribute-preserving tool types (the gating tests below read spec.name and
# result.content / result.is_error, which the _Flex stand-in would discard).
class _ToolSpec:
    def __init__(self, name=None, description=None, input_schema=None):
        self.name = name
        self.description = description
        self.input_schema = input_schema


class _ToolCall:
    def __init__(self, id=None, name=None, input=None):
        self.id = id
        self.name = name
        self.input = input


class _ToolResult:
    def __init__(self, tool_call_id=None, content=None, is_error=False):
        self.tool_call_id = tool_call_id
        self.content = content
        self.is_error = is_error


for _name, _val in (
    ("AgentResult", _Flex),
    ("run_agent_loop", lambda *a, **kw: None),
):
    if not hasattr(sys.modules["shared.ai_client.agent"], _name):
        setattr(sys.modules["shared.ai_client.agent"], _name, _val)
for _name, _val in (
    ("ToolCall", _ToolCall),
    ("ToolResult", _ToolResult),
    ("ToolSpec", _ToolSpec),
):
    if not hasattr(sys.modules["shared.ai_client.tools"], _name):
        setattr(sys.modules["shared.ai_client.tools"], _name, _val)
if not hasattr(sys.modules["shared.database"], "ClusterLabel"):
    sys.modules["shared.database"].ClusterLabel = _Flex
    sys.modules["shared.database"].Object = _Flex
# Guarded separately: an older stub file may have installed ClusterLabel /
# Object without Dataset (agentic_qa imports all three).
if not hasattr(sys.modules["shared.database"], "Dataset"):
    sys.modules["shared.database"].Dataset = _Flex
if not hasattr(sys.modules["shared.database.object_table"], "ObjectTable"):
    sys.modules["shared.database.object_table"].ObjectTable = _Flex
if not hasattr(sys.modules["shared.utils.logging"], "get_logger"):
    sys.modules["shared.utils.logging"].get_logger = (
        lambda: __import__("logging").getLogger()
    )

# ---------------------------------------------------------------------------

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))

import agentic_qa  # noqa: E402  (execution tests monkeypatch its module globals)
from agentic_qa import (  # noqa: E402
    _CHAT_ONLY_TOOL_NAMES,
    _OPENABLE_PANELS,
    _TOOL_SPECS,
    MAX_READ_CHARS,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_CHAT_ONLY,
    _can_view,
    _dataset_summary,
    _is_owner,
    _safe_settings,
    build_qa_tools,
)
from unittest import mock  # noqa: E402


class _Row:
    """Plain attribute bag standing in for a Dataset / User ORM row."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def _dataset(**overrides):
    base = dict(
        id=7,
        name="Papers",
        slug="papers",
        description="d",
        status="complete",
        public=False,
        data_type="folder",
        source_type=None,
        source_url=None,
        created_at=None,
        owner_id="3",
        owner_email="owner@example.com",
        email=None,
        api_key="SECRET-API-KEY",
        password="SECRET-PW",
        auth_secret_ciphertext="enc::SECRET",
        webhook_secret="SECRET-HOOK",
        settings=None,
    )
    base.update(overrides)
    return _Row(**base)


_OWNER = _Row(id=3, email="owner@example.com")
_OTHER = _Row(id=9, email="other@example.com")


# --- _is_owner ---------------------------------------------------------------

def test_is_owner_coerces_int_id_to_string_column():
    # Dataset.owner_id is a string column holding str(User.id).
    assert _is_owner(_dataset(owner_id="3"), _OWNER)


def test_is_owner_rejects_other_user_and_anonymous():
    assert not _is_owner(_dataset(owner_id="3"), _OTHER)
    assert not _is_owner(_dataset(owner_id="3"), None)


# --- _can_view (the homescreen visibility rule) -------------------------------

def test_public_dataset_visible_to_anyone_even_anonymous():
    assert _can_view(_dataset(public=True), None)
    assert _can_view(_dataset(public=True), _OTHER)


def test_private_dataset_visible_to_owner_only():
    ds = _dataset(public=False)
    assert _can_view(ds, _OWNER)
    assert not _can_view(ds, _OTHER)
    assert not _can_view(ds, None)


def test_ownerless_legacy_dataset_visible_to_admins_only():
    # The homescreen filter (GET /dataset) shows ownerless legacy rows to
    # admins only; other signed-in users and anonymous sessions do not see them.
    ds = _dataset(public=False, owner_id=None)
    assert _can_view(ds, _Row(id=1, email="admin@example.com", role="admin"))
    assert not _can_view(ds, _OTHER)
    assert not _can_view(ds, None)


def test_missing_dataset_never_visible():
    assert not _can_view(None, _OWNER)


# --- sanitization -------------------------------------------------------------

_SECRET_MARKERS = ("SECRET-API-KEY", "SECRET-PW", "enc::SECRET", "SECRET-HOOK", "owner@example.com")


def test_dataset_summary_never_leaks_secrets_or_owner_email():
    for viewer in (_OWNER, _OTHER, None):
        blob = json.dumps(_dataset_summary(_dataset(public=True), viewer))
        for marker in _SECRET_MARKERS:
            assert marker not in blob, f"{marker!r} leaked to viewer {viewer}"


def test_dataset_summary_source_url_owner_only():
    ds = _dataset(public=True, source_type="git", source_url="https://github.com/x/y.git")
    assert _dataset_summary(ds, _OWNER)["source_url"] == "https://github.com/x/y.git"
    assert "source_url" not in _dataset_summary(ds, _OTHER)
    assert "source_url" not in _dataset_summary(ds, None)


def test_dataset_summary_marks_current_owner_and_engine():
    ds = _dataset()
    row = _dataset_summary(ds, _OWNER, current_dataset_id=7)
    assert row["is_current"] is True
    assert row["is_owner"] is True
    assert row["engine"] == "legacy"
    row = _dataset_summary(ds, _OTHER, current_dataset_id=8)
    assert "is_current" not in row
    assert row["is_owner"] is False
    v2 = _dataset(settings={"engine": "v2"})
    assert _dataset_summary(v2, _OWNER)["engine"] == "v2"


def test_safe_settings_whitelists_keys():
    ds = _dataset(settings={
        "clustering_method": "hdbscan",
        "exclude_extensions": [".png"],
        "some_future_token": "SECRET",
        "auth_material": "SECRET",
    })
    safe = _safe_settings(ds)
    assert safe == {"clustering_method": "hdbscan", "exclude_extensions": [".png"]}


def test_safe_settings_handles_missing_settings():
    assert _safe_settings(_dataset(settings=None)) == {}


# --- tool gating (kiosk modes) --------------------------------------------------

_SYSTEM_TOOL_NAMES = {
    "list_datasets", "get_dataset_info", "get_processing_status",
    "get_system_info", "search_other_dataset", "read_other_document",
    "open_panel", "navigate_to_dataset",
}


def test_full_mode_exposes_system_tools():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=object(), user=_OWNER)
    names = {s.name for s in specs}
    missing = _SYSTEM_TOOL_NAMES - names
    assert not missing, f"system tools missing from full mode: {missing}"


def test_chat_only_mode_gets_no_system_tools():
    # The chat-only kiosk mode is deliberately narrow: document tools
    # only. No system tool may leak into its spec list or its dispatcher.
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=object(), kiosk_mode="chat", user=_OWNER
    )
    names = {s.name for s in specs}
    assert names == set(_CHAT_ONLY_TOOL_NAMES)
    # Independent of _CHAT_ONLY_TOOL_NAMES: no system tool may appear even if
    # that constant were mis-edited (the equality above would still pass).
    assert not (_SYSTEM_TOOL_NAMES & names)
    result = dispatch(_ToolCall(id="t1", name="list_datasets", input={}))
    assert result.is_error
    assert "Unknown tool" in result.content


def test_dispatch_rejects_unknown_tool_in_full_mode_too():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=object(), user=None)
    result = dispatch(_ToolCall(id="t2", name="not_a_tool", input={}))
    assert result.is_error
    assert "Unknown tool" in result.content


def test_prompts_mention_system_tools_in_full_mode_only():
    for name in ("search_other_dataset", "navigate_to_dataset", "open_panel"):
        assert name in SYSTEM_PROMPT
        assert name not in SYSTEM_PROMPT_CHAT_ONLY
    # The non-citability rule for foreign content is stated to the model.
    assert "cited" in SYSTEM_PROMPT


# --- execution tests (fake session; monkeypatched module globals) -------------
#
# build_qa_tools' closures resolve `Dataset`, `Object`, `get_embedding_response`
# and `cosine_similarity` as agentic_qa module globals at CALL time, so we
# patch those globals (rather than the sys.modules stubs, which may have been
# bound to _Flex by whichever stub file was collected first). The fake session
# routes query(Dataset…) to canned dataset rows, two-entity queries (the
# group-by count shape) to canned count tuples, everything else to objects.

class _DatasetEntity:
    """Distinct entity object so the fake session can route Dataset queries.
    Attributes are class-level so `Dataset.id == x` in a filter is a harmless
    expression the fake ignores."""
    id = None
    slug = None


class _ObjectEntity:
    id = None
    dataset_id = None
    sisters = None
    title = None


class _ClusterLabelEntity:
    id = None
    dataset_id = None


class _FakeQuery:
    def __init__(self, rows):
        self._rows = list(rows)

    def filter(self, *a, **k):
        return self  # the fake ignores predicates; tests supply exact rows

    def group_by(self, *a, **k):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        return len(self._rows)


class _FakeSession:
    def __init__(self, datasets=(), objects=(), count_rows=()):
        self._datasets = list(datasets)
        self._objects = list(objects)
        self._count_rows = list(count_rows)
        self.commits = 0

    def query(self, *entities):
        if entities and entities[0] is agentic_qa.Dataset:
            return _FakeQuery(self._datasets)
        if len(entities) == 2:  # query(X.dataset_id, func.count(...)) shape
            return _FakeQuery(self._count_rows)
        return _FakeQuery(self._objects)

    def commit(self):
        self.commits += 1


def _patched_globals(**extra):
    patches = dict(
        Dataset=_DatasetEntity,
        Object=_ObjectEntity,
        ClusterLabel=_ClusterLabelEntity,
        get_embedding_response=lambda **kw: [0.0, 0.0],
        # Patched too so these tests hold whether shared.ai_client is the
        # module-scope stub or the real package (another test module may
        # have imported it first — collection order is alphabetical).
        get_embedding_model=lambda: "stub",
        cosine_similarity=lambda a, b: [[1.0]],
    )
    patches.update(extra)
    return mock.patch.multiple(agentic_qa, **patches)


def _foreign_objects():
    return [
        _Row(id=101, dataset_id=99, sisters=5, title="Foreign", text="alpha", embedding=[0.1, 0.2]),
        _Row(id=102, dataset_id=99, sisters=5, title="Foreign", text="beta", embedding=[0.3, 0.4]),
    ]


def _call(dispatch, name, args):
    return dispatch(_ToolCall(id="t", name=name, input=args))


# --- workstream 1: catalog + introspection ------------------------------------

def test_list_datasets_scopes_to_viewer_and_reports_engine():
    session = _FakeSession(
        datasets=[
            _dataset(id=7, public=False, owner_id="3"),
            _dataset(id=8, name="Mine2", slug="mine2", public=False, owner_id="9",
                     settings={"engine": "v2"}),
            _dataset(id=9, name="Hidden", slug="hidden", public=False, owner_id="55"),
        ],
        count_rows=[(7, 4)],
    )
    with _patched_globals():
        specs, dispatch, cited, ui_actions = build_qa_tools(7, session=session, user=_OTHER)
        result = _call(dispatch, "list_datasets", {})
    assert not result.is_error
    payload = json.loads(result.content)
    ids = {d["id"] for d in payload["datasets"]}
    assert ids == {8}  # _OTHER owns 8; 7 and 9 are others' private datasets
    row = payload["datasets"][0]
    assert row["engine"] == "v2"
    # v2 count import fails in the stub env (no shared.database.v2) —
    # the listing must still succeed, degrading to 0.
    assert row["object_count"] == 0
    for marker in _SECRET_MARKERS:
        assert marker not in result.content


def test_get_dataset_info_hidden_matches_nonexistent():
    # Hidden and nonexistent must be byte-identical (no existence oracle).
    hidden = _FakeSession(datasets=[_dataset(id=42, public=False, owner_id="55")])
    missing = _FakeSession(datasets=[])
    with _patched_globals():
        _, dispatch_h, _, _ = build_qa_tools(7, session=hidden, user=_OTHER)
        _, dispatch_m, _, _ = build_qa_tools(7, session=missing, user=_OTHER)
        got_hidden = _call(dispatch_h, "get_dataset_info", {"dataset_id": 42})
        got_missing = _call(dispatch_m, "get_dataset_info", {"dataset_id": 43})
    assert got_hidden.content == got_missing.content
    assert "no dataset" in got_hidden.content


def test_get_dataset_info_sanitizes_and_gates_live_source():
    ds = _dataset(
        id=42, public=True, owner_id="55", source_type="git",
        source_url="https://github.com/secret/repo.git", source_ref="main",
        last_synced_at=None, sync_interval_seconds=300, sync_paused=False,
        settings={"embedding_model": "m1", "auth_material": "SECRET"},
    )
    with _patched_globals():
        _, dispatch, _, _ = build_qa_tools(
            7, session=_FakeSession(datasets=[ds]), user=_OTHER
        )
        result = _call(dispatch, "get_dataset_info", {"dataset_id": 42})
    assert not result.is_error
    info = json.loads(result.content)
    # Non-owner: no live-source detail, no source_url, whitelisted settings.
    assert "live_source" not in info
    assert "source_url" not in info
    assert info["settings"] == {"embedding_model": "m1"}
    for marker in _SECRET_MARKERS:
        assert marker not in result.content


def test_get_system_info_reports_providers_never_env_secrets(monkeypatch):
    marker = "ENV-SECRET-MARKER-xyz"
    monkeypatch.setenv("OPENAI_API_KEY", marker)
    monkeypatch.setitem(
        sys.modules,
        "shared.ai_client.settings",
        _mkmod(
            "shared.ai_client.settings",
            get_chat_provider=lambda: "anthropic",
            get_embedding_provider=lambda: "openai",
            # The real shared.ai_client.get_chat_model/get_embedding_model
            # defer to these; provide them so the test is independent of
            # whether the stub or the real package is loaded.
            get_chat_model=lambda: "stub",
            get_embedding_model_name=lambda: "stub",
        ),
    )
    # session=None: the dataset-count bonus block must degrade, not raise.
    specs, dispatch, cited, ui_actions = build_qa_tools(7, session=None, user=_OWNER)
    result = _call(dispatch, "get_system_info", {})
    assert not result.is_error
    info = json.loads(result.content)
    assert info["chat"]["provider"] == "anthropic"
    assert info["embedding"]["provider"] == "openai"
    assert info["engines"] == {"legacy": True, "v2": True}
    assert marker not in result.content


# --- workstream 2: engine-aware get_processing_status -------------------------

def test_get_processing_status_legacy_proxy_unreachable_note(monkeypatch):
    def _boom(*a, **kw):
        raise ConnectionError("nope")

    monkeypatch.setitem(sys.modules, "requests", _mkmod("requests", get=_boom))
    session = _FakeSession(datasets=[_dataset(id=7, public=True, status="processing")])
    with _patched_globals():
        _, dispatch, _, _ = build_qa_tools(7, session=session, user=None)
        result = _call(dispatch, "get_processing_status", {})
    assert not result.is_error
    payload = json.loads(result.content)
    assert payload["engine"] == "legacy"
    assert "unreachable" in payload["progress_note"]


def test_get_processing_status_v2_reads_jobs_and_events(monkeypatch):
    # The v2 leg must consult the job table + event feed, never the
    # processing server.
    def _no_proxy(*a, **kw):
        raise AssertionError("v2 status must not call the processing server")

    monkeypatch.setitem(sys.modules, "requests", _mkmod("requests", get=_no_proxy))
    summary = {"counts": {"embed": {"running": 3, "queued": 4}},
               "queued": 4, "running": 3, "failed": 0, "done": 12,
               "recent_failures": []}
    if "shared.jobs" not in sys.modules:  # parent package for the stub leg
        monkeypatch.setitem(sys.modules, "shared.jobs", _mkmod("shared.jobs"))
    monkeypatch.setitem(
        sys.modules, "shared.jobs.status",
        _mkmod("shared.jobs.status", dataset_job_summary=lambda s, d: summary),
    )
    monkeypatch.setitem(
        sys.modules, "shared.events",
        _mkmod(
            "shared.events",
            latest_events=lambda s, d, limit=5: [
                _Row(seq=412, type="chunk_embedded", created_at=None)
            ],
        ),
    )
    ds = _dataset(id=7, public=True, status="processing", settings={"engine": "v2"})
    with _patched_globals():
        _, dispatch, _, _ = build_qa_tools(
            7, session=_FakeSession(datasets=[ds]), user=None
        )
        result = _call(dispatch, "get_processing_status", {})
    assert not result.is_error
    payload = json.loads(result.content)
    assert payload["engine"] == "v2"
    assert payload["jobs"] == summary
    assert payload["recent_events"] == [
        {"seq": 412, "type": "chunk_embedded", "created_at": None}
    ]
    assert "progress" not in payload


# --- workstream 3: cross-dataset retrieval ------------------------------------

def test_search_other_dataset_never_registers_foreign_ids_in_cited():
    session = _FakeSession(
        datasets=[_dataset(id=99, public=True, owner_id="55")],
        objects=_foreign_objects(),
    )
    with _patched_globals():
        specs, dispatch, cited, ui_actions = build_qa_tools(
            7, session=session, user=_OWNER
        )
        result = _call(dispatch, "search_other_dataset",
                       {"dataset_id": 99, "query": "alpha"})
    # Sanity: the success path actually ran (foreign doc surfaced)…
    assert not result.is_error
    assert "Foreign" in result.content
    assert "NOT citable" in result.content
    # …and still nothing from another dataset leaked into the citation
    # whitelist that feeds [[id:N]] validation and the map highlight.
    assert cited == set()


def test_search_other_dataset_locked_model_mismatch_is_error():
    ds = _dataset(id=99, public=True, owner_id="55",
                  settings={"embedding_model": "ancient-model"})
    session = _FakeSession(datasets=[ds], objects=_foreign_objects())
    with _patched_globals(get_embedding_model=lambda: "modern-model"):
        _, dispatch, cited, _ = build_qa_tools(7, session=session, user=_OWNER)
        result = _call(dispatch, "search_other_dataset",
                       {"dataset_id": 99, "query": "alpha"})
    assert result.content.startswith("Error:")
    assert "ancient-model" in result.content
    assert "modern-model" in result.content
    assert cited == set()


def test_search_other_dataset_dim_mismatch_is_error():
    # No settings lock, but the stored vectors have a different dimension
    # than the query embedding — a definitive model incompatibility.
    objs = [_Row(id=101, dataset_id=99, sisters=None, title="Foreign",
                 text="alpha", embedding=[0.1, 0.2, 0.3])]
    session = _FakeSession(
        datasets=[_dataset(id=99, public=True, owner_id="55")], objects=objs
    )
    with _patched_globals():  # query embeds to dim 2, objects are dim 3
        _, dispatch, cited, _ = build_qa_tools(7, session=session, user=_OWNER)
        result = _call(dispatch, "search_other_dataset",
                       {"dataset_id": 99, "query": "alpha"})
    assert result.content.startswith("Error:")
    assert "dimension" in result.content
    assert cited == set()


def _serving_v2_stub(**overrides):
    class _NotReady(RuntimeError):
        pass

    mod = _mkmod(
        "serving_v2",
        V2SearchNotReady=_NotReady,
        is_v2_wire_id=lambda i: i >= 10**12,
        to_wire_id=lambda i: 10**12 + i,
        search_items=lambda session, dataset_id, query, k=10: [],
        get_first_chunk_texts=lambda session, ids: {},
        get_object_detail=lambda session, wire_id: None,
    )
    for k, v in overrides.items():
        setattr(mod, k, v)
    return mod


def test_search_other_dataset_v2_routes_to_serving_v2(monkeypatch):
    rows = [{"item_id": 1, "wire_id": 10**12 + 1, "title": "V2Doc",
             "link": None, "score": 0.91}]
    mod = _serving_v2_stub(
        search_items=lambda session, dataset_id, query, k=10: rows,
        get_first_chunk_texts=lambda session, ids: {1: "v2 body text"},
    )
    monkeypatch.setitem(sys.modules, "serving_v2", mod)
    ds = _dataset(id=99, public=True, owner_id="55", settings={"engine": "v2"})
    with _patched_globals():
        _, dispatch, cited, _ = build_qa_tools(
            7, session=_FakeSession(datasets=[ds]), user=_OWNER
        )
        result = _call(dispatch, "search_other_dataset",
                       {"dataset_id": 99, "query": "alpha"})
    assert not result.is_error
    assert "V2Doc" in result.content
    assert str(10**12 + 1) in result.content  # wire id, usable by read_other_document
    assert "v2 body text" in result.content
    assert "NOT citable" in result.content
    assert cited == set()


def test_search_other_dataset_v2_space_not_ready(monkeypatch):
    mod = _serving_v2_stub()

    def _raise(session, dataset_id, query, k=10):
        raise mod.V2SearchNotReady("no space")

    mod.search_items = _raise
    monkeypatch.setitem(sys.modules, "serving_v2", mod)
    ds = _dataset(id=99, public=True, owner_id="55", settings={"engine": "v2"})
    with _patched_globals():
        _, dispatch, _, _ = build_qa_tools(
            7, session=_FakeSession(datasets=[ds]), user=_OWNER
        )
        result = _call(dispatch, "search_other_dataset",
                       {"dataset_id": 99, "query": "alpha"})
    assert result.content.startswith("Error:")
    assert "no ready embedding space" in result.content


def test_read_other_document_never_registers_foreign_ids_in_cited():
    session = _FakeSession(
        datasets=[_dataset(id=99, public=True, owner_id="55")],
        objects=_foreign_objects(),
    )
    with _patched_globals():
        specs, dispatch, cited, ui_actions = build_qa_tools(
            7, session=session, user=_OWNER
        )
        result = _call(dispatch, "read_other_document",
                       {"dataset_id": 99, "id": 101})
    assert not result.is_error
    assert "not citable" in result.content
    assert cited == set()


def test_read_other_document_v2_rejects_non_wire_id(monkeypatch):
    monkeypatch.setitem(sys.modules, "serving_v2", _serving_v2_stub())
    ds = _dataset(id=99, public=True, owner_id="55", settings={"engine": "v2"})
    with _patched_globals():
        _, dispatch, _, _ = build_qa_tools(
            7, session=_FakeSession(datasets=[ds]), user=_OWNER
        )
        result = _call(dispatch, "read_other_document",
                       {"dataset_id": 99, "id": 101})
    assert result.content.startswith("Error:")
    assert "wire id" in result.content


def test_read_other_document_v2_verifies_owning_dataset(monkeypatch):
    # get_object_detail is not dataset-filtered, so a wire id that belongs
    # to a DIFFERENT dataset must read as a plain miss — an injected prompt
    # can't use a visible dataset id as a door into a hidden one.
    wire = 10**12 + 1
    mod = _serving_v2_stub(
        get_object_detail=lambda session, wire_id: (
            {"id": wire, "title": "Sneaky", "text": "secret"}, 1234
        ),
    )
    monkeypatch.setitem(sys.modules, "serving_v2", mod)
    ds = _dataset(id=99, public=True, owner_id="55", settings={"engine": "v2"})
    with _patched_globals():
        _, dispatch, cited, _ = build_qa_tools(
            7, session=_FakeSession(datasets=[ds]), user=_OWNER
        )
        result = _call(dispatch, "read_other_document",
                       {"dataset_id": 99, "id": wire})
    assert "No document" in result.content
    assert "secret" not in result.content
    assert cited == set()


def test_read_other_document_v2_returns_truncated_text(monkeypatch):
    wire = 10**12 + 1
    long_text = "x" * (MAX_READ_CHARS + 500)
    mod = _serving_v2_stub(
        get_object_detail=lambda session, wire_id: (
            {"id": wire, "title": "V2Doc", "text": long_text}, 99
        ),
    )
    monkeypatch.setitem(sys.modules, "serving_v2", mod)
    ds = _dataset(id=99, public=True, owner_id="55", settings={"engine": "v2"})
    with _patched_globals():
        _, dispatch, cited, _ = build_qa_tools(
            7, session=_FakeSession(datasets=[ds]), user=_OWNER
        )
        result = _call(dispatch, "read_other_document",
                       {"dataset_id": 99, "id": wire})
    assert not result.is_error
    assert "not citable" in result.content
    assert "[truncated]" in result.content
    assert len(result.content) < MAX_READ_CHARS + 200  # body capped
    assert cited == set()


# --- workstream 4: navigation directives --------------------------------------

def test_open_panel_validates_and_emits():
    specs, dispatch, cited, ui_actions = build_qa_tools(7, session=None, user=None)
    bad = _call(dispatch, "open_panel", {"panel": "nope"})
    assert bad.content.startswith("Error:")
    assert "settings" in bad.content  # corrective: lists the options
    assert ui_actions == []
    for panel in _OPENABLE_PANELS:
        ok = _call(dispatch, "open_panel", {"panel": panel})
        assert not ok.is_error
    assert [a["panel"] for a in ui_actions] == list(_OPENABLE_PANELS)
    assert all(a["type"] == "open_panel" and a["rationale"] for a in ui_actions)


def test_navigate_to_dataset_masks_hidden_and_emits_for_visible():
    hidden = _dataset(id=42, slug="hidden", public=False, owner_id="55")
    with _patched_globals():
        _, dispatch, _, ui_actions = build_qa_tools(
            7, session=_FakeSession(datasets=[hidden]), user=_OTHER
        )
        result = _call(dispatch, "navigate_to_dataset", {"dataset_id": 42})
    assert "no dataset" in result.content
    assert ui_actions == []

    visible = _dataset(id=42, name="Other Map", slug="other-map", public=True,
                       owner_id="55")
    with _patched_globals():
        _, dispatch, _, ui_actions = build_qa_tools(
            7, session=_FakeSession(datasets=[visible]), user=_OTHER
        )
        result = _call(dispatch, "navigate_to_dataset", {"dataset_id": 42})
    assert not result.is_error
    assert "ok:" in result.content
    assert ui_actions == [{
        "type": "navigate_to_dataset",
        "dataset_id": 42,
        "slug": "other-map",
        "dataset_name": "Other Map",
        "rationale": "Opening dataset 'Other Map'.",
    }]


def test_navigate_to_dataset_current_is_noop():
    current = _dataset(id=7, public=True)
    with _patched_globals():
        _, dispatch, _, ui_actions = build_qa_tools(
            7, session=_FakeSession(datasets=[current]), user=None
        )
        result = _call(dispatch, "navigate_to_dataset", {"dataset_id": 7})
    assert "already open" in result.content
    assert ui_actions == []
