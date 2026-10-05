"""Concept-projection algorithmic primitives.

Pure-numeric core for the latent manipulation feature:

  - direction derivation (real-item-centroid)
  - amplification of embeddings along a unit direction
  - rigid+scale Procrustes alignment between coordinate frames
  - strict model-match enforcement vs. dataset processing-time snapshot

Functions here are intentionally side-effect-free and dependency-injection
friendly so the AlignedUMAP orchestrator (see jobs/concept_projection_job.py)
can compose them with the live AI client and DB session, while unit tests can
exercise them with synthetic data.
"""

from __future__ import annotations

from typing import Iterable, List, Optional, Sequence, Tuple

import numpy as np


# ──────────────────────────────────────────────────────────────────────────
#  Errors
# ──────────────────────────────────────────────────────────────────────────


class ConceptModelMismatchError(RuntimeError):
    """Raised when the user's current embedding model does not match the
    embedding model that was used to process the dataset.

    Embeddings from different models are not commensurable; silently
    proceeding would produce a meaningless concept direction. The API surface
    is expected to translate this into a 409 Conflict response.
    """


# ──────────────────────────────────────────────────────────────────────────
#  Model-match enforcement
# ──────────────────────────────────────────────────────────────────────────


def check_model_match(
    dataset_settings: Optional[dict],
    current_embedding_model: str,
    dataset_name: str = "?",
) -> None:
    """Raise ``ConceptModelMismatchError`` if the dataset was processed with a
    different embedding model than the user currently has selected.

    Datasets processed before the ``embedding_model`` snapshot key was added
    to ``get_pipeline_settings()`` will have no snapshot key — those are
    treated leniently (no error, since we have nothing to compare against).
    Datasets processed after the addition will be enforced strictly.
    """
    snapshot_model = (dataset_settings or {}).get("embedding_model")
    if not snapshot_model:
        return
    if snapshot_model != current_embedding_model:
        raise ConceptModelMismatchError(
            f"Cannot create concept for dataset {dataset_name!r}.\n"
            f"Dataset was processed with embedding model {snapshot_model!r} "
            f"but current homescreen setting is {current_embedding_model!r}.\n"
            f"Switch your homescreen embedding model back, or reprocess the dataset."
        )


# ──────────────────────────────────────────────────────────────────────────
#  Direction derivation
# ──────────────────────────────────────────────────────────────────────────


def derive_direction(
    description_embedding: np.ndarray,
    object_embeddings: np.ndarray,
    object_ids: Sequence[int],
    exemplar_count: int = 30,
) -> Tuple[np.ndarray, List[int]]:
    """Compute a unit-norm concept direction by averaging the description
    embedding with the top-K most-cosine-similar real-item embeddings.

    Returns ``(direction, exemplar_object_ids)`` where ``direction`` is a 1D
    unit vector of the same dimensionality as the inputs, and
    ``exemplar_object_ids`` is the list of object IDs whose embeddings were
    used (in similarity order, descending).
    """
    description_embedding = np.asarray(description_embedding, dtype=float).ravel()
    object_embeddings = np.asarray(object_embeddings, dtype=float)
    if object_embeddings.ndim != 2:
        raise ValueError(f"object_embeddings must be 2D, got shape {object_embeddings.shape}")
    if object_embeddings.shape[0] != len(object_ids):
        raise ValueError(
            f"object_embeddings has {object_embeddings.shape[0]} rows "
            f"but {len(object_ids)} object_ids were provided"
        )
    if object_embeddings.shape[1] != description_embedding.shape[0]:
        raise ValueError(
            f"dim mismatch: description {description_embedding.shape[0]} "
            f"vs objects {object_embeddings.shape[1]}"
        )

    desc_norm = np.linalg.norm(description_embedding)
    if desc_norm < 1e-12:
        raise ValueError("description_embedding has near-zero norm")
    desc_unit = description_embedding / desc_norm

    obj_norms = np.linalg.norm(object_embeddings, axis=1, keepdims=True)
    obj_norms = np.where(obj_norms < 1e-12, 1.0, obj_norms)
    obj_units = object_embeddings / obj_norms
    sims = obj_units @ desc_unit  # (N,)

    k = max(1, min(int(exemplar_count), object_embeddings.shape[0]))
    top_idx = np.argsort(-sims)[:k]
    exemplars = object_embeddings[top_idx]

    centroid = np.vstack([description_embedding[None, :], exemplars]).mean(axis=0)
    cnorm = np.linalg.norm(centroid)
    if cnorm < 1e-12:
        raise ValueError("derived direction has near-zero norm; check exemplars")
    direction = centroid / cnorm

    return direction, [int(object_ids[i]) for i in top_idx]


# ──────────────────────────────────────────────────────────────────────────
#  Amplification
# ──────────────────────────────────────────────────────────────────────────


def amplify_embeddings(
    embeddings: np.ndarray,
    direction: np.ndarray,
    k: float,
) -> np.ndarray:
    """Return ``E + k * (E · d̂) · d̂``. ``direction`` must be unit-norm.

    ``k == 0`` returns a copy of the input (bit-identical values).
    """
    embeddings = np.asarray(embeddings, dtype=float)
    if k == 0.0:
        return embeddings.copy()
    direction = np.asarray(direction, dtype=float).ravel()
    if embeddings.shape[1] != direction.shape[0]:
        raise ValueError(
            f"dim mismatch: embeddings dim {embeddings.shape[1]} "
            f"vs direction dim {direction.shape[0]}"
        )
    proj = embeddings @ direction  # (N,)
    return embeddings + k * np.outer(proj, direction)


# ──────────────────────────────────────────────────────────────────────────
#  Procrustes alignment (rigid + scale + translation)
# ──────────────────────────────────────────────────────────────────────────


def procrustes_align(
    source: np.ndarray,
    target: np.ndarray,
) -> Tuple[np.ndarray, float, np.ndarray]:
    """Solve for ``(R, s, t)`` such that ``s * (source @ R) + t ≈ target``.

    ``R`` is an orthogonal matrix (may include reflection — for matching UMAP
    coordinate frames, reflections are valid). ``s`` is a positive scalar.
    ``t`` is a translation vector.

    Both ``source`` and ``target`` must have shape ``(N, D)`` with rows
    corresponding point-for-point.
    """
    source = np.asarray(source, dtype=float)
    target = np.asarray(target, dtype=float)
    if source.shape != target.shape:
        raise ValueError(
            f"shape mismatch: source {source.shape} vs target {target.shape}"
        )
    if source.shape[0] < 2:
        raise ValueError("need at least 2 points to fit a Procrustes transform")

    src_mean = source.mean(axis=0)
    tgt_mean = target.mean(axis=0)
    src_c = source - src_mean
    tgt_c = target - tgt_mean

    # Cross-covariance and SVD
    H = src_c.T @ tgt_c
    U, S_diag, Vt = np.linalg.svd(H)
    R = U @ Vt  # D×D orthogonal

    src_var = float((src_c * src_c).sum())
    if src_var < 1e-12:
        s = 1.0
    else:
        s = float(S_diag.sum() / src_var)

    t = tgt_mean - s * (src_mean @ R)
    return R, s, t


def apply_procrustes(
    coords: np.ndarray,
    R: np.ndarray,
    s: float,
    t: np.ndarray,
) -> np.ndarray:
    """Apply a Procrustes transform: ``s * (coords @ R) + t``."""
    coords = np.asarray(coords, dtype=float)
    return s * (coords @ R) + t


# ──────────────────────────────────────────────────────────────────────────
#  Serialization helpers (for procrustes_transform JSON column)
# ──────────────────────────────────────────────────────────────────────────


def serialize_procrustes(R: np.ndarray, s: float, t: np.ndarray) -> dict:
    return {"R": np.asarray(R, dtype=float).tolist(), "s": float(s), "t": np.asarray(t, dtype=float).tolist()}


def deserialize_procrustes(data: dict) -> Tuple[np.ndarray, float, np.ndarray]:
    R = np.asarray(data["R"], dtype=float)
    s = float(data["s"])
    t = np.asarray(data["t"], dtype=float)
    return R, s, t
