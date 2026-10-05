"""redesign_p5_topics

Phase 5 of the backend redesign (ADR-072): the unified topic system —
topic_set (per-producer generations), topic_node (canonical topics +
persisted depth tree; named topic_node because the legacy schema owns
"topic"), topic_member (canonical LLM-asserted membership, D15), and
item_topic_extraction (content-keyed raw-extraction cache, so full
rebuilds re-harmonize without re-paying the LLM).

Frozen to the Phase 5 table list (same discipline as P1/P3: a bare
create_all would create future-phase tables early and collide with their
own migrations).

Revision ID: e3f4a5b6c7d8
Revises: c1d2e3f4a5b6
Create Date: 2026-08-13
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from shared.database.v2.models import V2Base

# revision identifiers, used by Alembic.
revision: str = "e3f4a5b6c7d8"
down_revision: Union[str, None] = "c1d2e3f4a5b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_P5_TABLES = [
    # drop order (dependents first); create order is reversed by metadata
    "item_topic_extraction",
    "topic_member",
    "topic_node",
    "topic_set",
]


def upgrade() -> None:
    bind = op.get_bind()
    p5_tables = [V2Base.metadata.tables[name] for name in reversed(_P5_TABLES)]
    V2Base.metadata.create_all(bind=bind, tables=p5_tables, checkfirst=False)


def downgrade() -> None:
    bind = op.get_bind()
    for table in _P5_TABLES:
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
