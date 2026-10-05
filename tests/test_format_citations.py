"""Unit tests for agentic_qa._format_citations anti-hallucination gate.

The gate drops [[id:N]] markers for IDs the model never retrieved, preventing
fabricated citations from appearing in the final answer.

Heavy deps (sklearn, shared.*) are stubbed so these run in the lightweight
test environment (same pattern as conftest.py).
"""
from __future__ import annotations

import sys
import types
import os

# --- Lightweight stubs for agentic_qa's heavy imports -----------------------
# Strategy: install minimal stubs only for modules that genuinely can't be
# imported, then REMOVE those stubs after importing _format_citations so they
# don't pollute sys.modules for other test files collected in the same run.

def _stub(name: str, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m

_injected: list[str] = []  # modules we added; removed after import

def _ensure(name: str, **attrs):
    """Stub name only if it isn't already in sys.modules."""
    if name not in sys.modules:
        _stub(name, **attrs)
        _injected.append(name)
    return sys.modules[name]

_ensure("numpy")
_ensure("sklearn")
_ensure("sklearn.metrics")
_ensure("sklearn.metrics.pairwise", cosine_similarity=lambda a, b: [[1.0]])
_ensure("sqlalchemy",
        MetaData=type("MetaData", (), {}),
        Table=type("Table", (), {}),
        func=type("func", (), {})())
_ensure("sqlalchemy.orm", Session=type("Session", (), {}))

class _Flex:
    def __init__(self, *a, **kw): pass

_ensure("shared")
_ensure("shared.ai_client",
        get_chat_client=lambda: None,
        get_chat_model=lambda: "stub",
        get_embedding_response=lambda **kw: [],
        get_embedding_model=lambda: "stub")
_ensure("shared.ai_client.agent",
        AgentResult=_Flex,
        run_agent_loop=lambda *a, **kw: None)
_ensure("shared.ai_client.tools",
        ToolCall=_Flex, ToolResult=_Flex, ToolSpec=_Flex)
_ensure("shared.database",
        ClusterLabel=_Flex, Object=_Flex)
_ensure("shared.database.object_table", ObjectTable=_Flex)
_ensure("shared.utils")
_ensure("shared.utils.logging",
        get_logger=lambda: __import__("logging").getLogger())

# ---------------------------------------------------------------------------

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))

from agentic_qa import _format_citations  # noqa: E402

# Remove stubs we injected so they don't bleed into other test files.
# Modules that were already in sys.modules before we ran are left untouched.
for _m in _injected:
    sys.modules.pop(_m, None)
del _injected


def test_retrieved_id_kept():
    answer = "The collection covers climate. [[id:5]]"
    out, cites = _format_citations(answer, {5}, {5: "Climate Paper"})
    assert "[1]" in out
    assert len(cites) == 1
    assert cites[0]["object_id"] == 5
    assert cites[0]["n"] == 1
    assert cites[0]["title"] == "Climate Paper"


def test_fabricated_id_dropped():
    answer = "Some claim. [[id:999]]"
    out, cites = _format_citations(answer, {5}, {5: "Climate Paper"})
    assert "999" not in out
    assert "[[" not in out
    assert cites == []


def test_empty_answer():
    out, cites = _format_citations("", {5}, {5: "Paper"})
    assert out == ""
    assert cites == []


def test_multi_citation_order():
    answer = "First point [[id:5]] then second [[id:6]]."
    out, cites = _format_citations(answer, {5, 6}, {5: "A", 6: "B"})
    assert "[1]" in out
    assert "[2]" in out
    assert len(cites) == 2
    assert out.index("[1]") < out.index("[2]")


def test_duplicate_citation_deduped():
    answer = "Mentioned twice [[id:5]] and again [[id:5]]."
    out, cites = _format_citations(answer, {5}, {5: "Paper"})
    assert out.count("[1]") == 2
    assert len(cites) == 1


def test_mixed_valid_and_fabricated():
    answer = "Real [[id:5]] and fake [[id:42]]."
    out, cites = _format_citations(answer, {5}, {5: "Real Doc"})
    assert "[1]" in out
    assert "42" not in out
    assert len(cites) == 1


def test_link_included_when_provided():
    answer = "See this [[id:5]]."
    out, cites = _format_citations(answer, {5}, {5: "Doc"}, {5: "https://example.com/doc"})
    assert cites[0]["link"] == "https://example.com/doc"


def test_no_link_when_not_provided():
    answer = "See this [[id:5]]."
    out, cites = _format_citations(answer, {5}, {5: "Doc"})
    assert cites[0]["link"] is None
