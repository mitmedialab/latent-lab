"""Compatibility serving layer for v2-engine datasets (Phase 3).

The current client renders v2 datasets with ZERO client changes: these
functions serve the legacy wire shapes (reduced-object rows, bounds,
metadata fields, object detail) from the v2 schema (items + promoted
projection points).

Id-space bridge: legacy `object_id`s and v2 `item.id`s are different
sequences that would collide on the shared `/object/{id}` endpoint, so v2
ids are offset by ``V2_ID_OFFSET`` on the wire. Any id ≥ the offset is a
v2 item; the legacy path is untouched below it. BIGINT ids make the
offset safe by ~6 orders of magnitude.
"""

import logging
import math
from typing import Optional

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Chunk,
    ChunkSet,
    Item,
    Projection,
    ProjectionPoint,
    Source,
    TopicMember,
    TopicNode,
    TopicSet,
)

logger = logging.getLogger(__name__)

V2_ID_OFFSET = 10**12


def is_v2_dataset(dataset) -> bool:
    return ((getattr(dataset, "settings", None) or {}).get("engine")) == "v2"


def is_v2_wire_id(any_id: int) -> bool:
    return any_id >= V2_ID_OFFSET


def to_wire_id(item_id: int) -> int:
    return V2_ID_OFFSET + item_id


def from_wire_id(wire_id: int) -> int:
    return wire_id - V2_ID_OFFSET


def _promoted_projection(session: Session, dataset_id: int) -> Optional[Projection]:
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


def _group_column(session: Session, dataset_id: int) -> Optional[str]:
    source = (
        session.query(Source)
        .filter(Source.dataset_id == dataset_id)
        .order_by(Source.id)
        .first()
    )
    if source and source.config:
        return (source.config.get("field_map") or {}).get("group")
    return None


def _point_row(item: Item, x: float, y: float, group_col: Optional[str]) -> dict:
    wire_id = to_wire_id(item.id)
    group = None
    if group_col and item.item_metadata:
        group = item.item_metadata.get(group_col)
    return {
        "id": wire_id,
        "x": float(x),
        "y": float(y),
        "title": item.title,
        "group": group,
        "date": item.event_date.isoformat() if item.event_date else None,
        "cluster_topic": None,
        "cluster": None,
        "hdbscan_cluster": None,
        "kmeans_cluster_topic": None,
        "hdbscan_cluster_topic": None,
        "sisters": None,
        "sister_points": [],
        "centroid_point": None,
        "dataset_id": item.dataset_id,
        "object_id": wire_id,
        "reducer_id": None,
    }


def get_data(
    session: Session,
    dataset,
    limit: Optional[int] = None,
    offset: int = 0,
) -> list:
    """Legacy /data rows from the promoted projection. Ordered by unit_id —
    deterministic and disjoint across pages (the progressive-load 'id'
    stream key)."""
    projection = _promoted_projection(session, dataset.id)
    if projection is None:
        return []
    group_col = _group_column(session, dataset.id)
    q = (
        session.query(Item, ProjectionPoint.x, ProjectionPoint.y)
        .join(ProjectionPoint, ProjectionPoint.unit_id == Item.id)
        .filter(
            ProjectionPoint.projection_id == projection.id,
            Item.lifecycle == "active",
        )
        .order_by(ProjectionPoint.unit_id)
        .offset(offset or 0)
    )
    if limit is not None:
        q = q.limit(limit)
    return [_point_row(item, x, y, group_col) for item, x, y in q.all()]


def get_bounds(session: Session, dataset) -> dict:
    """Legacy /data/bounds shape (3σ-clipped box + centroid + total).
    stream_key='id': the client echoes it to /data?sort=stream and pages
    are served in unit_id order."""
    from sqlalchemy import func

    empty = {
        "x_min": 0.0, "x_max": 0.0, "y_min": 0.0, "y_max": 0.0,
        "centroid_x": 0.0, "centroid_y": 0.0, "median_x": 0.0, "median_y": 0.0,
        "total": 0, "overview": [], "overview_clusters": [],
        "stream_key": "id", "stream_max": None,
    }
    projection = _promoted_projection(session, dataset.id)
    if projection is None:
        return empty

    row = (
        session.query(
            func.min(ProjectionPoint.x), func.max(ProjectionPoint.x),
            func.min(ProjectionPoint.y), func.max(ProjectionPoint.y),
            func.avg(ProjectionPoint.x), func.avg(ProjectionPoint.y),
            func.stddev_pop(ProjectionPoint.x), func.stddev_pop(ProjectionPoint.y),
            func.count(ProjectionPoint.unit_id),
        )
        .filter(ProjectionPoint.projection_id == projection.id)
        .one()
    )
    total = int(row[8] or 0)
    if total == 0:
        return empty
    avg_x, avg_y = float(row[4] or 0), float(row[5] or 0)
    std_x, std_y = float(row[6] or 0), float(row[7] or 0)
    # Same 3σ clipping the legacy bounds applies, so outliers don't
    # distort the client's coordinate scale.
    x_min = max(float(row[0]), avg_x - 3 * std_x)
    x_max = min(float(row[1]), avg_x + 3 * std_x)
    y_min = max(float(row[2]), avg_y - 3 * std_y)
    y_max = min(float(row[3]), avg_y + 3 * std_y)
    # Median centre for the client's initial framing (same role as the
    # legacy bounds' median_x/median_y). v2 is PostgreSQL-only, but keep
    # the mean as a fallback for any other dialect.
    median_x, median_y = avg_x, avg_y
    if session.get_bind().dialect.name == "postgresql":
        med = (
            session.query(
                func.percentile_cont(0.5).within_group(ProjectionPoint.x),
                func.percentile_cont(0.5).within_group(ProjectionPoint.y),
            )
            .filter(ProjectionPoint.projection_id == projection.id)
            .one()
        )
        if med[0] is not None and med[1] is not None:
            median_x, median_y = float(med[0]), float(med[1])
    return {
        "x_min": x_min, "x_max": x_max, "y_min": y_min, "y_max": y_max,
        "centroid_x": avg_x, "centroid_y": avg_y,
        "median_x": median_x, "median_y": median_y, "total": total,
        "overview": [], "overview_clusters": [],
        # No gapless stream key on v2 (unit ids are sparse), so the client
        # keeps offset paging here.
        "stream_key": "id", "stream_max": None,
    }


def get_metadata_fields(session: Session, dataset) -> list:
    """Legacy metadata-fields shape computed from item.metadata JSONB.
    values are keyed by the WIRE object_id so the client's per-object
    joins line up with the point rows."""
    items = (
        session.query(Item.id, Item.item_metadata)
        .filter(Item.dataset_id == dataset.id, Item.lifecycle == "active")
        .all()
    )
    by_field: dict = {}
    for item_id, meta in items:
        for key, value in (meta or {}).items():
            if value in (None, ""):
                continue
            by_field.setdefault(key, []).append((to_wire_id(item_id), value))

    fields = []
    for name, pairs in sorted(by_field.items()):
        numeric, categorical, unique_cats = [], [], set()
        for obj_id, value in pairs:
            try:
                num = float(value)
                if math.isfinite(num):
                    numeric.append({"object_id": obj_id, "value": num})
                    continue
            except (ValueError, TypeError):
                pass
            text = str(value).strip()
            if text and text.lower() not in ("nan", "none", "null"):
                categorical.append({"object_id": obj_id, "value": text})
                unique_cats.add(text)

        info = {"name": name, "type": "jsonb", "values": []}
        # Mixed columns resolve exactly the way the legacy inference does
        # (app_server metadata-fields endpoint): ANY numeric value makes the
        # field numeric, and only the numeric values are served — the
        # client's color-by ramps and range filters expect that shape.
        if numeric:
            info.update(values=numeric, is_numeric=True, is_categorical=False)
        elif categorical:
            info.update(
                values=categorical,
                is_numeric=False,
                is_categorical=True,
                unique_values=sorted(unique_cats),
            )
            from metadata_summary import cap_unique_values
            cap_unique_values(info)
        else:
            info.update(is_numeric=False, is_categorical=False)
        fields.append(info)
    return fields


def get_keyword_match_ids(session: Session, dataset, query: str, limit: int = 5000) -> list:
    """Legacy /keyword-search shape for a v2 dataset: wire ids of active
    items whose title or current-version chunk text contains the query —
    the same case-insensitive substring semantics as
    ObjectTable.get_ids_by_keyword serves for legacy datasets."""
    from sqlalchemy import and_

    pattern = f"%{query}%"
    title_matches = session.query(Item.id).filter(
        Item.dataset_id == dataset.id,
        Item.lifecycle == "active",
        Item.title.ilike(pattern),
    )
    text_matches = (
        session.query(Item.id)
        .join(
            ChunkSet,
            and_(ChunkSet.item_id == Item.id, ChunkSet.item_version == Item.version),
        )
        .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
        .filter(
            Item.dataset_id == dataset.id,
            Item.lifecycle == "active",
            Chunk.modality == "text",
            Chunk.text.ilike(pattern),
        )
    )
    rows = title_matches.union(text_matches).limit(limit).all()
    return [to_wire_id(row[0]) for row in rows]


class V2SearchNotReady(RuntimeError):
    """No primary embedding space yet, or its dims are unfrozen (0)."""


def search_items(session: Session, dataset_id: int, query: str, k: int = 10) -> list:
    """Top-k ANN over item_embedding in the dataset's primary space. The
    query is embedded with the space's FROZEN provider/model (never the
    deployment default), so query and corpus always share one space.

    Returns [{"item_id", "wire_id", "title", "link", "score"}], active
    items only, best (cosine similarity) first.

    Raises V2SearchNotReady when the primary space is missing or unfrozen,
    and ValueError when the query embedding's dims don't match the space
    signature (provider drift)."""
    from sqlalchemy import text as sa_text

    from shared.database.v2.models import EmbeddingSpace
    from shared.ingest import steps

    space = (
        session.query(EmbeddingSpace)
        .filter(
            EmbeddingSpace.dataset_id == dataset_id,
            EmbeddingSpace.is_primary.is_(True),
        )
        .first()
    )
    if space is None or not space.dims:
        raise V2SearchNotReady(
            f"dataset {dataset_id} has no frozen primary embedding space"
        )

    # Late-bound module attribute: tests monkeypatch steps._embed_texts.
    query_vector = steps._embed_texts(space, [query])[0]
    if len(query_vector) != space.dims:
        raise ValueError(
            f"query embedding dims {len(query_vector)} do not match the "
            f"space signature ({space.dims}) — provider drift"
        )
    qvec = "[" + ",".join(repr(float(v)) for v in query_vector) + "]"
    dims = int(space.dims)
    rows = session.execute(
        sa_text(
            f"""
            SELECT i.id, i.title, i.link,
                   1 - ((e.vector)::vector({dims}) <=> (:q)::vector({dims})) AS score
            FROM item_embedding e
            JOIN item i ON i.id = e.item_id
            WHERE e.space_id = :space_id AND i.lifecycle = 'active'
            ORDER BY (e.vector)::vector({dims}) <=> (:q)::vector({dims})
            LIMIT :k
            """
        ),
        {"q": qvec, "space_id": space.id, "k": k},
    ).fetchall()
    return [
        {
            "item_id": r[0],
            "wire_id": to_wire_id(r[0]),
            "title": r[1],
            "link": r[2],
            "score": float(r[3]),
        }
        for r in rows
    ]


def neighbor_items(session: Session, dataset_id: int, item_id: int, k: int = 8) -> list:
    """Top-k nearest ACTIVE items to ``item_id`` by cosine over item_embedding
    in the dataset's primary space, the item itself excluded. Powers the
    filescape inspector's "Nearby" list (ADR-074); no query is embedded,
    the stored document vector is the probe, so no provider call is made.

    Returns the same row shape as ``search_items``. Raises V2SearchNotReady
    when the primary space is missing/unfrozen or the item has no vector in
    it (e.g. still being embedded)."""
    from sqlalchemy import text as sa_text

    from shared.database.v2.models import EmbeddingSpace, ItemEmbedding

    space = (
        session.query(EmbeddingSpace)
        .filter(
            EmbeddingSpace.dataset_id == dataset_id,
            EmbeddingSpace.is_primary.is_(True),
        )
        .first()
    )
    if space is None or not space.dims:
        raise V2SearchNotReady(
            f"dataset {dataset_id} has no frozen primary embedding space"
        )
    probe = (
        session.query(ItemEmbedding.item_id)
        .filter(ItemEmbedding.space_id == space.id, ItemEmbedding.item_id == item_id)
        .first()
    )
    if probe is None:
        raise V2SearchNotReady(
            f"item {item_id} has no vector in space {space.id} (dataset {dataset_id})"
        )
    dims = int(space.dims)
    rows = session.execute(
        sa_text(
            f"""
            SELECT i.id, i.title, i.link,
                   1 - ((e.vector)::vector({dims}) <=> (q.vector)::vector({dims})) AS score
            FROM item_embedding q
            JOIN item_embedding e
              ON e.space_id = q.space_id AND e.item_id <> q.item_id
            JOIN item i ON i.id = e.item_id
            WHERE q.space_id = :space_id AND q.item_id = :item_id
              AND i.lifecycle = 'active'
            ORDER BY (e.vector)::vector({dims}) <=> (q.vector)::vector({dims})
            LIMIT :k
            """
        ),
        {"space_id": space.id, "item_id": item_id, "k": k},
    ).fetchall()
    return [
        {
            "item_id": r[0],
            "wire_id": to_wire_id(r[0]),
            "title": r[1],
            "link": r[2],
            "score": float(r[3]),
        }
        for r in rows
    ]


def get_first_chunk_texts(session: Session, item_ids: list) -> dict:
    """First (ordinal-0) current-version text chunk per item id — snippet
    material for search results. Items without a text chunk have no entry.
    Ordered so the newest chunk set wins when a version has several."""
    if not item_ids:
        return {}
    from sqlalchemy import and_

    rows = (
        session.query(Item.id, Chunk.text)
        .join(
            ChunkSet,
            and_(ChunkSet.item_id == Item.id, ChunkSet.item_version == Item.version),
        )
        .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
        .filter(
            Item.id.in_(list(item_ids)),
            Chunk.modality == "text",
            Chunk.ordinal == 0,
        )
        .order_by(ChunkSet.id.asc())
        .all()
    )
    return {item_id: text for item_id, text in rows}


_PRODUCER_TO_METHOD = {"bottom_up": "bottom_up", "top_down": "top_down"}


def _ready_topic_sets(session: Session, dataset_id: int) -> list:
    """Latest ready set per producer."""
    sets = (
        session.query(TopicSet)
        .filter(TopicSet.dataset_id == dataset_id, TopicSet.state == "ready")
        .order_by(TopicSet.id.desc())
        .all()
    )
    latest: dict = {}
    for ts in sets:
        latest.setdefault(ts.producer, ts)
    return list(latest.values())


def get_topics(session: Session, dataset) -> list:
    """Legacy /topics wire shape from the unified topic system (Phase 5):
    leaf topics of each producer's latest ready set. extraction_method
    carries the producer so the client's Labelling Method toggle filters
    exactly as it does for legacy rows; member_count is new on the wire
    (the legacy pipeline computed it and never served it)."""
    rows = []
    for ts in _ready_topic_sets(session, dataset.id):
        method = _PRODUCER_TO_METHOD.get(ts.producer)  # 'user' → None (both modes)
        for node in (
            session.query(TopicNode)
            .filter(TopicNode.topic_set_id == ts.id, TopicNode.level == 0)
            .order_by(TopicNode.rank)
        ):
            if node.anchor_x is None or node.member_count <= 0:
                continue
            wire_id = to_wire_id(node.id)
            rows.append({
                "id": wire_id,
                "x": float(node.anchor_x),
                "y": float(node.anchor_y),
                "text": node.canonical_text,
                "ranking": node.rank,
                "start": node.span_start.isoformat() if node.span_start else None,
                "end": node.span_end.isoformat() if node.span_end else None,
                "dataset_id": dataset.id,
                "topic_id": wire_id,
                "reducer_id": None,
                "extraction_method": method,
                "member_count": node.member_count,
            })
    return rows


def get_topic_tree(session: Session, dataset, producer: str = "bottom_up") -> dict:
    """The persisted depth tree (§7.5): the COMPLETE structure of the
    producer's latest ready set — the client maps zoom bands to levels
    (D24). Small by construction (≤ thousands of nodes)."""
    ts = next(
        (t for t in _ready_topic_sets(session, dataset.id) if t.producer == producer),
        None,
    )
    if ts is None:
        return {"topic_set": None, "producer": producer, "nodes": []}
    nodes = [
        {
            "id": to_wire_id(n.id),
            "text": n.canonical_text,
            "level": n.level,
            "parent_id": to_wire_id(n.parent_id) if n.parent_id else None,
            "member_count": n.member_count,
            "rank": n.rank,
            "x": n.anchor_x,
            "y": n.anchor_y,
            "aliases": list(n.aliases or []),
        }
        for n in session.query(TopicNode)
        .filter(TopicNode.topic_set_id == ts.id)
        .order_by(TopicNode.level, TopicNode.rank)
    ]
    return {
        "topic_set": ts.id,
        "producer": producer,
        "generation": ts.generation,
        "nodes": nodes,
    }


def get_topic_member_wire_ids(session: Session, wire_topic_id: int) -> list:
    """Legacy /topic/{id} member-id list for a v2 topic node: wire item ids
    of the node's members plus, for internal (level > 0) nodes, every
    descendant's — so a zoom-band label click highlights its whole subtree.
    Membership rows are canonical (D15); provenance is not filtered here
    because the legacy endpoint's contract is 'ids to highlight'."""
    node = session.get(TopicNode, from_wire_id(wire_topic_id))
    if node is None:
        return []
    node_ids = [node.id]
    frontier = [node.id]
    while frontier:
        children = [
            row[0]
            for row in session.query(TopicNode.id)
            .filter(TopicNode.parent_id.in_(frontier))
            .all()
        ]
        node_ids.extend(children)
        frontier = children
    member_rows = (
        session.query(TopicMember.unit_id)
        .filter(TopicMember.topic_id.in_(node_ids))
        .distinct()
        .all()
    )
    return [to_wire_id(row[0]) for row in member_rows]


def get_object_detail(session: Session, wire_id: int):
    """Legacy /object/{id} shape for a v2 item: content reassembled from the
    active chunk set by ordinal (spans, not heuristics). Returns
    (payload, dataset_id) or None if the item doesn't exist."""
    item = session.get(Item, from_wire_id(wire_id))
    if item is None or item.lifecycle != "active":
        # Retracted items are deleted as far as the wire is concerned —
        # serving them would resurrect content the source removed.
        return None

    chunk_set = (
        session.query(ChunkSet)
        .filter(ChunkSet.item_id == item.id, ChunkSet.item_version == item.version)
        .order_by(ChunkSet.id.desc())
        .first()
    )
    text_parts, image_ref = [], None
    if chunk_set is not None:
        for chunk in (
            session.query(Chunk)
            .filter(Chunk.chunk_set_id == chunk_set.id)
            .order_by(Chunk.ordinal)
            .all()
        ):
            if chunk.modality == "text" and chunk.text:
                text_parts.append(chunk.text)
            elif chunk.media_ref and image_ref is None:
                image_ref = chunk.media_ref

    payload = {
        "id": wire_id,
        "title": item.title,
        "text": "\n\n".join(text_parts),
        "link": item.link,
        "image": image_ref,
        "group": None,
        "datasetId": item.dataset_id,
        "thumbnail_url": image_ref,
    }
    return payload, item.dataset_id
