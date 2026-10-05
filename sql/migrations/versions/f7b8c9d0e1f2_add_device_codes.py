"""add_device_codes

Adds the ``device_codes`` table for OAuth-style device-authorization
bootstrap of personal API keys (ADR-055). Idempotent.

Revision ID: f7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-05-03 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f7b8c9d0e1f2"
down_revision: Union[str, None] = "f6a7b8c9d0e1"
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
    """Create the device_codes table + lookup indexes."""
    if not _table_exists("device_codes"):
        op.create_table(
            "device_codes",
            sa.Column("id", sa.Integer(), primary_key=True),
            # Opaque secret returned to the agent; agent presents it to /poll.
            sa.Column("device_code", sa.String(64), nullable=False, unique=True),
            # Short human-friendly code (e.g. "ABCD-1234") shown to the agent
            # so the user can type it into /device in their browser.
            sa.Column("user_code", sa.String(16), nullable=False, unique=True),
            # pending / approved / denied / expired / consumed
            sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
            # Optional human label the agent supplied at /start (e.g. "Claude Desktop").
            sa.Column("client_name", sa.String(255), nullable=True),
            # Set when the user approves; null while pending.
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            # The minted API key row. Plaintext lives in api_key_plain
            # below until the next successful /poll consumes it.
            sa.Column(
                "api_key_id",
                sa.Integer(),
                sa.ForeignKey("api_keys.id", ondelete="SET NULL"),
                nullable=True,
            ),
            # The plaintext lk_live_<...> key, ONLY between approve and the
            # next /poll. Cleared on consumption. Sweep job deletes
            # expired/consumed rows entirely.
            sa.Column("api_key_plain", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("approved_at", sa.DateTime(), nullable=True),
            sa.Column("consumed_at", sa.DateTime(), nullable=True),
            sa.Column("last_polled_at", sa.DateTime(), nullable=True),
        )

    if not _index_exists("ix_device_codes_user_code"):
        op.create_index(
            "ix_device_codes_user_code", "device_codes", ["user_code"]
        )
    if not _index_exists("ix_device_codes_status"):
        # Used by the sweep job: "find expired/consumed rows older than X".
        op.create_index(
            "ix_device_codes_status", "device_codes", ["status", "expires_at"]
        )


def downgrade() -> None:
    """Best-effort, idempotent reversal."""
    if _index_exists("ix_device_codes_status"):
        op.drop_index("ix_device_codes_status", table_name="device_codes")
    if _index_exists("ix_device_codes_user_code"):
        op.drop_index("ix_device_codes_user_code", table_name="device_codes")
    if _table_exists("device_codes"):
        op.drop_table("device_codes")
