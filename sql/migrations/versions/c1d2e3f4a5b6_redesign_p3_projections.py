"""redesign_p3_projections

Phase 3 subset of the analysis plane: ``projection`` (generational 2D
layouts, spec §5.2) and ``projection_point``. Generations coexist —
refits build alongside the promoted layout and promotion flips a state
pointer; points cascade with their projection.

Revision ID: c1d2e3f4a5b6
Revises: b0c1d2e3f4a5
Create Date: 2026-07-31
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from shared.database.v2.models import Projection, ProjectionPoint, V2Base

# revision identifiers, used by Alembic.
revision: str = "c1d2e3f4a5b6"
down_revision: Union[str, None] = "b0c1d2e3f4a5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    V2Base.metadata.create_all(
        bind=bind,
        tables=[Projection.__table__, ProjectionPoint.__table__],
        checkfirst=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text('DROP TABLE IF EXISTS "projection_point" CASCADE'))
    bind.execute(sa.text('DROP TABLE IF EXISTS "projection" CASCADE'))
