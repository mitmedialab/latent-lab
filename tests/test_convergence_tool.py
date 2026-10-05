"""find_convergence agent-tool tests (spec §6.4), in the stub style of
test_agentic_ui_actions.py: fewer-than-two displayed datasets returns the
guidance string (never raises); with two datasets it returns compact labeled
regions, registers both datasets' item ids with `cited`, and appends the
`show_convergence` ui_action; the chat-only mode never sees the tool.

The convergence core itself is exercised by test_convergence_field.py /
test_convergence_regions.py — here it is stubbed via sys.modules so these
tests need neither scipy nor a database.
"""
from __future__ import annotations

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

from agentic_qa import (  # noqa: E402
    _CHAT_ONLY_TOOL_NAMES,
    _TOOL_SPECS,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_CHAT_ONLY,
    build_qa_tools,
)


def _call(dispatch, args):
    return dispatch(_ToolCall(id="t1", name="find_convergence", input=args))


class _FakeConvergenceError(Exception):
    pass


_SPEC_A = object()  # sentinel WeightSpecs the fake expand_preset hands out
_SPEC_B = object()


def _install_convergence_stub(monkeypatch, payload=None, error=None):
    """Inject a fake `convergence` module + DatasetTable so the handler's
    lazy imports resolve to a stub instead of the scipy-backed real thing."""
    captured = {"params": None, "compute_calls": [], "preset_sides": None}

    class _FakeParams:
        def __init__(self, **kw):
            captured["params"] = kw

    def _fake_compute(session, dataset_a, dataset_b, reducer, params, **kw):
        captured["compute_calls"].append((dataset_a.id, dataset_b.id, kw))
        if error is not None:
            raise error
        return payload

    def _fake_expand_preset(session, dataset_a, dataset_b, preset, sides=("a", "b")):
        captured["preset_sides"] = sides
        weight_a = _SPEC_A if "a" in sides else None
        weight_b = _SPEC_B if "b" in sides else None
        rank = "value_trl" if (weight_a and weight_b) else (
            "value" if weight_b else "score"
        )
        return weight_a, weight_b, rank, ["preset warning"]

    conv = types.ModuleType("convergence")
    conv.ConvergenceError = _FakeConvergenceError
    conv.ConvergenceParams = _FakeParams
    conv.get_or_compute_convergence = _fake_compute
    conv.default_label_fn = lambda *a, **kw: ("l", "s")
    conv.PRESET_OPPORTUNITY = "opportunity"
    conv.expand_preset = _fake_expand_preset
    monkeypatch.setitem(sys.modules, "convergence", conv)

    datasets = {
        1: types.SimpleNamespace(id=1, name="MIT Research"),
        2: types.SimpleNamespace(id=2, name="HCL Problems"),
    }

    class _FakeDatasetTable:
        def get_record_by_id(self, session, did):
            return datasets.get(did)

        def get_primary_reducer(self, session, dataset):
            return types.SimpleNamespace(id=9)

    dt = types.ModuleType("shared.database.dataset_table")
    dt.DatasetTable = _FakeDatasetTable
    monkeypatch.setitem(sys.modules, "shared.database.dataset_table", dt)
    return captured


_PAYLOAD = {
    "regions": [
        {
            "id": 1,
            "score": 0.94,
            "label": "Predictive maintenance ⇄ anomaly detection",
            "synthesis": "Customer problems sit on active research.",
            "items_a": [
                {"object_id": 10, "title": "Paper A", "link": None},
                {"object_id": 11, "title": "Paper B", "link": None},
            ],
            "items_b": [{"object_id": 20, "title": "Problem X", "link": None}],
        }
    ]
}


# ---------------------------------------------------------------------------
# Tool surface
# ---------------------------------------------------------------------------

def test_find_convergence_registered_in_full_mode():
    specs, dispatch, cited, ui_actions = build_qa_tools(1, session=None)
    assert "find_convergence" in {s.name for s in specs}


def test_find_convergence_hidden_in_chat_only_mode():
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, kiosk_mode="chat"
    )
    assert "find_convergence" not in {s.name for s in specs}
    assert "find_convergence" not in _CHAT_ONLY_TOOL_NAMES
    result = _call(dispatch, {})
    assert result.is_error and "Unknown tool" in result.content


def test_spec_exists_with_mode_enum():
    (spec,) = [s for s in _TOOL_SPECS if s.name == "find_convergence"]
    assert spec.input_schema["properties"]["mode"]["enum"] == [
        "convergence",
        "gap",
    ]


def test_system_prompt_mentions_convergence_full_mode_only():
    assert "find_convergence" in SYSTEM_PROMPT
    assert "find_convergence" not in SYSTEM_PROMPT_CHAT_ONLY


# ---------------------------------------------------------------------------
# Fewer than two displayed datasets → guidance string, never a raise
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("displayed", [None, [], [1]])
def test_single_dataset_returns_guidance(displayed):
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=displayed
    )
    result = _call(dispatch, {})
    assert not result.is_error
    assert "comparative dataset" in result.content
    assert ui_actions == []
    assert cited == set()


def test_more_than_two_datasets_returns_guidance():
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2, 3]
    )
    result = _call(dispatch, {})
    assert "exactly two" in result.content
    assert ui_actions == []


def test_invalid_mode_rejected_without_computing():
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    result = _call(dispatch, {"mode": "density"})  # agent tool offers convergence|gap only
    assert result.content.startswith("Error: mode must be")
    assert ui_actions == []


# ---------------------------------------------------------------------------
# Two displayed datasets → regions + citations + show_convergence directive
# ---------------------------------------------------------------------------

def test_two_datasets_returns_regions_and_ui_action(monkeypatch):
    captured = _install_convergence_stub(monkeypatch, payload=_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[2, 1]
    )
    result = _call(dispatch, {})
    assert not result.is_error
    # Compact result: label, synthesis, score, ids + titles from BOTH datasets.
    assert "Predictive maintenance" in result.content
    assert "score 0.94" in result.content
    assert "id 10 'Paper A'" in result.content
    assert "id 20 'Problem X'" in result.content
    assert "MIT Research" in result.content and "HCL Problems" in result.content
    # Returned object ids are registered for citation resolution.
    assert {10, 11, 20} <= cited
    # The lens switches on via a declarative directive.
    assert ui_actions == [{
        "type": "show_convergence",
        "mode": "convergence",
        "weight_by": "none",
        "rationale": "Highlighted where 'MIT Research' and 'HCL Problems' converge.",
    }]
    # The pair resolved: primary (path dataset) vs the one overlay.
    assert captured["compute_calls"] == [(1, 2, {
        "label_fn": sys.modules["convergence"].default_label_fn,
        "warnings": [],
    })]
    assert captured["params"] == {
        "mode": "convergence", "top_n": 8, "include_labels": True,
        "weight_a": None, "weight_b": None, "rank_by": "score",
    }
    # No preset expansion happened for the unweighted default.
    assert captured["preset_sides"] is None


def test_gap_mode_and_model_rationale(monkeypatch):
    _install_convergence_stub(monkeypatch, payload=_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    result = _call(
        dispatch,
        {"mode": "gap", "top_n": 999, "rationale": "Showing unmet demand."},
    )
    assert not result.is_error
    assert "gap (dense in A, absent in B)" in result.content
    assert ui_actions == [{
        "type": "show_convergence",
        "mode": "gap",
        "weight_by": "none",
        "rationale": "Showing unmet demand.",
    }]


def test_top_n_is_clamped(monkeypatch):
    captured = _install_convergence_stub(monkeypatch, payload=_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    _call(dispatch, {"top_n": 999})
    assert captured["params"]["top_n"] == 25


def test_convergence_error_returned_as_string(monkeypatch):
    _install_convergence_stub(
        monkeypatch, error=_FakeConvergenceError("Embedding models differ")
    )
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    result = _call(dispatch, {})
    assert not result.is_error  # informative string, never a raise
    assert result.content == "Error: Embedding models differ"
    assert ui_actions == []


def test_unexpected_error_returned_as_string(monkeypatch):
    _install_convergence_stub(monkeypatch, error=RuntimeError("boom"))
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    result = _call(dispatch, {})
    assert not result.is_error
    assert result.content.startswith("Error: convergence computation failed")
    assert ui_actions == []


def test_empty_regions_do_not_toggle_the_lens(monkeypatch):
    _install_convergence_stub(monkeypatch, payload={"regions": []})
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    result = _call(dispatch, {})
    assert "No convergence regions found" in result.content
    assert ui_actions == []


def test_unknown_displayed_dataset_is_reported(monkeypatch):
    _install_convergence_stub(monkeypatch, payload=_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 42]  # 42 doesn't exist
    )
    result = _call(dispatch, {})
    assert "no longer exists" in result.content
    assert ui_actions == []


# ---------------------------------------------------------------------------
# Addendum A4: weight_by / rank_by (value- and readiness-weighted regions)
# ---------------------------------------------------------------------------

_WEIGHTED_PAYLOAD = {
    "warnings": ["preset warning"],
    "regions": [
        {
            "id": 1,
            "score": 0.94,
            "rank_score": 6.1,
            "label": "Predictive maintenance ⇄ anomaly detection",
            "synthesis": "Customer problems sit on active research.",
            "stats_a": {"count": 12, "median_trl": 4.2, "total_trl": 50.0},
            "stats_b": {"count": 8, "median_value_usd": 2.0e8,
                        "total_value_usd": 1.2e9},
            "items_a": [{"object_id": 10, "title": "Paper A", "link": None}],
            "items_b": [{"object_id": 20, "title": "Problem X", "link": None}],
        }
    ],
}


def test_weight_by_both_maps_to_full_preset(monkeypatch):
    captured = _install_convergence_stub(monkeypatch, payload=_WEIGHTED_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    result = _call(dispatch, {"weight_by": "both"})
    assert not result.is_error
    assert captured["preset_sides"] == ("a", "b")
    assert captured["params"]["weight_a"] is _SPEC_A
    assert captured["params"]["weight_b"] is _SPEC_B
    assert captured["params"]["rank_by"] == "value_trl"
    # Preset warnings ride into the compute call and the compact output.
    assert captured["compute_calls"][0][2]["warnings"] == ["preset warning"]
    assert "Notes: preset warning" in result.content
    # Region stats surface compactly, and the estimate caveat is explicit.
    assert "B total value_usd ≈ 1.2B" in result.content
    assert "A median trl 4.2" in result.content
    assert "order-of-magnitude estimates" in result.content
    assert ui_actions[0]["weight_by"] == "both"


def test_weight_by_value_maps_to_side_b_only(monkeypatch):
    captured = _install_convergence_stub(monkeypatch, payload=_WEIGHTED_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    _call(dispatch, {"weight_by": "value"})
    assert captured["preset_sides"] == ("b",)
    assert captured["params"]["weight_a"] is None
    assert captured["params"]["weight_b"] is _SPEC_B
    assert captured["params"]["rank_by"] == "value"


def test_weight_by_trl_maps_to_side_a_only(monkeypatch):
    captured = _install_convergence_stub(monkeypatch, payload=_WEIGHTED_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    _call(dispatch, {"weight_by": "trl"})
    assert captured["preset_sides"] == ("a",)
    assert captured["params"]["weight_a"] is _SPEC_A
    assert captured["params"]["weight_b"] is None
    assert captured["params"]["rank_by"] == "score"


def test_explicit_rank_by_overrides_preset_default(monkeypatch):
    captured = _install_convergence_stub(monkeypatch, payload=_WEIGHTED_PAYLOAD)
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    _call(dispatch, {"weight_by": "both", "rank_by": "value"})
    assert captured["params"]["rank_by"] == "value"


def test_invalid_weight_by_and_rank_by_rejected():
    specs, dispatch, cited, ui_actions = build_qa_tools(
        1, session=None, displayed_dataset_ids=[1, 2]
    )
    assert _call(dispatch, {"weight_by": "huge"}).content.startswith(
        "Error: weight_by"
    )
    assert _call(dispatch, {"rank_by": "size"}).content.startswith(
        "Error: rank_by"
    )
    assert ui_actions == []


def test_spec_offers_weighting_params():
    (spec,) = [s for s in _TOOL_SPECS if s.name == "find_convergence"]
    props = spec.input_schema["properties"]
    assert props["weight_by"]["enum"] == ["none", "value", "trl", "both"]
    assert props["rank_by"]["enum"] == ["score", "value", "value_trl"]


def test_system_prompt_mentions_weighting():
    assert "weight_by='both'" in SYSTEM_PROMPT
    assert "order-of-magnitude" in SYSTEM_PROMPT
