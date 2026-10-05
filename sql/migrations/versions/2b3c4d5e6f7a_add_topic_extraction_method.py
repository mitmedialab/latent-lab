"""add_topic_extraction_method

Adds ``topic.extraction_method`` ("bottom_up" | "top_down") so the two
topic pipelines — per-item bottom-up extraction and top-down cluster
labelling — stop being indistinguishable in storage. Without the tag,
datasets processed with both methods (or reprocessed across methods)
serve a mixed label set from ``/dataset/{id}/topics`` and the client
renders bottom-up labels while the user has Top-Down selected, placing
labels far from the clusters they name.

Backfill for existing rows:

  * ``top_down``  — the topic's text matches a level-0 ``cluster_label``
    row of the same dataset. Top-down processing writes the same label
    text to both tables in one run, and ``cluster_label`` only ever
    holds the *current* generation (it is cleared on every top-down
    re-run), so this identifies the live top-down label set.
  * ``bottom_up`` — everything else. This includes stale top-down
    topics from superseded processing runs; those are garbage either
    way and are purged by the next full reprocess.

The column stays nullable: NULL means "legacy/unknown" and readers
treat it as matching either method.

Revision ID: 2b3c4d5e6f7a
Revises: 1a2b3c4d5e6f
Create Date: 2026-07-22 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "2b3c4d5e6f7a"
down_revision: Union[str, None] = "1a2b3c4d5e6f"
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
    ).first()
    return res is not None


BACKFILL_TOP_DOWN = """
    UPDATE topic
    SET extraction_method = 'top_down'
    WHERE extraction_method IS NULL
      AND EXISTS (
        SELECT 1 FROM cluster_label cl
        WHERE cl.dataset_id = topic.dataset_id
          AND cl.hierarchy_level = 0
          AND cl.label = topic.text
      )
"""

BACKFILL_BOTTOM_UP = """
    UPDATE topic
    SET extraction_method = 'bottom_up'
    WHERE extraction_method IS NULL
"""


def upgrade() -> None:
    if not _column_exists("topic", "extraction_method"):
        op.add_column(
            "topic",
            sa.Column("extraction_method", sa.String(20), nullable=True),
        )

    bind = op.get_bind()
    bind.execute(sa.text(BACKFILL_TOP_DOWN))
    bind.execute(sa.text(BACKFILL_BOTTOM_UP))


def downgrade() -> None:
    if _column_exists("topic", "extraction_method"):
        op.drop_column("topic", "extraction_method")
