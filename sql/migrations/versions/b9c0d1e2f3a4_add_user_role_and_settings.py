"""add_user_role_and_settings (ADR-056 Phase B)

Adds two columns to the ``users`` table to support per-user
settings + minimal RBAC:

  * ``role``    — TEXT NOT NULL DEFAULT 'user'. Two values:
                  'user' (default) and 'admin'. Admins can
                  PATCH /system-settings, promote/demote others.
  * ``settings`` — JSON NOT NULL DEFAULT '{}'. Per-user
                  PipelineSettings overrides; merged into the
                  effective config at upload-time.

One-time backfill on upgrade: every existing LatentLab-native user
(tenant_id IS NULL) is auto-promoted to 'admin'. SaaS partner
users (tenant_id IS NOT NULL — see ADR-053) stay as 'user'.
This is the loose-start posture from ADR-056: existing
deployments retain today's "any signed-in user can PATCH
/system-settings" behavior on day one. Tightening is opt-out via
``make user demote email=...``.

Post-migration new users default to 'user'. Promoting them to
admin requires either ``BOOTSTRAP_ADMIN_EMAIL`` env match at
sign-in time or explicit Makefile invocation.

Revision ID: b9c0d1e2f3a4
Revises: a8b9c0d1e2f3
Create Date: 2026-05-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b9c0d1e2f3a4"
down_revision: Union[str, None] = "a8b9c0d1e2f3"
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
    # Add role column with default 'user' so existing rows pick up the
    # default without a separate UPDATE. We then run the auto-promote
    # backfill below for the loose-start posture.
    if not _column_exists("users", "role"):
        op.add_column(
            "users",
            sa.Column("role", sa.Text(), nullable=False, server_default="user"),
        )

    if not _column_exists("users", "settings"):
        # JSON default '{}'. NOT NULL keeps the resolver code simple
        # (always a dict, never a None to guard).
        op.add_column(
            "users",
            sa.Column(
                "settings",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'::json"),
            ),
        )

    # Auto-promote existing LatentLab-native users to admin.
    # Tenant users (SaaS partner accounts from ADR-053) stay as 'user'.
    # Idempotent: only flips rows that are currently default 'user'.
    op.execute(
        sa.text(
            "UPDATE users "
            "SET role = 'admin' "
            "WHERE tenant_id IS NULL AND role = 'user'"
        )
    )


def downgrade() -> None:
    if _column_exists("users", "settings"):
        op.drop_column("users", "settings")
    if _column_exists("users", "role"):
        op.drop_column("users", "role")
