"""add_tenant_default_user_settings (ADR-056 Phase C)

Adds a JSON column to ``tenants`` so tenant admins can publish
a default ``PipelineSettings`` template that applies to every
user owned by that tenant — sitting between user and system in
the upload-time resolver chain (``user > tenant > system``).

User-tier settings always win over tenant. Tenant defaults are
NOT consulted at query-time (that stays admin-managed deployment
policy only — see ADR-056 §"Query-time resolution").

  tenants.default_user_settings JSON NOT NULL DEFAULT '{}'

Same shape as ``users.settings`` from Phase B.1: a flat dict
validated against the canonical ``PipelineSettings`` Pydantic
model on write via the new ``PATCH /tenants/{slug}/settings``
endpoint.

No data migration needed — existing tenants get the empty
default and behave identically to pre-Phase-C until a tenant
admin pushes a template.

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-05-12
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c0d1e2f3a4b5"
down_revision: Union[str, None] = "b9c0d1e2f3a4"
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
    if not _column_exists("tenant", "default_user_settings"):
        op.add_column(
            "tenant",
            sa.Column(
                "default_user_settings",
                sa.JSON(),
                nullable=False,
                server_default=sa.text("'{}'::json"),
            ),
        )


def downgrade() -> None:
    if _column_exists("tenant", "default_user_settings"):
        op.drop_column("tenant", "default_user_settings")
