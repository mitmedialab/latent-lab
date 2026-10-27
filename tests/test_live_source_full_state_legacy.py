"""A legacy-engine live-URL dataset must never re-ingest its tree as new
objects when a sync comes back as a full-state change set.

The failure this pins: ``is_file_in_database`` / the identifier lookup
matched only ``file://<path>`` links, while git-sourced objects carry the
GitHub blob URL from ``GitSourceAdapter.link_for``. A fresh clone (the
repos volume is pruned on every deployment rebuild) emitted every file as
new, none matched, and the dataset ended up with two copies of every
object plus a full re-embed.

Covers, on an in-memory SQLite with the real legacy models:

* the link-aware existing-file checks (``is_file_in_database``,
  ``get_file_identifier_from_database``, ``find_existing_file_identifiers``)
  for git links, author-chunk fragments and local-folder host paths;
* ``reconcile_full_state`` applying the set as a snapshot: known files
  skipped, vanished files deleted, only new files staged, links outside the
  tree's shape left alone;
* the chain as the watcher tick runs it: a full-state set for the same
  files stages nothing to ingest, so the object count cannot grow, and a
  second pass after the one new file lands is a no-op.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from tests.conftest import evict_pathless_shared_stubs

os.environ.setdefault("DB_LOCAL", "true")

_PS_DIR = str(Path(__file__).resolve().parents[1] / "processing_server")
if _PS_DIR not in sys.path:
    sys.path.insert(0, _PS_DIR)

REPO_URL = "https://github.com/mitmedialab/latent-lab"
DATASET_ID = 441


@pytest.fixture(autouse=True, scope="module")
def _real_shared_modules():
    evict_pathless_shared_stubs()


class FakeGitAdapter:
    """``link_for`` as the git adapter builds it: a blob URL on the ref."""

    source_type = "git"

    def __init__(self, work_tree, ref="main"):
        self.work_tree = work_tree
        self.ref = ref

    def link_for(self, item_id, **_):
        rel = os.path.relpath(item_id, self.work_tree).replace(os.sep, "/")
        return f"{REPO_URL}/blob/{self.ref}/{rel}"


@pytest.fixture()
def world(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from processing_server.utils import database as ps_database
    from processing_server.utils import source_links
    from shared.database import Dataset, Object
    from shared.database.database import Base

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    S = sessionmaker(bind=engine, expire_on_commit=False)

    def get_database():
        session = S()
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(source_links, "get_database", get_database)
    monkeypatch.setattr(ps_database, "get_database", get_database)

    work_tree = str(tmp_path / "repos" / str(DATASET_ID))
    os.makedirs(os.path.join(work_tree, "docs"))
    adapter = FakeGitAdapter(work_tree)
    monkeypatch.setattr(source_links, "build_source_adapter", lambda dataset: adapter if dataset.source_type else None)

    with S() as s:
        s.add(Dataset(
            id=DATASET_ID, name="mighty star", slug="20261015-mighty-star-3493",
            description="", owner_id="u1", owner_email="o@example.com", public=False,
            data_type="live_folder", folder_path=work_tree, source_type="git",
            source_url=REPO_URL, source_ref="main", status="complete",
        ))
        s.commit()

    def add_object(link, identifier, title=None):
        with S() as s:
            s.add(Object(
                identifier=str(identifier), title=title or os.path.basename(link),
                text="body", link=link, embedding=[0.0, 1.0], dataset_id=DATASET_ID,
            ))
            s.commit()

    def links():
        with S() as s:
            return sorted(l for (l,) in s.query(Object.link).filter(Object.dataset_id == DATASET_ID))

    def dataset():
        with S() as s:
            return s.get(Dataset, DATASET_ID)

    class W:
        pass

    w = W()
    w.S, w.adapter, w.work_tree = S, adapter, work_tree
    w.add_object, w.links, w.dataset = add_object, links, dataset
    w.ps_database, w.source_links = ps_database, source_links
    w.blob = lambda rel: f"{REPO_URL}/blob/main/{rel}"
    w.path = lambda rel: os.path.join(work_tree, rel)
    return w


# ---------------------------------------------------------------------------
# Link-aware existing-file detection
# ---------------------------------------------------------------------------


def test_existing_file_detection_matches_the_stored_blob_link(world):
    world.add_object(world.blob("docs/a.md"), 1)
    world.add_object(world.blob("docs/b.md"), 2)
    ds = world.dataset()
    a = world.path("docs/a.md")

    assert world.ps_database.is_file_in_database(a, DATASET_ID, dataset=ds) is True
    assert world.ps_database.get_file_identifier_from_database(a, DATASET_ID, dataset=ds) == "1"
    # Without the row the check is the old file:// rule — which is exactly
    # what matched nothing for git-sourced objects.
    assert world.ps_database.is_file_in_database(a, DATASET_ID) is False

    found = world.source_links.find_existing_file_identifiers(
        ds, [a, world.path("docs/b.md"), world.path("docs/new.md")], adapter=world.adapter
    )
    assert found == {a: "1", world.path("docs/b.md"): "2"}


def test_author_chunk_fragments_identify_their_file(world):
    world.add_object(world.blob("docs/a.md") + "#L1-L5", 1)
    world.add_object(world.blob("docs/a.md") + "#L6-L9", 1)
    ds = world.dataset()
    a = world.path("docs/a.md")

    assert world.ps_database.is_file_in_database(a, DATASET_ID, dataset=ds) is True
    assert world.source_links.find_existing_file_identifiers(ds, [a], adapter=world.adapter) == {a: "1"}


def test_local_folder_links_translate_container_paths(world, monkeypatch):
    from shared.database import Dataset

    monkeypatch.setenv("DATASETS_PATH", "/Users/me/data")
    with world.S() as s:
        row = s.get(Dataset, DATASET_ID)
        row.source_type = None
        row.source_url = None
        row.folder_path = "/app/datasets/notes"
        s.commit()
    world.add_object("file:///Users/me/data/notes/x.txt", 1)
    ds = world.dataset()

    assert world.ps_database.is_file_in_database("/app/datasets/notes/x.txt", DATASET_ID, dataset=ds) is True
    assert world.ps_database.is_file_in_database("/app/datasets/notes/x.txt", DATASET_ID) is True
    assert world.ps_database.is_file_in_database("/app/datasets/notes/y.txt", DATASET_ID) is False


# ---------------------------------------------------------------------------
# Full-state change sets apply as snapshots
# ---------------------------------------------------------------------------


def test_full_state_is_applied_as_a_snapshot(world):
    world.add_object(world.blob("docs/a.md"), 1)
    world.add_object(world.blob("docs/b.md"), 2)
    world.add_object(world.blob("docs/gone.md"), 3)
    tree = [world.path("docs/a.md"), world.path("docs/b.md"), world.path("docs/new.md")]

    rec = world.source_links.reconcile_full_state(DATASET_ID, tree, world.adapter, world.work_tree)

    assert rec.new_files == [world.path("docs/new.md")]
    assert rec.unchanged_files == [world.path("docs/a.md"), world.path("docs/b.md")]
    assert rec.deleted_files == [world.path("docs/gone.md")]
    assert rec.unmatched_links == []
    assert "2 unchanged (skipped), 1 new, 1 deleted" in rec.summary()
    # Reconciliation only plans; nothing is removed until file_deletion runs.
    assert len(world.links()) == 3


def test_links_outside_the_tree_shape_are_left_alone(world):
    world.add_object(world.blob("docs/a.md"), 1)
    world.add_object("https://drive.google.com/file/d/abc123/view", 2)
    world.add_object(f"{REPO_URL}/blob/release/docs/old.md", 3)

    rec = world.source_links.reconcile_full_state(
        DATASET_ID, [world.path("docs/a.md")], world.adapter, world.work_tree
    )

    assert rec.new_files == [] and rec.deleted_files == []
    assert sorted(rec.unmatched_links) == sorted([
        f"{REPO_URL}/blob/release/docs/old.md",
        "https://drive.google.com/file/d/abc123/view",
    ])


def test_full_state_for_the_same_files_stages_nothing_and_is_a_fixpoint(world):
    """The watcher-tick chain: reconcile the full-state set, then resolve
    identifiers for what it staged the way process_queue does."""
    for i, rel in enumerate(("docs/a.md", "docs/b.md", "docs/c.md"), start=1):
        world.add_object(world.blob(rel), i)
    ds = world.dataset()
    tree = [world.path(rel) for rel in ("docs/a.md", "docs/b.md", "docs/c.md")]
    before = world.links()

    rec = world.source_links.reconcile_full_state(DATASET_ID, tree, world.adapter, world.work_tree)
    assert rec.new_files == [] and rec.deleted_files == []
    assert rec.unchanged_files == tree
    assert world.links() == before

    # A genuinely new file is the only thing process_queue would see, and
    # it gets a fresh identifier rather than an existing one.
    tree.append(world.path("docs/new.md"))
    rec = world.source_links.reconcile_full_state(DATASET_ID, tree, world.adapter, world.work_tree)
    assert rec.new_files == [world.path("docs/new.md")]
    assert world.source_links.find_existing_file_identifiers(ds, rec.new_files, adapter=world.adapter) == {}
    assert world.ps_database.get_highest_identifier_from_database(DATASET_ID) == 3

    # Once it is ingested, the next full-state sync of the same tree is a no-op.
    world.add_object(world.blob("docs/new.md"), 4)
    rec = world.source_links.reconcile_full_state(DATASET_ID, tree, world.adapter, world.work_tree)
    assert rec.new_files == [] and rec.deleted_files == [] and len(rec.unchanged_files) == 4
    assert len(world.links()) == 4
