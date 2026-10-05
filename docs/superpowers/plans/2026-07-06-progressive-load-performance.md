# Progressive-Load Performance Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a dataset map show its true shape near-instantly on load by
replacing the O(n²) centroid-sort chunk endpoint with indexed `stream_order`
pagination, shipping an overview point cloud in the SSR bounds response, and
throttling per-chunk client recomputes.

**Architecture:** A new nullable `stream_order` column on `reduced_object`
holds a random permutation, backfilled lazily and idempotently on first read.
The `/data` endpoint gains `sort=stream` (indexed `ORDER BY stream_order
LIMIT/OFFSET`, no full-table load) and `/data/bounds` returns the first ~1000
`[id, x, y]` triples so the map's silhouette is drawn at first paint. On the
client, the progressive hook requests `sort=stream`, overview points fill the
gap until real points stream in, the per-chunk zoom-out animation is
neutralized (chunks now span the full extent), and the expensive
timeline/cluster/contour recomputes are throttled to ~1/sec during streaming.

**Tech Stack:** FastAPI + SQLAlchemy (Python 3.11), Alembic, Next.js 14 +
TypeScript + Zustand + deck.gl, pytest, vitest.

## Global Constraints

- Python: match existing SQLAlchemy 2.0 `Mapped[...]` model style in
  `shared/database/database.py`.
- Alembic head is currently `1a2b3c4d5e6f`; the new migration's
  `down_revision` MUST be `1a2b3c4d5e6f`. Migrations are guarded with an
  idempotent `_column_exists` check (see existing migrations).
- `stream_order` permutation is assigned in Python (shuffle) then bulk-updated
  — NOT via a DB-specific `row_number() OVER (ORDER BY random())`. This keeps
  the helper portable and testable on SQLite in-memory (the repo's pytest DB).
- pytest runs from repo root: `pip install pytest aiohttp requests
  python-dateutil && pytest`. DB tests use an in-memory SQLite engine built
  from `Base.metadata.create_all` (see `tests/test_device_flow.py`).
- Client tests: `cd client && pnpm test` (vitest, config already present).
- Overview triples are `[id, x, y]` (numbers). They are rendered as synthetic
  scatter points ONLY; they must never enter the Zustand `dataPoints` store
  (other panels read `dataPoints` and would show empty-title rows).
- Frequent commits: one commit per task.

---

### Task 1: Add `stream_order` column (schema + migration)

**Files:**
- Modify: `shared/database/database.py:184-209` (ReducedObject model)
- Create: `sql/migrations/versions/a7b8c9d0e1f2_add_stream_order_to_reduced_object.py`

**Interfaces:**
- Produces: `ReducedObject.stream_order: Mapped[Optional[int]]` and DB column
  `reduced_object.stream_order` (nullable int) with composite index
  `ix_reduced_object_stream` on `(dataset_id, reducer_id, stream_order)`.

- [ ] **Step 1: Add the column to the model**

In `shared/database/database.py`, inside `class ReducedObject`, add after the
`centroid_point` line (currently line 200):

```python
    # Random permutation used to page reduced objects for progressive map
    # loading (see progressive-load-performance plan). Nullable: backfilled
    # lazily on first read by DatasetTable.ensure_stream_order.
    stream_order: Mapped[Optional[int]] = mapped_column(default=None, index=False)
```

- [ ] **Step 2: Write the Alembic migration**

Create `sql/migrations/versions/a7b8c9d0e1f2_add_stream_order_to_reduced_object.py`:

```python
"""add_stream_order_to_reduced_object

Adds ``reduced_object.stream_order`` (nullable int) plus a composite index
on ``(dataset_id, reducer_id, stream_order)`` so the progressive-load /data
endpoint can page points with an indexed ORDER BY instead of loading and
sorting the whole table per chunk. Nullable + lazily backfilled so existing
datasets need no reprocessing.

Revision ID: a7b8c9d0e1f2
Revises: 1a2b3c4d5e6f
Create Date: 2026-07-06 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "1a2b3c4d5e6f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = :t
              AND column_name = :c
            LIMIT 1
            """
        ),
        {"t": table_name, "c": column_name},
    ).first()
    return res is not None


def _index_exists(index_name: str) -> bool:
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT 1 FROM pg_indexes
            WHERE schemaname = current_schema() AND indexname = :n
            LIMIT 1
            """
        ),
        {"n": index_name},
    ).first()
    return res is not None


def upgrade() -> None:
    if not _column_exists("reduced_object", "stream_order"):
        op.add_column(
            "reduced_object",
            sa.Column("stream_order", sa.Integer(), nullable=True),
        )
    if not _index_exists("ix_reduced_object_stream"):
        op.create_index(
            "ix_reduced_object_stream",
            "reduced_object",
            ["dataset_id", "reducer_id", "stream_order"],
        )


def downgrade() -> None:
    if _index_exists("ix_reduced_object_stream"):
        op.drop_index("ix_reduced_object_stream", table_name="reduced_object")
    if _column_exists("reduced_object", "stream_order"):
        op.drop_column("reduced_object", "stream_order")
```

- [ ] **Step 3: Verify the migration chain resolves to a single head**

Run: `python3 - <<'EOF'
import os,re,glob
revs={}; refs=set()
for f in glob.glob('sql/migrations/versions/*.py'):
    t=open(f).read()
    r=re.search(r'^revision\s*[:=].*?[\x27"]([0-9a-zA-Z_]+)[\x27"]',t,re.M)
    dn=re.search(r'^down_revision\s*[:=]\s*(.+)$',t,re.M)
    if r: revs[r.group(1)]=os.path.basename(f)
    if dn:
        for m in re.findall(r"[\x27\"]([0-9a-zA-Z_]+)[\x27\"]",dn.group(1)): refs.add(m)
print("HEADS:",[r for r in revs if r not in refs])
EOF`

Expected: `HEADS: ['a7b8c9d0e1f2']` (exactly one head).

- [ ] **Step 4: Commit**

```bash
git add shared/database/database.py sql/migrations/versions/a7b8c9d0e1f2_add_stream_order_to_reduced_object.py
git commit -m "feat: add stream_order column + index to reduced_object"
```

---

### Task 2: `ensure_stream_order` backfill helper

**Files:**
- Modify: `shared/database/dataset_table.py` (add method to `DatasetTable`)
- Test: `tests/test_stream_order_helper.py`

**Interfaces:**
- Consumes: `ReducedObject.stream_order` (Task 1).
- Produces: `DatasetTable.ensure_stream_order(self, db: Session, dataset,
  reducer) -> None`. Idempotent. After it returns, every `reduced_object` row
  for `(dataset.id, reducer.id)` has a distinct non-null `stream_order`
  forming the permutation `1..n`. No-ops when no rows are NULL.

- [ ] **Step 1: Write the failing test**

Create `tests/test_stream_order_helper.py`:

```python
"""Unit tests for DatasetTable.ensure_stream_order (progressive-load backfill).

Uses an in-memory SQLite DB. FK enforcement is off by default on SQLite, so we
insert reduced_object rows directly with scalar dataset_id/reducer_id/object_id
without materialising parent rows.
"""

import types

import pytest


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(session, dataset_id, reducer_id, n):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i),
                y=float(-i),
                title=f"t{i}",
                object_id=i + 1,
                dataset_id=dataset_id,
                reducer_id=reducer_id,
            )
        )
    session.commit()


def _stream_orders(session, dataset_id, reducer_id):
    from shared.database.database import ReducedObject

    rows = (
        session.query(ReducedObject.stream_order)
        .filter(
            ReducedObject.dataset_id == dataset_id,
            ReducedObject.reducer_id == reducer_id,
        )
        .all()
    )
    return sorted(r[0] for r in rows)


def test_assigns_complete_permutation():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base
    from shared.database.dataset_table import DatasetTable

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    _seed(session, dataset_id=1, reducer_id=1, n=10)

    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    DatasetTable().ensure_stream_order(session, ds, rd)

    assert _stream_orders(session, 1, 1) == list(range(1, 11))


def test_is_idempotent_and_scoped():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base, ReducedObject
    from shared.database.dataset_table import DatasetTable

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    _seed(session, dataset_id=1, reducer_id=1, n=5)
    _seed(session, dataset_id=2, reducer_id=1, n=3)

    ds1 = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds1, rd)

    first = dict(
        session.query(ReducedObject.id, ReducedObject.stream_order)
        .filter(ReducedObject.dataset_id == 1)
        .all()
    )
    # Second call must not renumber (no NULLs remain → no-op).
    dt.ensure_stream_order(session, ds1, rd)
    second = dict(
        session.query(ReducedObject.id, ReducedObject.stream_order)
        .filter(ReducedObject.dataset_id == 1)
        .all()
    )
    assert first == second
    # dataset 2 was never touched.
    other = (
        session.query(ReducedObject.stream_order)
        .filter(ReducedObject.dataset_id == 2)
        .all()
    )
    assert all(o[0] is None for o in other)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_stream_order_helper.py -v`
Expected: FAIL with `AttributeError: 'DatasetTable' object has no attribute 'ensure_stream_order'`.

- [ ] **Step 3: Implement the helper**

In `shared/database/dataset_table.py`, add `import random` at the top with the
other imports, and add this method to `class DatasetTable` (e.g. right after
`get_all_reduced_objects`):

```python
    def ensure_stream_order(self, db: Session, dataset, reducer) -> None:
        """Backfill reduced_object.stream_order for (dataset, reducer).

        Assigns a random permutation 1..n to rows whose stream_order is NULL.
        Idempotent: no-ops once every row is numbered. Called lazily from the
        read endpoints so existing datasets need no reprocessing. The Python
        shuffle keeps this portable (works on SQLite in tests and Postgres in
        prod) rather than relying on a DB-specific window function.
        """
        ids = [
            row[0]
            for row in db.query(ReducedObject.id)
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
                ReducedObject.stream_order.is_(None),
            )
            .all()
        ]
        if not ids:
            return
        # Continue numbering after any rows already assigned (e.g. a partial
        # prior backfill), so the final set is still a gapless 1..n.
        existing_max = (
            db.query(func.max(ReducedObject.stream_order))
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
            )
            .scalar()
            or 0
        )
        random.shuffle(ids)
        mappings = [
            {"id": rid, "stream_order": existing_max + i + 1}
            for i, rid in enumerate(ids)
        ]
        db.bulk_update_mappings(ReducedObject, mappings)
        db.commit()
```

Confirm `func` and `ReducedObject` are already imported in this module (they
are used by `get_all_reduced_objects` / other methods). If `func` is not
imported, add `from sqlalchemy import func`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_stream_order_helper.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Commit**

```bash
git add shared/database/dataset_table.py tests/test_stream_order_helper.py
git commit -m "feat: add ensure_stream_order lazy backfill helper"
```

---

### Task 3: `sort=stream` indexed pagination in `/data`

**Files:**
- Modify: `app_server/main.py:1025-1148` (`get_dataset_data_by_slug`)
- Modify: `client/src/hooks/useProgressiveLoading.ts:41-43`
- Test: `tests/test_data_stream_pagination.py`

**Interfaces:**
- Consumes: `DatasetTable.ensure_stream_order` (Task 2),
  `reduced_object_to_dict` (existing nested fn — extract to module scope, see
  Step 3).
- Produces: `GET /dataset/slug/{slug}/data?sort=stream&limit&offset` returning
  a JSON list of point dicts ordered by `stream_order`, paginated in SQL.

- [ ] **Step 1: Write the failing test**

Create `tests/test_data_stream_pagination.py`:

```python
"""The sort=stream path must page reduced objects by stream_order in SQL,
returning disjoint, ordered, complete pages — without loading the whole table.
We test the query helper the endpoint delegates to (get_stream_page) directly
against in-memory SQLite.
"""

import types

import pytest


def _seed(session, n):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i), y=float(-i), title=f"t{i}",
                object_id=i + 1, dataset_id=1, reducer_id=1,
            )
        )
    session.commit()


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_stream_pages_are_ordered_disjoint_and_complete(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=7)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    page0 = dt.get_stream_page(session, ds, rd, limit=3, offset=0)
    page1 = dt.get_stream_page(session, ds, rd, limit=3, offset=3)
    page2 = dt.get_stream_page(session, ds, rd, limit=3, offset=6)

    orders0 = [r.stream_order for r in page0]
    orders1 = [r.stream_order for r in page1]
    orders2 = [r.stream_order for r in page2]

    assert orders0 == [1, 2, 3]
    assert orders1 == [4, 5, 6]
    assert orders2 == [7]
    seen = {r.id for r in page0 + page1 + page2}
    assert len(seen) == 7  # disjoint + complete
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_data_stream_pagination.py -v`
Expected: FAIL with `AttributeError: 'DatasetTable' object has no attribute 'get_stream_page'`.

- [ ] **Step 3: Add `get_stream_page` to DatasetTable**

In `shared/database/dataset_table.py`, add to `class DatasetTable`:

```python
    def get_stream_page(self, db: Session, dataset, reducer, limit, offset):
        """Return one page of reduced objects ordered by stream_order.

        Indexed ORDER BY + LIMIT/OFFSET — does not load the whole table.
        Caller must have run ensure_stream_order first.
        """
        q = (
            db.query(ReducedObject)
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
            )
            .order_by(ReducedObject.stream_order)
        )
        if offset:
            q = q.offset(offset)
        if limit is not None:
            q = q.limit(limit)
        return q.all()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_data_stream_pagination.py -v`
Expected: PASS (1 passed).

- [ ] **Step 5: Wire the endpoint to use it (and remove centroid sort + debug logging)**

In `app_server/main.py`, first hoist the nested `reduced_object_to_dict`
function out of `get_dataset_data_by_slug` to module scope (unchanged body) so
the new short-circuit can call it. Name it `reduced_object_to_dict` at module
level; delete the nested `def reduced_object_to_dict` inside the endpoint.

Then, at the top of `get_dataset_data_by_slug`, after resolving `dataset` and
before the existing `all_reduced_objects = ...` full load, add the stream
short-circuit:

```python
    reducer = dataset_table.get_primary_reducer(session, dataset)

    # Progressive-load fast path: indexed stream_order pagination. No addl
    # datasets are combined during progressive load, so this path is only for
    # the single-dataset streaming case.
    if sort == "stream" and not addl:
        if not reducer:
            return []
        dataset_table.ensure_stream_order(session, dataset, reducer)
        rows = dataset_table.get_stream_page(
            session, dataset, reducer, limit=limit, offset=offset or 0
        )
        return [reduced_object_to_dict(obj) for obj in rows]
```

Delete these now-dead blocks from the same function:
- the `if all_reduced_objects and len(all_reduced_objects) > 0:` debug-logging
  block (the "First ReducedObject ..." logger lines);
- the `if sort == "centroid" and all_reduced_objects:` Python centroid sort
  block;
- the trailing `if result and len(result) > 0:` sample debug-logging block
  before `return result`.

Leave the `addl` combine path and the default (no-sort) full-load path intact;
they now share the module-scope `reduced_object_to_dict`.

- [ ] **Step 6: Point the client hook at sort=stream**

In `client/src/hooks/useProgressiveLoading.ts`, change the request params
(line ~43):

```typescript
                const chunk = await api.get<Data[]>(`/dataset/slug/${slug}/data`, {
                    params: { sort: 'stream', limit, offset },
                });
```

- [ ] **Step 7: Update the hook test for the new param**

In `client/src/hooks/__tests__/useProgressiveLoading.test.ts`, add an
assertion inside the existing `'loads all chunks and sets isComplete'` test,
after the `waitFor(...)`:

```typescript
        expect(mockGet).toHaveBeenCalledWith(
            '/dataset/slug/test-slug/data',
            { params: { sort: 'stream', limit: 200, offset: 0 } }
        );
```

- [ ] **Step 8: Run tests**

Run: `pytest tests/test_data_stream_pagination.py -v && cd client && pnpm test src/hooks/__tests__/useProgressiveLoading.test.ts`
Expected: pytest PASS; vitest PASS.

- [ ] **Step 9: Commit**

```bash
git add app_server/main.py shared/database/dataset_table.py client/src/hooks/useProgressiveLoading.ts client/src/hooks/__tests__/useProgressiveLoading.test.ts tests/test_data_stream_pagination.py
git commit -m "feat: indexed sort=stream pagination for progressive load"
```

---

### Task 4: `overview` points in `/data/bounds`

**Files:**
- Modify: `app_server/main.py:961-1021` (`get_dataset_data_bounds`)
- Modify: `client/src/types/DataBounds.ts`
- Test: `tests/test_bounds_overview.py`

**Interfaces:**
- Consumes: `DatasetTable.ensure_stream_order`, `get_stream_page` (Tasks 2–3).
- Produces: `/data/bounds` response gains `overview: [[id, x, y], ...]` — the
  first `min(1000, total)` points by stream_order. Client `DataBounds` type
  gains `overview: [number, number, number][]`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_bounds_overview.py`:

```python
"""build_overview must return the first min(1000, total) [id, x, y] triples in
stream_order, consistent with the streaming pages."""

import types

import pytest


def _seed(session, n):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i), y=float(-i), title=f"t{i}",
                object_id=i + 1, dataset_id=1, reducer_id=1,
            )
        )
    session.commit()


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_overview_is_capped_and_ordered(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=5)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    overview = dt.build_overview(session, ds, rd, limit=1000)
    assert len(overview) == 5
    assert all(len(triple) == 3 for triple in overview)
    # Ordered by stream_order → same order as the first streaming page.
    page = dt.get_stream_page(session, ds, rd, limit=1000, offset=0)
    assert [t[0] for t in overview] == [r.id for r in page]


def test_overview_respects_cap(session):
    from shared.database.dataset_table import DatasetTable

    _seed(session, n=12)
    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    dt = DatasetTable()
    dt.ensure_stream_order(session, ds, rd)

    overview = dt.build_overview(session, ds, rd, limit=5)
    assert len(overview) == 5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_bounds_overview.py -v`
Expected: FAIL with `AttributeError: 'DatasetTable' object has no attribute 'build_overview'`.

- [ ] **Step 3: Add `build_overview` to DatasetTable**

In `shared/database/dataset_table.py`, add to `class DatasetTable`:

```python
    def build_overview(self, db: Session, dataset, reducer, limit=1000):
        """Return the first `limit` points as [id, x, y] triples in
        stream_order. Positions only — feeds the first-paint overview cloud.
        Caller must have run ensure_stream_order first.
        """
        rows = (
            db.query(ReducedObject.id, ReducedObject.x, ReducedObject.y)
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
            )
            .order_by(ReducedObject.stream_order)
            .limit(limit)
            .all()
        )
        return [[r.id, r.x, r.y] for r in rows]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_bounds_overview.py -v`
Expected: PASS (2 passed).

- [ ] **Step 5: Wire `build_overview` into the bounds endpoint**

In `app_server/main.py`, in `get_dataset_data_bounds`, after the `reducer`
null-guard (which returns the zero-bounds dict) and before/around the existing
aggregate query, add the overview. Replace the final `return { ... }` dict so
it includes `overview`:

```python
    dataset_table.ensure_stream_order(session, dataset, reducer)
    overview = dataset_table.build_overview(session, dataset, reducer, limit=1000)

    SIGMA = 3.0
    return {
        "x_min": max(avg_x - SIGMA * std_x, raw_x_min),
        "x_max": min(avg_x + SIGMA * std_x, raw_x_max),
        "y_min": max(avg_y - SIGMA * std_y, raw_y_min),
        "y_max": min(avg_y + SIGMA * std_y, raw_y_max),
        "centroid_x": avg_x,
        "centroid_y": avg_y,
        "total": int(result.total or 0),
        "overview": overview,
    }
```

Also add `"overview": []` to the early zero-bounds return dict in the
`if not reducer:` branch so the shape is consistent.

- [ ] **Step 6: Extend the client DataBounds type**

In `client/src/types/DataBounds.ts`, add the field:

```typescript
export default interface DataBounds {
    x_min: number;
    x_max: number;
    y_min: number;
    y_max: number;
    centroid_x: number;
    centroid_y: number;
    total: number;
    // First ~1000 points as [id, x, y] triples, in stream_order. Drawn as a
    // synthetic overview cloud at first paint; replaced index-for-index as
    // real points stream in. Absent on a stale server → treat as [].
    overview?: [number, number, number][];
}
```

- [ ] **Step 7: Run tests**

Run: `pytest tests/test_bounds_overview.py -v && cd client && pnpm type-check`
Expected: pytest PASS; type-check clean.

- [ ] **Step 8: Commit**

```bash
git add app_server/main.py shared/database/dataset_table.py client/src/types/DataBounds.ts tests/test_bounds_overview.py
git commit -m "feat: return overview point cloud from /data/bounds"
```

---

### Task 5: Render overview cloud + neutralize per-chunk zoom-out

**Files:**
- Create: `client/src/components/Visualization/utils/mergeOverview.ts`
- Test: `client/src/components/Visualization/utils/__tests__/mergeOverview.test.ts`
- Modify: `client/src/components/features/visualization.tsx` (merge + pass `data`)
- Modify: `client/src/components/Visualization/index.tsx:690-723` (zoom effects)

**Interfaces:**
- Consumes: `DataBounds.overview` (Task 4), the store `dataPoints`.
- Produces: `mergeOverview(dataPoints: Data[], overview: Data[]): Data[]` —
  returns `dataPoints` when it already covers the overview, else
  `[...dataPoints, ...overview.slice(dataPoints.length)]`.

- [ ] **Step 1: Write the failing test**

Create `client/src/components/Visualization/utils/__tests__/mergeOverview.test.ts`:

```typescript
import { describe, it, expect } from 'vitest';
import { mergeOverview } from '../mergeOverview';
import Data from '@/types/Data';

const pt = (id: number): Data =>
    ({ id, object_id: id, x: id, y: id } as Data);

describe('mergeOverview', () => {
    it('fills the gap when fewer real points than overview', () => {
        const real = [pt(1), pt(2)];
        const overview = [pt(1), pt(2), pt(3), pt(4)];
        const merged = mergeOverview(real, overview);
        expect(merged.map((p) => p.id)).toEqual([1, 2, 3, 4]);
        // real points come first, unchanged
        expect(merged[0]).toBe(real[0]);
    });

    it('returns real points unchanged once they cover the overview', () => {
        const real = [pt(1), pt(2), pt(3), pt(4), pt(5)];
        const overview = [pt(1), pt(2), pt(3)];
        expect(mergeOverview(real, overview)).toBe(real);
    });

    it('handles empty overview', () => {
        const real = [pt(1)];
        expect(mergeOverview(real, [])).toBe(real);
    });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd client && pnpm test src/components/Visualization/utils/__tests__/mergeOverview.test.ts`
Expected: FAIL — cannot resolve `../mergeOverview`.

- [ ] **Step 3: Implement the helper**

Create `client/src/components/Visualization/utils/mergeOverview.ts`:

```typescript
import Data from '@/types/Data';

/**
 * Merge streamed real points with the synthetic overview cloud.
 *
 * Overview points share the identical stream_order ordering as the streamed
 * pages, so real points replace overview points index-for-index. Returns the
 * real array unchanged once it fully covers the overview (identity return so
 * React memo deps stay stable and no synthetic points leak downstream).
 */
export function mergeOverview(dataPoints: Data[], overview: Data[]): Data[] {
    if (overview.length <= dataPoints.length) return dataPoints;
    return [...dataPoints, ...overview.slice(dataPoints.length)];
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd client && pnpm test src/components/Visualization/utils/__tests__/mergeOverview.test.ts`
Expected: PASS (3 passed).

- [ ] **Step 5: Synthesize overview + merge in features/visualization.tsx**

In `client/src/components/features/visualization.tsx`:

Add the import near the other Visualization util imports:

```typescript
import { mergeOverview } from '@/components/Visualization/utils/mergeOverview';
```

Capture the streaming state from the hook (replace the bare call at line 412):

```typescript
    const { isComplete: streamComplete } = useProgressiveLoading(
        dataset.slug ?? '',
        bounds,
        !!dataset.slug
    );
    const isStreaming = !!dataset.slug && !streamComplete && (bounds?.total ?? 0) > 0;
```

Synthesize overview points into minimal `Data` objects and merge with the
store's `dataPoints` (add near the other `useMemo`s, after `dataPoints` is
destructured from the store):

```typescript
    const overviewData = useMemo<Data[]>(() => {
        const ov = bounds?.overview ?? [];
        return ov.map(([id, x, y]) => ({
            id,
            object_id: id,
            x,
            y,
            group: '',
            title: '',
            date: '',
            dataset_id: dataset.id,
            reducer_id: 0,
            sisters: 0,
        })) as Data[];
    }, [bounds, dataset.id]);

    const renderData = useMemo(
        () => mergeOverview(dataPoints, overviewData),
        [dataPoints, overviewData]
    );
```

Change the `<Visualization ... data={dataPoints}` prop (line ~720) to
`data={renderData}`, and add a new prop `isStreaming={isStreaming}` on the same
element (used by Task 6). Leave every OTHER consumer of `dataPoints` (Settings,
MetadataFilters, ListView, Sidebar, etc.) pointed at the store `dataPoints` —
they must not see synthetic overview points.

- [ ] **Step 6: Accept the `isStreaming` prop in Visualization**

In `client/src/components/Visualization/index.tsx`, add `isStreaming?: boolean`
to the component's props interface (near `initialBounds?: DataBounds | null` at
line ~150) and destructure it with a default in the component signature (near
line ~305): `isStreaming = false,`.

- [ ] **Step 7: Neutralize the per-chunk zoom-out**

In `client/src/components/Visualization/index.tsx`, the two progressive-camera
effects (lines ~690-723) start zoomed into the centroid and animate out per
chunk. With stream_order the first chunk already spans the full extent, so
frame the full bounds once and stop animating per chunk.

Replace the "Initial viewport for progressive loading" effect (lines ~690-706)
so it frames the full bounds immediately instead of zooming into the centroid:

```typescript
    // With stream_order paging, the first chunk already spans the full clipped
    // bounds, so frame the whole map at first paint instead of starting zoomed
    // into the centroid and animating out per chunk.
    useEffect(() => {
        if (!initialBounds) return;
        userHasInteractedRef.current = false;
        setViewState({
            ...initialViewState,
            target: [centerX, centerY, 0],
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [dataset.slug, initialBounds, centerX, centerY]);
```

Delete the entire "Progressive zoom-out" effect that follows (the
`useEffect(() => { if (!initialBounds || data.length === 0 || ...) ... }, [data.length, initialBounds])`
block at lines ~708-723) and its now-unused helper `computeProgressiveView`
(lines ~653-688) plus the `PROGRESSIVE_START_ZOOM` constant if it is no longer
referenced (grep to confirm before deleting). If `LinearInterpolator` becomes
unused after this deletion, remove its import.

- [ ] **Step 8: Verify build + tests**

Run: `cd client && pnpm type-check && pnpm test src/components/Visualization/utils/__tests__/mergeOverview.test.ts`
Expected: type-check clean; vitest PASS.

- [ ] **Step 9: Commit**

```bash
git add client/src/components/Visualization/utils/mergeOverview.ts client/src/components/Visualization/utils/__tests__/mergeOverview.test.ts client/src/components/features/visualization.tsx client/src/components/Visualization/index.tsx
git commit -m "feat: render overview cloud at first paint; frame full bounds on load"
```

---

### Task 6: Throttle per-chunk client recomputes

**Files:**
- Create: `client/src/hooks/useThrottledValue.ts`
- Test: `client/src/hooks/__tests__/useThrottledValue.test.ts`
- Modify: `client/src/components/features/visualization.tsx:647-656` (timeline/cluster init)
- Modify: `client/src/components/Visualization/index.tsx:1632-1645` (contourData)

**Interfaces:**
- Consumes: `isStreaming` (Task 5).
- Produces: `useThrottledValue<T>(value: T, intervalMs: number): T` — returns
  the latest `value` at most once per `intervalMs`; `intervalMs <= 0` passes
  through immediately; always settles on the final value.

- [ ] **Step 1: Write the failing test**

Create `client/src/hooks/__tests__/useThrottledValue.test.ts`:

```typescript
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import { useThrottledValue } from '../useThrottledValue';

describe('useThrottledValue', () => {
    beforeEach(() => vi.useFakeTimers());
    afterEach(() => vi.useRealTimers());

    it('passes through immediately when interval <= 0', () => {
        const { result, rerender } = renderHook(
            ({ v }) => useThrottledValue(v, 0),
            { initialProps: { v: 1 } }
        );
        rerender({ v: 2 });
        expect(result.current).toBe(2);
    });

    it('throttles intermediate updates but settles on the final value', () => {
        const { result, rerender } = renderHook(
            ({ v }) => useThrottledValue(v, 1000),
            { initialProps: { v: 0 } }
        );
        expect(result.current).toBe(0);

        rerender({ v: 1 }); // within window → held
        expect(result.current).toBe(0);
        rerender({ v: 2 }); // still within window → held

        act(() => {
            vi.advanceTimersByTime(1000);
        });
        expect(result.current).toBe(2); // settled on latest
    });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd client && pnpm test src/hooks/__tests__/useThrottledValue.test.ts`
Expected: FAIL — cannot resolve `../useThrottledValue`.

- [ ] **Step 3: Implement the hook**

Create `client/src/hooks/useThrottledValue.ts`:

```typescript
import { useEffect, useRef, useState } from 'react';

/**
 * Return `value` at most once per `intervalMs`. During progressive loading the
 * inputs to expensive derivations (timeline init, cluster list, d3 contours)
 * change on every chunk; throttling coalesces those into ~1 recompute/sec while
 * still settling on the final value once updates stop. `intervalMs <= 0` is a
 * pass-through (used when not streaming).
 */
export function useThrottledValue<T>(value: T, intervalMs: number): T {
    const [throttled, setThrottled] = useState(value);
    const lastRef = useRef(0);
    const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    useEffect(() => {
        if (intervalMs <= 0) {
            setThrottled(value);
            return;
        }
        const now = Date.now();
        const elapsed = now - lastRef.current;
        if (elapsed >= intervalMs) {
            lastRef.current = now;
            setThrottled(value);
        } else {
            if (timerRef.current) clearTimeout(timerRef.current);
            timerRef.current = setTimeout(() => {
                lastRef.current = Date.now();
                setThrottled(value);
            }, intervalMs - elapsed);
        }
        return () => {
            if (timerRef.current) clearTimeout(timerRef.current);
        };
    }, [value, intervalMs]);

    return throttled;
}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd client && pnpm test src/hooks/__tests__/useThrottledValue.test.ts`
Expected: PASS (2 passed).

- [ ] **Step 5: Throttle timeline + cluster init in features/visualization.tsx**

In `client/src/components/features/visualization.tsx`, add the import:

```typescript
import { useThrottledValue } from '@/hooks/useThrottledValue';
```

The effect at lines ~647-656 runs `initializeTimeline(dataPoints)` +
`initializeClusterListFromData(dataPoints)` on every `dataPoints` change. Drive
it from a throttled copy while streaming (immediate once streaming ends because
`isStreaming` flips to false → interval 0 → pass-through):

```typescript
    const throttledDataPoints = useThrottledValue(
        dataPoints,
        isStreaming ? 1000 : 0
    );
    useEffect(() => {
        initializeTimeline(throttledDataPoints);
        initializeClusterListFromData(throttledDataPoints);
    }, [
        initializeTimeline,
        initializeClusterListFromData,
        throttledDataPoints,
    ]);
```

(Replace the existing effect's `dataPoints` references with
`throttledDataPoints`; keep the comment about using store data over
initialDataPoints.)

- [ ] **Step 6: Throttle the contour recompute in Visualization/index.tsx**

In `client/src/components/Visualization/index.tsx`, add the import:

```typescript
import { useThrottledValue } from '@/hooks/useThrottledValue';
```

Feed the contour generation a throttled copy of `formattedData` during
streaming. Just above the `contourData` useMemo (line ~1632):

```typescript
    const throttledFormattedData = useThrottledValue(
        formattedData,
        isStreaming ? 1000 : 0
    );
```

Then change the `contourData` useMemo to read `throttledFormattedData` instead
of `formattedData` (both in the body and the dependency array):

```typescript
    const contourData = useMemo(() => {
        if (throttledFormattedData.length === 0) {
            return;
        } else {
            const { width, height } = getFormattedDataSize(throttledFormattedData);
            return createContourData(
                throttledFormattedData,
                width,
                height,
                padding,
                throttledTimelineRange
            );
        }
    }, [throttledFormattedData, throttledTimelineRange]);
```

- [ ] **Step 7: Verify build + full client test run**

Run: `cd client && pnpm type-check && pnpm test`
Expected: type-check clean; all vitest suites PASS.

- [ ] **Step 8: Commit**

```bash
git add client/src/hooks/useThrottledValue.ts client/src/hooks/__tests__/useThrottledValue.test.ts client/src/components/features/visualization.tsx client/src/components/Visualization/index.tsx
git commit -m "feat: throttle timeline/cluster/contour recomputes during streaming"
```

---

### Task 7: Full verification pass

**Files:** none (verification only).

- [ ] **Step 1: Run the full Python test suite**

Run: `pip install pytest aiohttp requests python-dateutil >/dev/null 2>&1; pytest tests/test_stream_order_helper.py tests/test_data_stream_pagination.py tests/test_bounds_overview.py -v`
Expected: all PASS.

- [ ] **Step 2: Run the full client test suite + type-check**

Run: `cd client && pnpm type-check && pnpm test`
Expected: type-check clean; all suites PASS.

- [ ] **Step 3: Confirm no stale references remain**

Run: `grep -rn "sort=centroid\|sort: 'centroid'\|computeProgressiveView\|PROGRESSIVE_START_ZOOM" client/src app_server`
Expected: no matches (all removed). If `PROGRESSIVE_START_ZOOM` still appears in
a comment only, that is acceptable; a live reference is not.

- [ ] **Step 4: Manual smoke (optional, requires running stack)**

With the stack running (`make run dev` + `make run client-dev`) and after
`make db migrate`, open a medium dataset (e.g. Bible / 30k). Confirm: the map
shows its full shape essentially at first paint (overview cloud), points
in-fill without the camera zooming out from the centre, and no per-chunk jank.

---

## Self-Review Notes

- **Spec item 1 (stream_order + SQL pagination):** Tasks 1–3. Migration,
  helper, `get_stream_page`, endpoint short-circuit, centroid-sort + debug-log
  removal, client hook switch. ✓
- **Spec item 2 (overview in bounds):** Task 4 + Task 5 render merge. Separate
  store field was dropped in favour of a component-level memo + pure
  `mergeOverview` helper — synthetic points never enter the Zustand store,
  satisfying the spec's "separate from dataPoints" constraint more simply. ✓
- **Spec item 3 (throttled recomputes):** Task 6 (timeline, cluster list,
  contours) via `useThrottledValue`. ✓
- **Spec UX consequence (zoom-out superseded):** Task 5 Step 7. ✓
- **Deferred (slim payload, SSR profiling):** not in plan, as intended. ✓
- **Backfill assignment:** refined from SQL `row_number() OVER (ORDER BY
  random())` to a Python shuffle + `bulk_update_mappings` for portability and
  SQLite-testability. Behaviour (random permutation 1..n, idempotent) matches
  the spec. ✓
