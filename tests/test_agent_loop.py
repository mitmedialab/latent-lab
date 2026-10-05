"""run_agent_loop contract tests with a fake tool-capable provider.

Pins the wrap-up behaviour that the Generate planning agent (and the map
chat) depend on: when the loop cuts the model off (iteration cap, token
budget, caller deadline) the final call must keep the tool definitions
attached and disable tool use via tool_choice — the Anthropic Messages
API rejects a transcript holding tool_use/tool_result blocks when the
request defines no tools, which used to turn every capped Generate turn
into an error instead of an answer.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DB_LOCAL", "true")

_modules_before = set(sys.modules)
from shared.ai_client import agent as agent_mod  # noqa: E402
from shared.ai_client.agent import _tool_preview, run_agent_loop  # noqa: E402
from shared.ai_client.tools import (  # noqa: E402
    ToolCall,
    ToolCallResponse,
    ToolResult,
    ToolSpec,
)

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

SPECS = [
    ToolSpec(name="fetch_url", description="fetch", input_schema={"type": "object"}),
    ToolSpec(name="web_search", description="search", input_schema={"type": "object"}),
]


class FakeProvider:
    """Scripted provider: each model call pops the next step, which is a
    ToolCallResponse to return or an Exception to raise."""

    provider_name = "fake"

    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def supports_tool_use(self):
        return True

    def chat_with_tools(self, model, messages, tools, system=None, **kwargs):
        self.requests.append(
            {
                "messages": list(messages),
                "tools": list(tools),
                "system": system,
                "kwargs": dict(kwargs),
            }
        )
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def tool_result_message(self, results):
        return {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": r.tool_call_id,
                    "content": r.content,
                    "is_error": r.is_error,
                }
                for r in results
            ],
        }


class StreamingFakeProvider(FakeProvider):
    def chat_with_tools_streaming(
        self, model, messages, tools, on_text_delta, system=None, **kwargs
    ):
        resp = self.chat_with_tools(model, messages, tools, system=system, **kwargs)
        if resp.text:
            on_text_delta(resp.text)
        return resp


class TransientError(Exception):
    status_code = 529


def _usage(inp=100, out=10):
    return {"input_tokens": inp, "output_tokens": out}


def _tool_turn(name, inp, text=None, call_id="c1"):
    return ToolCallResponse(
        text=text,
        tool_calls=[ToolCall(id=call_id, name=name, input=inp)],
        stop_reason="tool_use",
        usage=_usage(),
        raw_assistant_message={
            "role": "assistant",
            "content": [{"type": "tool_use", "id": call_id, "name": name, "input": inp}],
        },
    )


def _answer(text, stop_reason="end_turn"):
    return ToolCallResponse(
        text=text,
        tool_calls=[],
        stop_reason=stop_reason,
        usage=_usage(),
        raw_assistant_message={
            "role": "assistant",
            "content": [{"type": "text", "text": text}],
        },
    )


def _dispatch(call):
    if call.input.get("url") == "https://broken.example":
        return ToolResult(call.id, "Error: HTTP 500 for https://broken.example")
    return ToolResult(call.id, f"content of {call.input.get('url') or call.input.get('query')}")


def _run(provider, **kwargs):
    events = []
    result = run_agent_loop(
        provider,
        model="m",
        system="SYS",
        messages=[{"role": "user", "content": "go"}],
        tool_specs=SPECS,
        dispatch=_dispatch,
        on_event=lambda name, payload: events.append((name, payload)),
        **kwargs,
    )
    return result, events


# ─────────────────────────────────────────────────────────────────────
# Wrap-up call: tools attached, tool use disabled
# ─────────────────────────────────────────────────────────────────────

def test_iteration_cap_wrapup_keeps_tools_and_disables_tool_choice():
    provider = FakeProvider(
        [
            _tool_turn("fetch_url", {"url": "https://a.example"}, text="Looking…"),
            _tool_turn("fetch_url", {"url": "https://b.example"}, call_id="c2"),
            _answer("Here is what I found."),
        ]
    )
    result, _ = _run(provider, max_iterations=2)

    assert result.stop == "max_iterations"
    assert result.answer == "Here is what I found."
    assert result.iterations == 2
    wrapup = provider.requests[-1]
    assert [t.name for t in wrapup["tools"]] == ["fetch_url", "web_search"]
    assert wrapup["kwargs"]["tool_choice"] == {"type": "none"}
    assert "Wrap-up" in wrapup["system"] and wrapup["system"].startswith("SYS")
    # The ordinary calls never carry tool_choice.
    assert all("tool_choice" not in r["kwargs"] for r in provider.requests[:-1])


def test_token_budget_wrapup_reports_real_iteration_count():
    provider = FakeProvider(
        [
            _tool_turn("fetch_url", {"url": "https://a.example"}),
            _tool_turn("fetch_url", {"url": "https://b.example"}, call_id="c2"),
            _answer("Budget answer."),
        ]
    )
    # 110 spent after call 1 (< 150), 220 after call 2 → wrap-up.
    result, _ = _run(provider, max_iterations=8, token_budget=150)

    assert result.stop == "budget_exceeded"
    assert result.answer == "Budget answer."
    assert result.iterations == 2
    assert provider.requests[-1]["kwargs"]["tool_choice"] == {"type": "none"}
    assert len(provider.requests) == 3


def test_should_stop_hook_forces_wrapup_with_its_label():
    calls = {"n": 0}

    def should_stop():
        calls["n"] += 1
        return "deadline" if calls["n"] >= 2 else None

    provider = FakeProvider(
        [
            _tool_turn("fetch_url", {"url": "https://a.example"}, text="Working"),
            _answer("Deadline answer."),
        ]
    )
    result, _ = _run(provider, max_iterations=8, should_stop=should_stop)

    assert result.stop == "deadline"
    assert result.answer == "Deadline answer."
    assert result.iterations == 1
    assert "time limit" in provider.requests[-1]["system"]


def test_wrapup_falls_back_to_last_text_when_both_wrapup_calls_fail():
    provider = FakeProvider(
        [
            _tool_turn("fetch_url", {"url": "https://a.example"}, text="I will check USPTO."),
            Exception("400 invalid_request"),  # tool_choice=none attempt
            Exception("400 invalid_request"),  # plain-tools attempt
        ]
    )
    result, _ = _run(provider, max_iterations=1)

    assert result.stop == "max_iterations"
    assert result.answer == "I will check USPTO."
    assert "tool_choice" not in provider.requests[-1]["kwargs"]


def test_wrapup_with_no_text_at_all_raises():
    provider = FakeProvider(
        [
            _tool_turn("fetch_url", {"url": "https://a.example"}),
            Exception("400 invalid_request"),
            Exception("400 invalid_request"),
        ]
    )
    with pytest.raises(Exception, match="invalid_request"):
        _run(provider, max_iterations=1)


# ─────────────────────────────────────────────────────────────────────
# Answer selection
# ─────────────────────────────────────────────────────────────────────

def test_whitespace_only_text_never_becomes_the_answer():
    provider = FakeProvider(
        [
            _tool_turn("fetch_url", {"url": "https://a.example"}, text="Let me check."),
            _answer("  \n\n  "),
        ]
    )
    result, _ = _run(provider)
    assert result.answer == "Let me check."
    assert result.stop == "answered"


def test_max_tokens_mid_tool_call_drops_the_truncated_turn_and_wraps_up():
    truncated = ToolCallResponse(
        text="Let me draft the plan.",
        tool_calls=[ToolCall(id="c1", name="propose_plan", input={"plan": {}})],
        stop_reason="max_tokens",
        usage=_usage(),
        raw_assistant_message={"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "propose_plan", "input": {}}]},
    )
    provider = FakeProvider([truncated, _answer("Here is the plan in prose.")])
    result, _ = _run(provider)

    assert result.stop == "max_tokens"
    assert result.answer == "Here is the plan in prose."
    assert result.iterations == 1
    wrapup = provider.requests[-1]
    # The half-generated tool_use turn is gone; the wrap-up continues from
    # the user's message with tools attached but disabled.
    assert [m["role"] for m in wrapup["messages"]] == ["user"]
    assert wrapup["kwargs"]["tool_choice"] == {"type": "none"}
    assert "output length limit" in wrapup["system"]
    assert result.tool_trace == []


def test_max_tokens_stop_is_reported():
    provider = FakeProvider([_answer("Truncated text", stop_reason="max_tokens")])
    result, _ = _run(provider)
    assert result.stop == "max_tokens"
    assert result.answer == "Truncated text"


# ─────────────────────────────────────────────────────────────────────
# Transient provider errors
# ─────────────────────────────────────────────────────────────────────

def test_transient_error_is_retried(monkeypatch):
    monkeypatch.setattr(agent_mod, "_RETRY_DELAYS", (0.0,))
    provider = StreamingFakeProvider([TransientError("overloaded"), _answer("ok")])
    result, events = _run(provider)

    assert result.answer == "ok"
    assert len(provider.requests) == 2
    retries = [p for n, p in events if n == "retry"]
    assert retries and retries[0]["attempt"] == 1


def test_transient_error_after_streamed_text_is_not_retried(monkeypatch):
    monkeypatch.setattr(agent_mod, "_RETRY_DELAYS", (0.0,))

    class Chatty(StreamingFakeProvider):
        def chat_with_tools_streaming(
            self, model, messages, tools, on_text_delta, system=None, **kwargs
        ):
            on_text_delta("partial ")
            return super().chat_with_tools_streaming(
                model, messages, tools, on_text_delta, system=system, **kwargs
            )

    provider = Chatty([TransientError("overloaded"), _answer("never")])
    with pytest.raises(TransientError):
        _run(provider)
    assert len(provider.requests) == 1


def test_non_transient_error_propagates_without_retry(monkeypatch):
    monkeypatch.setattr(agent_mod, "_RETRY_DELAYS", (0.0,))
    provider = FakeProvider([ValueError("boom"), _answer("never")])
    with pytest.raises(ValueError):
        _run(provider)
    assert len(provider.requests) == 1


# ─────────────────────────────────────────────────────────────────────
# Tool events + trace
# ─────────────────────────────────────────────────────────────────────

def test_tool_preview_surfaces_url_source_and_plan_title():
    assert _tool_preview(ToolCall("1", "fetch_url", {"url": "https://x.example/p"})) == (
        "https://x.example/p"
    )
    assert _tool_preview(ToolCall("1", "web_search", {"query": "uspto"})) == "uspto"
    assert _tool_preview(ToolCall("1", "query_open_dataset", {"source": "arxiv", "q": 1})) == "arxiv"
    assert _tool_preview(ToolCall("1", "propose_plan", {"plan": {"title": "USPTO 2026"}})) == (
        "USPTO 2026"
    )
    assert _tool_preview(ToolCall("1", "list_collectors", {})) == ""


def test_tool_events_and_trace_carry_preview_and_outcome():
    provider = StreamingFakeProvider(
        [
            _tool_turn("fetch_url", {"url": "https://broken.example"}),
            _tool_turn("fetch_url", {"url": "https://ok.example"}, call_id="c2"),
            _answer("done"),
        ]
    )
    result, events = _run(provider)

    starts = [p for n, p in events if n == "tool_start"]
    ends = [p for n, p in events if n == "tool_end"]
    assert [s["preview"] for s in starts] == ["https://broken.example", "https://ok.example"]
    assert [e["ok"] for e in ends] == [False, True]
    assert ends[0]["preview"] == "https://broken.example"
    assert ends[1]["result_preview"].startswith("content of https://ok.example")

    assert [t["ok"] for t in result.tool_trace] == [False, True]
    assert result.tool_trace[1]["result_preview"].startswith("content of")
    assert result.tool_trace[0]["input"] == {"url": "https://broken.example"}
