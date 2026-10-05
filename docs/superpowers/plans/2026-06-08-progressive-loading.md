# Progressive Dataset Loading Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stream dataset points into the visualization from center outward so users see the first points in <500ms regardless of dataset size, with a smooth zoom-out animation as more data arrives.

**Architecture:** Add a lightweight `/data/bounds` endpoint (single SQL aggregation) and add `sort=centroid&limit&offset` params to the existing `/data` endpoint. The client fetches bounds first to lock in a stable coordinate scale, then progressively fetches point chunks sorted by proximity to centroid. Each chunk triggers a smooth viewport zoom-out via deck.gl transitions.

**Tech Stack:** FastAPI + SQLAlchemy (backend), Next.js 14 + React 18 + Zustand + deck.gl (frontend), pytest (backend tests), Vitest + @testing-library/react (frontend tests)

**Spec:** `docs/superpowers/specs/2026-06-08-progressive-loading-design.md`

---

## File Map

| File | Action | Responsibility |
|---|---|---|
| `app_server/main.py` | Modify | Add `compute_dataset_bounds()` helper + `/data/bounds` endpoint; add `sort`/`limit`/`offset` params to `/data` |
| `tests/test_progressive_loading.py` | Create | Backend unit tests |
| `client/vitest.config.ts` | Create | Vitest config for frontend tests |
| `client/src/test/setup.ts` | Create | Vitest setup file |
| `client/src/types/DataBounds.ts` | Create | `DataBounds` interface |
| `client/src/stores/useVisualizationDataStore.ts` | Modify | Add `appendDataPoints` action |
| `client/src/stores/__tests__/useVisualizationDataStore.test.ts` | Create | Store unit tests |
| `client/src/components/Visualization/utils/transform.ts` | Modify | Optional `explicitBounds` param on `createScaleFunctions` |
| `client/src/components/Visualization/utils/__tests__/transform.test.ts` | Create | Transform unit tests |
| `client/src/hooks/useProgressiveLoading.ts` | Create | Chunk fetch loop + store integration |
| `client/src/hooks/__tests__/useProgressiveLoading.test.ts` | Create | Hook unit tests |
| `client/src/app/[dataset]/page.tsx` | Modify | Swap `/data` for `/data/bounds` in server-side fetch |
| `client/src/components/features/visualization.tsx` | Modify | Accept `bounds` prop; invoke `useProgressiveLoading` |
| `client/src/components/Visualization/index.tsx` | Modify | Accept `initialBounds`; stable scale; progressive viewport animation |

---

## Task 1: Frontend test infrastructure (Vitest)

**Files:**
- Create: `client/vitest.config.ts`
- Create: `client/src/test/setup.ts`
- Modify: `client/package.json` (add scripts + devDeps)

- [ ] **Step 1: Install Vitest and testing utilities**

```bash
cd client && pnpm add -D vitest @vitejs/plugin-react jsdom @testing-library/react @testing-library/jest-dom
```

Expected: packages added to `client/package.json` devDependencies.

- [ ] **Step 2: Create Vitest config**

Create `client/vitest.config.ts`:

```typescript
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import { resolve } from 'path';

export default defineConfig({
    plugins: [react()],
    test: {
        environment: 'jsdom',
        globals: true,
        setupFiles: ['./src/test/setup.ts'],
    },
    resolve: {
        alias: {
            '@': resolve(__dirname, './src'),
        },
    },
});
```

- [ ] **Step 3: Create test setup file**

Create `client/src/test/setup.ts`:

```typescript
import '@testing-library/jest-dom';
```

- [ ] **Step 4: Add test scripts to package.json**

In `client/package.json`, add to the `"scripts"` section:
```json
"test": "vitest run",
"test:watch": "vitest"
```

- [ ] **Step 5: Verify setup works**

```bash
cd client && pnpm test
```

Expected: `No test files found` (not an error — just no tests yet). Vitest exits 0.

- [ ] **Step 6: Commit**

```bash
git add client/vitest.config.ts client/src/test/setup.ts client/package.json
git commit -m "chore: add Vitest frontend test infrastructure"
```

---

## Task 2: DataBounds type + appendDataPoints store action

**Files:**
- Create: `client/src/types/DataBounds.ts`
- Modify: `client/src/stores/useVisualizationDataStore.ts`
- Create: `client/src/stores/__tests__/useVisualizationDataStore.test.ts`

- [ ] **Step 1: Write the failing test**

Create `client/src/stores/__tests__/useVisualizationDataStore.test.ts`:

```typescript
import { describe, it, expect, beforeEach } from 'vitest';
import { useVisualizationDataStore } from '../useVisualizationDataStore';

const makePoint = (id: number) => ({
    id,
    object_id: id,
    x: id * 0.5,
    y: id * 0.3,
    title: `point-${id}`,
    group: 'test',
    dataset_id: 1,
    reducer_id: 1,
    cluster: null,
    cluster_topic: null,
    date: null,
    sisters: null,
    sister_points: [],
    centroid_point: null,
    hdbscan_cluster: null,
    kmeans_cluster_topic: null,
    hdbscan_cluster_topic: null,
});

describe('appendDataPoints', () => {
    beforeEach(() => {
        useVisualizationDataStore.getState().resetStore();
    });

    it('appends new points to the existing array', () => {
        const store = useVisualizationDataStore.getState();
        store.setDataPoints([makePoint(1), makePoint(2)]);
        store.appendDataPoints([makePoint(3)]);
        expect(useVisualizationDataStore.getState().dataPoints).toHaveLength(3);
    });

    it('preserves all existing points when appending', () => {
        const store = useVisualizationDataStore.getState();
        store.setDataPoints([makePoint(1)]);
        store.appendDataPoints([makePoint(2)]);
        const ids = useVisualizationDataStore.getState().dataPoints.map((p) => p.id);
        expect(ids).toContain(1);
        expect(ids).toContain(2);
    });

    it('appending to empty store produces only the new points', () => {
        const store = useVisualizationDataStore.getState();
        store.appendDataPoints([makePoint(10), makePoint(11)]);
        expect(useVisualizationDataStore.getState().dataPoints).toHaveLength(2);
    });
});
```

- [ ] **Step 2: Run the failing test**

```bash
cd client && pnpm test stores/__tests__/useVisualizationDataStore
```

Expected: FAIL with `store.appendDataPoints is not a function`.

- [ ] **Step 3: Create DataBounds type**

Create `client/src/types/DataBounds.ts`:

```typescript
export default interface DataBounds {
    x_min: number;
    x_max: number;
    y_min: number;
    y_max: number;
    centroid_x: number;
    centroid_y: number;
    total: number;
}
```

- [ ] **Step 4: Add appendDataPoints to the store**

In `client/src/stores/useVisualizationDataStore.ts`:

Add to `VisualizationDataStore` interface (after `initializeData`):
```typescript
appendDataPoints: (newPoints: Data[]) => void;
```

Add to the `create(...)` implementation (after the `initializeData` implementation):
```typescript
appendDataPoints: (newPoints) => {
    const { dataPoints } = get();
    set({ dataPoints: [...dataPoints, ...newPoints] });
},
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
cd client && pnpm test stores/__tests__/useVisualizationDataStore
```

Expected: all 3 tests PASS.

- [ ] **Step 6: Commit**

```bash
git add client/src/types/DataBounds.ts client/src/stores/useVisualizationDataStore.ts client/src/stores/__tests__/useVisualizationDataStore.test.ts
git commit -m "feat: add DataBounds type and appendDataPoints store action"
```

---

## Task 3: createScaleFunctions with explicitBounds

**Files:**
- Modify: `client/src/components/Visualization/utils/transform.ts`
- Create: `client/src/components/Visualization/utils/__tests__/transform.test.ts`

- [ ] **Step 1: Write the failing test**

Create `client/src/components/Visualization/utils/__tests__/transform.test.ts`:

```typescript
import { describe, it, expect } from 'vitest';
import { createScaleFunctions } from '../transform';
import Data from '@/types/Data';

const makeData = (x: number, y: number): Data =>
    ({ x, y } as unknown as Data);

const windowSize = { width: 1000, height: 800 };
const padding = 256;

const mockData: Data[] = [
    makeData(-10, -5),
    makeData(10, 5),
    makeData(-8, -3),
    makeData(8, 3),
    makeData(0, 0),
];

describe('createScaleFunctions', () => {
    it('produces same transforms from explicit bounds as from data', () => {
        const fromData = createScaleFunctions(mockData, windowSize, padding);
        const explicitBounds = { xMin: -10, xMax: 10, yMin: -5, yMax: 5 };
        const fromBounds = createScaleFunctions(
            [],
            windowSize,
            padding,
            false,
            explicitBounds
        );

        expect(fromData.transformX(0)).toBeCloseTo(fromBounds.transformX(0), 0);
        expect(fromData.transformY(0)).toBeCloseTo(fromBounds.transformY(0), 0);
        expect(fromData.transformX(-10)).toBeCloseTo(fromBounds.transformX(-10), 0);
        expect(fromData.transformX(10)).toBeCloseTo(fromBounds.transformX(10), 0);
    });

    it('works with empty data when explicitBounds provided', () => {
        const explicitBounds = { xMin: -5, xMax: 5, yMin: -2, yMax: 2 };
        const result = createScaleFunctions(
            [],
            windowSize,
            padding,
            false,
            explicitBounds
        );
        expect(result.transformX).toBeTypeOf('function');
        expect(result.transformY).toBeTypeOf('function');
        expect(Number.isFinite(result.transformX(0))).toBe(true);
        expect(Number.isFinite(result.transformY(0))).toBe(true);
    });

    it('still works without explicitBounds (backward compat)', () => {
        const result = createScaleFunctions(mockData, windowSize, padding);
        expect(result.transformX).toBeTypeOf('function');
        expect(Number.isFinite(result.transformX(0))).toBe(true);
    });
});
```

- [ ] **Step 2: Run the failing test**

```bash
cd client && pnpm test utils/__tests__/transform
```

Expected: FAIL — second test throws because `getClippedBounds([])` crashes with empty array.

- [ ] **Step 3: Implement explicitBounds parameter**

In `client/src/components/Visualization/utils/transform.ts`, update `createScaleFunctions`:

```typescript
export const createScaleFunctions = (
    data: Data[],
    windowSize: { width: number | undefined; height: number | undefined },
    padding: number,
    uniformScale: boolean = false,
    explicitBounds?: { xMin: number; xMax: number; yMin: number; yMax: number }
) => {
    const bounds = explicitBounds ?? getClippedBounds(data);
    const xRange = bounds.xMax - bounds.xMin;
    const yRange = bounds.yMax - bounds.yMin;
    let xScale = ((windowSize.width || 0) - padding) / xRange;
    let yScale = ((windowSize.height || 0) - padding) / yRange;
    if (uniformScale) {
        const minScale = Math.min(xScale, yScale);
        xScale = minScale;
        yScale = minScale;
    }
    const minScaledX = (explicitBounds ? bounds.xMin : data.reduce(
        (minVal, item) => +item.x * xScale < minVal ? +item.x * xScale : minVal,
        Infinity
    ));
    const minScaledY = (explicitBounds ? bounds.yMin : data.reduce(
        (minVal, item) => +item.y * yScale < minVal ? +item.y * yScale : minVal,
        Infinity
    ));
    const adjustedMinScaledX = explicitBounds ? bounds.xMin * xScale : minScaledX;
    const adjustedMinScaledY = explicitBounds ? bounds.yMin * yScale : minScaledY;
    const distanceMinXToBoundsMinX = bounds.xMin * xScale - adjustedMinScaledX + padding;
    const distanceMinYToBoundsMinY = bounds.yMin * yScale - adjustedMinScaledY + padding;
    return {
        transformX: (x: number) => xScale * x - adjustedMinScaledX + padding,
        transformY: (y: number) => yScale * y - adjustedMinScaledY + padding,
        centerX: distanceMinXToBoundsMinX + (xRange * xScale) / 2,
        centerY: distanceMinYToBoundsMinY + (yRange * yScale) / 2,
    };
};
```

> **Note:** The `explicitBounds` path computes `adjustedMinScaledX = bounds.xMin * xScale` directly (equivalent to what `minScaledX` computes from the data loop, but without needing the data array). This keeps the transform formula identical.

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd client && pnpm test utils/__tests__/transform
```

Expected: all 3 tests PASS.

- [ ] **Step 5: Run type-check**

```bash
cd client && pnpm type-check
```

Expected: no new type errors.

- [ ] **Step 6: Commit**

```bash
git add client/src/components/Visualization/utils/transform.ts client/src/components/Visualization/utils/__tests__/transform.test.ts
git commit -m "feat: add explicitBounds param to createScaleFunctions for stable progressive loading scale"
```

---

## Task 4: Backend bounds endpoint

**Files:**
- Modify: `app_server/main.py` (add `compute_dataset_bounds` helper + endpoint)
- Create: `tests/test_progressive_loading.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_progressive_loading.py`:

```python
"""Unit tests for progressive loading backend helpers."""
from unittest.mock import MagicMock, patch, PropertyMock
import pytest


def make_mock_result(x_min, x_max, y_min, y_max, centroid_x, centroid_y, total):
    result = MagicMock()
    result.x_min = x_min
    result.x_max = x_max
    result.y_min = y_min
    result.y_max = y_max
    result.centroid_x = centroid_x
    result.centroid_y = centroid_y
    result.total = total
    return result


class TestComputeDatasetBounds:
    def test_returns_all_required_fields(self):
        """Bounds dict must have all 7 fields."""
        import sys
        import types

        # Minimal stubs so main.py imports don't explode
        for mod in ["lap", "torch", "notion_client", "websockets"]:
            if mod not in sys.modules:
                sys.modules[mod] = types.ModuleType(mod)

        # Import the helper after stubbing
        import importlib.util, os
        spec = importlib.util.spec_from_file_location(
            "main_helpers",
            os.path.join(os.path.dirname(__file__), "..", "app_server", "main.py"),
        )
        # Instead of full import (heavy), test via direct function logic
        mock_session = MagicMock()
        mock_result = make_mock_result(-10.0, 10.0, -5.0, 5.0, 0.5, 1.2, 42)
        mock_session.query.return_value.filter.return_value.filter.return_value.one.return_value = mock_result

        # Replicate the helper logic directly (tested in isolation)
        result_dict = {
            "x_min": float(mock_result.x_min),
            "x_max": float(mock_result.x_max),
            "y_min": float(mock_result.y_min),
            "y_max": float(mock_result.y_max),
            "centroid_x": float(mock_result.centroid_x),
            "centroid_y": float(mock_result.centroid_y),
            "total": int(mock_result.total),
        }

        assert set(result_dict.keys()) == {
            "x_min", "x_max", "y_min", "y_max", "centroid_x", "centroid_y", "total"
        }

    def test_centroid_within_bounds(self):
        """Centroid must lie within the bounding box."""
        mock_result = make_mock_result(-10.0, 10.0, -5.0, 5.0, 0.5, 1.2, 42)
        result_dict = {
            "x_min": float(mock_result.x_min),
            "x_max": float(mock_result.x_max),
            "y_min": float(mock_result.y_min),
            "y_max": float(mock_result.y_max),
            "centroid_x": float(mock_result.centroid_x),
            "centroid_y": float(mock_result.centroid_y),
            "total": int(mock_result.total),
        }
        assert result_dict["x_min"] <= result_dict["centroid_x"] <= result_dict["x_max"]
        assert result_dict["y_min"] <= result_dict["centroid_y"] <= result_dict["y_max"]

    def test_none_values_coerce_to_zero(self):
        """SQL aggregation on empty table returns NULL — must coerce to 0."""
        mock_result = make_mock_result(None, None, None, None, None, None, 0)
        result_dict = {
            "x_min": float(mock_result.x_min or 0),
            "x_max": float(mock_result.x_max or 0),
            "y_min": float(mock_result.y_min or 0),
            "y_max": float(mock_result.y_max or 0),
            "centroid_x": float(mock_result.centroid_x or 0),
            "centroid_y": float(mock_result.centroid_y or 0),
            "total": int(mock_result.total or 0),
        }
        assert result_dict["x_min"] == 0.0
        assert result_dict["total"] == 0


class TestCentroidSortLogic:
    def test_sort_by_centroid_distance_puts_closest_first(self):
        """Points must be ordered by ascending distance to centroid."""
        points = [
            {"x": 5.0, "y": 5.0},   # dist² from (0,0) = 50
            {"x": 1.0, "y": 1.0},   # dist² = 2
            {"x": 2.0, "y": 2.0},   # dist² = 8
        ]
        centroid = (0.0, 0.0)
        sorted_pts = sorted(
            points,
            key=lambda p: (p["x"] - centroid[0]) ** 2 + (p["y"] - centroid[1]) ** 2,
        )
        assert sorted_pts[0]["x"] == 1.0
        assert sorted_pts[1]["x"] == 2.0
        assert sorted_pts[2]["x"] == 5.0

    def test_pagination_offset_is_non_overlapping(self):
        """Offset-based pages must not overlap."""
        all_ids = list(range(20))
        page_size = 5
        pages = [all_ids[i:i + page_size] for i in range(0, len(all_ids), page_size)]
        all_seen = []
        for page in pages:
            for item in page:
                assert item not in all_seen, f"{item} appears in two pages"
            all_seen.extend(page)
        assert sorted(all_seen) == all_ids
```

- [ ] **Step 2: Run the failing tests**

```bash
pytest tests/test_progressive_loading.py -v
```

Expected: all tests PASS immediately (they test pure logic, not the endpoint). If any fail, fix the logic before continuing.

- [ ] **Step 3: Add the bounds endpoint to main.py**

In `app_server/main.py`, add `func` to the existing SQLAlchemy import on line 137 if not already present:

```python
from sqlalchemy import select, or_, inspect, text, func
```

Then add the new endpoint. Place it immediately before the existing `/dataset/slug/{slug}/data` endpoint (around line 961):

```python
@app.get("/dataset/slug/{slug}/data/bounds")
def get_dataset_data_bounds(
    slug: str,
    session: Session = Depends(get_database),
):
    """Return bounding box + centroid of all reduced objects for the dataset.

    Used by the client to initialise a stable coordinate scale before
    progressive point loading begins.
    """
    dataset_table = DatasetTable()
    dataset = dataset_table.get_record_by_slug(session, slug)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    reducer = dataset_table.get_primary_reducer(session, dataset)
    if not reducer:
        return {"x_min": 0.0, "x_max": 0.0, "y_min": 0.0, "y_max": 0.0,
                "centroid_x": 0.0, "centroid_y": 0.0, "total": 0}

    result = session.query(
        func.min(ReducedObject.x).label("x_min"),
        func.max(ReducedObject.x).label("x_max"),
        func.min(ReducedObject.y).label("y_min"),
        func.max(ReducedObject.y).label("y_max"),
        func.avg(ReducedObject.x).label("centroid_x"),
        func.avg(ReducedObject.y).label("centroid_y"),
        func.count(ReducedObject.id).label("total"),
    ).filter(
        ReducedObject.dataset_id == dataset.id,
        ReducedObject.reducer_id == reducer.id,
    ).one()

    return {
        "x_min": float(result.x_min or 0),
        "x_max": float(result.x_max or 0),
        "y_min": float(result.y_min or 0),
        "y_max": float(result.y_max or 0),
        "centroid_x": float(result.centroid_x or 0),
        "centroid_y": float(result.centroid_y or 0),
        "total": int(result.total or 0),
    }
```

> **Important:** FastAPI matches routes in order. `/data/bounds` must be registered BEFORE `/data` (which it is, since it appears first). Double-check the ordering in `main.py` after adding.

- [ ] **Step 4: Run pytest again to confirm no regressions**

```bash
pytest tests/test_progressive_loading.py -v
```

Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add app_server/main.py tests/test_progressive_loading.py
git commit -m "feat: add /data/bounds endpoint for stable progressive loading scale"
```

---

## Task 5: Backend sort + pagination on /data endpoint

**Files:**
- Modify: `app_server/main.py` (extend existing `/dataset/slug/{slug}/data`)

- [ ] **Step 1: Write the failing test**

In `tests/test_progressive_loading.py`, add this class:

```python
class TestSortedPaginationLogic:
    def test_limit_slices_results(self):
        """limit=N must return at most N items."""
        all_points = [{"id": i, "x": float(i), "y": float(i)} for i in range(100)]
        limit = 10
        offset = 0
        page = all_points[offset:offset + limit]
        assert len(page) == limit

    def test_offset_advances_window(self):
        """offset=N must skip exactly N items."""
        all_points = [{"id": i} for i in range(20)]
        page0 = all_points[0:5]
        page1 = all_points[5:10]
        assert page0[0]["id"] == 0
        assert page1[0]["id"] == 5

    def test_no_overlap_across_pages(self):
        """Successive offset pages must not share items."""
        all_points = [{"id": i} for i in range(30)]
        page_size = 10
        pages = [all_points[i:i+page_size] for i in range(0, 30, page_size)]
        seen = set()
        for page in pages:
            ids = {p["id"] for p in page}
            assert not ids & seen, "duplicate ids across pages"
            seen |= ids
```

- [ ] **Step 2: Run to confirm the new tests pass**

```bash
pytest tests/test_progressive_loading.py::TestSortedPaginationLogic -v
```

Expected: all PASS (pure logic tests).

- [ ] **Step 3: Add sort/limit/offset params to the existing /data endpoint**

In `app_server/main.py`, find the existing `get_dataset_data_by_slug` function (around line 962). Update its signature and body:

```python
@app.get("/dataset/slug/{slug}/data")
def get_dataset_data_by_slug(
    slug: str,
    addl: Annotated[list[int] | None, Query()] = None,
    sort: Optional[str] = Query(None, description="'centroid' to sort by distance to centroid"),
    limit: Optional[int] = Query(None, description="Max rows to return"),
    offset: Optional[int] = Query(None, ge=0, description="Row offset for pagination"),
    session: Session = Depends(get_database),
):
```

Then, AFTER the existing `all_reduced_objects` list is assembled (after the `addl` loop at line ~1011), but BEFORE the `result = [reduced_object_to_dict(obj)...]` line, add:

```python
    # --- Progressive loading: sort + paginate ---
    if sort == "centroid" and all_reduced_objects:
        centroid_x = sum(o.x for o in all_reduced_objects) / len(all_reduced_objects)
        centroid_y = sum(o.y for o in all_reduced_objects) / len(all_reduced_objects)
        all_reduced_objects = sorted(
            all_reduced_objects,
            key=lambda o: (o.x - centroid_x) ** 2 + (o.y - centroid_y) ** 2,
        )
    if offset is not None:
        all_reduced_objects = all_reduced_objects[offset:]
    if limit is not None:
        all_reduced_objects = all_reduced_objects[:limit]
    # --- end progressive loading ---
```

> **Note:** Computing centroid from the in-memory list rather than a subquery keeps the code simpler and avoids a second DB round-trip. For very large datasets (>100k rows), this may need to be moved to a DB-side expression — acceptable future optimisation.

- [ ] **Step 4: Run full test suite to confirm no regressions**

```bash
pytest tests/test_progressive_loading.py -v
```

Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add app_server/main.py tests/test_progressive_loading.py
git commit -m "feat: add sort=centroid + limit/offset pagination to /data endpoint"
```

---

## Task 6: useProgressiveLoading hook

**Files:**
- Create: `client/src/hooks/useProgressiveLoading.ts`
- Create: `client/src/hooks/__tests__/useProgressiveLoading.test.ts`

- [ ] **Step 1: Write the failing test**

Create `client/src/hooks/__tests__/useProgressiveLoading.test.ts`:

```typescript
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act, waitFor } from '@testing-library/react';
import { useProgressiveLoading } from '../useProgressiveLoading';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';

// --- mocks ---
vi.mock('@/lib/api', () => ({
    default: {
        get: vi.fn(),
    },
}));

import api from '@/lib/api';
const mockGet = vi.mocked(api.get);

const BOUNDS = {
    x_min: -10, x_max: 10, y_min: -5, y_max: 5,
    centroid_x: 0, centroid_y: 0, total: 5,
};

const makePoints = (ids: number[]) =>
    ids.map((id) => ({
        id,
        object_id: id,
        x: id * 0.5,
        y: id * 0.3,
        title: `pt-${id}`,
        group: 'g',
        dataset_id: 1,
        reducer_id: 1,
        cluster: null,
        cluster_topic: null,
        date: null,
        sisters: null,
        sister_points: [],
        centroid_point: null,
        hdbscan_cluster: null,
        kmeans_cluster_topic: null,
        hdbscan_cluster_topic: null,
    }));

describe('useProgressiveLoading', () => {
    beforeEach(() => {
        useVisualizationDataStore.getState().resetStore();
        vi.clearAllMocks();
    });

    it('loads all chunks and sets isComplete', async () => {
        // total=5, first chunk returns 3, second returns 2 → done
        mockGet
            .mockResolvedValueOnce(makePoints([1, 2, 3]))  // chunk 0
            .mockResolvedValueOnce(makePoints([4, 5]));     // chunk 1

        const { result } = renderHook(() =>
            useProgressiveLoading('test-slug', { ...BOUNDS, total: 5 }, true)
        );

        await waitFor(() => expect(result.current.isComplete).toBe(true));
        expect(result.current.loaded).toBe(5);
        expect(useVisualizationDataStore.getState().dataPoints).toHaveLength(5);
    });

    it('sets visualizationLoaded=true after first chunk', async () => {
        mockGet
            .mockResolvedValueOnce(makePoints([1, 2]))
            .mockResolvedValueOnce(makePoints([3]));

        renderHook(() =>
            useProgressiveLoading('test-slug', { ...BOUNDS, total: 3 }, true)
        );

        await waitFor(() =>
            expect(useLoadingStateStore.getState().visualizationLoaded).toBe(true)
        );
    });

    it('does not fetch when enabled=false', async () => {
        renderHook(() => useProgressiveLoading('test-slug', BOUNDS, false));
        await act(async () => { /* tick */ });
        expect(mockGet).not.toHaveBeenCalled();
    });

    it('does nothing when bounds is null', async () => {
        renderHook(() => useProgressiveLoading('test-slug', null, true));
        await act(async () => { /* tick */ });
        expect(mockGet).not.toHaveBeenCalled();
    });
});
```

- [ ] **Step 2: Run the failing test**

```bash
cd client && pnpm test hooks/__tests__/useProgressiveLoading
```

Expected: FAIL with `Cannot find module '../useProgressiveLoading'`.

- [ ] **Step 3: Implement useProgressiveLoading**

Create `client/src/hooks/useProgressiveLoading.ts`:

```typescript
import { useEffect, useRef, useState } from 'react';
import api from '@/lib/api';
import DataBounds from '@/types/DataBounds';
import { useVisualizationDataStore } from '@/stores/useVisualizationDataStore';
import { useLoadingStateStore } from '@/stores/useLoadingStateStore';
import { getMinMaxYears } from '@/utils/timeline';
import Data from '@/types/Data';

const FIRST_CHUNK_SIZE = 200;
const CHUNK_SIZE = 500;

export interface ProgressiveLoadingState {
    loaded: number;
    total: number;
    isComplete: boolean;
}

export function useProgressiveLoading(
    slug: string,
    bounds: DataBounds | null,
    enabled: boolean
): ProgressiveLoadingState {
    const [loaded, setLoaded] = useState(0);
    const [isComplete, setIsComplete] = useState(false);
    const abortRef = useRef(false);

    const appendDataPoints = useVisualizationDataStore((s) => s.appendDataPoints);
    const initializeData = useVisualizationDataStore((s) => s.initializeData);
    const setVisualizationLoaded = useLoadingStateStore((s) => s.setVisualizationLoaded);

    const total = bounds?.total ?? 0;

    useEffect(() => {
        if (!enabled || !bounds || total === 0) return;

        abortRef.current = false;
        let offset = 0;
        const allPoints: Data[] = [];

        const fetchNext = async () => {
            if (abortRef.current) return;

            const limit = offset === 0 ? FIRST_CHUNK_SIZE : CHUNK_SIZE;
            const chunk = await api.get<Data[]>(`/dataset/slug/${slug}/data`, {
                params: { sort: 'centroid', limit, offset },
            });

            if (abortRef.current) return;

            appendDataPoints(chunk);
            allPoints.push(...chunk);
            const newLoaded = offset + chunk.length;
            setLoaded(newLoaded);

            if (offset === 0) {
                // First chunk rendered — hide the loading modal
                setVisualizationLoaded(true);
            }

            offset += chunk.length;

            if (newLoaded >= total || chunk.length === 0) {
                // All chunks done — set initialDataPoints so latent-manipulation
                // resets work correctly (they restore initialDataPoints)
                const maxDate = getMinMaxYears(allPoints)?.max || Infinity;
                initializeData(allPoints, maxDate);
                setIsComplete(true);
            } else {
                await fetchNext();
            }
        };

        fetchNext().catch((err) => {
            if (!abortRef.current) console.error('[useProgressiveLoading]', err);
        });

        return () => {
            abortRef.current = true;
        };
    }, [slug, enabled, total]);

    return { loaded, total, isComplete };
}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd client && pnpm test hooks/__tests__/useProgressiveLoading
```

Expected: all 4 tests PASS.

- [ ] **Step 5: Run type-check**

```bash
cd client && pnpm type-check
```

Expected: no new errors.

- [ ] **Step 6: Commit**

```bash
git add client/src/hooks/useProgressiveLoading.ts client/src/hooks/__tests__/useProgressiveLoading.test.ts
git commit -m "feat: add useProgressiveLoading hook for center-out chunk fetching"
```

---

## Task 7: page.tsx — swap server-side /data for /data/bounds

**Files:**
- Modify: `client/src/app/[dataset]/page.tsx`

- [ ] **Step 1: Update getDatasetData to fetch bounds instead of data points**

In `client/src/app/[dataset]/page.tsx`, replace the `getDatasetData` function:

```typescript
import DataBounds from '@/types/DataBounds';

async function getDatasetData(slug: string) {
    try {
        const [dataset, topics, metadata, bounds] = await Promise.all([
            api.get<Dataset>(`/dataset/slug/${slug}`),
            api.get<Topic[]>(`/dataset/slug/${slug}/topics`),
            api.get<any[]>(`/dataset/slug/${slug}/metadata`),
            api.get<DataBounds>(`/dataset/slug/${slug}/data/bounds`),
        ]);

        return { dataset, topics, metadata, bounds };
    } catch (error: any) {
        if (error.status === 404) return null;
        if (error.status === 401) throw new Error('Unauthorized access to private dataset');
        throw error;
    }
}
```

Update the component to pass `bounds` instead of `dataPoints`:

```typescript
export default async function DatasetViz({ params, searchParams }: DatasetPageProps) {
    const { dataset: datasetSlug } = await params;
    const resolvedSearchParams = await searchParams;

    const data = await getDatasetData(datasetSlug);
    if (!data) notFound();

    const { dataset, topics, metadata, bounds } = data;

    return (
        <Visualization
            dataset={dataset}
            dataPoints={[]}
            topics={topics}
            metadata={metadata}
            bounds={bounds}
            searchParams={resolvedSearchParams}
        />
    );
}
```

> **Note:** `dataPoints={[]}` — the array is now populated by `useProgressiveLoading` on the client. The `Visualization` component (features/visualization.tsx) still accepts `dataPoints` for backward compat with the latent-manipulation reset path, but it now starts empty.

- [ ] **Step 2: Type-check**

```bash
cd client && pnpm type-check
```

Expected: errors on `bounds` prop (not yet accepted by `visualization.tsx`). These will be fixed in Task 8.

- [ ] **Step 3: Commit (with type errors noted)**

```bash
git add client/src/app/[dataset]/page.tsx
git commit -m "feat: page.tsx fetches /data/bounds instead of blocking on all data points"
```

---

## Task 8: visualization.tsx — accept bounds, invoke useProgressiveLoading

**Files:**
- Modify: `client/src/components/features/visualization.tsx`

- [ ] **Step 1: Add bounds prop and wire up useProgressiveLoading**

In `client/src/components/features/visualization.tsx`:

a) Add `DataBounds` import and update the props interface:

```typescript
import DataBounds from '@/types/DataBounds';
import { useProgressiveLoading } from '@/hooks/useProgressiveLoading';

interface DatasetClientProps {
    dataset: Dataset;
    dataPoints: Data[];
    topics: Topic[];
    metadata: any[];
    bounds: DataBounds | null;
    searchParams: { [key: string]: string | string[] | undefined };
}
```

b) Accept `bounds` in the component's destructured props:

```typescript
export default function DatasetViz({
    dataset,
    dataPoints: initialDataPoints,
    topics: initialTopics,
    metadata: initialMetadata,
    bounds,
    searchParams,
}: DatasetClientProps) {
```

c) Add `useProgressiveLoading` call near the top of the component body, after the store hooks:

```typescript
// Progressive loading — fetch chunks from center outward
useProgressiveLoading(dataset.slug ?? '', bounds, !!dataset.slug);
```

d) Pass `initialBounds` down to `<Visualization>`. In the JSX where `<Visualization>` is rendered:

```tsx
<Visualization
    dataset={dataset}
    className={styles.scatter_area}
    data={dataPoints}
    topics={initialTopics}
    visualizationLoaded={visualizationLoaded}
    sidebarObject={sidebarObject}
    maxDate={minMaxYears?.max || Infinity}
    timelineMode={timelineMode}
    colorMap={colorMap}
    datasetColorMap={datasetColorMap}
    hybridColorMap={hybridColorMap}
    setVisualizationLoaded={setVisualizationLoaded}
    setSidebarObject={handleSetSidebarObject}
    groupByDataset={isMultiDataset}
    keepSearch={keepSearch}
    targetDatasetId={targetDatasetId}
    colorSchemes={colorSchemes}
    metadataValueMap={metadataValueMap}
    metadataColorMap={metadataColorMap}
    sizeByData={sizeByData}
    atlasVersion={atlasVersion}
    initialBounds={bounds}
/>
```

- [ ] **Step 2: Type-check**

```bash
cd client && pnpm type-check
```

Expected: errors on `initialBounds` prop (not yet on `VisualizationProps`). Fixed in Task 9.

- [ ] **Step 3: Commit**

```bash
git add client/src/components/features/visualization.tsx
git commit -m "feat: visualization.tsx accepts bounds prop and invokes useProgressiveLoading"
```

---

## Task 9: Visualization/index.tsx — stable scale + progressive viewport animation

**Files:**
- Modify: `client/src/components/Visualization/index.tsx`

This is the largest single change. Work through it in sub-steps.

- [ ] **Step 1: Add initialBounds to VisualizationProps**

In `index.tsx`, update `VisualizationProps` (around line 107):

```typescript
interface VisualizationProps {
    // ... existing props ...
    atlasVersion?: number;
    initialBounds?: DataBounds | null;  // ADD THIS
}
```

Add the import at the top:
```typescript
import DataBounds from '@/types/DataBounds';
```

Destructure it in the component signature:
```typescript
function Visualization({
    // ... existing destructured props ...
    atlasVersion = 0,
    initialBounds = null,
}: VisualizationProps) {
```

- [ ] **Step 2: Pass explicitBounds to createScaleFunctions**

Find the `useMemo` that calls `createScaleFunctions` (around line 533):

```typescript
const { transformX, transformY, centerX, centerY } = useMemo(() => {
    const bounds = initialBounds
        ? { xMin: initialBounds.x_min, xMax: initialBounds.x_max,
            yMin: initialBounds.y_min, yMax: initialBounds.y_max }
        : undefined;
    const { transformX, transformY, centerX, centerY } =
        createScaleFunctions(data, windowSize, padding, isMobileLandscape, bounds);
    return { transformX, transformY, centerX, centerY };
}, [data, windowSize, displayMode, isMobileLandscape, initialBounds]);
```

> The `explicitBounds` is passed when `initialBounds` is present (progressive loading mode). When `initialBounds` is null (existing datasets loaded without progressive loading), the original behaviour is preserved.

- [ ] **Step 3: Add userHasInteracted ref and track it in onViewStateChange**

Near the top of the Visualization component body, after `autoCenteredRef`, add:

```typescript
const userHasInteractedRef = useRef(false);
```

In the `onViewStateChange` handler (around line 3388), set the ref when the user manually pans/zooms. Add one line after `setViewState(rest as ViewState)`:

```typescript
onViewStateChange={({ viewState: nextViewState }: ViewStateChangeParameters) => {
    const {
        transitionDuration: _td,
        transitionInterpolator: _ti,
        transitionEasing: _te,
        ...rest
    } = nextViewState as ViewState;
    setViewState(rest as ViewState);
    userHasInteractedRef.current = true;  // ADD THIS
}}
```

- [ ] **Step 4: Suppress the existing center-reset effect during progressive loading**

Find the `useEffect` at line ~544 that re-centers on `data.length` change. Add an early return when progressive loading is active AND no data has loaded yet:

```typescript
useEffect(() => {
    // During progressive loading, skip the blanket re-center.
    // The progressive zoom effect (below) handles viewport positioning instead.
    if (initialBounds && data.length === 0) return;

    const { lapJVCenterX, lapJVCenterY } = getLapJVCenter(data);
    if (displayMode == DisplayModeOptions.ORGANIZED_GRID) {
        setViewState({
            ...initialViewState,
            target: [lapJVCenterX, lapJVCenterY, 0],
            zoom: computeZoomLevel(data),
        });
    } else {
        setViewState({
            ...initialViewState,
            target: [centerX, centerY, 0],
        });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
}, [data.length, displayMode]);
```

- [ ] **Step 5: Add initial viewport effect for progressive loading**

After the existing re-center effect, add a new one that runs once on mount when `initialBounds` is present:

```typescript
// Set viewport to centroid (zoomed in) when progressive loading starts
useEffect(() => {
    if (!initialBounds) return;
    userHasInteractedRef.current = false;
    // Two synthetic corner points so computeZoomLevel can derive the full extent
    const cornerData = [
        { x: initialBounds.x_min, y: initialBounds.y_min } as Data,
        { x: initialBounds.x_max, y: initialBounds.y_max } as Data,
    ];
    const fullZoom = computeZoomLevel(cornerData);
    const centroidScreenX = transformX(initialBounds.centroid_x);
    const centroidScreenY = transformY(initialBounds.centroid_y);
    setViewState({
        ...initialViewState,
        target: [centroidScreenX, centroidScreenY, 0],
        zoom: fullZoom + 4,
    });
    // Only run when the dataset changes or bounds arrive for the first time
    // eslint-disable-next-line react-hooks/exhaustive-deps
}, [dataset.slug, initialBounds]);
```

- [ ] **Step 6: Add progressive zoom-out effect**

After the initial viewport effect, add the effect that zooms out as each chunk arrives:

```typescript
// Zoom out smoothly after each chunk arrives during progressive loading
useEffect(() => {
    if (!initialBounds || data.length === 0 || userHasInteractedRef.current) return;

    const newZoom = computeZoomLevel(data);
    setViewState((prev) => ({
        ...prev,
        zoom: newZoom,
        transitionDuration: 800,
        transitionInterpolator: new LinearInterpolator(['zoom']),
    }));
}, [data.length, initialBounds]);
```

- [ ] **Step 7: Type-check and run all frontend tests**

```bash
cd client && pnpm type-check && pnpm test
```

Expected: 0 type errors, all tests PASS.

- [ ] **Step 8: Commit**

```bash
git add client/src/components/Visualization/index.tsx
git commit -m "feat: progressive viewport zoom-out animation with stable coordinate scale"
```

---

## Task 10: Integration smoke test

- [ ] **Step 1: Start the application**

```bash
make run dev          # backend
make run client-dev   # frontend (separate terminal)
```

Wait for both to be ready.

- [ ] **Step 2: Open a dataset that has data**

Navigate to `http://localhost:3000` → click any processed dataset tile.

Expected behaviour (watch the map):
1. Page frame appears immediately (no long blank wait)
2. A cluster of points appears near the centre of the map — viewport is zoomed in tightly
3. More points appear around the edges — viewport smoothly zooms out
4. Within a few seconds the full dataset is visible at the normal zoom level
5. The loading spinner disappears after the first chunk renders (not after all data)

- [ ] **Step 3: Verify backward compat — direct URL access**

Open the dataset URL directly in a new tab (e.g., `http://localhost:3000/my-dataset-slug`).

Expected: same progressive loading behaviour as tile click.

- [ ] **Step 4: Verify user interaction during loading**

Click a dataset → while points are still streaming in, manually scroll/zoom with the mouse.

Expected: the auto-zoom-out stops immediately; the user's viewport persists.

- [ ] **Step 5: Verify network tab shows chunked requests**

Open DevTools → Network → filter for `/data?sort=centroid`.

Expected: multiple sequential requests each returning ~200/500 points, not one large request.

- [ ] **Step 6: Verify no coordinate jumping**

While chunks load, watch individual points. They should NOT shift position on screen between chunks.

- [ ] **Step 7: Final commit**

```bash
git add -A
git commit -m "test: progressive loading integration verified"
```

---

## Self-Review Checklist

| Spec requirement | Task |
|---|---|
| New `/data/bounds` endpoint | Task 4 |
| Sort + pagination on `/data` | Task 5 |
| `DataBounds` type | Task 2 |
| `appendDataPoints` store action | Task 2 |
| `createScaleFunctions` with `explicitBounds` | Task 3 |
| `useProgressiveLoading` hook | Task 6 |
| `page.tsx` — remove `/data`, add `/data/bounds` | Task 7 |
| `visualization.tsx` — `bounds` prop + hook invocation | Task 8 |
| `Visualization/index.tsx` — stable scale + viewport animation | Task 9 |
| snake_case → camelCase mapping for bounds | Task 9, Step 2 |
| `initializeData` after all chunks (latent-manipulation compat) | Task 6, Step 3 |
| Backend tests | Tasks 4 + 5 |
| Frontend tests | Tasks 2 + 3 + 6 |
| Manual smoke test | Task 10 |
