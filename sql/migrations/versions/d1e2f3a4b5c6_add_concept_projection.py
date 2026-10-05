"""add_concept_projection

Adds concept_projection and concept_projection_variant tables for the
latent manipulation feature. Also adds projection_variant_metadata to
reducer and reducer_id to cluster_label so cluster labels can be scoped
per-variant. Existing cluster_label rows keep reducer_id NULL, which the
read path resolves as "primary reducer labels".

Revision ID: d1e2f3a4b5c6
Revises: c3d4e5f6a7b8
Create Date: 2026-04-24 10:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d1e2f3a4b5c6"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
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
    """Add concept projection tables and variant-scoping columns (idempotent)."""

    # --- concept_projection table ---
    if not _table_exists("concept_projection"):
        op.create_table(
            "concept_projection",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "dataset_id",
                sa.Integer(),
                sa.ForeignKey("dataset.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("direction_vector", sa.JSON(), nullable=False),
            sa.Column("exemplar_spec", sa.JSON(), nullable=False),
            sa.Column("procrustes_transform", sa.JSON(), nullable=True),
            sa.Column("source", sa.String(32), nullable=False),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column("embedding_model", sa.String(128), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
            sa.Column("created_by", sa.String(255), nullable=True),
            sa.UniqueConstraint("dataset_id", "name", name="uq_concept_projection_dataset_name"),
        )
        op.create_index(
            "idx_concept_projection_dataset",
            "concept_projection",
            ["dataset_id"],
        )

    # --- concept_projection_variant table ---
    if not _table_exists("concept_projection_variant"):
        op.create_table(
            "concept_projection_variant",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "concept_projection_id",
                sa.Integer(),
                sa.ForeignKey("concept_projection.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("k", sa.Float(), nullable=False),
            sa.Column(
                "reducer_id",
                sa.Integer(),
                sa.ForeignKey("reducer.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
            sa.UniqueConstraint(
                "concept_projection_id", "k", name="uq_concept_projection_variant_k"
            ),
        )
        op.create_index(
            "idx_concept_variant_reducer",
            "concept_projection_variant",
            ["reducer_id"],
        )

    # --- reducer.projection_variant_metadata ---
    # null for base reducer, {concept_projection_id, k} for variant reducers
    if not _column_exists("reducer", "projection_variant_metadata"):
        op.add_column(
            "reducer",
            sa.Column("projection_variant_metadata", sa.JSON(), nullable=True),
        )

    # --- cluster_label.reducer_id ---
    # Existing rows stay NULL (= primary reducer labels, today's behavior).
    # New variant-scoped labels reference the variant's reducer.
    if not _column_exists("cluster_label", "reducer_id"):
        op.add_column(
            "cluster_label",
            sa.Column(
                "reducer_id",
                sa.Integer(),
                sa.ForeignKey("reducer.id", ondelete="CASCADE"),
                nullable=True,
            ),
        )
        op.create_index(
            "idx_cluster_label_reducer",
            "cluster_label",
            ["reducer_id"],
        )


def downgrade() -> None:
    """Remove concept projection tables and variant-scoping columns (best-effort / idempotent)."""

    # Drop in reverse order of dependency: variant refs concept_projection + reducer.
    # cluster_label.reducer_id FK must be dropped before we drop the column.
    if _column_exists("cluster_label", "reducer_id"):
        # Index may or may not exist depending on prior partial run
        try:
            op.drop_index("idx_cluster_label_reducer", table_name="cluster_label")
        except Exception:
            pass
        op.drop_column("cluster_label", "reducer_id")

    if _column_exists("reducer", "projection_variant_metadata"):
        op.drop_column("reducer", "projection_variant_metadata")

    if _table_exists("concept_projection_variant"):
        op.drop_table("concept_projection_variant")

    if _table_exists("concept_projection"):
        op.drop_table("concept_projection")
