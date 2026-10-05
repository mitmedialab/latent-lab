# Agentic UI Actions — Implementation Spec

## Overview

Today the Q&A agent can **read** the dataset (list / search / read
documents) and **answer** in text with inline citations
(`spec-agentic-qa.md`). This spec extends it to **act on the
interface**: the agent can emit structured *UI action* directives that
the client executes on the deck.gl map — highlight a topic, set the
timeline range, color/size by a field, apply a metadata filter, and
(later) re-project the space. The goal is that **any action a user
could take in the UI, they can instead ask the agent for, and the
agent infers the action and performs it to make its answer visual.**

The existing citation channel already proves the core idea: a tool
captures structured state in a closure (`cited`), that state rides home
in the `/qa-agent` response, and the client turns it into map
behavior. UI actions are the same mechanism generalized — **no change
to the generic agent loop** (`shared/ai_client/agent.py`) is required.

Proposes **ADR-062**. Builds on ADR-061 (agentic tool use) and
`spec-agentic-qa.md`; the steering/reprojection tier draws on
`spec-latent-manipulation.md`.

## Locked decisions

| # | Decision | Choice |
|---|---|---|
| 1 | Channel | **Closure-captured `ui_actions` list**, mirroring `cited`. The loop and `ToolResult` stay string-only; directives ride back in one new response key. No streaming required. |
| 2 | Tool shape | **A small set of typed tools** (one per action family), not a single `emit_ui_action(json)` mega-tool. Explicit per-action JSON Schemas make the model far more reliable and let us validate inputs. |
| 3 | Directive semantics | **Declarative + idempotent.** A directive sets state to an absolute value (`timeline = [a,b]`), never a delta (`zoom in more`). Order-independent except where explicitly sequenced (set range → play). |
| 4 | Validation | **Server-side, against real dataset capabilities.** The tool handler (which has `session` + `dataset_id`) rejects unknown fields / out-of-range values and returns a corrective string the model can react to — the same anti-hallucination gate as the citation whitelist. The client only ever receives executable directives. |
| 5 | Capability discovery | **One introspection tool, `get_ui_capabilities`.** The agent learns *this* dataset's fields, date range, cluster methods, topics, and concepts at runtime rather than from a hardcoded prompt. |
| 6 | Tiering | **Client-state actions first** (instant, no recompute), **backend-recompute actions last** (semantic axes, steering, re-projection — async with progress UI). |
| 7 | Reflection | Directives mutate the same **Zustand stores** the user drives; `Visualization` subscribes to those stores directly, so client-state actions reflect on the map automatically. |

## Architecture

```
Qa panel — POST /dataset/{id}/qa-agent { query + history }
   ▼
qa-agent endpoint (app_server)
   ▼
agentic loop (unchanged)  ── tools ──┐
   │                                  ├─ document tools  → cited:       Set[int]
   │                                  └─ action tools    → ui_actions:  List[Dict]   ← NEW
   │                                        (get_ui_capabilities, highlight_topic,
   │                                         set_timeline_range, set_color_by, …)
   ▼
{ generated_answer, citations, cited_object_ids, top_object_ids,
  ui_actions: [ {type, …params, rationale}, … ],   ← NEW
  tool_trace, usage, model_id, stop, iterations }
   ▼
client: applyUiActions(ui_actions) → store setters → map auto-updates
        + "view changed by assistant · Undo" affordance
```

## Directive schema (wire format)

Every directive is a flat object:

```jsonc
{
  "type": "set_timeline_range",      // action family
  "...": "...",                       // typed params (per action)
  "rationale": "Showing 2024–2025 — the most recent contributions."
}
```

`rationale` is short, user-facing, and surfaced as a chip under the
answer ("Timeline → 2024–2025"). The agent is prompted to also describe
what it changed in the answer text itself.

## Backend mechanics (mirror the `cited` pattern)

In `build_qa_tools` (`app_server/agentic_qa.py`):

```python
ui_actions: List[Dict[str, Any]] = []

def _emit(action: Dict[str, Any], summary: str) -> str:
    ui_actions.append(action)
    return f"ok: {summary}"   # only this string is shown to the model
```

- Each action tool handler **validates** its inputs against the dataset
  (field exists? range in bounds? topic id real?). On failure it
  returns an error string enumerating valid options (model self-
  corrects); on success it appends a directive via `_emit` and returns
  the confirmation.
- `build_qa_tools` returns `(specs, dispatch, cited, ui_actions)`;
  `run_agentic_qa` returns `ui_actions` in its tuple; the
  `/dataset/{id}/qa-agent` endpoint adds one key: `"ui_actions":
  ui_actions`. Nothing else in the response changes.
- `get_ui_capabilities` is a read-only tool that returns the payload
  below (it does **not** emit a directive).

### `get_ui_capabilities` payload

```jsonc
{
  "has_dates": true,                       // timeline_mode == "date"
  "timeline_mode": "date",                 // "date" | "id" | "numeric" — the UNITS of date_range:
                                           //   "date" = epoch ms, "numeric" = raw values of
                                           //   timeline_field, "id" = row ids
  "date_range": { "min": 1704067200000, "max": 1735689600000 },  // timelineRange units per timeline_mode
  "timeline_field": null,                  // ADR-075: metadata column the owner mapped the slider
                                           //   to (dataset.settings.timeline_field); null = built-in date
  "timeline_field_kind": null,             // "date" | "year" | "number" when timeline_field is set
  "autoplay_supported": true,              // dates OR a numeric timeline_field
  "metadata_fields": [
    { "name": "file_size_bytes", "type": "numeric", "min": 12, "max": 9482210 },
    { "name": "author_name",     "type": "categorical", "values": ["…","…"] }
  ],
  "color_by_options": ["group", "cluster", "cluster_topic", "author_name", "…"],
  "size_by_options":  ["none", "file_size_bytes", "…numeric fields…"],
  "cluster_methods":  ["group", "hdbscan", "kmeans"],
  "topics": [ { "cluster_id": 7, "label": "stellar astrophysics", "member_count": 84 } ],
  "concepts": [ { "id": 3, "label": "formality" } ],   // for steering (M4)
  "embedding_model": "text-embedding-ada-002"
}
```

## Map understanding — `describe_map` (Option A)

The agent is a **text agent**: it never sees the rendered map — no
pixels, positions, or layout. Today it knows document *contents* and the
flat topic *labels* (`get_ui_capabilities.topics`), but not where
regions sit relative to each other, the sub-topic hierarchy, or the
overall shape. So it can't meaningfully answer "what is this map telling
me?", "how is the collection organized?", or "what's near *X*?".

This is fully reconstructable from data we already store — `ClusterLabel`
has `centroid_x/y`, `member_count`, `hierarchy_level`, and
`parent_label_id` — so **no vision is required**; we feed the agent the
structured layout. `describe_map` is a **read-only** tool (like
`get_ui_capabilities` / `rank_documents_by_field`): it emits no
directive and resolves entirely from the DB. Backend-only — a new tool +
one prompt line.

**Tool contract.** `describe_map()` (no args) returns the canonical
spatial structure of the primary map:

```jsonc
{
  "region_count": 8,
  "item_count": 2068,
  "regions": [
    {
      "cluster_id": 4,
      "label": "digital economy",
      "member_count": 312,
      "centroid": { "x": 2.29, "y": -0.25 },
      "centrality": "central",          // central | peripheral (vs. mean centroid)
      "nearest": [                       // top-3 regions by centroid distance
        { "cluster_id": 6, "label": "media bias", "distance": 1.8 },
        { "cluster_id": 2, "label": "cryptographic protocols", "distance": 2.4 }
      ],
      "subtopics": [                     // children nested to full depth, by size
        {
          "cluster_id": 41,
          "label": "streaming platforms",
          "member_count": 58,
          "centroid": { "x": 2.4, "y": -0.3 },
          "subtopics": [                 // and their children, recursively
            { "cluster_id": 415, "label": "ad-supported tiers", "member_count": 21 }
          ]
        }
      ]
    }
  ],
  "truncated": false                     // present + true only if the node budget was hit
}
```

**Data sources & computation (all server-side):**

- **Regions** = top-level cluster labels (`hierarchy_level == 0`, primary
  reducer, preferred method) — reuse `_get_topic_labels`.
- **Adjacency** (`nearest`) = Euclidean distance between `centroid_x/y`,
  top-3 per region. This is the spatial signal the agent lacks; it lets
  it say "*X* sits between *Y* and *Z*, suggesting those themes blend."
- **Centrality** = each region's distance from the mean of all centroids;
  split at the median → `central` | `peripheral` ("*wireless
  communications* is an isolated cluster at the periphery").
- **Subtopics** = `ClusterLabel` rows nested to full depth, sorted by
  `member_count` at each level. Nesting is reconstructed from
  `member_object_ids` **containment** (a child's member set ⊆ its parent's),
  NOT the stored `parent_label_id`. The top-down pipeline only links level 1
  to level 0 reliably — deeper levels are written with `parent_label_id =
  NULL` (a level-2 node's `_parent_key` is a tuple `(1, 5)` while its level-1
  parent was recorded under the string key `"1_5"`, so the lookup misses).
  The map avoids this by nesting on member-set subset (the client's
  `computeLineageLabelIds`); `describe_map` mirrors it so the agent sees and
  can cite labels at every depth instead of reporting that a region "has no
  sub-clusters." Bounded by a shared node budget (`_MAX_MAP_NODES`); a
  `additional_subtopics` fallback surfaces any labelled region the walk
  didn't place, so nothing the map shows is silently dropped.

**Coordinate note.** Centroids are in the reduced (UMAP) space — only
*relative* distances matter here, so no mapping to screen pixels is
needed (and adjacency is rotation/scale-invariant in the sense that
matters for "near/far").

**Caps.** ≤30 top-level regions; sub-topics are nested to full depth but
drawn from a shared budget of ≤`_MAX_MAP_NODES` (250) nested labels, so
the payload stays bounded even on large, deep hierarchies. When the budget
is hit the smallest branches are dropped and `truncated: true` is returned.

**Prompt line.** For questions about the map's *structure / organization
/ "what is this telling me" / "what's near X"*, call `describe_map`
first, then narrate the spatial story (region count, the largest region,
adjacencies, isolated/peripheral regions). Pair regions with `[[topic:N]]`
markers so the narrative's regions are clickable map highlights.

**Blind spot (→ Option B).** `describe_map` returns the **canonical**
structure of the full map; it does **not** reflect the user's current
filters, color-by, timeline window, or zoom. "What am I looking at *right
now*?" needs the live client view-state plumbed into the request — that's
Option B (milestone below), deliberately separate.

## Action catalog

Tiers: **1** = instant client-state mutation; **2** = client-state +
animation; **3** = backend recompute (async, progress UI).

| Tool (agent) | Directive `type` + key params | Client dispatch (store action) | Tier |
|---|---|---|---|
| `get_ui_capabilities` | *(read-only; returns payload above)* | — | — |
| `describe_map` | *(read-only; no directive)* — returns regions with centroids, sizes, nearest-neighbor regions, centrality, and sub-topics (see Map understanding) | — | — |
| `find_topics` | *(read-only; no directive)* — `{query}`; lexical search over ALL cluster labels at every hierarchy level (top-level + nested sub-topics), returning `{cluster_id, label, hierarchy_level, member_count, path}` per match. The authoritative "is `<X>` a named topic/cluster" check; the prompt requires it before the agent rules a topic in or out. Full-mode only (excluded from `kiosk=chat`). | — | — |
| `rank_documents_by_field` | *(read-only retrieval; no directive)* — `{field, order, limit}`; ranks the `metadata-table` by a numeric field, or `Object.date` for `field="date"`, and adds the top-N ids to `cited` | — (cited ids flow to the existing highlight path) | — |
| `highlight_topic` | `{cluster_id}` | resolve member ids (capabilities / `GET /topic/{id}`) → `useVisualizationSelectionStore.setSelectedObjectIds(Set<number>)` + fly to centroid | 1 |
| `focus_object` | `{object_id}` | `useSearchQAStore.setFocusObjectId(id)` (reuses the citation-click path) | 1 |
| `highlight_objects` | `{object_ids[]}` | `useSearchQAStore.setQaSearchResults({ top_object_ids })` (existing highlight path) | 1 |
| `set_timeline_range` | `{start, end}` (in `date_range` units per `timeline_mode`: epoch ms for `date`, raw `timeline_field` values for `numeric`, row ids for `id`; clamped to `date_range`) | `useTimelineStore.setTimelineRange({min:start, max:end})` | 1 |
| `set_color_by` | `{field}` | metadata/group → `useVisualizationConfigStore.setColorByField(field, type)`; cluster method → `setClusteringViewMethod('group'|'hdbscan'|'kmeans')` | 1 |
| `set_size_by` | `{field}` (`"none"` to clear) | `useVisualizationConfigStore.setSizeByField(field, type)` | 1 |
| `apply_metadata_filter` | numeric: `{field, op: "between"\|"gte"\|"lte"\|"top_n", value}`; categorical: `{field, values[]}` | server resolves to a `MetadataFilter`; client `useMetadataFiltersStore.setFilter(field, filter)` (panel effect recomputes `filteredObjectIds`) | 1 |
| `clear_view` | `{}` | reset: `clearAllFilters()`, `setTimelineRange(minMaxYears)`, `clearSelectedObjectIds()`, `setSizeByField('none', null)`, `setQaSearchResults` reset | 1 |
| `play_timeline` | `{from?, to?, speed?}` (same units as `set_timeline_range`; gated on `autoplay_supported`, so it also animates a `numeric` timeline) | `setTimelineRange({min:from, max:from})` then `useTimelineStore.startAutoplay(interval, step, {min:from, max:to})` | 2 |
| `set_semantic_axes` | `{x_phrase, y_phrase}` | `useSemanticAxesStore.activateSemanticAxes(x,y)` → `POST /manipulate/{id}` → `setData(newCoords)` | 3 |
| `set_time_axis` | `{}` | `GET /timeseries/{id}` → `setData` | 3 |
| `apply_concept_steering` | `{concept_id, k}` | `useLatentManipulationStore.setActiveConcept(id, datasetId)` + `setKValue(k)` (precomputed variants) | 3 |
| `recluster` / `reproject` | `{method, k?}` | WebSocket `rerunUMAP` / `useTopicManagementStore.sendKMeansUpdate(k)` (async progress) | 3 |
| `open_panel` | `{panel}` (`settings` \| `metadata_filters` \| `list_view` \| `workbench` \| `comparative_dataset` \| `projection_transform`) — spec-agentic-system-access-v2.md | `useUIPanelStore` setters, mirroring the Toolbar's open + mutual exclusion (never touches `qaSelected`); panel flags snapshot into Undo; suppressed under `?kiosk=` lockdown except `settings` | 1 |
| `navigate_to_dataset` | `{dataset_id, slug, dataset_name}` — spec-agentic-system-access-v2.md; server-validated against `_can_view`; explicit-request-only per the prompt | delayed `router.push('/' + slug)` (~1.5 s so the answer paints; Undo within the window cancels via the generation bump). Non-undoable after that — the map unmount drops the snapshot. Suppressed under `?kiosk=` lockdown | 1 |

**Worked examples (the user's prompts):**

- *"What are the newest items?"* → `get_ui_capabilities` →
  `rank_documents_by_field("date", order="desc")` (the **actual** newest,
  cited) + `set_timeline_range(start = max − Δ, end = max)` to filter the
  map to that window.
- *"What can we learn from the dataset's evolution over time?"* →
  `play_timeline(from = date_range.min, to = date_range.max)` + a
  narrated answer; the slider animates as the user reads.
- *"Which are the largest files?"* →
  `rank_documents_by_field("file_size_bytes", order="desc")` to get the
  **genuinely** largest (cited, so they highlight) + `set_size_by(
  "file_size_bytes")` so the biggest dots match. **Do not** answer this
  with `search_documents`, which matches on meaning ("textbook", "thesis")
  rather than on the value — the cause of the M1 size-by mismatch.
- *"Connect that topic to the map"* → topics named in the answer render
  as clickable chips (like citations); clicking fires
  `highlight_topic(cluster_id)`.

## Client mechanics

- **Dispatcher.** Add `applyUiActions(actions, ctx)` (called from the
  Qa result flow / `features/visualization.tsx`) that switches on
  `type` and calls the mapped store setter. Tier-1/2 actions only touch
  stores → `Visualization` re-renders automatically (it subscribes to
  every store directly; the point `data` array is the one exception, a
  prop owned by `features/visualization.tsx`, which matters only for
  Tier-3 reprojection).
- **Topic chips.** Reuse the citation-chip renderer in
  `components/Qa/index.tsx`: the response can carry
  `topic_refs: [{label, cluster_id}]`; render as clickable chips →
  `highlight_topic`. This is the M1 deliverable and the cheapest proof
  of the whole loop.
- **Undo / conflict.** Before applying, snapshot the affected store
  slices; show a compact "the assistant changed the view · Undo"
  banner. Because directives are declarative, Undo is a state restore,
  not an inverse-op replay.
- **Telemetry.** Emit one `ui_action` telemetry event per applied directive
  (`type` + param counts; no free text in the `counts` tier), matching
  the existing `tool.call` pattern.

## System-prompt additions

- Describe the act-on-the-UI capability and instruct: **call
  `get_ui_capabilities` first** when an action might help.
- **Act only when it makes the answer more useful**, not on every turn;
  prefer one or two high-signal actions over many.
- After acting, **state what changed** in the answer ("I've set the
  timeline to 2024–2025 and highlighted the 47 newest papers.").
- Use only fields/ids returned by `get_ui_capabilities`; never invent
  field names (the handler will reject them anyway).

## Phasing

| Milestone | Scope |
|---|---|
| **M1 — channel + topic chips + view controls** ✅ | `ui_actions` channel end-to-end; `get_ui_capabilities`; clickable **topic chips** (`[[topic:N]]`); **`set_timeline_range`, `set_color_by`, `set_size_by`**; **`rank_documents_by_field`** (so superlative answers name the real top-N, not semantic guesses). (Scope chosen 2026-05-28.) |
| **M1.5 — map awareness (Option A)** ✅ | **`describe_map`** — spatial structure (regions, centroids, adjacency, centrality, sub-topics) so the agent can answer "what is this map telling me?". Backend-only; read-only tool + prompt line. (Scope chosen 2026-05-28.) |
| **M2 — remaining Tier 1 + safety** ✅ (ADR-065) | `apply_metadata_filter` (+ `clear_metadata_filters`), `highlight_topic`, `focus_object`, `reset_view`, `run_semantic_search` (search-bar animation), `keyword_search(show_on_map)`, `set_clustering_view`; snapshot-based **Undo affordance** + per-answer gray action note. |
| **M2.5 — current-view context (Option B)** | Client sends live view-state (active filters, color-by, timeline window, viewport bounds, selected/visible ids) with the `/qa-agent` query, so "what am I looking at *right now*?" reflects the actual screen. Requires client-state plumbing into the request. |
| **M3 — temporal animation (Tier 2)** ✅ (ADR-065) | `play_timeline` for "evolution over time" questions. |
| **M4 — recompute (Tier 3)** | ✅ `set_semantic_axes` (incl. `x_axis='time'` for the time axis) — ADR-065. Remaining: `apply_concept_steering`, `recluster`/`reproject` — gated behind the existing progress UX; agent emits the directive and sets expectations rather than blocking. |

## Out of scope (v1)

- **Streaming / interleaved narration + animation.** Actions arrive
  after the full answer (the loop is synchronous; see
  `spec-agentic-qa.md` decision 3). "Answer, then animate" is fine;
  "narrate while the slider plays" needs SSE and is deferred.
- **Non-Anthropic providers** (inherits the M1 Anthropic-only limit
  from `spec-agentic-qa.md`).
- **Tier-3 actions** until M4.
- **Agent-initiated dataset mutation** (uploads, deletes, re-ingest) —
  this spec is read + view-control only.
- **Vision / screenshot to the model (Option C).** Sending a rendered
  map image to a vision-capable chat model is the heaviest path (cost +
  latency) and the structured `describe_map` (Option A) captures the
  *meaning* without pixels. Treated as a last resort, not a milestone.

## Risks

- **Over-acting / surprise.** The agent might change the view when the
  user only wanted an answer. Mitigate via prompt restraint, the Undo
  banner, and declarative (restorable) state.
- **Conflict with manual control.** Agent and user mutate the same
  stores. Declarative directives + Undo keep this predictable.
- **Validation gaps.** A bad field/range must never reach the client.
  Server-side validation against `get_ui_capabilities` is mandatory;
  the client dispatcher also no-ops unknown `type`s defensively.
- **Capability payload size.** Huge categorical fields could bloat the
  introspection response; cap `values[]` and paginate if needed.
- **Tier-3 latency.** Re-projection is minutes, not ms; never block the
  loop on it — emit the directive and let the existing WebSocket
  progress UI run.

## Relation to existing specs / ADRs

- **`spec-agentic-qa.md`** — this extends Components B/C/F; the
  `ui_actions` channel reuses the `cited`/citation pattern verbatim.
- **ADR-061 (agentic tool use)** — the loop and provider abstraction are
  unchanged; only new tools are added.
- **`spec-latent-manipulation.md`** — Tier-3 concept steering reuses the
  precomputed-variant mechanism (`useLatentManipulationStore`).
- **Interface modes** — actions are a full-mode-only capability (there
  is no map in chat-only mode); chips degrade to static refs there,
  exactly like citations.
- **Proposes ADR-062** to record the act-on-the-UI decision and the
  typed-tool / declarative-directive / server-validated design.
