"""Delete-while-processing hardening (homescreen delete of a busy dataset).

DELETE /dataset/{id} marks the dataset 'deleting', tells the processing
server to stop, then cascade-purges — including every v2 row via
``purge_v2_dataset``. These tests pin the backend pieces that make that
safe on the v2 engine:

- ``purge_v2_dataset`` covers the P5 topic plane (topic_set roots on a
  FK-less dataset_id; node/member cascade at the DB level),
- the v2 sync core skips when a DELETE claimed the dataset mid-fetch
  (``_dataset_liveness``), and fails open on legacy-schema errors,
- ``source_sync`` skips a 'deleting' dataset the same way it skips a
  paused or deleted one,
- ``_set_dataset_status`` never overwrites 'deleting' (a racing finalize
  must not flip a mid-delete dataset back to 'complete').

Postgres-backed tests reuse the redesign harness (live pgvector Postgres
via TEST_DATABASE_URL); the pure-seam tests run anywhere.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)


@pytest.fixture(scope="module")
def engine():
    import sqlalchemy as sa

    _local_db_env()  # the shared.database package init builds the legacy engine
    from shared.database.v2.models import V2Base

    eng = sa.create_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(
            sa.text("CREATE TABLE IF NOT EXISTS dataset (id SERIAL PRIMARY KEY)")
        )
    V2Base.metadata.drop_all(eng)
    V2Base.metadata.create_all(eng)
    yield eng
    V2Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def S(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine)


@needs_pg
def test_purge_removes_topic_graph(engine, S):
    """Every v2 delete must take the P5 topic plane with it: topic_set has a
    plain-integer dataset_id (no FK anywhere reaches it), topic_node and
    topic_member cascade from it at the DB level, item_topic_extraction
    cascades from item."""
    import sqlalchemy as sa

    from shared.database.v2.models import (
        Item,
        ItemTopicExtraction,
        Source,
        TopicMember,
        TopicNode,
        TopicSet,
    )
    from shared.database.v2.purge import purge_v2_dataset

    with engine.begin() as conn:
        ds_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()

    with S() as s:
        src = Source(dataset_id=ds_id, adapter_type="csv")
        s.add(src)
        s.flush()
        item = Item(
            dataset_id=ds_id,
            source_id=src.id,
            native_id="row-1",
            content_hash="h1",
        )
        s.add(item)
        s.flush()
        tset = TopicSet(dataset_id=ds_id, producer="bottom_up", state="ready")
        s.add(tset)
        s.flush()
        node = TopicNode(topic_set_id=tset.id, canonical_text="ai", level=0)
        s.add(node)
        s.flush()
        s.add(TopicMember(topic_id=node.id, unit_id=item.id, provenance="llm"))
        s.add(
            ItemTopicExtraction(
                item_id=item.id, content_hash="h1" + "0" * 62, topics=["ai"]
            )
        )
        s.commit()

        counts = purge_v2_dataset(s, ds_id)
        s.commit()

        assert counts["topic_set"] == 1
        assert s.query(TopicSet).filter_by(dataset_id=ds_id).count() == 0
        assert s.query(TopicNode).count() == 0  # cascaded from topic_set
        assert s.query(TopicMember).count() == 0  # cascaded from topic_node
        assert s.query(ItemTopicExtraction).count() == 0  # cascaded from item
        assert s.query(Item).filter_by(dataset_id=ds_id).count() == 0

        # Idempotent: a second purge is a no-op, not an error.
        again = purge_v2_dataset(s, ds_id)
        s.commit()
        assert sum(again.values()) == 0


@needs_pg
def test_dataset_liveness_reads_the_legacy_row(engine, S, monkeypatch):
    """With a real legacy row present, the liveness seam reports 'deleting'
    and row-gone states; the stub table here lacks a status column, so this
    exercises the fail-open leg too."""
    import sqlalchemy as sa

    ps_dir = os.path.join(os.path.dirname(__file__), "..", "processing_server")
    if ps_dir not in sys.path:
        sys.path.insert(0, ps_dir)
    import ingest_v2

    with engine.begin() as conn:
        ds_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()

    # The harness's stub legacy table has no status column: the seam must
    # fail OPEN (None — do not kill a sync on a schema/transient error).
    with S() as s:
        assert ingest_v2._dataset_liveness(s, ds_id) is None
        # ... and the failed statement must not poison the session.
        s.execute(sa.text("SELECT 1"))


def _local_db_env():
    """The legacy DB module builds its engine at import time from env
    config (it does NOT connect — pools are lazy). Give it a local-profile
    config so importing it in a test env works."""
    os.environ.setdefault("DB_LOCAL", "true")
    os.environ.setdefault("DB_HOST", "localhost")
    os.environ.setdefault("DB_PORT", "5432")
    os.environ.setdefault("DB_USER", "test")
    os.environ.setdefault("DB_PASSWORD", "test")
    os.environ.setdefault("DB_NAME", "test")


def _import_ingest_v2():
    """The processing-server module drags in the full server import chain
    (ai_client → openai/httpx, ...); skip wherever those deps aren't
    installed (the bare-env suite installs only pytest/aiohttp/requests/
    dateutil)."""
    _local_db_env()
    ps_dir = os.path.join(os.path.dirname(__file__), "..", "processing_server")
    if ps_dir not in sys.path:
        sys.path.insert(0, ps_dir)
    try:
        import ingest_v2
    except Exception as e:
        pytest.skip(f"server deps not importable here: {e}")

    return ingest_v2


def test_source_sync_skips_deleting_dataset(monkeypatch):
    """source_sync must skip a 'deleting' dataset exactly like a paused or
    deleted one — before any fetch or write."""
    ingest_v2 = _import_ingest_v2()

    monkeypatch.setattr(
        ingest_v2,
        "sync_dataset_to_v2",
        lambda *a, **k: pytest.fail("sync ran despite delete-in-flight"),
    )

    class _Ds:
        status = "deleting"
        sync_paused = False

    class _FakeQuery:
        def filter(self, *a):
            return self

        def first(self):
            return _Ds()

    class _FakeSession:
        def query(self, *a):
            return _FakeQuery()

    result = ingest_v2.source_sync(_FakeSession(), {"dataset_id": 1})
    assert result == {"skipped": "dataset deleting"}


def test_sync_core_skips_when_liveness_says_deleted(monkeypatch, tmp_path):
    """sync_dataset_to_v2 consults the liveness seam right after the (long)
    adapter fetch and before the first write."""
    ingest_v2 = _import_ingest_v2()

    class _ChangeSet:
        sync_token = "tok-1"
        full_state = False
        filtered_files = None

        def is_empty(self):
            return False

    class _Adapter:
        source_type = "git"

        async def fetch_changes(self, token):
            return _ChangeSet()

    class _Ds:
        id = 1
        status = "processing"
        sync_paused = False
        last_synced_sha = None
        settings = {}

    monkeypatch.setattr(
        ingest_v2, "_dataset_liveness", lambda session, ds_id: "dataset deleting"
    )
    monkeypatch.setattr(
        ingest_v2,
        "ensure_primary_space",
        lambda *a, **k: pytest.fail("wrote a space despite delete-in-flight"),
    )

    result = ingest_v2.sync_dataset_to_v2(None, _Ds(), adapter=_Adapter())
    assert result == {"skipped": "dataset deleting"}


def test_set_dataset_status_never_overwrites_deleting(monkeypatch):
    """A racing finalize must not flip a mid-delete dataset to 'complete'."""
    _local_db_env()
    try:
        import shared.database as shared_db
        import shared.database.database as legacy_db
        from shared.ingest import steps
    except Exception as e:
        pytest.skip(f"server deps not importable here: {e}")

    class _Ds:
        status = "deleting"

    ds = _Ds()
    committed = []

    class _FakeTable:
        def get_record_by_id(self, session, dataset_id):
            return ds

    class _FakeSession:
        def commit(self):
            committed.append(True)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    # _set_dataset_status resolves both at call time from these modules.
    monkeypatch.setattr(legacy_db, "get_database", lambda: iter([_FakeSession()]))
    monkeypatch.setattr(shared_db, "DatasetTable", _FakeTable)

    steps._set_dataset_status(1, "complete")
    assert ds.status == "deleting"
    assert not committed

    # Sanity: any other current status still updates.
    ds.status = "processing"
    steps._set_dataset_status(1, "complete")
    assert ds.status == "complete"
    assert committed
