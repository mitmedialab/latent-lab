"""merge_topic_extraction_and_stream_reset

Merge point for two migration branches:

  * ``2b3c4d5e6f7a`` — add_topic_extraction_method (dev, ADR-066)
  * ``c9d0e1f2a3b4`` — reset_stream_order_for_topic_first_ordering
    (progressive-load branch)

Both branched off ``a7b8c9d0e1f2``'s lineage independently, leaving the
graph with two heads, and ``alembic upgrade head`` refuses to run with
multiple heads (the ``db-migrate`` container exits 1). This no-op
revision joins them: a database sitting on either head applies the
branch it is missing and converges here.

Revision ID: e1f2a3b4c5d6
Revises: 2b3c4d5e6f7a, c9d0e1f2a3b4
Create Date: 2026-07-29 00:00:00.000000
"""

from typing import Sequence, Union


revision: str = "e1f2a3b4c5d6"
down_revision: Union[str, Sequence[str], None] = ("2b3c4d5e6f7a", "c9d0e1f2a3b4")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
