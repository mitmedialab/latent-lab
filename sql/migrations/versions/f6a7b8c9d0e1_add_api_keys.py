"""add_api_keys

Adds the `api_keys` table for personal programmatic access — see
ADR-054. Idempotent.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-05-02 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "e5f6a7b8c9d0"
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


def _index_exists(index_name: str) -> bool:
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT 1
            FROM pg_indexes
            WHERE schemaname = current_schema()
              AND indexname = :n
            LIMIT 1
            """
        ),
        {"n": index_name},
    )
    return res.first() is not None


def upgrade() -> None:
    """Create the api_keys table + lookup indexes."""
    if not _table_exists("api_keys"):
        op.create_table(
            "api_keys",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            # First 12-16 chars of the key — visible in UI/logs so a
            # user can identify which key issued a request without
            # exposing the secret. Example: "lk_live_a1b2c3".
            sa.Column("prefix", sa.String(16), nullable=False),
            # SHA-256 hex of the full key. Lookup index lives on this.
            sa.Column("key_hash", sa.String(64), nullable=False),
            # Operator-supplied label.
            sa.Column("name", sa.String(255), nullable=False),
            # Best-effort write-coalesced timestamp (updated at most
            # once per minute per key) so users can spot stale keys.
            sa.Column("last_used_at", sa.DateTime(), nullable=True),
            # Null = never expires.
            sa.Column("expires_at", sa.DateTime(), nullable=True),
            # Soft delete: revoked keys reject auth.
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False
            ),
        )

    if not _index_exists("ix_api_keys_hash"):
        op.create_index(
            "ix_api_keys_hash", "api_keys", ["key_hash"], unique=True
        )
    if not _index_exists("ix_api_keys_user"):
        op.create_index("ix_api_keys_user", "api_keys", ["user_id"])


def downgrade() -> None:
    """Best-effort, idempotent reversal."""
    if _index_exists("ix_api_keys_user"):
        op.drop_index("ix_api_keys_user", table_name="api_keys")
    if _index_exists("ix_api_keys_hash"):
        op.drop_index("ix_api_keys_hash", table_name="api_keys")
    if _table_exists("api_keys"):
        op.drop_table("api_keys")
