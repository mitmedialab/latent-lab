"""redesign_p1_foundations

Phase 1 of the backend redesign (ADR-068): creates the v2 content-plane,
embedding-plane, and execution-plane tables alongside the legacy schema, and
enables the pgvector extension. Nothing reads or writes these tables until
Phase 2 — this migration is pure substrate and changes no behavior.

Tables: source, item, item_version, chunk_set, chunk, metadata_field,
embedding_space, chunk_embedding, item_embedding, space_alignment, job,
dataset_event, dataset_event_seq.

Requires the pgvector extension to be installable:
  - Docker/K8s: the compose files now use the pgvector/pgvector:pg15 image.
  - Cloud SQL: pgvector is available; CREATE EXTENSION just works.
  - Electron/native: Postgres.app bundles pgvector; Homebrew users need
    `brew install pgvector`. The migration fails with guidance otherwise.

Revision ID: b0c1d2e3f4a5
Revises: a9b0c1d2e3f4
Create Date: 2026-07-30
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from shared.database.v2.models import V2Base

# revision identifiers, used by Alembic.
revision: str = "b0c1d2e3f4a5"
down_revision: Union[str, None] = "a9b0c1d2e3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_V2_TABLES = [
    # drop order (dependents first); create order is reversed by metadata
    "dataset_event",
    "dataset_event_seq",
    "job",
    "space_alignment",
    "item_embedding",
    "chunk_embedding",
    "embedding_space",
    "metadata_field",
    "chunk",
    "chunk_set",
    "item_version",
    "item",
    "source",
]


def upgrade() -> None:
    bind = op.get_bind()
    try:
        bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    except Exception as e:
        raise RuntimeError(
            "The pgvector extension could not be enabled. "
            "Docker/K8s: use the pgvector/pgvector:pg15 image (compose files "
            "in this repo already do). Cloud SQL: pgvector is supported — "
            "check the database user's privileges. Electron/native macOS: "
            "Postgres.app bundles pgvector; with Homebrew run "
            "`brew install pgvector` and restart Postgres. "
            f"Underlying error: {e}"
        ) from e

    # Freeze this migration to the PHASE 1 table set. V2Base.metadata grows
    # with later phases (projection tables arrived with c1d2e3f4a5b6); a bare
    # create_all here would create future-phase tables early and collide with
    # their own migrations.
    p1_tables = [
        V2Base.metadata.tables[name] for name in reversed(_V2_TABLES)
    ]
    V2Base.metadata.create_all(bind=bind, tables=p1_tables, checkfirst=False)


def downgrade() -> None:
    bind = op.get_bind()
    for table in _V2_TABLES:
        bind.execute(sa.text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))
    # The extension is left installed: other objects may use it and
    # dropping it is an operator decision.
