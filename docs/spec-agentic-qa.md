# Agentic Q&A — Implementation Spec

## Overview

Upgrade the dataset Q&A panel from single-shot retrieval-augmented
generation (RAG) to a **provider-abstracted agentic loop**: the model
is given document tools and decides, turn by turn, which documents to
list / read / search before answering. This makes Q&A a credible
"chat with your collection" experience comparable to Claude Desktop
with filesystem access, while flowing through the existing
`shared/ai_client` provider abstraction (ADR-008) so no provider is
hardcoded.

Implements ADR-061. The same agentic engine backs both the chat-only
and the full interface mode, which makes a full-vs-chat comparison a
clean additive manipulation (identical chat engine; the spatial map is
the only delta).

## Locked decisions

| # | Decision | Choice |
|---|---|---|
| 1 | Tool backend | **DB-backed document tools** (not files on disk + MCP). Keeps the object-ID linkage so cited documents can highlight on the map; generalizes to any dataset; no corpus materialization/sync. |
| 2 | Anthropic path | **Official `anthropic` Python SDK** for the tool loop + prompt caching, rather than extending the raw-HTTP `AnthropicProvider`. Faster and less error-prone for tool use; accepts a new dependency and slight asymmetry with the other raw-HTTP providers. |
| 3 | Transport | **Blocking v1.** SSE streaming is a fast-follow (M2). |
| 4 | Endpoint | **New `POST /dataset/{id}/qa-agent`**, keeping the existing `/qa-search` single-shot endpoint intact. The panel switches to the new endpoint. |
| 5 | Provider rollout | **Anthropic-only for M1**. OpenAI / Azure / Gemini / Cohere / Ollama tool support is M2. |

## Architecture

```
Qa panel (multi-turn)
   │  POST /dataset/{id}/qa-agent { messages | query + history }
   ▼
qa-agent endpoint (app_server)
   ▼
agentic loop (provider-agnostic orchestration)
   ├─ provider.chat_with_tools(model, messages, tools) → ToolCallResponse
   ├─ dispatch tool_calls → DB-backed document tools (this dataset)
   │     list_documents() / read_document(id|title) / search_documents(query)
   └─ append tool_result, repeat until final answer | cap
   ▼
{ answer, cited_object_ids, tool_trace, usage }
```

## Component A — provider tool-calling abstraction

Add a **new** method to `BaseAIProvider` (leave `chat_completion ->
str` untouched so nothing ripples):

```python
def chat_with_tools(
    self, model: str, messages: list[dict], tools: list[ToolSpec], **kwargs
) -> ToolCallResponse: ...
```

`ToolCallResponse` (normalized across providers):

```python
@dataclass
class ToolCallResponse:
    text: str | None              # assistant text, if any
    tool_calls: list[ToolCall]    # [{id, name, input}]
    stop_reason: str              # "end_turn" | "tool_use" | "max_tokens" | ...
    usage: dict                   # input/output/cache token counts
    raw_assistant_message: dict   # provider-native assistant turn, to append verbatim
```

`ToolSpec` is a provider-neutral `{name, description, input_schema
(JSON Schema)}`. The provider adapter translates it to its own format.

**M1: implement for Anthropic only**, via the `anthropic` SDK:
- Translate `ToolSpec[]` → Anthropic `tools`.
- Parse `tool_use` content blocks into `ToolCall[]`; surface
  `stop_reason`.
- Accept assistant turns + `tool_result` user turns on the next call.
- **Prompt caching**: mark the system prompt and tool definitions with
  `cache_control` so they aren't re-billed every turn. (See the
  claude-api skill — caching is mandatory for this app.)
- Pin model + version from settings; record the resolved model ID.

All other providers raise `NotImplementedError` from
`chat_with_tools` until M2. `get_ai_client()` selection is unchanged.

## Component B — agentic loop + document tools

A loop module (e.g. `shared/ai_client/agent.py` or
`app_server/agentic_qa.py`):

```
messages = [system, *history, user]
for _ in range(MAX_ITERATIONS):
    resp = provider.chat_with_tools(model, messages, TOOLS)
    messages.append(resp.raw_assistant_message)
    if resp.stop_reason != "tool_use":
        return resp.text, cited_ids, trace, usage_total
    for call in resp.tool_calls:
        result = dispatch(call, dataset_id)      # DB-backed
        track_cited_ids(call, result)
        messages.append(tool_result(call.id, result))
return last_text_or_timeout_message, cited_ids, trace, usage_total
```

**DB-backed tools (scoped to one `dataset_id`):**

| Tool | Behavior | Token control |
|---|---|---|
| `list_documents` | Returns `[{id, title}]` for the dataset (paginated). | Titles only; page size cap. |
| `read_document` | By `id` or exact `title` → reassembled text (respects sister-chunk reassembly, ADR-015). | **Truncate** to `MAX_READ_CHARS`; return a note when truncated. |
| `search_documents` | Embeds the query, cosine top-k over the dataset's object embeddings (reuses the `/qa-search` retrieval), returns `[{id, title, snippet}]`. | Snippets, not full text; `k` cap. |

**Guardrails:** `MAX_ITERATIONS` (default 8), `MAX_READ_CHARS`
(default ~12k), per-session token budget (reject/short-circuit when
exceeded), `k` cap on search. These bound cost; papers are long and
unbounded reads are the main cost risk.

**Citations:** every `read_document` / `search_documents` result
contributes its object IDs to `cited_object_ids`, deduplicated and
returned so the panel can highlight them on the map.

**Decision — `read_document` reassembles by title.** A document split
into sibling chunks (ADR-015) is reassembled by grouping `Object` rows
with the same `title` and concatenating in id order. This matches how
the thumbnail system already keys documents (unique title → unique
document) and keeps v1 simple. **Limitation:** if two genuinely
distinct documents share a title they merge into one read. For a
research-paper corpus titles are unique, so this is safe; for
datasets with non-unique titles, `read_document` should switch to the
explicit sibling key (`sister_index` / `sisters`) rather than title.
Tracked as a follow-up.

## Component C — `/qa-agent` endpoint

`POST /dataset/{id}/qa-agent`

Request:
```jsonc
{ "query": "…", "chat_history": [{ "query": "…", "answer": "…" }] }
```
(Accepts the existing `QASearchRequest` shape for drop-in
compatibility; internally converted to the message list.)

Response:
```jsonc
{
  "generated_answer": "…",
  "cited_object_ids": [12, 47, 103],
  "top_object_ids": [12, 47, 103],   // alias of cited_object_ids for the existing highlight path
  "tool_trace": [{ "name": "search_documents", "input": {…} }],
  "usage": { "input_tokens": …, "output_tokens": …, "cache_read_input_tokens": …, "cache_creation_input_tokens": … },
  "model_id": "claude-…",
  "stop": "answered",                // "answered" | "max_iterations" | "budget_exceeded"
  "iterations": 3
}
```

`generated_answer` + `top_object_ids` mirror `/qa-search` so the
panel's existing map-highlight path works unchanged (the endpoint
returns both `cited_object_ids` and the `top_object_ids` alias). Model
is read from settings; a deployment can pin the Anthropic model. A
non-tool-capable provider yields **501**. `/qa-search` is left intact.

## Component D — Qa panel upgrade

- Point `getQAResults` at `/qa-agent`; map `cited_object_ids` →
  the existing `top_object_ids` highlight path. **Map+chat synergy:**
  in `full` mode, asking a question lights up the cited papers on the
  map.
- History already threads through the panel; pass it to the agent.
- Optional (nice-to-have, aids transparency + telemetry): render
  tool activity inline ("Reading *Attention Is All You Need*…").
- Keep the fullscreen `?kiosk=chat` variant.
- Telemetry: extend `qa.submit` / `qa.answer`; emit `tool.call`
  events; include resolved `model_id`.

## Component F — synthesized answers + inline citations

Perplexity/NotebookLM-style attribution (cf. GopherCite, Menick et al.
2022; ALCE citation precision/recall, Gao et al. 2023):

- **Concision:** the system prompt forces synthesis (≤4 sentences / a
  few bullets, no preamble or bibliography).
- **Inline citations:** the model marks each claim with `[[id:N]]`
  (the numeric id echoed by `search_documents` / `read_document`).
  `run_agentic_qa` parses these, **validates each id against the set
  the model actually retrieved** (drops unread/hallucinated ids — the
  ALCE-precision gate), renumbers to `[1] [2] …`, and returns a
  `citations: [{n, object_id, title}]` list alongside the answer.
- **Clickable in the UI:** the Qa panel renders `[n]` as superscript
  chips; clicking one calls `onCitationClick(object_id)` →
  `setSidebarObject` (sets the Selection + map highlight), exactly like
  clicking the point. Chips are static refs in chat-only mode (no map).
  Logs a `document.opened` telemetry event (`source: "chat_citation"`).
- **Future (v2):** swap marker-based for Anthropic's native Citations
  API for span-level quotes (requires retrieved docs as citeable
  `document` blocks rather than tool-result text).

## Component E — model pinning + telemetry

- Pin the Anthropic model via settings/env; surface the
  resolved `model_id` in the `/telemetry-events` batch (add the field).
- Emit one `tool.call` event per dispatched tool (name + counts;
  document text only under the `counts_text` consent tier).

## Out of scope (v1 / M1)

- SSE streaming (M2).
- Non-Anthropic `chat_with_tools` implementations (M2).
- MCP protocol layer / reuse across Claude Desktop + web (M2).
- Files-on-disk corpus + filesystem MCP server (rejected; DB-backed
  instead).
- A map-only (`viz`) mode.

## Risks

- **Token cost at scale.** Long papers × agentic reads × ~100
  sessions. Mitigated by read truncation, per-session budget, and
  prompt caching. Produce a rough per-session token estimate before
  a large rollout.
- **Latency without streaming.** 10–30 s blocking waits; mitigated by
  a "thinking…" state in v1 and SSE in M2.
- **Model catalog lag.** Catalog lists `claude-sonnet-4-6` /
  `claude-opus-4-6` / `claude-haiku-4-5`. Add `claude-opus-4-7` /
  `claude-sonnet-4-6` entries if pinning a newer model.

## Relation to existing ADRs

- **ADR-008 (AI Provider Abstraction).** This extends the abstraction
  with a tool-calling method; ADR-061 records the decision.
- **ADR-015 (Flat Text Chunks with Sister Index).** `read_document`
  reassembles sibling chunks into full document text.
- **ADR-049 (Chat-Model Selection).** Model selection still flows from
  settings; an evaluation just pins a value.
- **Interface modes.** One engine backs both the chat-only and the full
  mode.
