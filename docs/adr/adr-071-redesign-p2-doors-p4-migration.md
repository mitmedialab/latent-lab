# ADR-071: Backend Redesign — remaining P2 doors + P4 (retention, migration, delete parity)

**Status:** Accepted
**Date:** 2026-08-13
**Relates to:** ADR-068/069/070, spec §2 (doors), §9 (migration), P4 phase plan

## Context

ADR-070 completed the v2 bridge for git-backed live sources and the serving
core. This ADR closes Phase 2 (every front door reaches the v2 engine) and
delivers Phase 4's migration story: legacy datasets move to the new engine
per-dataset, with verbatim embeddings and an atomic cutover.

## Decisions

### The provided-vector lane (shared by push + migration)

`ItemDelivery.vector` carries a pre-computed item-level embedding through
the normal DAG: the chunk step's new **"whole" strategy** emits exactly one
chunk per text part, and the embed step stores the provided vector against
it (after the same frozen-signature check a provider batch gets) — the
provider is **never called**. `item_embed` aggregates as usual (mean of one
vector = the vector). This is ADR-053's `provides_embeddings`
short-circuit rebuilt as a first-class engine lane instead of a pipeline
special case.

### Door: push

1. **`fetch_changes_v2` — at-least-once for push.** Legacy `fetch_changes`
   drains `pending/` → `processed/` and enumerates only what it moved; a
   crash between the move and the DB commit loses the batch forever. The
   v2 fetch derives the change set from **every batch newer than the
   caller's sync token** (which persists only after the upsert commits), so
   unacknowledged batches re-deliver until acknowledged — content hashes
   make re-delivery a no-op. The bridge prefers `fetch_changes_v2` when an
   adapter exposes it; legacy consumers are untouched.
2. **Materialization via `materialize_items`.** Push adapters have no
   filesystem; the bridge translates `LiveSourceItem`s directly:
   text → whole-chunk part, image → media part, `deleted` → retraction,
   metadata (incl. `group`) → `item.metadata` (the v2 source's
   `field_map.group` points serving at it).
3. **Dims-mismatch quarantine.** An item whose vector contradicts the
   frozen space signature is skipped and counted (the legacy 409's
   per-item analogue) — never provider-re-embedded, never allowed to fail
   the whole dataset.
4. **Opt-in**: `LATENTLAB_V2_PUSH_DATASETS=1` routes *newly provisioned*
   push datasets through v2. They are born `status='complete'` (empty map,
   watcher ticking); each pushed batch syncs through a `source_sync` job.
5. The tenant provisioning path **no longer stamps the deployment's
   OpenAI key** onto dataset rows (a P0-scrub site the static pin missed
   because it only scanned `main.py`; the pin now scans every app-server
   module — which immediately caught a second site in a one-off
   recovery script, also fixed).

### Door: Google Drive

1. **Token-mismatch recovery (`fetch_changes_v2`).** The manifest diff is
   computed against the on-disk manifest, not the caller's token — so the
   FIRST v2 sync (manifest already written by `ensure_ready`'s
   pre-download) returned an empty diff and would have ingested nothing,
   and a crash after the manifest advanced but before the DB commit lost
   that delta. Both cases are the same detectable condition (caller's
   token ≠ pre-diff manifest hash) with the same cure: emit the entire
   current tree as a **full-state** change set; snapshot reconciliation +
   content hashes do the rest.
2. **Renames retract the old path** (in the shared diff, benefiting legacy
   too): a Drive file rename previously emitted only "modified" under the
   new path, ghosting the old path's item forever.

### Door: local folder

A new **`FolderSourceAdapter`** (`source_type="folder"`) watches a server
directory through the same pull-mode contract as git/gdrive: manifest diff
(rel path → mtime_ns+size), token-mismatch → full-state recovery,
`exclude_extensions` composition, `file://` links. The watched folder is
strictly **read-only** — sync state lives under the push-source state root,
and `cleanup()` never touches user data.

**Security**: the source "URL" is a server path, so creation (and adapter
construction) validate it against `LATENTLAB_LOCAL_FOLDER_ROOTS`
(colon-separated allowlist; falls back to `DATASETS_PATH`, the root the
legacy folder picker already exposes; unset ⇒ folder sources disabled).
Without this, any signed-in user could ingest arbitrary server files into
their map.

### P4: raw-batch retention + true re-ingest

The v2 CSV door persists the **translated deliveries** (canonical,
field-mapped JSON — not the raw CSV text) to object storage
(`v2/raw/{dataset_id}/batch-NNNN.json`, keys recorded on the source row).
`/reprocess` on a retained dataset enqueues a **`reingest`** job: replay
all batches through `upsert_batch` (snapshot mode — rows edited out of
later uploads retract) and **force-heal** any active item whose derived
rows were lost outside the engine (its content key is 'done', so only a
force re-enqueue recomputes; only the retained delivery still has the
parts). Retention is best-effort — a storage failure downgrades reprocess
to the refit-only path. Deleting the dataset deletes the blobs.

### P4: legacy → v2 migration (spec §9)

`make migrate-v2 id=<id> [inline=1]` → `migrate_dataset` job:

1. `ensure_primary_space` from recorded settings; when the dataset never
   recorded its embedding model, the space is flagged
   `signature_provenance='assumed'`. Dims freeze from the stored vectors'
   **dominant dimensionality**; rows that disagree are **quarantined and
   reported** — verbatim migration (D4) means the provider is never called.
2. `object` rows → deliveries on the whole-chunk provided-vector lane
   (native id = identifier → link → `legacy:{id}`; title/text/link/date/
   group/image; the dynamic `metadata-table-{id}` merges into
   `item.metadata`).
3. Analysis is **regenerated** (D4): the batch's projection fit promotes
   generation 1; the old layout is not migrated.
4. **`migrate_finalize` is the atomic cutover**, gated on the whole DAG:
   `settings.engine="v2"` flips (serving switches instantly, projection
   already promoted), and for live datasets `last_synced_sha` clears — the
   next tick runs a **full-state v2 sync** whose snapshot + content-hash
   rename rescue relink the migrated items to the adapter's native
   identity (repo-relative paths etc.) with zero recompute, and retract
   anything the source no longer has.
5. Legacy rows are untouched: **rollback = unset the engine flag.**
   Author-chunked datasets (ADR-058) refuse migration until the v2 author
   lane exists (their objects are blame regions, unreproducible by
   whole-file sync).

### P4: delete-path parity

`purge_v2_dataset` (subquery-scoped deletes, any-size-safe) removes every
v2 row for a dataset; both deletion legs call it (the app-server DELETE
endpoint and `remove_entire_dataset_from_database`), since v2 tables have
no FK into the legacy dataset table by design. Retained raw-batch blobs
are deleted best-effort after commit.

### Event feed → WS bridge

v2 syncs run in worker processes and can't broadcast; the watcher main
loop now polls each v2 live dataset's `dataset_event_seq` counter (one
cheap query per pass) and emits the legacy `data_updated` WS message when
it advances — connected clients refresh without a reload. First sight
seeds silently (no reload storm on boot).

## Consequences

- Every front door (CSV, git, gdrive, push, local folder) now reaches the
  v2 engine behind the per-dataset flag; P2 is complete.
- A legacy dataset migrates with byte-identical embeddings and keeps
  serving from legacy tables until the single-flag cutover; a migrated
  live dataset re-syncs on the new engine immediately afterwards.
- Known scale note: migration enqueues the per-item DAG through the
  regular queue (4 jobs/item, one commit each) — fine at 10⁵ items,
  batched-enqueue optimization deferred to the P6 scale tier.
- Not yet: v2 author-chunk lane; binary/parser lane (Docling); topics
  (Phase 5); gdrive/push webhooks unchanged.
- Tests: `tests/test_redesign_p2_doors.py` (folder/push/gdrive against
  real adapters — Drive REST stubbed, everything else live) and the app
  suite's Phase 4 block (retention+heal, migration verbatim+cutover,
  author refusal, delete purge, folder allowlist).
