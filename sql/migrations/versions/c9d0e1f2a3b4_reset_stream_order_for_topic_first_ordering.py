"""reset_stream_order_for_topic_first_ordering

One-shot data migration (no schema change) for the topic-first stream
ordering change (see docs/superpowers/specs/2026-07-21-topic-first-stream-
ordering-design.md). Existing datasets already have a complete uniform-
random ``stream_order`` permutation assigned by the lazy backfill helper
``DatasetTable.ensure_stream_order``, which no-ops once every row is
non-null — so without this reset they would never pick up the new
topic-first algorithm.

Resets every ``reduced_object.stream_order`` to NULL. The next time each
dataset is opened, the unchanged lazy-backfill call path
(``/data/bounds``, ``/data?sort=stream``) sees every row NULL again and
re-runs ``ensure_stream_order`` — now with the topic-first permutation.

Single unconditional UPDATE in one transaction: no partial-NULL window a
concurrent request could observe mid-migration.

``downgrade()`` is a no-op: there is no meaningful way to restore an erased
permutation, and NULL is the column's normal pre-backfill state anyway.

Revision ID: c9d0e1f2a3b4
Revises: a7b8c9d0e1f2
Create Date: 2026-07-21 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op


revision: str = "c9d0e1f2a3b4"
down_revision: Union[str, None] = "a7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE reduced_object SET stream_order = NULL")


def downgrade() -> None:
    # No-op: there is no prior permutation to restore, and NULL is the
    # column's normal pre-backfill state anyway.
    pass
