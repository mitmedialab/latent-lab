"""add_dataset_settings

Revision ID: a1b2c3d4e5f6
Revises: 8b93400d5bf3
Create Date: 2026-03-01 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "8b93400d5bf3"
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
    if not _column_exists("dataset", "settings"):
        op.add_column("dataset", sa.Column("settings", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Downgrade schema (best-effort / idempotent)."""
    if _column_exists("dataset", "settings"):
        op.drop_column("dataset", "settings")
