"""generate_p0_conversations

P0 of the Generate feature (ADR-073): the generation plane —
generation_conversation (the planning chat + the server-stored Plan the
approve endpoint executes), generation_message (resumable transcript),
and generation_credential (Fernet-ciphertext source credentials captured
in-chat, ADR-057).

Frozen to the Generate table list (same discipline as P1/P3/P5: a bare
create_all would create future-phase tables early and collide with their
own migrations).

Revision ID: f4a5b6c7d8e9
Revises: e3f4a5b6c7d8
Create Date: 2026-08-31
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from shared.database.v2.models import V2Base

# revision identifiers, used by Alembic.
revision: str = "f4a5b6c7d8e9"
down_revision: Union[str, None] = "e3f4a5b6c7d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_GENERATE_TABLES = [
    # drop order (dependents first); create order is reversed by metadata
    "generation_credential",
    "generation_message",
    "generation_conversation",
]


def upgrade() -> None:
    bind = op.get_bind()
    tables = [V2Base.metadata.tables[name] for name in reversed(_GENERATE_TABLES)]
    V2Base.metadata.create_all(bind=bind, tables=tables, checkfirst=False)


def downgrade() -> None:
    bind = op.get_bind()
    for table in _GENERATE_TABLES:
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
