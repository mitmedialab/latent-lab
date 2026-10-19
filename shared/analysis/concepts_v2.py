"""v2-engine data access for concept projections — the latent-manipulation
slider (ADR-078 follow-up, phase N).

The legacy concept job (``processing_server/jobs/concept_projection_job.py``)
reads object embeddings, aligns its k-slices to the primary reducer's
``reduced_object`` rows and persists every variant as a ``Reducer`` row plus
``ReducedObject`` rows. A v2 dataset has none of those tables populated:
its vectors live in ``item_embedding``, its layout in the promoted
``projection``, and ``reduced_object.object_id`` is a foreign key into the
legacy ``object`` table, so wire ids cannot be stored there. This module is
the v2 lane the job and the serving layer share:

- every id that leaves this module is a WIRE id (``item.id + 10^12``), the
  id the map, ``/object/{id}`` and the cluster labels use;
- a variant's coordinates are a ``projection`` row of method
  ``concept_variant`` and state ``variant`` (never ``promoted``/``ready``,
  so the generational refit, promotion and retention code never sees it)
  with its ``ProjectionPoint`` rows, keyed back to the legacy ``Reducer``
  row that remains the client-facing variant id (``params.reducer_id``);
- the per-variant cluster labels stay in the legacy ``cluster_label``
  table scoped by ``reducer_id``, with wire member ids (a JSON column, no
  foreign key), exactly where ``/cluster-labels?reducer_id=`` reads them.

Both servers import this module (it depends on ``shared`` only).
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from sqlalchemy import and_
from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Chunk,
    ChunkSet,
    EmbeddingSpace,
    Item,
    ItemEmbedding,
    Projection,
    ProjectionPoint,
)

WIRE_ID_OFFSET = 10**12
VARIANT_METHOD = "concept_variant"
VARIANT_STATE = "variant"
_PAGE = 2000


def to_wire_id(item_id: int) -> int:
    return int(item_id) + WIRE_ID_OFFSET


def from_wire_id(wire_id: int) -> int:
    return int(wire_id) - WIRE_ID_OFFSET


def is_v2_settings(settings: Optional[dict]) -> bool:
    return (settings or {}).get("engine") == "v2"


def primary_space(session: Session, dataset_id: int) -> Optional[EmbeddingSpace]:
    return (
        session.query(EmbeddingSpace)
        .filter(EmbeddingSpace.dataset_id == dataset_id, EmbeddingSpace.is_primary.is_(True))
        .order_by(EmbeddingSpace.id)
        .first()
    )


def load_item_vectors(session: Session, dataset_id: int) -> Tuple[List[int], np.ndarray]:
    """``(wire_ids, E)`` for the dataset's active items with a vector in the
    primary space, in item-id order, keyset-paged (pg8000 has no server-side
    cursor). ``E`` is ``(N, D)`` float64; empty when nothing is embedded."""
    space = primary_space(session, dataset_id)
    if space is None:
        return [], np.zeros((0, 0))
    ids: List[int] = []
    vectors: List[List[float]] = []
    last = 0
    while True:
        rows = (
            session.query(Item.id, ItemEmbedding.vector)
            .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
            .filter(
                Item.dataset_id == dataset_id,
                Item.lifecycle == "active",
                ItemEmbedding.space_id == space.id,
                Item.id > last,
            )
            .order_by(Item.id)
            .limit(_PAGE)
            .all()
        )
        if not rows:
            break
        for item_id, vector in rows:
            if vector is not None and len(vector):
                ids.append(to_wire_id(item_id))
                vectors.append([float(v) for v in vector])
        last = rows[-1][0]
    if not vectors:
        return [], np.zeros((0, 0))
    return ids, np.asarray(vectors, dtype=float)


def embed_in_space(space: EmbeddingSpace, texts: Sequence[str]) -> List[List[float]]:
    """Embed free text with the dataset's FROZEN provider + model (the same
    seam the ingest embed step uses, so a concept description lands in the
    items' space whatever the deployment's current embedding setting)."""
    from shared.ingest import steps

    vectors = steps._embed_texts(space, list(texts))
    return [[float(v) for v in vec] for vec in vectors]


def promoted_points(session: Session, dataset_id: int) -> Dict[int, List[float]]:
    """``{wire_id: [x, y]}`` of the promoted item layout — the frame the
    k=0 slice is Procrustes-aligned to, so the slider starts on the map the
    viewer is looking at."""
    from shared.analysis.projection import get_promoted_projection

    projection = get_promoted_projection(session, dataset_id)
    if projection is None:
        return {}
    out: Dict[int, List[float]] = {}
    last = -1
    while True:
        rows = (
            session.query(ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y)
            .filter(ProjectionPoint.projection_id == projection.id, ProjectionPoint.unit_id > last)
            .order_by(ProjectionPoint.unit_id)
            .limit(_PAGE)
            .all()
        )
        if not rows:
            break
        for unit_id, x, y in rows:
            out[to_wire_id(unit_id)] = [float(x), float(y)]
        last = rows[-1][0]
    return out


def persist_variant_projection(
    session: Session,
    dataset_id: int,
    concept_id: int,
    k: float,
    reducer_id: int,
    wire_ids: Sequence[int],
    coords: np.ndarray,
) -> int:
    """Store one variant's layout as a ``concept_variant`` projection (state
    ``variant``) keyed to its legacy ``Reducer`` row. Returns the projection id."""
    from shared.analysis.projection import get_promoted_projection

    space = primary_space(session, dataset_id)
    if space is None:
        raise RuntimeError(f"dataset {dataset_id} has no primary embedding space")
    promoted = get_promoted_projection(session, dataset_id)
    projection = Projection(
        dataset_id=dataset_id,
        space_id=space.id,
        unit_type="item",
        method=VARIANT_METHOD,
        params={
            "concept_projection_id": int(concept_id),
            "k": float(k),
            "reducer_id": int(reducer_id),
            "fitted_units": int(len(wire_ids)),
        },
        generation=0,
        state=VARIANT_STATE,
        aligned_to=promoted.id if promoted is not None else None,
    )
    session.add(projection)
    session.flush()
    coords = np.asarray(coords, dtype=float).reshape(-1, 2)
    rows = [
        {
            "projection_id": projection.id,
            "unit_id": from_wire_id(wid),
            "x": float(coords[i, 0]),
            "y": float(coords[i, 1]),
        }
        for i, wid in enumerate(wire_ids)
    ]
    for start in range(0, len(rows), _PAGE):
        session.bulk_insert_mappings(ProjectionPoint, rows[start:start + _PAGE])
    session.flush()
    return int(projection.id)


def variant_projection(session: Session, dataset_id: int, reducer_id: int) -> Optional[Projection]:
    """The ``concept_variant`` projection that backs ``reducer_id`` on this
    dataset, or None (an unknown or foreign reducer)."""
    return (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.method == VARIANT_METHOD,
            Projection.params["reducer_id"].as_integer() == int(reducer_id),
        )
        .order_by(Projection.id.desc())
        .first()
    )


def delete_variant_projections(session: Session, dataset_id: int, reducer_ids: Sequence[int]) -> int:
    """Drop the variant projections (and their points) behind the given
    reducer ids. Returns the number of projections removed."""
    if not reducer_ids:
        return 0
    projections = (
        session.query(Projection)
        .filter(
            Projection.dataset_id == dataset_id,
            Projection.method == VARIANT_METHOD,
            Projection.params["reducer_id"].as_integer().in_([int(r) for r in reducer_ids]),
        )
        .all()
    )
    ids = [p.id for p in projections]
    if not ids:
        return 0
    session.query(ProjectionPoint).filter(ProjectionPoint.projection_id.in_(ids)).delete(
        synchronize_session=False
    )
    session.query(Projection).filter(Projection.id.in_(ids)).delete(synchronize_session=False)
    return len(ids)


def variant_points(session: Session, projection_id: int) -> Dict[int, Tuple[float, float]]:
    """``{item_id: (x, y)}`` of one variant projection (item ids, not wire ids)."""
    out: Dict[int, Tuple[float, float]] = {}
    last = -1
    while True:
        rows = (
            session.query(ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y)
            .filter(ProjectionPoint.projection_id == projection_id, ProjectionPoint.unit_id > last)
            .order_by(ProjectionPoint.unit_id)
            .limit(_PAGE)
            .all()
        )
        if not rows:
            break
        for unit_id, x, y in rows:
            out[int(unit_id)] = (float(x), float(y))
        last = rows[-1][0]
    return out


def item_samples(session: Session, wire_ids: Sequence[int]) -> Dict[int, dict]:
    """The cluster labeller's sample shape — ``{wire_id: {title, text, image,
    group}}`` — for v2 items (text = the current chunk set's text, capped
    the way the legacy sampler caps ``Object.text``)."""
    item_ids = [from_wire_id(w) for w in wire_ids]
    if not item_ids:
        return {}
    items = {
        item.id: item
        for item in session.query(Item).filter(Item.id.in_(item_ids), Item.lifecycle == "active").all()
    }
    rows = (
        session.query(Item.id, Chunk.text)
        .join(ChunkSet, and_(ChunkSet.item_id == Item.id, ChunkSet.item_version == Item.version))
        .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
        .filter(Item.id.in_(list(items)), Chunk.modality == "text")
        .order_by(Item.id, ChunkSet.id.desc(), Chunk.ordinal)
        .all()
    )
    texts: Dict[int, List[str]] = {}
    for item_id, text in rows:
        if text:
            texts.setdefault(item_id, []).append(text)
    out: Dict[int, dict] = {}
    for item_id, item in items.items():
        body = "\n\n".join(texts.get(item_id, []))
        title = item.title or ""
        if title and body.startswith(title):
            body = body[len(title):].lstrip("\n")
        out[to_wire_id(item_id)] = {
            "title": title,
            "text": body[:500],
            "image": item.link or "",
            "group": "",
        }
    return out


def nearest_members(
    member_ids: Sequence[int],
    centroid: Sequence[float],
    vectors_by_id: Dict[int, np.ndarray],
    n: int,
) -> List[int]:
    """The ``n`` member ids nearest the centroid by cosine, from vectors
    already in memory (the job holds every item vector; no DB round trip)."""
    c = np.asarray(centroid, dtype=float).ravel()
    cn = float(np.linalg.norm(c))
    if cn == 0:
        return list(member_ids)[:n]
    scored = []
    for mid in member_ids:
        v = vectors_by_id.get(mid)
        if v is None:
            continue
        vn = float(np.linalg.norm(v))
        if vn == 0:
            continue
        scored.append((float(np.dot(v, c) / (vn * cn)), mid))
    scored.sort(key=lambda t: -t[0])
    return [mid for _, mid in scored[:n]]
