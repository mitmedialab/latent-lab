"""scrub_dataset_plaintext_secrets

Security remediation: every dataset row was stamped with a plaintext
copy of the deployment's ``OPENAI_API_KEY`` (``dataset.api_key``) at
creation, and legacy rows may still carry a plaintext ``password``.
Neither column is read anywhere in the codebase — the pipeline resolves
provider keys via the layered settings resolver (env → system settings →
per-user), never from the dataset row.

This migration:

  1. makes ``dataset.api_key`` nullable (it was NOT NULL, which is the
     only reason creation code paths had to stamp a value into it), and
  2. nulls out all existing ``api_key`` and ``password`` values.

The columns themselves are kept (nullable, always NULL going forward)
so ORM models and any external SQL keep working until the schema
redesign drops them properly.

Irreversible by design — the downgrade cannot restore secrets that
should never have been stored, and must not re-add a NOT NULL
constraint over NULL data.

Revision ID: a9b0c1d2e3f4
Revises: e1f2a3b4c5d6
Create Date: 2026-07-30
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a9b0c1d2e3f4"
down_revision: Union[str, None] = "e1f2a3b4c5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("dataset", "api_key", existing_type=sa.String(), nullable=True)
    op.execute("UPDATE dataset SET api_key = NULL WHERE api_key IS NOT NULL")
    op.execute("UPDATE dataset SET password = NULL WHERE password IS NOT NULL")


def downgrade() -> None:
    # Intentionally a no-op: secrets cannot (and must not) be restored,
    # and reinstating NOT NULL on api_key would fail over NULL rows.
    pass
