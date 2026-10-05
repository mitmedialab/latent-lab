"""add_stream_order_to_reduced_object

Adds ``reduced_object.stream_order`` (nullable int) plus a composite index
on ``(dataset_id, reducer_id, stream_order)`` so the progressive-load /data
endpoint can page points with an indexed ORDER BY instead of loading and
sorting the whole table per chunk. Nullable + lazily backfilled so existing
datasets need no reprocessing.

Revision ID: a7b8c9d0e1f2
Revises: 1a2b3c4d5e6f
Create Date: 2026-07-06 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "1a2b3c4d5e6f"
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
    ).first()
    return res is not None


def _index_exists(index_name: str) -> bool:
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT 1 FROM pg_indexes
            WHERE schemaname = current_schema() AND indexname = :n
            LIMIT 1
            """
        ),
        {"n": index_name},
    ).first()
    return res is not None


def upgrade() -> None:
    if not _column_exists("reduced_object", "stream_order"):
        op.add_column(
            "reduced_object",
            sa.Column("stream_order", sa.Integer(), nullable=True),
        )
    if not _index_exists("ix_reduced_object_stream"):
        op.create_index(
            "ix_reduced_object_stream",
            "reduced_object",
            ["dataset_id", "reducer_id", "stream_order"],
        )


def downgrade() -> None:
    if _index_exists("ix_reduced_object_stream"):
        op.drop_index("ix_reduced_object_stream", table_name="reduced_object")
    if _column_exists("reduced_object", "stream_order"):
        op.drop_column("reduced_object", "stream_order")
