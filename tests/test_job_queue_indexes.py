"""The v2 job queue's two hot statements must be index-served.

A batch of N items enqueues 4N jobs. Measured on PostgreSQL 16 with 100k
queued jobs: the claim took ~95 ms without ``ix_job_queue_order`` (it
checked dependencies for every queued row, then sorted) and 0.1 ms with
it; ``enqueue``'s dedupe lookup by key was a sequential scan without
``ix_job_key``. A 25,000-message mail sync is 100,000 claims.
"""

import os
import re

import pytest

sa = pytest.importorskip("sqlalchemy")
pytest.importorskip("pgvector")

from sqlalchemy.dialects import postgresql  # noqa: E402
from sqlalchemy.schema import CreateIndex  # noqa: E402

MIGRATION = os.path.join(
    os.path.dirname(__file__), "..", "sql", "migrations", "versions",
    "a5b6c7d8e9f0_job_queue_indexes.py",
)


def _ddl(name: str) -> str:
    from shared.database.v2.models import Job

    index = next(i for i in Job.__table__.indexes if i.name == name)
    return " ".join(str(CreateIndex(index).compile(dialect=postgresql.dialect())).split())


def test_the_claim_order_is_a_partial_index_over_queued_jobs():
    ddl = _ddl("ix_job_queue_order")
    assert "(priority DESC, id)" in ddl and "WHERE state = 'queued'" in ddl


def test_the_dedupe_lookup_has_a_key_index_that_covers_done_rows():
    ddl = _ddl("ix_job_key")
    assert "(key, id)" in ddl and "WHERE" not in ddl and "UNIQUE" not in ddl


def test_the_migration_creates_the_same_indexes_idempotently():
    source = open(MIGRATION).read()
    # Idempotent: a database created after the model gained the indexes has
    # them already, from the phase 1 migration's create_all.
    created = re.findall(r"CREATE INDEX IF NOT EXISTS (\w+)", source)
    assert created == ["ix_job_queue_order", "ix_job_key"]
    assert "ON job (priority DESC, id) WHERE state = 'queued'" in source
    assert "ON job (key, id)" in source
    assert 'down_revision: Union[str, None] = "f4a5b6c7d8e9"' in source
