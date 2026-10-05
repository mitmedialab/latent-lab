# Topic-First Stream Ordering — Design

**Date:** 2026-07-21
**Status:** Approved
**Branch:** `feature-branch`

## Problem

`feature-branch` already ships indexed `stream_order` pagination,
an SSR overview point cloud, and throttled per-chunk recomputes (see
`docs/superpowers/specs/2026-07-06-progressive-load-performance-design.md`).
The remaining gap, raised directly by feedback on this work: `stream_order` is
currently a **uniform random permutation**. That gives every chunk a
shape-faithful coverage sample, but it does nothing to front-load the
dataset's actual topic structure — a d3 density contour computed over an
early, purely-random subset takes longer to resolve the dataset's true
multi-modal shape than one seeded with points from every major cluster from
the start.

The prior design explicitly rejected stratified-by-cluster ordering, reasoning
that "reduced objects are inserted at the CREATING_REDUCER step, before
clustering runs." That reasoning is correct for the *pipeline write path* but
does not apply here: `stream_order` is assigned lazily, on first *read*, by
`DatasetTable.ensure_stream_order` (called from `/data/bounds` and
`/data?sort=stream`). By the time a user opens a fully processed dataset,
clustering (step 11 bottom-up / step 8 top-down) has already run and
`ReducedObject.kmeans_cluster` / `ReducedObject.hdbscan_cluster` are already
populated. Topic-first ordering is therefore achievable entirely inside the
existing lazy-backfill helper, with no pipeline changes.

## Design

### 1. Topic-first permutation in `ensure_stream_order`

`DatasetTable.ensure_stream_order(db, dataset, reducer)` keeps its exact
signature and both existing call sites (`/data/bounds`,
`/data?sort=stream`) — this change is entirely internal to the helper.

Replace the current "fetch NULL ids, `random.shuffle`, bulk-assign `1..n`"
body with:

1. Fetch `(id, x, y, kmeans_cluster, hdbscan_cluster)` for every row with
   `stream_order IS NULL` for `(dataset.id, reducer.id)`.
2. Pick a grouping key by introspecting what's actually populated on this
   fetch — no new `dataset.settings` field, since a dataset's active
   clustering method(s) can vary and this reads the ground truth directly:
   - If any row has `hdbscan_cluster is not None`, group by `hdbscan_cluster`.
     `-1` (HDBSCAN noise) is just another bucket key — no special-casing.
   - Else if any row has `kmeans_cluster is not None`, group by
     `kmeans_cluster`.
   - Else (clustering hasn't run / doesn't apply): single bucket — degenerates
     to today's behavior exactly (order becomes an arbitrary-but-complete
     permutation).
3. For each bucket, compute its centroid as the mean `(x, y)` of its own
   members (from `ReducedObject.x/y` directly — not `ClusterLabel`, so this is
   independent of `topic_mode` and needs no hierarchical label tree to exist)
   and sort members by ascending squared distance to that centroid.
4. Shuffle the list of bucket keys once (reuses the existing `import random`),
   then round-robin: take the next (nearest-unclaimed) member from each
   bucket in that fixed shuffled order, cycling until every bucket is
   exhausted. A bucket that empties early simply drops out of rotation — no
   explicit size-weighting needed; larger clusters keep contributing every
   round for longer, proportionally.
5. Assign `1..n` in the resulting order, continuing from `existing_max`
   exactly as today (same partial-backfill safety), and `bulk_update_mappings`
   unchanged.

The grouping + round-robin logic is extracted into a pure helper,
`_topic_first_order(rows: list[tuple]) -> list[int]` (plain tuples in, ordered
id list out), with no DB dependency, so it is unit-testable on synthetic data
independent of `ensure_stream_order`'s DB I/O.

**Why this, not head-only biasing:** reshaping the *entire* permutation (not
just the first chunk) means every prefix of the stream — 10%, 50%, 90% loaded
— stays a proportional sample across all major clusters. Contour fidelity
improves throughout loading, not just at first paint, which is the literal
ask ("approximate the true shape of the dataset earlier in the loading
process").

**No other file changes.** `/data/bounds`, `/data?sort=stream`,
`get_stream_page`, `build_overview`, and every client file
(`useProgressiveLoading`, `mergeOverview`, the throttle hooks) are unaware of
how the permutation was computed — they only ever consume `stream_order`
opaquely. This keeps the change scoped to one function's internals.

### 2. Existing datasets: reset via data migration

Datasets processed before this change already have a complete random
`stream_order` permutation, and `ensure_stream_order` no-ops once every row is
non-null — so they'd never pick up the new ordering on their own.

A new Alembic migration (data-only, no schema change, chained off the current
single head `a7b8c9d0e1f2`) runs a single unconditional
`UPDATE reduced_object SET stream_order = NULL`. The next time any dataset is
opened, the unchanged lazy-backfill call path sees every row NULL again and
re-runs — now with the topic-first algorithm. `downgrade()` is a no-op:
there's no meaningful way to restore an erased permutation, and the column
already tolerates being fully NULL (that's its normal pre-backfill state).

This is a single atomic statement in one transaction, so there's no
partial-NULL window a concurrent request could observe mid-migration.

## Error handling

- Same as the existing design: a concurrent double-backfill is harmless (last
  writer's permutation wins); the NULL-check makes it rare.
- Zero reduced objects, or a reducer with no rows: `_topic_first_order` on an
  empty input returns `[]`; `ensure_stream_order` already no-ops when `ids` is
  empty.
- A dataset with exactly one cluster (or all rows sharing one cluster label):
  round-robin degenerates to a single bucket, i.e. plain nearest-to-centroid
  ordering — still complete and still an improvement over uniform random.
- Mixed clustering runs (both `kmeans_cluster` and `hdbscan_cluster`
  populated, e.g. a dataset processed with `clustering_methods: [kmeans,
  hdbscan]`): `hdbscan_cluster` takes priority, consistently, on every
  backfill.

## Testing

- **`_topic_first_order` unit tests** (no DB, synthetic rows):
  - Complete permutation of the input ids (no gaps/dupes).
  - The first *k* positions (k = number of distinct cluster keys) cover every
    cluster exactly once.
  - Within a cluster, a member closer to that cluster's centroid gets an
    earlier position, among that cluster's own slots, than a farther member.
  - `-1` is treated identically to any other integer key.
  - All-null cluster columns → still a complete permutation (degenerate
    single-bucket case).
  - Both `kmeans_cluster` and `hdbscan_cluster` populated on the same rows →
    grouping uses `hdbscan_cluster`.
- **Update existing `tests/test_stream_order_helper.py` tests:** seed rows
  with cluster labels; assert cluster-aware ordering properties (as above)
  instead of "any permutation." Keep the idempotency/scoping tests as-is —
  those properties are unchanged.
- **Migration test:** verify `stream_order` is NULL for all rows post-upgrade,
  following whatever pattern this repo's existing migrations use for
  data-only migrations (check for precedent at plan/implementation time).
- **No client-side test changes.** The client only ever requests
  `sort=stream` opaquely; ordering semantics are entirely server-internal.
