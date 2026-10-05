"""add_tenants_and_user_tenant_link

Adds the `tenant` table plus `tenant_id` / `tenant_external_id`
columns on `users` for ADR-053 (tenant push-mode sources + iframe
SSO). Idempotent — mirrors the pattern used by earlier migrations.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-04-30 12:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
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
    """Create tenant table and link columns on users."""
    if not _table_exists("tenant"):
        op.create_table(
            "tenant",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("slug", sa.String(64), unique=True, nullable=False, index=True),
            sa.Column("name", sa.String(255), nullable=False),
            # 64-char hex (256-bit) HMAC secret for backend-to-backend
            # authentication on push endpoints.
            sa.Column("hmac_secret", sa.String(128), nullable=False),
            # PEM-encoded RS256 public key. The tenant holds the private
            # half; LatentLab only verifies. Nullable so HMAC-only
            # tenants (server-to-server only, no iframe SSO) are also
            # representable.
            sa.Column("jwt_public_key", sa.Text(), nullable=True),
            # Comma-separated list of origins that may frame the iframe
            # for this tenant (CSP frame-ancestors allowlist). Optional;
            # framing is denied when null.
            sa.Column("allowed_frame_origins", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        )

    # users.tenant_id (nullable FK) + users.tenant_external_id
    if not _column_exists("users", "tenant_id"):
        op.add_column(
            "users",
            sa.Column(
                "tenant_id",
                sa.Integer(),
                sa.ForeignKey("tenant.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
    if not _column_exists("users", "tenant_external_id"):
        op.add_column(
            "users",
            sa.Column("tenant_external_id", sa.String(255), nullable=True),
        )

    # Unique (tenant_id, tenant_external_id) so a tenant cannot
    # accidentally provision two LatentLab users for the same upstream user.
    if not _index_exists("ix_users_tenant_external_id_unique"):
        op.create_index(
            "ix_users_tenant_external_id_unique",
            "users",
            ["tenant_id", "tenant_external_id"],
            unique=True,
            postgresql_where=sa.text("tenant_id IS NOT NULL"),
        )


def downgrade() -> None:
    """Best-effort, idempotent reversal."""
    if _index_exists("ix_users_tenant_external_id_unique"):
        op.drop_index("ix_users_tenant_external_id_unique", table_name="users")
    if _column_exists("users", "tenant_external_id"):
        op.drop_column("users", "tenant_external_id")
    if _column_exists("users", "tenant_id"):
        op.drop_column("users", "tenant_id")
    if _table_exists("tenant"):
        op.drop_table("tenant")
