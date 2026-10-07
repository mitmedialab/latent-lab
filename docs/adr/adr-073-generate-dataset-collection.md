# ADR-073: Generate — agentic dataset collection on the v2 engine

**Status:** Proposed
**Date:** 2026-08-31
**Builds on:** ADR-057 (encryption at rest), ADR-061 (agentic tool use),
ADR-065 (chat-agent interface actions — no-mutation rule),
ADR-068–072 (backend redesign: v2 schema, job queue, ingest doors,
serving, analysis)
**Supersedes:** the pre-redesign draft of this design (ADR-062-numbered,
never merged), which predated the v2 engine and proposed a standalone
microservice with its own job tables and sink strategies.

## Context

Every upload path assumes the user already has the data. We want the
opposite entry point: **describe the map you want, and the system goes
and gets the data.** A user types a plain-text brief ("all customer
reviews of blow dryers on Amazon"), an agent probes what it can
actually collect, reports back, refines scope in conversation, and —
after explicit confirmation of a cost/size preview — collects real
data and lands it as a normal LatentLab dataset.

Product decisions already made: real collection only (no synthetic
data); a pluggable collector palette (web search + scrape, paid
data-provider APIs, existing connectors, open-data APIs) where free
sources work out of the box and paid/authed sources capture user
credentials in-chat; one-shot or refreshable datasets; persisted,
resumable conversations and builds; and three guardrails — approval
gate with cost/size preview, hard caps, ToS/robots compliance with
recorded provenance.

Two things changed since the first draft of this design:

1. **The v2 engine landed** (ADR-068–072). There is now a Postgres
   job queue with kind-filtered claiming, content-key dedupe, leases,
   a failure cascade, and delete-while-processing guards; a universal
   ingest door (`ItemDelivery` → `upsert_batch` →
   `schedule_batch_followups`); retained-batch reprocess parity; a
   per-dataset event feed; and pgvector serving that renders v2
   datasets in the existing client unchanged. A design that invents
   its own job tables, its own landing "sinks", and its own progress
   plumbing would now duplicate all of that, worse.
2. **Deployment scope narrowed**: Generate must work on every hosted
   Docker stack (dev, dev-cloud, local-prod, prod, slim, cloud) but
   is explicitly **not** required on the Electron desktop app.

Two hard constraints surfaced by re-reading the tree as it stands:

- **The chat agent's no-mutation rule is load-bearing.** ADR-065:
  "Directives never mutate datasets (read + view-control only, per
  ADR-062's out-of-scope rule)";
  `spec-agentic-system-access-v2.md` adds that revisiting mutation
  "is a product decision requiring an ADR amendment, not a rider."
  The reasoning is confused-deputy: agent context routinely contains
  text the user did not author. A Generate agent reads *scraped web
  content* — the maximal version of that threat.
- **Cross-service filesystem sharing is not a portable primitive.**
  The push lane's JSONL handoff rides a shared Docker volume
  that exists only in the dev and cloud stacks; base-derived stacks
  (prod, local-prod, slim) share nothing, and the documented K8s path
  has no volume contract. Anything new must move data via the DB and
  object storage only.

## Decision

Generate is built **on** the v2 engine, not beside it: one new worker
container, one new chat surface in the app server, one new v2 source
adapter type, three new tables, and a strict "the agent proposes, the
human approves, the job queue executes" mutation boundary.

### 1. The planning agent lives in the app server; it cannot mutate

New endpoints under `/generate/*` (the route `/dataset/{id}/generate`
is already taken by an unrelated synthetic-idea endpoint). A separate
module (`app_server/generate_chat.py`) drives `run_agent_loop`
(ADR-061) with its **own tool roster and system prompt** — it is a
distinct agent surface, not a rider on `build_qa_tools`, so ADR-065's
rule for the map chat stands untouched.

The Generate agent's tools are **discovery and proposal only**:
search, fetch-and-extract (robots-aware), probe a data provider,
sample an open dataset, list available collectors — plus two
structured proposals: `request_credential` and `propose_plan`. The
proposed plan is **stored server-side on the conversation row**; the
mutation (create dataset + enqueue build) happens exclusively in
`POST /generate/conversations/{id}/approve` — an authenticated,
human-clicked endpoint that executes the *stored* plan. The agent
holds no mutating tool at any point, so the worst injected text can
do is shape a proposal a human must read and approve. This preserves
— and arguably strengthens — the ADR-065 security model rather than
amending it away.

Credential capture follows the same discipline: the agent emits a
`request_credential` proposal; the client posts the secret directly
to the server, which stores it Fernet-encrypted (ADR-057,
`LATENTLAB_ENCRYPTION_KEYS`); the model only ever learns "credential
supplied." Secret values never enter agent context, mirroring the
`_SAFE_SETTINGS_KEYS` allowlist posture.

Tool use remains Anthropic-only (ADR-061), resolved via
`get_chat_client()`; a deployment without a tool-capable chat
provider simply does not offer Generate (see §5).

### 2. The builder is job kinds on the shared queue, run by a new worker container

No bespoke execution substrate. Collection runs as new job kinds
(`generate_collect`, `generate_probe`) registered in a module only
the new **`generate-worker`** container's claim loop passes to
`claim(kinds=...)` — the queue's existing kind-filtered claiming
means processing-server workers never touch generate jobs and vice
versa, while both share the queue-level machinery for free: dedupe,
leases, worker fencing, the dependency-failure cascade, and the
(kind-agnostic) stale-lease sweep. The claim-time
delete-while-processing guards and the worker-observed
failure→`mark_dataset_error` propagation live in the worker loop and
are replicated by modeling the new loop on
`processing_server/jobs_worker.py`. The one-in-flight idiom (stable
content key + `force=True`, with the collapsed-enqueue handling —
running→re-arm, queued→payload patch) is copied from `source_sync`.

`generate-worker` is a small image with the Playwright/chromium
runtime (the processing-server Dockerfile is the template), **no
published ports**, and horizontal scale by replica count. It needs
only DB env, object storage, `LATENTLAB_ENCRYPTION_KEYS`, and
collector keys.

### 3. Collectors are a registry; landing is the standard v2 door — no sinks

Collectors (`shared/generate/collectors.py`, mirroring the
`live_sources` registry) declare capabilities (free vs credentialed,
robots posture, cost model) and implement `probe()` (cheap estimate
for the approval card) and `collect()` (stream normalized items).
v1 palette: `web_search` (API, free tier), `web_fetch` (httpx +
extraction in-chat; Playwright rendering in the worker), `open_data`
(Wikipedia/arXiv/HN/etc.), `data_provider` (Apify/Bright Data,
user-credentialed) — ToS-bound targets are routed to licensed
providers or open alternatives by the agent. Connector-backed
collection (Drive/Sheets/git) composes later without schema change.

The original CSV/folder/push "sink" trio collapses: in the v2 engine
everything is `ItemDelivery` batches. The builder lands data through
the narrowest documented door — legacy dataset row with
`settings.engine="v2"`, `ensure_primary_space` (embedding model
frozen at creation), a v2 `Source(adapter_type="generate")`,
`upsert_batch(snapshot=True)`, `persist_raw_batch`,
`schedule_batch_followups` — the CSV door's exact sequence (live sync
runs the same door minus the retention leg). The agent still chooses
the *item schema*
(which fields become parts, metadata, dates, links); it no longer
chooses a transport. Reusing `persist_raw_batch` means `/reprocess`
(reingest + heal) and delete-time blob cleanup work verbatim; the
content-hash diff makes re-collection incremental by construction —
stable native ids + unchanged content cost zero.

### 4. Refresh: one-shot by default; live re-collection re-runs the stored plan

A refreshable Generate dataset keeps its plan on the `Source` row and
reuses the `sync_interval_seconds` / `sync_paused` columns (ADR-059
semantics). Scheduling is a small due-scan in the generate-worker
supervisor (the live-source watcher is not reused: its `source_sync`
handler runs on processing-server workers, which deliberately lack
collectors). Re-collection enqueues `generate_collect` with the
one-in-flight key; `upsert_batch(snapshot=True)` retracts items that
no longer match and no-ops unchanged ones. Approval covers the plan
*and* its refresh cadence; a re-run never widens scope beyond the
approved plan.

### 5. Deployment: default-on in hosted stacks, structurally absent on Electron

- `generate-worker` is added to the three compose files that take
  service entries — four entries total (dev profile twins, base —
  inherited by prod/local-prod/slim — and cloud) — gated by
  `LATENTLAB_GENERATE_WORKERS` (compose default 1, code default 0 —
  the `LATENTLAB_JOB_WORKERS` pattern).
- **Electron ships nothing**: no service-manager wiring, env default
  0 — the same mechanism that already keeps the v2 worker pool off
  Electron. The upload tab is gated by a server-driven availability
  probe (`GET /generate/availability`: workers configured + chat
  provider supports tool use), the same pattern as
  `liveFoldersAvailable` — so an Electron build, or a hosted deploy
  without an Anthropic key, simply never shows the tab.
- All state flows through Postgres + object storage; no shared
  volumes, no new browser-facing port, no CORS or nginx changes —
  the chat rides the existing app-server origin. This makes Generate
  deployable anywhere the slim/K8s path goes, *more* portable than
  the existing push lane.

### 6. Persistence, progress, guardrails

Three new tables via an Alembic migration chained from
`e3f4a5b6c7d8` (frozen-table-list convention, plain-integer
`dataset_id`, no FKs into legacy `dataset`):
`generation_conversation` (owner, status, plan JSONB, dataset_id),
`generation_message` (transcript), `generation_credential`
(ciphertext only). Build state is **not** duplicated — job rows and
the per-dataset event feed are the source of truth; the builder
emits `generate_progress` events (collected/bytes/cost) consumed by
a conversation-status endpoint and the standard tile polling.

Guardrails are enforced server-side: no collector runs before the
stored plan is approved; `LATENTLAB_GENERATE_MAX_ITEMS` /
`_MAX_BYTES` / `_MAX_COST_USD` caps halt the build into an explicit
`partial` outcome; `web_fetch`/scraping honor robots.txt (fail-open
when it cannot be fetched) behind an SSRF guard that is re-run on every
redirect hop — terms-of-service routing is a system-prompt instruction
to the planning agent, not a server-enforced list; provenance
(collectors, source URLs, estimates vs
actuals) is recorded on the plan, the `Source.config`, and the event
feed. The builder honors the full delete-while-processing protocol
(claim guard in the worker loop; `_dataset_liveness` re-check after
long collector runs, before first write).

## Consequences

**Positive**
- Nearly everything hard is reused: execution, dedupe, retries,
  failure→`error`→`/reprocess` recovery, incremental diffing,
  retention, deletion parity, serving, topics/projections — Generate
  is one new producer in front of a pipeline that already works.
- One new container with no ports; horizontal scale = replicas;
  works on every hosted stack including the K8s path.
- The mutation boundary (agent proposes → human approves → queue
  executes) keeps ADR-065 intact and gives scraped-text injection no
  path to action.
- Electron exclusion costs zero code.

**Negative / risks**
- Anthropic-only tool use makes Generate unavailable on
  Ollama-only/hosted-without-Anthropic deploys (surfaced honestly by
  the availability probe; lifts when other providers implement
  `chat_with_tools`).
- Scraping is brittle and legally sensitive; robots/ToS routing and
  licensed providers are mitigations, not guarantees.
- Cost estimates are approximate; the hard caps are the backstop.
- Per-item DAG cost (~4 jobs/item) sets the practical corpus ceiling
  at ~10^5 items until the deferred P6 batched-enqueue work.
- Another service entry across three compose files and seven env
  templates to keep in sync (an existing, known tax).

See `docs/spec-generate-collection.md` for endpoints, schemas, the
tool catalogue, collector interface, worker loop, migration DDL, and
the phased build plan. The third-party services the collectors call
(Brave / Exa / Tavily, Wikipedia, arXiv, Hacker News) and what their
terms ask of an operator are in `docs/third-party-terms.md`.
