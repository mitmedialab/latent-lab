"""fix_sisters_column_type

The Object.sisters / ReducedObject.sisters columns are declared as
``Mapped[Optional[int]]`` in the SQLAlchemy model (shared/database/
database.py:130, :186) and as ``sa.Integer()`` in migration
6d10f3dcfa6e_add_centroid_embedding. The pipeline writes a single
scalar sister-group ID per row.

But at least one long-lived production database has
the column typed ``integer[]`` — predating any migration in this
chain. The mismatch was invisible until a CSV upload finally reached
the bulk INSERT step on 2026-05-06 and crashed with::

    column "sisters" is of type integer[] but expression is of type integer

This migration normalises the column type to plain ``integer`` on any
deployment where it's wrong. Idempotent: skips if the type is already
``integer``. Preserves existing data by taking the first element of
the array (the field has only ever held single-element arrays in
practice — sister groups are 1:1 per chunk in current code paths).

Revision ID: a8b9c0d1e2f3
Revises: f7b8c9d0e1f2
Create Date: 2026-05-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a8b9c0d1e2f3"
down_revision: Union[str, None] = "f7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _sisters_column_type(table_name: str) -> str:
    """Return the lowercase Postgres data_type for <table>.sisters, or
    empty string if the column doesn't exist."""
    bind = op.get_bind()
    res = bind.execute(
        sa.text(
            """
            SELECT data_type
            FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = :t
              AND column_name = 'sisters'
            LIMIT 1
            """
        ),
        {"t": table_name},
    )
    row = res.first()
    return (row[0] or "").lower() if row else ""


def _normalise(table_name: str) -> None:
    """ALTER ... TYPE integer if the column is currently an array."""
    current = _sisters_column_type(table_name)
    # information_schema reports array-typed columns as "ARRAY" with the
    # element type living in the element_types view. Empty string means
    # the column doesn't exist on this deployment yet — nothing to do.
    if current == "array":
        op.execute(
            sa.text(
                f'ALTER TABLE "{table_name}" '
                f'ALTER COLUMN sisters TYPE integer '
                f'USING (sisters[1])'
            )
        )


def upgrade() -> None:
    _normalise("object")
    _normalise("reduced_object")


def downgrade() -> None:
    # Best-effort reverse: re-array-ify if we converted on upgrade.
    # We can't know which deployments had the broken type to begin with,
    # so make this a no-op rather than risk an unrequested cast.
    pass
