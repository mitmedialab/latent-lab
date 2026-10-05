"""add_sync_paused_to_dataset

Adds ``dataset.sync_paused`` (boolean, nullable, default false) for
ADR-059. Owners can pause a live URL dataset to freeze its map at a
specific commit without deleting and recreating the dataset.

The column is nullable on purpose — a stale ORM read against a
pre-migration replica during a rolling deploy returns ``None``, which
``bool()`` coerces to ``False`` (i.e. "not paused"). This matches the
behavior we want during deploy windows.

Revision ID: 1a2b3c4d5e6f
Revises: 04a5b6c7d8e9
Create Date: 2026-05-15 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "1a2b3c4d5e6f"
down_revision: Union[str, None] = "04a5b6c7d8e9"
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


def upgrade() -> None:
    if not _column_exists("dataset", "sync_paused"):
        op.add_column(
            "dataset",
            sa.Column(
                "sync_paused",
                sa.Boolean(),
                nullable=True,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    if _column_exists("dataset", "sync_paused"):
        op.drop_column("dataset", "sync_paused")
