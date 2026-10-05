"""Delete-path parity (Phase 4): purge every v2 row for a dataset.

``dataset_id`` columns in the v2 schema are plain integers BY DESIGN (no
FK into the legacy table), so deleting a legacy dataset row cascades
nothing here — both deletion legs (the app-server endpoint and the
processing-server ``remove_dataset.py``) call this explicitly. Deletes
run in dependency order via subquery-scoped statements (no expanded IN
lists — safe at any dataset size), inside the caller's transaction.
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    Chunk,
    ChunkEmbedding,
    ChunkSet,
    DatasetEvent,
    DatasetEventSeq,
    EmbeddingSpace,
    Item,
    ItemEmbedding,
    Job,
    MetadataField,
    Projection,
    ProjectionPoint,
    Source,
    SpaceAlignment,
    TopicSet,
)

logger = logging.getLogger(__name__)


def purge_v2_dataset(session: Session, dataset_id: int) -> dict:
    """Remove every v2 row belonging to ``dataset_id``. Idempotent; commits
    nothing (the caller owns the transaction). Returns per-table counts."""
    counts = {}

    item_ids = select(Item.id).where(Item.dataset_id == dataset_id)
    chunk_set_ids = select(ChunkSet.id).where(ChunkSet.item_id.in_(item_ids))
    chunk_ids = select(Chunk.id).where(Chunk.chunk_set_id.in_(chunk_set_ids))
    space_ids = select(EmbeddingSpace.id).where(
        EmbeddingSpace.dataset_id == dataset_id
    )
    projection_ids = select(Projection.id).where(
        Projection.dataset_id == dataset_id
    )

    counts["projection_point"] = (
        session.query(ProjectionPoint)
        .filter(ProjectionPoint.projection_id.in_(projection_ids))
        .delete(synchronize_session=False)
    )
    counts["projection"] = (
        session.query(Projection)
        .filter(Projection.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    counts["chunk_embedding"] = (
        session.query(ChunkEmbedding)
        .filter(ChunkEmbedding.chunk_id.in_(chunk_ids))
        .delete(synchronize_session=False)
    )
    counts["item_embedding"] = (
        session.query(ItemEmbedding)
        .filter(ItemEmbedding.item_id.in_(item_ids))
        .delete(synchronize_session=False)
    )
    counts["chunk"] = (
        session.query(Chunk)
        .filter(Chunk.chunk_set_id.in_(chunk_set_ids))
        .delete(synchronize_session=False)
    )
    counts["chunk_set"] = (
        session.query(ChunkSet)
        .filter(ChunkSet.item_id.in_(item_ids))
        .delete(synchronize_session=False)
    )
    # P5 topic plane: topic_node and topic_member cascade from topic_set at
    # the DB level (v2-internal FKs, ondelete=CASCADE), and
    # item_topic_extraction cascades from item — only topic_set roots on the
    # FK-less dataset_id and needs an explicit delete.
    counts["topic_set"] = (
        session.query(TopicSet)
        .filter(TopicSet.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    counts["space_alignment"] = (
        session.query(SpaceAlignment)
        .filter(
            SpaceAlignment.space_a_id.in_(space_ids)
            | SpaceAlignment.space_b_id.in_(space_ids)
        )
        .delete(synchronize_session=False)
    )
    counts["metadata_field"] = (
        session.query(MetadataField)
        .filter(MetadataField.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    # item_version cascades from item at the DB level (v2-internal FK).
    counts["item"] = (
        session.query(Item)
        .filter(Item.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    counts["embedding_space"] = (
        session.query(EmbeddingSpace)
        .filter(EmbeddingSpace.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    counts["source"] = (
        session.query(Source)
        .filter(Source.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    counts["job"] = (
        session.query(Job)
        .filter(Job.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    counts["dataset_event"] = (
        session.query(DatasetEvent)
        .filter(DatasetEvent.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )
    counts["dataset_event_seq"] = (
        session.query(DatasetEventSeq)
        .filter(DatasetEventSeq.dataset_id == dataset_id)
        .delete(synchronize_session=False)
    )

    total = sum(counts.values())
    if total:
        logger.info(
            f"purged {total} v2 row(s) for dataset {dataset_id}: "
            + ", ".join(f"{k}={v}" for k, v in counts.items() if v)
        )
    return counts
