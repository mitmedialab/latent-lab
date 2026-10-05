# ADR-069: Backend Redesign Phase 2 (core) — Universal diff ingest engine

**Status:** Accepted
**Date:** 2026-07-30
**Relates to:** ADR-068 (P1 foundations); the phased specification §2 (content plane), §4.2 (DAG)

## Context

Phase 2 flips ingestion onto the v2 engine. This ADR covers the phase's core
(`shared/ingest/`): the batch-diff engine and the parse→chunk→embed→item_embed
DAG steps. Front-door wiring (upload endpoints, live-source adapter bridging)
builds on this and lands incrementally within the phase.

## Decision

1. **Universal diff.** Every source delivers batches of `ItemDelivery`
   records; `upsert_batch` applies one rule everywhere: upsert by
   `(source, native_id)`, compare content hashes — unchanged → no-op,
   changed → new item version + targeted invalidation, missing (snapshot
   batches) → retract, unknown-id-with-known-hash → rename. Diffing is
   **two-pass**: retraction candidates are collected untouched first so
   rename detection can rescue them with all derived rows intact (a rename
   costs zero recompute); only unrescued candidates are retracted.

2. **Content keys certify work only while its outputs exist.** Discovered by
   test: a retracted item's re-delivery carries the same content hash, whose
   DAG keys are already `done` — but retraction deleted the outputs. Any
   path that deletes derived rows must re-enqueue with `force=True`
   (reactivation, and modification — which covers the A→B→A edit cycle).
   This is the invariant that keeps checkpointing-via-identity honest.

3. **Inline text rides in job payloads at enqueue time** (parse + chunk),
   so concurrent workers never observe half-built jobs; binary content flows
   as object-storage refs (`raw_ref`) and mounts the parser integration at
   the `parse` step later in the phase. Payload text is bounded by item
   size; the object-storage `parsed_ref` path replaces it for large/binary
   content when the Docling integration lands.

4. **Embedding is space-frozen.** `ensure_primary_space` resolves
   provider/model once at dataset creation (dataset settings → role
   resolver) and freezes them on the space row; the `embed` step builds its
   client from the space, never the deployment globals — making ADR-056's
   per-dataset model selection real. `dims=0` is the not-yet-frozen
   sentinel; the first batch freezes dims + signature, and mismatched
   writes raise `SpaceSignatureError` (ADR-053's 409, generalized).

5. **Default chunking is `word_window`** (300 words, 30 overlap,
   char-offset spans, ordinal reassembly), deterministic and offline. The
   strategy field and ChunkSet versioning are how Docling-structure and
   token-budget strategies plug in without schema change.

## Addendum: multi-field items + opt-in CSV front door

6. **Multi-field items (spec §2.3).** `ItemDelivery` carries content
   *parts* (`{field, text | media_ref, modality}`); the item hash
   canonicalizes over parts in order. The `fields` chunking strategy emits
   field-tagged chunks (`span.field` = source column) — every unstructured
   column of a row gets its own addressable embedding; a mapped image
   column becomes an image-modality media chunk (embedded when the media
   lane lands). The embed step **reuses vectors by chunk content hash**
   within (dataset, space): editing one column of a row re-embeds only
   that column (modification *supersedes* old chunk sets instead of
   deleting them, and `item_embed` GC's them after the new aggregate),
   and identical field values across rows cross the provider once.

7. **Opt-in per dataset until Phase 4** (product decision):
   `settings.engine = "v2"` (new `PipelineSettings.engine` field —
   settable at upload, via PATCH, and from MCP tools). `POST /upload/sheet`
   branches to `_upload_sheet_v2`: dataset row (status `processing`) →
   frozen primary space → v2 `source` row → `build_deliveries` (row
   identity: explicit `key_column` → mapped link → row-hash; content
   columns: explicit `content_columns` → auto title/text + long-text
   detection) → `upsert_batch` → `finalize_ingest` job gated on the whole
   DAG flips status to `complete`. The legacy poller skips
   `engine == "v2"` datasets. Dev compose starts one job worker by
   default (`LATENTLAB_JOB_WORKERS=${LATENTLAB_JOB_WORKERS:-1}`).
   **v2 datasets have no map visualization until Phase 3 serving lands.**

## Consequences

- Verified by `tests/test_redesign_p2_ingest.py` (9 tests, live pgvector
  Postgres, real queue + handlers in-process, only the provider call faked):
  initial build, re-delivery no-op with zero provider spend, modified item
  re-embeds exactly itself, snapshot retraction cleans derived rows, rename
  preserves everything with zero recompute, rename+edit decomposes into
  retract+create, retraction→re-delivery reactivates (the force rule),
  overlap/span reconstruction, and the dims lock.
- Legacy pipeline untouched; nothing calls this engine yet in production
  paths. Next in phase: upload/live front doors construct `ItemDelivery`
  batches and route per-dataset by engine flag.
