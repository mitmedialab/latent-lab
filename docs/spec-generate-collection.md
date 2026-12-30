# Spec: Generate — agentic dataset collection on the v2 engine

Companion to **ADR-073**. Implementation-level detail: service shape,
conversation/build lifecycle, agent tool catalogue, collector and
worker interfaces, HTTP endpoints, DB migration, deployment wiring,
client work, and the phased plan. Read ADR-073 first for the locked
decisions and the mutation-boundary rationale.

Everything here is grounded in the tree as of the initial public release;
file references are to that state.

---

## 1. Glossary

| term | meaning |
|---|---|
| **Generate** | the new upload tab / acquisition mode |
| **planning agent** | tool-using chat (app server) that scopes a brief into a plan |
| **plan** | structured, server-stored description of what to collect, from where, with what schema, caps, and refresh cadence |
| **approval** | the human-clicked endpoint that executes the stored plan — the only mutation path |
| **builder** | the `generate_collect` job handler: runs collectors, lands `ItemDelivery` batches through the v2 door |
| **collector** | a pluggable real-data source (search, fetch, open-data API, data-provider API) |
| **generate-worker** | the new portless container whose claim loop runs only `generate_*` job kinds |

---

## 2. Topology

```
 browser ── /upload?tab=generate ──▶ app-server (:8000, existing origin — no CORS/nginx change)
   │  POST /generate/conversations/{id}/messages   (SSE: planning agent, discovery tools)
   │  POST /generate/conversations/{id}/credentials (secret → Fernet, never to the model)
   │  POST /generate/conversations/{id}/approve     (creates dataset + enqueues generate_collect)
   │  GET  /generate/conversations/{id}/status      (job summary + event tail + counters)
   ▼
 postgres ◀── generation_* tables, job rows (kind=generate_*), dataset_event feed
   ▲
   │ claim(kinds=['generate_collect','generate_probe'])       SKIP LOCKED
 generate-worker (new container, no ports, N replicas, httpx — no browser)
   │  collectors → List[ItemDelivery]
   │  upsert_batch(snapshot=True) → persist_raw_batch → schedule_batch_followups
   ▼
 object storage ◀── retained batches v2/raw/{dataset_id}/batch-NNNN.json (ADR-071 pattern)
 processing-server workers ◀── drain parse/chunk/embed/item_embed/projection/topics (unchanged)
```

Transport is **DB + object storage only** — deliberately unlike the
push lane's shared volume, which exists only in the dev and
cloud stacks (`docker-compose.base.yaml` defines no
`live_sources_data`); this is what makes Generate portable to every
hosted stack and the documented K8s path.

---

## 3. Lifecycle

Conversation (`generation_conversation.status`):

```
scoping ⇄ (discovery tools, credential requests) ── propose_plan ──▶ plan_proposed
   ▲                                                                    │ (revise: back to scoping)
   └────────────────────────────────────────────────────────────────────┤
                        POST /approve (human) ──▶ approved ──▶ building ──▶ built | build_failed
```

Build state lives on **job rows + the event feed**, not on the
conversation: `approved` flips to `building` when the enqueued
`generate_collect` is observed running, to `built` when the dataset
reaches `complete` (finalize_ingest), to `build_failed` when the job
parks failed (which also flips the dataset to `error` via
`mark_dataset_error`, since the dataset is held in
`processing`/`updating` during the build — the documented condition
for that propagation, `shared/ingest/steps.py:471`).

Dataset rows follow the standard v2 lifecycle: created
`status='processing'` with `settings.engine="v2"`; `finalize_ingest`
flips to `complete`; failures → `error`; recovery via the existing
`POST /dataset/{id}/reprocess` v2 branches (see §8); deletion via the
standard `deleting` protocol.

Resumability: reopening the conversation replays
`generation_message` rows; an in-flight build streams nothing — the
status endpoint is polled (the homescreen-tile pattern).

---

## 4. Planning agent (app server)

Module `app_server/generate_chat.py`, structurally parallel to
`agentic_qa.py`: its own `SYSTEM_PROMPT`, its own
`build_generate_tools(conversation, session, user) -> (specs,
dispatch, proposals)`, driven by `run_agent_loop`
(`shared/ai_client/agent.py`) with `get_chat_client()` (Anthropic is
the only tool-capable provider today; the endpoint pre-checks
`supports_tool_use()` and 501s otherwise, same as `/qa-agent-stream`).
`max_parallel_tools=1` (shared SQLAlchemy session — same constraint
as QA). Iteration cap ~12; token budget
`LATENTLAB_GENERATE_TOKEN_BUDGET` (default 400_000 — cumulative
input+output across the turn's model calls; every call re-sends the
transcript, so a turn that reads N pages bills ~N²/2 page-loads);
wall-clock limits `LATENTLAB_GENERATE_TURN_SOFT_SECONDS` (default 480:
the loop is asked to wrap up) and `LATENTLAB_GENERATE_TURN_TIMEOUT_SECONDS`
(default 600: the stream reports `timeout` and closes while the turn
finishes in the background). Output cap 8192 tokens per call (room for
a large `propose_plan` input).

### 4.1 System prompt (intent)

- You plan real-data collection; you never fabricate data and you
  have no tool that creates anything.
- Ground every promise in discovery-tool results before proposing.
- Route ToS-bound asks (marketplace/social scraping) to a licensed
  `data_provider` collector or an open alternative, and say so.
- A source needing a login/API key → `request_credential`; you will
  never see the value.
- Finish scoping with `propose_plan`; the user must approve it in
  the UI before anything runs. Surface the deployment caps.

### 4.2 Tools

Discovery (read-only, cheap, run in-request):

| tool | notes |
|---|---|
| `list_collectors` | registry snapshot: what is deployed, what is credentialed, cost models |
| `web_search(query, k)` | search API (`LATENTLAB_SEARCH_PROVIDER`/`_API_KEY`; free tier OOTB) |
| `fetch_url(url)` | httpx GET + text extraction; robots-aware on every redirect hop; size-capped (`MAX_READ_CHARS`), with a `Links (N):` section of absolute same-site-first hrefs so the agent navigates instead of guessing URLs; JSON/XML API responses are rendered readable, PDFs get an explicit "cannot read" error. At most `LATENTLAB_GENERATE_MAX_PAGES_PER_TURN` (6) successful fetches per turn — past that the tool tells the agent to report back; re-reading a page is served from a per-turn cache. No Playwright in the app server (its image ships no browsers by design) — JS-heavy probing degrades to `generate_probe` (below) |
| `query_open_dataset(source, query, n)` | sample rows from open APIs (Wikipedia, arXiv, HN, …) |
| `probe_data_provider(provider, params)` | dry-run estimate via a short `generate_probe` job when the probe needs the worker runtime or a credential; the tool blocks on the job result (SSE keeps the client informed via `tool_start`) |

Proposals (structured, no side effects beyond conversation rows):

| tool | effect |
|---|---|
| `request_credential(provider, kind, why)` | validated, appended to the conversation's pending-credential list; rendered by the client as a secure form |
| `propose_plan(plan)` | validated against the Plan schema, the per-collector params contract (`web_fetch` needs `params.urls`, `open_data` needs `source` ∈ wikipedia/arxiv/hackernews + `query`, `web_search` needs `query`; collectors registered `available=False` — `data_provider` until P3 — are refused) **and the deployment caps**, stored on `generation_conversation.plan`, status → `plan_proposed`; every page the turn read successfully is merged into `provenance.consulted_urls` and (when the model left them out) `provenance.sample_urls`, so the approval card always lists clickable sources; rendered as the approval card |

`web_search` is only in the roster when `LATENTLAB_SEARCH_API_KEY` is
set (otherwise the system prompt says search is unconfigured and points
at page links + open data). The first user message becomes the
conversation title (60 chars) until a plan names it.

Dispatch mirrors QA's hardening: unknown tool → error string; every
tool result truncated; robots.txt and the SSRF guard enforced inside
`fetch_url` (terms-of-service routing is an instruction in the system
prompt, not a server-side list); per-conversation identity threaded as
`user=` (the `_can_view`/owner coercion patterns from
`agentic_qa.py` apply to any dataset-referencing tool).

### 4.3 Wire protocol

`POST /generate/conversations/{id}/messages` streams the SSE
vocabulary of `agentic_qa_stream.py`, extended (`X-Accel-Buffering:
no`; the turn runs on a daemon thread with its OWN database session —
FastAPI tears the request session down before a `StreamingResponse`
body runs, and a client that disconnects mid-turn must not take the
turn's persistence with it):

| event | payload | notes |
|---|---|---|
| `tool_start` | `{name, preview}` | `preview` is the page URL for `fetch_url`, the query for searches / open data, the plan title for `propose_plan` |
| `tool_end` | `{name, preview, result_preview, ok}` | `ok=false` when the tool reported an error (robots refusal, HTTP status, no search key) |
| `text_delta` | `{chunk}` | |
| `retry` | `{attempt, delay_seconds, reason}` | the loop is retrying a transient provider error (429/529/overloaded) — never after text has streamed |
| `done` | `{answer, conversation_status, pending_credentials, proposed_plan, sources, stop, truncated}` | directives arrive only here (the QA convention); `answer` is never blank — an empty wrap-up gets a stop-reason fallback |
| `error` | `{message, code, status?, recoverable, partial_answer, sources}` | `code` ∈ `provider_busy` · `provider_auth` · `provider_rejected` · `not_supported` · `agent_error` · `timeout` · `turn_in_flight` · `not_found`; `message` is written for the user |
| `: keepalive` | comment line | every `KEEPALIVE_SECONDS` (15) while the agent is silent, so a proxy never sees an idle stream (nginx's default `proxy_read_timeout` is 60s and a large tool_use generation emits no text) |

`sources` is the consulted-source list derived from the dispatch
trace: `[{kind: page|search|open_data, url, title, ok, note}]`, pages
deduped by URL, capped at `MAX_SOURCE_ENTRIES` (40). The client
renders it under every assistant turn as clickable links (and, during
the turn, as a live activity log naming each page as it is read). The
wrap-up call the loop makes when it cuts the model off keeps the tool
definitions attached and sets `tool_choice: none` — the Anthropic API
rejects a transcript holding `tool_use`/`tool_result` blocks when the
request defines no tools, which used to turn every capped turn into a
400 error.

One turn at a time per conversation: `POST …/messages` and
`POST …/approve` 409 with `detail = {code: "turn_in_flight", message}`
while a previous turn is still running — including one whose stream
already closed on the hard timeout. "Running" is detected two ways:
the in-process claim (expires after `turn_max_age_seconds` = hard
timeout + 15 min, so a wedged fetch never pins a conversation until
restart) and, because multi-worker uvicorn profiles have no shared
memory, the transcript itself (`turn_in_flight_db`: the last row is an
unpaired user message younger than that lifetime). Error messages shown
to users, stored on the row, or replayed to the model never carry raw
exception text: unexpected errors name only the exception class, a
definite provider rejection quotes a `sanitize_error_text`-redacted
line, and the replay marker is `[Reply interrupted: <code>]`. Consulted
sources keep only http(s) URLs (the model can pass anything to
`fetch_url`), and a retry that succeeds supersedes an earlier failure
of the same page. Every fetch has a wall-clock cap
(`FETCH_TOTAL_SECONDS`, 45 s) on top of httpx's per-chunk timeout, and
robots.txt bodies are capped at 512 KiB.

History: user/assistant turns are persisted to `generation_message`
and replayed as flattened text turns (the QA `chat_history` shape) —
tool traces and the sources list are stored on the assistant row
(`content.tool_trace`, `content.sources`, `content.stop`) for audit
and for `GET /conversations/{id}`, but never re-enter model context.
The user's message is stored BEFORE the loop; a failed turn is
persisted beside it with the partial text and an `error` marker
(`content.error = {code, message}`) so the transcript stays paired,
reopening shows what happened, and the next turn replays the partial
text (or a short "reply interrupted" note — an empty assistant
message would be rejected by the provider on every later turn).

### 4.4 Credential capture

`POST /generate/conversations/{id}/credentials`
`{provider, kind, secret}` → encrypted via `shared/auth/crypto.py`
(`enc::` envelope, `LATENTLAB_ENCRYPTION_KEYS` — already a hard boot
gate when `DB_LOCAL != true`) into `generation_credential`; response
carries only `{credential_id, provider}`. The next agent turn sees
"credential supplied for <provider>". Values are decrypted only
inside the generate-worker at collect time; no read endpoint returns
them; they are excluded from logs and from any settings surface (the
`_SAFE_SETTINGS_KEYS` posture — unknown keys hidden by default).

---

## 5. The Plan object

Stored server-side on `generation_conversation.plan` (JSONB); the
approval endpoint executes the stored plan, never a client-echoed
copy.

```jsonc
{
  "title": "Amazon blow-dryer reviews",
  "sources": [
    {
      "collector": "data_provider",
      "provider": "apify/amazon-reviews",
      "params": {"category": "blow dryers", "marketplace": "US"},
      "credential_id": 12,                 // null for free sources
      "estimated_items": 12000,
      "estimated_cost_usd": 4.80
    }
  ],
  "schema_hint": {                         // collected fields → ItemDelivery
    "title": "review_title",
    "parts": ["review_body"],              // each listed field → ContentPart(field=...)
    "date": "review_date",
    "link": "review_url",
    "native_id": "review_id",              // stable id ⇒ incremental re-collection is free
    "metadata": ["rating", "verified_purchase", "product_asin"],
    "group": "rating"                      // → metadata['group'], field_map convention
  },
  "refresh": {"mode": "one_shot"},         // or {"mode": "live", "interval_seconds": 86400}
  "caps": {"max_items": 20000, "max_bytes": 524288000, "max_cost_usd": 10.0},
  "provenance": {"tos_note": "licensed via provider", "sample_urls": ["..."]}
}
```

Validation at `propose_plan` time: collectors must be registered;
credentialed sources must reference a supplied credential; caps are
clamped to the deployment maxima; `native_id` guidance is enforced
(an unstable id turns every re-collection into retract+create — the
engine gotcha — so collectors must nominate a stable id field or
accept content-hash row identity like the CSV door's `row:` scheme).

Items delivered as named `ItemDelivery.parts` get the `fields` chunk
strategy automatically (the auto-rule: more than one part, OR a lone
part whose field is not `text`); a plain single-`text` delivery gets
`word_window`. (`whole` is caller-selected only, for the
provided-vector lane — not used in v1.)
Embedding is left to the pipeline (no provided-vector lane in v1);
the space is frozen at dataset creation by `ensure_primary_space`
from the user/tenant/request settings seed
(`build_dataset_settings_seed`), per the ADR-069 invariant.

---

## 6. Collector interface

`shared/generate/collectors.py` — registry mirroring
`shared/live_sources.py` (`register_collector(spec)`,
`get_collector_spec`, `all_collector_specs`, `build_collector`), with
impls lazy-imported from `generate_worker/collectors/` (worker-side)
and the in-request discovery subset importable by the app server.

```python
@dataclass
class CollectorSpec:
    kind: str                # "web_search" | "web_fetch" | "open_data" | "data_provider"
    label: str
    impl: str                # "generate_worker.collectors.web_fetch:WebFetchCollector"
    free: bool               # usable with no user credential
    credential_schema: Optional[dict]   # JSON-Schema for request_credential
    respects_robots: bool
    cost_model: Optional[str]           # human-readable unit cost for estimates
    probe_in_worker: bool    # True ⇒ probe runs as a generate_probe job

class Collector(Protocol):
    async def probe(self, params: dict, cred: Optional[str]) -> ProbeResult:
        """estimated_items, estimated_cost_usd, sample items."""
    async def collect(self, params: dict, cred: Optional[str], caps: Caps,
                      emit: Callable[[CollectedItem], Awaitable[None]]) -> CollectStats:
        """Stream normalized items until exhausted or emit raises CapReached."""
```

`CollectedItem` is the collector-neutral row (`native_id`, `title`,
`fields: dict`, `date`, `link`, `metadata`, `source_url`); the
builder maps it through `schema_hint` into `ItemDelivery`. robots.txt
and SSRF enforcement lives inside `web_fetch.collect`; caps are
enforced by the builder around `emit`.

v1 palette (ADR-073 §3): `web_search`, `web_fetch` (httpx, in-chat and in
the worker — the Playwright rendering lane once planned here was never
built, and the browser runtime has since left the image), `open_data`,
`data_provider`. Adding a collector = spec + impl module; the agent
discovers the palette at runtime via `list_collectors`, so honesty
tracks deployment reality.

### 6.1 `web_fetch` contract

`params {urls: [...], records_path?, next_path?, max_pages?}`
(validated at `propose_plan`: http(s) only, `.pdf` URLs refused,
`max_pages` clamped to 1–100). What one URL yields depends on the
body, and the SAME code decides it in both places — the agent's
`fetch_url` tool prefixes every JSON/XML/CSV read with a
"Collection preview" line, and the worker's collector emits exactly
that (`shared/generate/records.py`):

| body | items |
|---|---|
| HTML (`text/html`, `xhtml`) | one item: extracted page text (`content`) |
| JSON (`application/json`, `+json`, ndjson) | one item **per record**: the document when it is a list, else the record list under a well-known wrapper key (`results`, `data`, `items`, …, searched ≤3 levels) or under `records_path`; nested objects flatten to dotted fields (`sponsor.name`), HTML in values is stripped; `native_id` = endpoint `#` id-like field when present, else content identity |
| XML / Atom / RSS | one item per `<entry>` / `<item>` (or the most repeated child element, or `records_path` tag); `<link rel=alternate>` → link |
| CSV / TSV | one item per row |
| `text/*` | one item |
| PDF, binaries | skipped, with the reason |

Pagination: `max_pages > 1` follows a JSON next-URL (`next`,
`links.next`, … or `next_path`), an Atom `<link rel="next">`, or a
`Link: rel="next"` header — every hop through the SSRF guard. The
collector's stats carry `{urls, pages, items, skipped: [{url,
reason}], reasons: {reason: count}}`; the builder stores them on the
job outcome (`sources[].diagnostics`), counts `skipped_urls` on the
`generate_complete` event (surfaced by the status endpoint), and — when
a first collection lands nothing — folds the histogram into the
failure message (`web_fetch: 0 items (12 URL(s) tried — skipped: 7×
PDF …; 3× HTTP 403 …) e.g. <url> → <reason>`), so "0 items" always
says why.

---

### 6.2 Third-party terms

The collectors reach third-party services under the operator's own keys and
read third-party content: `web_search` calls Tavily, Exa or Brave Search
(commercial APIs, each under its own terms); `open_data` reads Wikipedia
(CC BY-SA — the attribution and share-alike obligations travel with a
dataset built from it and with anything republished from that dataset),
arXiv and Hacker News via Algolia; `web_fetch` reads pages whose content
stays under its publisher's copyright. `docs/third-party-terms.md` lists
each source and what its terms ask of an operator.

## 7. Builder: job kinds and the worker container

### 7.1 Job kinds

Registered in `shared/generate/steps.py` via `@step(...)`
(import-safe: legacy-DB imports stay lazy inside handlers, matching
`shared/ingest` discipline):

- **`generate_collect`** — payload `{dataset_id, conversation_id,
  manual?: bool}`; key_inputs `{"dataset_id": id, "kind":
  "generate_collect"}` + `force=True` — the `source_sync`
  one-in-flight idiom, including the `_newly_enqueued` check and
  re-arm/patch handling when an enqueue collapses into an active job.
- **`generate_probe`** — payload `{conversation_id, collector,
  params, credential_id?}`; short dry-run, result stored on the job
  row (`result` JSONB) for the blocking discovery tool to read.

`generate_collect` handler flow:

1. Liveness: dataset row gone → return (worker guard already purged);
   `status=='deleting'` → skip without terminal write (worker-loop
   behavior for free, since the job carries `dataset_id`).
2. Load plan from the conversation row; decrypt credentials.
3. Run collectors, mapping to `ItemDelivery` via `schema_hint`;
   enforce caps around `emit`; skip empty/whitespace items (the
   parse step hard-fails on empty content — deliver nothing instead);
   append `generate_progress` events (`shared/events.append_event`)
   every N items with `{collected, bytes, cost_usd}`.
4. **Re-check `_dataset_liveness`** (collection can run minutes —
  the `sync_dataset_to_v2` pattern) before the first write.
5. `upsert_batch(session, source, deliveries, space_id,
   snapshot=True)` → `persist_raw_batch(session, source, deliveries)`
   (best-effort retention, after the batch lands — the CSV door's
   order) → `schedule_batch_followups(...)` (the ONLY correct
   followup scheduler — it reconciles against still-active DAG jobs;
   imported from `shared.ingest.engine`, it is not re-exported at the
   package root).
6. Cap breach → still land what was collected, then record
   `{"partial": true, "reason": ...}` in the job result and a
   `generate_partial` event; the dataset completes normally with a
   visible partial marker in the conversation status.
7. A FIRST collection that delivers nothing raises with the per-source
   reasons instead of completing an empty "built" map: when every source
   ran to completion and matched nothing the raise is a
   `NonRetryableStepError` (`shared.jobs`) — the worker parks the job at
   once (`fail(..., retry=False)`), the dataset flips to `error`, and
   `root_failure` shows why; when a collector raised (possibly
   transient) the plain `RuntimeError` keeps the queue's backoff ladder. A user cancel is not a
   failure, and an empty re-collection over an existing corpus keeps
   the no-wipe semantics. The first emitted item reports
   `generate_progress` immediately so small plans show real progress.

Idempotency: at-least-once execution is safe end-to-end — re-running
`collect` re-delivers items whose content hashes make them no-ops in
`upsert_batch`; `persist_raw_batch` appends a new retained batch
(same as repeated CSV uploads); progress markers are events, not
tokens. Nothing is persisted before the batch commits (the ADR-070
ordering rule).

### 7.2 generate-worker container

`generate_worker/main.py`: a claim loop modeled on
`processing_server/jobs_worker.py` but passing an **explicit kinds
list** — `claim(session, worker, kinds=["generate_collect",
"generate_probe"])` — never `registered_kinds()`, because the worker
must import `shared.ingest` (for `upsert_batch`; and
`shared.ingest.engine` for `schedule_batch_followups`, which is not
re-exported at the package root) and the package import registers the
DAG step handlers in-process; an explicit list keeps this worker from
claiming them. Heartbeat thread at lease/3; worker id
`f"{HOSTNAME}:generate-{i}"`; `complete`/`fail` always pass
`worker=` (fencing). Pool size `LATENTLAB_GENERATE_WORKERS` (code
default 0). Stale leases are recovered by the processing-server
pool's global kind-agnostic sweep (`requeue_stale`), which must stay
running — documented dependency; the worker also runs its own sweep
guarded by an advisory lock so single-stack deploys aren't reliant
on ordering.

A small supervisor thread also runs the **refresh due-scan** (§9)
and, mirroring the worker-loop guards: claims where the dataset row
is gone → `purge_v2_dataset` + skip.

Dockerfile: derived from `processing_server/Dockerfile` (multi-stage,
CPU torch not needed — trim to httpx + `/shared`; no browser); mounts no
volumes; env: DB_*, storage,
`LATENTLAB_ENCRYPTION_KEYS`, caps, collector keys.

---

## 8. HTTP API (app server, `/generate/*`)

All authenticated via the existing resolver (cookie or `lk_` API
key); all conversation routes owner-scoped (`owner_id ==
str(user.id)` — string coercion, the `_is_owner` gotcha).

| method + path | purpose |
|---|---|
| `GET /generate/availability` | `{available: bool, reasons: [...]}` — tool-capable chat provider AND `LATENTLAB_GENERATE_WORKERS > 0` advertised by env AND registry non-empty. Server component probes this to gate the tab (the `liveFoldersAvailable` pattern) |
| `POST /generate/conversations` | create; returns `{conversation_id}` |
| `GET /generate/conversations` | the user's conversations (resume list) |
| `GET /generate/conversations/{id}` | transcript + status + plan + dataset_id |
| `POST /generate/conversations/{id}/messages` | user turn → SSE stream (§4.3) |
| `POST /generate/conversations/{id}/credentials` | store secret (§4.4) |
| `POST /generate/conversations/{id}/approve` | execute stored plan: create dataset row (`engine="v2"`, `status='processing'`, settings seed) + `ensure_primary_space` + `Source(adapter_type='generate', config={plan, field_map, raw_batches: []})` + enqueue `generate_collect`; failure rolls back and marks `error` (the `/create-live-url-dataset` ghost-prevention pattern). 409 if no stored plan / already approved |
| `GET /generate/conversations/{id}/status` | `{conversation_status, dataset_id, dataset_status, jobs: dataset_job_summary(...), recent_events: latest_events(...), collected, partial, root_failure}` — the `get_processing_status` composition; `root_failure` is the FIRST failed job that is not an `upstream job(s) failed` cascade victim (`shared.jobs.status.root_failure`), i.e. what actually broke |
| `POST /generate/conversations/{id}/cancel` | cooperative: sets a `cancel` marker the builder honours at run entry (a cancel issued while the job waits for a worker stops it before the first fetch), every 50 items, and at least every 5 s; the job completes as cancelled-partial. The flag is cleared wherever a run is enqueued (approve, the refresh due-scan, `/reprocess`), never consumed by the run |

Reused endpoints, no changes needed: `DELETE /dataset/{id}` (marks
`deleting`; `purge_v2_dataset`; captures `raw_batches` keys and
deletes blobs), tile progress polling, all serving_v2 read paths.
`POST /dataset/{id}/reprocess` gains one small branch: source
`adapter_type == 'generate'` → prefer the retained-batch `reingest`
path (already generic); a `?recollect=1` variant enqueues
`generate_collect` with `manual=True` instead (pause override
semantics identical to `source_sync`).

---

## 9. Refresh (live mode)

`refresh.mode == "live"` at approval time sets
`sync_interval_seconds` and leaves `sync_paused=false` on the
dataset row, reusing the ADR-059 columns for their backend semantics.
Note the existing pause *controls* do NOT light up for free: both the
homescreen tile pause button (`HomeApp/index.tsx:737`) and the
settings drawer's live-source section (`Settings/index.tsx:64-66`)
are gated on `data_type === 'live_folder' && source_type`, which
csv-shaped generate datasets fail — P4 extends both conditions to
generate-sourced datasets. The generate-worker supervisor scans
every ~30s for generate-sourced datasets where `status='complete'`,
not paused, and `last_synced_at` (maintained by the builder) is
older than the interval → enqueue `generate_collect` (one-in-flight
key). The live-source watcher is untouched (generate datasets are
`data_type='csv'`-shaped, not `live_folder`, so it never sees them).

Incremental economics come from the engine: stable `native_id` +
unchanged content → `unchanged` leg no-ops; disappeared items are
retracted by `snapshot=True`; changed items re-embed only changed
parts. A re-run executes the *approved* plan verbatim — scope changes
require a new conversation round and a new approval.

---

## 10. Migration

New revision chained from head `e3f4a5b6c7d8`
(`sql/migrations/versions/`, hand-picked 12-hex id, frozen table
list, `checkfirst=False`, raw `DROP ... CASCADE` downgrade — the
established v2 convention; note the true path is `sql/migrations/`,
not CLAUDE.md's stale `sql/alembic/`). Tables on `V2Base`; ids
plain integers; **no FKs into legacy `dataset`**:

```sql
generation_conversation(
  id BIGSERIAL PK,
  owner_id TEXT NOT NULL,           -- str(User.id), matches Dataset.owner_id convention
  title TEXT,
  status TEXT NOT NULL DEFAULT 'scoping',
  plan JSONB,
  dataset_id BIGINT,                -- plain int, set at approval
  cancel_requested BOOLEAN DEFAULT FALSE,
  created_at/updated_at TIMESTAMPTZ
);                                   -- INDEX (owner_id, updated_at)

generation_message(
  id BIGSERIAL PK,
  conversation_id BIGINT NOT NULL REFERENCES generation_conversation(id) ON DELETE CASCADE,
  role TEXT NOT NULL,               -- user | assistant | tool
  content JSONB NOT NULL,
  created_at TIMESTAMPTZ
);

generation_credential(
  id BIGSERIAL PK,
  conversation_id BIGINT NOT NULL REFERENCES generation_conversation(id) ON DELETE CASCADE,
  owner_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  kind TEXT NOT NULL,               -- api_key | oauth_refresh | basic
  secret_ciphertext TEXT NOT NULL,  -- enc:: envelope, shared/auth/crypto.py
  created_at TIMESTAMPTZ
);
```

v2-internal FKs cascade (conversation → messages/credentials);
dataset deletion does NOT delete the conversation (the chat is the
user's record) — the status endpoint reports the dangling
`dataset_id` as deleted. `purge_v2_dataset` needs no change (job,
event, source, item rows are already covered; retained blobs are
already captured-then-deleted by the DELETE endpoint).

`PipelineSettings` is `extra='forbid'`: no new settings keys are
introduced in v1 (the plan lives on the conversation/Source config),
which also keeps the agent-facing `_SAFE_SETTINGS_KEYS` surface
unchanged. If a key becomes necessary, it must be added to the model
and its vendored MCP copy (`test_mcp_settings_schema_parity.py`).

---

## 11. Deployment wiring

Compose — three files take service entries, four entries total (the
documented recipe):

- `docker-compose.yaml`: `generate-worker` + `generate-worker-cloud`
  twins (profiles `local-storage` / `cloud-storage`), env blocks
  enumerated explicitly (no env_file passthrough exists).
- `docker-compose.base.yaml`: one entry → inherited by prod,
  local-prod, slim. Slim keeps it (Generate is API-provider-shaped);
  operators can zero `LATENTLAB_GENERATE_WORKERS`.
- `docker-compose.cloud.yaml`: one entry.
- Electron: **nothing** — no service-manager module, no env.

Env vars (added to compose env blocks — the
`LATENTLAB_V2_PUSH_DATASETS` template-only trap is explicitly
avoided — and to all seven `env.*.template` files as
placeholders/comments; `env.electron.template` gets only a commented
`# LATENTLAB_GENERATE_WORKERS=0`):

```bash
LATENTLAB_GENERATE_WORKERS=1        # compose default; code default 0
LATENTLAB_GENERATE_MAX_ITEMS=20000
LATENTLAB_GENERATE_MAX_BYTES=524288000
LATENTLAB_GENERATE_MAX_COST_USD=10.0
LATENTLAB_GENERATE_TOKEN_BUDGET=400000
LATENTLAB_GENERATE_TURN_SOFT_SECONDS=480     # ask the loop to wrap up
LATENTLAB_GENERATE_TURN_TIMEOUT_SECONDS=600  # close the stream with `timeout`
LATENTLAB_SEARCH_PROVIDER=          # tavily | exa | brave (pick at P1)
LATENTLAB_SEARCH_API_KEY=           # optional; free tier without
ANTHROPIC_API_KEY=                  # already flagged template debt in the
                                    # open-source runbook; fixed here
```

The chat side needs zero new deployment surface: same origin, same
CORS list, same nginx routes, same cookie auth. Port 8766 and the WS
are untouched.

Naming: per the open-source runbook, no instance-specific names —
`generate` as `adapter_type`, `generate_*` job kinds,
`/generate/*` routes.

---

## 12. Client

- **Tab**: append `{value: 'generate', label: 'Generate', icon:
  'asterisk', content: <GenerateUpload/>}` to `baseTabs` in
  `client/src/app/upload/UploadPage.tsx`, conditionally on a new
  `generateAvailable` prop probed by the server component
  (`upload/page.tsx` forwards cookies to
  `GET /generate/availability` — the `liveFoldersAvailable`
  pattern). Belt-and-braces: also skip when `useIsElectron()`.
  Note tabs are uncontrolled Radix — `?tab=generate` deep-links only
  on initial load, which is the existing behavior for all tabs.
- **Chat**: `features/upload/generate/` components; SSE reader
  extracted from `components/Qa/utils.ts` into `lib/sse.ts` (resolves
  with `done` / `error` / `ended` — the last meaning the body closed
  without a terminal event, rendered as a "connection lost, reload"
  card); raw `fetch` with `credentials:'include'`. `Transcript.tsx`
  holds the presentational pieces: a live activity log naming every
  page as it is read (linked), a "Sources consulted" list under each
  assistant turn (persisted server-side, so it survives reload), a
  cut-short notice when `stop != answered`, and an inline error card
  with Retry / Reload conversation / New conversation — the transcript
  is never left blank, and an assistant turn with no text renders an
  explicit "(no reply)" line rather than an empty bubble. Toasts stay
  as a secondary signal only.
- **Credential form**: rendered from `pending_credentials` in the
  `done` payload; posts the secret directly; never echoes it into
  chat state.
- **Approval card**: renders the stored plan (sources, estimated
  items/cost, schema, refresh cadence, caps) plus the pages it draws
  on (`provenance.sample_urls`, clickable); when those are present a
  checkbox "I have checked these sources" gates the single primary
  action → `POST .../approve`.
- **Build progress**: poll `GET .../status` (10s base, 1.5× backoff
  capped at 60s — the HomeApp polling pattern); the panel names the
  active pipeline stage from `jobs.counts` ("embed: 2 running, 10
  queued"), says "waiting for a worker" only when jobs are queued and
  none run, shows `root_failure` on error with a **Re-collect** button
  (`POST /dataset/{id}/reprocess`); on `built`, link to the map
  (`/{slug}`). A conversation whose turn is still running server-side
  (`GET .../{id}` → `in_flight`) shows a pending row and re-fetches
  every 5 s until the reply lands.
  Toasts (5s auto-dismiss) only for terminal transitions; the
  persistent surface is the conversation page + the homescreen tile,
  which already renders `processing`/`error`/`deleting` states for
  v2 datasets unchanged.
- No changes to map view, tiles, or WS plumbing.

---

## 13. Security posture (normative)

1. **Mutation boundary**: no agent tool creates, modifies, or
   deletes anything. The stored plan is executed only by
   `POST .../approve` under the owner's session. Injected text in
   scraped content can at most shape a proposal the human reads.
   ADR-065's rule and the system-access-v2 confused-deputy analysis
   are preserved verbatim on the map-chat surface and honored in
   spirit here.
2. **Secrets**: Fernet at rest; decrypted only in generate-worker;
   never in agent context, logs, or read endpoints; conversations
   and credentials are owner-only rows.
3. **SSRF/scope**: `fetch_url` and worker fetches deny link-local /
   private-network targets (re-checked on every redirect hop) and
   respect robots.txt, which is deliberately fail-open: a robots.txt
   that cannot be fetched does not block the page. There is no
   server-enforced terms-of-service list. Routing ToS-bound targets to
   licensed providers or open alternatives is an instruction in the
   planning agent's system prompt, and the human approving the plan is
   the control. (The ADR-071 folder-door precedent:
   server-side fetching capabilities ship disabled-by-default or
   allowlisted where they touch deployment-local resources.)
4. **Caps are server-enforced** at plan validation AND in the
   builder; the model's numbers are advisory only.
5. **Provenance**: plan + estimates persist on the conversation;
   actuals (per-source counts, sampled URLs, cost) persist in the
   job result and `generate_progress`/`generate_partial` events;
   `Source.config` records the plan the dataset was built from.

---

## 14. Tests

Following the redesign suites' shape (Postgres-backed parts gated on
`TEST_DATABASE_URL` with pgvector):

- `tests/test_generate_plan_flow.py` — conversation lifecycle,
  plan storage/validation, approve creates dataset + space + source
  + job, ghost-prevention on failure, owner scoping, 501 without
  tool-capable provider.
- `tests/test_generate_builder.py` — collect→deliveries mapping,
  caps/partial, at-least-once re-run no-ops, retained batches +
  reingest parity, liveness/delete guards (the
  `test_delete_while_processing.py` seams), kind-isolation (a
  generate-worker claim never takes DAG kinds; a processing worker
  never takes `generate_*`).
- `tests/test_generate_credentials.py` — encryption envelope, no
  plaintext in transcript/logs/read endpoints.
- Client: type-check + the availability-gated tab render.

---

## 15. Phases

**P0 — substrate.** Migration; `shared/generate/` (registry +
steps skeleton); `generate-worker` in the three compose files (four
service entries); env templates; `GET /generate/availability`;
kind-isolation tests. *Ship: inert but deployable everywhere.*

**P1 — plan → build → map, free sources.** Planning chat (SSE) with
`web_search`/`fetch_url`/`open_data`/`list_collectors` +
`propose_plan`; approve endpoint; `generate_collect` landing through
the v2 door; client tab + chat + approval card + status polling.
*Ship: brief → approve → real dataset on the map.*

**P2 — robustness.** Caps/partial/cancel; `generate_progress`
events; `/reprocess` branch + `recollect`; provenance surfaces;
delete-parity tests; SSRF/robots hardening pass.

**P3 — credentials + paid sources.** `request_credential` flow,
`generation_credential`, `data_provider` collectors (Apify/Bright
Data), `generate_probe` worker probes with cost estimates.

**P4 — live refresh.** Due-scan, ADR-059 knob reuse, incremental
re-collection; extend the tile/drawer pause controls (gated on
`live_folder` today) to generate-sourced datasets; connector-backed
collectors (Drive/Sheets/git) if still wanted.

Each phase is independently shippable; nothing touches the legacy
pipeline, the existing doors, or the map chat.

---

## 16. Deferred / open

- **Search provider default** (Tavily vs Exa vs Brave) — free-tier
  terms at P1.
- **Corpus ceiling**: ~10^5 items (4 jobs/item) until the P6
  batched-enqueue work lands; the item cap default (20k) sits well
  inside it.
- **Provided-vector lane** for collectors that ship embeddings —
  supported by the engine already; not in v1.
- **Multi-plan conversations** (several datasets from one chat) —
  schema permits it (plan per approval) but v1 UI is one plan per
  conversation.
- **Other tool-capable chat providers** — Generate lights up
  automatically wherever `chat_with_tools` grows beyond Anthropic.
