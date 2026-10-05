# Agentic System Access v2 — Implementation Spec (read-only scope)

## Overview

The chat agent today sees exactly one dataset: its document tools, UI
actions (ADR-065 / `spec-agentic-ui-actions.md`), and citations all
operate within the dataset the panel is open on (plus the two-dataset
Convergence Lens). This spec extends the agent's reach **read-only,
system-wide**: it can enumerate the datasets the user could see, report
processing/system state, retrieve from other datasets, and navigate the
app — without ever mutating a dataset.

It succeeds an earlier system-access design that never shipped. That
design's GUI half was superseded by the ADR-065 implementation; this
spec re-scopes the other half, redesigned for the post-ADR-068..072
world where a dataset may
run on the legacy engine **or** the v2 engine (`settings.engine =
"v2"`, embeddings in pgvector, serving via `app_server/serving_v2.py`).

**Deliberately out of scope: dataset mutation.** The earlier design also
proposed owner-only management tools (sync-now, pause/resume, reprocess, set
visibility) behind a client-confirm flow. Accepted ADR-065 states
"Directives never mutate datasets (read + view-control only)"; this
spec keeps that rule. Revisiting it is a product decision requiring an
ADR amendment, not a rider on this work.

## Carried over from the earlier design

Three pieces of the earlier design carry over. Each is specified here,
not by reference:

- The confused-deputy analysis (why retrieved document text must never
  be able to trigger actions) and the identity model — the security-model
  appendix at the end of this document.
- Allowlist-based settings exposure: the `_SAFE_SETTINGS_KEYS` whitelist
  and `_dataset_summary` sanitization in `app_server/agentic_qa.py`
  (never ship `auth_secret_ciphertext`, tokens, or provider keys to the
  model).
- The test design in `tests/test_qa_system_access.py`: visibility rules,
  sanitization, and chat-only tool gating against today's tool roster.

## Workstreams

### 1. Catalog + system introspection tools

New tools in `build_qa_tools` (`app_server/agentic_qa.py`), excluded
from the chat-only kiosk mode:

- `list_datasets` — datasets visible to the current user, using the
  same public-or-owner semantics as `_require_qa_dataset_access`
  (`app_server/main.py`) / the homescreen listing. Returns id, name,
  status, engine, source_type, object count.
- `get_dataset_info(dataset_id)` — sanitized detail: whitelisted
  settings only, plus `settings.engine` and, for live sources, sync
  state (`sync_paused`, last synced token/sha).
- `get_system_info` — deployment-level read-only facts: chat/embedding
  provider + model (via `get_chat_provider()` /
  `get_embedding_provider()` in `shared/ai_client/settings.py`),
  storage type, engine availability. Never env secrets.

### 2. Engine-aware `get_processing_status(dataset_id)`

- Legacy engine: proxy the processing server's
  `GET /progress/{dataset_id}` (`processing_server/main.py`) — the
  12-step pipeline position.
- v2 engine: read the execution plane instead — active/failed `job`
  rows (`shared/jobs/`) and the tail of the per-dataset event feed
  (`shared/events.py`) — and summarize (e.g. "embed jobs 3/7 running,
  last event `chunk_embedded` seq 412").

### 3. Cross-dataset retrieval

`search_other_dataset(dataset_id, query)` and
`read_other_document(dataset_id, doc_id)`, gated by the same
visibility check as workstream 1, routed per engine:

- Legacy: embedding search over the `Object` table (as today's
  `/qa-search` does for the home dataset).
- v2: `serving_v2.is_v2_dataset` → pgvector ANN in the dataset's
  frozen embedding space (the `/v2/dataset/{id}/search` path in
  `app_server/main.py`), bridging wire ids (`item.id + 10^12`);
  document reads via serving_v2's item/chunk reads.
- **Invariant kept from the earlier design**: foreign-dataset results never enter
  the citation set (`cited`) — citations remain same-dataset so map
  highlighting can't dangle. Foreign results return as plain text with
  dataset attribution.
- Embedding-space caveat: the query must be embedded with the *target*
  dataset's model (v2 spaces are frozen per dataset; legacy datasets
  record their model in `dataset.settings`). A mismatch is a tool
  error string, not a silent wrong-space search.

### 4. Navigation directives

Two additions to the ADR-065 directive channel (read + view-control,
so no ADR conflict):

- `open_panel(panel)` — toggle a named toolbar panel; dispatch case in
  `applyAgentActions` (`client/src/lib/applyUiActions.ts`) writing the
  same `useUIPanelStore` state the Toolbar uses. Participates in the
  snapshot/undo machinery like existing directives.
- `navigate_to_dataset(dataset_id)` — router push to the target
  dataset's map (id from `list_datasets`; client re-validates it
  exists via the normal dataset fetch). Marked non-undoable (leaves
  the page); the snapshot stack resets on navigation.
- Both get entries in `getToolBadgeLabel`
  (`client/src/components/Qa/index.tsx`).

## Sequencing & effort

1 → 2 → 4 → 3 (introspection is self-contained; retrieval's v2 routing
is the largest new surface). Roughly 2–4 days total. Tests per
workstream mirror `tests/test_qa_system_access.py`'s design; v2 legs
need a pgvector-backed `TEST_DATABASE_URL` like
`tests/test_redesign_p5_topics.py`.

## Appendix: adjacent v2 serving gaps (fixed)

Surfaced by the same triage and since closed — both endpoints now
branch per engine, neighbors of workstream 3's routing:

- `GET /dataset/{id}/keyword-search` routes v2 datasets through
  `serving_v2.get_keyword_match_ids` (ILIKE over item titles +
  current-version chunk text, wire ids out).
- `GET /topic/{topic_id}` bridges v2 wire topic ids through
  `serving_v2.get_topic_member_wire_ids` (subtree-aggregating
  `topic_member` lookup, wire item ids out).
- Tests: `tests/test_serving_v2_keyword_topic.py`.

## Appendix: security model (read-only scope)

**Identity.** The qa-agent endpoints (`/qa-agent`, `/qa-agent-stream`)
gate the *entry* dataset with `_require_qa_dataset_access` and thread
the authenticated caller as `run_agentic_qa(user=…) →
build_qa_tools(user=…)`. `user=None` is an anonymous session: public
datasets only.

**Visibility.** Every cross-dataset read (`list_datasets`,
`get_dataset_info`, `get_processing_status`, `search_other_dataset`,
`read_other_document`, `navigate_to_dataset`) is scoped by `_can_view`,
which mirrors today's homescreen filter in `GET /dataset`: public OR
owner OR ownerless legacy row (the last only for signed-in users). This
is deliberately the *listing* rule, slightly wider than the entry
gate's strict public-or-owner — the homescreen already shows ownerless
rows to any signed-in user.

**Existence masking.** A hidden dataset and a nonexistent one return
the byte-identical `"Error: no dataset with that id/slug."`
(`_visible_or_error`), so text injected into the agent's context cannot
use the tools as an existence oracle for other people's private ids.

**Sanitization is allowlist-based.** `_dataset_summary` never ships
`api_key`, `password`, `auth_secret_ciphertext`, `webhook_secret`, or
the owner's email; `source_url` and the live-source block
(`source_ref`, last-synced state, `has_auth_token` — a boolean, never
the ciphertext) are owner-only. `settings` passes only
`_SAFE_SETTINGS_KEYS`; unknown future keys stay hidden by default.
`get_system_info` reports providers/models/storage names, never keys.

**Confused deputy, read-only edition.** The agent routinely reads text
it did not author (public datasets owned by others, git repos with
outside contributors, Drive/tenant push sources), and that text lands
in its context as tool output. The agent acts with the chatting user's
authority, so the earlier design's rule stands in stronger form: **no tool mutates
anything** — the worst injected text can trigger is a read or a
view-control directive. The most intrusive directive, navigation, is
additionally fenced: the system prompt restricts `navigate_to_dataset`
to explicit user requests (never because retrieved text suggests it),
the client defers it ~1.5 s so the answer paints and **Undo within the
window cancels it** (the generation bump invalidates the pending
`router.push`), and kiosk-locked sessions suppress it entirely.

**Cross-dataset citation invariant.** Foreign-dataset results are
returned as plain attributed text and are **never** added to `cited`:
`run_agentic_qa`'s citation resolution has no dataset filter while its
chunk fan-out is dataset-scoped, so a foreign id in `cited` would mint
a citation whose map highlight dangles. `read_other_document`
re-verifies the owning dataset id on the v2 leg because
`serving_v2.get_object_detail` is not dataset-filtered — a wire id
belonging to another (possibly hidden) dataset reads as a plain miss,
not a door.

**Kiosk modes.** None of the eight tools is in `_CHAT_ONLY_TOOL_NAMES`,
so the chat-only mode keeps its document-only whitelist (defense in
depth: its dispatcher answers "Unknown tool"), and the prompt text for
them lives only in the full-mode `SYSTEM_PROMPT`. Client-side,
`open_panel` honours the `?kiosk=` Toolbar lockdown (only `settings`
stays agent-openable) and `navigate_to_dataset` is suppressed in kiosk
sessions.

Tests: `tests/test_qa_system_access.py` (visibility, masking,
sanitization, mode gating, per-engine routing, the `cited` invariant);
`tests/test_v2_system_access.py` (pgvector legs: `search_items`,
snippets, job summary, event tail).
