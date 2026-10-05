# Progressive-Load Performance Fixes — Design

**Date:** 2026-07-06
**Status:** Approved (scope: items 1–3; slim streaming payload deferred)
**Branch:** `feature-branch`

## Problem

Clicking a dataset thumbnail should show the breadth and rough shape of the
map near-instantly. Today it doesn't, and the bottleneck is not rendering
(deck.gl handles 30k points trivially) or bandwidth — it is server-side query
cost and the serial structure of the loading pipeline:

1. **Every progressive chunk pays full-dataset cost.**
   `GET /dataset/slug/{slug}/data?sort=centroid&limit&offset`
   (`app_server/main.py`) loads *all* reduced objects through the SQLAlchemy
   ORM, computes the centroid in Python, sorts all rows, then slices out the
   requested page. For a 30k dataset that is ~60 sequential requests, each
   paying full ORM-instantiation + sort: O(n²/chunk_size) total server work.
   Even the first 200 points cost as much as loading everything.
2. **Nothing overlaps.** SSR blocks on `/dataset` + `/data/bounds`, then the
   browser hydrates, and only then does `useProgressiveLoading` issue its
   first (expensive) request.
3. **Per-chunk client recomputes.** Each appended chunk re-runs
   `initializeTimeline` + `initializeClusterListFromData` over the whole
   accumulated array (`client/src/components/features/visualization.tsx`) and
   re-generates d3 contours over all points
   (`client/src/components/Visualization/index.tsx`) — another O(n²)
   accumulation on the main thread.
4. **Center-out ordering is the wrong order for perceived shape.** A blob
   growing from the middle communicates the dataset's silhouette last, not
   first. A random (coverage) sample shows the true shape from the first
   chunk; later chunks only add density.

## Design

### 1. `stream_order` column + SQL pagination

- **Schema:** Alembic migration adds a nullable `stream_order: int` column to
  `reduced_object`, plus a composite index on
  `(dataset_id, reducer_id, stream_order)`.
- **Assignment — lazy, idempotent backfill; no pipeline changes.** A helper
  `ensure_stream_order(session, dataset, reducer)` checks whether any rows
  for `(dataset_id, reducer_id)` have `stream_order IS NULL`; if so it runs a
  single SQL `UPDATE` assigning a random permutation via
  `row_number() OVER (ORDER BY random())`. Called from the two endpoints that
  need the ordering (`/data/bounds` and `/data?sort=stream`). This covers
  existing datasets and newly processed ones alike (first page load
  backfills), and is idempotent. Stratified-by-cluster ordering was
  considered and rejected: reduced objects are inserted at the
  CREATING_REDUCER step, before clustering runs, and a uniform random
  permutation already yields a shape-faithful coverage sample.
- **Endpoint:** `sort=stream` performs
  `ORDER BY stream_order LIMIT :limit OFFSET :offset` in SQL — no full-table
  ORM load, no Python sort. The `sort=centroid` value and its Python
  sort/centroid code are removed (the progressive-loading hook is the only
  consumer; verify with a repo-wide grep before deletion). The debug logging
  blocks in `get_dataset_data_by_slug` (sisters-field introspection, sample
  logging) are removed as part of touching this handler.
- **Client:** `useProgressiveLoading` requests `sort=stream` instead of
  `sort=centroid`.
- **UX consequence (intended):** because the order is a random permutation,
  the first chunk spans the full clipped bounds. The center-out progressive
  zoom animation is superseded — the camera frames the full bounds from
  chunk 0 and stays put. Remove/neutralize the now-dead zoom-out-from-center
  logic only where it would misbehave with full-extent chunks; do not
  refactor beyond that.

### 2. Overview points in the bounds response

- `/dataset/slug/{slug}/data/bounds` additionally returns
  `overview: [[id, x, y], ...]` — the first `min(1000, total)` points by
  `stream_order` (calls `ensure_stream_order` first). Positions only; no
  titles/topics. This rides the SSR fetch that already happens in
  `page.tsx`, so the map's true silhouette is available at first paint,
  before the chunk loop starts.
- **Client merge strategy:** overview points are stored in a separate store
  field (`overviewPoints` on `useVisualizationDataStore`), NOT appended to
  `dataPoints`. The render layer draws
  `dataPoints ++ overviewPoints.slice(dataPoints.length)`. Because overview
  and stream share the identical `stream_order` ordering, streamed points
  replace overview points index-for-index: no id-dedupe, no flicker, and the
  overview contributes nothing once ≥1000 real points are loaded. Overview
  points are synthesized into minimal `Data` objects (empty
  title/group/topic fields) for the scatter layer only; they carry real
  `ReducedObject.id`s.

### 3. Throttled client recomputes during streaming

- `useProgressiveLoading` already returns
  `{ loaded, total, isComplete }`; `features/visualization.tsx` currently
  discards it. Use it to gate the heavy per-chunk work:
  - `initializeTimeline` + `initializeClusterListFromData` run at most once
    per second while streaming, with a final pass when `isComplete` flips
    true.
  - The d3 contour recompute in `Visualization/index.tsx` (`contourData`
    useMemo) is likewise throttled to ~1 s during streaming (pass an
    `isStreaming` prop down), with an immediate recompute on completion.

### Deferred (out of scope)

- **Slim streaming payload** (positions-only stream + lazy per-point detail
  fetch). Hover, color-by, and timeline all read per-point fields today;
  building the lazy-detail path is a larger change. Measure after items 1–3
  land; revisit if wire time is still the felt bottleneck.
- SSR profiling of the residual ~3 s (dataset record fetch, duplicate
  `generateMetadata` fetch, Next.js render) — separate investigation.

## Error handling

- `ensure_stream_order` runs inside the request's session/transaction; a
  concurrent double-backfill is harmless (second writer overwrites with
  another valid permutation; last commit wins) but the NULL-check makes it
  rare.
- Datasets with zero reduced objects: bounds returns `total: 0`,
  `overview: []`; the hook already no-ops on `total === 0`.
- If `overview` is absent (stale server), the client treats it as `[]` —
  behavior degrades to today's.

## Testing

- **pytest:** `ensure_stream_order` assigns a complete permutation
  (1..n, no gaps/dupes) and is idempotent; `sort=stream` pagination returns
  disjoint, ordered, complete pages; bounds response includes a
  correctly-sized `overview` consistent with the stream order.
- **vitest:** extend `useProgressiveLoading` tests for the `sort=stream`
  param; store test for the `overviewPoints` merge/slice semantics;
  throttle gating (fake timers) for the recompute effect.
