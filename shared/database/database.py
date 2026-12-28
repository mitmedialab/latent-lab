# database.py

from typing import Optional, List
import datetime

import sqlalchemy as sa
from sqlalchemy import ForeignKey, Column, Table, JSON, Integer, String, BigInteger, Boolean
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column
from sqlalchemy.orm import relationship
from sqlalchemy.orm import sessionmaker
from sqlalchemy.exc import NoSuchTableError

from .connector import connect
from ..utils.logging import get_logger

# Get logger instance
logger = get_logger()

engine = connect()  # This calls your existing connect function

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

STATIC_OBJECT_COLUMNS = [
    "identifier",
    "title",
    "text",
    "date",
    "link",
    "image",
    "group",
    "embedding",
]

class Base(DeclarativeBase):
    pass


topic_association_table = Table(
    "topic_association_table",
    Base.metadata,
    Column("object_id", ForeignKey("object.id"), primary_key=True, index=True),
    Column("topic_id", ForeignKey("topic.id"), primary_key=True, index=True),
)

reducer_association_table = Table(
    "reducer_association_table",
    Base.metadata,
    Column("dataset_id", ForeignKey("dataset.id"), primary_key=True, index=True),
    Column("reducer_id", ForeignKey("reducer.id"), primary_key=True, index=True),
)


class Dataset(Base):
    __tablename__ = "dataset"
    # One slug per dataset: it is the URL path segment and the storage key
    # prefix. Named like the index migration b7c8d9e0f1a2 creates (``IF NOT
    # EXISTS`` there), so a database made by create_all and one that was
    # migrated carry the same index.
    __table_args__ = (sa.Index("uq_dataset_slug", "slug", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    slug: Mapped[str]
    description: Mapped[str]
    # DEPRECATED: Email and password are no longer used
    # But are kept for backward compatibility
    # TODO: Remove these fields once we fully migrate to owner_id and owner_email
    email: Mapped[Optional[str]]
    password: Mapped[Optional[str]]
    owner_id: Mapped[str]
    owner_email: Mapped[str]
    # DEPRECATED: never read; was a plaintext copy of the deployment's
    # OPENAI_API_KEY stamped on every row at creation. No longer written;
    # existing values are nulled by migration a9b0c1d2e3f4. Column kept
    # (nullable) until the schema redesign drops it.
    api_key: Mapped[Optional[str]]
    public: Mapped[bool]
    data_type: Mapped[str]
    folder_path: Mapped[Optional[str]]
    notes: Mapped[Optional[str]]
    settings: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=None)
    # algorithmic_mirror_dataset: Mapped[bool] = mapped_column(default=False)

    # URL-based live folder sync (ADR-052). source_type=None means the
    # dataset uses the legacy local-folder behavior. Concrete adapters
    # (git, http_json, …) advertise their key via the SourceAdapter
    # registry in shared.live_sources.
    # source_url / source_ref are adapter-defined — for git, the repo
    # URL and branch; for http_json, the endpoint and (unused) ref.
    # last_synced_sha holds the adapter's opaque sync token (a commit
    # SHA for git, a content hash or last-modified timestamp for http_json).
    source_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, default=None)
    source_url: Mapped[Optional[str]] = mapped_column(sa.Text, nullable=True, default=None)
    source_ref: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, default=None)
    last_synced_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, default=None)
    last_synced_at: Mapped[Optional[datetime.datetime]] = mapped_column(nullable=True, default=None)
    sync_interval_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=300)
    # ADR-059: owner-controlled pause for live URL datasets. When True,
    # the watcher's tick and webhook deliveries skip the dataset. Manual
    # sync-now returns 409; reprocess still works (manual override).
    # Nullable so a stale-replica read during a rolling deploy returns
    # None, which bool() treats as False.
    sync_paused: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True, default=False)
    # Fernet-encrypted token (e.g. GitHub PAT) used by the source adapter
    # when cloning/fetching a private remote. Stored as the ``enc::``
    # envelope produced by ``shared.auth.crypto.encrypt``; decrypted only
    # in the processing server at sync time. Pre-redesign deployments
    # used an env-var-name pointer; the ADR-052 migration that dropped
    # that column is 04a5b6c7d8e9.
    auth_secret_ciphertext: Mapped[Optional[str]] = mapped_column(sa.Text, nullable=True, default=None)
    webhook_secret: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, default=None)

    created_at: Mapped[datetime.datetime] = mapped_column(
        default=datetime.datetime.utcnow
    )
    status: Mapped[str] = mapped_column(default="pending")

    objects: Mapped[List["Object"]] = relationship(back_populates="dataset")
    topics: Mapped[List["Topic"]] = relationship(back_populates="dataset")

    reduced_objects: Mapped[List["ReducedObject"]] = relationship(
        back_populates="dataset"
    )
    reduced_topics: Mapped[List["ReducedTopic"]] = relationship(
        back_populates="dataset"
    )

    reducers: Mapped[List["Reducer"]] = relationship(
        secondary=reducer_association_table, back_populates="datasets"
    )


class Object(Base):
    __tablename__ = "object"

    id: Mapped[int] = mapped_column(primary_key=True)
    identifier: Mapped[Optional[str]] = mapped_column(String)
    title: Mapped[str]
    text: Mapped[str]
    date: Mapped[Optional[datetime.datetime]]
    link: Mapped[Optional[str]]
    image: Mapped[Optional[str]]
    group: Mapped[Optional[str]]
    embedding: Mapped[List[float]] = mapped_column(JSON)
    cluster_topic: Mapped[Optional[str]]
    kmeans_cluster: Mapped[Optional[int]]
    hdbscan_cluster: Mapped[Optional[int]]
    enriched_caption: Mapped[Optional[str]] = mapped_column(sa.Text, nullable=True, default=None)
    sisters: Mapped[Optional[int]]
    size_bytes: Mapped[Optional[int]] = mapped_column(default=None)
    inodeLinks: Mapped[Optional[int]] = mapped_column(default=None)
    userID: Mapped[Optional[int]] = mapped_column(default=None)
    groupID: Mapped[Optional[int]] = mapped_column(default=None)    
    timeLastAccessed: Mapped[Optional[float]] = mapped_column(default=None)
    timeLastModified: Mapped[Optional[float]] = mapped_column(default=None)


    version: Mapped[int] = mapped_column(default=0)

    topics: Mapped[List["Topic"]] = relationship(
        secondary=topic_association_table,
        back_populates="objects",
    )

    reduced_objects: Mapped[List["ReducedObject"]] = relationship(
        back_populates="object"
    )

    dataset_id: Mapped[int] = mapped_column(ForeignKey("dataset.id"), index=True)
    dataset: Mapped["Dataset"] = relationship(back_populates="objects")


class Topic(Base):
    __tablename__ = "topic"

    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str]
    embedding: Mapped[Optional[List[float]]] = mapped_column(JSON)
    # "bottom_up" (per-item LLM extraction) or "top_down" (cluster label).
    # Both pipelines write into this one table, so rows are indistinguishable
    # without the tag and the client cannot render a mode-consistent label set.
    # NULL = legacy row created before the tag existed.
    extraction_method: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)

    objects: Mapped[List["Object"]] = relationship(
        secondary=topic_association_table,
        back_populates="topics",
    )

    reduced_topics: Mapped[List["ReducedTopic"]] = relationship(back_populates="topic")

    dataset_id: Mapped[int] = mapped_column(ForeignKey("dataset.id"), index=True)
    dataset: Mapped["Dataset"] = relationship(back_populates="topics")


class ReducedObject(Base):
    __tablename__ = "reduced_object"

    id: Mapped[int] = mapped_column(primary_key=True)
    x: Mapped[float]
    y: Mapped[float]
    title: Mapped[str]
    group: Mapped[Optional[str]]
    date: Mapped[Optional[datetime.datetime]]
    cluster_topic: Mapped[Optional[str]]
    kmeans_cluster: Mapped[Optional[int]]
    hdbscan_cluster: Mapped[Optional[int]]
    kmeans_cluster_topic: Mapped[Optional[str]]
    hdbscan_cluster_topic: Mapped[Optional[str]]
    sisters: Mapped[Optional[int]]
    sister_points: Mapped[Optional[List[List[float]]]] = mapped_column(JSON, default=None)
    centroid_point: Mapped[Optional[List[float]]] = mapped_column(JSON, default=None)
    # Random permutation used to page reduced objects for progressive map
    # loading (see progressive-load-performance plan). Nullable: backfilled
    # lazily on first read by DatasetTable.ensure_stream_order.
    stream_order: Mapped[Optional[int]] = mapped_column(default=None, index=False)

    dataset_id: Mapped[int] = mapped_column(ForeignKey("dataset.id"), index=True)
    dataset: Mapped["Dataset"] = relationship(back_populates="reduced_objects")

    object_id: Mapped[int] = mapped_column(ForeignKey("object.id"), index=True)
    object: Mapped["Object"] = relationship(back_populates="reduced_objects")

    reducer_id: Mapped[int] = mapped_column(ForeignKey("reducer.id"), index=True)
    reducer: Mapped["Reducer"] = relationship(back_populates="reduced_objects")


class ReducedTopic(Base):
    __tablename__ = "reduced_topic"

    id: Mapped[int] = mapped_column(primary_key=True)
    x: Mapped[float]
    y: Mapped[float]
    text: Mapped[str]
    ranking: Mapped[int]
    start: Mapped[Optional[datetime.datetime]]
    end: Mapped[Optional[datetime.datetime]]

    dataset_id: Mapped[int] = mapped_column(ForeignKey("dataset.id"), index=True)
    dataset: Mapped["Dataset"] = relationship(back_populates="reduced_topics")

    topic_id: Mapped[int] = mapped_column(ForeignKey("topic.id"), index=True)
    topic: Mapped["Topic"] = relationship(back_populates="reduced_topics")

    reducer_id: Mapped[int] = mapped_column(ForeignKey("reducer.id"), index=True)
    reducer: Mapped["Reducer"] = relationship(back_populates="reduced_topics")


class Reducer(Base):
    __tablename__ = "reducer"

    id: Mapped[int] = mapped_column(primary_key=True)
    # null for the dataset's primary reducer; {concept_projection_id, k} for variant reducers
    projection_variant_metadata: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=None)

    datasets: Mapped[List["Dataset"]] = relationship(
        secondary=reducer_association_table,
        back_populates="reducers",
    )

    reduced_objects: Mapped[List["ReducedObject"]] = relationship(
        back_populates="reducer"
    )
    reduced_topics: Mapped[List["ReducedTopic"]] = relationship(
        back_populates="reducer"
    )

class CentroidEmbedding(Base):
    """Stores centroid embeddings for sister groups (chunked documents)."""
    __tablename__ = "centroid_embedding"

    id: Mapped[int] = mapped_column(primary_key=True)
    sister_group_id: Mapped[int] = mapped_column(unique=True, index=True)
    embedding: Mapped[List[float]] = mapped_column(JSON)
    group: Mapped[Optional[str]]
    kmeans_cluster: Mapped[Optional[int]]
    hdbscan_cluster: Mapped[Optional[int]]

    dataset_id: Mapped[int] = mapped_column(ForeignKey("dataset.id"), index=True)


class ClusterLabel(Base):
    """Hierarchical cluster labels for top-down topic extraction."""
    __tablename__ = "cluster_label"

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("dataset.id", ondelete="CASCADE"), index=True)
    clustering_method: Mapped[str] = mapped_column(String(20))
    hierarchy_level: Mapped[int] = mapped_column(default=0)
    cluster_id: Mapped[int]
    parent_label_id: Mapped[Optional[int]] = mapped_column(ForeignKey("cluster_label.id", ondelete="CASCADE"), nullable=True)
    label: Mapped[str] = mapped_column(String(255))
    member_count: Mapped[Optional[int]]
    centroid_x: Mapped[Optional[float]]
    centroid_y: Mapped[Optional[float]]
    centroid_embedding: Mapped[Optional[List[float]]] = mapped_column(JSON, nullable=True)
    member_object_ids: Mapped[Optional[List[int]]] = mapped_column(JSON, nullable=True)
    # null for legacy rows (= primary reducer labels); set for variant-scoped labels
    reducer_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("reducer.id", ondelete="CASCADE"), nullable=True, index=True, default=None
    )
    created_at: Mapped[datetime.datetime] = mapped_column(default=datetime.datetime.utcnow)

    dataset: Mapped["Dataset"] = relationship()
    parent: Mapped[Optional["ClusterLabel"]] = relationship(remote_side="ClusterLabel.id")
    reducer: Mapped[Optional["Reducer"]] = relationship()


class ConceptProjection(Base):
    """A user- or auto-defined concept (direction in embedding space) with its k-variants."""
    __tablename__ = "concept_projection"
    __table_args__ = (
        sa.UniqueConstraint("dataset_id", "name", name="uq_concept_projection_dataset_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(
        ForeignKey("dataset.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(sa.Text)
    # unit-norm direction in the dataset's embedding space
    direction_vector: Mapped[List[float]] = mapped_column(JSON)
    # provenance for direction: {mode, description, top_k, object_ids, ...}
    exemplar_spec: Mapped[dict] = mapped_column(JSON)
    # rigid+scale transform aligning k=0 slice to base reducer: {R, s, t}
    procrustes_transform: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True, default=None)
    source: Mapped[str] = mapped_column(String(32))  # "auto_seeded" | "user_defined"
    status: Mapped[str] = mapped_column(String(32))  # "pending" | "processing" | "ready" | "failed"
    error_message: Mapped[Optional[str]] = mapped_column(sa.Text, nullable=True, default=None)
    embedding_model: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime.datetime] = mapped_column(default=datetime.datetime.utcnow)
    # Advances on every status/error_message change; the pending-queue poller
    # uses (status='processing' AND updated_at < now-30m AND no variants) to
    # detect jobs killed mid-flight and reset them to 'pending'.
    updated_at: Mapped[datetime.datetime] = mapped_column(
        default=datetime.datetime.utcnow,
        onupdate=datetime.datetime.utcnow,
    )
    created_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, default=None)

    dataset: Mapped["Dataset"] = relationship()
    variants: Mapped[List["ConceptProjectionVariant"]] = relationship(
        back_populates="concept_projection",
        cascade="all, delete-orphan",
    )


class ConceptProjectionVariant(Base):
    """One k-amplification slice of a concept projection. Owns its own reducer."""
    __tablename__ = "concept_projection_variant"
    __table_args__ = (
        sa.UniqueConstraint("concept_projection_id", "k", name="uq_concept_projection_variant_k"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    concept_projection_id: Mapped[int] = mapped_column(
        ForeignKey("concept_projection.id", ondelete="CASCADE"), index=True
    )
    k: Mapped[float]
    reducer_id: Mapped[int] = mapped_column(
        ForeignKey("reducer.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime.datetime] = mapped_column(default=datetime.datetime.utcnow)

    concept_projection: Mapped["ConceptProjection"] = relationship(back_populates="variants")
    reducer: Mapped["Reducer"] = relationship()


class SystemSettings(Base):
    __tablename__ = "system_settings"

    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    settings: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime.datetime] = mapped_column(
        default=datetime.datetime.utcnow,
        onupdate=datetime.datetime.utcnow,
    )


# DEPRECATED: Legacy auth endpoints (now handled by NextAuth.js)
# This model is kept for backward compatibility but should not be used in new features
class Logins(Base):
    __tablename__ = "logins"
    email: Mapped[str] = mapped_column(primary_key=True)
    password: Mapped[str]

def create_metadata_table(dataset_id, column_types, new_files_with_identifiers=None):
    """
    Create or retrieve a metadata table for a dataset.
    
    """
    # Define the table name based on dataset_id
    table_name = f"metadata-table-{dataset_id}"
    logger.debug(f"Creating/accessing metadata table: {table_name}")

    if new_files_with_identifiers is not None:
        try:
            # Attempt to reflect the existing table
            logger.debug(f"Attempting to reflect existing table '{table_name}'")
            metadata_table = Table(table_name, Base.metadata, autoload_with=engine)
            # If successful, gather columns from the reflected table
            column_names = [col.name for col in metadata_table.columns]
            logger.debug(f"Successfully reflected existing table with columns: {column_names}")
            return metadata_table, column_names
        except NoSuchTableError:
            # If the table doesn't actually exist, we can create it below or raise an error
            logger.debug(
                f"Table '{table_name}' does not exist but new_files_with_identifiers is not None. Creating table..."
            )
        except Exception as e:
            logger.error(f"Error reflecting table '{table_name}': {str(e)}")
            raise  # Re-raise the exception after logging
    
    # Define columns starting with object_id and dataset_id
    try:
        logger.debug(f"Creating new metadata table: {table_name}")
        logger.debug(f"Column types: {column_types}")
        
        columns = {
            "object_id": Column(
                "object_id", Integer, ForeignKey("object.id"), primary_key=True, index=True
            ),  # Non-null object_id
            "dataset_id": Column(
                "dataset_id",
                Integer,
                ForeignKey("dataset.id"),
                primary_key=True, 
                index=True,
                nullable=False,  # Explicitly ensure NOT NULL
            ),  # Dataset ID
        }

        # Dynamically add columns based on CSV headers and inferred column types
        for column_name, column_type in column_types.items():
            if column_name not in STATIC_OBJECT_COLUMNS:
                # For any numeric column that could contain large values, use String instead of Integer
                # This will safely store all numeric values without overflow
                if column_type == Integer:
                    logger.debug(f"Converting column '{column_name}' from Integer to String to prevent overflow")
                    columns[column_name] = Column(column_name, String)
                else:
                    columns[column_name] = Column(column_name, column_type)
                    logger.debug(f"Adding column '{column_name}' with type {column_type}")

        logger.debug(f"Defined {len(columns)} columns for metadata table")
        
        metadata = Base.metadata

        # Create the metadata table dynamically
        metadata_table = Table(table_name, metadata, *columns.values())
        logger.debug(f"Table object created, now creating in database...")

        # Create the table in the database
        try:
            metadata.create_all(bind=engine, tables=[metadata_table])
            logger.debug(f"Successfully created metadata table '{table_name}' in database")
        except Exception as table_creation_error:
            logger.error(f"Error creating table in database: {str(table_creation_error)}")
            raise

        return metadata_table, columns.keys()
    except Exception as e:
        logger.error(f"Error during metadata table creation process: {str(e)}")
        import traceback
        traceback.print_exc()
        raise


def get_database():
    database = SessionLocal(expire_on_commit=False)
    try:
        yield database
    finally:
        database.close()
