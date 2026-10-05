"""Unit tests for the chat agent's view-action tools (ADR-065).

Covers the pure validation gates behind apply_metadata_filter and
set_semantic_axes, plus the tool-surface wiring in build_qa_tools: the new
action tools exist in the full mode, emit well-formed declarative directives
(with user-facing rationales — the chat's gray note), and stay hidden from
the chat-only kiosk mode.

Heavy deps (sklearn, shared.*) are stubbed so these run in the lightweight
test environment (same pattern as test_qa_document_grouping.py). This file
sorts before the other agentic_qa test files, so its richer ToolSpec /
ToolCall / ToolResult stubs (attribute-preserving, unlike the older _Flex
stand-ins) are the ones agentic_qa binds to.
"""
from __future__ import annotations

import sys
import types
import os

# --- Lightweight stubs for agentic_qa's heavy imports -----------------------

def _stub(name: str, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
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
if not hasattr(sys.modules["shared.ai_client"], "get_chat_model"):
    sys.modules["shared.ai_client"].get_chat_model = lambda: "stub"
if not hasattr(sys.modules["shared.ai_client"], "get_embedding_response"):
    sys.modules["shared.ai_client"].get_embedding_response = lambda **kw: []
if not hasattr(sys.modules["shared.ai_client"], "get_embedding_model"):
    sys.modules["shared.ai_client"].get_embedding_model = lambda: "stub"


class _Flex:
    def __init__(self, *a, **kw):
        pass


class _ToolSpec:
    def __init__(self, name, description, input_schema):
        self.name = name
        self.description = description
        self.input_schema = input_schema


class _ToolCall:
    def __init__(self, id, name, input):
        self.id = id
        self.name = name
        self.input = input


class _ToolResult:
    def __init__(self, tool_call_id, content, is_error=False):
        self.tool_call_id = tool_call_id
        self.content = content
        self.is_error = is_error


if not hasattr(sys.modules["shared.ai_client.agent"], "AgentResult"):
    sys.modules["shared.ai_client.agent"].AgentResult = _Flex
if not hasattr(sys.modules["shared.ai_client.agent"], "run_agent_loop"):
    sys.modules["shared.ai_client.agent"].run_agent_loop = lambda *a, **kw: None
if not hasattr(sys.modules["shared.ai_client.tools"], "ToolCall"):
    sys.modules["shared.ai_client.tools"].ToolCall = _ToolCall
if not hasattr(sys.modules["shared.ai_client.tools"], "ToolResult"):
    sys.modules["shared.ai_client.tools"].ToolResult = _ToolResult
if not hasattr(sys.modules["shared.ai_client.tools"], "ToolSpec"):
    sys.modules["shared.ai_client.tools"].ToolSpec = _ToolSpec
if not hasattr(sys.modules["shared.database"], "ClusterLabel"):
    sys.modules["shared.database"].ClusterLabel = _Flex
if not hasattr(sys.modules["shared.database"], "Dataset"):
    sys.modules["shared.database"].Dataset = _Flex
if not hasattr(sys.modules["shared.database"], "Object"):
    sys.modules["shared.database"].Object = _Flex
if not hasattr(sys.modules["shared.database.object_table"], "ObjectTable"):
    sys.modules["shared.database.object_table"].ObjectTable = _Flex
if not hasattr(sys.modules["shared.utils.logging"], "get_logger"):
    sys.modules["shared.utils.logging"].get_logger = lambda: __import__("logging").getLogger()

# ---------------------------------------------------------------------------

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))

from agentic_qa import (  # noqa: E402
    _CHAT_ONLY_TOOL_NAMES,
    _TOOL_SPECS,
    _containment_value_matches,
    _group_and_match_field_values,
    _match_ids_by_value,
    _normalize_semantic_axes,
    _validate_metadata_filter,
    build_qa_tools,
)


META_FIELDS = [
    {"name": "file_size_bytes", "type": "numeric", "min": 10.0, "max": 1000.0},
    {"name": "author_name", "type": "categorical", "values": ["Ada", "Grace", "Linus"]},
]

NEW_ACTION_TOOLS = {
    "run_semantic_search",
    "apply_metadata_filter",
    "clear_metadata_filters",
    "highlight_topic",
    "focus_object",
    "play_timeline",
    "set_semantic_axes",
    "set_clustering_view",
    "reset_view",
}


# --- _validate_metadata_filter ----------------------------------------------

def test_metadata_filter_unknown_field():
    directive, err = _validate_metadata_filter(META_FIELDS, "nope", 1, 2, None)
    assert directive is None
    assert "not a metadata field" in err
    assert "author_name" in err  # corrective: enumerates valid fields


def test_metadata_filter_numeric_requires_bounds():
    directive, err = _validate_metadata_filter(META_FIELDS, "file_size_bytes", None, None, None)
    assert directive is None
    assert "min" in err and "max" in err


def test_metadata_filter_numeric_clamps_to_data_range():
    directive, err = _validate_metadata_filter(
        META_FIELDS, "file_size_bytes", -50, 99999, None
    )
    assert err is None
    assert directive["type"] == "set_metadata_filter"
    assert directive["filter_kind"] == "numeric"
    assert directive["min"] == 10.0 and directive["max"] == 1000.0
    assert directive["data_min"] == 10.0 and directive["data_max"] == 1000.0
    assert directive["rationale"]


def test_metadata_filter_numeric_open_ended_min_only():
    directive, err = _validate_metadata_filter(
        META_FIELDS, "file_size_bytes", 500, None, None
    )
    assert err is None
    assert directive["min"] == 500.0
    assert directive["max"] == 1000.0  # upper bound defaults to data max


def test_metadata_filter_numeric_empty_range_rejected():
    directive, err = _validate_metadata_filter(
        META_FIELDS, "file_size_bytes", 900, 100, None
    )
    assert directive is None
    assert "empty range" in err


def test_metadata_filter_numeric_non_numeric_bounds_rejected():
    directive, err = _validate_metadata_filter(
        META_FIELDS, "file_size_bytes", "big", None, None
    )
    assert directive is None
    assert "must be numbers" in err


def test_metadata_filter_categorical_requires_values():
    directive, err = _validate_metadata_filter(META_FIELDS, "author_name", None, None, None)
    assert directive is None
    assert "values" in err
    assert "Ada" in err  # samples the known values


def test_metadata_filter_categorical_canonicalizes_case():
    directive, err = _validate_metadata_filter(
        META_FIELDS, "author_name", None, None, ["  ada ", "GRACE"]
    )
    assert err is None
    assert directive["filter_kind"] == "categorical"
    assert directive["values"] == ["Ada", "Grace"]  # canonical casing, deduped
    assert directive["all_values"] == ["Ada", "Grace", "Linus"]


def test_metadata_filter_categorical_unknown_values_surfaced_not_fatal():
    directive, err = _validate_metadata_filter(
        META_FIELDS, "author_name", None, None, ["Ada", "Marvin"]
    )
    assert err is None
    assert directive["values"] == ["Ada"]
    assert directive["_ignored_values"] == ["Marvin"]


def test_metadata_filter_categorical_all_unknown_rejected():
    directive, err = _validate_metadata_filter(
        META_FIELDS, "author_name", None, None, ["Marvin"]
    )
    assert directive is None
    assert "none of" in err


# --- metadata containment matching (list-valued fields) ----------------------
# people-style fields store stringified lists, so a bare email/name must match
# by containment (the du.one@example.com case).

PEOPLE_VALUES = [
    "['du.one@example.com']",
    "['du.two@example.com', 'j_doe@example.com']",
    "['du.three@example.com', 'zed@example.com']",
]


def test_containment_exact_match_preferred():
    kept, unmatched = _containment_value_matches(
        PEOPLE_VALUES, ["['du.one@example.com']"]
    )
    assert kept == ["['du.one@example.com']"]
    assert unmatched == []


def test_containment_bare_email_matches_list_valued_cell():
    kept, unmatched = _containment_value_matches(
        PEOPLE_VALUES, ["du.one@example.com"]
    )
    assert kept == ["['du.one@example.com']"]
    assert unmatched == []


def test_containment_token_matches_every_containing_value():
    # A short token selects every composite it appears in.
    kept, unmatched = _containment_value_matches(PEOPLE_VALUES, ["du"])
    assert kept == PEOPLE_VALUES
    assert unmatched == []


def test_containment_member_of_multi_person_list():
    kept, _ = _containment_value_matches(PEOPLE_VALUES, ["j_doe@example.com"])
    assert kept == ["['du.two@example.com', 'j_doe@example.com']"]


def test_containment_unmatched_tokens_reported():
    kept, unmatched = _containment_value_matches(
        PEOPLE_VALUES, ["du.one@example.com", "marvin@nowhere.org"]
    )
    assert kept == ["['du.one@example.com']"]
    assert unmatched == ["marvin@nowhere.org"]


def test_metadata_filter_categorical_containment_end_to_end():
    meta = [{"name": "people", "type": "categorical", "values": PEOPLE_VALUES}]
    directive, err = _validate_metadata_filter(
        meta, "people", None, None, ["du.one@example.com"]
    )
    assert err is None
    assert directive["values"] == ["['du.one@example.com']"]


def test_match_ids_by_value_exact_mode():
    rows = [(1, "Ada"), (2, "Grace"), (3, "ada")]
    ids, mode = _match_ids_by_value(rows, " ADA ")
    assert set(ids) == {1, 3} and mode == "exact"


def test_match_ids_by_value_containment_fallback():
    rows = [(1, "['du.one@example.com']"), (2, "['du.two@example.com']")]
    ids, mode = _match_ids_by_value(rows, "du.one@example.com")
    assert ids == [1] and mode == "containment"


def test_match_ids_by_value_no_match():
    ids, mode = _match_ids_by_value([(1, "x")], "zzz")
    assert ids == [] and mode is None


def test_group_and_match_field_values():
    rows = [
        (1, "['a@x.com']"),
        (2, "['a@x.com']"),
        (3, "['b@x.com', 'a@x.com']"),
        (4, "nan"),  # junk values dropped
        (5, "['c@y.org']"),
    ]
    matches, total = _group_and_match_field_values(rows, "a@x.com")
    assert total == 3  # nan excluded
    # Ordered by descending chunk count; both a@x.com-containing values kept.
    assert matches == [
        ("['a@x.com']", [1, 2]),
        ("['b@x.com', 'a@x.com']", [3]),
    ]
    # Empty query lists everything.
    all_matches, _ = _group_and_match_field_values(rows, "")
    assert len(all_matches) == 3


def test_search_field_values_in_both_arms():
    full_names = {s.name for s in build_qa_tools(1, session=None)[0]}
    chat_names = {
        s.name for s in build_qa_tools(1, session=None, kiosk_mode="chat")[0]
    }
    assert "search_field_values" in full_names
    assert "search_field_values" in chat_names  # metadata lookup has no map side effects


# --- _normalize_semantic_axes -------------------------------------------------

def test_semantic_axes_requires_a_phrase():
    axes, err = _normalize_semantic_axes("", "  ")
    assert axes is None and "x_axis" in err


def test_semantic_axes_single_phrase_fills_both():
    # Mirrors the Semantic Axes panel: one phrase is used for both axes.
    assert _normalize_semantic_axes("music", "") == (("music", "music"), None)
    assert _normalize_semantic_axes("", "tech") == (("tech", "tech"), None)


def test_semantic_axes_pair_passes_through():
    assert _normalize_semantic_axes(" music ", "technology") == (
        ("music", "technology"),
        None,
    )


def test_semantic_axes_time_only_on_x():
    axes, err = _normalize_semantic_axes("music", "time")
    assert axes is None and "only supported as x_axis" in err


def test_semantic_axes_time_requires_y_phrase():
    axes, err = _normalize_semantic_axes("time", "")
    assert axes is None and "y_axis" in err
    assert _normalize_semantic_axes("TIME", "growth") == (("time", "growth"), None)


def test_semantic_axes_phrase_length_capped():
    axes, err = _normalize_semantic_axes("x" * 200, "y")
    assert axes is None and "characters" in err


# --- build_qa_tools: tool surface + directive emission ------------------------
# build_qa_tools only touches the DB session inside handlers that query it, so
# session=None exercises the wiring plus the session-free handlers.

def _call(dispatch, name, args):
    return dispatch(_ToolCall(id="t1", name=name, input=args))


def test_full_mode_exposes_all_action_tools():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    names = {s.name for s in specs}
    assert NEW_ACTION_TOOLS <= names
    # Existing tools intact.
    assert {"search_documents", "set_timeline_range", "set_color_by"} <= names


def test_chat_only_mode_hides_action_tools():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None, kiosk_mode="chat")
    names = {s.name for s in specs}
    assert names == set(_CHAT_ONLY_TOOL_NAMES)
    assert not (NEW_ACTION_TOOLS & names)
    # Defense-in-depth: dispatch refuses them too.
    result = _call(dispatch, "reset_view", {})
    assert result.is_error and "Unknown tool" in result.content
    assert ui_actions == []


def test_chat_only_names_exclude_view_tools():
    assert not (NEW_ACTION_TOOLS & set(_CHAT_ONLY_TOOL_NAMES))


def test_every_spec_name_is_dispatchable():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    spec_names = [s.name for s in _TOOL_SPECS]
    assert len(spec_names) == len(set(spec_names))  # no duplicate tool names
    for name in spec_names:
        # Unknown tools error with "Unknown tool: <name>" WITHOUT raising;
        # known tools either answer, error on bad args, or raise when they
        # reach the (absent) DB session — any of which proves a handler is
        # registered for the spec.
        try:
            result = dispatch(_ToolCall(id="t", name=name, input=None))
        except Exception:
            continue  # reached a real handler that needed the DB
        if result.is_error:
            assert "Unknown tool" not in result.content, name


def test_reset_view_emits_directive():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    result = _call(dispatch, "reset_view", {})
    assert not result.is_error and result.content.startswith("ok:")
    assert ui_actions == [
        {"type": "reset_view", "rationale": "Reset the map to its default view."}
    ]


def test_clear_metadata_filters_emits_directive():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    result = _call(dispatch, "clear_metadata_filters", {})
    assert result.content.startswith("ok:")
    assert ui_actions[0]["type"] == "clear_metadata_filters"
    assert ui_actions[0]["rationale"]


def test_set_semantic_axes_emits_directive():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    result = _call(
        dispatch, "set_semantic_axes", {"x_axis": "music", "y_axis": "technology"}
    )
    assert result.content.startswith("ok:")
    assert ui_actions == [{
        "type": "set_semantic_axes",
        "x_axis": "music",
        "y_axis": "technology",
        "rationale": "Re-plotted the map on semantic axes: 'music' (x) vs 'technology' (y).",
    }]


def test_set_semantic_axes_time_variant():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    result = _call(dispatch, "set_semantic_axes", {"x_axis": "time", "y_axis": "growth"})
    assert result.content.startswith("ok:")
    assert ui_actions[0]["x_axis"] == "time"
    assert ui_actions[0]["y_axis"] == "growth"
    assert "time (x)" in ui_actions[0]["rationale"]


def test_set_semantic_axes_rejects_empty():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    result = _call(dispatch, "set_semantic_axes", {})
    assert result.content.startswith("Error:")
    assert ui_actions == []
