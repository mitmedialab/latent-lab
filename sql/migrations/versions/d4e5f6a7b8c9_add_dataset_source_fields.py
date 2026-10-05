"""add_dataset_source_fields

Adds source_type/source_url/source_ref/last_synced_sha/last_synced_at/
sync_interval_seconds/auth_secret_name/webhook_secret columns to dataset
for URL-based live folder sync. See ADR-052.

Revision ID: d4e5f6a7b8c9
Revises: d1e2f3a4b5c6
Create Date: 2026-04-26 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "d1e2f3a4b5c6"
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
    """Add URL-source fields to dataset (idempotent)."""
    if not _column_exists("dataset", "source_type"):
        op.add_column("dataset", sa.Column("source_type", sa.String(32), nullable=True))
    if not _column_exists("dataset", "source_url"):
        op.add_column("dataset", sa.Column("source_url", sa.Text(), nullable=True))
    if not _column_exists("dataset", "source_ref"):
        op.add_column("dataset", sa.Column("source_ref", sa.String(255), nullable=True))
    if not _column_exists("dataset", "last_synced_sha"):
        op.add_column("dataset", sa.Column("last_synced_sha", sa.String(64), nullable=True))
    if not _column_exists("dataset", "last_synced_at"):
        op.add_column("dataset", sa.Column("last_synced_at", sa.DateTime(), nullable=True))
    if not _column_exists("dataset", "sync_interval_seconds"):
        op.add_column(
            "dataset",
            sa.Column("sync_interval_seconds", sa.Integer(), nullable=True, server_default="300"),
        )
    if not _column_exists("dataset", "auth_secret_name"):
        op.add_column("dataset", sa.Column("auth_secret_name", sa.String(128), nullable=True))
    if not _column_exists("dataset", "webhook_secret"):
        op.add_column("dataset", sa.Column("webhook_secret", sa.String(128), nullable=True))


def downgrade() -> None:
    """Remove URL-source fields (best-effort / idempotent)."""
    for col in (
        "webhook_secret",
        "auth_secret_name",
        "sync_interval_seconds",
        "last_synced_at",
        "last_synced_sha",
        "source_ref",
        "source_url",
        "source_type",
    ):
        if _column_exists("dataset", col):
            op.drop_column("dataset", col)
