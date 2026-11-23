"""Conversation threads as trajectories (ADR-082 addendum).

A mail landscape draws every message as its own point. A conversation is a
sequence of them, and a reply read alone ("Sounds good, see you then") says
little about what the conversation is about. This module gives each
conversation a path:

- **Grouping** (``group_threads``, pure). Messages that carry ``thread_ref``
  (the conversation's root Message-ID, read from the ``References`` /
  ``In-Reply-To`` headers) are grouped by it. Messages mapped before that
  field existed are joined by subject: a message whose subject carries a
  reply / forward prefix joins the message before it with the same base
  subject, when the two are at most ``SUBJECT_GAP_DAYS`` apart. Requiring
  the prefix keeps a newsletter that repeats its subject every week from
  becoming one "conversation".
- **Position** (``context_vectors``, pure). The k-th message of a thread is
  placed by the conversation up to and including it: its own vector blended
  with the thread's vector so far (``THREAD_CONTEXT_WEIGHT``), then put
  through the promoted layout's own model. Nothing is embedded again — the
  blend is over the item vectors the dataset already holds, the same way an
  item's vector is the mean of its chunks' — so an existing landscape gains
  its threads without reprocessing, and a message that arrives later moves
  only its own thread.

Storage needs no table of its own. Two ``projection`` rows per dataset,
state ``variant`` like the concept variants (never promoted, never a
generation, purged and transferred with the dataset):

- ``thread_index``: one point per thread member, ``x`` = the thread's id
  (its lowest item id), ``y`` = the member's step in date order;
- ``thread_context``: one point per member after the first, its position
  under the layout named in ``params["base_projection_id"]``. A layout
  promoted since then makes these stale: serving ignores them (the message
  falls back to its own position, the line still connects it) until the
  next run.

The ``thread_trajectories`` job keeps both current. It is enqueued by the
mail sync whenever the dataset is idle and its stamp (promoted layout +
active items) differs from the one the last run recorded, so a landscape
built by an earlier release gets its threads on the first sync after the
update.
"""

from __future__ import annotations

import datetime
import hashlib
import logging
import time
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Item,
    ItemEmbedding,
    Projection,
    ProjectionPoint,
)
from shared.jobs import enqueue, step

logger = logging.getLogger(__name__)

# Source types whose items form conversations.
THREAD_SOURCE_TYPES = frozenset({"apple_mail"})

INDEX_METHOD = "thread_index"
CONTEXT_METHOD = "thread_context"
VARIANT_STATE = "variant"

# How much of a message's position is its own text; the rest is the thread
# so far. 0.5: a reply sits halfway between what it says and what the
# conversation has been about, and the weight of older messages halves with
# every step, so a thread that changes subject moves with it.
THREAD_CONTEXT_WEIGHT = 0.5
# Subject fallback: the longest silence inside one conversation.
SUBJECT_GAP_DAYS = 45
# Bump to recompute every dataset's threads on its next idle sync.
THREADS_VERSION = 1

_IN_BATCH = 10000
_EPOCH = datetime.datetime(1970, 1, 1)


def threads_enabled(dataset) -> bool:
    """True for a dataset whose source forms conversations, unless its owner
    turned them off (``settings.mail_threads = false``)."""
    if (getattr(dataset, "source_type", None) or "") not in THREAD_SOURCE_TYPES:
        return False
    settings = getattr(dataset, "settings", None) or {}
    return settings.get("mail_threads") is not False


# ─────────────────────────────────────────────────────────────────────
# Pure half
# ─────────────────────────────────────────────────────────────────────

def _when(value) -> datetime.datetime:
    if isinstance(value, datetime.datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    return _EPOCH


def group_threads(
    rows: Iterable[Tuple[int, Optional[dict], Optional[datetime.datetime]]],
    gap_days: int = SUBJECT_GAP_DAYS,
) -> List[List[int]]:
    """Threads of two or more messages, each a list of item ids in date
    order (ties by id), sorted by their lowest id. ``rows`` are
    ``(item_id, metadata, event_date)``."""
    records = []
    for item_id, metadata, when in rows:
        meta = metadata or {}
        subject = str(meta.get("subject") or "").strip()
        base = str(meta.get("thread") or "").strip()
        ref = str(meta.get("thread_ref") or "").strip()
        records.append((int(item_id), _when(when), ref, base.casefold(), bool(base) and subject != base))

    parent: Dict[int, int] = {r[0]: r[0] for r in records}

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if rb < ra:
                ra, rb = rb, ra
            parent[rb] = ra

    # 1. The headers' word: one root Message-ID, one conversation.
    by_ref: Dict[str, int] = {}
    for item_id, _when_, ref, _base, _reply in records:
        if not ref:
            continue
        first = by_ref.setdefault(ref, item_id)
        if first != item_id:
            union(first, item_id)

    # 2. Subject fallback, only where a header cannot settle it (at least
    #    one of the two messages predates ``thread_ref``).
    by_subject: Dict[str, list] = {}
    for record in records:
        if record[3]:
            by_subject.setdefault(record[3], []).append(record)
    gap = datetime.timedelta(days=gap_days)
    for bucket in by_subject.values():
        if len(bucket) < 2:
            continue
        bucket.sort(key=lambda r: (r[1], r[0]))
        for prev, cur in zip(bucket, bucket[1:]):
            if not cur[4]:  # not a reply / forward
                continue
            if prev[2] and cur[2]:  # both carry a header ref: step 1 decided
                continue
            if cur[1] - prev[1] > gap:
                continue
            union(prev[0], cur[0])

    groups: Dict[int, list] = {}
    for item_id, when, _ref, _base, _reply in records:
        groups.setdefault(find(item_id), []).append((when, item_id))
    threads = []
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort()
        threads.append([item_id for _when_, item_id in members])
    threads.sort(key=min)
    return threads


def context_vectors(vectors: Sequence[Sequence[float]], weight: float = THREAD_CONTEXT_WEIGHT):
    """The thread's vector after each message: ``c_0 = v_0`` and
    ``c_k = weight * v_k + (1 - weight) * c_{k-1}``, rescaled to ``v_k``'s
    length so a blend sits on the same shell as the vectors the layout was
    fitted on. Returns an (n, dims) float32 array."""
    import numpy as np

    own = np.asarray(vectors, dtype=np.float32)
    if own.ndim != 2 or own.shape[0] == 0:
        return own.reshape(0, 0)
    out = np.empty_like(own)
    out[0] = own[0]
    for k in range(1, own.shape[0]):
        blend = weight * own[k] + (1.0 - weight) * out[k - 1]
        norm = float(np.linalg.norm(blend))
        target = float(np.linalg.norm(own[k]))
        if norm > 0 and target > 0:
            blend = blend * (target / norm)
        out[k] = blend
    return out


# ─────────────────────────────────────────────────────────────────────
# Stored half
# ─────────────────────────────────────────────────────────────────────

def _batched(ids: Sequence[int]):
    ids = list(ids)
    for i in range(0, len(ids), _IN_BATCH):
        yield ids[i : i + _IN_BATCH]


def _promoted(session: Session, dataset_id: int) -> Optional[Projection]:
    return (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.unit_type == "item",
            Projection.state == "promoted",
        )
        .order_by(Projection.id.desc())
        .first()
    )


def _variant(session: Session, dataset_id: int, method: str) -> Optional[Projection]:
    return (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.method == method,
            Projection.state == VARIANT_STATE,
        )
        .order_by(Projection.id.desc())
        .first()
    )


def _ensure_variant(session: Session, dataset_id: int, space_id: int, method: str) -> Projection:
    row = _variant(session, dataset_id, method)
    if row is None:
        row = Projection(
            dataset_id=dataset_id, space_id=space_id, unit_type="item",
            method=method, generation=0, state=VARIANT_STATE, params={},
        )
        session.add(row)
        session.flush()
    return row


def threads_stamp(session: Session, dataset_id: int, promoted_id: Optional[int] = None) -> Optional[str]:
    """What the threads were last computed from: the promoted layout and the
    active items (count, highest id, highest version). None without a
    promoted layout."""
    if promoted_id is None:
        promoted = _promoted(session, dataset_id)
        if promoted is None:
            return None
        promoted_id = promoted.id
    count, max_id, max_version = (
        session.query(func.count(Item.id), func.max(Item.id), func.max(Item.version))
        .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active")
        .first()
    )
    return f"v{THREADS_VERSION}-p{promoted_id}-{count or 0}-{max_id or 0}-{max_version or 0}"


def thread_assignments(session: Session, dataset, item_ids: Sequence[int]) -> Dict[int, tuple]:
    """``{item_id: (thread_id, step, x, y)}`` for the given items that
    belong to a thread. ``x`` / ``y`` are the thread-context position, or
    None for a thread's first message and wherever the stored positions
    belong to a layout that is no longer the promoted one. Empty (and no
    query) for a dataset without threads."""
    if not item_ids or not threads_enabled(dataset):
        return {}
    variants = (
        session.query(Projection.id, Projection.method, Projection.params)
        .filter(
            Projection.dataset_id == dataset.id,
            Projection.state == VARIANT_STATE,
            Projection.method.in_((INDEX_METHOD, CONTEXT_METHOD)),
        )
        .order_by(Projection.id)
        .all()
    )
    index_id = context_id = None
    context_base = None
    for pid, method, params in variants:
        if method == INDEX_METHOD:
            index_id = pid
        else:
            context_id = pid
            context_base = (params or {}).get("base_projection_id")
    if index_id is None:
        return {}

    members: Dict[int, tuple] = {}
    for batch in _batched(item_ids):
        for unit_id, x, y in session.query(
            ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y
        ).filter(
            ProjectionPoint.projection_id == index_id,
            ProjectionPoint.unit_id.in_(batch),
        ):
            members[unit_id] = (int(x), int(y), None, None)
    if not members or context_id is None:
        return members
    promoted = _promoted(session, dataset.id)
    if promoted is None or context_base != promoted.id:
        return members
    for batch in _batched(list(members)):
        for unit_id, x, y in session.query(
            ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y
        ).filter(
            ProjectionPoint.projection_id == context_id,
            ProjectionPoint.unit_id.in_(batch),
        ):
            thread_id, step_no, _x, _y = members[unit_id]
            members[unit_id] = (thread_id, step_no, float(x), float(y))
    return members


def _transform(projection: Projection, vectors) -> list:
    """Vectors placed with a layout's own persisted model (the stable-layout
    transform ``project_transform`` applies to new items)."""
    from shared.analysis import projection as proj

    vectors = [list(map(float, v)) for v in vectors]
    if projection.method == "pca":
        return proj._pca_transform(projection.model_blob, vectors)
    if projection.method == "umap":
        reducer = proj._load_umap_model(projection.model_ref)
        return proj._apply_alignment(
            projection, [[float(x), float(y)] for x, y in reducer.transform(vectors)]
        )
    raise RuntimeError(f"unknown projection method {projection.method!r}")


def _load_points(session: Session, projection_id: int) -> Dict[int, tuple]:
    return {
        unit_id: (x, y)
        for unit_id, x, y in session.query(
            ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y
        ).filter(ProjectionPoint.projection_id == projection_id)
    }


def _replace_points(session: Session, projection_id: int, points: Dict[int, tuple], stale: Sequence[int]) -> None:
    doomed = list(set(stale) | set(points))
    for batch in _batched(doomed):
        session.query(ProjectionPoint).filter(
            ProjectionPoint.projection_id == projection_id,
            ProjectionPoint.unit_id.in_(batch),
        ).delete(synchronize_session=False)
    if points:
        session.bulk_save_objects(
            [
                ProjectionPoint(projection_id=projection_id, unit_id=uid, x=float(xy[0]), y=float(xy[1]))
                for uid, xy in points.items()
            ]
        )


@step("thread_trajectories")
def thread_trajectories(session: Session, payload: dict) -> dict:
    """Group the dataset's messages into threads and place every message
    after a thread's first by the conversation so far. Incremental: only
    threads whose membership or order changed are placed again, unless the
    promoted layout, a message's content or ``THREADS_VERSION`` changed.

    Never a failed job: a failed job flips its dataset to ``error``, and a
    landscape must not stop being usable because its threads could not be
    drawn. A run that raises records the stamp it ran for with the error,
    so it is tried again when the dataset changes, not on every sync."""
    dataset_id = payload["dataset_id"]
    try:
        return _thread_trajectories(session, payload)
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        logger.warning(f"thread_trajectories[{dataset_id}]: failed ({type(exc).__name__}: {exc})")
        try:
            promoted = _promoted(session, dataset_id)
            if promoted is not None:
                index = _ensure_variant(session, dataset_id, promoted.space_id, INDEX_METHOD)
                index.params = {
                    **(index.params or {}),
                    "stamp": threads_stamp(session, dataset_id, promoted.id),
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                }
                session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()
        return {"failed": f"{type(exc).__name__}: {exc}"[:500]}


def _thread_trajectories(session: Session, payload: dict) -> dict:
    from shared.database.database import Dataset

    dataset_id = payload["dataset_id"]
    dataset = session.get(Dataset, dataset_id)
    if dataset is None or (dataset.status or "") == "deleting":
        return {"skipped": "dataset gone"}
    if not threads_enabled(dataset):
        return {"skipped": "threads are off for this dataset"}
    promoted = _promoted(session, dataset_id)
    if promoted is None:
        return {"skipped": "no promoted projection"}
    stamp = threads_stamp(session, dataset_id, promoted.id)

    rows = []
    last_id = 0
    while True:
        page = (
            session.query(Item.id, Item.item_metadata, Item.event_date)
            .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active", Item.id > last_id)
            .order_by(Item.id)
            .limit(5000)
            .all()
        )
        if not page:
            break
        rows.extend(page)
        last_id = page[-1][0]
    threads = group_threads(rows)

    index = _ensure_variant(session, dataset_id, promoted.space_id, INDEX_METHOD)
    context = _ensure_variant(session, dataset_id, promoted.space_id, CONTEXT_METHOD)
    context_params = dict(context.params or {})
    content_mark = stamp.rsplit("-", 1)[-1]  # highest item version
    everything = (
        bool(payload.get("full"))
        or context_params.get("base_projection_id") != promoted.id
        or context_params.get("version") != THREADS_VERSION
        or context_params.get("content_mark") != content_mark
        or context_params.get("weight") != THREAD_CONTEXT_WEIGHT
    )

    old_index = _load_points(session, index.id)
    old_context = set() if everything else set(_load_points(session, context.id))
    new_index: Dict[int, tuple] = {}
    changed: List[List[int]] = []
    for thread in threads:
        thread_id = min(thread)
        same = not everything
        for step_no, item_id in enumerate(thread):
            new_index[item_id] = (thread_id, step_no)
            if same and (
                old_index.get(item_id) != (float(thread_id), float(step_no))
                or (step_no > 0 and item_id not in old_context)
            ):
                same = False
        if not same:
            changed.append(thread)

    # Vectors of the changed threads only.
    wanted = sorted({item_id for thread in changed for item_id in thread})
    vectors: Dict[int, list] = {}
    for batch in _batched(wanted):
        for item_id, vector in session.query(ItemEmbedding.item_id, ItemEmbedding.vector).filter(
            ItemEmbedding.item_id.in_(batch), ItemEmbedding.space_id == promoted.space_id
        ):
            vectors[item_id] = vector
    # A long transform must not sit inside an open transaction.
    session.commit()

    placed_ids: List[int] = []
    blends = []
    for thread in changed:
        # A message without a vector yet (still embedding) is passed over;
        # the run after it lands places it.
        have = [item_id for item_id in thread if item_id in vectors]
        if len(have) < 2:
            continue
        trail = context_vectors([vectors[item_id] for item_id in have])
        for k in range(1, len(have)):
            placed_ids.append(have[k])
            blends.append(trail[k])
    coords = _transform(promoted, blends) if blends else []

    # Index: rewrite what differs, drop what left its thread.
    index_changes = {
        item_id: value
        for item_id, value in new_index.items()
        if old_index.get(item_id) != (float(value[0]), float(value[1]))
    }
    left = [item_id for item_id in old_index if item_id not in new_index]
    _replace_points(session, index.id, index_changes, left)

    # Context: everything again, or just the changed threads' members.
    if everything:
        session.query(ProjectionPoint).filter(
            ProjectionPoint.projection_id == context.id
        ).delete(synchronize_session=False)
        stale_context: List[int] = []
    else:
        stale_context = left + wanted
    _replace_points(
        session, context.id, dict(zip(placed_ids, coords)), stale_context
    )

    summary = {
        "stamp": stamp,
        "threads": len(threads),
        "members": len(new_index),
    }
    index.params = {**summary, "version": THREADS_VERSION}
    context.params = {
        **summary,
        "version": THREADS_VERSION,
        "base_projection_id": promoted.id,
        "content_mark": content_mark,
        "weight": THREAD_CONTEXT_WEIGHT,
    }
    session.commit()

    if index_changes or left or placed_ids:
        from shared.events import append_event

        append_event(
            session, dataset_id, "points_appended",
            {"projection_id": promoted.id, "placed": len(placed_ids), "removed": 0},
        )
    logger.info(
        f"thread_trajectories[{dataset_id}]: {len(threads)} threads over "
        f"{len(new_index)} messages; {len(changed)} threads placed again "
        f"({len(placed_ids)} positions)"
    )
    return {**summary, "recomputed_threads": len(changed), "placed": len(placed_ids)}


def maybe_enqueue_thread_trajectories(session: Session, dataset, *, idle: bool, refreshed: bool = False):
    """Called by the sync of a thread-forming source. Enqueues the job when
    the dataset is idle and the threads on record were computed from
    something else than what the dataset holds now (or metadata was just
    refreshed, which the stamp cannot see). Returns the Job or None."""
    if not idle or not threads_enabled(dataset):
        return None
    stamp = threads_stamp(session, dataset.id)
    if stamp is None:
        return None
    index = _variant(session, dataset.id, INDEX_METHOD)
    recorded = (index.params or {}).get("stamp") if index is not None else None
    if recorded == stamp and not refreshed:
        return None
    key = {"dataset_id": dataset.id, "stamp": stamp}
    if refreshed:
        key["refresh"] = hashlib.sha256(repr(time.time()).encode()).hexdigest()[:12]
    return enqueue(
        session,
        "thread_trajectories",
        dataset_id=dataset.id,
        payload={"dataset_id": dataset.id},
        key_inputs=key,
        weight_class="cpu",
        # The stamp is the checkpoint: the same stamp after a done job means
        # the recorded one would already match, so a forced run is only ever
        # a repair (a variant row lost, a job that failed after its key).
        force=True,
    )
