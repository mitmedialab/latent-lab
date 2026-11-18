"""Redesign v2 schema — content plane, embedding plane, execution plane.

Phase 1 of the backend redesign (see docs/adr/adr-068-redesign-p1-foundations.md
and the phased specification). These tables coexist with the legacy schema;
nothing in the legacy pipeline reads or writes them until Phase 2 flips new
datasets onto the new engine. ``dataset`` (legacy) remains the tenancy anchor —
every v2 row keys back to ``dataset.id``.

Deliberately its own DeclarativeBase: importing this module must never open a
database connection (the legacy ``shared.database.database`` connects at import
time). Alembic's env.py registers both metadatas.

``dataset_id`` columns are plain indexed integers, not DB-level foreign keys:
a cross-metadata FK to the legacy table can't be rendered by this metadata's
DDL, and a hard constraint into a table the redesign will eventually replace
would couple the planes the wrong way. Referential integrity to the legacy
anchor is an application concern (dataset deletion runs cleanup jobs);
v2-internal relationships keep real FKs with CASCADE.
"""

import datetime
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import ForeignKey, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, BIGINT, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .vector_type import Vector


class V2Base(DeclarativeBase):
    pass


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


# ─────────────────────────────────────────────────────────────────────
# Content plane
# ─────────────────────────────────────────────────────────────────────

class Source(V2Base):
    """A content deliverer. Every front door is a source — including one-shot
    uploads (`adapter_type='upload'`), so all ingestion goes through the same
    diff-by-content-hash loop."""

    __tablename__ = "source"

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(BIGINT, index=True)
    adapter_type: Mapped[str] = mapped_column(sa.String(32))
    config: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    cursor: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    auth_secret_ciphertext: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    webhook_secret: Mapped[Optional[str]] = mapped_column(sa.String(128), default=None)
    paused: Mapped[bool] = mapped_column(default=False)
    last_synced_at: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class Item(V2Base):
    """The document. Native identity = (source_id, native_id); content
    identity = content_hash. Modified content bumps version; renames relink."""

    __tablename__ = "item"
    __table_args__ = (
        UniqueConstraint("source_id", "native_id", name="uq_item_native"),
        Index("ix_item_dataset_hash", "dataset_id", "content_hash"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(BIGINT, index=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("source.id"), index=True)
    native_id: Mapped[str] = mapped_column(sa.Text)
    content_hash: Mapped[str] = mapped_column(sa.String(64))
    version: Mapped[int] = mapped_column(default=1)
    mime: Mapped[Optional[str]] = mapped_column(sa.String(255), default=None)
    modality: Mapped[str] = mapped_column(sa.String(16), default="text")
    title: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    link: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    event_date: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )
    item_metadata: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=None)
    raw_ref: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    lifecycle: Mapped[str] = mapped_column(sa.String(16), default="active")
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class ItemVersion(V2Base):
    """Content history + parse provenance (records *how* an item was parsed,
    making deployment-dependent parser output visible)."""

    __tablename__ = "item_version"
    __table_args__ = (
        UniqueConstraint("item_id", "version", name="uq_item_version"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    item_id: Mapped[int] = mapped_column(
        ForeignKey("item.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int]
    content_hash: Mapped[str] = mapped_column(sa.String(64))
    raw_ref: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    parser_id: Mapped[Optional[str]] = mapped_column(sa.String(64), default=None)
    parsed_ref: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class ChunkSet(V2Base):
    """(item version × chunking strategy). Multiple sets may coexist (D7);
    the dataset's default strategy decides which set analysis references."""

    __tablename__ = "chunk_set"
    __table_args__ = (
        Index("ix_chunk_set_item", "item_id", "item_version"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    item_id: Mapped[int] = mapped_column(
        ForeignKey("item.id", ondelete="CASCADE"), index=True
    )
    item_version: Mapped[int]
    strategy: Mapped[str] = mapped_column(sa.String(32))
    params: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    status: Mapped[str] = mapped_column(sa.String(16), default="active")
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class Chunk(V2Base):
    """Ordered, provenance-carrying unit of embedding. Reassembly is
    ``ORDER BY ordinal`` — never a heuristic. ``span`` carries char offsets /
    page / heading / line range / region / t_start-t_end (video/audio-ready);
    for multi-field items (tabular sources) it carries ``field`` — the source
    column this chunk was broken out of, making per-column embeddings
    addressable per row.

    ``content_hash`` is the chunk's own content identity (sha256 of its text
    or media bytes): it lets the embed step reuse vectors when only a sibling
    field of the same row changed, and dedupe identical field values across
    items (repeated boilerplate embeds once)."""

    __tablename__ = "chunk"
    __table_args__ = (
        UniqueConstraint("chunk_set_id", "ordinal", name="uq_chunk_ordinal"),
        Index("ix_chunk_content_hash", "content_hash"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    chunk_set_id: Mapped[int] = mapped_column(
        ForeignKey("chunk_set.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int]
    modality: Mapped[str] = mapped_column(sa.String(16), default="text")
    text: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    media_ref: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    span: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    content_hash: Mapped[Optional[str]] = mapped_column(sa.String(64), default=None)
    token_count: Mapped[Optional[int]] = mapped_column(default=None)
    chunk_metadata: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=None)


class MetadataField(V2Base):
    """Per-dataset registry of metadata fields (name, inferred type, stats).
    Replaces the dynamically-DDL'd ``metadata-table-{id}`` tables: values live
    in ``item.metadata`` JSONB; this registry is what the metadata endpoint
    serves instead of every value of every column."""

    __tablename__ = "metadata_field"
    __table_args__ = (
        UniqueConstraint("dataset_id", "name", name="uq_metadata_field"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(BIGINT, index=True)
    name: Mapped[str] = mapped_column(sa.String(255))
    value_type: Mapped[str] = mapped_column(sa.String(16))  # 'number'|'string'|'date'|'bool'
    is_categorical: Mapped[bool] = mapped_column(default=False)
    stats: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    updated_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


# ─────────────────────────────────────────────────────────────────────
# Embedding plane
# ─────────────────────────────────────────────────────────────────────

class EmbeddingSpace(V2Base):
    """First-class model identity. Frozen ``signature`` generalizes the
    ADR-053 409 lock: any write whose (provider, model, dims, normalization)
    mismatches the signature is rejected."""

    __tablename__ = "embedding_space"
    __table_args__ = (
        UniqueConstraint("dataset_id", "name", name="uq_space_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(BIGINT, index=True)
    name: Mapped[str] = mapped_column(sa.String(64), default="primary")
    provider: Mapped[str] = mapped_column(sa.String(32))
    model: Mapped[str] = mapped_column(sa.String(255))
    dims: Mapped[int]
    normalization: Mapped[str] = mapped_column(sa.String(16), default="none")
    task_type: Mapped[Optional[str]] = mapped_column(sa.String(64), default=None)
    modality_coverage: Mapped[Optional[list]] = mapped_column(
        ARRAY(sa.String(16)), default=None
    )
    is_primary: Mapped[bool] = mapped_column(default=True)
    signature: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    signature_provenance: Mapped[str] = mapped_column(
        sa.String(16), default="declared"  # 'declared' | 'assumed' (migration)
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class ChunkEmbedding(V2Base):
    __tablename__ = "chunk_embedding"

    chunk_id: Mapped[int] = mapped_column(
        ForeignKey("chunk.id", ondelete="CASCADE"), primary_key=True
    )
    space_id: Mapped[int] = mapped_column(
        ForeignKey("embedding_space.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    vector: Mapped[Optional[list]] = mapped_column(Vector(), default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class ItemEmbedding(V2Base):
    """Document-level vector (D12 doc-default map). ``method`` records how it
    was derived: 'mean' | 'medoid' | 'summary'."""

    __tablename__ = "item_embedding"

    item_id: Mapped[int] = mapped_column(
        ForeignKey("item.id", ondelete="CASCADE"), primary_key=True
    )
    space_id: Mapped[int] = mapped_column(
        ForeignKey("embedding_space.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    vector: Mapped[Optional[list]] = mapped_column(Vector(), default=None)
    method: Mapped[str] = mapped_column(sa.String(16), default="mean")
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class SpaceAlignment(V2Base):
    """Deferred-track hook (D6): learned map between two spaces (anchored
    Procrustes/linear). Schema ships now so overlays don't need a migration."""

    __tablename__ = "space_alignment"
    __table_args__ = (
        UniqueConstraint("space_a_id", "space_b_id", "method", name="uq_alignment"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    space_a_id: Mapped[int] = mapped_column(ForeignKey("embedding_space.id"))
    space_b_id: Mapped[int] = mapped_column(ForeignKey("embedding_space.id"))
    method: Mapped[str] = mapped_column(sa.String(32))
    matrix_ref: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    quality: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


# ─────────────────────────────────────────────────────────────────────
# Execution plane
# ─────────────────────────────────────────────────────────────────────

class Job(V2Base):
    """Content-keyed job on the SKIP LOCKED queue. ``key`` =
    sha256(kind + canonical inputs + params): a done row with the same key
    means the step is already satisfied and re-enqueues are no-ops —
    checkpointing without a checkpoint format."""

    __tablename__ = "job"
    __table_args__ = (
        # One active (queued/running) job per content key; done/failed rows
        # keep history and don't collide.
        Index(
            "uq_job_active_key",
            "key",
            unique=True,
            postgresql_where=sa.text("state IN ('queued', 'running')"),
        ),
        Index("ix_job_claim", "state", "run_after", "priority"),
        Index("ix_job_dataset", "dataset_id", "state"),
        # The claim walks queued jobs in (priority DESC, id) order and stops
        # at the first runnable one. Without this the planner evaluated the
        # dependency check for EVERY queued row and sorted: ~95 ms per claim
        # at 100k queued jobs (a 25k-item batch), 0.1 ms with it.
        Index(
            "ix_job_queue_order",
            sa.text("priority DESC"),
            "id",
            postgresql_where=sa.text("state = 'queued'"),
        ),
        # enqueue()'s dedupe lookup is by key over queued/running/done rows;
        # the partial unique index above cannot serve it (it excludes done),
        # so every enqueue was a sequential scan of the whole table.
        Index("ix_job_key", "key", "id"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    dataset_id: Mapped[Optional[int]] = mapped_column(BIGINT, default=None, index=True)
    kind: Mapped[str] = mapped_column(sa.String(64))
    key: Mapped[str] = mapped_column(sa.String(64))
    payload: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    priority: Mapped[int] = mapped_column(default=0)  # higher = sooner
    weight_class: Mapped[str] = mapped_column(sa.String(8), default="io")  # io|cpu|gpu
    run_after: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )
    state: Mapped[str] = mapped_column(sa.String(16), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    max_attempts: Mapped[int] = mapped_column(default=3)
    claimed_by: Mapped[Optional[str]] = mapped_column(sa.String(128), default=None)
    claimed_at: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )
    heartbeat_at: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )
    depends_on: Mapped[Optional[list]] = mapped_column(ARRAY(BIGINT), default=None)
    result: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    error: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )
    finished_at: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )


class DatasetEvent(V2Base):
    """Typed change feed: items_added/modified/retracted, points_appended,
    generation_ready/promoted, topics_updated, progress. Served over the WS
    relay and ``GET /v2/dataset/{id}/events?since=seq``."""

    __tablename__ = "dataset_event"
    __table_args__ = (
        UniqueConstraint("dataset_id", "seq", name="uq_event_seq"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(BIGINT, index=True)
    seq: Mapped[int] = mapped_column(BIGINT)
    type: Mapped[str] = mapped_column(sa.String(48))
    payload: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class DatasetEventSeq(V2Base):
    """Per-dataset monotonic counter backing DatasetEvent.seq (upsert-increment,
    race-free without table locks)."""

    __tablename__ = "dataset_event_seq"

    dataset_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    n: Mapped[int] = mapped_column(BIGINT, default=0)


# ─────────────────────────────────────────────────────────────────────
# Analysis plane (Phase 3 subset: projections)
# ─────────────────────────────────────────────────────────────────────

class Projection(V2Base):
    """A 2D layout generation (spec §5.2). Generations coexist (D8): refits
    build a new row alongside the promoted one; promotion flips the pointer
    (``state``) and never deletes history. Small models (PCA) persist inline
    in ``model_blob``; heavyweight models (UMAP pickles) go to object
    storage via ``model_ref``."""

    __tablename__ = "projection"
    __table_args__ = (
        Index("ix_projection_lookup", "dataset_id", "unit_type", "state"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(BIGINT, index=True)
    space_id: Mapped[int] = mapped_column(
        ForeignKey("embedding_space.id", ondelete="CASCADE"), index=True
    )
    unit_type: Mapped[str] = mapped_column(sa.String(8), default="item")  # item|chunk
    method: Mapped[str] = mapped_column(sa.String(32))                    # pca|umap|...
    params: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    generation: Mapped[int] = mapped_column(default=1)
    state: Mapped[str] = mapped_column(
        sa.String(16), default="building"  # building|ready|promoted|retired|failed
    )
    aligned_to: Mapped[Optional[int]] = mapped_column(BIGINT, default=None)
    drift: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    model_ref: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    model_blob: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )
    promoted_at: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )


class ProjectionPoint(V2Base):
    """One unit's 2D position under one projection generation.
    ``unit_id`` = item.id or chunk.id per the projection's unit_type."""

    __tablename__ = "projection_point"

    projection_id: Mapped[int] = mapped_column(
        ForeignKey("projection.id", ondelete="CASCADE"), primary_key=True
    )
    unit_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    x: Mapped[float]
    y: Mapped[float]


# ─────────────────────────────────────────────────────────────────────
# Analysis plane (Phase 5: unified topic system — spec §5.3/§7)
# ─────────────────────────────────────────────────────────────────────

class TopicSet(V2Base):
    """One producer's topic generation (spec §5.3). Top-down
    (cluster-then-label), bottom-up (extract-then-harmonize), and user
    topics are three producers of ONE schema; a producer's rebuild retires
    only its own sets (ending the legacy bug where re-running one mode
    nuked the other's labels)."""

    __tablename__ = "topic_set"
    __table_args__ = (
        Index("ix_topic_set_lookup", "dataset_id", "producer", "state"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(BIGINT, index=True)
    producer: Mapped[str] = mapped_column(sa.String(16))  # bottom_up|top_down|user
    projection_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("projection.id", ondelete="SET NULL"), default=None
    )
    generation: Mapped[int] = mapped_column(default=1)
    state: Mapped[str] = mapped_column(
        sa.String(16), default="building"  # building|ready|retired|failed
    )
    params: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class TopicNode(V2Base):
    """One canonical topic (or depth-tree internal node) within a topic
    set. The spec calls this table ``topic``; it is ``topic_node`` here
    because the LEGACY schema already owns that name in the same database
    (both engines coexist until the strangler completes).

    Harmonization memory lives in ``aliases`` (merged raw strings — the
    H1 fast path); the depth tree persists as ``parent_id``/``level``
    (level 0 = leaf). ``protected`` marks user topics: never merge
    targets, never auto-deleted (§7.6)."""

    __tablename__ = "topic_node"
    __table_args__ = (
        UniqueConstraint("topic_set_id", "canonical_text", name="uq_topic_canonical"),
        Index("ix_topic_node_set", "topic_set_id", "level"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    topic_set_id: Mapped[int] = mapped_column(
        ForeignKey("topic_set.id", ondelete="CASCADE"), index=True
    )
    canonical_text: Mapped[str] = mapped_column(sa.Text)
    aliases: Mapped[Optional[list]] = mapped_column(ARRAY(sa.Text), default=None)
    parent_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("topic_node.id", ondelete="SET NULL"), default=None, index=True
    )
    level: Mapped[int] = mapped_column(default=0)  # 0 = leaf
    embedding: Mapped[Optional[list]] = mapped_column(Vector, default=None)
    member_count: Mapped[int] = mapped_column(default=0)
    anchor_x: Mapped[Optional[float]] = mapped_column(default=None)
    anchor_y: Mapped[Optional[float]] = mapped_column(default=None)
    span_start: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )
    span_end: Mapped[Optional[datetime.datetime]] = mapped_column(
        sa.DateTime(timezone=True), default=None
    )
    rank: Mapped[int] = mapped_column(default=0)
    protected: Mapped[bool] = mapped_column(default=False)


class TopicMember(V2Base):
    """Item ↔ topic membership. LLM-asserted membership is CANONICAL for
    counts/highlighting (D15); ``provenance='assign'`` marks the grid
    view's space-filling argmax, which must always be labeled as such."""

    __tablename__ = "topic_member"
    __table_args__ = (
        Index("ix_topic_member_unit", "unit_id"),
    )

    topic_id: Mapped[int] = mapped_column(
        ForeignKey("topic_node.id", ondelete="CASCADE"), primary_key=True
    )
    unit_id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    weight: Mapped[float] = mapped_column(default=1.0)
    provenance: Mapped[str] = mapped_column(sa.String(8), default="llm")  # llm|assign|user


class ItemTopicExtraction(V2Base):
    """Per-item raw-extraction cache, keyed by content: the LLM extraction
    (the expensive call) re-runs only when the item's content changes;
    harmonization re-runs cheaply over cached raw topics (full rebuilds
    included). An empty ``topics`` list is the explicit ``no_topics``
    marker (§7.1) — extracted, nothing found, don't retry."""

    __tablename__ = "item_topic_extraction"

    item_id: Mapped[int] = mapped_column(
        ForeignKey("item.id", ondelete="CASCADE"), primary_key=True
    )
    content_hash: Mapped[str] = mapped_column(sa.CHAR(64))
    topics: Mapped[list] = mapped_column(JSONB, default=list)
    extracted_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


# ─────────────────────────────────────────────────────────────────────
# Generation plane (ADR-073 — Generate: agentic dataset collection)
# ─────────────────────────────────────────────────────────────────────

class GenerationConversation(V2Base):
    """One Generate planning thread: the chat in which a user scopes a
    data-collection brief into a Plan. The plan is stored HERE, server-side
    — the approve endpoint executes the stored plan, never a client echo
    (the ADR-073 mutation boundary). ``dataset_id`` is a plain integer into
    the legacy ``dataset`` table (no FK, per the v2 convention) and is set
    at approval time; dataset deletion does NOT delete the conversation —
    the chat remains the user's record and the status endpoint reports the
    dangling id as deleted."""

    __tablename__ = "generation_conversation"
    __table_args__ = (
        Index("ix_genconv_owner", "owner_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    # str(User.id) — same string convention as legacy Dataset.owner_id.
    owner_id: Mapped[str] = mapped_column(sa.String(64), index=True)
    title: Mapped[Optional[str]] = mapped_column(sa.Text, default=None)
    # scoping | plan_proposed | approved (build state derives from job rows
    # + the event feed, not from extra stored transitions).
    status: Mapped[str] = mapped_column(sa.String(32), default="scoping")
    plan: Mapped[Optional[dict]] = mapped_column(JSONB, default=None)
    dataset_id: Mapped[Optional[int]] = mapped_column(BIGINT, default=None)
    # Cooperative cancel: the generate_collect handler re-reads this between
    # collector batches and winds down into a partial build when set.
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class GenerationMessage(V2Base):
    """Chat transcript row (resumable conversations). ``content`` holds
    ``{"text": ...}`` for user/assistant turns; assistant rows may carry
    ``tool_trace`` for audit — traces are stored but never replayed into
    model context."""

    __tablename__ = "generation_message"

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BIGINT,
        ForeignKey("generation_conversation.id", ondelete="CASCADE"),
        index=True,
    )
    role: Mapped[str] = mapped_column(sa.String(16))  # user | assistant | tool
    content: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )


class GenerationCredential(V2Base):
    """A source credential captured in-chat. Ciphertext only (ADR-057
    Fernet ``enc::`` envelope via shared/auth/crypto.py); the value is
    posted by the client directly to the credentials endpoint — it never
    enters agent context — and is decrypted only inside the
    generate-worker at collect/probe time. No read endpoint returns it."""

    __tablename__ = "generation_credential"

    id: Mapped[int] = mapped_column(BIGINT, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        BIGINT,
        ForeignKey("generation_conversation.id", ondelete="CASCADE"),
        index=True,
    )
    owner_id: Mapped[str] = mapped_column(sa.String(64), index=True)
    provider: Mapped[str] = mapped_column(sa.String(255))
    kind: Mapped[str] = mapped_column(sa.String(32))  # api_key | oauth_refresh | basic
    secret_ciphertext: Mapped[str] = mapped_column(sa.Text)
    created_at: Mapped[datetime.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=_utcnow
    )
