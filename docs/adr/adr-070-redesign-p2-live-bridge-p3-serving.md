# ADR-070: Backend Redesign — P2 live-source bridge + P3 serving core

**Status:** Accepted
**Date:** 2026-07-31
**Relates to:** ADR-068 (P1 foundations), ADR-069 (P2 ingest core + opt-in front door), spec §4.2/§5.2/§6

## Context

Two deliverables land together because they meet in the middle: v2 live
datasets need a projection to be visible, and the serving layer needs
content to serve. This completes Phase 2 (all change legs consumed on the
v2 engine for git-backed live sources) and starts Phase 3 (layouts, ANN
search, and the compatibility layer that lets the CURRENT client render v2
datasets with zero client changes).

## Decisions

### P2: live sources sync through the job queue

1. **The watcher stays; the tick branches.** v2 datasets keep their
   LiveSourceWatcher (interval bookkeeping + webhook `sync_due` flags),
   but `tick_live_source` enqueues a `source_sync` job instead of calling
   `adapter.fetch_changes` on the event loop. The worker builds the
   adapter, fetches, translates, and ingests off-loop. One in-flight sync
   per dataset falls out of the queue's active-key unique index.
2. **At-least-once sync tokens.** Legacy persists `last_synced_sha`
   *before* processing (documented at-most-once — failed items are lost).
   The v2 sync persists the token ONLY AFTER `upsert_batch` commits; a
   crash in between re-delivers the same diff and content hashes make the
   re-delivery a no-op.
3. **Change-set translation** (`processing_server/ingest_v2.py`):
   new+modified → deliveries (the modified leg is consumed — the legacy
   dispatch drops it on the floor); deleted → explicit retractions
   (`upsert_batch` gained a delta-mode `retractions` argument feeding the
   same two-pass rename-rescue flow); renamed (old,new) → retraction +
   delivery, so pure renames relink with zero recompute and rename+edit
   decomposes honestly. Native identity = repo-relative path
   (clone-location independent); binary/oversized files are skipped loudly
   until the parser lane lands.
4. **Every legacy leg is guarded.** The tick's v2 branch never stages
   watcher buffers; the dispatch block drops (with a warning) anything
   staged for a v2 dataset; boot-time stuck-status recovery leaves v2
   datasets alone (their DAG is durable in the job table — a 'pending'
   flip would strand them behind the poller's v2 skip). Creation
   (`POST /create-live-url-dataset` with `settings.engine="v2"`) freezes
   the space, creates the v2 source row, and enqueues the initial sync.
5. **Worker step registration fixed**: worker processes now import the
   step modules (`shared.ingest`, `shared.analysis`, `ingest_v2`) —
   previously a real worker would have claimed jobs and failed every one
   with "no handler registered" (latent bug caught during this work).

### P3: projections, search, compat serving

6. **Projection plane** (`shared/analysis/projection.py`, tables from
   migration `c1d2e3f4a5b6`): `project_fit` writes a generation
   (first one self-promotes; later ones are `ready` — coexistence, D8);
   `project_transform` places new items into the promoted layout with the
   persisted model and removes retracted points — existing positions
   never move (stable-layout invariant, verified to exact equality).
   Methods: **pca** (default this phase — deterministic, numpy-only,
   model inline in `model_blob`, no storage dependency) and **umap**
   (optional import, model pickled to object storage; becomes the quality
   default with Phase 5's generational-refit work).
7. **Per-space ANN indexes**: partial HNSW expression indexes
   (`(vector::vector(dims))` per `space_id`) created when the signature
   freezes — validated against this repo's pgvector (planner uses them).
   Best-effort: without support, searches degrade to sequential scans and
   stay correct.
8. **`GET /v2/dataset/{id}/search`**: embeds the query with the FROZEN
   space signature (never deployment globals — the legacy
   wrong-model-search bug is structurally impossible here), pgvector
   cosine top-k over item embeddings, results carry promoted-layout
   coordinates.
9. **Compat layer** (`app_server/serving_v2.py`): v2 branches inside the
   existing slug endpoints serve legacy wire shapes from items +
   projection points — `/data` (unit-id ordered pagination), `/data/bounds`
   (3σ-clipped, `stream_key="id"`), `/topics` (`[]` until Phase 5),
   `/metadata` (fields computed from `item.metadata` JSONB, values keyed
   by wire ids), `/object/{id}` (chunk-ordinal reassembly).
   **Id-space bridge**: v2 wire ids = `item.id + 10^12`, so the shared
   `/object/{id}` endpoint disambiguates legacy objects from v2 items
   with zero client changes; ACL enforced through the bridge.

## Consequences

- A v2 CSV dataset uploads, embeds, projects, and **renders in the
  current client**; a v2 git dataset clones, syncs all four change legs,
  and re-embeds exactly what changed. Both verified end-to-end (102 tests
  across nine suites, live pgvector Postgres + real git; the app suite
  drives the real FastAPI app).
- Migration discipline correction: phase migrations now freeze their own
  table lists (a bare `create_all` in P1's migration started creating
  P3's tables early and collided — caught by the migration staircase
  test, which now pins the regression).
- Not yet: gdrive/push/local-folder v2 bridging (git first, per the phase
  plan), WS `data_updated` push for live v2 syncs (clients see updates on
  reload; the event feed rows exist), viewport tiling, topics.

## Post-review hardening

An adversarial review (five dimensions — legacy regression, sync semantics,
serving/search, projection math, queue/worker — every finding refuted or
confirmed against the real code) drove a coherent hardening pass. All fixes
are pinned by tests (`tests/test_redesign_review_hardening.py` + app-suite
additions); none relax prior tests.

**Failure is now terminal, visible, and recoverable** (was: one failed leaf
wedged the dataset forever):

- `fail()` parking a job as failed **cascades** to its queued dependents
  (transitively) — the claim gate requires deps `done`, so they could never
  run; leaving them queued also held their active-key unique-index slots,
  blocking any future re-enqueue. Cascaded rows carry "upstream job(s)
  failed" and release their slots.
- Terminal failures **flip the legacy dataset row to `error`** (worker,
  inline drain, and stale-lease sweep all propagate; conditional — a
  post-completion increment failure never demotes `complete`).
- `/dataset/{id}/reprocess` gained a **v2 branch**: live datasets enqueue a
  `source_sync` with `manual=True` (the ADR-059 pause override, honored by
  the step); CSV datasets refit a new generation with promote-on-complete
  (raw-batch retention for true re-ingest is Phase 4). This is the recovery
  path from `error`. The legacy `pending` flip would have stranded v2
  datasets (the poller skips them). `/append` rejects v2 datasets cleanly.
- **Empty files are never delivered** (a repo's `__init__.py` used to create
  an item whose parse step failed deterministically, burning its retries and
  erroring the batch); a file that *becomes* empty retracts.
- `complete()`/`fail()`/`heartbeat()` are **fenced by worker identity**: after
  a lease reclaim hands the job to another worker, the previous holder's
  writes match zero rows. Workers claim only their **registered kinds**, so a
  handler-less process can no longer poison jobs it can't run.

**Sync scheduling is reconciled, not diff-derived** (was: a retried sync
could mark a dataset complete while its first attempt's DAG still ran, with
no projection ever fitted):

- Projection + finalize gate on `result.jobs` ∪ the dataset's still-active
  item jobs; a no-change sync with no layout still enqueues the fit.
- A **full-state change set** (initial sync / lost token) is applied as a
  snapshot: items absent from the tree are retracted instead of ghosting.
  `GitChangeSet.full_state` marks the full-tree walk.
- **Adapter-filtered changes retract**: git's own listing filter (1MiB cap,
  extension exclusions) drops changed paths before ingest ever sees them —
  they now ride along as `filtered_files` and retract the previously-ingested
  item (the earlier `MAX_TEXT_BYTES` retraction alone was unreachable for
  git, whose cap is lower).
- An **empty first change set completes the dataset** (repo with no supported
  files) instead of stranding it on `processing` — the watcher only ticks
  complete datasets.
- **Webhook re-arm**: a trigger that collapses into an already-*running* sync
  sets `sync_due` again, so a push landing mid-sync is served by the next
  tick instead of waiting a full interval.

**Projection plane**:

- `project_fit` is **idempotent** (per-dataset advisory lock + same-
  generation short-circuit): a retry after crash-before-complete, or a
  reclaimed zombie's second run, can't write a duplicate generation or
  double-promote. `promote: true` in the payload promotes a refit generation,
  stepping the previous one back to `ready` (D8 coexistence).
- A batch **collapsing into a pending fit** merges its `depends_on` into the
  queued job (`enqueue` now unions deps); collapsing into a *running* fit
  chains a `place_missing` transform that reconciles every embedded item
  without a point once the fit promotes — no batch's items can silently
  miss the map.
- `project_transform` **chunks its IN clauses** (pg8000's extended protocol
  caps binds at 65535/statement — a monorepo-scale sync exceeded it), and
  transform content keys collapse large id lists to a digest.

**Serving parity**: metadata mixed columns resolve exactly like legacy (ANY
numeric value → numeric field, numeric values only); retracted items 404 on
`/object/{id}`; `addl` overlays across engine generations skip loudly (v2
overlays are Phase 5) instead of 500ing or plotting wrong coordinates, on
both the slug and id data endpoints.

**Deployment**: `LATENTLAB_JOB_WORKERS` now defaults to 1 in
`docker-compose.base.yaml` (inherited by prod-local/prod-proxy/slim) and
`docker-compose.cloud.yaml` — previously only the dev compose set it, so
every production stack silently accepted v2 uploads that nothing would ever
drain. Ghost-dataset creation is also fixed at the front doors: a failure
after the dataset row commits marks it `error` instead of leaving an
eternal `processing` spinner.

Confirmed clean without changes: v2 tick session lifetime + `syncing`-flag
clearing, search SQL injection-safety (only `int`-coerced `dims` is
interpolated; `space_id`/`k`/`q` are bind params), ACL on every v2 serving
path, per-dataset sync serialization via the active-key dedupe, PCA
robustness to degenerate inputs (1-item / identical / zero / 1-dim), and
`model_blob` JSONB float round-tripping.
