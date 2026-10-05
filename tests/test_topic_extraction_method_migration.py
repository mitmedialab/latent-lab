"""Migration 2b3c4d5e6f7a_add_topic_extraction_method backfill semantics.

The regression this guards: bottom-up and top-down topics share the
``topic`` table with no discriminator, so datasets processed with both
methods served a mixed label set — the client rendered bottom-up labels
(positioned by UMAP-transforming the label embedding, i.e. anywhere)
while the user had Top-Down selected, and clicking such a label
highlighted points far from it.

Backfill contract:

  * A topic whose text matches a LEVEL-0 ``cluster_label`` of the SAME
    dataset → ``top_down`` (top-down runs write the same text to both
    tables, and cluster_label only holds the current generation).
  * Everything else (including stale top-down generations) → ``bottom_up``.
  * Rows already tagged are left alone (idempotency).
  * Matching never crosses datasets, and never matches sub-level labels.

SQLite doesn't have ``information_schema`` (used by the migration's
column-existence check), so we execute the migration's backfill SQL
constants directly — they are plain portable UPDATEs.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types

import pytest

sqlalchemy = pytest.importorskip("sqlalchemy")

# The migration module does ``from alembic import op`` at import time; only
# its BACKFILL_* SQL constants are exercised here, so a bare stub suffices in
# the lightweight test environment (alembic is not one of the test deps).
if "alembic" not in sys.modules:
    try:
        import alembic  # noqa: F401
    except Exception:
        _alembic_stub = types.ModuleType("alembic")
        _alembic_stub.op = types.SimpleNamespace()
        sys.modules["alembic"] = _alembic_stub

from sqlalchemy import (  # noqa: E402
    Column,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    insert,
    select,
    text,
)
from sqlalchemy.pool import StaticPool  # noqa: E402


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIGRATION_PATH = os.path.join(
    REPO_ROOT,
    "sql",
    "migrations",
    "versions",
    "2b3c4d5e6f7a_add_topic_extraction_method.py",
)


def _load_migration():
    spec = importlib.util.spec_from_file_location(
        "migration_add_topic_extraction_method", MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    meta = MetaData()
    topic = Table(
        "topic",
        meta,
        Column("id", Integer, primary_key=True),
        Column("dataset_id", Integer, nullable=False),
        Column("text", String, nullable=False),
        Column("extraction_method", String(20), nullable=True),
    )
    cluster_label = Table(
        "cluster_label",
        meta,
        Column("id", Integer, primary_key=True),
        Column("dataset_id", Integer, nullable=False),
        Column("hierarchy_level", Integer, nullable=False),
        Column("label", String, nullable=False),
    )
    meta.create_all(engine)
    yield engine, topic, cluster_label
    engine.dispose()


def _run_backfill(engine):
    migration = _load_migration()
    with engine.begin() as conn:
        conn.execute(text(migration.BACKFILL_TOP_DOWN))
        conn.execute(text(migration.BACKFILL_BOTTOM_UP))


def _methods_by_id(engine, topic):
    with engine.connect() as conn:
        rows = conn.execute(select(topic.c.id, topic.c.extraction_method)).all()
    return {row[0]: row[1] for row in rows}


def test_level0_label_match_tags_top_down(db):
    engine, topic, cluster_label = db
    with engine.begin() as conn:
        conn.execute(
            insert(topic),
            [
                {"id": 1, "dataset_id": 1, "text": "machine learning"},
                {"id": 2, "dataset_id": 1, "text": "an old stale label"},
            ],
        )
        conn.execute(
            insert(cluster_label),
            [{"id": 1, "dataset_id": 1, "hierarchy_level": 0, "label": "machine learning"}],
        )

    _run_backfill(engine)

    methods = _methods_by_id(engine, topic)
    assert methods[1] == "top_down"
    assert methods[2] == "bottom_up"


def test_match_does_not_cross_datasets(db):
    engine, topic, cluster_label = db
    with engine.begin() as conn:
        # Same text, but the cluster label belongs to another dataset.
        conn.execute(
            insert(topic),
            [{"id": 1, "dataset_id": 2, "text": "machine learning"}],
        )
        conn.execute(
            insert(cluster_label),
            [{"id": 1, "dataset_id": 1, "hierarchy_level": 0, "label": "machine learning"}],
        )

    _run_backfill(engine)

    assert _methods_by_id(engine, topic)[1] == "bottom_up"


def test_sub_level_labels_do_not_match(db):
    engine, topic, cluster_label = db
    with engine.begin() as conn:
        # Only level-0 labels are mirrored into the topic table by the
        # pipeline; a same-text sub-cluster label must not claim a
        # bottom-up topic.
        conn.execute(
            insert(topic),
            [{"id": 1, "dataset_id": 1, "text": "fine grained theme"}],
        )
        conn.execute(
            insert(cluster_label),
            [{"id": 1, "dataset_id": 1, "hierarchy_level": 1, "label": "fine grained theme"}],
        )

    _run_backfill(engine)

    assert _methods_by_id(engine, topic)[1] == "bottom_up"


def test_already_tagged_rows_are_untouched(db):
    engine, topic, cluster_label = db
    with engine.begin() as conn:
        conn.execute(
            insert(topic),
            [
                # Deliberately "wrong" relative to the label table — the
                # backfill must not second-guess an existing tag.
                {"id": 1, "dataset_id": 1, "text": "machine learning", "extraction_method": "bottom_up"},
                {"id": 2, "dataset_id": 1, "text": "untagged", "extraction_method": None},
            ],
        )
        conn.execute(
            insert(cluster_label),
            [{"id": 1, "dataset_id": 1, "hierarchy_level": 0, "label": "machine learning"}],
        )

    _run_backfill(engine)
    _run_backfill(engine)  # idempotent

    methods = _methods_by_id(engine, topic)
    assert methods[1] == "bottom_up"
    assert methods[2] == "bottom_up"


def test_no_rows_left_null(db):
    engine, topic, cluster_label = db
    with engine.begin() as conn:
        conn.execute(
            insert(topic),
            [
                {"id": i, "dataset_id": 1, "text": f"topic {i}"}
                for i in range(1, 6)
            ],
        )

    _run_backfill(engine)

    assert all(m is not None for m in _methods_by_id(engine, topic).values())
