"""unique_dataset_slug

``dataset.slug`` is the URL path segment a map opens under and the prefix
every stored object of the dataset is keyed by (``data/<slug>/``,
``thumbnails/<slug>/``), yet nothing enforced that two rows cannot share
one: the sheet and folder doors stored the client-chosen slug as sent, and
``get_record_by_slug`` returned whichever row came first. The doors now
refuse a taken slug (409) before writing anything; this index is the
database's guarantee behind that check.

Existing duplicates are renamed first — every row but the lowest id of a
slug group becomes ``<slug>-<id>`` — so the index can be created. A renamed
row keeps its stored objects under the OLD prefix (the pipeline keys
storage by slug), so its thumbnails / atlas and ``converted_data.csv`` are
no longer found under its new slug until it is reprocessed; duplicates were
never meant to exist, and which of the two rows the old slug opened was
arbitrary.

``IF NOT EXISTS``: a database created after the model gained this index
already has it from ``create_all``.

Revision ID: b7c8d9e0f1a2
Revises: a5b6c7d8e9f0
Create Date: 2026-12-23
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7c8d9e0f1a2"
down_revision: Union[str, None] = "a5b6c7d8e9f0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # De-duplicate: keep the lowest id of each slug group as is, suffix the
    # rest with their id (ids are unique, so the result is too). Standard
    # SQL — a correlated subquery, no vendor-specific CTE features.
    op.execute(
        "UPDATE dataset SET slug = slug || '-' || id "
        "WHERE id <> (SELECT MIN(d2.id) FROM dataset d2 WHERE d2.slug = dataset.slug)"
    )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_dataset_slug ON dataset (slug)")


def downgrade() -> None:
    # The renames are not undone: the old slugs were ambiguous.
    op.execute("DROP INDEX IF EXISTS uq_dataset_slug")
