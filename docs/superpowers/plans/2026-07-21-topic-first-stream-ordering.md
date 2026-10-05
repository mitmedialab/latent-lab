# Topic-First Stream Ordering Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the uniform-random `stream_order` permutation with a
topic-first one, so every prefix of the progressive-load stream — not just
the first chunk — samples proportionally from every major cluster, letting
contours approximate the dataset's true shape earlier throughout loading.

**Architecture:** A new pure function, `_topic_first_order`, groups reduced
objects by cluster label (`hdbscan_cluster` preferred, else `kmeans_cluster`,
else a single bucket), sorts each group by ascending distance to its own
centroid, then round-robins across a once-shuffled group order. `DatasetTable
.ensure_stream_order` calls this instead of `random.shuffle` but keeps its
exact signature and both existing call sites
(`/data/bounds`, `/data?sort=stream`) untouched. A one-shot data migration
resets `stream_order` to NULL for all existing rows so already-processed
datasets re-backfill with the new algorithm on next open.

**Tech Stack:** FastAPI + SQLAlchemy (Python 3.11), Alembic, pytest.

## Global Constraints

- Python: match existing SQLAlchemy 2.0 style already used in
  `shared/database/dataset_table.py`.
- Current Alembic head is `a7b8c9d0e1f2` (verified via the repo's head-check
  script); the new migration's `down_revision` MUST be `a7b8c9d0e1f2`.
- pytest runs from repo root: `pip install pytest aiohttp requests
  python-dateutil && pytest`. DB tests use an in-memory SQLite engine built
  from `Base.metadata.create_all` (see `tests/test_stream_order_helper.py`).
- Data-only migrations in this repo are tested by re-emitting the migration's
  SQL directly against an in-memory SQLite engine rather than invoking
  Alembic's runtime (see `tests/test_user_role_migration.py`) — follow that
  pattern, not a new one.
- No client-side changes: the client only ever requests `sort=stream`
  opaquely and is unaware of how the permutation is computed.
- Frequent commits: one commit per task.

---

### Task 1: `_topic_first_order` pure function

**Files:**
- Modify: `shared/database/dataset_table.py` (add module-level import +
  private function, above `class DatasetTable`)
- Test: `tests/test_topic_first_order.py`

**Interfaces:**
- Produces: `_topic_first_order(rows: list[tuple]) -> list[int]` where each
  input tuple is `(id, x, y, kmeans_cluster, hdbscan_cluster)`. Returns a
  permutation of the input ids. No DB access — pure function, independently
  testable.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_topic_first_order.py`:

```python
"""Unit tests for shared.database.dataset_table._topic_first_order — the
pure round-robin-by-cluster-centroid permutation used by
DatasetTable.ensure_stream_order. No DB: rows are plain tuples
(id, x, y, kmeans_cluster, hdbscan_cluster).
"""

from shared.database.dataset_table import _topic_first_order


def test_is_complete_permutation_of_input_ids():
    rows = [
        (1, 0.0, 0.0, 0, None),
        (2, 1.0, 1.0, 0, None),
        (3, 10.0, 10.0, 1, None),
        (4, 11.0, 11.0, 1, None),
        (5, 20.0, 20.0, 2, None),
    ]
    order = _topic_first_order(rows)
    assert sorted(order) == [1, 2, 3, 4, 5]
    assert len(order) == 5


def test_first_k_positions_cover_every_cluster_once():
    rows = [
        (1, 0.0, 0.0, 0, None),
        (2, 1.0, 1.0, 0, None),
        (3, 2.0, 2.0, 0, None),
        (4, 10.0, 10.0, 1, None),
        (5, 11.0, 11.0, 1, None),
        (6, 20.0, 20.0, 2, None),
    ]
    order = _topic_first_order(rows)
    id_to_cluster = {1: 0, 2: 0, 3: 0, 4: 1, 5: 1, 6: 2}
    first_three_clusters = {id_to_cluster[i] for i in order[:3]}
    assert first_three_clusters == {0, 1, 2}


def test_nearer_to_centroid_ranks_earlier_within_cluster():
    rows = [
        (1, 0.1, 0.1, 0, None),        # near cluster 0's centroid
        (2, 5.0, 5.0, 0, None),        # far from cluster 0's centroid
        (10, 100.0, 100.0, 1, None),   # second cluster so round-robin applies
    ]
    order = _topic_first_order(rows)
    assert order.index(1) < order.index(2)


def test_noise_label_treated_as_ordinary_cluster():
    rows = [
        (1, 0.0, 0.0, 0, None),
        (2, 1.0, 1.0, 0, None),
        (3, 50.0, 50.0, -1, None),  # HDBSCAN noise
        (4, 51.0, 51.0, -1, None),
    ]
    order = _topic_first_order(rows)
    id_to_cluster = {1: 0, 2: 0, 3: -1, 4: -1}
    assert {id_to_cluster[i] for i in order[:2]} == {0, -1}


def test_no_cluster_info_still_yields_complete_permutation():
    rows = [
        (1, 0.0, 0.0, None, None),
        (2, 1.0, 1.0, None, None),
        (3, 2.0, 2.0, None, None),
    ]
    order = _topic_first_order(rows)
    assert sorted(order) == [1, 2, 3]


def test_no_cluster_info_shuffles_rather_than_sorts_by_centroid(monkeypatch):
    """Regression guard: the 2026-07-06 design doc explicitly rejected
    center-out (nearest-to-centroid) ordering as the wrong shape for
    perceived structure — 'a blob growing from the middle communicates the
    dataset's silhouette last, not first.' When no clustering info exists at
    all, the single implicit bucket must fall back to a random shuffle, not
    silently resurrect that rejected sort-by-centroid-distance behavior."""
    import shared.database.dataset_table as dataset_table_module

    # Stub shuffle to a no-op so bucket contents keep insertion order. If
    # the code instead sorted by distance to the overall centroid, the
    # result for these positions would differ from insertion order.
    monkeypatch.setattr(dataset_table_module.random, "shuffle", lambda seq: None)

    rows = [
        (1, 0.0, 0.0, None, None),
        (2, 10.0, 10.0, None, None),
        (3, 5.0, 5.0, None, None),
    ]
    order = _topic_first_order(rows)
    # Insertion order preserved (shuffle path), NOT centroid-sorted (which
    # would put id 3 — nearest the (5,5) centroid — first: [3, 1, 2]).
    assert order == [1, 2, 3]


def test_hdbscan_takes_priority_over_kmeans_when_both_populated():
    # Same kmeans_cluster for every row (would merge them into one bucket if
    # used), but distinct hdbscan_cluster values that should drive grouping.
    rows = [
        (1, 0.0, 0.0, 0, 0),
        (2, 1.0, 1.0, 0, 0),
        (3, 50.0, 50.0, 0, 1),
        (4, 51.0, 51.0, 0, 1),
    ]
    order = _topic_first_order(rows)
    id_to_hdbscan = {1: 0, 2: 0, 3: 1, 4: 1}
    assert {id_to_hdbscan[i] for i in order[:2]} == {0, 1}


def test_empty_input_returns_empty_list():
    assert _topic_first_order([]) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_topic_first_order.py -v`
Expected: FAIL with `ImportError: cannot import name '_topic_first_order'`.

- [ ] **Step 3: Implement `_topic_first_order`**

In `shared/database/dataset_table.py`, add `from collections import deque`
to the imports (alongside the existing `import random` at the top), then add
this module-level function between the imports and `class DatasetTable`:

```python
def _topic_first_order(rows):
    """Return a topic-first permutation of reduced-object ids.

    ``rows`` is a list of ``(id, x, y, kmeans_cluster, hdbscan_cluster)``
    tuples (or SQLAlchemy Row objects — both support index access). Groups
    rows into buckets by cluster label, preferring ``hdbscan_cluster`` when
    any row has it populated, else ``kmeans_cluster``, else a single
    implicit bucket. ``-1`` (HDBSCAN noise) is just another bucket key.

    Within a real cluster bucket, members are sorted by ascending distance
    to that bucket's own centroid (mean of its members' x/y) — nearest
    first. When there is no clustering info at all (single implicit
    bucket), members are shuffled instead: sorting the *whole dataset* by
    distance to one global centroid would resurrect the center-out
    ordering this project already rejected (see the 2026-07-06 design
    doc) for showing the dataset's silhouette last instead of first.

    Buckets are then round-robined in a once-shuffled order — each round
    takes the next (nearest-unclaimed, or random for the no-cluster case)
    member from every bucket still non-empty — so every prefix of the
    returned list samples proportionally from every cluster. A bucket
    that empties out simply drops from the rotation; no explicit
    size-weighting is needed.
    """
    if not rows:
        return []

    use_hdbscan = any(r[4] is not None for r in rows)
    use_kmeans = not use_hdbscan and any(r[3] is not None for r in rows)
    has_clusters = use_hdbscan or use_kmeans

    buckets = {}
    for row in rows:
        if use_hdbscan:
            key = row[4]
        elif use_kmeans:
            key = row[3]
        else:
            key = None
        buckets.setdefault(key, []).append(row)

    queues = []
    for members in buckets.values():
        if has_clusters:
            cx = sum(r[1] for r in members) / len(members)
            cy = sum(r[2] for r in members) / len(members)
            members.sort(key=lambda r: (r[1] - cx) ** 2 + (r[2] - cy) ** 2)
        else:
            random.shuffle(members)
        queues.append(deque(r[0] for r in members))

    random.shuffle(queues)

    result = []
    active = [q for q in queues if q]
    while active:
        next_active = []
        for q in active:
            result.append(q.popleft())
            if q:
                next_active.append(q)
        active = next_active
    return result
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_topic_first_order.py -v`
Expected: PASS (8 passed).

- [ ] **Step 5: Commit**

```bash
git add shared/database/dataset_table.py tests/test_topic_first_order.py
git commit -m "feat: add _topic_first_order round-robin-by-centroid permutation"
```

---

### Task 2: Wire `_topic_first_order` into `ensure_stream_order`

**Files:**
- Modify: `shared/database/dataset_table.py:78-116` (`ensure_stream_order`
  method body)
- Modify: `tests/test_stream_order_helper.py` (add one integration test)

**Interfaces:**
- Consumes: `_topic_first_order` (Task 1).
- Produces: `DatasetTable.ensure_stream_order(self, db, dataset, reducer) ->
  None` — same signature and call sites as before; internals now assign a
  topic-first permutation instead of a uniform-random one.

- [ ] **Step 1: Write the failing integration test**

In `tests/test_stream_order_helper.py`, add this test (it exercises the
wiring end-to-end; `_topic_first_order`'s internals are already covered by
Task 1's unit tests, so this only checks that `ensure_stream_order` actually
uses it):

```python
def test_ensure_stream_order_covers_every_cluster_early():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base, ReducedObject
    from shared.database.dataset_table import DatasetTable

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()

    # 3 clusters, 3 members each, well separated in space.
    for cluster, (bx, by) in enumerate([(0, 0), (100, 100), (-100, 100)]):
        for j in range(3):
            session.add(
                ReducedObject(
                    x=bx + j * 0.1,
                    y=by + j * 0.1,
                    title=f"c{cluster}-{j}",
                    object_id=cluster * 10 + j + 1,
                    dataset_id=1,
                    reducer_id=1,
                    kmeans_cluster=cluster,
                )
            )
    session.commit()

    ds = types.SimpleNamespace(id=1)
    rd = types.SimpleNamespace(id=1)
    DatasetTable().ensure_stream_order(session, ds, rd)

    first_three = (
        session.query(ReducedObject.kmeans_cluster)
        .filter(ReducedObject.dataset_id == 1, ReducedObject.reducer_id == 1)
        .order_by(ReducedObject.stream_order)
        .limit(3)
        .all()
    )
    assert {r[0] for r in first_three} == {0, 1, 2}
```

This test needs `types` imported — that import already exists at the top of
`tests/test_stream_order_helper.py`.

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_stream_order_helper.py::test_ensure_stream_order_covers_every_cluster_early -v`
Expected: FAIL (or an inconsistent pass/fail across reruns) — under the
current uniform-random shuffle, nothing guarantees the first 3 positions
hit all 3 clusters. Rerun it 3-4 times to see it fail at least once before
moving on; the implementation change in Step 3 makes the property
deterministic instead of chance-dependent.

- [ ] **Step 3: Rewrite `ensure_stream_order`**

In `shared/database/dataset_table.py`, replace the current body of
`ensure_stream_order` (lines 78-116) with:

```python
    def ensure_stream_order(self, db: Session, dataset, reducer) -> None:
        """Backfill reduced_object.stream_order for (dataset, reducer).

        Assigns a topic-first permutation (see _topic_first_order) to rows
        whose stream_order is NULL: points are grouped by cluster label,
        each group ordered nearest-to-its-own-centroid-first, then
        round-robined so every prefix of the stream samples proportionally
        from every major cluster. Idempotent: no-ops once every row is
        numbered. Called lazily from the read endpoints so existing
        datasets need no reprocessing.
        """
        rows = (
            db.query(
                ReducedObject.id,
                ReducedObject.x,
                ReducedObject.y,
                ReducedObject.kmeans_cluster,
                ReducedObject.hdbscan_cluster,
            )
            .filter(
                ReducedObject.dataset_id == dataset.id,
                ReducedObject.reducer_id == reducer.id,
                ReducedObject.stream_order.is_(None),
            )
            .all()
        )
        if not rows:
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
        ordered_ids = _topic_first_order(rows)
        mappings = [
            {"id": rid, "stream_order": existing_max + i + 1}
            for i, rid in enumerate(ordered_ids)
        ]
        db.bulk_update_mappings(ReducedObject, mappings)
        db.commit()
```

- [ ] **Step 4: Run the full stream-order test file**

Run: `pytest tests/test_stream_order_helper.py -v`
Expected: PASS (3 passed — the 2 pre-existing tests plus the new one).

- [ ] **Step 5: Run Task 1's tests too, to confirm nothing regressed**

Run: `pytest tests/test_topic_first_order.py tests/test_stream_order_helper.py tests/test_data_stream_pagination.py tests/test_bounds_overview.py -v`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add shared/database/dataset_table.py tests/test_stream_order_helper.py
git commit -m "feat: order stream_order backfill by topic/cluster centroids"
```

---

### Task 3: Reset existing datasets via data migration

**Files:**
- Create: `sql/migrations/versions/c9d0e1f2a3b4_reset_stream_order_for_topic_first_ordering.py`
- Test: `tests/test_stream_order_reset_migration.py`

**Interfaces:**
- Produces: an Alembic migration, revision `c9d0e1f2a3b4`, down_revision
  `a7b8c9d0e1f2` (current head), that resets `reduced_object.stream_order`
  to NULL for every row. No schema change.

- [ ] **Step 1: Write the failing test**

Create `tests/test_stream_order_reset_migration.py`:

```python
"""Data-migration test for
c9d0e1f2a3b4_reset_stream_order_for_topic_first_ordering.

Follows the pattern in tests/test_user_role_migration.py for data-only
migrations: re-emit the migration's upgrade SQL directly against an
in-memory SQLite engine, rather than invoking Alembic's runtime. No DDL
differs pre/post this migration, so we build the schema from the real ORM
metadata instead of hand-constructing a table.
"""

import pytest


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_with_stream_order(session, n):
    from shared.database.database import ReducedObject

    for i in range(n):
        session.add(
            ReducedObject(
                x=float(i),
                y=float(-i),
                title=f"t{i}",
                object_id=i + 1,
                dataset_id=1,
                reducer_id=1,
                stream_order=i + 1,
            )
        )
    session.commit()


def _apply_upgrade(session):
    """Re-emit the migration's upgrade SQL directly."""
    from sqlalchemy import text

    session.execute(text("UPDATE reduced_object SET stream_order = NULL"))
    session.commit()


def test_resets_all_stream_orders_to_null(session):
    from shared.database.database import ReducedObject

    _seed_with_stream_order(session, n=5)
    _apply_upgrade(session)

    rows = session.query(ReducedObject.stream_order).all()
    assert all(r[0] is None for r in rows)


def test_is_safe_to_run_twice(session):
    from shared.database.database import ReducedObject

    _seed_with_stream_order(session, n=3)
    _apply_upgrade(session)
    _apply_upgrade(session)  # second run must not error

    rows = session.query(ReducedObject.stream_order).all()
    assert all(r[0] is None for r in rows)
```

- [ ] **Step 2: Run the test**

This migration is a pure data reset with no schema change, so there is no
"fails before, passes after" cycle the way there is for new code — the test
exercises a literal SQL string (`UPDATE reduced_object SET stream_order =
NULL`) directly, matching the `tests/test_user_role_migration.py` precedent.
Run it now to confirm the fixture and SQL are correct before copying that
same statement into the migration file in Step 3:

Run: `pytest tests/test_stream_order_reset_migration.py -v`
Expected: PASS (2 passed).

- [ ] **Step 3: Write the migration**

Create `sql/migrations/versions/c9d0e1f2a3b4_reset_stream_order_for_topic_first_ordering.py`:

```python
"""reset_stream_order_for_topic_first_ordering

One-shot data migration (no schema change) for the topic-first stream
ordering change (see docs/superpowers/specs/2026-07-21-topic-first-stream-
ordering-design.md). Existing datasets already have a complete uniform-
random ``stream_order`` permutation assigned by the lazy backfill helper
``DatasetTable.ensure_stream_order``, which no-ops once every row is
non-null — so without this reset they would never pick up the new
topic-first algorithm.

Resets every ``reduced_object.stream_order`` to NULL. The next time each
dataset is opened, the unchanged lazy-backfill call path
(``/data/bounds``, ``/data?sort=stream``) sees every row NULL again and
re-runs ``ensure_stream_order`` — now with the topic-first permutation.

Single unconditional UPDATE in one transaction: no partial-NULL window a
concurrent request could observe mid-migration.

``downgrade()`` is a no-op: there is no meaningful way to restore an erased
permutation, and NULL is the column's normal pre-backfill state anyway.

Revision ID: c9d0e1f2a3b4
Revises: a7b8c9d0e1f2
Create Date: 2026-07-21 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op


revision: str = "c9d0e1f2a3b4"
down_revision: Union[str, None] = "a7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE reduced_object SET stream_order = NULL")


def downgrade() -> None:
    # No-op: there is no prior permutation to restore, and NULL is the
    # column's normal pre-backfill state anyway.
    pass
```

- [ ] **Step 4: Verify the migration chain resolves to a single head**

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

Expected: `HEADS: ['c9d0e1f2a3b4']` (exactly one head).

- [ ] **Step 5: Run the migration test**

Run: `pytest tests/test_stream_order_reset_migration.py -v`
Expected: PASS (2 passed).

- [ ] **Step 6: Commit**

```bash
git add sql/migrations/versions/c9d0e1f2a3b4_reset_stream_order_for_topic_first_ordering.py tests/test_stream_order_reset_migration.py
git commit -m "feat: reset stream_order to re-backfill with topic-first ordering"
```

---

### Task 4: Full verification pass

**Files:** none (verification only).

- [ ] **Step 1: Run every test touched or added by this plan**

Run: `pip install pytest aiohttp requests python-dateutil >/dev/null 2>&1; pytest tests/test_topic_first_order.py tests/test_stream_order_helper.py tests/test_stream_order_reset_migration.py tests/test_data_stream_pagination.py tests/test_bounds_overview.py -v`
Expected: all PASS.

- [ ] **Step 2: Run the full Python test suite**

Run: `pytest`
Expected: all PASS (no regressions elsewhere).

- [ ] **Step 3: Confirm the migration chain still has a single head**

Run the head-check script from Task 3 Step 4 again.
Expected: `HEADS: ['c9d0e1f2a3b4']`.

- [ ] **Step 4: Manual smoke (optional, requires running stack)**

With the stack running (`make run dev` + `make run client-dev`) and after
`make db migrate`, open a medium clustered dataset (e.g. Bible / 30k, HDBSCAN
or k-means). Confirm: the map's contour shape looks multi-modal (reflecting
real cluster structure) noticeably earlier in the load than before, and the
final loaded state is visually unchanged from today's.

---

## Self-Review Notes

- **Spec section 1 (topic-first permutation):** Tasks 1–2. Pure
  `_topic_first_order` function fully unit-tested in isolation (including
  the noise-as-ordinary-bucket case, the hdbscan-priority case, and the
  regression guard against resurrecting center-out ordering when no cluster
  info exists), then wired into `ensure_stream_order` with an integration
  test confirming the wiring. Same call sites, same signature — no changes
  needed to `/data/bounds`, `/data?sort=stream`, or any client file. ✓
- **Spec section 2 (existing-dataset migration):** Task 3. Single
  unconditional `UPDATE`, chained off the verified current head
  `a7b8c9d0e1f2`, no-op downgrade, tested via the repo's established
  data-migration test pattern. ✓
- **Spec testing section:** covered across Tasks 1–3; Task 4 adds the
  full-suite regression check the spec asked for. ✓
- **No placeholders, no TBDs.** ✓
- **Type/signature consistency check:** `_topic_first_order(rows) -> list[int]`
  is defined once in Task 1 and consumed with that exact name and shape in
  Task 2 — no drift. ✓
