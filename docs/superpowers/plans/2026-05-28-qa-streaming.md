# QA Streaming + Tool-Activity UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the blocking `/qa-agent` wait with SSE streaming so users see live tool-activity badges and streaming text, add parallel tool dispatch to reduce actual latency, then merge all changes to `dev`.

**Architecture:** A thread+queue bridge in `agentic_qa_stream.py` runs `run_agentic_qa` in a background thread and pipes `on_event` callbacks into a generator that yields SSE frames. The frontend replaces its `fetch`→`json()` call with a streaming reader that updates a tool-activity badge and a streaming text bubble in real time.

**Tech Stack:** Python `threading` + `queue.SimpleQueue`, FastAPI `StreamingResponse`, Anthropic SDK `messages.stream()`, React `useState` + `ReadableStream` API, TypeScript

---

## File Map

| File | Change |
|---|---|
| `shared/ai_client/agent.py` | Add `on_event` callback param; `_tool_preview` helper; `chat_with_tools_streaming` when available; parallel dispatch via `ThreadPoolExecutor` |
| `shared/ai_client/providers/anthropic_provider.py` | Add `chat_with_tools_streaming` method using `client.messages.stream()` |
| `app_server/agentic_qa.py` | Add `on_event` param to `run_agentic_qa`; `threading.Lock` on `cited`/`ui_actions` in `build_qa_tools` |
| `app_server/agentic_qa_stream.py` | **New** — SSE generator (thread + queue) |
| `app_server/main.py` | Add `StreamingResponse` import; new `POST /dataset/{id}/qa-agent-stream` route |
| `client/src/components/Qa/utils.ts` | Replace `fetch`→`json()` with SSE reader + same fallback chain |
| `client/src/components/Qa/index.tsx` | `streamingText`, `activeToolName`, `isGenerating` state; tool badge; streaming bubble |
| `client/src/components/Qa/Qa.module.css` | Add `.toolActivityBadge` |

---

## Task 1: Merge origin/dev into dev

**Files:** none (git only)

- [ ] **Step 1: Merge**

```bash
git merge origin/dev --no-edit
```

Expected: merge commit created. If conflicts, they'll be in docs files only (your branch added docs that dev doesn't have). Accept both sides.

- [ ] **Step 2: Verify the agentic files are present**

```bash
ls app_server/agentic_qa.py shared/ai_client/agent.py
```

Expected: both paths print without error.

- [ ] **Step 3: Commit merge if not auto-committed**

```bash
git status
```

If merge is complete, no action needed. If in a conflict state, resolve and: `git commit -m "merge: pull origin/dev into dev"`

---

## Task 2: Add `on_event`, `_tool_preview`, and parallel dispatch to `agent.py`

**Files:**
- Modify: `shared/ai_client/agent.py`

- [ ] **Step 1: Add `ToolEventCallback` type alias and `_tool_preview` helper**

After the existing imports at the top of `shared/ai_client/agent.py`, add:

```python
import threading
from concurrent.futures import ThreadPoolExecutor

ToolEventCallback = Optional[Callable[[str, Dict[str, Any]], None]]


def _tool_preview(call: ToolCall) -> str:
    """First meaningful argument from a tool call, truncated to 80 chars."""
    inp = call.input or {}
    for key in ("query", "id", "title", "field"):
        if key in inp:
            val = str(inp[key])
            return val[:80]
    return ""
```

- [ ] **Step 2: Add `on_event` parameter to `run_agent_loop` signature**

Change the function signature from:

```python
def run_agent_loop(
    provider: BaseAIProvider,
    model: str,
    system: Optional[str],
    messages: List[Dict[str, Any]],
    tool_specs: List[ToolSpec],
    dispatch: ToolDispatch,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    token_budget: Optional[int] = None,
    **model_kwargs,
) -> AgentResult:
```

To:

```python
def run_agent_loop(
    provider: BaseAIProvider,
    model: str,
    system: Optional[str],
    messages: List[Dict[str, Any]],
    tool_specs: List[ToolSpec],
    dispatch: ToolDispatch,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    token_budget: Optional[int] = None,
    on_event: ToolEventCallback = None,
    **model_kwargs,
) -> AgentResult:
```

- [ ] **Step 3: Replace the tool dispatch block with parallel-capable, event-firing version**

Find the block inside the loop that reads:

```python
        # Execute every requested tool, then hand all results back at once.
        results: List[ToolResult] = []
        for call in resp.tool_calls:
            trace.append({"name": call.name, "input": call.input})
            try:
                results.append(dispatch(call))
            except Exception as exc:  # surface tool errors to the model, don't crash the loop
                logger.error(f"[agent] tool '{call.name}' raised: {exc}")
                results.append(
                    ToolResult(call.id, f"Error executing {call.name}: {exc}", is_error=True)
                )
        messages.append(provider.tool_result_message(results))
```

Replace it with:

```python
        # Execute every requested tool, then hand all results back at once.
        # Fan-out with ThreadPoolExecutor when the model requests multiple tools
        # in one turn — each handler is I/O-bound (DB + embeddings), so threads help.
        calls = resp.tool_calls
        _trace_lock = threading.Lock()

        def _run_one(call: ToolCall) -> ToolResult:
            with _trace_lock:
                trace.append({"name": call.name, "input": call.input})
            if on_event:
                on_event("tool_start", {"name": call.name, "preview": _tool_preview(call)})
            try:
                result = dispatch(call)
            except Exception as exc:
                logger.error(f"[agent] tool '{call.name}' raised: {exc}")
                result = ToolResult(
                    call.id, f"Error executing {call.name}: {exc}", is_error=True
                )
            if on_event:
                on_event("tool_end", {"name": call.name, "result_preview": result.content[:120]})
            return result

        if len(calls) > 1:
            with ThreadPoolExecutor(max_workers=min(len(calls), 4)) as ex:
                results: List[ToolResult] = list(ex.map(_run_one, calls))
        else:
            results = [_run_one(c) for c in calls]

        messages.append(provider.tool_result_message(results))
```

- [ ] **Step 4: Add streaming text support in the final-answer branch**

Find the block:

```python
        if resp.stop_reason != "tool_use":
            return AgentResult(
                answer=last_text or "",
                tool_trace=trace,
                iterations=i + 1,
                usage=total,
                stop="answered",
            )
```

Replace with:

```python
        if resp.stop_reason != "tool_use":
            answer = last_text or ""
            if on_event and answer:
                on_event("text_delta", {"chunk": answer})
            return AgentResult(
                answer=answer,
                tool_trace=trace,
                iterations=i + 1,
                usage=total,
                stop="answered",
            )
```

- [ ] **Step 5: Also update `_force_final_answer` to fire text_delta**

Find `_force_final_answer`:

```python
def _force_final_answer(
    provider, model, system, messages, total, trace, last_text, stop,
    iterations, **model_kwargs,
) -> AgentResult:
    """One final completion with no tools available..."""
    final = provider.chat_with_tools(
        model, messages, tool_specs=[], system=system, **model_kwargs
    )
    _accumulate(total, final.usage)
    return AgentResult(
        answer=final.text or last_text or "",
        tool_trace=trace,
        iterations=iterations,
        usage=total,
        stop=stop,
    )
```

Replace with:

```python
def _force_final_answer(
    provider, model, system, messages, total, trace, last_text, stop,
    iterations, on_event=None, **model_kwargs,
) -> AgentResult:
    """One final completion with no tools available..."""
    final = provider.chat_with_tools(
        model, messages, tool_specs=[], system=system, **model_kwargs
    )
    _accumulate(total, final.usage)
    answer = final.text or last_text or ""
    if on_event and answer:
        on_event("text_delta", {"chunk": answer})
    return AgentResult(
        answer=answer,
        tool_trace=trace,
        iterations=iterations,
        usage=total,
        stop=stop,
    )
```

Also update the two call sites of `_force_final_answer` inside `run_agent_loop` to pass `on_event=on_event`:

```python
    return _force_final_answer(
        provider, model, system, messages, total, trace,
        last_text, "budget_exceeded", max_iterations, on_event=on_event, **model_kwargs
    )
```

and:

```python
    return _force_final_answer(
        provider, model, system, messages, total, trace,
        last_text, "max_iterations", max_iterations, on_event=on_event, **model_kwargs
    )
```

- [ ] **Step 6: Smoke-test the import**

```bash
cd /path/to/repo && python -c "from shared.ai_client.agent import run_agent_loop; print('ok')"
```

Expected: `ok`

- [ ] **Step 7: Commit**

```bash
git add shared/ai_client/agent.py
git commit -m "feat: add on_event callback and parallel tool dispatch to agent loop"
```

---

## Task 3: Add `chat_with_tools_streaming` to `AnthropicProvider`

**Files:**
- Modify: `shared/ai_client/providers/anthropic_provider.py`

The Anthropic SDK supports `client.messages.stream()` which yields text deltas in real time. We add a new method that fires an `on_text_delta` callback per chunk. The existing `chat_with_tools` is not changed.

- [ ] **Step 1: Add the new method after `tool_result_message`**

Open `shared/ai_client/providers/anthropic_provider.py`. After the `tool_result_message` method (around line 274), add:

```python
    def chat_with_tools_streaming(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: List["ToolSpec"],
        on_text_delta: Callable[[str], None],
        system: Optional[str] = None,
        **kwargs,
    ) -> "ToolCallResponse":
        """Like chat_with_tools but streams text deltas via on_text_delta.

        For tool-use turns, the model emits no text, so on_text_delta is never
        called. For the final-answer turn, on_text_delta receives each chunk as
        it arrives. Returns the same ToolCallResponse shape as chat_with_tools.
        """
        from ..tools import ToolCall, ToolResult, ToolCallResponse  # already imported at module level, but safe to re-import
        client = self._get_sdk_client()
        system_text, api_messages = self._split_system(messages, system)

        tool_params: List[Dict[str, Any]] = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in tools
        ]
        if tool_params:
            tool_params[-1]["cache_control"] = {"type": "ephemeral"}

        request: Dict[str, Any] = {
            "model": model,
            "max_tokens": kwargs.pop("max_tokens", 4096),
            "messages": api_messages,
        }
        if tool_params:
            request["tools"] = tool_params
        if system_text:
            request["system"] = [
                {"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}
            ]
        for passthrough in ("temperature", "thinking", "output_config", "tool_choice"):
            if passthrough in kwargs:
                request[passthrough] = kwargs[passthrough]

        with client.messages.stream(**request) as stream:
            for chunk in stream.text_stream:
                on_text_delta(chunk)
            final = stream.get_final_message()

        text_parts = [b.text for b in final.content if b.type == "text"]
        tool_calls = [
            ToolCall(id=b.id, name=b.name, input=dict(b.input))
            for b in final.content
            if b.type == "tool_use"
        ]
        usage = {
            "input_tokens": final.usage.input_tokens,
            "output_tokens": final.usage.output_tokens,
            "cache_read_input_tokens": getattr(final.usage, "cache_read_input_tokens", 0) or 0,
            "cache_creation_input_tokens": getattr(final.usage, "cache_creation_input_tokens", 0) or 0,
        }
        return ToolCallResponse(
            text="".join(text_parts) or None,
            tool_calls=tool_calls,
            stop_reason=final.stop_reason,
            usage=usage,
            raw_assistant_message={
                "role": "assistant",
                "content": [b.model_dump(exclude_none=True) for b in final.content],
            },
        )
```

You also need `Callable` in the import at the top of the file. Check if it's already there:

```bash
grep "Callable" shared/ai_client/providers/anthropic_provider.py
```

If not present, add `Callable` to the `from typing import` line.

- [ ] **Step 2: Wire `chat_with_tools_streaming` into `run_agent_loop`**

Back in `shared/ai_client/agent.py`, replace the single `resp = provider.chat_with_tools(...)` line inside the for loop with:

```python
        if on_event and hasattr(provider, "chat_with_tools_streaming"):
            resp = provider.chat_with_tools_streaming(
                model, messages, tool_specs,
                on_text_delta=lambda chunk: on_event("text_delta", {"chunk": chunk}),
                system=system, **model_kwargs
            )
        else:
            resp = provider.chat_with_tools(
                model, messages, tool_specs, system=system, **model_kwargs
            )
```

> Note: When `stop_reason == "tool_use"` (intermediate turns), `on_text_delta` never fires because Claude emits no text before tool calls. When `stop_reason == "end_turn"` (final answer), chunks arrive and fire `text_delta` events. The `if resp.stop_reason != "tool_use"` block that fires a single `text_delta` (Task 2 Step 4) now becomes redundant for the streaming path — remove that `on_event` call from the `answered` branch since the streaming already covered it:

```python
        if resp.stop_reason != "tool_use":
            answer = last_text or ""
            # streaming path already fired text_deltas; non-streaming path fires one here
            if on_event and answer and not hasattr(provider, "chat_with_tools_streaming"):
                on_event("text_delta", {"chunk": answer})
            return AgentResult(
                answer=answer,
                tool_trace=trace,
                iterations=i + 1,
                usage=total,
                stop="answered",
            )
```

- [ ] **Step 3: Smoke-test the import**

```bash
python -c "from shared.ai_client.providers.anthropic_provider import AnthropicProvider; p = AnthropicProvider(); print(hasattr(p, 'chat_with_tools_streaming'))"
```

Expected: `True`

- [ ] **Step 4: Commit**

```bash
git add shared/ai_client/providers/anthropic_provider.py shared/ai_client/agent.py
git commit -m "feat: stream final-answer text deltas via AnthropicProvider.chat_with_tools_streaming"
```

---

## Task 4: Add `on_event` passthrough and thread locks to `agentic_qa.py`

**Files:**
- Modify: `app_server/agentic_qa.py`

The parallel dispatch in Task 2 calls `dispatch(call)` from multiple threads. The `dispatch` closure inside `build_qa_tools` mutates `cited` (a `set`) and `ui_actions` (a `list`) — both need a lock.

- [ ] **Step 1: Add lock to `build_qa_tools`**

At the top of `agentic_qa.py` add `import threading` if not already present.

Inside `build_qa_tools`, right after the lines:

```python
    cited: Set[int] = set()
    ui_actions: List[Dict[str, Any]] = []
    caps_cache: Dict[str, Any] = {}
```

Add:

```python
    _lock = threading.Lock()
```

Then wrap every `cited.add(...)` call in `build_qa_tools` with the lock. There are several in `list_documents`, `search_documents`, `read_document`, and `rank_documents_by_field`. For each one, change:

```python
            cited.add(oid)
```

to:

```python
            with _lock:
                cited.add(oid)
```

And for `ui_actions.append(...)` calls (in `set_timeline_range`, `set_color_by`, `set_size_by`), change each:

```python
        ui_actions.append({...})
```

to:

```python
        with _lock:
            ui_actions.append({...})
```

- [ ] **Step 2: Add `on_event` parameter to `run_agentic_qa`**

Change the signature from:

```python
def run_agentic_qa(
    dataset_id: int,
    query: str,
    chat_history: List[Dict[str, str]],
    session: Session,
    model: Optional[str] = None,
    max_iterations: int = MAX_ITERATIONS,
    token_budget: Optional[int] = TOKEN_BUDGET,
) -> Tuple[AgentResult, List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], str]:
```

To:

```python
def run_agentic_qa(
    dataset_id: int,
    query: str,
    chat_history: List[Dict[str, str]],
    session: Session,
    model: Optional[str] = None,
    max_iterations: int = MAX_ITERATIONS,
    token_budget: Optional[int] = TOKEN_BUDGET,
    on_event: Optional[Any] = None,
) -> Tuple[AgentResult, List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], str]:
```

- [ ] **Step 3: Pass `on_event` to `run_agent_loop`**

Inside `run_agentic_qa`, find:

```python
    result = run_agent_loop(
        provider,
        resolved_model,
        SYSTEM_PROMPT,
        messages,
        specs,
        dispatch,
        max_iterations=max_iterations,
        token_budget=token_budget,
    )
```

Replace with:

```python
    result = run_agent_loop(
        provider,
        resolved_model,
        SYSTEM_PROMPT,
        messages,
        specs,
        dispatch,
        max_iterations=max_iterations,
        token_budget=token_budget,
        on_event=on_event,
    )
```

- [ ] **Step 4: Verify import for `Any` type**

```bash
grep "from typing import" app_server/agentic_qa.py | head -3
```

`Any` should already be imported. If not, add it.

- [ ] **Step 5: Commit**

```bash
git add app_server/agentic_qa.py
git commit -m "feat: add on_event passthrough and thread locks to agentic_qa"
```

---

## Task 5: Create `agentic_qa_stream.py` (SSE generator)

**Files:**
- Create: `app_server/agentic_qa_stream.py`

This file is the bridge between the synchronous `run_agentic_qa` and the FastAPI `StreamingResponse`. A background thread runs the agent loop and pushes named events onto a `queue.SimpleQueue`. The generator drains the queue and yields SSE-formatted strings.

- [ ] **Step 1: Create the file**

```python
"""SSE generator for agentic Q&A (streaming version of /qa-agent).

Runs run_agentic_qa in a background thread and pipes its on_event callbacks
into a generator that yields text/event-stream frames. See
docs/superpowers/specs/2026-05-28-qa-streaming-design.md.
"""
from __future__ import annotations

import json
import queue
import threading
from typing import Any, Dict, Generator, List, Optional

from sqlalchemy.orm import Session

from shared.utils.logging import get_logger

logger = get_logger()

_SENTINEL = object()


def _sse(name: str, payload: Dict[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(payload)}\n\n"


def stream_agentic_qa(
    dataset_id: int,
    query: str,
    chat_history: List[Dict[str, str]],
    session: Session,
) -> Generator[str, None, None]:
    """Yield SSE frames for one agentic Q&A turn.

    Events emitted:
      tool_start  {name, preview}
      tool_end    {name, result_preview}
      text_delta  {chunk}
      done        {generated_answer, citations, topic_refs, ui_actions,
                   cited_object_ids, top_object_ids, model_id, stop,
                   iterations, usage}
      error       {message, status?}
    """
    event_q: queue.SimpleQueue = queue.SimpleQueue()

    def on_event(name: str, payload: Dict[str, Any]) -> None:
        event_q.put((name, payload))

    def _run() -> None:
        try:
            from agentic_qa import run_agentic_qa  # same import style as main.py
            result, citations, topic_refs, ui_actions, model_id = run_agentic_qa(
                dataset_id=dataset_id,
                query=query,
                chat_history=chat_history,
                session=session,
                on_event=on_event,
            )
            cited_object_ids = [c["object_id"] for c in citations]
            event_q.put((
                "done",
                {
                    "generated_answer": result.answer,
                    "citations": citations,
                    "topic_refs": topic_refs,
                    "ui_actions": ui_actions,
                    "cited_object_ids": cited_object_ids,
                    "top_object_ids": cited_object_ids,
                    "model_id": model_id,
                    "stop": result.stop,
                    "iterations": result.iterations,
                    "usage": result.usage,
                    "sources": [],  # agentic path has citations; sources field kept for type compat
                },
            ))
        except NotImplementedError as exc:
            event_q.put(("error", {"message": str(exc), "status": 501}))
        except Exception as exc:
            logger.error(f"[qa-stream] dataset {dataset_id}: {exc}")
            event_q.put(("error", {"message": str(exc)}))
        finally:
            event_q.put(_SENTINEL)

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()

    while True:
        item = event_q.get()
        if item is _SENTINEL:
            break
        name, payload = item
        yield _sse(name, payload)

    worker.join(timeout=10)
```

- [ ] **Step 2: Smoke-test the import**

```bash
cd app_server && python -c "from agentic_qa_stream import stream_agentic_qa; print('ok')"
```

Expected: `ok`

- [ ] **Step 3: Commit**

```bash
git add app_server/agentic_qa_stream.py
git commit -m "feat: add SSE generator for agentic QA streaming"
```

---

## Task 6: Add `/qa-agent-stream` endpoint to `main.py`

**Files:**
- Modify: `app_server/main.py`

- [ ] **Step 1: Add `StreamingResponse` to the fastapi.responses import**

Find the line:

```python
from fastapi.responses import FileResponse, JSONResponse
```

Change to:

```python
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
```

- [ ] **Step 2: Add the new endpoint right after the existing `/qa-agent` route**

Find the end of the `qa_agent` function (ends around `raise HTTPException(status_code=500, ...)`). After the closing of that function, add:

```python
@app.post("/dataset/{id}/qa-agent-stream")
def qa_agent_stream(
    id: int,
    query: QASearchRequest,
    current_user = Depends(get_current_user),
    session: Session = Depends(get_database)
):
    """Streaming variant of /qa-agent — returns text/event-stream SSE.

    Events: tool_start, tool_end, text_delta, done, error.
    Returns 501 if the configured provider doesn't support tool use, so
    the client can fall back to the blocking /qa-agent endpoint.
    """
    try:
        from agentic_qa_stream import stream_agentic_qa
        from agentic_qa import run_agentic_qa as _check  # import to trigger 501 early if needed
        from shared.ai_client import get_chat_client
        provider = get_chat_client()
        if not provider.supports_tool_use():
            raise HTTPException(status_code=501, detail=(
                f"Provider '{provider.provider_name}' does not support tool use"
            ))
        chat_history = [
            {"query": t.query, "answer": t.answer} for t in query.chat_history
        ]
        return StreamingResponse(
            stream_agentic_qa(
                dataset_id=id,
                query=query.query,
                chat_history=chat_history,
                session=session,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",  # disable nginx buffering in prod
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[qa-agent-stream] Error for dataset {id}: {e}")
        raise HTTPException(status_code=500, detail=f"Agentic QA stream failed: {str(e)}")
```

- [ ] **Step 3: Verify the server starts**

```bash
cd /path/to/repo && make run dev
# or: uvicorn app_server.main:app --reload
```

In another terminal:

```bash
curl -s -X POST http://localhost:8000/dataset/1/qa-agent-stream \
  -H "Content-Type: application/json" \
  -d '{"query": "test", "chat_history": []}' \
  --no-buffer | head -5
```

Expected: Either SSE frames or a 401/403 (auth required in dev — that's fine, confirms routing works).

- [ ] **Step 4: Commit**

```bash
git add app_server/main.py
git commit -m "feat: add POST /dataset/{id}/qa-agent-stream SSE endpoint"
```

---

## Task 7: Update `utils.ts` with SSE reader + fallback chain

**Files:**
- Modify: `client/src/components/Qa/utils.ts`

The existing `getQAResults` signature must grow to accept event callbacks for streaming. Callers (only `index.tsx`) will be updated in Task 8.

- [ ] **Step 1: Replace the entire file contents**

```typescript
import { BASE_URL } from '@/constants';
import QaSearchResult, { Citation, TopicRef, UiAction } from '@/types/QaSearchResult';
import Dataset from '@/types/Dataset';

export interface QAStreamCallbacks {
    onToolEvent: (name: string, preview: string) => void;
    onTextDelta: (chunk: string) => void;
    onDone: (result: QaSearchResult) => void;
    onError: (message: string) => void;
}

async function postQa(endpoint: string, datasetId: number, body: object): Promise<Response> {
    return fetch(`${BASE_URL}/dataset/${datasetId}/${endpoint}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
}

async function readSseStream(
    response: Response,
    callbacks: QAStreamCallbacks,
): Promise<void> {
    const reader = response.body!.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let eventName = '';

    try {
        while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split('\n');
            buffer = lines.pop()!;

            for (const line of lines) {
                if (line.startsWith('event: ')) {
                    eventName = line.slice(7).trim();
                } else if (line.startsWith('data: ')) {
                    let data: any;
                    try {
                        data = JSON.parse(line.slice(6));
                    } catch {
                        continue;
                    }
                    if (eventName === 'tool_start') {
                        callbacks.onToolEvent(data.name as string, data.preview as string ?? '');
                    } else if (eventName === 'tool_end') {
                        callbacks.onToolEvent('', ''); // clears active tool badge
                    } else if (eventName === 'text_delta') {
                        callbacks.onTextDelta(data.chunk as string);
                    } else if (eventName === 'done') {
                        callbacks.onDone(data as QaSearchResult);
                        return;
                    } else if (eventName === 'error') {
                        callbacks.onError(data.message as string);
                        return;
                    }
                    eventName = '';
                }
            }
        }
    } finally {
        reader.releaseLock();
    }
}

export async function getQAResults(
    dataset: Dataset,
    question: string,
    chatHistory: { query: string; answer: string }[],
    setQaSearchResults: (val: QaSearchResult) => void,
    setLoading: (val: boolean) => void,
    callbacks?: Partial<QAStreamCallbacks>,
): Promise<void> {
    const body = { query: question, chat_history: chatHistory };

    const onToolEvent = callbacks?.onToolEvent ?? (() => {});
    const onTextDelta = callbacks?.onTextDelta ?? (() => {});
    const onError = callbacks?.onError ?? (() => {});
    const onDone = (result: QaSearchResult) => {
        setQaSearchResults(result);
        setLoading(false);
        callbacks?.onDone?.(result);
    };

    try {
        // Try streaming endpoint first.
        const streamResp = await postQa('qa-agent-stream', dataset.id, body);

        if (streamResp.ok && streamResp.body) {
            await readSseStream(streamResp, { onToolEvent, onTextDelta, onDone, onError });
            return;
        }

        // 501 → provider doesn't support tool use; fall back to blocking agent.
        if (streamResp.status === 501) {
            const blockingResp = await postQa('qa-agent', dataset.id, body);
            if (blockingResp.status === 501) {
                // Provider doesn't support tools at all; use basic RAG.
                const ragResp = await postQa('qa-search', dataset.id, body);
                if (!ragResp.ok) throw new Error(`qa-search: ${ragResp.status}`);
                onDone(await ragResp.json());
                return;
            }
            if (!blockingResp.ok) throw new Error(`qa-agent: ${blockingResp.status}`);
            onDone(await blockingResp.json());
            return;
        }

        throw new Error(`qa-agent-stream: ${streamResp.status}`);
    } catch (error) {
        console.error('Error fetching Q&A results:', error);
        setQaSearchResults({
            top_object_ids: [],
            generated_answer: 'Sorry — something went wrong. Please try again.',
            sources: [],
        });
        setLoading(false);
    }
}
```

- [ ] **Step 2: Verify TypeScript compiles**

```bash
cd client && pnpm type-check 2>&1 | grep -i "qa\|utils" | head -10
```

Expected: no errors relating to `utils.ts`.

- [ ] **Step 3: Commit**

```bash
git add client/src/components/Qa/utils.ts
git commit -m "feat: replace QA fetch with SSE reader and three-tier fallback"
```

---

## Task 8: Update `Qa/index.tsx` with streaming state, tool badge, and streaming bubble

**Files:**
- Modify: `client/src/components/Qa/index.tsx`

- [ ] **Step 1: Add new local state variables**

Find the existing state declarations (around line 49):

```tsx
    const [searchQuery, setSearchQuery] = useState('');
    const [searchLoading, setSearchLoading] = useState(false);
```

Add three more:

```tsx
    const [streamingText, setStreamingText] = useState('');
    const [activeToolName, setActiveToolName] = useState<string | null>(null);
    const [activeToolPreview, setActiveToolPreview] = useState<string | null>(null);
    const [isGenerating, setIsGenerating] = useState(false);
```

- [ ] **Step 2: Update `runSearch` to pass SSE callbacks**

Replace the existing `runSearch` function with:

```tsx
    const runSearch = async (query?: string) => {
        const actualQuery = query !== undefined ? query : searchQuery;
        if (!actualQuery.trim()) return;
        setSearchLoading(true);
        setStreamingText('');
        setActiveToolName(null);
        setActiveToolPreview(null);
        setIsGenerating(false);
        searchQueryRef.current = actualQuery;
        onTelemetryEvent?.({
            name: 'qa.submit',
            payload: { query_length: actualQuery.length, query_text: actualQuery },
        });

        try {
            await getQAResults(
                dataset,
                actualQuery,
                qaHistory.map((h) => ({ query: h.query, answer: h.answer })),
                setQaSearchResults,
                setSearchLoading,
                {
                    onToolEvent: (name, preview) => {
                        setActiveToolName(name || null);
                        setActiveToolPreview(preview || null);
                        setIsGenerating(false);
                    },
                    onTextDelta: (chunk) => {
                        setIsGenerating(true);
                        setActiveToolName(null);
                        setActiveToolPreview(null);
                        setStreamingText((prev) => prev + chunk);
                    },
                    onDone: () => {
                        setStreamingText('');
                        setActiveToolName(null);
                        setActiveToolPreview(null);
                        setIsGenerating(false);
                    },
                    onError: () => {
                        setStreamingText('');
                        setActiveToolName(null);
                        setIsGenerating(false);
                        setSearchLoading(false);
                    },
                },
            );
            setSearchQuery('');
        } catch (error) {
            console.error('Error during Q&A search:', error);
            setSearchResult(undefined);
            setSearchLoading(false);
            setStreamingText('');
            setActiveToolName(null);
            setIsGenerating(false);
        }
    };
```

- [ ] **Step 3: Add the in-flight bubble (tool badge + streaming text) to the JSX**

Find the scroll container:

```tsx
            <div ref={qaScrollRef} className={styles.qaSectionContainer}>
                {qaHistory.map((pair, idx) => (
```

Add the in-flight section between `qaHistory.map(...)` and the closing `</div>`:

```tsx
                {/* In-flight response: tool badge → streaming text */}
                {searchLoading && (
                    <>
                        <div className={styles.promptBubble}>
                            <div className={styles.outputInside}>
                                {searchQueryRef.current}
                            </div>
                        </div>
                        <div className={styles.responseBubble}>
                            {activeToolName && (
                                <div className={styles.toolActivityBadge}>
                                    {activeToolName === 'search_documents' && `Searching${activeToolPreview ? ` for "${activeToolPreview}"` : ''}…`}
                                    {activeToolName === 'read_document' && `Reading${activeToolPreview ? ` ${activeToolPreview}` : ''}…`}
                                    {activeToolName === 'list_documents' && 'Listing documents…'}
                                    {activeToolName === 'get_ui_capabilities' && 'Checking map options…'}
                                    {activeToolName === 'describe_map' && 'Analyzing map structure…'}
                                    {activeToolName === 'rank_documents_by_field' && 'Ranking documents…'}
                                    {activeToolName === 'set_timeline_range' && 'Updating timeline…'}
                                    {activeToolName === 'set_color_by' && 'Updating colors…'}
                                    {activeToolName === 'set_size_by' && 'Updating sizes…'}
                                    {!['search_documents','read_document','list_documents','get_ui_capabilities','describe_map','rank_documents_by_field','set_timeline_range','set_color_by','set_size_by'].includes(activeToolName) && `${activeToolName}…`}
                                </div>
                            )}
                            {isGenerating && streamingText && (
                                <div className={styles.outputInside}>
                                    {streamingText
                                        .replace(/\[\[id:\d+\]\]/g, '')
                                        .replace(/\[\[topic:\d+\]\]/g, '')}
                                </div>
                            )}
                            {!activeToolName && !isGenerating && (
                                <div className={styles.toolActivityBadge}>Thinking…</div>
                            )}
                        </div>
                    </>
                )}
```

- [ ] **Step 4: Verify TypeScript compiles**

```bash
cd client && pnpm type-check 2>&1 | grep -i "Qa\|index" | head -10
```

Expected: no errors.

- [ ] **Step 5: Commit**

```bash
git add client/src/components/Qa/index.tsx
git commit -m "feat: add tool-activity badge and streaming text bubble to QA panel"
```

---

## Task 9: Add `.toolActivityBadge` CSS

**Files:**
- Modify: `client/src/components/Qa/Qa.module.css`

- [ ] **Step 1: Add the new class at the end of the file**

```css
/* Tool-activity badge: shown while the agent is calling a tool or generating */
.toolActivityBadge {
  display: inline-block;
  padding: 2px 8px;
  font-size: 11px;
  font-style: italic;
  color: var(--color-text-muted);
  background: var(--color-border-light);
  border-radius: 8px;
  animation: fadeIn 0.2s ease;
}

@keyframes fadeIn {
  from { opacity: 0; transform: translateY(2px); }
  to   { opacity: 1; transform: translateY(0); }
}
```

- [ ] **Step 2: Commit**

```bash
git add client/src/components/Qa/Qa.module.css
git commit -m "feat: add toolActivityBadge style for streaming tool-activity indicator"
```

---

## Task 10: End-to-end smoke test

- [ ] **Step 1: Start the dev stack**

```bash
make run dev
```

In a second terminal:

```bash
make run client-dev
```

- [ ] **Step 2: Open a dataset**

Navigate to: `http://localhost:3000/<dataset-slug>` (any dataset you have loaded locally).

- [ ] **Step 3: Open the Q&A panel and ask a question**

Click the Q&A icon in the toolbar. Type:

> *What are the main themes in this collection?*

**Expected behaviour while loading:**
- Immediately: a "Thinking…" pill appears in a bubble below the question
- Within 1–2s: pill changes to "Searching for `main themes`…" (or similar)
- After search: pill changes to "Reading [document title]…"
- After reading: streaming text appears, pill disappears
- On completion: styled answer with `[n]` citation superscripts appears

**Expected total time:** noticeably faster perceived response vs. the old blank-wait behaviour.

- [ ] **Step 4: Test the chat-only mode**

Navigate to: `http://localhost:3000/<slug>?kiosk=chat`

Ask the same question. Confirm the Q&A panel is full-screen and streaming works the same way.

- [ ] **Step 5: Test the Ollama fallback (if Ollama is configured)**

If `AI_PROVIDER=ollama` in your local `.env`:
- The `/qa-agent-stream` endpoint should return 501
- The client should fall back silently to `/qa-agent` (blocking), then `/qa-search`
- Q&A should still work, just without streaming

Verify in the browser Network tab: look for a 501 on `qa-agent-stream`, then a successful call to `qa-agent` or `qa-search`.

- [ ] **Step 6: Final commit**

```bash
git status
git push origin dev
```

---

## Self-Review Checklist

**Spec coverage:**
- ✅ SSE endpoint (`/qa-agent-stream`) — Task 6
- ✅ `on_event` callback in `run_agent_loop` — Task 2
- ✅ `tool_start` / `tool_end` events — Task 2
- ✅ `text_delta` via `chat_with_tools_streaming` — Task 3
- ✅ `done` event with full metadata — Task 5
- ✅ `error` event — Task 5
- ✅ Tool-activity badge — Task 8 + 9
- ✅ Streaming text bubble — Task 8
- ✅ Fallback chain (stream → blocking → RAG) — Task 7
- ✅ Thread locks on `cited` / `ui_actions` — Task 4
- ✅ Parallel `ThreadPoolExecutor` dispatch — Task 2
- ✅ `.toolActivityBadge` CSS — Task 9
- ✅ 501 passthrough for non-tool providers — Tasks 5 + 6 + 7

**Type consistency check:**
- `QAStreamCallbacks.onToolEvent(name, preview)` defined in Task 7 matches usage in Task 8 ✅
- `stream_agentic_qa` returns `Generator[str, None, None]` matches FastAPI `StreamingResponse` ✅
- `done` payload shape in Task 5 matches `QaSearchResult` interface fields ✅
- `on_event` param is `Optional[Any]` in `agentic_qa.py` (Task 4) and `ToolEventCallback` in `agent.py` (Task 2) — compatible ✅

---

## Task 11: Fix markdown rendering in streaming text bubble

> **Review:** streaming text showed raw `**bold**` syntax; settled answer renders correctly. Fix: reuse existing renderer.

**Files:**
- Modify: `client/src/components/Qa/index.tsx`

- [ ] **Step 1: Replace raw string render with `renderAnswerWithCitations`**

Find the `isGenerating && streamingText` block:

```tsx
                            {isGenerating && streamingText && (
                                <div className={styles.outputInside}>
                                    {streamingText
                                        .replace(/\[\[id:\d+\]\]/g, '')
                                        .replace(/\[\[topic:\d+\]\]/g, '')}
                                </div>
                            )}
```

Replace with:

```tsx
                            {isGenerating && streamingText && (
                                <div className={styles.outputInside}>
                                    {renderAnswerWithCitations(
                                        streamingText
                                            .replace(/\[\[id:\d+\]\]/g, '')
                                            .replace(/\[\[topic:\d+\]\]/g, ''),
                                        [],
                                        [],
                                        {
                                            chatOnly,
                                            isLiveFolder,
                                            openDocument,
                                            onCitationClick: undefined,
                                            onTopicClick: undefined,
                                            onCiteEvent: () => {},
                                        }
                                    )}
                                </div>
                            )}
```

`byN` and `byTopicN` maps will be empty (no citations/topicRefs), so any residual `[n]` tokens render as plain text — safe. `chatOnly` and `isLiveFolder` are already in scope.

- [ ] **Step 2: Verify TypeScript compiles**

```bash
cd client && pnpm type-check 2>&1 | grep -i "Qa\|index" | head -10
```

Expected: no errors.

- [ ] **Step 3: Commit**

```bash
git add client/src/components/Qa/index.tsx
git commit -m "fix: render markdown in streaming text bubble using existing renderer"
```

---

## Task 12: Add `_format_citations` unit test + manual smoke test protocol

> **Review:** proactive correctness check — no known regressions, but need positive evidence the citation gate works.

**Files:**
- Create: `tests/test_format_citations.py`

- [ ] **Step 1: Create the unit test file**

```python
"""Unit tests for agentic_qa._format_citations anti-hallucination gate."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app_server'))

from agentic_qa import _format_citations


def test_retrieved_id_kept():
    answer = "The collection covers climate. [[id:5]]"
    out, cites = _format_citations(answer, {5}, {5: "Climate Paper"})
    assert "[1]" in out
    assert len(cites) == 1
    assert cites[0]["object_id"] == 5
    assert cites[0]["n"] == 1


def test_fabricated_id_dropped():
    answer = "Some claim. [[id:999]]"
    out, cites = _format_citations(answer, {5}, {5: "Climate Paper"})
    assert "999" not in out
    assert cites == []


def test_empty_answer():
    out, cites = _format_citations("", {5}, {5: "Paper"})
    assert out == ""
    assert cites == []


def test_multi_citation_order():
    answer = "First [[id:5]] then [[id:6]]."
    out, cites = _format_citations(answer, {5, 6}, {5: "A", 6: "B"})
    assert "[1]" in out
    assert "[2]" in out
    assert cites[0]["n"] == 1
    assert cites[1]["n"] == 2
    # Both IDs appear in order of first occurrence
    assert out.index("[1]") < out.index("[2]")


def test_duplicate_citation_deduped():
    answer = "Mentioned twice [[id:5]] and again [[id:5]]."
    out, cites = _format_citations(answer, {5}, {5: "Paper"})
    assert out.count("[1]") == 2
    assert len(cites) == 1  # deduped
```

- [ ] **Step 2: Run the tests**

```bash
cd /path/to/repo && python -m pytest tests/test_format_citations.py -v
```

Expected: 5 tests pass.

- [ ] **Step 3: Manual smoke test protocol**

Run against a loaded dataset, with the backend running:

| Question | What to verify |
|---|---|
| *What are the main themes in this collection?* | During streaming: bold/bullets render (not raw `**`). Final answer: all `[n]` superscripts map to displayed titles, no phantom numbers. |
| *Which document is the most recent?* | Tool badge shows "Ranking documents…" during streaming. Final answer cites the actual top result by date. |
| *What does [any doc title from `list_documents`] say about X?* | Tool badge shows "Reading…". Answer content matches the document (open source doc to verify). |

For each: open browser DevTools → Network tab, confirm `qa-agent-stream` SSE fires and `done` event contains `citations` with the same IDs shown in the answer.

- [ ] **Step 4: Commit**

```bash
git add tests/test_format_citations.py
git commit -m "test: add unit tests for _format_citations citation gate"
```

---

## Task 13: Frontend code review — QA panel

> **Review:** general quality assurance pass on the QA frontend.

**Files to review:** `client/src/components/Qa/index.tsx`, `client/src/components/Qa/utils.ts`, `client/src/components/Qa/Qa.module.css`

- [ ] **Step 1: Run the code review**

```bash
# From repo root — reviews the QA frontend files on the current branch
```

Use `/code-review` on the QA panel files.

- [ ] **Step 2: Apply correctness findings**

Apply any correctness bugs found. Defer simplification/style to a follow-up.

- [ ] **Step 3: Commit fixes**

```bash
git add client/src/components/Qa/
git commit -m "fix: apply QA panel code review correctness findings"
```
