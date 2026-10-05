# Progressive Dataset Loading — Design Spec

**Date:** 2026-06-08  
**Status:** Approved

## Problem

When a user opens a dataset (tile click or direct URL), the page blocks until every `ReducedObject` row is fetched from the server and returned in a single JSON blob. For large datasets this means a blank screen until all data downloads. The goal is to show the first points immediately and expand the view outward as more data arrives.

## Approach: Two-Phase Progressive Fetch (Approach B)

### Data Flow

**Before:**
```
Browser → page.tsx (server) → Promise.all([dataset, ALL_points, topics, metadata])
                             ← blocks until all points fetched
                             → sends HTML → user sees page
```

**After:**
```
Browser → page.tsx (server) → Promise.all([dataset, topics, metadata, bounds])
          bounds is a single DB aggregation — fast
          → sends HTML → user sees page frame immediately

Client:
  useProgressiveLoading hook:
    chunk 0: 200 pts nearest centroid → render → viewport zooms tight on centroid
    chunk 1: 500 pts → append to store → viewport zooms out
    chunk 2: 500 pts → append to store → viewport zooms out
    ... until all points loaded
```

### Why Bounds First

`createScaleFunctions` maps raw UMAP (x,y) to stable screen coordinates using the full dataset range. If that range shifts as points load, every existing rendered point jumps on screen. Pre-fetching `{xMin, xMax, yMin, yMax, centroidX, centroidY, total}` lets the scale be initialised once from full bounds and remain stable throughout progressive loading.

---

## Backend Changes (`app_server/main.py`)

### New endpoint: `GET /dataset/slug/{slug}/data/bounds`

Single SQL aggregation query — no loop over all objects.

**Response:**
```json
{
  "x_min": -12.4,
  "x_max": 18.7,
  "y_min": -9.1,
  "y_max": 22.3,
  "centroid_x": 3.1,
  "centroid_y": 6.4,
  "total": 4200
}
```

Implementation uses `func.min`, `func.max`, `func.avg`, `func.count` on `ReducedObject.x` / `ReducedObject.y` scoped to the dataset's primary reducer.

### Extended existing endpoint: `GET /dataset/slug/{slug}/data`

Two new optional query params (existing callers with no params behave identically to today):

| Param | Type | Description |
|---|---|---|
| `sort` | `"centroid"` | Order by Euclidean distance to centroid ascending (closest-first) |
| `limit` | `int` | Max rows to return |
| `offset` | `int` | Row offset for pagination |

Centroid is computed server-side via a sub-aggregation — client does not pass it. Auth follows the same pattern as the existing endpoint.

Sort expression (SQLAlchemy):
```python
centroid_x = session.query(func.avg(ReducedObject.x)).scalar()
centroid_y = session.query(func.avg(ReducedObject.y)).scalar()
query.order_by(
    (ReducedObject.x - centroid_x) ** 2 + (ReducedObject.y - centroid_y) ** 2
)
```

---

## Frontend Changes

### `client/src/app/[dataset]/page.tsx`

Remove `/data` from `Promise.all`. Add `/data/bounds`. Pass `bounds` as prop to `<Visualization>`.

```typescript
const [dataset, topics, metadata, bounds] = await Promise.all([
    api.get(`/dataset/slug/${slug}`),
    api.get(`/dataset/slug/${slug}/topics`),
    api.get(`/dataset/slug/${slug}/metadata`),
    api.get(`/dataset/slug/${slug}/data/bounds`),
]);
// dataPoints is no longer fetched here — loaded client-side progressively
```

### `client/src/components/Visualization/utils/transform.ts`

Add optional `explicitBounds` param to `createScaleFunctions`. When provided, skips `getClippedBounds(data)`. This allows stable scale computation when `data` is `[]` at mount time.

```typescript
export const createScaleFunctions = (
    data: Data[],
    windowSize: ...,
    padding: number,
    uniformScale: boolean = false,
    explicitBounds?: { xMin: number; xMax: number; yMin: number; yMax: number }
)
```

### `client/src/stores/useVisualizationDataStore.ts`

Add `appendDataPoints(newPoints: Data[])` action:
```typescript
appendDataPoints: (newPoints) => {
    const { dataPoints } = get();
    set({ dataPoints: [...dataPoints, ...newPoints] });
}
```

### New hook: `client/src/hooks/useProgressiveLoading.ts`

```typescript
useProgressiveLoading(
    slug: string,
    bounds: DataBounds | null,
    enabled: boolean
): { loaded: number; total: number; isComplete: boolean }
```

Behaviour:
- Fetches chunk 0 with `limit=200, offset=0, sort=centroid`
- Calls `appendDataPoints` with received points
- Calls `setVisualizationLoaded(true)` after first chunk (hides loading modal early, user can interact)
- Continues fetching subsequent chunks of 500 until `loaded >= total`
- Returns `{ loaded, total, isComplete }` for progress display
- Cleans up (stops fetching) on unmount
- After all chunks load, calls `initializeData(allPoints)` on the store so latent-manipulation resets (which restore `initialDataPoints`) work correctly

### `client/src/components/features/visualization.tsx`

- Accept `bounds: DataBounds | null` prop
- Pass `bounds` down to `<Visualization initialBounds={bounds} />`
- Invoke `useProgressiveLoading(dataset.slug, bounds, true)` to drive chunk fetching

### `client/src/components/Visualization/index.tsx`

- Accept `initialBounds` prop
- Pass `explicitBounds` to `createScaleFunctions` when `initialBounds` is present (stable scale even when `data` is empty). Note: API returns snake_case (`x_min`), `createScaleFunctions` expects camelCase (`xMin`) — the hook must map these before passing.
- New `useEffect` watching `dataPoints.length`: after each chunk arrives, compute bbox of loaded points and animate viewport:

```typescript
setViewState(prev => ({
    ...prev,
    target: [newCenterX, newCenterY, 0],
    zoom: computeZoomLevel(loadedPoints),
    transitionDuration: 800,
    transitionInterpolator: new FlyToInterpolator({ speed: 1.5 }),
}));
```

**Viewport sequence:**
- Mount: target = centroid (screen coords), zoom = `fullDataZoom + 4` (tight on core)
- After each chunk: zoom = `computeZoomLevel(allLoadedSoFar)`, smooth fly-to
- Final chunk: same zoom as today's default view

---

## New Types

`client/src/types/DataBounds.ts`:
```typescript
interface DataBounds {
    x_min: number;
    x_max: number;
    y_min: number;
    y_max: number;
    centroid_x: number;
    centroid_y: number;
    total: number;
}
```

---

## Testing

### Backend (pytest, `/tests/`)

| Test | Assertion |
|---|---|
| `test_bounds_endpoint` | Response has all 7 fields; centroid within bounds; total matches row count |
| `test_data_endpoint_sorted_centroid` | First point closer to centroid than last; pages are non-overlapping |
| `test_data_endpoint_backward_compat` | No params → same response shape as today |

### Frontend (unit tests)

| Test | Assertion |
|---|---|
| `useProgressiveLoading` | Mock 3 API chunks; verify `appendDataPoints` called 3×; `visualizationLoaded` true after chunk 1; final `loaded === total` |
| `createScaleFunctions` with `explicitBounds` | Same `transformX`/`transformY` output whether bounds come from data or explicit param |
| Viewport zoom sequence | Given growing bboxes, each `setViewState` call has strictly increasing zoom and a `transitionDuration > 0` |

### Manual smoke test

1. Open a dataset — first points visible before loading modal disappears
2. Viewport starts zoomed in, expands smoothly outward
3. Final state identical to current behavior (same zoom, same layout)
4. Existing datasets load without regression (backward compat)

---

## Files Changed

| File | Change |
|---|---|
| `app_server/main.py` | New `/data/bounds` endpoint; add `sort`/`limit`/`offset` to `/data` |
| `client/src/app/[dataset]/page.tsx` | Remove `/data` from server fetch; add `/data/bounds` |
| `client/src/types/DataBounds.ts` | New type |
| `client/src/hooks/useProgressiveLoading.ts` | New hook |
| `client/src/stores/useVisualizationDataStore.ts` | Add `appendDataPoints` action |
| `client/src/components/Visualization/utils/transform.ts` | Optional `explicitBounds` param |
| `client/src/components/features/visualization.tsx` | Accept `bounds` prop; invoke `useProgressiveLoading` |
| `client/src/components/Visualization/index.tsx` | Accept `initialBounds`; stable scale; viewport animation |
| `tests/test_progressive_loading.py` | New backend tests |
| `client/src/hooks/__tests__/useProgressiveLoading.test.ts` | New frontend tests |
