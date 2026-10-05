"""add_centroid_embedding

Revision ID: 6d10f3dcfa6e
Revises: 342c1d668df0
Create Date: 2026-01-27 15:21:50.866435
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "6d10f3dcfa6e"
down_revision: Union[str, None] = "342c1d668df0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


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


def _index_exists(index_name: str) -> bool:
    # Postgres-specific, but you're on Postgres.
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT 1
            FROM pg_indexes
            WHERE schemaname = current_schema()
              AND indexname = :i
            LIMIT 1
            """
        ),
        {"i": index_name},
    )
    return res.first() is not None


def upgrade() -> None:
    """Upgrade schema (idempotent)."""

    # --- 1) centroid_embedding table ---
    if not _table_exists("centroid_embedding"):
        op.create_table(
            "centroid_embedding",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("sister_group_id", sa.Integer(), nullable=False),
            sa.Column("embedding", sa.JSON(), nullable=False),
            sa.Column("group", sa.String(), nullable=True),
            sa.Column("kmeans_cluster", sa.Integer(), nullable=True),
            sa.Column("dataset_id", sa.Integer(), nullable=False),
            sa.ForeignKeyConstraint(["dataset_id"], ["dataset.id"]),
            sa.PrimaryKeyConstraint("id"),
        )

    # --- 2) indexes ---
    # Alembic naming convention with op.f(...) typically yields these names
    ix_dataset = op.f("ix_centroid_embedding_dataset_id")
    ix_sister = op.f("ix_centroid_embedding_sister_group_id")

    # Create indexes only if missing.
    # (If the table already existed but indexes didn't, this will add them.)
    if not _index_exists(ix_dataset):
        op.create_index(ix_dataset, "centroid_embedding", ["dataset_id"], unique=False)

    if not _index_exists(ix_sister):
        op.create_index(ix_sister, "centroid_embedding", ["sister_group_id"], unique=True)

    # --- 3) columns ---
    if not _column_exists("object", "sisters"):
        op.add_column("object", sa.Column("sisters", sa.Integer(), nullable=True))

    if not _column_exists("reduced_object", "sisters"):
        op.add_column("reduced_object", sa.Column("sisters", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema (best-effort / idempotent)."""

    # Drop columns if present
    if _column_exists("reduced_object", "sisters"):
        op.drop_column("reduced_object", "sisters")

    if _column_exists("object", "sisters"):
        op.drop_column("object", "sisters")

    # Drop indexes if present
    ix_sister = op.f("ix_centroid_embedding_sister_group_id")
    ix_dataset = op.f("ix_centroid_embedding_dataset_id")

    if _index_exists(ix_sister):
        op.drop_index(ix_sister, table_name="centroid_embedding")

    if _index_exists(ix_dataset):
        op.drop_index(ix_dataset, table_name="centroid_embedding")

    # Drop table if present
    if _table_exists("centroid_embedding"):
        op.drop_table("centroid_embedding")
