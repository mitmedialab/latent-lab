"""add_sister_points_centroid_point

Revision ID: 8b93400d5bf3
Revises: 6d10f3dcfa6e
Create Date: 2026-01-27 16:44:57.877434
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "8b93400d5bf3"
down_revision: Union[str, None] = "6d10f3dcfa6e"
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


def upgrade() -> None:
    """Upgrade schema (idempotent)."""
    if not _column_exists("reduced_object", "sister_points"):
        op.add_column("reduced_object", sa.Column("sister_points", sa.JSON(), nullable=True))

    if not _column_exists("reduced_object", "centroid_point"):
        op.add_column("reduced_object", sa.Column("centroid_point", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema (best-effort / idempotent)."""
    if _column_exists("reduced_object", "centroid_point"):
        op.drop_column("reduced_object", "centroid_point")

    if _column_exists("reduced_object", "sister_points"):
        op.drop_column("reduced_object", "sister_points")
