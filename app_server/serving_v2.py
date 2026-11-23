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

from sqlalchemy import func as sa_func
from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Chunk,
    ChunkSet,
    EmbeddingSpace,
    Item,
    ItemEmbedding,
    Job,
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


def thread_assignments(session: Session, dataset, item_ids: list) -> dict:
    """``{item_id: (thread_id, step, x, y)}`` for a mail landscape's thread
    members (``shared/analysis/threads.py``); empty, without a query, for
    every other dataset."""
    from shared.analysis.threads import thread_assignments as _assignments

    return _assignments(session, dataset, item_ids)


def _point_row(
    item: Item,
    x: float,
    y: float,
    group_col: Optional[str],
    cluster: Optional[tuple] = None,
    thread: Optional[tuple] = None,
) -> dict:
    """One legacy /data row. ``cluster`` is ``(index, label)`` from
    ``cluster_assignments`` — the item's topic in the dataset's cluster
    topic set — and feeds every cluster column the client reads, so both
    the HDBSCAN and the K-Means clustering views colour and list it.

    ``thread`` is ``(thread_id, step, x, y)`` from ``thread_assignments``
    (a mail landscape's conversations): the row's ``sisters`` becomes the
    thread, and a message after the thread's first is drawn where the
    conversation so far puts it."""
    wire_id = to_wire_id(item.id)
    sisters = thread_step = None
    if thread:
        sisters, thread_step = to_wire_id(thread[0]), thread[1]
        if thread[2] is not None and thread[3] is not None:
            x, y = thread[2], thread[3]
    group = None
    if group_col and item.item_metadata:
        group = item.item_metadata.get(group_col)
    cluster_index, cluster_label = cluster if cluster else (None, None)
    return {
        "id": wire_id,
        "x": float(x),
        "y": float(y),
        "title": item.title,
        "group": group,
        "date": item.event_date.isoformat() if item.event_date else None,
        "cluster_topic": cluster_label,
        "cluster": cluster_index,
        "hdbscan_cluster": cluster_index,
        "kmeans_cluster_topic": cluster_label,
        "hdbscan_cluster_topic": cluster_label,
        "sisters": sisters,
        "thread_step": thread_step,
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
    rows = q.all()
    ids = [item.id for item, _, _ in rows]
    clusters = cluster_assignments(session, dataset.id, ids)
    threads = thread_assignments(session, dataset, ids)
    return [
        _point_row(item, x, y, group_col, clusters.get(item.id), threads.get(item.id))
        for item, x, y in rows
    ]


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
    overview, overview_clusters = _overview(session, dataset, projection.id)
    return {
        "x_min": x_min, "x_max": x_max, "y_min": y_min, "y_max": y_max,
        "centroid_x": avg_x, "centroid_y": avg_y,
        "median_x": median_x, "median_y": median_y, "total": total,
        "overview": overview, "overview_clusters": overview_clusters,
        # No gapless stream key on v2 (unit ids are sparse), so the client
        # keeps offset paging here.
        "stream_key": "id", "stream_max": None,
    }


OVERVIEW_LIMIT = 1000
OVERVIEW_CLUSTER_CAP = 2000


def _overview(session: Session, dataset, projection_id: int) -> tuple:
    """The first-paint overview: the first ``OVERVIEW_LIMIT`` points in the
    /data stream order (unit id) as ``[wire_id, x, y, c]``, ``c`` indexing a
    list of distinct cluster records with the keys a streamed row carries —
    so placeholders take their cluster colour at once (the legacy
    ``build_overview(with_clusters=True)`` contract)."""
    rows = (
        session.query(ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y)
        .join(Item, Item.id == ProjectionPoint.unit_id)
        .filter(ProjectionPoint.projection_id == projection_id, Item.lifecycle == "active")
        .order_by(ProjectionPoint.unit_id)
        .limit(OVERVIEW_LIMIT)
        .all()
    )
    dataset_id = dataset.id
    clusters = cluster_assignments(session, dataset_id, [r[0] for r in rows])
    # A thread member is previewed where its streamed row will draw it.
    threads = thread_assignments(session, dataset, [r[0] for r in rows])
    records, index_of, points = [], {}, []
    for unit_id, x, y in rows:
        placed = threads.get(unit_id)
        if placed and placed[2] is not None and placed[3] is not None:
            x, y = placed[2], placed[3]
        sig = clusters.get(unit_id)
        c = index_of.get(sig)
        if c is None:
            if len(records) >= OVERVIEW_CLUSTER_CAP:
                points.append([to_wire_id(unit_id), float(x), float(y), None])
                continue
            index, label = sig if sig else (None, None)
            c = len(records)
            index_of[sig] = c
            records.append({
                "cluster": index,
                "hdbscan_cluster": index,
                "cluster_topic": label,
                "kmeans_cluster_topic": label,
                "hdbscan_cluster_topic": label,
            })
        points.append([to_wire_id(unit_id), float(x), float(y), c])
    return points, records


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
            .filter(TopicNode.topic_set_id == ts.id, TopicNode.level == _label_level(session, ts))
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


def _label_level(session: Session, topic_set: TopicSet) -> int:
    """The level whose nodes play the legacy "topic" / "cluster" role for a
    set. Bottom-up and user sets: the leaves (level 0; internal nodes are
    the depth tree's umbrellas and hold no members of their own). Top-down
    sets: the COARSEST layer — the HDBSCAN clusters the legacy stage
    coloured by and listed in /topics; the finer layers are its
    sub-clusters, served as zoom-band labels by /cluster-labels. Every
    top-down node carries its complete membership, so counts are direct."""
    if topic_set.producer != "top_down":
        return 0
    top = (
        session.query(sa_func.max(TopicNode.level))
        .filter(TopicNode.topic_set_id == topic_set.id)
        .scalar()
    )
    return int(top or 0)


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


# ─────────────────────────────────────────────────────────────────────
# Viewer parity (ADR-078 follow-up): the endpoints the dataset page and
# the home screen call that used to read only legacy tables.
# ─────────────────────────────────────────────────────────────────────

def active_item_counts(session: Session, dataset_ids: list) -> dict:
    """``{dataset_id: active item count}`` for the given v2 datasets — the
    home tile's point count (the legacy list counts ``object`` rows, which
    a v2 dataset never has)."""
    if not dataset_ids:
        return {}
    from sqlalchemy import func

    rows = (
        session.query(Item.dataset_id, func.count(Item.id))
        .filter(Item.dataset_id.in_(list(dataset_ids)), Item.lifecycle == "active")
        .group_by(Item.dataset_id)
        .all()
    )
    return {int(did): int(n) for did, n in rows}


def _primary_space(session: Session, dataset_id: int) -> Optional[EmbeddingSpace]:
    return (
        session.query(EmbeddingSpace)
        .filter(
            EmbeddingSpace.dataset_id == dataset_id,
            EmbeddingSpace.is_primary.is_(True),
        )
        .first()
    )


def project_query(session: Session, dataset_id: int, query: str) -> list:
    """The search bar's contract — ``[x, y]`` for a free-text query in the
    promoted layout — for a v2 dataset. The query is embedded with the
    dataset's FROZEN space (never the deployment default) and placed with
    the promoted projection's persisted model, exactly as a new item would
    be (``project_transform``); when that model cannot be applied (UMAP
    pickle unavailable, unknown method) the fallback is the legacy k-NN
    rule: a softmax-weighted average of the ten nearest items' positions.

    Raises ``V2SearchNotReady`` when there is no frozen space or no promoted
    layout yet."""
    import math as _math

    space = _primary_space(session, dataset_id)
    if space is None or not space.dims:
        raise V2SearchNotReady(f"dataset {dataset_id} has no frozen primary embedding space")
    projection = _promoted_projection(session, dataset_id)
    if projection is None:
        raise V2SearchNotReady(f"dataset {dataset_id} has no promoted layout yet")

    from shared.ingest import steps

    vector = [float(v) for v in steps._embed_texts(space, [query])[0]]
    if len(vector) != space.dims:
        raise ValueError(
            f"query embedding dims {len(vector)} do not match the space "
            f"signature ({space.dims}) — provider drift"
        )

    try:
        from shared.analysis import projection as _proj

        if projection.method == "pca" and projection.model_blob:
            x, y = _proj._pca_transform(projection.model_blob, [vector])[0]
            return [float(x), float(y)]
        if projection.method == "umap" and projection.model_ref:
            reducer = _proj._load_umap_model(projection.model_ref)
            x, y = reducer.transform([vector])[0]
            return [float(x), float(y)]
    except Exception as exc:  # pragma: no cover - exercised by the fallback test
        logger.warning(
            f"[search] v2 projection {projection.id} ({projection.method}) could not "
            f"place the query ({exc}); falling back to k-NN projection"
        )

    # k-NN fallback: nearest items by cosine, softmax-weighted positions.
    rows = search_items(session, dataset_id, query, k=10)
    if not rows:
        raise V2SearchNotReady(f"dataset {dataset_id} has no embedded items to project against")
    coords = {
        p.unit_id: (p.x, p.y)
        for p in session.query(ProjectionPoint)
        .filter(
            ProjectionPoint.projection_id == projection.id,
            ProjectionPoint.unit_id.in_([r["item_id"] for r in rows]),
        )
        .all()
    }
    placed = [(r["score"], coords[r["item_id"]]) for r in rows if r["item_id"] in coords]
    if not placed:
        raise V2SearchNotReady(f"dataset {dataset_id} has no placed items to project against")
    top = max(sc for sc, _ in placed)
    weights = [_math.exp(sc - top) for sc, _ in placed]
    total = sum(weights) or 1.0
    x = sum(w * xy[0] for w, (_, xy) in zip(weights, placed)) / total
    y = sum(w * xy[1] for w, (_, xy) in zip(weights, placed)) / total
    return [float(x), float(y)]


# ── clusters: the topic set that colours the map ─────────────────────

def cluster_topic_set(session: Session, dataset_id: int) -> Optional[TopicSet]:
    """The topic set whose membership plays the legacy cluster role: the
    top-down producer when it has a ready set (one leaf per item, built
    from the mid-dimensional clustering — the analogue of HDBSCAN /
    K-Means labels), else the bottom-up producer's."""
    ready = {ts.producer: ts for ts in _ready_topic_sets(session, dataset_id)}
    return ready.get("top_down") or ready.get("bottom_up")


def _cluster_nodes(session: Session, topic_set: TopicSet) -> list:
    """Every node of the set, leaves (level 0) first, each by rank — the
    order that gives a stable small cluster index per node."""
    return (
        session.query(TopicNode)
        .filter(TopicNode.topic_set_id == topic_set.id)
        .order_by(TopicNode.level, TopicNode.rank, TopicNode.id)
        .all()
    )


def cluster_assignments(session: Session, dataset_id: int, item_ids: list) -> dict:
    """``{item_id: (cluster_index, cluster_label)}`` for the given items from
    the dataset's cluster topic set — a per-page join (O(page)), never a
    whole-dataset scan. An item with several bottom-up memberships takes
    its strongest (highest weight, then lowest rank). Items with no
    membership are absent (the client colours them as outliers)."""
    if not item_ids:
        return {}
    topic_set = cluster_topic_set(session, dataset_id)
    if topic_set is None:
        return {}
    label_level = _label_level(session, topic_set)
    leaves = [n for n in _cluster_nodes(session, topic_set) if n.level == label_level]
    if not leaves:
        return {}
    index_of = {n.id: i for i, n in enumerate(leaves)}
    label_of = {n.id: n.canonical_text for n in leaves}
    rank_of = {n.id: (n.rank if n.rank is not None else i) for i, n in enumerate(leaves)}

    best: dict = {}
    ids = list(item_ids)
    for start in range(0, len(ids), 5000):
        batch = ids[start : start + 5000]
        for unit_id, topic_id, weight in (
            session.query(TopicMember.unit_id, TopicMember.topic_id, TopicMember.weight)
            .filter(TopicMember.unit_id.in_(batch), TopicMember.topic_id.in_(list(index_of)))
            .all()
        ):
            key = (-(weight or 0.0), rank_of[topic_id], topic_id)
            if unit_id not in best or key < best[unit_id][0]:
                best[unit_id] = (key, topic_id)
    return {uid: (index_of[tid], label_of[tid]) for uid, (_, tid) in best.items()}


def get_cluster_labels(session: Session, dataset, method: Optional[str] = None) -> list:
    """Legacy /cluster-labels rows from the dataset's cluster topic set.

    The legacy hierarchy counts DOWN from the coarsest level (0) to finer
    sub-clusters; the v2 tree counts UP from the leaves (level 0) to the
    root, so levels are inverted here and an internal node's members are
    the union of its subtree's. ``clustering_method`` echoes the method
    the client asked for (it filters on it; v2 has one producer).
    ``member_object_ids`` are wire ids, as every v2 id on the wire is."""
    topic_set = cluster_topic_set(session, dataset.id)
    if topic_set is None:
        return []
    nodes = _cluster_nodes(session, topic_set)
    if not nodes:
        return []
    max_level = max(n.level for n in nodes)
    by_id = {n.id: n for n in nodes}
    children: dict = {}
    for n in nodes:
        if n.parent_id is not None:
            children.setdefault(n.parent_id, []).append(n.id)

    direct_members: dict = {}
    node_ids = [n.id for n in nodes]
    for start in range(0, len(node_ids), 5000):
        for topic_id, unit_id in (
            session.query(TopicMember.topic_id, TopicMember.unit_id)
            .join(Item, Item.id == TopicMember.unit_id)
            .filter(
                TopicMember.topic_id.in_(node_ids[start : start + 5000]),
                Item.lifecycle == "active",
            )
            .all()
        ):
            direct_members.setdefault(topic_id, set()).add(unit_id)

    members_cache: dict = {}

    def _members(node_id: int) -> set:
        if node_id in members_cache:
            return members_cache[node_id]
        acc = set(direct_members.get(node_id, ()))
        for child in children.get(node_id, ()):
            acc |= _members(child)
        members_cache[node_id] = acc
        return acc

    # The cluster index counts the nodes of the colouring layer (the
    # coarsest for top-down, the leaves otherwise) in their stable order,
    # matching the index cluster_assignments stamps on /data rows.
    label_level = _label_level(session, topic_set)
    leaves = [n for n in nodes if n.level == label_level]
    cluster_index = {n.id: i for i, n in enumerate(leaves)}
    wire_method = method or "hdbscan"
    rows = []
    for n in nodes:
        member_ids = sorted(_members(n.id))
        if not member_ids:
            continue
        rows.append({
            "id": to_wire_id(n.id),
            "clustering_method": wire_method,
            "hierarchy_level": max_level - n.level,
            "cluster_id": cluster_index.get(n.id, to_wire_id(n.id)),
            "parent_label_id": to_wire_id(n.parent_id) if n.parent_id else None,
            "label": n.canonical_text,
            "member_count": len(member_ids),
            "centroid_x": n.anchor_x,
            "centroid_y": n.anchor_y,
            "member_object_ids": [to_wire_id(u) for u in member_ids],
        })
    rows.sort(key=lambda r: (r["hierarchy_level"], r["cluster_id"]))
    return rows


# ── texts, vectors, links ────────────────────────────────────────────

def get_item_texts(session: Session, wire_ids: list, max_chars: Optional[int] = None) -> list:
    """``[(wire_id, text)]`` for active items — the current chunk set's text
    chunks reassembled by ordinal (what /summarize and the agent feed the
    model), optionally truncated per item."""
    item_ids = [from_wire_id(w) for w in wire_ids if is_v2_wire_id(w)]
    if not item_ids:
        return []
    from sqlalchemy import and_

    rows = (
        session.query(Item.id, Chunk.text)
        .join(ChunkSet, and_(ChunkSet.item_id == Item.id, ChunkSet.item_version == Item.version))
        .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
        .filter(Item.id.in_(item_ids), Item.lifecycle == "active", Chunk.modality == "text")
        .order_by(Item.id, ChunkSet.id.desc(), Chunk.ordinal)
        .all()
    )
    parts: dict = {}
    for item_id, text in rows:
        if text:
            parts.setdefault(item_id, []).append(text)
    out = []
    for item_id in item_ids:
        if item_id in parts:
            text = "\n\n".join(parts[item_id])
            out.append((to_wire_id(item_id), text[:max_chars] if max_chars else text))
    return out


# Metadata keys a card may show (the Apple Mail source's own, ADR-082).
ITEM_CARD_METADATA_KEYS = ("sender", "attachments", "read", "flagged")
ITEM_CARD_MAX_IDS = 200
ITEM_CARD_SNIPPET_CHARS = 280
ITEM_CARD_LEAD_CHARS = 2000


def card_snippet(title: Optional[str], text: Optional[str], limit: int = ITEM_CARD_SNIPPET_CHARS) -> str:
    """The lead of an item's text for a card: the title is dropped when the
    text opens with it (a mail item's text is ``subject + body``), whitespace
    is collapsed and the result is clipped. Pure."""
    body = (text or "").strip()
    head = (title or "").strip()
    # An item's text may open with its title more than once (a title chunk,
    # then a mail body that starts with the subject).
    while head and body.startswith(head):
        body = body[len(head):].lstrip()
    body = " ".join(body.split())
    return body[:limit]


def item_cards(session: Session, dataset_id: int, wire_ids: list) -> list:
    """What the map needs to draw a card for each of a handful of items
    (ADR-082 addendum, the cards a mail landscape draws for the messages in
    view): ``[{id, title, date, snippet, sender?, attachments?, read?,
    flagged?}]`` for the dataset's ACTIVE items among ``wire_ids`` (at most
    ``ITEM_CARD_MAX_IDS``; ids of another dataset are dropped)."""
    item_ids = [from_wire_id(w) for w in wire_ids if isinstance(w, int) and is_v2_wire_id(w)]
    item_ids = list(dict.fromkeys(item_ids))[:ITEM_CARD_MAX_IDS]
    if not item_ids:
        return []
    items = (
        session.query(Item.id, Item.title, Item.event_date, Item.item_metadata)
        .filter(
            Item.id.in_(item_ids),
            Item.dataset_id == dataset_id,
            Item.lifecycle == "active",
        )
        .all()
    )
    # The whole text's head, not the first chunk: chunk 0 can be the title
    # alone, which would leave every card without its lines.
    leads = {
        from_wire_id(wire_id): text
        for wire_id, text in get_item_texts(
            session, [to_wire_id(row[0]) for row in items], max_chars=ITEM_CARD_LEAD_CHARS
        )
    }
    by_id = {}
    for item_id, title, event_date, metadata in items:
        card = {
            "id": to_wire_id(item_id),
            "title": title or "",
            "date": event_date.isoformat() if event_date is not None else None,
            "snippet": card_snippet(title, leads.get(item_id)),
        }
        for key in ITEM_CARD_METADATA_KEYS:
            value = (metadata or {}).get(key)
            if value not in (None, ""):
                card[key] = value
        by_id[item_id] = card
    return [by_id[i] for i in item_ids if i in by_id]


def get_item_embeddings(session: Session, dataset_id: int, wire_ids: list) -> list:
    """``[{"object_id": wire_id, "embedding": [...]}]`` from the primary
    space — the list view's /object-embeddings shape."""
    item_ids = [from_wire_id(w) for w in wire_ids if is_v2_wire_id(w)]
    space = _primary_space(session, dataset_id)
    if not item_ids or space is None:
        return []
    rows = (
        session.query(ItemEmbedding.item_id, ItemEmbedding.vector)
        .join(Item, Item.id == ItemEmbedding.item_id)
        .filter(
            ItemEmbedding.space_id == space.id,
            ItemEmbedding.item_id.in_(item_ids),
            Item.dataset_id == dataset_id,
            Item.lifecycle == "active",
        )
        .all()
    )
    return [
        {"object_id": to_wire_id(item_id), "embedding": [float(v) for v in vector]}
        for item_id, vector in rows
    ]


def get_item_link(session: Session, dataset_id: int, wire_id: int) -> Optional[str]:
    """The active item's link (an http(s) URL or a ``file://`` path for
    locally watched folders), or None when the item is not this dataset's."""
    if not is_v2_wire_id(wire_id):
        return None
    item = session.get(Item, from_wire_id(wire_id))
    if item is None or item.dataset_id != dataset_id or item.lifecycle != "active":
        return None
    return item.link or None


# ── progress from the job table ──────────────────────────────────────

# Stage ladder for the home tile: (step, label, job kinds, unit). The
# progress endpoint reports the earliest stage that still has work.
V2_PROGRESS_STAGES = (
    (1, "Collecting", ("source_sync", "generate_collect", "reingest", "migrate_dataset"), "batches"),
    (2, "Preparing", ("parse",), "items"),
    (3, "Chunking", ("chunk",), "items"),
    (4, "Embedding", ("embed",), "items"),
    (5, "Aggregating", ("item_embed",), "items"),
    (6, "Laying out", ("project_fit", "project_transform", "project_refit"), "layouts"),
    (7, "Labelling", ("topics_update", "topics_top_down", "topics_rebuild"), "topic sets"),
    (8, "Finalizing", ("finalize_ingest", "migrate_finalize"), "steps"),
)
V2_PROGRESS_TOTAL_STEPS = len(V2_PROGRESS_STAGES)


def thumbnails_pending(session: Session, dataset_id: int) -> bool:
    """True while a ``thumbnails_v2`` job for the dataset is queued or running.

    The v2 thumbnail step runs AFTER the dataset is marked complete (it is
    deliberately not a ``finalize_ingest`` dependency), so the atlas the map
    asks for on open may not exist yet, or is about to be repacked. The
    ``/atlas`` endpoint reports this and the client keeps polling while it is
    true (``Visualization/hooks/useAtlas.ts``). Any database error (no job
    table on a legacy-only schema, a connection hiccup) reads as "not
    pending": the map then does the one-shot fetch it always did."""
    from shared.database.v2.models import Job

    try:
        row = (
            session.query(Job.id)
            .filter(
                Job.dataset_id == dataset_id,
                Job.kind == "thumbnails_v2",
                Job.state.in_(("queued", "running")),
            )
            .first()
        )
    except Exception as exc:  # noqa: BLE001 — a probe, never a failure
        logger.debug(f"thumbnails_pending({dataset_id}) failed: {exc}")
        try:
            session.rollback()
        except Exception:
            pass
        return False
    return row is not None


def missing_topics_warning(session: Session, dataset) -> Optional[str]:
    """A complete dataset whose selected topic producer(s) have no ``ready``
    set, although it has items to label: the map draws no labels and
    "Color by: Cluster" paints every point grey, while status says
    complete. Names the producer(s) and the root job failure when one is
    recorded, so the tile / API does not read as a plain success."""
    from shared.ingest.engine import resolve_topic_modes
    from shared.jobs.status import root_failure

    settings = getattr(dataset, "settings", None) or {}
    missing = []
    for producer in resolve_topic_modes(settings):
        ready = (
            session.query(TopicSet.id)
            .filter(
                TopicSet.dataset_id == dataset.id,
                TopicSet.producer == producer,
                TopicSet.state == "ready",
            )
            .first()
        )
        if ready is None:
            missing.append(producer)
    if not missing:
        return None
    # Topic builds need at least two embedded items; a one-item dataset
    # legitimately has none.
    if (
        session.query(Item.id)
        .filter(Item.dataset_id == dataset.id, Item.lifecycle == "active")
        .limit(2)
        .count()
        < 2
    ):
        return None
    names = " / ".join(p.replace("_", "-") for p in missing)
    text = f"no {names} topics were built"
    failure = root_failure(session, dataset.id)
    if failure:
        text += f" ({failure['kind']} failed: {failure['error']})"
    return text + "; reprocess the dataset to rebuild them"


def progress_percent(totals: dict) -> int:
    """Done jobs over all live jobs, in percent — and never 100 while any
    job is queued or running. A mailbox-sized build is ~100,000 per-item
    jobs followed by three long ones (labelling alone runs for hours), so
    the plain ratio rounds to 100 with the build far from over, and the
    home screen reads ``progress == 100`` as "finished": it reloaded the
    dataset list on every poll, flickering between the loading line and
    the tiles for as long as labelling ran."""
    active = totals.get("queued", 0) + totals.get("running", 0)
    considered = active + totals.get("done", 0)
    if not considered:
        return 0
    percent = int(round(100.0 * totals.get("done", 0) / considered))
    return min(percent, 99) if active else percent


def get_progress(session: Session, dataset) -> dict:
    """The home tile's /progress document for a v2 dataset, read from the
    job table instead of the legacy processor's in-memory map (which never
    has an entry for a v2 build): ``step`` / ``total_steps`` / ``progress``
    (done jobs over all of this dataset's jobs, in percent) / ``message``
    (the earliest stage with queued or running work, with its counts), plus
    ``engine`` and the raw ``jobs`` totals. A complete dataset reports the
    last step at 100 %; an errored one names the root failure; a processing
    dataset with no active job at all says that a job worker is missing
    (``LATENTLAB_JOB_WORKERS=0``), which is the one state a person must fix
    by hand."""
    from sqlalchemy import func

    rows = (
        session.query(Job.kind, Job.state, func.count(Job.id))
        .filter(Job.dataset_id == dataset.id)
        .group_by(Job.kind, Job.state)
        .all()
    )
    per_kind: dict = {}
    totals = {"queued": 0, "running": 0, "done": 0, "failed": 0}
    for kind, state, n in rows:
        per_kind.setdefault(kind, {})[state] = int(n)
        if state in totals:
            totals[state] += int(n)
    percent = progress_percent(totals)

    status = getattr(dataset, "status", None)
    base = {"total_steps": V2_PROGRESS_TOTAL_STEPS, "engine": "v2", "jobs": totals}
    if status == "complete":
        warning = missing_topics_warning(session, dataset)
        if warning:
            return {
                **base,
                "step": V2_PROGRESS_TOTAL_STEPS,
                "progress": 100,
                "message": f"Complete, but {warning}",
                "warnings": [warning],
            }
        return {**base, "step": V2_PROGRESS_TOTAL_STEPS, "progress": 100, "message": "Complete"}
    if status == "error":
        from shared.jobs.status import root_failure

        failure = root_failure(session, dataset.id)
        message = "Processing failed"
        if failure:
            message = f"Processing failed in {failure['kind']}: {failure['error']}"
        return {**base, "step": 0, "progress": percent, "message": message}

    for step, label, kinds, unit in V2_PROGRESS_STAGES:
        active = sum(per_kind.get(k, {}).get(s, 0) for k in kinds for s in ("queued", "running"))
        if not active:
            continue
        done = sum(per_kind.get(k, {}).get("done", 0) for k in kinds)
        message = f"{label} · {done}/{done + active} {unit}"
        if per_kind.get("topics_top_down", {}).get("running") and "topics_top_down" in kinds:
            clusters = labelling_progress(session, dataset.id)
            if clusters:
                message = f"{label} · {clusters[0]}/{clusters[1]} clusters"
        return {**base, "step": step, "progress": percent, "message": message}
    if totals["queued"] or totals["running"]:
        return {**base, "step": 1, "progress": percent, "message": "Processing"}
    return {
        **base,
        "step": 0,
        "progress": percent,
        "message": (
            "Waiting for a job worker (no v2 job is queued or running; is "
            "LATENTLAB_JOB_WORKERS > 0 on the processing server?)"
        ),
    }


def labelling_progress(session: Session, dataset_id: int) -> Optional[tuple]:
    """``(labelled, total)`` clusters of the top-down set being built, or None.

    The top-down build is ONE job that labels every node of the tree with a
    chat call each — hours on a local model — so the job count alone reads
    "0/1 topic sets" from the first label to the last, which looks hung. The
    build commits each node and stamps the tree size in ``params["nodes"]``.
    Never raises: any error reads as "no detail"."""
    from sqlalchemy import func

    try:
        topic_set = (
            session.query(TopicSet)
            .filter(
                TopicSet.dataset_id == dataset_id,
                TopicSet.producer == "top_down",
                TopicSet.state == "building",
            )
            .order_by(TopicSet.id.desc())
            .first()
        )
        if topic_set is None:
            return None
        total = int((topic_set.params or {}).get("nodes") or 0)
        if total <= 0:
            return None
        labelled = (
            session.query(func.count(TopicNode.id))
            .filter(TopicNode.topic_set_id == topic_set.id)
            .scalar()
        )
        return min(int(labelled or 0), total), total
    except Exception:
        try:
            session.rollback()
        except Exception:
            pass
        return None


# ─────────────────────────────────────────────────────────────────────
# Phases H–J: Organized Grid, semantic axes / timeseries, overlays
# ─────────────────────────────────────────────────────────────────────

def _iter_item_vectors(session: Session, dataset_id: int, space_id: int, page: int = 2000):
    """Yield ``(item, vector)`` for the dataset's active items that have a
    vector in ``space_id``, keyset-paged by item id (never one statement
    over the whole dataset — pg8000 has no server-side cursor)."""
    last = 0
    while True:
        # Two entities, not (entity, list column): SQLAlchemy uniquifies rows
        # that carry an ORM entity, and a bare vector column (a Python list)
        # is unhashable.
        rows = (
            session.query(Item, ItemEmbedding)
            .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
            .filter(
                Item.dataset_id == dataset_id,
                Item.lifecycle == "active",
                ItemEmbedding.space_id == space_id,
                Item.id > last,
            )
            .order_by(Item.id)
            .limit(page)
            .all()
        )
        if not rows:
            return
        for item, emb in rows:
            yield item, emb.vector
        last = rows[-1][0].id


def _embed_words(session: Session, dataset_id: int, words: list) -> list:
    """Embed free text in the dataset's FROZEN space (the words must share
    the items' space for cosine to mean anything)."""
    space = _primary_space(session, dataset_id)
    if space is None or not space.dims:
        raise V2SearchNotReady(f"dataset {dataset_id} has no frozen primary embedding space")
    from shared.ingest import steps

    vectors = steps._embed_texts(space, list(words))
    return space, [[float(v) for v in vec] for vec in vectors]


def _group_of(item: Item, group_col: Optional[str]):
    if group_col and item.item_metadata:
        return item.item_metadata.get(group_col)
    return None


def semantic_axes(session: Session, dataset, word_x: str, word_y: str) -> list:
    """Legacy /manipulate rows for a v2 dataset: each item placed at the
    cosine similarities of its vector to the axis words (the same sign and
    scale conventions as the legacy handler: y is negated, a lone x axis is
    scaled by 100 and mirrored onto y, a lone y axis is mirrored onto x)."""
    import numpy as np

    words = [w for w in (word_x, word_y) if w]
    if not words:
        raise ValueError("Both words cannot be empty")
    space, vectors = _embed_words(session, dataset.id, words)
    axes = dict(zip(words, vectors))
    ax = np.asarray(axes[word_x], dtype=float) if word_x else None
    ay = np.asarray(axes[word_y], dtype=float) if word_y else None
    if ax is not None:
        ax = ax / (np.linalg.norm(ax) or 1.0)
    if ay is not None:
        ay = ay / (np.linalg.norm(ay) or 1.0)
    group_col = _group_column(session, dataset.id)
    rows = []
    for item, vector in _iter_item_vectors(session, dataset.id, space.id):
        v = np.asarray(vector, dtype=float)
        v = v / (np.linalg.norm(v) or 1.0)
        if ax is not None and ay is not None:
            x, y = float(v @ ax), -float(v @ ay)
        elif ax is not None:
            x = float(v @ ax) * 100
            y = -x
        else:
            y = -float(v @ ay)
            x = -y
        rows.append({
            "object_id": to_wire_id(item.id),
            "x": x,
            "y": y,
            "title": item.title,
            "group": _group_of(item, group_col),
            "date": item.event_date,
        })
    return rows


def timeseries(session: Session, dataset, term: str, time_window: str) -> list:
    """Legacy /timeseries rows for a v2 dataset: x = year (or fractional
    year by month), y = -cosine(item, term); undated items are skipped."""
    import numpy as np

    space, (term_vec,) = _embed_words(session, dataset.id, [term])
    t = np.asarray(term_vec, dtype=float)
    t = t / (np.linalg.norm(t) or 1.0)
    group_col = _group_column(session, dataset.id)
    rows = []
    for item, vector in _iter_item_vectors(session, dataset.id, space.id):
        if item.event_date is None:
            continue
        v = np.asarray(vector, dtype=float)
        v = v / (np.linalg.norm(v) or 1.0)
        d = item.event_date
        time_group = str(d.year) if time_window == "years" else d.year + (d.month - 1) / 12
        rows.append({
            "object_id": to_wire_id(item.id),
            "x": time_group,
            "y": -float(v @ t),
            "title": item.title,
            "group": _group_of(item, group_col),
            "date": d,
            "dataset_id": item.dataset_id,
        })
    return rows


class OverlaySkipped(RuntimeError):
    """A comparative overlay that cannot be placed in the base layout."""


def _project_vectors(projection: Projection, vectors: list) -> list:
    from shared.analysis import projection as _proj

    if projection.method == "pca" and projection.model_blob:
        return _proj._pca_transform(projection.model_blob, vectors)
    if projection.method == "umap" and projection.model_ref:
        reducer = _proj._load_umap_model(projection.model_ref)
        return [[float(x), float(y)] for x, y in reducer.transform(vectors)]
    raise OverlaySkipped(f"projection {projection.id} ({projection.method}) has no usable model")


def overlay_rows(session: Session, base_dataset, addl_dataset) -> list:
    """Legacy /data rows for a comparative overlay on a v2 BASE dataset: the
    overlay's vectors — a v2 dataset's item embeddings or a legacy dataset's
    object embeddings — placed with the base's promoted projection model,
    which is only meaningful when both were embedded in the same space
    (same provider, model and dims; otherwise ``OverlaySkipped``). Rows
    carry the overlay's own ids (wire ids for v2 items, object ids for
    legacy objects) and ``dataset_id``, so the client colours them as that
    dataset; a v2 overlay also brings its own cluster fields."""
    base_space = _primary_space(session, base_dataset.id)
    projection = _promoted_projection(session, base_dataset.id)
    if base_space is None or not base_space.dims or projection is None:
        raise OverlaySkipped(f"base dataset {base_dataset.id} has no frozen space or promoted layout")

    if is_v2_dataset(addl_dataset):
        space = _primary_space(session, addl_dataset.id)
        if space is None or not space.dims:
            raise OverlaySkipped(f"overlay dataset {addl_dataset.id} has no frozen space")
        if (space.provider, space.model, int(space.dims)) != (
            base_space.provider, base_space.model, int(base_space.dims)
        ):
            raise OverlaySkipped(
                f"overlay dataset {addl_dataset.id} was embedded with "
                f"{space.provider}/{space.model} ({space.dims}d); the base uses "
                f"{base_space.provider}/{base_space.model} ({base_space.dims}d)"
            )
        if (space.task_type or None) != (base_space.task_type or None):
            # Same model, different text task (one of them embeds its texts
            # with the paired-lane alignment prefix): not the same space.
            raise OverlaySkipped(
                f"overlay dataset {addl_dataset.id} embeds text as "
                f"{space.task_type or 'plain'}; the base as "
                f"{base_space.task_type or 'plain'}"
            )
        group_col = _group_column(session, addl_dataset.id)
        items, vectors = [], []
        for item, vector in _iter_item_vectors(session, addl_dataset.id, space.id):
            items.append(item)
            vectors.append([float(v) for v in vector])
        if not items:
            return []
        coords = _project_vectors(projection, vectors)
        clusters = cluster_assignments(session, addl_dataset.id, [it.id for it in items])
        return [
            _point_row(item, xy[0], xy[1], group_col, clusters.get(item.id))
            for item, xy in zip(items, coords)
        ]

    # Legacy overlay: object embeddings must match the base space's dims.
    from shared.database.database import Object

    settings = getattr(addl_dataset, "settings", None) or {}
    model = settings.get("embedding_model")
    if model and base_space.model and model != base_space.model:
        raise OverlaySkipped(
            f"overlay dataset {addl_dataset.id} was embedded with {model}; the base "
            f"uses {base_space.model}"
        )
    rows_out = []
    last = 0
    while True:
        page = (
            session.query(Object.id, Object.title, Object.group, Object.date, Object.embedding)
            .filter(Object.dataset_id == addl_dataset.id, Object.id > last)
            .order_by(Object.id)
            .limit(2000)
            .all()
        )
        if not page:
            break
        last = page[-1][0]
        keep = [r for r in page if r[4] and len(r[4]) == int(base_space.dims)]
        if len(keep) != len(page):
            raise OverlaySkipped(
                f"overlay dataset {addl_dataset.id} has {base_space.dims}d-incompatible embeddings"
            )
        coords = _project_vectors(projection, [[float(v) for v in r[4]] for r in keep])
        for (oid, title, group, date, _), xy in zip(keep, coords):
            rows_out.append({
                "id": oid, "x": float(xy[0]), "y": float(xy[1]), "title": title,
                "group": group, "date": date.isoformat() if date else None,
                "cluster_topic": None, "cluster": None, "hdbscan_cluster": None,
                "kmeans_cluster_topic": None, "hdbscan_cluster_topic": None,
                "sisters": None, "sister_points": [], "centroid_point": None,
                "dataset_id": addl_dataset.id, "object_id": oid, "reducer_id": None,
            })
    return rows_out


def grid_topic_assignment(
    session: Session,
    dataset,
    branching_factor: int,
    leaves_depth: int,
    removed_topics: set,
    added_topics: dict,
) -> tuple:
    """The Organized Grid's ``(assignment, hierarchy)`` for a v2 dataset
    (legacy: ``TopicTreeHierarchy`` over the topic table + an embedding
    argmax over every object). The tree is the same construction over the
    cluster topic set's leaves (ranked; node embeddings are comparable
    within one producer), and items are assigned by MEMBERSHIP: each item's
    cluster, mapped to the nearest tree leaf when its own node was folded
    out of the ``branching_factor``-wide tree. User-added topics appear in
    the hierarchy but collect no members (their text has no embedding in
    the producer's space). Ids on the wire are wire ids."""
    import numpy as np

    from shared.database.utils import TopicTreeHierarchy, TopicTreeNode

    topic_set = cluster_topic_set(session, dataset.id)
    if topic_set is None:
        return {}, {}
    leaves = [
        n for n in _cluster_nodes(session, topic_set)
        if n.level == 0 and n.embedding is not None and n.canonical_text
    ]
    if not leaves:
        return {}, {}

    class _Hierarchy(TopicTreeHierarchy):
        def getNewTopicNode(self, topic_text):  # no embedding in this space
            return TopicTreeNode(text=topic_text, embedding=None)

    hierarchy = _Hierarchy(dataset.id)
    hierarchy.root_node.children = [
        TopicTreeNode(n.id, n.canonical_text, [float(v) for v in n.embedding]) for n in leaves
    ]
    hierarchy.build_hierarchy_helper(hierarchy.root_node, branching_factor, leaves_depth)
    hierarchy.add_topics(added_topics or {})
    hierarchy.remove_topics(set(removed_topics or ()))
    hierarchy_dict = hierarchy.get_topic_hierarchy_dict(leaves_depth)
    # A small set (fewer clusters than the branching factor) has no nodes at
    # the requested depth; use the deepest level that has any, so a two-
    # cluster map still gets its two grids.
    tree_leaves: list = []
    for depth in range(leaves_depth, 0, -1):
        tree_leaves = [n for n in hierarchy.get_nodes_at_depth(depth) if n.embedding is not None]
        if tree_leaves:
            break
    if not tree_leaves:
        return {}, hierarchy_dict

    leaf_texts = [n.topic_text for n in tree_leaves]
    L = np.asarray([n.embedding for n in tree_leaves], dtype=float)
    L = L / (np.linalg.norm(L, axis=1, keepdims=True) + 1e-12)
    # Every cluster node → the tree leaf it lands in (itself when kept).
    target_of: dict = {}
    for n in leaves:
        if n.canonical_text in leaf_texts:
            target_of[n.canonical_text] = n.canonical_text
            continue
        v = np.asarray(n.embedding, dtype=float)
        v = v / (np.linalg.norm(v) + 1e-12)
        target_of[n.canonical_text] = leaf_texts[int(np.argmax(L @ v))]

    item_ids = [
        i for (i,) in session.query(Item.id)
        .filter(Item.dataset_id == dataset.id, Item.lifecycle == "active")
        .order_by(Item.id)
        .all()
    ]
    assignment: dict = {}
    for item_id, (_, label) in cluster_assignments(session, dataset.id, item_ids).items():
        target = target_of.get(label)
        if target is not None:
            assignment.setdefault(target, []).append(to_wire_id(item_id))
    for ids in assignment.values():
        ids.sort()
    return assignment, hierarchy_dict



# ─────────────────────────────────────────────────────────────────────
# Phase L/M/N bridges: a v2 overlay on a LEGACY base layout, concept
# projection variants, and chunked vector loads for the Convergence Lens.
# ─────────────────────────────────────────────────────────────────────


def load_legacy_reducer(reducer_id: int):
    """The pickled UMAP model behind a legacy ``Reducer`` row (object
    storage ``reducers/reducer_{id}.pkl``), or None when it is missing."""
    import pickle

    from shared.storage.operations import get_file

    blob = get_file(f"reducers/reducer_{reducer_id}.pkl")
    if blob is None:
        return None
    return pickle.loads(blob)


def legacy_overlay_rows(session: Session, base_dataset, reducer, addl_dataset, model=None) -> list:
    """Legacy /data rows for a v2 OVERLAY on a legacy BASE: the overlay's
    item vectors transformed by the base's reducer model — meaningful only
    when the overlay was embedded with the base's model (``OverlaySkipped``
    otherwise; a dims mismatch the reducer rejects is skipped the same
    way, never mis-plotted). Rows carry wire ids, the overlay's
    ``dataset_id``, its cluster fields and ``reducer_id`` of the base."""
    space = _primary_space(session, addl_dataset.id)
    if space is None or not space.dims:
        raise OverlaySkipped(f"overlay dataset {addl_dataset.id} has no frozen space")
    base_settings = getattr(base_dataset, "settings", None) or {}
    base_model = base_settings.get("embedding_model")
    if base_model and space.model and base_model != space.model:
        raise OverlaySkipped(
            f"overlay dataset {addl_dataset.id} was embedded with {space.model}; "
            f"the base uses {base_model}"
        )
    if model is None:
        model = load_legacy_reducer(reducer.id)
    if model is None:
        raise OverlaySkipped(f"base dataset {base_dataset.id} has no reducer model for reducer {reducer.id}")
    group_col = _group_column(session, addl_dataset.id)
    items, vectors = [], []
    for item, vector in _iter_item_vectors(session, addl_dataset.id, space.id):
        items.append(item)
        vectors.append([float(v) for v in vector])
    if not items:
        return []
    try:
        coords = model.transform(vectors)
    except Exception as exc:  # dims mismatch, degenerate model
        raise OverlaySkipped(
            f"overlay dataset {addl_dataset.id} ({space.dims}d) cannot be placed with "
            f"reducer {reducer.id}: {exc}"
        )
    clusters = cluster_assignments(session, addl_dataset.id, [it.id for it in items])
    rows = []
    for item, xy in zip(items, coords):
        row = _point_row(item, float(xy[0]), float(xy[1]), group_col, clusters.get(item.id))
        row["reducer_id"] = reducer.id
        rows.append(row)
    return rows


def item_vectors_by_wire_id(session: Session, dataset_id: int, wire_ids: list) -> dict:
    """``{wire_id: [floats]}`` from the primary space, IN-list paged (the
    Convergence Lens asks for every point of a dataset at once)."""
    space = _primary_space(session, dataset_id)
    if space is None:
        return {}
    item_ids = [from_wire_id(w) for w in wire_ids if is_v2_wire_id(w)]
    out: dict = {}
    for start in range(0, len(item_ids), 2000):
        rows = (
            session.query(ItemEmbedding.item_id, ItemEmbedding.vector)
            .filter(
                ItemEmbedding.space_id == space.id,
                ItemEmbedding.item_id.in_(item_ids[start:start + 2000]),
            )
            .all()
        )
        for item_id, vector in rows:
            if vector is not None:
                out[to_wire_id(item_id)] = [float(v) for v in vector]
    return out


def content_stamp(session: Session, dataset_id: int) -> str:
    """A cheap version stamp of a v2 dataset's active items (count, highest
    id, highest version) — what a live v2 dataset changes between syncs,
    so cached artifacts keyed on it go stale exactly when the points do."""
    from sqlalchemy import func

    count, max_id, max_version = (
        session.query(func.count(Item.id), func.max(Item.id), func.max(Item.version))
        .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active")
        .first()
    )
    return f"{count or 0}-{max_id or 0}-{max_version or 0}"


def variant_rows(session: Session, dataset, reducer_id: int) -> Optional[list]:
    """Legacy /data rows for a concept-projection VARIANT of a v2 dataset
    (``/data?reducer_id=``): the variant projection's points with the
    cluster fields the variant's own ``cluster_label`` rows assign (wire
    member ids). None when the reducer is not a variant of this dataset."""
    from shared.analysis import concepts_v2
    from shared.database.database import ClusterLabel

    projection = concepts_v2.variant_projection(session, dataset.id, reducer_id)
    if projection is None:
        return None
    points = concepts_v2.variant_points(session, projection.id)
    if not points:
        return []
    group_col = _group_column(session, dataset.id)
    assignment: dict = {}
    labels = (
        session.query(ClusterLabel)
        .filter(ClusterLabel.dataset_id == dataset.id, ClusterLabel.reducer_id == reducer_id)
        .all()
    )
    for label in labels:
        for wid in label.member_object_ids or []:
            assignment[int(wid)] = (int(label.cluster_id), label.label)
    rows = []
    item_ids = list(points)
    for start in range(0, len(item_ids), 2000):
        items = (
            session.query(Item)
            .filter(Item.id.in_(item_ids[start:start + 2000]), Item.lifecycle == "active")
            .order_by(Item.id)
            .all()
        )
        for item in items:
            x, y = points[item.id]
            cluster = assignment.get(to_wire_id(item.id), (-1, None))
            row = _point_row(item, x, y, group_col, cluster)
            row["reducer_id"] = reducer_id
            rows.append(row)
    return rows
