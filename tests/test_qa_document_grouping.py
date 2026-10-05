"""Unit tests for agentic_qa document-vs-chunk grouping helpers.

The chat agent used to over-count documents because list/search/keyword/rank
results are per-chunk: a 700-document dataset becomes ~4000 chunks, so a paper
split into 10 chunks read as "10 documents". `_doc_key` / `_group_documents`
collapse chunk rows back to their source document via the sister-group id (with
a title fallback for legacy rows) so counts are per document, not per chunk.

Heavy deps (sklearn, shared.*) are stubbed so these run in the lightweight test
environment (same pattern as test_format_citations.py).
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


if not hasattr(sys.modules["shared.ai_client.agent"], "AgentResult"):
    sys.modules["shared.ai_client.agent"].AgentResult = _Flex
if not hasattr(sys.modules["shared.ai_client.agent"], "run_agent_loop"):
    sys.modules["shared.ai_client.agent"].run_agent_loop = lambda *a, **kw: None
if not hasattr(sys.modules["shared.ai_client.tools"], "ToolCall"):
    sys.modules["shared.ai_client.tools"].ToolCall = _Flex
if not hasattr(sys.modules["shared.ai_client.tools"], "ToolResult"):
    sys.modules["shared.ai_client.tools"].ToolResult = _Flex
if not hasattr(sys.modules["shared.ai_client.tools"], "ToolSpec"):
    sys.modules["shared.ai_client.tools"].ToolSpec = _Flex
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

from agentic_qa import _doc_key, _group_documents  # noqa: E402


# --- _doc_key ---------------------------------------------------------------

def test_doc_key_prefers_sisters():
    # Same sister-group id => same document, regardless of differing titles.
    assert _doc_key(42, "Chunk A") == _doc_key(42, "Chunk B")


def test_doc_key_distinct_sisters_differ():
    assert _doc_key(1, "Paper") != _doc_key(2, "Paper")


def test_doc_key_title_fallback_when_no_sisters():
    # NULL sisters (legacy rows) => group by normalized title.
    assert _doc_key(None, "Paper One") == _doc_key(None, "  paper one  ")
    assert _doc_key(None, "Paper One") != _doc_key(None, "Paper Two")


def test_doc_key_sisters_and_title_never_collide():
    # A title fallback key must never equal a sisters key.
    assert _doc_key(5, "x") != _doc_key(None, "5")


# --- _group_documents -------------------------------------------------------

def test_group_collapses_chunks_of_one_document():
    # 10 chunks of one paper (same sisters) => one document, count 10.
    items = [(100 + i, "Author X Paper", 7) for i in range(10)]
    groups = _group_documents(items)
    assert len(groups) == 1
    assert groups[0]["chunk_count"] == 10
    assert groups[0]["rep_id"] == 100  # first chunk seen is representative
    assert len(groups[0]["member_ids"]) == 10


def test_group_keeps_distinct_documents_separate():
    items = [
        (1, "Paper A", 1),
        (2, "Paper A", 1),  # sister chunk of Paper A
        (3, "Paper B", 2),
        (4, "Paper C", 3),
        (5, "Paper C", 3),  # sister chunk of Paper C
    ]
    groups = _group_documents(items)
    assert len(groups) == 3
    assert {g["rep_id"] for g in groups} == {1, 3, 4}


def test_group_preserves_first_appearance_order():
    items = [
        (10, "Second doc", 2),
        (11, "First doc", 1),
        (12, "Second doc", 2),
    ]
    groups = _group_documents(items)
    # Order follows first appearance: doc 2 (rep 10) then doc 1 (rep 11).
    assert [g["rep_id"] for g in groups] == [10, 11]


def test_group_title_fallback_for_null_sisters():
    items = [
        (1, "Legacy Paper", None),
        (2, "Legacy Paper", None),  # same title, no sisters => same document
        (3, "Other Legacy", None),
    ]
    groups = _group_documents(items)
    assert len(groups) == 2
    counts = {g["title"]: g["chunk_count"] for g in groups}
    assert counts == {"Legacy Paper": 2, "Other Legacy": 1}


def test_group_empty():
    assert _group_documents([]) == []
