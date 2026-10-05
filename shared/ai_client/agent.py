"""Provider-agnostic agentic tool-use loop (ADR-061, docs/spec-agentic-qa.md).

`run_agent_loop` drives any provider that implements `chat_with_tools` /
`tool_result_message`: it calls the model, dispatches the tool calls the
model requests, feeds results back, and repeats until the model answers,
the iteration cap is hit, the token budget is exhausted, or the caller's
`should_stop` hook asks for a wrap-up. The loop is generic — it knows
nothing about which tools exist or which provider runs; the caller supplies
the tool specs and a dispatch function.

Wrap-up contract: when the loop has to cut the model off (cap, budget,
deadline) it makes ONE more call with the tool definitions still attached
but tool use disabled (`tool_choice: none`) and a wrap-up note in the
system prompt. The tool definitions must stay on that request: a
transcript holding `tool_use` / `tool_result` blocks is rejected by the
Anthropic Messages API when the request defines no tools, which used to
turn every capped turn into a 400 error instead of an answer.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .tools import ToolCall, ToolResult, ToolSpec
from .providers.base import BaseAIProvider
from ..utils.logging import get_logger

logger = get_logger()

ToolEventCallback = Optional[Callable[[str, Dict[str, Any]], None]]

# Keys whose value best identifies a tool call to a human watching the
# stream ("reading https://…", "searching the web for …"). Order matters:
# the first present key wins.
_PREVIEW_KEYS = ("query", "url", "id", "title", "field", "source", "provider")
_PREVIEW_CHARS = 200
_RESULT_PREVIEW_CHARS = 240


def _tool_preview(call: ToolCall) -> str:
    """First meaningful argument from a tool call, truncated."""
    inp = call.input or {}
    for key in _PREVIEW_KEYS:
        value = inp.get(key)
        if value not in (None, ""):
            return str(value)[:_PREVIEW_CHARS]
    plan = inp.get("plan")
    if isinstance(plan, dict) and plan.get("title"):
        return str(plan["title"])[:_PREVIEW_CHARS]
    return ""


# Default guardrails. The caller can override per-invocation.
DEFAULT_MAX_ITERATIONS = 8

ToolDispatch = Callable[[ToolCall], ToolResult]

_USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)

# Provider failures worth one more try before the turn is abandoned:
# rate limits, overload, gateway hiccups, dropped connections. Matched on
# the SDK exception's HTTP status (anthropic.APIStatusError.status_code)
# or, for connection-level errors that carry none, on the class name.
_TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}
_TRANSIENT_NAMES = (
    "RateLimit",
    "Overloaded",
    "APIConnection",
    "Timeout",
    "InternalServer",
    "ServiceUnavailable",
)
# Error `type`s the Anthropic API reports in an error body — including
# the mid-stream `error` events the SDK raises as a bare APIError with no
# HTTP status (overloaded_error is the common one).
_TRANSIENT_ERROR_TYPES = {
    "overloaded_error",
    "rate_limit_error",
    "api_error",
    "timeout_error",
}
# Backoff between attempts; tests shrink this to zero.
_RETRY_DELAYS = (2.0, 6.0)

_WRAP_UP_NOTE = (
    "\n\n[Wrap-up: {reason}. Answer the user now from what you have already "
    "gathered — do not call any more tools. Say plainly what you could and "
    "could not establish, and what the next step would be.]"
)
_STOP_REASONS = {
    "max_iterations": "the tool-call limit for this turn has been reached",
    "budget_exceeded": "the token budget for this turn has been reached",
    "deadline": "the time limit for this turn has been reached",
    "max_tokens": "the output length limit cut off a tool call",
}


def _provider_error_type(exc: BaseException) -> Optional[str]:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and isinstance(err.get("type"), str):
            return err["type"]
        if isinstance(body.get("type"), str):
            return body["type"]
    return None


def is_transient_provider_error(exc: BaseException) -> bool:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        if status in _TRANSIENT_STATUS:
            return True
        if 400 <= status < 500:
            return False  # a definite client-side rejection
    if _provider_error_type(exc) in _TRANSIENT_ERROR_TYPES:
        return True
    name = type(exc).__name__
    if any(marker in name for marker in _TRANSIENT_NAMES):
        return True
    return "overloaded" in str(exc).lower()


@dataclass
class AgentResult:
    answer: str
    tool_trace: List[Dict[str, Any]] = field(default_factory=list)
    iterations: int = 0
    usage: Dict[str, int] = field(default_factory=dict)
    # "answered" | "max_tokens" | "max_iterations" | "budget_exceeded" |
    # any label returned by the caller's should_stop hook (e.g. "deadline").
    stop: str = "answered"


def _accumulate(total: Dict[str, int], usage: Dict[str, int]) -> None:
    for k in _USAGE_KEYS:
        total[k] = total.get(k, 0) + int(usage.get(k, 0) or 0)


def _call_model(
    provider: BaseAIProvider,
    model: str,
    system: Optional[str],
    messages: List[Dict[str, Any]],
    tool_specs: List[ToolSpec],
    on_event: ToolEventCallback,
    **model_kwargs,
):
    """One model call — streaming when the provider can and an event sink
    exists. Transient provider errors are retried with backoff, but never
    once text has already streamed to the sink (a retry would duplicate
    it on the wire); those propagate for the caller to surface."""
    streamed = {"chars": 0}

    def _delta(chunk: str) -> None:
        streamed["chars"] += len(chunk)
        on_event("text_delta", {"chunk": chunk})

    attempt = 0
    while True:
        try:
            if on_event and hasattr(provider, "chat_with_tools_streaming"):
                return provider.chat_with_tools_streaming(
                    model, messages, tool_specs,
                    on_text_delta=_delta, system=system, **model_kwargs
                )
            return provider.chat_with_tools(
                model, messages, tool_specs, system=system, **model_kwargs
            )
        except Exception as exc:
            if (
                attempt >= len(_RETRY_DELAYS)
                or streamed["chars"]
                or not is_transient_provider_error(exc)
            ):
                raise
            delay = _RETRY_DELAYS[attempt]
            attempt += 1
            logger.warning(
                f"[agent] transient provider error "
                f"({type(exc).__name__}: {str(exc)[:200]}); "
                f"retry {attempt}/{len(_RETRY_DELAYS)} in {delay}s"
            )
            if on_event:
                on_event(
                    "retry",
                    {
                        "attempt": attempt,
                        "delay_seconds": delay,
                        "reason": str(exc)[:200],
                    },
                )
            if delay:
                time.sleep(delay)


def run_agent_loop(
    provider: BaseAIProvider,
    model: str,
    system: Optional[str],
    messages: List[Dict[str, Any]],
    tool_specs: List[ToolSpec],
    dispatch: ToolDispatch,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    token_budget: Optional[int] = None,
    max_parallel_tools: int = 4,
    on_event: ToolEventCallback = None,
    should_stop: Optional[Callable[[], Optional[str]]] = None,
    **model_kwargs,
) -> AgentResult:
    """Run the loop. `messages` is mutated in place (the running transcript).

    `on_event`, if provided, is called from worker threads when parallel tool
    dispatch is active (N>1 tool calls in one turn). The callback must be
    thread-safe (e.g. queue.SimpleQueue.put). If it mutates shared state,
    the caller is responsible for synchronisation. Events: tool_start
    {name, preview}, tool_end {name, preview, result_preview, ok},
    text_delta {chunk}, retry {attempt, delay_seconds, reason}.

    `token_budget` caps the cumulative input+output tokens billed across
    the turn's model calls (every call re-sends the whole transcript, so
    long tool results drain it quickly); `should_stop` is polled before
    each model call and may return a stop label to request a wrap-up
    (deadlines, cancellation). Both end with one tool-free wrap-up call.
    """
    if not provider.supports_tool_use():
        raise NotImplementedError(
            f"{provider.provider_name} does not support agentic tool use"
        )

    total: Dict[str, int] = {k: 0 for k in _USAGE_KEYS}
    trace: List[Dict[str, Any]] = []
    last_text: Optional[str] = None

    for i in range(max_iterations):
        requested_stop = should_stop() if should_stop else None
        if requested_stop:
            return _force_final_answer(
                provider, model, system, messages, total, trace,
                last_text, requested_stop, i, tool_specs,
                on_event=on_event, **model_kwargs
            )

        resp = _call_model(
            provider, model, system, messages, tool_specs, on_event, **model_kwargs
        )
        _accumulate(total, resp.usage)
        messages.append(resp.raw_assistant_message)
        # Whitespace-only text (a newline before a tool call) is not an
        # answer; keep the last text that says something.
        if resp.text and resp.text.strip():
            last_text = resp.text

        if resp.stop_reason == "max_tokens" and resp.tool_calls:
            # The output limit cut a tool call in half: its input is
            # truncated and there is no result to hand back, so the
            # transcript cannot continue from this assistant turn. Drop it
            # and wrap up from what came before.
            messages.pop()
            return _force_final_answer(
                provider, model, system, messages, total, trace,
                last_text, "max_tokens", i + 1, tool_specs,
                on_event=on_event, **model_kwargs
            )

        if resp.stop_reason != "tool_use" or not resp.tool_calls:
            answer = (last_text or "").strip()
            # Non-streaming fallback: fire a single text_delta so SSE clients
            # get the answer even when chat_with_tools_streaming isn't available.
            if on_event and answer and not hasattr(provider, "chat_with_tools_streaming"):
                on_event("text_delta", {"chunk": answer})
            return AgentResult(
                answer=answer,
                tool_trace=trace,
                iterations=i + 1,
                usage=total,
                stop="max_tokens" if resp.stop_reason == "max_tokens" else "answered",
            )

        # Execute every requested tool, then hand all results back at once.
        # Fan-out with ThreadPoolExecutor when the model requests multiple tools
        # in one turn — each handler is I/O-bound (DB + embeddings), so threads help.
        calls = resp.tool_calls
        _trace_lock = threading.Lock()

        def _run_one(call: ToolCall, _lock: threading.Lock = _trace_lock) -> ToolResult:
            entry: Dict[str, Any] = {"name": call.name, "input": call.input}
            with _lock:
                trace.append(entry)
            preview = _tool_preview(call)
            if on_event:
                on_event("tool_start", {"name": call.name, "preview": preview})
            try:
                result = dispatch(call)
            except Exception as exc:
                logger.error(f"[agent] tool '{call.name}' raised: {exc}")
                result = ToolResult(
                    call.id, f"Error executing {call.name}: {exc}", is_error=True
                )
            content = result.content or ""
            # Handlers report soft failures as "Error: …" strings the model
            # can read; treat those as not-ok for the audit trail too.
            ok = not result.is_error and not content.lstrip().startswith("Error")
            with _lock:
                entry["ok"] = ok
                entry["result_preview"] = content[:_RESULT_PREVIEW_CHARS]
            if on_event:
                on_event(
                    "tool_end",
                    {
                        "name": call.name,
                        "preview": preview,
                        "result_preview": content[:_RESULT_PREVIEW_CHARS],
                        "ok": ok,
                    },
                )
            return result

        if len(calls) > 1 and max_parallel_tools > 1:
            with ThreadPoolExecutor(max_workers=min(len(calls), max_parallel_tools)) as ex:
                results: List[ToolResult] = list(ex.map(_run_one, calls))
        else:
            results = [_run_one(c) for c in calls]

        messages.append(provider.tool_result_message(results))

        spent = total["input_tokens"] + total["output_tokens"]
        if token_budget is not None and spent >= token_budget:
            return _force_final_answer(
                provider, model, system, messages, total, trace,
                last_text, "budget_exceeded", i + 1, tool_specs,
                on_event=on_event, **model_kwargs
            )

    # Iteration cap reached with a tool call still pending — force one
    # tool-free answer. messages currently ends with a tool_result user turn,
    # so a no-tools completion is valid.
    return _force_final_answer(
        provider, model, system, messages, total, trace,
        last_text, "max_iterations", max_iterations, tool_specs,
        on_event=on_event, **model_kwargs
    )


def _force_final_answer(
    provider, model, system, messages, total, trace, last_text, stop,
    iterations, tool_specs, on_event=None, **model_kwargs,
) -> AgentResult:
    """One final completion with tool use disabled, forcing the model to
    answer from what it has gathered rather than calling another tool.

    The tool definitions stay attached (the transcript references them);
    `tool_choice: none` is what stops the model from using them. If the
    provider rejects `tool_choice`, retry once with tools merely
    available; if that fails too, the last text the model produced is a
    better answer than an error, so it is returned when there is one."""
    reason = _STOP_REASONS.get(stop, stop)
    final_system = (system or "") + _WRAP_UP_NOTE.format(reason=reason)

    def _attempt(**extra):
        kwargs = dict(model_kwargs)
        kwargs.update(extra)
        return _call_model(
            provider, model, final_system, messages, tool_specs, on_event, **kwargs
        )

    try:
        final = _attempt(tool_choice={"type": "none"})
    except Exception as exc:
        logger.warning(
            f"[agent] wrap-up call with tool_choice=none failed "
            f"({type(exc).__name__}: {str(exc)[:200]}); retrying without it"
        )
        try:
            final = _attempt()
        except Exception as exc2:
            if last_text and last_text.strip():
                logger.error(
                    f"[agent] wrap-up call failed twice; returning the last "
                    f"streamed text ({type(exc2).__name__}: {str(exc2)[:200]})"
                )
                return AgentResult(
                    answer=last_text.strip(),
                    tool_trace=trace,
                    iterations=iterations,
                    usage=total,
                    stop=stop,
                )
            raise
    _accumulate(total, final.usage)
    messages.append(final.raw_assistant_message)
    answer = (final.text or "").strip() or (last_text or "").strip()
    if on_event and answer and not hasattr(provider, "chat_with_tools_streaming"):
        on_event("text_delta", {"chunk": answer})
    return AgentResult(
        answer=answer,
        tool_trace=trace,
        iterations=iterations,
        usage=total,
        stop=stop,
    )
