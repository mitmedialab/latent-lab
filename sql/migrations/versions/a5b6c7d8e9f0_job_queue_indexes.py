"""job_queue_indexes

Two indexes for the v2 job queue. A batch of N items enqueues 4N jobs, and
both hot statements scanned the whole table:

- the claim (queued rows ordered by priority DESC, id, first runnable one)
  evaluated its dependency check for every queued row and sorted them —
  about 95 ms per claim with 100k queued jobs, 0.1 ms with
  ``ix_job_queue_order``;
- ``enqueue``'s dedupe lookup by ``key`` over queued / running / done rows
  cannot use the partial unique index (which leaves ``done`` out) and was a
  sequential scan per enqueue — ``ix_job_key``.

``IF NOT EXISTS``: a database created after the model gained these indexes
already has them from the phase 1 migration's ``create_all``.

Revision ID: a5b6c7d8e9f0
Revises: f4a5b6c7d8e9
Create Date: 2026-11-18
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a5b6c7d8e9f0"
down_revision: Union[str, None] = "f4a5b6c7d8e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_job_queue_order "
        "ON job (priority DESC, id) WHERE state = 'queued'"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_job_key ON job (key, id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_job_key")
    op.execute("DROP INDEX IF EXISTS ix_job_queue_order")
