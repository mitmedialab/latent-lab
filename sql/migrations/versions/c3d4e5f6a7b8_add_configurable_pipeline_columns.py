"""add_configurable_pipeline_columns

Adds hdbscan_cluster, enriched_caption, and separate cluster topic columns
for the configurable pipeline settings feature.

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-03-04 10:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = :t
              AND column_name = :c
            LIMIT 1
            """
        ),
        {"t": table_name, "c": column_name},
    )
    return res.first() is not None


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = current_schema()
              AND table_name = :t
            LIMIT 1
            """
        ),
        {"t": table_name},
    )
    return res.first() is not None


def upgrade() -> None:
    """Add configurable pipeline columns (idempotent)."""

    # --- Object table ---
    if not _column_exists("object", "hdbscan_cluster"):
        op.add_column("object", sa.Column("hdbscan_cluster", sa.Integer(), nullable=True))

    if not _column_exists("object", "enriched_caption"):
        op.add_column("object", sa.Column("enriched_caption", sa.Text(), nullable=True))

    # --- ReducedObject table ---
    if not _column_exists("reduced_object", "hdbscan_cluster"):
        op.add_column("reduced_object", sa.Column("hdbscan_cluster", sa.Integer(), nullable=True))

    if not _column_exists("reduced_object", "hdbscan_cluster_topic"):
        op.add_column("reduced_object", sa.Column("hdbscan_cluster_topic", sa.String(), nullable=True))

    if not _column_exists("reduced_object", "kmeans_cluster_topic"):
        op.add_column("reduced_object", sa.Column("kmeans_cluster_topic", sa.String(), nullable=True))

    # --- CentroidEmbedding table ---
    if not _column_exists("centroid_embedding", "hdbscan_cluster"):
        op.add_column("centroid_embedding", sa.Column("hdbscan_cluster", sa.Integer(), nullable=True))

    # --- cluster_labels table ---
    if not _table_exists("cluster_label"):
        op.create_table(
            "cluster_label",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("dataset.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("clustering_method", sa.String(20), nullable=False),
            sa.Column("hierarchy_level", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cluster_id", sa.Integer(), nullable=False),
            sa.Column("parent_label_id", sa.Integer(), sa.ForeignKey("cluster_label.id", ondelete="CASCADE"), nullable=True),
            sa.Column("label", sa.String(255), nullable=False),
            sa.Column("member_count", sa.Integer(), nullable=True),
            sa.Column("centroid_x", sa.Float(), nullable=True),
            sa.Column("centroid_y", sa.Float(), nullable=True),
            sa.Column("centroid_embedding", sa.JSON(), nullable=True),
            sa.Column("member_object_ids", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        )
        op.create_index(
            "idx_cluster_label_lookup",
            "cluster_label",
            ["dataset_id", "clustering_method", "hierarchy_level"],
        )

    # --- Migrate existing cluster_topic data ---
    # Copy cluster_topic to the appropriate new column based on dataset settings.
    # Default assumption: existing data used kmeans (the historical default).
    bind = op.get_bind()

    # For reduced_objects: copy cluster_topic → kmeans_cluster_topic
    # (unless dataset used hdbscan, in which case copy to hdbscan_cluster_topic)
    bind.execute(
        sa.text(
            """
            UPDATE reduced_object ro
            SET kmeans_cluster_topic = ro.cluster_topic
            WHERE ro.cluster_topic IS NOT NULL
              AND ro.kmeans_cluster_topic IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM dataset d
                  WHERE d.id = ro.dataset_id
                    AND d.settings::text LIKE '%"clustering_method": "hdbscan"%'
              )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            UPDATE reduced_object ro
            SET hdbscan_cluster_topic = ro.cluster_topic
            WHERE ro.cluster_topic IS NOT NULL
              AND ro.hdbscan_cluster_topic IS NULL
              AND EXISTS (
                  SELECT 1 FROM dataset d
                  WHERE d.id = ro.dataset_id
                    AND d.settings::text LIKE '%"clustering_method": "hdbscan"%'
              )
            """
        )
    )

    # For objects using hdbscan: copy kmeans_cluster → hdbscan_cluster
    bind.execute(
        sa.text(
            """
            UPDATE object o
            SET hdbscan_cluster = o.kmeans_cluster
            WHERE o.kmeans_cluster IS NOT NULL
              AND o.hdbscan_cluster IS NULL
              AND EXISTS (
                  SELECT 1 FROM dataset d
                  WHERE d.id = o.dataset_id
                    AND d.settings::text LIKE '%"clustering_method": "hdbscan"%'
              )
            """
        )
    )
    # Same for reduced_object
    bind.execute(
        sa.text(
            """
            UPDATE reduced_object ro
            SET hdbscan_cluster = ro.kmeans_cluster
            WHERE ro.kmeans_cluster IS NOT NULL
              AND ro.hdbscan_cluster IS NULL
              AND EXISTS (
                  SELECT 1 FROM dataset d
                  WHERE d.id = ro.dataset_id
                    AND d.settings::text LIKE '%"clustering_method": "hdbscan"%'
              )
            """
        )
    )


def downgrade() -> None:
    """Remove configurable pipeline columns (best-effort / idempotent)."""
    if _table_exists("cluster_label"):
        op.drop_table("cluster_label")

    for col in ("hdbscan_cluster_topic", "kmeans_cluster_topic", "hdbscan_cluster"):
        if _column_exists("reduced_object", col):
            op.drop_column("reduced_object", col)

    if _column_exists("object", "hdbscan_cluster"):
        op.drop_column("object", "hdbscan_cluster")

    if _column_exists("object", "enriched_caption"):
        op.drop_column("object", "enriched_caption")

    if _column_exists("centroid_embedding", "hdbscan_cluster"):
        op.drop_column("centroid_embedding", "hdbscan_cluster")
