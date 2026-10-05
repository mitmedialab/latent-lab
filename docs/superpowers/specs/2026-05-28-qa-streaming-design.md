# QA Streaming + Tool-Activity UI — Design Spec

**Date:** 2026-05-28  
**Status:** Approved — ready for implementation  
**Motivation:** The agentic `/qa-agent` endpoint blocks HTTP for 5–15 s while the model iterates through tool calls. For a fair side-by-side comparison of the map and chat-only interfaces, chat must feel as responsive as the map; a blank wait skews it. This spec covers SSE streaming (perceived + real latency), tool-activity UI (polish), and parallel tool dispatch (actual latency on multi-search turns).

---

## Scope

Three independent but sequentially implemented improvements:

1. **SSE streaming** — new `/qa-agent-stream` endpoint; frontend switches to streaming consumption
2. **Tool-activity UI** — live badge showing what the agent is doing while the user waits
3. **Parallel tool dispatch** — fan-out concurrent tool calls within one agent turn

The existing `/qa-agent` blocking endpoint and `/qa-search` RAG fallback are left intact.

---

## 1. Backend — SSE Endpoint

### 1a. `shared/ai_client/agent.py`

Add an optional `on_event: Callable[[str, dict], None] | None = None` parameter to `run_agent_loop`. When provided:

- Fire `("tool_start", {"name": ..., "preview": ...})` before each tool call dispatches.
- Fire `("tool_end", {"name": ..., "result_preview": ...})` after each tool returns.
- On the final model response, if the provider supports streaming (`chat_completion_stream`), consume the stream and fire `("text_delta", {"chunk": ...})` per chunk. Otherwise fire a single `("text_delta", {"chunk": full_answer})`.

Callers that omit `on_event` get existing behavior unchanged.

### 1b. `app_server/agentic_qa_stream.py` (new file)

Thin wrapper around `run_agentic_qa` internals. Exposes `stream_agentic_qa(dataset_id, query, chat_history, session)` as a generator yielding SSE-formatted strings.

**SSE event vocabulary:**

| Event | Payload fields | Notes |
|---|---|---|
| `tool_start` | `name`, `preview` | `preview` is first 80 chars of the query/id arg |
| `tool_end` | `name`, `result_preview` | First 120 chars of tool result |
| `text_delta` | `chunk` | Partial answer text |
| `done` | `cited_ids`, `citations`, `topic_refs`, `ui_actions`, `model_id`, `iterations`, `stop` | Full metadata on completion |
| `error` | `message` | Any exception; generator closes |

Format: standard SSE — `event: <name>\ndata: <json>\n\n`.

### 1c. `app_server/main.py`

New route: `POST /dataset/{id}/qa-agent-stream`  
Returns `StreamingResponse(stream_agentic_qa(...), media_type="text/event-stream")`.  
Auth and session injection identical to `/qa-agent`.  
Returns `501` (not `StreamingResponse`) if provider doesn't support tool use, so the client can fall back.

---

## 2. Frontend — SSE Consumption + Tool-Activity UI

### 2a. `client/src/components/Qa/utils.ts`

Replace the `fetch → response.json()` call with a streaming reader:

1. `POST` to `/qa-agent-stream` with `fetch`.
2. Read `response.body` as a `ReadableStream`, decode line by line.
3. Parse `event:` + `data:` frames, invoke callbacks:
   - `onToolEvent(name, preview)` on `tool_start`
   - `onTextDelta(chunk)` on `text_delta`
   - `onDone(result)` on `done`
   - `onError(message)` on `error`
4. Fallback chain (unchanged): if stream endpoint returns `501`, retry `/qa-agent` blocking; if that returns `501`, retry `/qa-search`.

### 2b. `client/src/components/Qa/index.tsx`

**New local state:**
- `streamingText: string` — partial answer text being built up during a turn
- `activeToolName: string | null` — name of the currently-running tool (cleared on `tool_end` / `done`)
- `activeToolPreview: string | null` — preview arg for the active tool

**Rendering changes:**

*Tool-activity badge* — rendered above the streaming bubble while `searchLoading && activeToolName !== null`:
```
[ Searching for "climate policy"… ]   ← pill-style, reuses .topicChip color
[ Reading Clean Air Act… ]
```
Badge disappears when `done` fires.

*Streaming bubble* — while a response is in-flight, a `responseBubble` is rendered immediately with `streamingText` as its content (via `renderAnswerWithCitations` on partial text). Citations only fully resolve on `done`; during streaming, `[n]` markers appear as plain text and are replaced with superscripts when the full citation map arrives.

*Completion* — on `done`, `streamingText` + full citation/topic data are pushed onto `qaHistory`, and `streamingText` / `activeToolName` are reset.

### 2c. `client/src/components/Qa/Qa.module.css`

Add `.toolActivityBadge` — small pill, muted color, monospace tool name, fade-in animation. One new class; no other style changes.

---

## 3. Backend — Parallel Tool Dispatch

### `shared/ai_client/agent.py`

When a model response contains `N > 1` tool calls in one turn, dispatch them concurrently via `ThreadPoolExecutor(max_workers=min(N, 4))`. Collect all `ToolResult`s before appending to the message list.

**Thread safety:** The `cited` set and `ui_actions` list inside `build_qa_tools` are closure-captured. Both require a `threading.Lock` around writes (`cited.add`, `ui_actions.append`). Reads (after all threads join) are safe.

**`on_event` with parallel dispatch:** Fire `tool_start` for all N calls before submitting to the executor (so the UI sees all activity badges at once), then fire `tool_end` as each future completes.

**Scope boundary:** Only tool dispatch is parallelized. The outer loop (model call → tools → model call) remains sequential.

**Expected impact:** On 3 parallel `search_documents` calls (~300 ms each), sequential = ~900 ms, parallel = ~300 ms. No change for single-tool turns.

---

## Data Flow (SSE path)

```
Client POST /qa-agent-stream
        │
        ▼
FastAPI StreamingResponse
        │  generator yields SSE frames
        ▼
stream_agentic_qa()
  └── run_agent_loop(on_event=emit_sse)
        ├── tool_start → SSE frame
        ├── dispatch (parallel if N>1)
        ├── tool_end  → SSE frame
        ├── [repeat for each turn]
        └── text_delta (streamed) → SSE frames
              done → SSE frame (citations, topic_refs, ui_actions)
        │
        ▼
Client ReadableStream reader
  ├── tool_start → update activeToolName badge
  ├── text_delta → append to streamingText bubble
  └── done       → finalize qaHistory entry, clear badge
```

---

## Error Handling

- Network drop mid-stream: `onError` closes the bubble with a retry prompt. The partial `streamingText` is discarded.
- Provider `501` (no tool support): client falls back to blocking `/qa-agent`, then `/qa-search`.
- Tool dispatch exception: surfaced to the model as a `ToolResult` with `is_error=True` (existing behavior); the `error` SSE event is only for unrecoverable exceptions outside the loop.

---

## Files Changed

| File | Change |
|---|---|
| `shared/ai_client/agent.py` | Add `on_event` callback; parallel dispatch with `ThreadPoolExecutor`; thread locks on `cited`/`ui_actions` |
| `app_server/agentic_qa_stream.py` | New file — SSE generator wrapper |
| `app_server/main.py` | New `POST /dataset/{id}/qa-agent-stream` route |
| `client/src/components/Qa/utils.ts` | Replace fetch with SSE reader + fallback chain |
| `client/src/components/Qa/index.tsx` | `streamingText`, `activeToolName` state; streaming bubble; tool-activity badge |
| `client/src/components/Qa/Qa.module.css` | Add `.toolActivityBadge` |

**Not changed:** `agentic_qa.py`, `/qa-agent`, `/qa-search`, `QaSearchResult` type, stores, session telemetry hooks.

---

## Out of Scope

- OpenAI/Azure tool support (separate M2 item in TODO)
- Token-cost estimates
- `read_document` sibling key fix (non-unique titles)
- Consent-screen wiring
