# ADR-065: Chat Agent Full-Interface Actions + Snapshot Undo

## Status
Accepted

## Date
2026-07-17

## Context

ADR-062 / `docs/spec-agentic-ui-actions.md` gave the chat agent its first
view-control tools (M1/M1.5: `set_timeline_range`, `set_color_by`,
`set_size_by`, topic chips, `describe_map`). The remaining milestones —
M2 (metadata filters, highlight/focus, clear view, **Undo affordance**),
M3 (`play_timeline`), M4 (`set_semantic_axes`) — were specced but not
built. The product requirement is that the agent can reach **every part
of the interface a signed-in user can reach, at the same permission
scope**, acting in two modes:

1. **Explicit action requests** — "plot this dataset on semantic axes of
   music and technology" → the agent performs the exact manual flow
   (no permission-asking, no simulated clicking-through screens).
2. **Inferred-helpful actions** — "tell me about virtual reality
   projects" → the agent answers *and* runs the same semantic search the
   user would type in the search bar, complete with the camera fly-to +
   spotlight animation.

Instead of confirmation prompts, the interface reports what changed (the
existing gray note under the answer) and offers an explicit **Undo**.

## Decision

### Backend (app_server/agentic_qa.py)

Extend the ADR-062 closure-captured `ui_actions` channel with nine new
typed, server-validated tools (unchanged agent loop):

| Tool | Directive | Mirrors |
|---|---|---|
| `run_semantic_search(query)` | `semantic_search` | search bar (Semantic) — retrieval identical to `search_documents`, plus the map animation |
| `keyword_search(show_on_map=true)` | `keyword_matches` | search bar (Keyword) dimming |
| `apply_metadata_filter(field, min/max \| values)` | `set_metadata_filter` | Metadata Filters panel |
| `clear_metadata_filters()` | `clear_metadata_filters` | panel "Clear All Filters" |
| `highlight_topic(cluster_id)` | `highlight_topic` | clicking a topic label |
| `focus_object(id)` | `focus_object` | clicking a point (fly-to + Selection panel) |
| `play_timeline(start?, end?)` | `play_timeline` | BottomNav Play |
| `set_semantic_axes(x_axis, y_axis)` (`x_axis='time'` for time-x) | `set_semantic_axes` | Semantic Axes panel Submit |
| `set_clustering_view(method)` | `set_clustering_view` | Settings clustering radios |
| `reset_view()` | `reset_view` | on-load defaults |

Validation stays server-side against `get_ui_capabilities` data (pure
helpers `_validate_metadata_filter`, `_normalize_semantic_axes` are
unit-tested in `tests/test_agentic_ui_actions.py`). Every directive
carries a user-facing `rationale`. The chat-only interface mode
(`kiosk_mode="chat"`) keeps its document-only whitelist — none of the
action tools leak in.

The system prompt now encodes the two acting modes: explicit requests
are performed immediately (never "ask permission", never "here's how you
could do it manually"); informational questions apply at most one or two
high-signal view changes, leaning on `run_semantic_search` for thematic
asks.

### Metadata containment lookup

Metadata cells are often stringified lists (a `people` cell stores
`"['ada@example.com']"`), which made person/tag lookups fail three
ways at once: `keyword_search` only covers titles/text, `count_documents`
did exact-equality against the composite string, and
`get_ui_capabilities` samples only the first `_MAX_FIELD_VALUES` sorted
values so the agent never saw the stored format. Fixes:

- `count_documents` and `apply_metadata_filter` fall back to
  case-insensitive **containment** matching (`_match_ids_by_value`,
  `_containment_value_matches`), so a bare email selects every composite
  that contains it.
- New `search_field_values(field, query)` tool (available in both
  interface modes — it's pure metadata retrieval) lists the distinct stored values
  containing a token, with per-value document counts.
- `apply_metadata_filter` validates against the field's **full**
  distinct value list (`_distinct_field_values`, cap 5000), not the
  prompt-facing 200-value sample; the emitted `all_values` is capped at
  1000 with the selected values always included, and the client unions
  server-validated values into its own list rather than dropping them.
- Prompt: a PERSON / METADATA-VALUE LOOKUP section instructs the agent
  to try `search_field_values` before ever declaring a person absent.

### Permission scope

The three QA endpoints (`/qa-search`, `/qa-agent`, `/qa-agent-stream`)
now enforce the same public-or-owner dataset gate as
`GET /dataset/{id}/data` (`_require_qa_dataset_access`); the client's QA
fetches send credentials like the rest of the API. Client-executed
directives run through the user's own authenticated endpoints and the
same Zustand stores the manual controls use, so the agent can do exactly
what its user could do — no more, no less. Directives never mutate
datasets (read + view-control only, per ADR-062's out-of-scope rule).

### Client

- `lib/applyUiActions.ts` grows into the full dispatcher
  (`applyAgentActions`): snapshot → `resetMapToNeutral` → apply each
  directive via the canonical store setters / the same fetch helpers the
  manual flows use (`getSearchEmbedding`, `changeAxes`,
  `fetchTimeSeriesData`).
- **Undo** (`useAgentActionsStore`): before a batch applies,
  `captureViewSnapshot()` records every touchable slice (timeline,
  config, filters, selection, search, semantic axes, `dataPoints` ref).
  The gray note under the latest answer gains an **Undo** button →
  `undoAgentActions()` restores the snapshot. Coordinates are restored
  only when the batch changed the projection, so unrelated data
  refreshes aren't reverted. A `generation` counter invalidates
  in-flight async steps when the user undoes mid-flight.
- **Gray note**: each answer's applied `rationale`s render in the
  existing muted `mapModeNote` style ("Map: …"), so the user always
  sees what the agent changed — no confirmation dialogs.
- **Semantic axes sharing**: the pre-projection coordinate snapshot
  moved from a `SemanticAxes` component ref into
  `useSemanticAxesStore.originalData`, so the panel's Reset works for
  agent-applied axes and vice versa.
- **Chat stays usable during semantic axes** (previously disabled): the
  agent must remain reachable to change/reset the projection it made.
  The Search bar keeps its old lockout.
- **Metadata fields on demand**: the MetadataFilters panel loads
  per-object values lazily on open; `fieldsRequested`/`fieldsLoaded`
  store flags let the dispatcher trigger + await that load with the
  panel closed, so an agent filter computes correctly the first time.
- Order-of-operations guard: `semantic_search` while axes are active
  resets the axes first (the projection space would otherwise disagree
  with the search coordinates) — the same ordering the UI imposes on
  the user.

## Consequences

- Every Tier-1/2/3 action in the spec's catalog except
  `apply_concept_steering` / `recluster` (processing-side recompute) is
  now agent-reachable; the agent's surface matches the interface.
- Undo is single-level (latest batch), by design — a full view-history
  stack is future work.
- Restoring a snapshot also reverts manual tweaks the user made *after*
  the agent's batch (documented behavior of a snapshot restore).
- The chat-only mode and telemetry (`map.attribute_changed` with
  `trigger: chat_agent`) are preserved; async continuations re-tag only
  their own synchronous store writes so concurrent user clicks keep
  `user` attribution.
