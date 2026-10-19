"""Phase 2 completion: live-source → v2 engine bridge, against REAL git.

A local origin repository stands in for GitHub; the real GitSourceAdapter
(clone, fetch, diff-by-SHA) drives the real sync core
(``ingest_v2.sync_dataset_to_v2``) with the real queue + handlers against
live pgvector Postgres. Faked: the embedding provider call, and the
legacy-dataset row (a stub object carrying the columns the sync reads —
the legacy schema itself is exercised by the app-server suite).

Verifies the semantics the legacy watcher lacks:
- the MODIFIED leg reprocesses exactly the changed file,
- renames relink with zero recompute,
- deletes retract,
- the sync token persists ONLY AFTER the batch commits (at-least-once).
"""

import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")


def _has_git() -> bool:
    try:
        subprocess.run(["git", "--version"], capture_output=True, check=True)
        return True
    except Exception:
        return False


pytestmark = [
    pytest.mark.skipif(not TEST_DB_URL, reason="TEST_DATABASE_URL not set"),
    pytest.mark.skipif(not _has_git(), reason="git not installed"),
]


def _git(cwd, *args):
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"},
    )


@pytest.fixture(scope="module")
def engine():
    import sqlalchemy as sa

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


@pytest.fixture()
def fake_embedder(monkeypatch):
    calls = []

    def _fake(space, texts):
        calls.append(list(texts))
        return [[float(len(t)), float(len(t.split())), 1.0] for t in texts]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)
    return calls


@pytest.fixture()
def origin_repo(tmp_path):
    """A local git repo acting as the remote."""
    repo = tmp_path / "origin"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "readme.md").write_text("hello world from the readme file")
    (repo / "notes.txt").write_text("some longer notes about the project design")
    (repo / "binary.png").write_bytes(b"\x89PNG\x00\x01binary")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


class _DatasetStub:
    """The legacy-dataset columns the sync core reads."""

    def __init__(self, dataset_id, source_url, settings=None):
        self.id = dataset_id
        self.source_type = "git"
        self.source_url = str(source_url)
        self.source_ref = "main"
        self.auth_secret_ciphertext = None
        self.settings = settings or {}
        self.status = "processing"
        self.sync_paused = False
        self.last_synced_sha = None
        self.last_synced_at = None


@pytest.fixture()
def world(engine, S, tmp_path, origin_repo, monkeypatch):
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "trees"))
    repo_dir = os.path.join(os.path.dirname(__file__), "..")
    ps_dir = os.path.join(repo_dir, "processing_server")
    if ps_dir not in sys.path:
        sys.path.insert(0, ps_dir)

    with engine.begin() as conn:
        dataset_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=dataset_id, adapter_type="git")
        space = EmbeddingSpace(
            dataset_id=dataset_id, provider="test", model="fake-3d", dims=0
        )
        s.add_all([src, space])
        s.flush()
        src_id, space_id = src.id, space.id
        s.commit()

    dataset = _DatasetStub(dataset_id, origin_repo)

    # Persist the sync token onto the stub (the real handler writes the
    # legacy Dataset row; the ORDERING contract is asserted in the tests).
    import ingest_v2

    persist_log = []

    def _persist(session, ds_id, token):
        # Record how many items exist at persist time — proves the token
        # only advances after the upsert committed (at-least-once).
        from shared.database.v2.models import Item

        count = session.query(Item).filter(Item.dataset_id == ds_id).count()
        persist_log.append((token, count))
        dataset.last_synced_sha = token

    monkeypatch.setattr(ingest_v2, "_persist_token", _persist)

    def _adapter():
        from live_sources.git_adapter import GitSourceAdapter

        return GitSourceAdapter(
            dataset_id=dataset_id,
            source_url=str(origin_repo),
            source_ref="main",
            auth_token=None,
            is_processable=lambda p: p.endswith((".md", ".txt")),
        )

    return {
        "dataset": dataset,
        "dataset_id": dataset_id,
        "source_id": src_id,
        "space_id": space_id,
        "make_adapter": _adapter,
        "origin": origin_repo,
        "persist_log": persist_log,
    }


def _sync(S, world):
    import ingest_v2
    from shared.ingest import drain_queue_sync

    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(
            s, world["dataset"], adapter=world["make_adapter"]()
        )
    drain_queue_sync(S)
    return result


def test_initial_sync_clones_ingests_and_projects(S, world, fake_embedder):
    from shared.database.v2.models import Item, ItemEmbedding, Projection

    result = _sync(S, world)
    assert result["created"] == 2  # binary.png filtered by is_processable
    assert result["token"]

    with S() as s:
        items = (
            s.query(Item).filter(Item.dataset_id == world["dataset_id"]).all()
        )
        by_native = {i.native_id: i for i in items}
        # Native ids are repo-relative — clone-location independent.
        assert set(by_native) == {"readme.md", "notes.txt"}
        assert all(i.lifecycle == "active" for i in items)
        assert (
            s.query(ItemEmbedding)
            .filter(ItemEmbedding.item_id.in_([i.id for i in items]))
            .count()
            == 2
        )
        # The batch's projection follow-up fitted the first layout.
        proj = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
    # Token persisted with items already committed (at-least-once ordering).
    assert world["persist_log"][-1][1] == 2


def test_modified_leg_reprocesses_exactly_the_changed_file(S, world, fake_embedder):
    _sync(S, world)
    calls_before = len(fake_embedder)

    (world["origin"] / "notes.txt").write_text(
        "some longer notes about the project design NOW EDITED"
    )
    _git(world["origin"], "commit", "-am", "edit notes")

    result = _sync(S, world)
    assert result["modified"] == 1
    assert result.get("created", 0) == 0

    new_texts = [t for call in fake_embedder[calls_before:] for t in call]
    assert len(new_texts) == 1 and "NOW EDITED" in new_texts[0]


def test_rename_relinks_with_zero_recompute(S, world, fake_embedder):
    from shared.database.v2.models import Item

    _sync(S, world)
    calls_before = len(fake_embedder)

    _git(world["origin"], "mv", "notes.txt", "renamed-notes.txt")
    _git(world["origin"], "commit", "-m", "rename")

    result = _sync(S, world)
    assert result["renamed"] == 1
    assert result["created"] == 0 and result["retracted"] == 0
    assert len(fake_embedder) == calls_before  # zero provider spend

    with S() as s:
        item = (
            s.query(Item)
            .filter(
                Item.dataset_id == world["dataset_id"],
                Item.native_id == "renamed-notes.txt",
            )
            .one()
        )
        assert item.lifecycle == "active" and item.version == 1


def test_delete_retracts_and_cleans(S, world, fake_embedder):
    from shared.database.v2.models import Item, ItemEmbedding

    _sync(S, world)
    _git(world["origin"], "rm", "notes.txt")
    _git(world["origin"], "commit", "-m", "remove notes")

    result = _sync(S, world)
    assert result["retracted"] == 1

    with S() as s:
        item = (
            s.query(Item)
            .filter(
                Item.dataset_id == world["dataset_id"], Item.native_id == "notes.txt"
            )
            .one()
        )
        assert item.lifecycle == "retracted"
        assert (
            s.query(ItemEmbedding).filter(ItemEmbedding.item_id == item.id).count()
            == 0
        )


def test_noop_sync_costs_nothing_but_advances_token(S, world, fake_embedder):
    _sync(S, world)
    calls_before = len(fake_embedder)
    tokens_before = len(world["persist_log"])

    result = _sync(S, world)
    assert result.get("changes", result.get("unchanged", 0)) in (0, 2)
    assert len(fake_embedder) == calls_before          # zero provider spend
    assert len(world["persist_log"]) == tokens_before + 1  # heartbeat persists


def test_paused_dataset_sync_job_skips(S, world, fake_embedder, monkeypatch):
    import ingest_v2

    _sync(S, world)
    world["dataset"].sync_paused = True

    # The step handler consults sync_paused before doing anything.
    monkeypatch.setattr(
        ingest_v2, "sync_dataset_to_v2",
        lambda *a, **k: pytest.fail("sync ran despite pause"),
    )

    class _FakeQuery:
        def __init__(self, ds):
            self._ds = ds

        def filter(self, *a):
            return self

        def first(self):
            return self._ds

    class _FakeSession:
        def query(self, *a):
            return _FakeQuery(world["dataset"])

    result = ingest_v2.source_sync(_FakeSession(), {"dataset_id": world["dataset_id"]})
    assert result == {"skipped": "sync paused"}


def test_oversized_modified_file_is_retracted_not_left_stale(
    S, world, fake_embedder, monkeypatch
):
    """A text file that grows past MAX_TEXT_BYTES on a modified event must be
    retracted — keeping the old (smaller) version would serve stale content."""
    import ingest_v2

    _sync(S, world)  # notes.txt + readme.md ingested

    from shared.database.v2.models import Item

    with S() as s:
        assert (
            s.query(Item)
            .filter(
                Item.dataset_id == world["dataset_id"],
                Item.native_id == "notes.txt",
                Item.lifecycle == "active",
            )
            .count()
            == 1
        )

    # Shrink the cap below notes.txt and edit it (a "modified" event).
    monkeypatch.setattr(ingest_v2, "MAX_TEXT_BYTES", 5)
    (world["origin"] / "notes.txt").write_text("now this file is too big to ingest")
    _git(world["origin"], "commit", "-am", "grow notes")

    result = _sync(S, world)
    assert result["retracted"] == 1

    with S() as s:
        item = (
            s.query(Item)
            .filter(
                Item.dataset_id == world["dataset_id"], Item.native_id == "notes.txt"
            )
            .one()
        )
        assert item.lifecycle == "retracted"


def test_source_sync_is_serialized_per_dataset(S, world, fake_embedder):
    """The active-key dedupe means two ticks can't run two concurrent syncs
    for one dataset — the property that prevents uq_item_native races."""
    from shared.jobs import enqueue

    with S() as s:
        j1 = ingest_v2_enqueue(s, world["dataset_id"])
        j2 = ingest_v2_enqueue(s, world["dataset_id"])
        assert j1.id == j2.id and j1.state == "queued"  # same active job

    # A different dataset gets its own sync job.
    with S() as s:
        import sqlalchemy as sa

        other = s.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
        s.commit()
        j3 = ingest_v2_enqueue(s, other)
        assert j3.id != j1.id


def ingest_v2_enqueue(session, dataset_id):
    import ingest_v2

    return ingest_v2.enqueue_source_sync(session, dataset_id)


def test_synced_files_are_dated_from_frontmatter_or_mtime(S, world, fake_embedder):
    """ADR-078 phase F: a v2 live dataset's items carry an event_date like
    legacy folder items — the YAML frontmatter date for text files that
    have one (ADR-064, on by default), the file's mtime otherwise — so the
    timeline is populated instead of empty."""
    import datetime as _dt

    from shared.database.v2.models import Item

    origin = world["origin"]
    (origin / "post.md").write_text(
        "---\ntitle: A dated post\ndate: 2021-05-04\n---\n\nBody of the dated post."
    )
    _git(origin, "add", ".")
    _git(origin, "commit", "-m", "dated post")
    result = _sync(S, world)
    assert result["created"] == 3
    with S() as s:
        items = {
            i.native_id: i
            for i in s.query(Item).filter(Item.dataset_id == world["dataset_id"]).all()
        }
    assert items["post.md"].event_date.date() == _dt.date(2021, 5, 4)
    # No frontmatter → mtime (today's checkout), never None.
    assert items["readme.md"].event_date is not None
    assert items["readme.md"].event_date.date() >= _dt.date(2021, 5, 4)

    # "off" forces mtime even where frontmatter exists.
    import ingest_v2

    assert ingest_v2.date_keys_for({"date_frontmatter_key": "off"}) == []
    assert "date" in ingest_v2.date_keys_for({})

