"""Projection plane (Phase 3 subset): generational 2D layouts.

Two job steps on the Phase 1 queue:

- ``project_fit``: fit a 2D reducer over the dataset's item embeddings and
  write a new projection generation. Promotion: the first generation for a
  (dataset, unit_type) promotes itself; later generations are ``ready`` and
  wait for explicit promotion (D8 — layouts coexist, nothing is
  overwritten).
- ``project_transform``: place new/changed items into an EXISTING promoted
  projection with the persisted model (the stable-layout increment for live
  sources — positions of existing items never move).

Methods:
- ``pca`` (default this phase): deterministic, dependency-light
  (numpy-only implementation), model persisted inline in ``model_blob`` —
  no object-storage dependency, fully testable. Good enough to light up
  the map for v2 datasets.
- ``umap``: registered but optional — used when umap-learn is installed
  (production images have it); its model pickles to object storage via
  ``model_ref``. Becomes the quality default with the Phase 5 analysis
  work (generational refits + alignment).
"""

import hashlib
import json
import logging
from typing import List, Optional, Sequence

from sqlalchemy import text as sa_text
from sqlalchemy.orm import Session

from shared.database.v2.models import (
    EmbeddingSpace,
    Item,
    ItemEmbedding,
    Projection,
    ProjectionPoint,
)
from shared.events import append_event
from shared.jobs import enqueue, step

from .versions import stamp_layout_params

logger = logging.getLogger(__name__)

DEFAULT_METHOD = "pca"
# The layout the engine fits when nothing pins one: UMAP where umap-learn
# is installed (every Docker image and the desktop app ship it), else
# PCA. ``LATENTLAB_PROJECTION_METHOD`` overrides the auto choice.
QUALITY_METHOD = "umap"
# The legacy reducer (processing_server/utils/reducer.py): cosine metric,
# UMAP's own n_neighbors / min_dist defaults, fixed seed.
UMAP_DEFAULT_PARAMS = {"metric": "cosine", "n_neighbors": 15, "min_dist": 0.1, "random_state": 42}


def umap_available() -> bool:
    """Whether umap-learn can be imported here (a worker's answer, not the
    app server's: workers run the fit)."""
    import importlib.util

    return importlib.util.find_spec("umap") is not None


def _deployment_settings() -> dict:
    """Seam: the admin AI Settings document (``get_system_settings``), or
    ``{}`` when no database is reachable (unit tests, stubbed settings).
    Resolved here, not where it is imported, so a test patches ONE name —
    ``from … import`` at call time reads ``sys.modules``, which another
    test file may have replaced with a stub."""
    try:
        from shared.ai_client.settings import get_system_settings

        return dict(get_system_settings() or {})
    except Exception as exc:  # no DB / stubbed settings
        logger.debug(f"projection method: AI Settings unavailable ({exc})")
        return {}


def resolve_projection_method(dataset_settings=None, *, available=None) -> str:
    """Which 2D method a NEW fit for this dataset uses, by the same tiers as
    every other analysis knob: the dataset's ``projection_method``, then the
    admin AI Settings', then ``LATENTLAB_PROJECTION_METHOD``, then UMAP when
    umap-learn is importable, else PCA. ADR-072 shipped PCA as the
    dependency-light default "this phase" and named UMAP the quality
    default to come; this is that default. ``available`` (tests) stands in
    for the import probe."""
    import os

    settings = dataset_settings or {}
    chosen = settings.get("projection_method")
    if not chosen:
        chosen = _deployment_settings().get("projection_method")
    if not chosen:
        chosen = os.getenv("LATENTLAB_PROJECTION_METHOD") or None
    if chosen:
        chosen = str(chosen).lower()
        if chosen in ("pca", "umap"):
            if chosen == "umap" and not (umap_available() if available is None else available):
                logger.warning("projection method umap requested but umap-learn is not installed; using pca")
                return DEFAULT_METHOD
            return chosen
        logger.warning(f"unknown projection_method {chosen!r}; using the auto choice")
    has_umap = umap_available() if available is None else available
    return QUALITY_METHOD if has_umap else DEFAULT_METHOD

# Advisory-lock class for fit serialization ('v2fi'); pairs with dataset_id.
_FIT_LOCK_CLASS = 0x76326669

# pg8000 binds one parameter per expanded IN element with a hard 65535/stmt
# protocol ceiling — chunk id lists well below it.
_IN_BATCH = 10_000


def _batched(ids: Sequence[int]):
    ids = list(ids)
    for i in range(0, len(ids), _IN_BATCH):
        yield ids[i : i + _IN_BATCH]


# ─────────────────────────────────────────────────────────────────────
# PCA (inline-model method)
# ─────────────────────────────────────────────────────────────────────

def _pca_fit(vectors: List[List[float]]) -> dict:
    import numpy as np

    X = np.asarray(vectors, dtype=float)
    mean = X.mean(axis=0)
    Xc = X - mean
    # SVD is deterministic up to sign; fix signs so refits over identical
    # data reproduce identical layouts.
    _, _, vt = np.linalg.svd(Xc, full_matrices=False)
    components = vt[:2] if vt.shape[0] >= 2 else np.vstack([vt, np.zeros_like(vt)])[:2]
    signs = np.sign(components[np.arange(2), np.abs(components).argmax(axis=1)])
    signs[signs == 0] = 1.0
    components = components * signs[:, None]
    return {"method": "pca", "mean": mean.tolist(), "components": components.tolist()}


def _pca_transform(model_blob: dict, vectors: List[List[float]]) -> List[List[float]]:
    import numpy as np

    X = np.asarray(vectors, dtype=float)
    mean = np.asarray(model_blob["mean"], dtype=float)
    components = np.asarray(model_blob["components"], dtype=float)
    out = (X - mean) @ components.T
    # Aligned refit generations fold their Procrustes rotation into the
    # components and carry the translation here — so incremental
    # transforms keep producing frame-aligned coordinates.
    offset = model_blob.get("offset")
    if offset is not None:
        out = out + np.asarray(offset, dtype=float)
    return out.tolist()


# ─────────────────────────────────────────────────────────────────────
# UMAP (object-storage model method; optional dependency)
# ─────────────────────────────────────────────────────────────────────

def _umap_fit_transform(vectors, params):
    import umap  # lazy: optional in dev/test environments

    params = {**UMAP_DEFAULT_PARAMS, **(params or {})}
    # n_neighbors must be below the point count or UMAP raises.
    n_neighbors = max(2, min(int(params["n_neighbors"]), len(vectors) - 1))
    reducer = umap.UMAP(
        n_components=2,
        metric=params["metric"],
        n_neighbors=n_neighbors,
        min_dist=float(params["min_dist"]),
        random_state=params["random_state"],
    )
    coords = reducer.fit_transform(vectors)
    return reducer, [[float(x), float(y)] for x, y in coords]


def _apply_alignment(projection, coords):
    """A refit's Procrustes alignment (``params["align"]``: 2×2 ``R`` and
    ``t``) applied to freshly transformed coordinates, so points placed
    later land in the promoted generation's frame. PCA folds the
    alignment into its components instead and carries no ``align``."""
    align = (projection.params or {}).get("align")
    if not align:
        return coords
    import numpy as np

    R = np.asarray(align["R"], dtype=float)
    t = np.asarray(align["t"], dtype=float)
    return (np.asarray(coords, dtype=float) @ R + t).tolist()


def _store_umap_model(reducer, dataset_id: int, projection_id: int) -> str:
    from shared.storage.operations import upload_pickle

    key = f"v2/projections/{dataset_id}/{projection_id}/model.pkl"
    if not upload_pickle(reducer, key):
        raise RuntimeError(f"failed to persist umap model to {key}")
    return key


def _load_umap_model(model_ref: str):
    import pickle

    from shared.storage.operations import get_file

    blob = get_file(model_ref)
    if blob is None:
        raise RuntimeError(f"umap model missing from storage: {model_ref}")
    return pickle.loads(blob)


# ─────────────────────────────────────────────────────────────────────
# Queries
# ─────────────────────────────────────────────────────────────────────

def get_promoted_projection(
    session: Session, dataset_id: int, unit_type: str = "item"
) -> Optional[Projection]:
    return (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.unit_type == unit_type,
            Projection.state == "promoted",
        )
        .order_by(Projection.id.desc())
        .first()
    )


def _active_item_vectors(session: Session, dataset_id: int, space_id: int):
    rows = (
        session.query(Item.id, ItemEmbedding.vector)
        .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
        .filter(
            Item.dataset_id == dataset_id,
            Item.lifecycle == "active",
            ItemEmbedding.space_id == space_id,
        )
        .order_by(Item.id)
        .all()
    )
    return [r[0] for r in rows], [r[1] for r in rows]


# ─────────────────────────────────────────────────────────────────────
# Steps
# ─────────────────────────────────────────────────────────────────────

@step("project_fit")
def project_fit(session: Session, payload: dict) -> dict:
    dataset_id = payload["dataset_id"]
    space_id = payload["space_id"]
    unit_type = payload.get("unit_type", "item")
    method = payload.get("method", DEFAULT_METHOD)
    params = payload.get("params") or {}
    generation = payload.get("generation", 1)

    space = session.get(EmbeddingSpace, space_id)
    if space is None:
        raise RuntimeError(f"embedding space {space_id} not found")

    # Serialize fits per dataset (transaction-scoped advisory lock, released
    # on commit/rollback) and make re-execution idempotent: a retry after a
    # commit-then-crash — or a zombie whose lease was reclaimed — must not
    # write a duplicate generation or double-promote (D8's no-double-promote).
    session.execute(
        sa_text("SELECT pg_advisory_xact_lock(:cls, :key)"),
        {"cls": _FIT_LOCK_CLASS, "key": dataset_id % (2**31)},
    )
    already = (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.space_id == space_id,
            Projection.unit_type == unit_type,
            Projection.generation == generation,
            Projection.state.in_(("promoted", "ready")),
        )
        .order_by(Projection.id.desc())
        .first()
    )
    if already is not None:
        return {
            "skipped": "generation already fitted",
            "projection_id": already.id,
            "state": already.state,
        }

    unit_ids, vectors = _active_item_vectors(session, dataset_id, space_id)
    if not vectors:
        return {"skipped": "no item embeddings to project"}

    projection = Projection(
        dataset_id=dataset_id,
        space_id=space_id,
        unit_type=unit_type,
        method=method,
        # fitted_units feeds the stream drift trigger (spec §5.2): the
        # fraction of items placed AFTER this fit is compared against it.
        params=stamp_layout_params({**(params or {}), "fitted_units": len(unit_ids)}),
        generation=generation,
        state="building",
    )
    session.add(projection)
    session.flush()

    if method == "pca":
        model_blob = _pca_fit(vectors)
        coords = _pca_transform(model_blob, vectors)
        projection.model_blob = model_blob
    elif method == "umap":
        reducer, coords = _umap_fit_transform(vectors, params)
        projection.model_ref = _store_umap_model(reducer, dataset_id, projection.id)
    else:
        raise RuntimeError(f"unknown projection method {method!r}")

    session.bulk_save_objects(
        [
            ProjectionPoint(projection_id=projection.id, unit_id=uid, x=xy[0], y=xy[1])
            for uid, xy in zip(unit_ids, coords)
        ]
    )

    # First generation for this (dataset, unit_type) promotes itself so the
    # map lights up; later generations wait for explicit promotion (D8) —
    # unless the payload asks for promote-on-complete (a /reprocess refit),
    # in which case the previous promoted generation steps back to 'ready'
    # (it coexists; nothing is overwritten).
    existing_promoted = get_promoted_projection(session, dataset_id, unit_type)
    if existing_promoted is None or payload.get("promote"):
        if existing_promoted is not None:
            existing_promoted.state = "ready"
        projection.state = "promoted"
        import datetime

        projection.promoted_at = datetime.datetime.now(datetime.timezone.utc)
    else:
        projection.state = "ready"
    session.commit()

    append_event(
        session,
        dataset_id,
        "generation_ready",
        {"projection_id": projection.id, "generation": generation,
         "points": len(unit_ids), "state": projection.state},
    )
    return {
        "projection_id": projection.id,
        "points": len(unit_ids),
        "state": projection.state,
    }


@step("project_transform")
def project_transform(session: Session, payload: dict) -> dict:
    """Place the given items into the promoted projection using its
    persisted model. Retracted units' points are removed here too, keeping
    the promoted layout consistent after deletes.

    ``place_missing=True`` additionally reconciles: every active item that
    has an embedding in the projection's space but no point gets placed.
    Used when a batch collapsed into an already-running fit — the fit's
    point set may predate that batch's embeddings, and the explicit
    item_ids list can't name items from an earlier attempt's still-draining
    jobs. Re-placing an already-placed item with the persisted model is
    numerically a no-op (stable-layout invariant holds)."""
    dataset_id = payload["dataset_id"]
    item_ids: Sequence[int] = list(payload.get("item_ids") or [])
    retracted_ids: Sequence[int] = payload.get("retracted_ids") or []

    projection = get_promoted_projection(session, dataset_id, "item")
    if projection is None:
        return {"skipped": "no promoted projection (fit runs first)"}

    if payload.get("place_missing"):
        known = set(item_ids)
        missing = [
            iid
            for (iid,) in session.query(Item.id)
            .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
            .outerjoin(
                ProjectionPoint,
                (ProjectionPoint.projection_id == projection.id)
                & (ProjectionPoint.unit_id == Item.id),
            )
            .filter(
                Item.dataset_id == dataset_id,
                Item.lifecycle == "active",
                ItemEmbedding.space_id == projection.space_id,
                ProjectionPoint.unit_id.is_(None),
            )
            if iid not in known
        ]
        item_ids = list(item_ids) + missing

    removed = 0
    # All IN clauses below run in _IN_BATCH chunks: pg8000's extended query
    # protocol caps bind parameters at 65535/statement, and a monorepo-scale
    # sync (mass delete, vendored-tree drop) can exceed that in one batch.
    for batch in _batched(retracted_ids):
        removed += (
            session.query(ProjectionPoint)
            .filter(
                ProjectionPoint.projection_id == projection.id,
                ProjectionPoint.unit_id.in_(batch),
            )
            .delete(synchronize_session=False)
        )

    placed = 0
    if item_ids:
        rows = []
        for batch in _batched(item_ids):
            rows += (
                session.query(Item.id, ItemEmbedding.vector)
                .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
                .filter(
                    Item.id.in_(batch),
                    Item.lifecycle == "active",
                    ItemEmbedding.space_id == projection.space_id,
                )
                .order_by(Item.id)
                .all()
            )
        if rows:
            unit_ids = [r[0] for r in rows]
            vectors = [r[1] for r in rows]
            if projection.method == "pca":
                coords = _pca_transform(projection.model_blob, vectors)
            elif projection.method == "umap":
                reducer = _load_umap_model(projection.model_ref)
                coords = _apply_alignment(
                    projection,
                    [[float(x), float(y)] for x, y in reducer.transform(vectors)],
                )
            else:
                raise RuntimeError(
                    f"unknown projection method {projection.method!r}"
                )
            # Idempotent upsert: replace any existing points for these units.
            for batch in _batched(unit_ids):
                session.query(ProjectionPoint).filter(
                    ProjectionPoint.projection_id == projection.id,
                    ProjectionPoint.unit_id.in_(batch),
                ).delete(synchronize_session=False)
            session.bulk_save_objects(
                [
                    ProjectionPoint(
                        projection_id=projection.id, unit_id=uid, x=xy[0], y=xy[1]
                    )
                    for uid, xy in zip(unit_ids, coords)
                ]
            )
            placed = len(unit_ids)
    session.commit()

    if placed or removed:
        append_event(
            session,
            dataset_id,
            "points_appended",
            {"projection_id": projection.id, "placed": placed, "removed": removed},
        )
    return {"projection_id": projection.id, "placed": placed, "removed": removed}


# ─────────────────────────────────────────────────────────────────────
# DAG wiring helper
# ─────────────────────────────────────────────────────────────────────

def enqueue_projection_for_batch(
    session: Session,
    dataset_id: int,
    space_id: int,
    batch_result,
    method: Optional[str] = None,
    params: Optional[dict] = None,
    depends_on: Optional[List[int]] = None,
    dataset_settings: Optional[dict] = None,
):
    """After a batch's embed DAG: fit if no promoted projection exists yet,
    else incremental transform of the touched items (+ retraction cleanup).
    ``method`` None resolves through ``resolve_projection_method`` (the
    dataset's / deployment's choice, else UMAP where installed).
    Returns the enqueued Job."""
    promoted = get_promoted_projection(session, dataset_id, "item")
    if promoted is None:
        if method is None:
            method = resolve_projection_method(dataset_settings)
        fit = enqueue(
            session,
            "project_fit",
            dataset_id=dataset_id,
            payload={
                "dataset_id": dataset_id,
                "space_id": space_id,
                "unit_type": "item",
                "method": method,
                "params": params or {},
                "generation": 1,
            },
            key_inputs={
                "dataset_id": dataset_id, "space_id": space_id,
                "unit_type": "item", "generation": 1,
            },
            params={"method": method, **(params or {})},
            weight_class="cpu",
            depends_on=depends_on,
            force=True,  # a batch that re-lands after failure must re-fit
        )
        if getattr(fit, "_newly_enqueued", False):
            return fit
        # Our batch collapsed into a PRE-EXISTING fit job. If it was still
        # queued, enqueue merged our depends_on so the fit covers this
        # batch too — but if it was (or just became) running, it may have
        # read embeddings before ours landed, and its point set would
        # permanently omit them. Chain a reconciling transform gated on the
        # fit plus this batch's jobs: place_missing sweeps up every embedded
        # item without a point once generation 1 promotes (covers this
        # batch AND any earlier attempt's still-draining items, which no
        # explicit id list here could name).
        return enqueue(
            session,
            "project_transform",
            dataset_id=dataset_id,
            payload={
                "dataset_id": dataset_id,
                "item_ids": batch_result.touched(),
                "retracted_ids": batch_result.retracted,
                "place_missing": True,
            },
            key_inputs={
                "dataset_id": dataset_id,
                "after_fit": fit.id,
                "place_missing": True,
                **_change_key_inputs(batch_result),
            },
            depends_on=[fit.id] + list(depends_on or []),
            force=True,
        )
    return enqueue(
        session,
        "project_transform",
        dataset_id=dataset_id,
        payload={
            "dataset_id": dataset_id,
            "item_ids": batch_result.touched(),
            "retracted_ids": batch_result.retracted,
        },
        key_inputs={
            "dataset_id": dataset_id,
            "projection_id": promoted.id,
            **_change_key_inputs(batch_result),
        },
        depends_on=depends_on,
        force=True,  # placements depend on live positions, not content only
    )


def _change_key_inputs(batch_result) -> dict:
    """Content-key inputs for a transform job. Small batches stay readable
    (literal id lists); large ones collapse to a digest — canonicalizing a
    100k-id JSON string on every enqueue is pure waste when the key is
    hashed anyway."""
    items = sorted(batch_result.touched())
    retracted = sorted(batch_result.retracted)
    if len(items) + len(retracted) <= 200:
        return {"items": items, "retracted": retracted}
    digest = hashlib.sha256(
        json.dumps([items, retracted], separators=(",", ":")).encode()
    ).hexdigest()
    return {"changes_digest": digest, "n": len(items) + len(retracted)}
