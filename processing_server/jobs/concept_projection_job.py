"""Concept projection orchestrator.

Computes a bundle of amplified UMAP projections for a single concept:

  1. VALIDATING        — model match + dataset readiness
  2. DERIVING_DIRECTION — embed description, find top-K real items, mean → unit vector
  3. AMPLIFYING_EMBEDDINGS — E_k = E + k·(E·d̂)·d̂ for each k in concept_k_values
  4. FITTING_ALIGNED_UMAP — umap.AlignedUMAP across all k slices (identity relations)
  5. PROCRUSTES_ALIGNING — rigid+scale align k=0 slice to base reducer's frame
  6. PERSISTING_REDUCERS — pickle each slice's UMAP, create reducer + reduced_object rows
  7. CLUSTERING_VARIANTS — HDBSCAN per slice (on Procrustes-aligned 2D coords)
  8. LABELING_CLUSTERS — top-down LLM label per cluster per slice (scoped via reducer_id)
  9. FINALIZING — concept_projection.status = "ready"

The orchestrator is idempotent at the entry point: a concept already in
"ready" status returns early; a concept stuck in "processing" with no
variants is reset to pending and re-driven.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import traceback
from typing import Awaitable, Callable, Iterable, List, Optional, Tuple

import numpy as np
import umap
from sqlalchemy import text

from shared.ai_client import (
    get_embedding_response,
    get_embedding_model,
    get_chat_model,
)
from shared.database import (
    ConceptProjection,
    ConceptProjectionTable,
    ConceptProjectionVariant,
    ConceptProjectionVariantTable,
    DatasetTable,
    Reducer,
    ReducedObject,
    SessionLocal,
    get_database,
)
from shared.utils.logging import get_logger
from shared.storage.operations import upload_pickle

from utils.clustering import run_hdbscan_subclustering
from utils.concepts import (
    ConceptModelMismatchError,
    amplify_embeddings,
    apply_procrustes,
    check_model_match,
    derive_direction,
    procrustes_align,
    serialize_procrustes,
)
from utils.database import (
    get_objects_as_dataframe,
    get_reduced_object_points,
    get_primary_reducer_id,
    save_cluster_labels,
)
from utils.topics_topdown import extract_topics_topdown


logger = get_logger()


# Spec §"Processing Flow" — keep names stable; client filters on these.
CONCEPT_JOB_STEPS = [
    "VALIDATING",
    "DERIVING_DIRECTION",
    "AMPLIFYING_EMBEDDINGS",
    "FITTING_ALIGNED_UMAP",
    "PROCRUSTES_ALIGNING",
    "PERSISTING_REDUCERS",
    "CLUSTERING_VARIANTS",
    "LABELING_CLUSTERS",
    "FINALIZING",
]


ProgressCallback = Optional[Callable[[dict], Awaitable[None]]]


# ──────────────────────────────────────────────────────────────────────────
#  Progress emission
# ──────────────────────────────────────────────────────────────────────────


async def _emit_progress(
    notify: ProgressCallback,
    concept_id: int,
    step: str,
    status: str,
    extra: Optional[dict] = None,
) -> None:
    if notify is None:
        return
    payload = {
        "type": "concept_progress",
        "concept_id": concept_id,
        "step": step,
        "step_index": CONCEPT_JOB_STEPS.index(step) if step in CONCEPT_JOB_STEPS else -1,
        "total_steps": len(CONCEPT_JOB_STEPS),
        "status": status,
    }
    if extra:
        payload.update(extra)
    try:
        await notify(json.dumps(payload))
    except Exception as e:
        logger.warning(f"concept_progress notify failed: {e}")


# ──────────────────────────────────────────────────────────────────────────
#  Helpers
# ──────────────────────────────────────────────────────────────────────────


def _set_status(concept_id: int, status: str, error_message: Optional[str] = None) -> None:
    """Atomic status update on the concept_projection row."""
    table = ConceptProjectionTable()
    with next(get_database()) as session:
        concept = session.query(ConceptProjection).filter(
            ConceptProjection.id == concept_id
        ).first()
        if not concept:
            return
        table.set_status(session, concept, status, error_message=error_message)
        session.commit()


def _load_concept(concept_id: int) -> Optional[dict]:
    """Snapshot the concept row's mutable fields into a plain dict so we
    don't keep a session open across long compute steps."""
    with next(get_database()) as session:
        c = session.query(ConceptProjection).filter(
            ConceptProjection.id == concept_id
        ).first()
        if not c:
            return None
        return {
            "id": c.id,
            "dataset_id": c.dataset_id,
            "name": c.name,
            "description": c.description,
            "embedding_model": c.embedding_model,
            "exemplar_spec": dict(c.exemplar_spec or {}),
            "status": c.status,
        }


def _load_dataset_settings(dataset_id: int) -> dict:
    with next(get_database()) as session:
        ds = DatasetTable().get_record_by_id(session, dataset_id)
        return dict((ds.settings or {}) if ds else {})


def _load_dataset_embeddings(dataset_id: int) -> Tuple[List[int], np.ndarray]:
    """Pull (object_id, embedding) for every object in the dataset, in a
    deterministic order. Returns (object_ids, E) where E.shape == (N, D)."""
    df = get_objects_as_dataframe(dataset_id)
    if df.empty:
        return [], np.zeros((0, 0))

    df = df.dropna(subset=["embedding"])
    df["embedding"] = df["embedding"].apply(
        lambda x: json.loads(x) if isinstance(x, str) else x
    )
    df = df[df["embedding"].apply(
        lambda x: isinstance(x, list) and len(x) > 0 and all(isinstance(v, (int, float)) for v in x)
    )]
    if df.empty:
        return [], np.zeros((0, 0))

    df = df.sort_index()
    object_ids = [int(i) for i in df.index]
    E = np.asarray(df["embedding"].to_list(), dtype=float)
    return object_ids, E


# ── v2-engine lane (ADR-078 phase N) ──────────────────────────────────
# A v2 dataset keeps its vectors in item_embedding, its layout in the
# promoted projection, and cannot hold reduced_object rows (object_id is a
# foreign key into the legacy object table). shared.analysis.concepts_v2
# supplies the same facts in the same shapes, keyed by WIRE ids.


def _is_v2(settings: dict) -> bool:
    return (settings or {}).get("engine") == "v2"


def _load_dataset_embeddings_v2(dataset_id: int) -> Tuple[List[int], np.ndarray]:
    from shared.analysis import concepts_v2

    with next(get_database()) as session:
        return concepts_v2.load_item_vectors(session, dataset_id)


def _embed_description_v2(dataset_id: int, description: str) -> Tuple[str, list]:
    """(model name, vector) — the description embedded in the dataset's
    FROZEN space, never with the deployment's current embedding setting."""
    from shared.analysis import concepts_v2

    with next(get_database()) as session:
        space = concepts_v2.primary_space(session, dataset_id)
        if space is None or not space.dims:
            raise RuntimeError(f"dataset {dataset_id} has no frozen embedding space yet")
        return space.model, concepts_v2.embed_in_space(space, [description])[0]


def _base_points_v2(dataset_id: int) -> dict:
    from shared.analysis import concepts_v2

    with next(get_database()) as session:
        return concepts_v2.promoted_points(session, dataset_id)


def _save_variant_projection_v2(
    dataset_id: int, concept_id: int, k: float, reducer_id: int,
    wire_ids: List[int], coords_2d: np.ndarray,
) -> int:
    from shared.analysis import concepts_v2

    with next(get_database()) as session:
        pid = concepts_v2.persist_variant_projection(
            session, dataset_id, concept_id, k, reducer_id, wire_ids, coords_2d,
        )
        session.commit()
        return pid


def _v2_sample_fn(object_ids: List[int], E: np.ndarray):
    """The top-down labeller's sampler for v2: nearest members by cosine
    from the vectors already in memory, texts from the v2 chunk tables."""
    from shared.analysis import concepts_v2

    vectors_by_id = {oid: E[i] for i, oid in enumerate(object_ids)}

    def sample(member_ids, centroid_embedding, n):
        nearest = concepts_v2.nearest_members(member_ids, centroid_embedding, vectors_by_id, n)
        with next(get_database()) as session:
            return concepts_v2.item_samples(session, nearest)

    return sample


def _build_aligned_umap_relations(n_points: int, n_slices: int) -> List[dict]:
    """AlignedUMAP relations: identity mapping between consecutive slices.

    Returns a list of len (n_slices - 1), each a {target_idx: source_idx} dict
    (point i in slice m ↔ point i in slice m+1)."""
    rel = {i: i for i in range(n_points)}
    return [rel] * (n_slices - 1)


def _persist_variant_reducer(dataset_id: int, concept_id: int, k: float) -> int:
    """Create a Reducer row tagged as a concept-projection variant and link
    it to the dataset via reducer_association_table. Returns reducer_id."""
    with next(get_database()) as session:
        ds = DatasetTable().get_record_by_id(session, dataset_id)
        reducer = Reducer(
            datasets=[ds],
            projection_variant_metadata={
                "concept_projection_id": int(concept_id),
                "k": float(k),
            },
        )
        session.add(reducer)
        session.commit()
        return int(reducer.id)


def _save_variant_reduced_objects(
    dataset_id: int,
    reducer_id: int,
    object_ids: List[int],
    coords_2d: np.ndarray,
) -> None:
    """Write one ReducedObject row per (reducer, object). Variant rows mirror
    the minimum fields needed for the visualization layer; cluster columns are
    intentionally left null and looked up via cluster_label rows scoped to
    this reducer (so toggling variants doesn't pollute the primary data)."""
    from shared.database import Object

    with next(get_database()) as session:
        # Title is required (NOT NULL). Pull from Object so we don't have to
        # plumb it through the upstream pipeline.
        objs = (
            session.query(Object.id, Object.title, Object.group, Object.date)
            .filter(Object.dataset_id == dataset_id)
            .filter(Object.id.in_(object_ids))
            .all()
        )
        info = {oid: (title, grp, date) for (oid, title, grp, date) in objs}

        rows = []
        for i, oid in enumerate(object_ids):
            title, grp, date = info.get(oid, ("", None, None))
            rows.append(
                ReducedObject(
                    x=float(coords_2d[i, 0]),
                    y=float(coords_2d[i, 1]),
                    title=title or "",
                    group=grp,
                    date=date,
                    reducer_id=reducer_id,
                    object_id=oid,
                    dataset_id=dataset_id,
                    cluster_topic=None,
                    kmeans_cluster=None,
                    hdbscan_cluster=None,
                    sisters=None,
                    sister_points=[],
                    centroid_point=None,
                )
            )

        session.add_all(rows)
        session.commit()


# ──────────────────────────────────────────────────────────────────────────
#  Per-variant clustering + labeling
# ──────────────────────────────────────────────────────────────────────────


async def _cluster_and_label_variant(
    dataset_id: int,
    reducer_id: int,
    object_ids: List[int],
    coords_2d: np.ndarray,
    embeddings_hd: np.ndarray,
    settings: dict,
    item_type: Optional[str],
    sample_fn=None,
    writeback: bool = True,
) -> int:
    """Run HDBSCAN on the variant's 2D coords, top-down LLM-label the clusters,
    persist labels scoped to this reducer, AND write per-object cluster
    assignments back onto the variant's ReducedObject rows so the visualization
    can color points by variant-specific cluster. Returns label count."""
    cluster_info = run_hdbscan_subclustering(
        coords_2d,
        embeddings_hd,
        object_ids,
        settings=settings,
        # 0 because v1 always tries — the underlying function still returns {}
        # if HDBSCAN finds <2 real clusters, which we handle gracefully.
        min_subcluster_size=max(2, int(settings.get("hdbscan_min_samples", 5))),
    )

    # Even when HDBSCAN finds no labels, we still need to populate the variant's
    # cluster fields so points have a color (otherwise legend's Color-By=Cluster
    # leaves them invisible). Default everything to noise (-1) and overwrite as
    # clusters come in.
    object_to_cluster: dict = {oid: -1 for oid in object_ids}
    object_to_topic: dict = {}

    if not cluster_info:
        logger.info(f"variant reducer {reducer_id}: HDBSCAN found no clusters")
        if writeback:
            _writeback_variant_clusters(reducer_id, object_to_cluster, object_to_topic)
        return 0

    for cid, info in cluster_info.items():
        for oid in info.get("member_ids", []):
            object_to_cluster[oid] = int(cid)

    sample_size = int(settings.get("topdown_sample_size", 10))
    topic_data = await extract_topics_topdown(
        dataset_id, cluster_info, item_type=item_type, sample_size=sample_size,
        sample_fn=sample_fn,
    )

    labels_payload = []
    for label, info in (topic_data or {}).items():
        cid = info["cluster_id"]
        cinfo = cluster_info.get(cid) or {}
        labels_payload.append({
            "cluster_id": cid,
            "label": label,
            "member_count": info.get("size") or len(info.get("member_ids") or []),
            "centroid_x": (cinfo.get("centroid_2d") or [None, None])[0],
            "centroid_y": (cinfo.get("centroid_2d") or [None, None])[1],
            "centroid_embedding": info.get("centroid_embedding"),
            "member_object_ids": info.get("member_ids"),
        })
        for oid in cinfo.get("member_ids", []):
            object_to_topic[oid] = label

    if writeback:
        # Legacy: the variant's reduced_object rows carry the assignment.
        # v2 serves it from the cluster_label rows' wire member ids.
        _writeback_variant_clusters(reducer_id, object_to_cluster, object_to_topic)

    if not labels_payload:
        return 0

    saved = save_cluster_labels(
        dataset_id,
        clustering_method="hdbscan",
        labels_data=labels_payload,
        hierarchy_level=0,
        parent_label_id=None,
        reducer_id=reducer_id,
    )
    return len(saved)


def _writeback_variant_clusters(
    reducer_id: int,
    object_to_cluster: dict,
    object_to_topic: dict,
) -> None:
    """Bulk-update ReducedObject rows for this variant reducer with cluster
    assignments + LLM labels so the visualization can color points correctly.

    `cluster_topic` and `hdbscan_cluster_topic` both get the LLM label —
    `cluster_topic` is the legend's primary key, `hdbscan_cluster_topic` is
    the method-specific column the client's `mapClusterFields` reads when the
    user has Color By = HDBSCAN.

    Implementation: one parameterized UPDATE … FROM unnest(...) per call.
    The previous ORM load-mutate-commit issued N executemany UPDATEs, which
    over a public-IP Cloud SQL link could exceed any reasonable timeout for
    large datasets × multiple k-slices and exposed driver hangs on
    half-dropped sockets.
    """
    if not object_to_cluster:
        return
    oids: List[int] = []
    cids: List[int] = []
    labels: List[Optional[str]] = []
    for oid, cid in object_to_cluster.items():
        oids.append(int(oid))
        cids.append(int(cid))
        labels.append(object_to_topic.get(oid))  # None preserves existing value

    sql = text(
        """
        UPDATE reduced_object AS r
           SET hdbscan_cluster       = v.cid,
               hdbscan_cluster_topic = COALESCE(v.label, r.hdbscan_cluster_topic),
               cluster_topic         = COALESCE(v.label, r.cluster_topic)
          FROM unnest(:oids ::int[], :cids ::int[], :labels ::text[])
            AS v(oid, cid, label)
         WHERE r.reducer_id = :rid
           AND r.object_id  = v.oid
        """
    )
    with next(get_database()) as session:
        session.execute(
            sql,
            {"oids": oids, "cids": cids, "labels": labels, "rid": int(reducer_id)},
        )
        session.commit()


# ──────────────────────────────────────────────────────────────────────────
#  Main entry point
# ──────────────────────────────────────────────────────────────────────────


async def run_concept_projection_job(
    concept_id: int,
    notify: ProgressCallback = None,
) -> bool:
    """Run the full concept-projection pipeline for one concept_projection row.

    Returns True on success, False on failure. Status transitions and error
    messages are persisted on the concept row; the caller doesn't need to
    catch exceptions.
    """
    snap = _load_concept(concept_id)
    if not snap:
        logger.warning(f"concept_projection {concept_id} not found; nothing to do")
        return False

    # Idempotency: if already ready, no-op.
    if snap["status"] == "ready":
        logger.info(f"concept_projection {concept_id} already ready; skipping")
        return True

    dataset_id = snap["dataset_id"]
    dataset_name = snap["name"]
    settings = _load_dataset_settings(dataset_id)
    item_type = None
    with next(get_database()) as session:
        ds = DatasetTable().get_record_by_id(session, dataset_id)
        item_type = (ds.description or "").strip() or None

    _set_status(concept_id, "processing", error_message=None)

    try:
        # ── 1. VALIDATING ────────────────────────────────────────────
        await _emit_progress(notify, concept_id, "VALIDATING", "started")
        v2 = _is_v2(settings)
        if v2:
            # The description is embedded in the dataset's frozen space, so
            # the deployment's current model is irrelevant (no mismatch).
            current_model = None
            object_ids, E = _load_dataset_embeddings_v2(dataset_id)
        else:
            current_model = get_embedding_model()
            check_model_match(settings, current_model, dataset_name=dataset_name)
            object_ids, E = _load_dataset_embeddings(dataset_id)
        n_points = len(object_ids)
        if n_points < 5:
            raise RuntimeError(
                f"dataset has only {n_points} usable embeddings; need ≥5 to fit a concept projection"
            )

        # k-values: per-concept override > dataset snapshot > system default
        k_values = (
            (snap["exemplar_spec"] or {}).get("k_values")
            or settings.get("concept_k_values")
            or [-1, 0, 2, 5]
        )
        k_values = sorted({float(k) for k in k_values})
        if 0.0 not in k_values:
            k_values = sorted(k_values + [0.0])
        if len(k_values) < 2:
            raise RuntimeError(f"concept_k_values must contain at least 2 values; got {k_values}")

        await _emit_progress(notify, concept_id, "VALIDATING", "completed",
                             extra={"n_points": n_points, "k_values": k_values})

        # ── 2. DERIVING_DIRECTION ────────────────────────────────────
        await _emit_progress(notify, concept_id, "DERIVING_DIRECTION", "started")
        # Concept descriptions are compared (cosine) against stored object
        # embeddings, which are produced with task_type=CLUSTERING for
        # providers that have task-typed subspaces (Cohere v3+, Gemini).
        # Match the subspace so the cosine similarity is meaningful.
        if v2:
            current_model, desc_emb = _embed_description_v2(dataset_id, snap["description"])
        else:
            desc_emb = get_embedding_response(
                snap["description"], model=current_model, task_type="CLUSTERING"
            )
        # Some providers return [[...]]; normalize to 1-D
        if isinstance(desc_emb, list) and desc_emb and isinstance(desc_emb[0], list):
            desc_emb = desc_emb[0]
        desc_arr = np.asarray(desc_emb, dtype=float).ravel()

        exemplar_count = int(settings.get("concept_exemplar_count", 30))
        direction, exemplar_ids = derive_direction(
            desc_arr, E, object_ids, exemplar_count=exemplar_count,
        )

        # Persist direction + exemplar list on the concept row for reproducibility.
        with next(get_database()) as session:
            concept = session.query(ConceptProjection).filter(
                ConceptProjection.id == concept_id
            ).first()
            concept.direction_vector = direction.tolist()
            existing_spec = dict(concept.exemplar_spec or {})
            existing_spec.update({
                "mode": "real_item_centroid",
                "description": snap["description"],
                "top_k": exemplar_count,
                "object_ids": exemplar_ids,
            })
            concept.exemplar_spec = existing_spec
            session.commit()
        await _emit_progress(notify, concept_id, "DERIVING_DIRECTION", "completed",
                             extra={"exemplar_count": len(exemplar_ids)})

        # ── 3. AMPLIFYING_EMBEDDINGS ─────────────────────────────────
        await _emit_progress(notify, concept_id, "AMPLIFYING_EMBEDDINGS", "started")
        slices = [amplify_embeddings(E, direction, k) for k in k_values]
        await _emit_progress(notify, concept_id, "AMPLIFYING_EMBEDDINGS", "completed",
                             extra={"n_slices": len(slices)})

        # ── 4. FITTING_ALIGNED_UMAP ──────────────────────────────────
        await _emit_progress(notify, concept_id, "FITTING_ALIGNED_UMAP", "started")
        relations = _build_aligned_umap_relations(n_points, len(slices))
        aligned = umap.AlignedUMAP(metric="cosine", random_state=42)
        aligned_coords = aligned.fit_transform(slices, relations=relations)
        # AlignedUMAP returns a list-like of 2D arrays, one per slice.
        aligned_coords = [np.asarray(c, dtype=float) for c in aligned_coords]
        slice_models = list(getattr(aligned, "mappers_", [])) or [None] * len(slices)
        await _emit_progress(notify, concept_id, "FITTING_ALIGNED_UMAP", "completed")

        # ── 5. PROCRUSTES_ALIGNING ───────────────────────────────────
        await _emit_progress(notify, concept_id, "PROCRUSTES_ALIGNING", "started")
        # {oid: [x, y]} — primary reducer only, so variants are aligned to
        # the layout the map actually displays (not stale/variant rows).
        if v2:
            base_id_to_point = _base_points_v2(dataset_id)
        else:
            base_id_to_point = get_reduced_object_points(
                dataset_id, reducer_id=get_primary_reducer_id(dataset_id)
            )
        # Restrict to objects that have base reducer points (intersection)
        common = [oid for oid in object_ids if oid in base_id_to_point]
        if len(common) < 5:
            raise RuntimeError(
                f"only {len(common)} objects share the base reducer; "
                "cannot align concept projection without enough shared points"
            )
        idx_map = {oid: i for i, oid in enumerate(object_ids)}
        common_idx = np.array([idx_map[o] for o in common], dtype=int)
        base_coords = np.array([base_id_to_point[o] for o in common], dtype=float)

        k0_index = k_values.index(0.0)
        k0_slice = aligned_coords[k0_index][common_idx]
        R, s, t = procrustes_align(k0_slice, base_coords)
        aligned_coords = [apply_procrustes(c, R, s, t) for c in aligned_coords]
        # Persist (R, s, t) for reproducibility.
        with next(get_database()) as session:
            concept = session.query(ConceptProjection).filter(
                ConceptProjection.id == concept_id
            ).first()
            concept.procrustes_transform = serialize_procrustes(R, s, t)
            session.commit()
        await _emit_progress(notify, concept_id, "PROCRUSTES_ALIGNING", "completed")

        # ── 6. PERSISTING_REDUCERS ───────────────────────────────────
        await _emit_progress(notify, concept_id, "PERSISTING_REDUCERS", "started")
        variant_table = ConceptProjectionVariantTable()

        variant_records: List[Tuple[float, int]] = []  # (k, reducer_id)
        for i, k in enumerate(k_values):
            reducer_id = _persist_variant_reducer(dataset_id, concept_id, k)
            # Pickle the per-slice UMAP mapper if AlignedUMAP exposed it. If
            # not (older umap-learn), we skip pickling — variants are read-only
            # in v1, so the in-DB coords are sufficient.
            mapper = slice_models[i]
            if mapper is not None:
                try:
                    upload_pickle(mapper, f"reducers/reducer_{reducer_id}.pkl")
                except Exception as e:
                    logger.warning(f"failed to pickle variant reducer {reducer_id}: {e}")

            if v2:
                _save_variant_projection_v2(
                    dataset_id, concept_id, k, reducer_id, object_ids, aligned_coords[i],
                )
            else:
                _save_variant_reduced_objects(
                    dataset_id, reducer_id, object_ids, aligned_coords[i],
                )

            with next(get_database()) as session:
                v = ConceptProjectionVariant(
                    concept_projection_id=concept_id,
                    k=float(k),
                    reducer_id=reducer_id,
                )
                session.add(v)
                session.commit()
            variant_records.append((float(k), reducer_id))

        await _emit_progress(notify, concept_id, "PERSISTING_REDUCERS", "completed",
                             extra={"variants": [{"k": k, "reducer_id": r} for k, r in variant_records]})

        # ── 7. CLUSTERING_VARIANTS + 8. LABELING_CLUSTERS ────────────
        await _emit_progress(notify, concept_id, "CLUSTERING_VARIANTS", "started")
        # Note: combined into one loop because each variant's cluster_info is
        # discarded immediately after labeling; persisting the intermediate
        # state separately would just multiply round-trips.
        for i, (k, reducer_id) in enumerate(variant_records):
            try:
                count = await _cluster_and_label_variant(
                    dataset_id=dataset_id,
                    reducer_id=reducer_id,
                    object_ids=object_ids,
                    coords_2d=aligned_coords[i],
                    embeddings_hd=E,  # high-dim originals (k=0 semantics for centroids)
                    settings=settings,
                    item_type=item_type,
                    sample_fn=_v2_sample_fn(object_ids, E) if v2 else None,
                    writeback=not v2,
                )
                logger.info(f"variant k={k} (reducer {reducer_id}): {count} cluster labels")
            except Exception as e:
                logger.error(f"variant k={k} clustering/labeling failed: {e}")

        await _emit_progress(notify, concept_id, "CLUSTERING_VARIANTS", "completed")
        await _emit_progress(notify, concept_id, "LABELING_CLUSTERS", "completed")

        # ── 9. FINALIZING ────────────────────────────────────────────
        _set_status(concept_id, "ready")
        await _emit_progress(notify, concept_id, "FINALIZING", "completed")
        logger.info(f"concept_projection {concept_id} complete")
        return True

    except ConceptModelMismatchError as e:
        msg = str(e)
        logger.warning(f"concept {concept_id} model mismatch: {msg}")
        _set_status(concept_id, "failed", error_message=msg)
        await _emit_progress(notify, concept_id, "VALIDATING", "failed",
                             extra={"error": msg})
        return False
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        logger.error(f"concept {concept_id} failed: {msg}\n{traceback.format_exc()}")
        _set_status(concept_id, "failed", error_message=msg)
        await _emit_progress(notify, concept_id, "FINALIZING", "failed",
                             extra={"error": msg})
        return False


# ──────────────────────────────────────────────────────────────────────────
#  Pending-queue poller (called from the main processing loop)
# ──────────────────────────────────────────────────────────────────────────


STALE_PROCESSING_GRACE = datetime.timedelta(minutes=30)


async def process_pending_concepts(notify: ProgressCallback = None) -> int:
    """Find concept_projection rows with status='pending' and run their jobs.

    Returns the number of concepts dispatched. Each concept is processed
    sequentially within this call; callers can run `process_pending_concepts`
    in their loop to interleave with other work.

    Before dispatching, recover any 'processing' rows abandoned by a previous
    run (container restart, OOM, statement_timeout abort) — anything older
    than STALE_PROCESSING_GRACE with zero persisted variants is treated as
    dead and reset to 'pending' so the normal loop re-drives it.
    """
    pending_ids: List[int] = []
    with next(get_database()) as session:
        # Reset stale 'processing' rows that never produced any variant.
        cutoff = datetime.datetime.utcnow() - STALE_PROCESSING_GRACE
        has_variant = (
            session.query(ConceptProjectionVariant.concept_projection_id)
        )
        reset_count = (
            session.query(ConceptProjection)
            .filter(
                ConceptProjection.status == "processing",
                ConceptProjection.updated_at < cutoff,
                ~ConceptProjection.id.in_(has_variant),
            )
            .update(
                {
                    ConceptProjection.status: "pending",
                    ConceptProjection.error_message: (
                        "auto-reset: previous run abandoned in 'processing'"
                    ),
                },
                synchronize_session=False,
            )
        )
        if reset_count:
            logger.warning(
                f"reset {reset_count} stale 'processing' concept_projection(s) to 'pending'"
            )
            session.commit()

        rows = (
            session.query(ConceptProjection.id)
            .filter(ConceptProjection.status == "pending")
            .order_by(ConceptProjection.created_at.asc())
            .all()
        )
        pending_ids = [int(r[0]) for r in rows]

    if not pending_ids:
        return 0

    logger.info(f"Found {len(pending_ids)} pending concept projection(s) to process")
    for cid in pending_ids:
        try:
            await run_concept_projection_job(cid, notify=notify)
        except Exception as e:
            logger.error(f"concept job {cid} threw uncaught: {e}")
    return len(pending_ids)
