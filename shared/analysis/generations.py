"""Generational refits, drift triggers, promotion, retention (Phase 5,
spec §5.2, decisions D8/D23/D25/D26).

- ``project_refit``: builds generation N+1 ALONGSIDE the promoted one
  (never overwriting — D8), **Procrustes-aligns** its 2D frame to the
  promoted generation over their shared units (rotation/reflection +
  translation via SVD; scale preserved), records drift metrics, and lands
  as ``ready`` — promotion is explicit by default (D26); datasets with
  ``settings.auto_promote`` promote on completion. Re-harmonization
  (``topics_rebuild``) is bundled here (D23), chained on the refit.
- ``promote_projection``: flips the promoted pointer (previous generation
  steps back to ``ready``) and applies retention — generations beyond the
  newest ``LATENTLAB_GENERATION_RETENTION`` (default 2) non-promoted, or
  older than ``LATENTLAB_GENERATION_RETENTION_DAYS`` (default 90), retire
  and drop their point sets (rows kept for lineage; D25).
- ``maybe_enqueue_drift_refit``: the stream trigger — when the fraction
  of items placed AFTER the promoted fit exceeds
  ``LATENTLAB_REFIT_DRIFT_FRACTION`` (default 0.5), a refit job enqueues
  (build only; promotion still explicit unless auto_promote).
"""

import datetime
import logging
import os
from typing import Optional

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Item,
    ItemEmbedding,
    Projection,
    ProjectionPoint,
)
from shared.events import append_event
from shared.jobs import enqueue, step

from .versions import stamp_layout_params
from .projection import (
    DEFAULT_METHOD,
    _active_item_vectors,
    _store_umap_model,
    _umap_fit_transform,
    _pca_fit,
    _pca_transform,
    get_promoted_projection,
)

logger = logging.getLogger(__name__)


def _retention_generations() -> int:
    return int(os.getenv("LATENTLAB_GENERATION_RETENTION", "2"))


def _retention_days() -> int:
    return int(os.getenv("LATENTLAB_GENERATION_RETENTION_DAYS", "90"))


def _drift_fraction_threshold() -> float:
    return float(os.getenv("LATENTLAB_REFIT_DRIFT_FRACTION", "0.5"))


def _procrustes_align(shared_new, shared_old):
    """2D orthogonal Procrustes: rotation/reflection + translation mapping
    the new frame onto the old, fitted over shared units. Returns
    (R 2x2, t 2, mean_residual). Scale is preserved (a refit's spread is
    signal; only orientation/position are nuisance)."""
    import numpy as np

    A = np.asarray(shared_new, dtype=float)
    B = np.asarray(shared_old, dtype=float)
    ca, cb = A.mean(axis=0), B.mean(axis=0)
    A0, B0 = A - ca, B - cb
    U, _, Vt = np.linalg.svd(A0.T @ B0)
    R = U @ Vt
    t = cb - ca @ R
    residual = float(np.sqrt(((A @ R + t - B) ** 2).sum(axis=1)).mean())
    return R, t, residual


@step("project_refit")
def project_refit(session: Session, payload: dict) -> dict:
    dataset_id = payload["dataset_id"]
    space_id = payload["space_id"]
    promoted = get_promoted_projection(session, dataset_id, "item")
    method = payload.get("method") or (promoted.method if promoted else None) or DEFAULT_METHOD
    generation = payload.get("generation") or (
        (promoted.generation + 1) if promoted else 1
    )

    # Idempotency: same-generation re-execution short-circuits (advisory
    # locking as in project_fit is unnecessary here — the refit key is
    # generation-specific and this check makes retries no-ops).
    existing = (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.space_id == space_id,
            Projection.unit_type == "item",
            Projection.generation == generation,
            Projection.state.in_(("promoted", "ready")),
        )
        .first()
    )
    if existing is not None:
        return {"skipped": "generation already built", "projection_id": existing.id}

    unit_ids, vectors = _active_item_vectors(session, dataset_id, space_id)
    if not vectors:
        return {"skipped": "no item embeddings to refit"}

    if method not in ("pca", "umap"):
        raise RuntimeError(f"unknown refit method {method!r}")
    model_blob = None
    reducer = None
    if method == "pca":
        model_blob = _pca_fit(vectors)
        coords = _pca_transform(model_blob, vectors)
    else:
        reducer, coords = _umap_fit_transform(vectors, payload.get("params") or {})

    projection = Projection(
        dataset_id=dataset_id,
        space_id=space_id,
        unit_type="item",
        method=method,
        params=stamp_layout_params({"fitted_units": len(unit_ids)}),
        generation=generation,
        state="building",
        model_blob=model_blob,
    )
    session.add(projection)
    session.flush()
    if reducer is not None:
        projection.model_ref = _store_umap_model(reducer, dataset_id, projection.id)

    drift = {"fitted_units": len(unit_ids)}
    if promoted is not None:
        old_points = dict(
            (uid, (x, y))
            for uid, x, y in session.query(
                ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y
            ).filter(ProjectionPoint.projection_id == promoted.id)
        )
        shared = [
            (i, uid) for i, uid in enumerate(unit_ids) if uid in old_points
        ]
        if len(shared) >= 3:
            import numpy as np

            new_xy = [coords[i] for i, _ in shared]
            old_xy = [old_points[uid] for _, uid in shared]
            R, t, residual = _procrustes_align(new_xy, old_xy)
            coords = (np.asarray(coords, dtype=float) @ R + t).tolist()
            # The persisted model must produce ALIGNED coordinates for
            # future transforms: PCA folds R/t into its components/mean;
            # a UMAP model cannot be rewritten, so the transform path
            # applies params["align"] after reducer.transform.
            if method == "pca":
                comps = np.asarray(model_blob["components"], dtype=float)
                model_blob = {
                    "method": "pca",
                    "mean": model_blob["mean"],
                    "components": (R.T @ comps).tolist(),
                    "offset": t.tolist(),
                }
                projection.model_blob = model_blob
            else:
                projection.params = {
                    **(projection.params or {}),
                    "align": {"R": R.tolist(), "t": t.tolist()},
                }
            drift.update(
                shared_units=len(shared),
                mean_displacement=residual,
                new_unit_fraction=round(
                    1 - len(shared) / max(1, len(unit_ids)), 4
                ),
            )
        projection.aligned_to = promoted.id

    session.bulk_save_objects(
        [
            ProjectionPoint(projection_id=projection.id, unit_id=uid, x=xy[0], y=xy[1])
            for uid, xy in zip(unit_ids, coords)
        ]
    )
    projection.drift = drift
    projection.state = "ready"
    session.commit()

    append_event(
        session, dataset_id, "generation_ready",
        {"projection_id": projection.id, "generation": generation,
         "points": len(unit_ids), "state": "ready", "drift": drift},
    )

    # Auto-promote is per-dataset opt-in (D26: off by default).
    if payload.get("auto_promote"):
        promote_projection(session, dataset_id, projection.id)

    return {
        "projection_id": projection.id,
        "generation": generation,
        "points": len(unit_ids),
        "drift": drift,
        "auto_promoted": bool(payload.get("auto_promote")),
    }


def promote_projection(
    session: Session, dataset_id: int, projection_id: int
) -> dict:
    """Flip the promoted pointer to ``projection_id`` (must be a ready/
    promoted generation of this dataset), then apply retention (D25)."""
    target = session.get(Projection, projection_id)
    if (
        target is None
        or target.dataset_id != dataset_id
        or target.state not in ("ready", "promoted")
    ):
        raise ValueError(
            f"projection {projection_id} is not a promotable generation of "
            f"dataset {dataset_id}"
        )
    if target.state == "promoted":
        return {"projection_id": target.id, "already": True}

    now = datetime.datetime.now(datetime.timezone.utc)
    previous = get_promoted_projection(session, dataset_id, target.unit_type)
    if previous is not None:
        previous.state = "ready"
    target.state = "promoted"
    target.promoted_at = now
    session.commit()

    retired = _apply_retention(session, dataset_id, target)
    append_event(
        session, dataset_id, "generation_promoted",
        {"projection_id": target.id, "generation": target.generation,
         "retired": retired},
    )
    return {"projection_id": target.id, "retired": retired}


def _apply_retention(session: Session, dataset_id: int, promoted: Projection) -> list:
    """Retire non-promoted generations beyond the retention window and
    drop their point sets (rows kept for lineage). Configurable (D25):
    keep the newest N ready generations AND anything younger than the
    day window; the promoted generation is never touched."""
    keep_n = _retention_generations()
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
        days=_retention_days()
    )
    ready = (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.unit_type == promoted.unit_type,
            Projection.state == "ready",
        )
        .order_by(Projection.id.desc())
        .all()
    )
    retired = []
    for i, proj in enumerate(ready):
        created = proj.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=datetime.timezone.utc)
        if i < keep_n or (created is not None and created >= cutoff):
            continue
        proj.state = "retired"
        session.query(ProjectionPoint).filter(
            ProjectionPoint.projection_id == proj.id
        ).delete(synchronize_session=False)
        retired.append(proj.id)
    session.commit()
    return retired


def maybe_enqueue_drift_refit(
    session: Session, dataset_id: int, space_id: int, settings: Optional[dict]
) -> Optional[int]:
    """Stream drift trigger (spec §5.2): when the promoted generation was
    fitted over a shrinking fraction of today's items, build (don't
    promote) the next generation. Cheap: compares the fit-time unit count
    (recorded in projection.params) against the current active count."""
    promoted = get_promoted_projection(session, dataset_id, "item")
    if promoted is None:
        return None
    fitted = (promoted.params or {}).get("fitted_units")
    if not fitted:
        return None
    active = (
        session.query(Item)
        .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active")
        .count()
    )
    if active <= fitted:
        return None
    post_fit_fraction = (active - fitted) / active
    if post_fit_fraction < _drift_fraction_threshold():
        return None

    next_gen = promoted.generation + 1
    # The next generation is built once. Without this, a dataset that
    # leaves it unpromoted (promotion is explicit by default) re-ran the
    # full topic rebuild chained below on EVERY sync from then on — the
    # refit itself short-circuits on its generation, the forced rebuild
    # did not: an endless relabelling of the whole map.
    waiting = (
        session.query(Projection.id)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.space_id == space_id,
            Projection.unit_type == "item",
            Projection.generation == next_gen,
            Projection.state.in_(("building", "ready")),
        )
        .first()
    )
    if waiting is not None:
        return None
    auto_promote = bool((settings or {}).get("auto_promote"))
    refit = enqueue(
        session,
        "project_refit",
        dataset_id=dataset_id,
        payload={
            "dataset_id": dataset_id,
            "space_id": space_id,
            "generation": next_gen,
            "auto_promote": auto_promote,
        },
        key_inputs={
            "dataset_id": dataset_id, "space_id": space_id,
            "kind": "refit", "generation": next_gen,
        },
        weight_class="cpu",
        force=True,
    )
    # D23: re-harmonization / topic rebuild bundles with generation
    # refits — EVERY selected producer rebuilds (the same precedence as the
    # batch scheduler, ``resolve_topic_modes``: dataset > AI Settings > env
    # > top-down). It used to read the single ``topic_mode`` key and run one
    # producer, so a dataset with both selected lost one on every refit.
    from shared.ingest.engine import TOPIC_BUILD_KIND, resolve_topic_modes

    for producer in resolve_topic_modes(settings):
        _enqueue_topic_rebuild(
            session, dataset_id, space_id, settings, next_gen, refit.id,
            TOPIC_BUILD_KIND[producer],
        )
    logger.info(
        f"dataset {dataset_id}: drift trigger fired "
        f"({post_fit_fraction:.0%} of items post-fit) — refit gen {next_gen} "
        f"enqueued (auto_promote={auto_promote})"
    )
    return refit.id


def _enqueue_topic_rebuild(session, dataset_id, space_id, settings, next_gen, refit_id, topic_kind):
    """One producer's full rebuild, chained on the refit (D23)."""
    enqueue(
        session,
        topic_kind,
        dataset_id=dataset_id,
        payload={
            "dataset_id": dataset_id,
            "space_id": space_id,
            "settings": settings or {},
        },
        key_inputs={
            "dataset_id": dataset_id, "kind": topic_kind,
            "generation": next_gen,
        },
        depends_on=[refit_id],
        weight_class="cpu",
        force=True,
    )
