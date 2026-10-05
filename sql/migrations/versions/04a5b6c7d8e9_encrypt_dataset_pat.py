"""encrypt_dataset_pat

Replaces ``dataset.auth_secret_name`` (an env-var name that pointed at
a server-side secret) with ``dataset.auth_secret_ciphertext`` (a
Fernet-encrypted token stored per-dataset). Lets a hosted multi-tenant
deployment accept private-repo PATs from end users without an admin
having to mint server env vars and restart the processing server.

The old column is dropped — operator-owned env-var-based auth is gone;
all auth tokens live in encrypted at-rest storage going forward.

Revision ID: 04a5b6c7d8e9
Revises: f3a4b5c6d7e8
Create Date: 2026-05-15 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "04a5b6c7d8e9"
down_revision: Union[str, None] = "f3a4b5c6d7e8"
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
    if not _column_exists("dataset", "auth_secret_ciphertext"):
        op.add_column(
            "dataset",
            sa.Column("auth_secret_ciphertext", sa.Text(), nullable=True),
        )
    if _column_exists("dataset", "auth_secret_name"):
        op.drop_column("dataset", "auth_secret_name")


def downgrade() -> None:
    if not _column_exists("dataset", "auth_secret_name"):
        op.add_column(
            "dataset",
            sa.Column("auth_secret_name", sa.String(128), nullable=True),
        )
    if _column_exists("dataset", "auth_secret_ciphertext"):
        op.drop_column("dataset", "auth_secret_ciphertext")
