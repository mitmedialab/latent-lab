# ADR-061: Agentic tool use in the AI provider abstraction

**Status:** Accepted
**Date:** 2026-05-26
**Builds on:** ADR-008 (AI Provider Abstraction — Factory Pattern), ADR-015 (Flat Text Chunks with Sister Index), ADR-049 (Chat-Model Selection)

## Context

Dataset Q&A is single-shot RAG today (`/dataset/{id}/qa-search`):
embed the question, cosine-rank the dataset's object embeddings, stuff
the top-10 texts into one prompt, return a ≤3-sentence answer. It
cannot read a specific document on demand, follow up across turns
against the source material, or decide *what* to look at — so it is a
weak stand-in for a modern "chat with your files" experience.

Two needs converge:

1. **Product:** make Q&A genuinely agentic — let the model list,
   read, and search the collection over multiple turns — across
   whatever provider the deployment is configured for (including
   local Ollama in the privacy-preserving Electron build).
2. **Evaluation:** a credible chat baseline to compare against the
   full spatial interface. The same engine must back both the
   chat-only and full interface modes so the comparison is clean.

The provider abstraction (ADR-008) exposes `chat_completion(model,
messages, **kwargs) -> str`. A plain-string return cannot carry tool
calls, so it cannot drive an agentic loop.

## Decision

Add a **new, additive** capability to the provider abstraction rather
than changing the existing contract.

### 1. `chat_with_tools` on `BaseAIProvider`

A new method returns a normalized `ToolCallResponse` (`text`,
`tool_calls[]`, `stop_reason`, `usage`, `raw_assistant_message`).
`chat_completion -> str` is left untouched so no existing caller is
affected. Tool specs are provider-neutral JSON-Schema
(`{name, description, input_schema}`); each adapter translates to its
own format and normalizes tool calls back.

### 2. A provider-agnostic agent loop

Orchestration (call model → dispatch tool calls → append results →
repeat until `stop_reason != "tool_use"` or a cap) lives above the
provider, so it is identical regardless of which model runs. Bounded
by max iterations, per-read truncation, and a per-session token
budget.

### 3. DB-backed document tools, not files + MCP

Tools (`list_documents`, `read_document`, `search_documents`) operate
over a dataset's `Object` rows, not a materialized file tree. This
preserves object-ID linkage (cited documents can highlight on the
map), generalizes to every dataset, and avoids corpus
materialization/sync. MCP-the-protocol is deliberately *not* adopted
in v1; plain function-calling tools are simpler and equally
model-agnostic. MCP remains a future option if tool reuse across
Claude Desktop and the web app becomes a goal.

### 4. Anthropic first, via the official SDK

The first `chat_with_tools` implementation targets Anthropic through
the official `anthropic` Python SDK (tool use + prompt caching are
fiddly over raw HTTP), with prompt caching on the system prompt and
tool definitions. This accepts a new dependency and slight asymmetry
with the other raw-HTTP providers. Other providers raise
`NotImplementedError` until implemented. Model selection still flows
from settings (ADR-049); an evaluation can pin a specific Anthropic model
and record its ID.

### 5. New endpoint alongside the old

`POST /dataset/{id}/qa-agent` is added; `/qa-search` is retained. The
new response mirrors the old one's `generated_answer` +
`cited_object_ids`/`top_object_ids` so the map-highlight path is
unchanged.

## Consequences

**Positive**
- Agentic Q&A across any tool-capable provider; no per-feature
  provider hardcode (consistent with the homescreen-settings rule).
- Shared engine across the chat-only and full interface modes → a clean
  additive comparison.
- Cited documents drive map highlighting → genuine map+chat synergy.
- Non-breaking: `chat_completion` and `/qa-search` untouched.

**Negative / costs**
- New `anthropic` SDK dependency; provider asymmetry until M2.
- Tool support is provider-dependent — agentic quality varies; a
  comparison across modes should pin a strong model.
- Token cost from long-document reads; mitigated by truncation, a
  per-session budget, and prompt caching.
- Blocking latency in v1 until SSE streaming lands.

## Alternatives considered

- **Extend `chat_completion` to return tool calls.** Rejected — breaks
  the `-> str` contract for every existing caller.
- **Files on disk + filesystem MCP server.** Rejected for v1 — loses
  object-ID/map linkage and adds materialization/sync; reconsider if
  cross-client tool reuse is needed.
- **Claude-native MCP connector.** Faster but Claude-specific, which
  violates the provider-abstraction goal.
