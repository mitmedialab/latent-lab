"""add updated_at to concept_projection

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-05-14 16:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f3a4b5c6d7e8"
down_revision: Union[str, None] = "e2f3a4b5c6d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(table: str, column: str) -> bool:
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
        {"t": table, "c": column},
    )
    return res.first() is not None


def upgrade() -> None:
    """Add updated_at to concept_projection (idempotent)."""
    if _column_exists("concept_projection", "updated_at"):
        return
    # Nullable + server_default=now() so backfilling existing rows is a single
    # ALTER TABLE without a separate UPDATE pass. Then drop the default so
    # SQLAlchemy's onupdate is the source of truth for new writes.
    op.add_column(
        "concept_projection",
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    """Drop updated_at (idempotent)."""
    if _column_exists("concept_projection", "updated_at"):
        op.drop_column("concept_projection", "updated_at")
