"""Provider-neutral tool-use types for the agentic Q&A loop.

These types let a provider-agnostic agent loop (see ADR-061 and
docs/spec-agentic-qa.md) drive any tool-capable provider. The loop
speaks in `ToolSpec` / `ToolCall` / `ToolResult` / `ToolCallResponse`;
each provider's `chat_with_tools` translates to and from its own wire
format. Only Anthropic implements this in M1.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolSpec:
    """A provider-neutral tool definition (JSON-Schema input)."""

    name: str
    description: str
    input_schema: Dict[str, Any]


@dataclass
class ToolCall:
    """A single tool invocation requested by the model."""

    id: str
    name: str
    input: Dict[str, Any]


@dataclass
class ToolResult:
    """The result of executing one `ToolCall`, fed back to the model."""

    tool_call_id: str
    content: str
    is_error: bool = False


@dataclass
class ToolCallResponse:
    """Normalized result of one `chat_with_tools` model call.

    The agent loop treats `raw_assistant_message` as opaque — it appends
    it to the running message list and passes it back on the next call,
    without inspecting its provider-specific shape.
    """

    text: Optional[str]
    tool_calls: List[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"
    usage: Dict[str, int] = field(default_factory=dict)
    raw_assistant_message: Any = None
