# ADR-059: Owner-controlled live source knobs (pause + extension exclusion)

**Status:** Accepted
**Date:** 2026-05-15
**Builds on:** ADR-052 (URL live folder sync), ADR-056 (per-user
settings), ADR-058 (author chunking for git sources)

## Context

Two gaps have surfaced now that live URL datasets (ADR-052) are in
real use on the hosted deployment:

1. **No way to stop a live dataset from syncing.** The watcher polls
   on each dataset's `sync_interval_seconds` until the dataset is
   deleted. An owner who wants to freeze their map at a specific
   commit, or who is iterating on `code_chunking_method`-style
   settings via the backfill script and doesn't want a poll racing
   the script, has to delete the dataset and recreate it.
2. **No per-dataset filter over which files get ingested.** Today
   the only filter is the deployment-wide `SUPPORTED_EXTENSIONS`
   allowlist baked into `processing_server/utils/data.py`. A user
   uploading their own repo can't say "skip `.json` and `.csv` —
   they're build artifacts, not authored code." For a code-by-author
   map, this is a routine ask: `package-lock.json` and CSV fixtures
   drown out the signal.

Both gaps share a shape: things the dataset owner should be able to
change without recreating the dataset. We landed similar shape for
`code_chunking_method` and `sync_interval_seconds` already. Adding
two more knobs to the same `PATCH /dataset/{id}/source` + tile-UI
surface is a small, coherent change.

A pre-existing bug worth naming so it doesn't leak into this design:
some error paths can leave a live-folder dataset stuck at
`status='updating'` without ever resetting to `'complete'`. The
homescreen UI hides the delete/lock icons for `'updating'` datasets
(`HomeApp/index.tsx:670`), so a stuck dataset becomes
un-administrable. The pause knob does not fix this; a separate
watcher-self-heal change does. Mentioned here so reviewers don't
confuse "paused" with "stuck."

## Decision

Two orthogonal knobs, one ADR, one PR.

### 1. `dataset.sync_paused: bool` (top-level column)

New nullable boolean column on `dataset`, default `false`. Migration
adds it, backfills existing rows to `false`, then leaves it
nullable (`NULL` and `false` mean the same thing at the watcher).

Top-level column rather than a `dataset.settings` field because:

- The watcher consults it on **every tick for every live dataset** —
  pulling it from a JSON column would require either reflecting
  `settings` on every dataset's tick or maintaining a parallel
  in-memory cache. A column gives us a stable read path and a
  natural place to add a `WHERE sync_paused = false` index if the
  number of live datasets ever grows past O(100).
- The pause/resume operation is a single-bit flip — exposing it as a
  first-class column matches the `sync_interval_seconds` precedent
  and stays out of the `PipelineSettings` pydantic surface.

Behavior:

- `LiveSourceWatcher` checks `dataset.sync_paused` at the top of
  each tick after the SELECT-by-id and short-circuits before
  calling `adapter.fetch_changes`. No retry backoff; pause is not
  an error state.
- The webhook ingest path (`POST /webhooks/source/{id}`) also
  short-circuits: signature still verified (so an attacker can't
  use a paused dataset as a free signature oracle), but the
  triggered sync is dropped with a log line `webhook[<id>]:
  ignored, sync_paused=true`. Pushes that land while paused are
  **not** queued — on resume, the next normal tick reconciles
  whatever the upstream sha has drifted to since `last_synced_sha`.
- Manual force-sync (`POST /dataset/{id}/sync-now`) returns
  `409 Conflict` with detail `"Dataset is paused; resume before
  forcing a sync"` rather than silently succeeding. Forcing a
  sync on a paused dataset is almost always a mistake; the
  loud failure is correct.
- `status` is unaffected. A paused dataset whose last completed
  ingest was `'complete'` stays `'complete'` (it's clickable, has
  its icons, etc.). The paused state is a separate axis from
  pipeline status.

### 2. `PipelineSettings.exclude_extensions: Optional[List[str]]`

New optional list field, default `None` (treated as "no exclusion").
Lives in `dataset.settings` JSON via the existing PipelineSettings
machinery — no migration. Mirrored into the vendored MCP copy
(`python/src/latentlab/mcp/settings_schema.py`) to satisfy the
parity test.

Normalization on write (server-side validator):

- Lowercased.
- Leading `.` added if missing (so `json` and `.json` both work).
- Whitespace stripped per entry; empty entries dropped.
- Final result is a deduplicated sorted list, stored canonical.

Behavior:

- Applied at `GitSourceAdapter.from_dataset`'s `is_processable`
  predicate. Composes with the deployment allowlist
  (`utils.data.is_supported_extension`): file passes iff it's in
  the deployment allowlist **and** not in the dataset's
  `exclude_extensions`.
- Same predicate is consulted by the watcher's diff walker and by
  `get_data_from_folder`'s tree walk, so excluded files don't get
  cloned-into-memory, blamed, or embedded. Cheapest possible
  filter point.
- Future non-git adapters reuse the same composed predicate; the
  feature is **not gated on `source_type == "git"`** server-side.
  Only the UI hint copy mentions git, because git is the case
  that prompted the feature.

PATCH semantics — non-destructive on the read side:

- PATCH `/dataset/{id}/source` with `exclude_extensions: [...]`
  updates the setting and affects **future syncs only**.
- Existing objects for newly-excluded extensions stay in the
  dataset until the user runs the backfill script (which already
  wipes and re-ingests under current settings, so it cleans them
  up as a side effect).
- This asymmetry — "PATCH never deletes objects, backfill always
  does" — is deliberate. Settings PATCHes that secretly delete
  data are a foot-gun; we keep destructive operations behind an
  explicit script.

## Surfaces

| Surface | Pause | Exclusions |
|---|---|---|
| `POST /create-live-url-dataset` body | — (always starts `false`) | `settings.exclude_extensions: list[str]` |
| `PATCH /dataset/{id}/source` body | `sync_paused: bool` | `exclude_extensions: list[str]` (omitted ⇒ no change; `[]` ⇒ clear) |
| `GET /dataset/{id}/source` response | `sync_paused: bool` | `exclude_extensions: list[str]` |
| Upload form (`LiveUrlUpload.tsx`) | — | Textarea: "Exclude extensions (one per line)", git-only section |
| Settings panel (`Settings/index.tsx`) | Toggle in the existing edit drawer | Editable textarea in the same drawer |
| Homescreen tile (`HomeApp/index.tsx`) | Play/pause icon for owner-owned datasets, adjacent to lock + X | — |
| MCP `latentlab_create_live_url_dataset` | — | `exclude_extensions` in input schema |
| MCP `latentlab_patch_dataset_source` | `sync_paused` | `exclude_extensions` |

The homescreen tile gets the pause toggle but not the exclusions —
exclusions are not a one-click op, so they live in the edit drawer
where the user is already in "configuration" mode. Pause is a
glanceable, frequent op, so it earns a tile-level icon.

A small UX detail: the tile pause icon is hidden when the dataset
is in any non-terminal pipeline state (`processing`, `pending`,
`updating`), matching how the lock/X icons are hidden today. The
edit drawer toggle is also disabled in those states. Pausing a
dataset mid-pipeline is incoherent — let the in-flight run
finish, then pause.

## Migration

Single Alembic migration adds the column. Standard pattern:

```python
def upgrade():
    if not _column_exists("dataset", "sync_paused"):
        op.add_column(
            "dataset",
            sa.Column("sync_paused", sa.Boolean(), nullable=True, server_default=sa.false()),
        )
```

Left nullable so a stale ORM read against a pre-migration replica
during a rolling deploy doesn't 500. `NULL` and `false` are treated
equivalently at the watcher (`bool(dataset.sync_paused)` is False
for both).

## Non-goals (called out so they don't sneak in)

- **Path glob exclusions.** Decided in the review-Q answers:
  extensions only for v1, globs in a follow-up if the need
  materializes. Adding globs later is non-breaking — the field
  name stays `exclude_extensions` and `exclude_paths` would be a
  new sibling.
- **System-wide default exclusions.** Tempting (every deploy
  probably wants to exclude `.lock` files) but mixes precedence
  models. Stays per-dataset.
- **Auto-rewipe excluded objects on PATCH.** See above. Keeps
  destructive ops explicit.
- **Pause schedule / time-based pause.** "Pause until 2pm tomorrow"
  is a calendaring UI we don't need. Manual on/off only.
- **Per-user default exclusions.** Could live in
  `users.settings.exclude_extensions` and seed via the existing
  `build_dataset_settings_seed`. Mentioned as a future extension;
  not in v1.
- **Webhook re-queueing on resume.** Pushes that land while paused
  are dropped, not queued. The natural reconciliation is the next
  normal tick walking from `last_synced_sha` to current HEAD —
  this is git's own job and works fine.
- **Fixing the stuck-`updating` state bug.** Separate; the watcher
  needs a self-heal path. Out of scope here.

## Resolved during review

1. **`sync_paused=true` does NOT block `POST /dataset/{id}/reprocess`.**
   Reprocess is intentional and destructive — the user is explicitly
   opting in by invoking it. Treating pause as a soft flag that
   manual operations override matches the natural mental model:
   "pause stops automatic syncs; reprocess is a manual override."
   The settings drawer / UI tooltip will state this explicitly so
   it's not a surprise. Auto-tick (watcher) and webhook deliveries
   are still gated by pause; manual sync-now still returns 409.
   Only reprocess bypasses.

2. **`exclude_extensions[i]` has no minimum-length floor.** A user
   typing `"."` will get a dataset where every file gets filtered
   out and the next sync produces zero objects — visible and
   self-correcting. Not worth a 422 validator. Other normalizations
   (lowercase, leading-dot, dedup-sort) still apply.

3. **PATCH adding an extension to `exclude_extensions` is
   non-destructive.** Existing objects of the newly-excluded
   extension stay in the dataset until the user runs `make
   backfill-author-chunks`, which wipes and re-ingests under
   current settings. This keeps the rule "settings PATCH never
   silently deletes data" universal — destructive ops stay behind
   the explicit backfill script. Side effect: an exclusion-list
   change can leave the dataset in a transient "settings say X,
   but objects show Y" state until the next backfill; this is
   internally consistent and matches how `code_chunking_method`
   already behaves.

## Implementation outline

Rough commit order, one PR:

1. **Alembic migration** adds `dataset.sync_paused`.
2. **`Dataset` model** in `shared/database/database.py` gains the
   field.
3. **`PipelineSettings.exclude_extensions`** (+ MCP vendored copy +
   parity-test green). Server-side normalization validator.
4. **`GitSourceAdapter.from_dataset`** composes
   `is_supported_extension` with the dataset's exclusion list into
   the `is_processable` predicate.
5. **`LiveSourceWatcher`** short-circuits paused datasets on tick;
   webhook handler short-circuits paused datasets; `sync-now`
   returns 409 when paused.
6. **`POST /create-live-url-dataset`**, **`PATCH /dataset/{id}/source`**,
   **`GET /dataset/{id}/source`** plumb both fields through.
7. **Upload form** gains the exclusion textarea (git-only block).
8. **Settings drawer** gains the pause toggle + the exclusion
   textarea.
9. **Homescreen tile** renders the pause icon for owner-owned live
   datasets in terminal pipeline states.
10. **MCP tools** (`latentlab_create_live_url_dataset`,
    `latentlab_patch_dataset_source`) gain the new fields in their
    input schemas and dispatch.
11. **Tests**: unit tests for the exclusion normalizer; unit tests
    for the `is_processable` composition; an MCP parity update if
    one is needed.
12. **Docs**: CLAUDE.md addendum under the existing Live Source
    Registry section.

No client-side data-model changes beyond the two new optional
fields in `LiveSourceInfo` and the upload-form state.

## Rollout

- Migration is idempotent and adds a nullable column with a
  `server_default` of `false`, so the app-server can roll out
  before or after the migration without errors.
- Existing live datasets are unaffected (default `sync_paused=false`,
  no `exclude_extensions` ⇒ matches today's behavior).
