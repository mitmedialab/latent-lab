"""Post-review hardening: regressions pinned from the five-dimension
adversarial review of the v2 engine (queue/worker, sync semantics,
projection math, serving, legacy regression).

Same harness as the other redesign suites: live pgvector Postgres, real
queue + real handlers in-process, real git where sync semantics are under
test, provider call faked.

Pinned here:
- fail() cascades terminal failure through the DAG and releases active-key
  slots (one failed leaf no longer wedges the dataset forever),
- complete()/fail() are fenced by worker identity after lease reclaim,
- enqueue() merges depends_on into a queued job it dedupes into,
- terminal failures flip the legacy dataset row to 'error',
- project_fit is idempotent on retry (no duplicate generation, no
  double-promote) and honors promote-on-complete,
- project_transform chunks its IN clauses and can reconcile missing points,
- a batch collapsing into a pending fit still gets its items placed,
- full-tree resyncs (lost token) retract ghost items,
- adapter-filtered changes (size cap) retract instead of serving stale,
- empty files are never delivered (no deterministic parse-failure wedge),
- an empty first change set completes the dataset instead of stranding it,
- a retried sync gates finalize on the previous attempt's still-active jobs,
- serving: metadata numeric-wins parity, retracted items 404.
"""

import datetime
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


needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)
needs_git = pytest.mark.skipif(not _has_git(), reason="git not installed")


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
def dataset_id(engine):
    import sqlalchemy as sa

    with engine.begin() as conn:
        return conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()


@pytest.fixture()
def fake_embedder(monkeypatch):
    calls = []

    def _fake(space, texts):
        calls.append(list(texts))
        return [
            [float(len(t)), float(len(t.split())), float(len(t) % 5), 1.0]
            for t in texts
        ]

    from shared.ingest import steps

    monkeypatch.setattr(steps, "_embed_texts", _fake)
    return calls


@pytest.fixture()
def error_marks(monkeypatch):
    """Record mark_dataset_error calls (the legacy status seam)."""
    marks = []

    from shared.ingest import steps

    monkeypatch.setattr(steps, "mark_dataset_error", marks.append)
    return marks


@pytest.fixture()
def status_sets(monkeypatch):
    """Record _set_dataset_status calls (the legacy status seam)."""
    sets = []

    from shared.ingest import steps

    monkeypatch.setattr(
        steps, "_set_dataset_status", lambda ds, st: sets.append((ds, st))
    )
    return sets


# ─────────────────────────────────────────────────────────────────────
# Queue: cascade, fencing, depends_on merge
# ─────────────────────────────────────────────────────────────────────

@needs_pg
def test_fail_cascade_parks_dependents_and_releases_key_slots(S, dataset_id):
    from shared.database.v2.models import Job
    from shared.jobs import claim, enqueue, fail

    with S() as s:
        a = enqueue(s, "noop", dataset_id=dataset_id,
                    key_inputs={"cas": "a"}, max_attempts=1)
        b = enqueue(s, "noop", dataset_id=dataset_id,
                    key_inputs={"cas": "b"}, depends_on=[a.id])
        c = enqueue(s, "noop", dataset_id=dataset_id,
                    key_inputs={"cas": "c"}, depends_on=[b.id])
        a_id, b_id, c_id = a.id, b.id, c.id

        got = claim(s, worker="cascade")
        assert got.id == a_id
        state = fail(s, a_id, "deterministic boom", worker="cascade")
        assert state == "failed"

        # The whole downstream subgraph parked, transitively.
        jb, jc = s.get(Job, b_id), s.get(Job, c_id)
        s.refresh(jb), s.refresh(jc)
        assert jb.state == "failed" and str(a_id) in jb.error
        assert jc.state == "failed" and str(b_id) in jc.error

        # Nothing is claimable — the failure is terminal, not a wedge.
        assert claim(s, worker="cascade") is None

        # The active-key slots are released: force re-enqueues create
        # FRESH rows (recovery is possible without hand-editing the table).
        b2 = enqueue(s, "noop", dataset_id=dataset_id,
                     key_inputs={"cas": "b"}, force=True)
        assert b2.id != b_id and b2.state == "queued"


@needs_pg
def test_complete_and_fail_are_fenced_after_lease_reclaim(S, dataset_id):
    from shared.database.v2.models import Job
    from shared.jobs import claim, complete, enqueue, fail, requeue_stale

    with S() as s:
        # Drain leftovers so the claims below are exact.
        while (left := claim(s, worker="drain")) is not None:
            complete(s, left.id)

        job = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"fence": 1})
        jid = job.id
        got = claim(s, worker="w-old")
        assert got.id == jid

        # Lease expires (dead heartbeat); sweep returns it to the queue.
        j = s.get(Job, jid)
        j.heartbeat_at = datetime.datetime.now(
            datetime.timezone.utc
        ) - datetime.timedelta(seconds=9999)
        s.commit()
        assert requeue_stale(s, lease_seconds=300) == 1

        # A second worker claims it.
        got2 = claim(s, worker="w-new")
        assert got2 is not None and got2.id == jid

        # The zombie's terminal writes are fenced out.
        assert complete(s, jid, {"zombie": True}, worker="w-old") is False
        assert fail(s, jid, "zombie error", worker="w-old") is None
        j = s.get(Job, jid)
        s.refresh(j)
        assert j.state == "running" and j.claimed_by == "w-new"

        # The rightful holder's write lands.
        assert complete(s, jid, {"ok": True}, worker="w-new") is True
        s.refresh(j)
        assert j.state == "done" and j.result == {"ok": True}


@needs_pg
def test_enqueue_merges_depends_on_into_queued_job(S, dataset_id):
    from shared.database.v2.models import Job
    from shared.jobs import enqueue

    with S() as s:
        d1 = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"dep": "x1"})
        d2 = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"dep": "x2"})

        fit1 = enqueue(s, "noop", dataset_id=dataset_id,
                       key_inputs={"merge": 1}, depends_on=[d1.id])
        assert getattr(fit1, "_newly_enqueued", False)

        # Second batch collapses into the queued job — its deps must merge.
        fit2 = enqueue(s, "noop", dataset_id=dataset_id,
                       key_inputs={"merge": 1}, depends_on=[d2.id])
        assert fit2.id == fit1.id
        assert not getattr(fit2, "_newly_enqueued", False)
        j = s.get(Job, fit1.id)
        s.refresh(j)
        assert set(j.depends_on) == {d1.id, d2.id}


@needs_pg
def test_terminal_failure_marks_dataset_error(S, dataset_id, error_marks):
    from shared.ingest import drain_queue_sync
    from shared.jobs import enqueue
    from shared.jobs.registry import step

    @step("always_boom")
    def _boom(session, payload):
        raise RuntimeError("permanent failure")

    with S() as s:
        enqueue(s, "always_boom", dataset_id=dataset_id,
                key_inputs={"boom": 1}, max_attempts=1)
    drain_queue_sync(S)
    assert error_marks == [dataset_id]


# ─────────────────────────────────────────────────────────────────────
# Projection: idempotent fit, promote flag, chunked IN, place_missing,
# collapse-into-pending-fit
# ─────────────────────────────────────────────────────────────────────

def _v2_world(engine, S):
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    with engine.begin() as conn:
        ds = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=ds, adapter_type="upload")
        space = EmbeddingSpace(dataset_id=ds, provider="test", model="f4", dims=0)
        s.add_all([src, space])
        s.flush()
        ids = {"dataset_id": ds, "source_id": src.id, "space_id": space.id}
        s.commit()
    return ids


@pytest.fixture()
def world(engine, S):
    return _v2_world(engine, S)


BATCH = [
    ("a", "alpha beta gamma delta epsilon zeta"),
    ("b", "the quick brown fox jumps over the lazy dog entirely"),
    ("c", "one two three four"),
    ("d", "completely different content about embeddings and maps"),
]


def _ingest(S, world, rows, snapshot=True):
    from shared.ingest import ItemDelivery, ingest_batch_sync

    deliveries = [ItemDelivery(native_id=n, text=t, title=n) for n, t in rows]
    return ingest_batch_sync(
        S, world["source_id"], deliveries, world["space_id"], snapshot=snapshot
    )


@needs_pg
def test_project_fit_is_idempotent_on_reexecution(S, world, fake_embedder):
    from shared.analysis.projection import project_fit
    from shared.database.v2.models import Projection

    _ingest(S, world, BATCH)
    payload = {
        "dataset_id": world["dataset_id"],
        "space_id": world["space_id"],
        "method": "pca",
        "generation": 1,
    }
    with S() as s:
        r1 = project_fit(s, payload)
        assert r1["state"] == "promoted"
    # Re-execution (retry after crash-before-complete, or a reclaimed
    # zombie's second run) must not write a duplicate generation or a
    # second promoted row.
    with S() as s:
        r2 = project_fit(s, payload)
        assert r2.get("skipped") == "generation already fitted"
        assert r2["projection_id"] == r1["projection_id"]
        projections = (
            s.query(Projection)
            .filter(Projection.dataset_id == world["dataset_id"])
            .all()
        )
        assert len(projections) == 1
        assert [p.state for p in projections] == ["promoted"]


@needs_pg
def test_promote_flag_promotes_refit_and_demotes_previous(S, world, fake_embedder):
    from shared.analysis.projection import project_fit
    from shared.database.v2.models import Projection

    _ingest(S, world, BATCH)
    base = {
        "dataset_id": world["dataset_id"],
        "space_id": world["space_id"],
        "method": "pca",
    }
    with S() as s:
        r1 = project_fit(s, {**base, "generation": 1})
        assert r1["state"] == "promoted"
    with S() as s:
        r2 = project_fit(s, {**base, "generation": 2, "promote": True})
        assert r2["state"] == "promoted"
        by_id = {
            p.id: p.state
            for p in s.query(Projection).filter(
                Projection.dataset_id == world["dataset_id"]
            )
        }
        # Refit promoted; previous generation coexists as 'ready' (D8).
        assert by_id[r2["projection_id"]] == "promoted"
        assert by_id[r1["projection_id"]] == "ready"
        assert list(by_id.values()).count("promoted") == 1


@needs_pg
def test_transform_chunks_in_clauses(S, world, fake_embedder, monkeypatch):
    from shared.analysis import projection as proj_mod
    from shared.database.v2.models import Item, Projection, ProjectionPoint

    _ingest(S, world, BATCH)
    with S() as s:
        proj_mod.project_fit(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "method": "pca",
                "generation": 1,
            },
        )

    # Force pathological chunking: every IN list split into pairs. The
    # result must be identical to the unchunked behavior.
    monkeypatch.setattr(proj_mod, "_IN_BATCH", 2)

    with S() as s:
        item_ids = [
            iid
            for (iid,) in s.query(Item.id).filter(
                Item.dataset_id == world["dataset_id"]
            )
        ]
        result = proj_mod.project_transform(
            s, {"dataset_id": world["dataset_id"], "item_ids": item_ids}
        )
        assert result["placed"] == len(item_ids) == 4
        proj = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
        assert (
            s.query(ProjectionPoint)
            .filter(ProjectionPoint.projection_id == proj.id)
            .count()
            == 4
        )
        # Retraction leg, chunked: remove three of four.
        result = proj_mod.project_transform(
            s,
            {"dataset_id": world["dataset_id"], "retracted_ids": item_ids[:3]},
        )
        assert result["removed"] == 3


@needs_pg
def test_place_missing_reconciles_items_embedded_after_fit(S, world, fake_embedder):
    from shared.analysis.projection import project_fit, project_transform
    from shared.database.v2.models import Item, Projection, ProjectionPoint

    # Fit over the first two items only.
    _ingest(S, world, BATCH[:2], snapshot=False)
    with S() as s:
        project_fit(
            s,
            {
                "dataset_id": world["dataset_id"],
                "space_id": world["space_id"],
                "method": "pca",
                "generation": 1,
            },
        )
        proj = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
        before = {
            p.unit_id: (p.x, p.y)
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == proj.id
            )
        }
        proj_id = proj.id
    assert len(before) == 2

    # Two more items land AFTER the fit (the collapsed-batch scenario:
    # their embeddings postdate the fit's read).
    _ingest(S, world, BATCH[2:], snapshot=False)

    with S() as s:
        # No explicit ids: place_missing must find them on its own.
        result = project_transform(
            s, {"dataset_id": world["dataset_id"], "place_missing": True}
        )
        assert result["placed"] == 2
        after = {
            p.unit_id: (p.x, p.y)
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == proj_id
            )
        }
        assert len(after) == 4
        # Stable layout: the fitted points did not move.
        for uid, xy in before.items():
            assert after[uid] == pytest.approx(xy)


@needs_pg
def test_batch_collapsing_into_pending_fit_still_gets_placed(
    S, world, fake_embedder
):
    """The reviewed failure: batch B's enqueue dedupes into a queued/running
    fit and its depends_on was DROPPED — B's items embedded after the fit ran
    and never got points. Now: queued fits merge deps; pre-existing fits get
    a chained place_missing transform."""
    from shared.analysis import enqueue_projection_for_batch
    from shared.database.v2.models import (
        Item,
        Job,
        Projection,
        ProjectionPoint,
    )
    from shared.ingest import ItemDelivery, drain_queue_sync, upsert_batch
    from shared.database.v2.models import Source

    # Batch A: upsert WITHOUT draining, fit enqueued gated on A's jobs.
    with S() as s:
        source = s.get(Source, world["source_id"])
        result_a = upsert_batch(
            s,
            source,
            [ItemDelivery(native_id=n, text=t, title=n) for n, t in BATCH[:2]],
            world["space_id"],
            snapshot=False,
        )
        fit_a = enqueue_projection_for_batch(
            s, world["dataset_id"], world["space_id"], result_a,
            depends_on=result_a.jobs,
        )
        assert getattr(fit_a, "_newly_enqueued", False)
        fit_a_id = fit_a.id

    # Batch B arrives before anything drains: collapses into the queued fit.
    with S() as s:
        source = s.get(Source, world["source_id"])
        result_b = upsert_batch(
            s,
            source,
            [ItemDelivery(native_id=n, text=t, title=n) for n, t in BATCH[2:]],
            world["space_id"],
            snapshot=False,
        )
        follow_b = enqueue_projection_for_batch(
            s, world["dataset_id"], world["space_id"], result_b,
            depends_on=result_b.jobs,
        )
        # Either the fit absorbed B's deps (queued case) or a reconciling
        # transform chained onto it — both make B's items reach the map.
        fit = s.get(Job, fit_a_id)
        s.refresh(fit)
        if follow_b.id == fit_a_id:
            assert set(result_b.jobs) <= set(fit.depends_on or [])
        else:
            assert follow_b.kind == "project_transform"
            assert follow_b.payload.get("place_missing") is True
            assert fit_a_id in (follow_b.depends_on or [])

    drain_queue_sync(S)

    with S() as s:
        proj = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
        placed = {
            p.unit_id
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == proj.id
            )
        }
        all_items = {
            iid
            for (iid,) in s.query(Item.id).filter(
                Item.dataset_id == world["dataset_id"],
                Item.lifecycle == "active",
            )
        }
        assert placed == all_items and len(all_items) == 4


# ─────────────────────────────────────────────────────────────────────
# Live bridge: full-state resync, filtered changes, empty files,
# empty-first-changeset, retried sync
# ─────────────────────────────────────────────────────────────────────

class _DatasetStub:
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
def origin_repo(tmp_path):
    repo = tmp_path / "origin"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "readme.md").write_text("hello world from the readme file")
    (repo / "notes.txt").write_text("some longer notes about the project design")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


@pytest.fixture()
def git_world(engine, S, tmp_path, origin_repo, monkeypatch):
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "trees"))
    repo_dir = os.path.join(os.path.dirname(__file__), "..")
    ps_dir = os.path.join(repo_dir, "processing_server")
    if ps_dir not in sys.path:
        sys.path.insert(0, ps_dir)

    with engine.begin() as conn:
        ds_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        src = Source(dataset_id=ds_id, adapter_type="git")
        space = EmbeddingSpace(dataset_id=ds_id, provider="test", model="f4", dims=0)
        s.add_all([src, space])
        s.flush()
        src_id, space_id = src.id, space.id
        s.commit()

    dataset = _DatasetStub(ds_id, origin_repo)

    import ingest_v2

    monkeypatch.setattr(
        ingest_v2,
        "_persist_token",
        lambda session, d, token: setattr(dataset, "last_synced_sha", token),
    )

    def _adapter(**kw):
        from live_sources.git_adapter import GitSourceAdapter

        return GitSourceAdapter(
            dataset_id=ds_id,
            source_url=str(origin_repo),
            source_ref="main",
            auth_token=None,
            is_processable=kw.pop(
                "is_processable", lambda p: p.endswith((".md", ".txt", ".py"))
            ),
        )

    return {
        "dataset": dataset,
        "dataset_id": ds_id,
        "source_id": src_id,
        "space_id": space_id,
        "make_adapter": _adapter,
        "origin": origin_repo,
    }


def _sync(S, git_world, drain=True):
    import ingest_v2
    from shared.ingest import drain_queue_sync

    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(
            s, git_world["dataset"], adapter=git_world["make_adapter"]()
        )
    if drain:
        drain_queue_sync(S)
    return result


@needs_pg
@needs_git
def test_full_tree_resync_retracts_ghost_items(S, git_world, fake_embedder):
    """Lost/unknown sync token → the full-tree change set is a SNAPSHOT:
    items whose files vanished while we weren't diffing must be retracted,
    not left ghosting on the map."""
    from shared.database.v2.models import Item

    _sync(S, git_world)

    # The file disappears, and so does our sync token (DB restore, history
    # rewrite — anything that severs the delta chain).
    _git(git_world["origin"], "rm", "notes.txt")
    _git(git_world["origin"], "commit", "-m", "remove notes")
    git_world["dataset"].last_synced_sha = None

    result = _sync(S, git_world)
    assert result["retracted"] == 1

    with S() as s:
        ghost = (
            s.query(Item)
            .filter(
                Item.dataset_id == git_world["dataset_id"],
                Item.native_id == "notes.txt",
            )
            .one()
        )
        assert ghost.lifecycle == "retracted"


@needs_pg
@needs_git
def test_adapter_filtered_growth_is_retracted_not_stale(
    S, git_world, fake_embedder
):
    """The REAL stale-content path: git_sync's own listing filter drops
    files over max_file_bytes, so ingest never even sees the change. The
    filtered_files hint must retract the previously-ingested item."""
    import ingest_v2

    _sync(S, git_world)

    from shared.database.v2.models import Item

    # Grow notes.txt past a small real cap and sync with an adapter whose
    # GitRepoSync enforces it (the per-deployment tunable, not a mock).
    (git_world["origin"] / "notes.txt").write_text("x" * 500)
    _git(git_world["origin"], "commit", "-am", "grow notes past cap")

    adapter = git_world["make_adapter"]()
    adapter._sync.max_file_bytes = 200

    from shared.ingest import drain_queue_sync

    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(s, git_world["dataset"], adapter=adapter)
    drain_queue_sync(S)

    assert result["retracted"] == 1
    with S() as s:
        item = (
            s.query(Item)
            .filter(
                Item.dataset_id == git_world["dataset_id"],
                Item.native_id == "notes.txt",
            )
            .one()
        )
        assert item.lifecycle == "retracted"


@needs_pg
@needs_git
def test_empty_files_never_delivered_and_emptied_file_retracts(
    S, git_world, fake_embedder
):
    """An empty __init__.py must not create an item whose parse step fails
    deterministically (that failure used to wedge the whole batch DAG). A
    file that BECOMES empty retracts."""
    from shared.database.v2.models import Item, Job

    (git_world["origin"] / "__init__.py").write_text("")
    _git(git_world["origin"], "add", ".")
    _git(git_world["origin"], "commit", "-m", "add empty init")

    result = _sync(S, git_world)
    assert result["created"] == 2  # readme.md + notes.txt only

    with S() as s:
        assert (
            s.query(Item)
            .filter(
                Item.dataset_id == git_world["dataset_id"],
                Item.native_id == "__init__.py",
            )
            .count()
            == 0
        )
        # No failed jobs — the batch drained clean.
        assert (
            s.query(Job)
            .filter(
                Job.dataset_id == git_world["dataset_id"], Job.state == "failed"
            )
            .count()
            == 0
        )

    # A real file emptied out on a modified event → retract.
    (git_world["origin"] / "notes.txt").write_text("   \n")
    _git(git_world["origin"], "commit", "-am", "empty notes")
    result = _sync(S, git_world)
    assert result["retracted"] == 1
    with S() as s:
        item = (
            s.query(Item)
            .filter(
                Item.dataset_id == git_world["dataset_id"],
                Item.native_id == "notes.txt",
            )
            .one()
        )
        assert item.lifecycle == "retracted"


@needs_pg
@needs_git
def test_empty_first_change_set_completes_dataset(
    S, engine, tmp_path, monkeypatch, status_sets
):
    """A v2 live dataset over a repo with NO supported files must land on
    status='complete' (empty map), not spin on 'processing' forever."""
    import sqlalchemy as sa

    from shared.database.v2.models import EmbeddingSpace, Source

    repo = tmp_path / "unsupported-origin"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    (repo / "data.parquet").write_bytes(b"\x00\x01")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "only unsupported files")

    monkeypatch.setenv("GIT_REPOS_PATH", str(tmp_path / "trees2"))
    ps_dir = os.path.join(os.path.dirname(__file__), "..", "processing_server")
    if ps_dir not in sys.path:
        sys.path.insert(0, ps_dir)

    with engine.begin() as conn:
        ds_id = conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()
    with S() as s:
        s.add_all([
            Source(dataset_id=ds_id, adapter_type="git"),
            EmbeddingSpace(dataset_id=ds_id, provider="test", model="f4", dims=0),
        ])
        s.commit()

    dataset = _DatasetStub(ds_id, repo)

    import ingest_v2
    from live_sources.git_adapter import GitSourceAdapter

    monkeypatch.setattr(
        ingest_v2,
        "_persist_token",
        lambda session, d, token: setattr(dataset, "last_synced_sha", token),
    )
    adapter = GitSourceAdapter(
        dataset_id=ds_id,
        source_url=str(repo),
        source_ref="main",
        auth_token=None,
        is_processable=lambda p: p.endswith((".md", ".txt")),
    )
    with S() as s:
        result = ingest_v2.sync_dataset_to_v2(s, dataset, adapter=adapter)
    assert result["changes"] == 0
    assert (ds_id, "complete") in status_sets
    # And the token advanced, so the next tick is a cheap no-op.
    assert dataset.last_synced_sha


@needs_pg
@needs_git
def test_retried_sync_gates_finalize_on_prior_attempts_jobs(
    S, git_world, fake_embedder
):
    """The reviewed failure: a sync retried after crash-before-token-persist
    re-delivers content that hashes unchanged (result.jobs == []) and used
    to enqueue finalize with NO dependencies — status flipped complete while
    the first attempt's DAG was still embedding, and no projection was ever
    fitted. Scheduling must reconcile against still-active jobs."""
    from shared.database.v2.models import Item, Job, Projection, ProjectionPoint

    # Attempt 1: upsert lands and enqueues the DAG, then "crashes" before
    # the token persists (we simply don't drain and wipe the token).
    _sync(S, git_world, drain=False)
    git_world["dataset"].last_synced_sha = None

    with S() as s:
        first_attempt_jobs = {
            j.id
            for j in s.query(Job).filter(
                Job.dataset_id == git_world["dataset_id"],
                Job.kind.in_(("parse", "chunk", "embed", "item_embed")),
                Job.state == "queued",
            )
        }
    assert first_attempt_jobs  # the crashed attempt's DAG is still pending

    # Attempt 2: same diff re-delivered; everything hashes unchanged.
    result = _sync(S, git_world, drain=False)
    assert result["unchanged"] == 2 and result["created"] == 0

    with S() as s:
        finalize = (
            s.query(Job)
            .filter(
                Job.dataset_id == git_world["dataset_id"],
                Job.kind == "finalize_ingest",
                Job.state == "queued",
            )
            .order_by(Job.id.desc())
            .first()
        )
        assert finalize is not None
        # Finalize is gated on the FIRST attempt's still-active jobs.
        assert first_attempt_jobs <= set(finalize.depends_on or [])
        # And a projection job exists even though this run touched nothing.
        assert (
            s.query(Job)
            .filter(
                Job.dataset_id == git_world["dataset_id"],
                Job.kind.in_(("project_fit", "project_transform")),
                Job.state == "queued",
            )
            .count()
            >= 1
        )

    from shared.ingest import drain_queue_sync

    drain_queue_sync(S)

    with S() as s:
        # The map is fully lit: every active item has a point.
        proj = (
            s.query(Projection)
            .filter(
                Projection.dataset_id == git_world["dataset_id"],
                Projection.state == "promoted",
            )
            .one()
        )
        placed = {
            p.unit_id
            for p in s.query(ProjectionPoint).filter(
                ProjectionPoint.projection_id == proj.id
            )
        }
        items = {
            iid
            for (iid,) in s.query(Item.id).filter(
                Item.dataset_id == git_world["dataset_id"],
                Item.lifecycle == "active",
            )
        }
        assert placed == items and len(items) == 2


# ─────────────────────────────────────────────────────────────────────
# Serving: metadata numeric-wins parity, retracted-item detail
# ─────────────────────────────────────────────────────────────────────

def _import_serving_v2():
    app_dir = os.path.join(os.path.dirname(__file__), "..", "app_server")
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import serving_v2

    return serving_v2


@needs_pg
def test_metadata_mixed_column_numeric_wins_like_legacy(S, world):
    from shared.database.v2.models import Item

    serving_v2 = _import_serving_v2()

    with S() as s:
        s.add_all([
            Item(dataset_id=world["dataset_id"], source_id=world["source_id"],
                 native_id="r1", content_hash="h1", version=1,
                 item_metadata={"score": "3.5", "team": "alpha"}),
            Item(dataset_id=world["dataset_id"], source_id=world["source_id"],
                 native_id="r2", content_hash="h2", version=1,
                 item_metadata={"score": "n/a", "team": "beta"}),
        ])
        s.commit()

    class _DS:
        id = world["dataset_id"]
        settings = {"engine": "v2"}

    with S() as s:
        fields = {f["name"]: f for f in serving_v2.get_metadata_fields(s, _DS())}

    # Legacy rule: ANY parseable numeric value → the field is numeric and
    # only numeric values are served.
    score = fields["score"]
    assert score["is_numeric"] is True and score["is_categorical"] is False
    assert [v["value"] for v in score["values"]] == [3.5]

    team = fields["team"]
    assert team["is_categorical"] is True
    assert sorted(team["unique_values"]) == ["alpha", "beta"]


@needs_pg
def test_object_detail_for_retracted_item_is_gone(S, world):
    from shared.database.v2.models import Item

    serving_v2 = _import_serving_v2()

    with S() as s:
        item = Item(
            dataset_id=world["dataset_id"], source_id=world["source_id"],
            native_id="gone", content_hash="hg", version=1,
            lifecycle="retracted", title="was here",
        )
        s.add(item)
        s.flush()
        wire_id = serving_v2.to_wire_id(item.id)
        s.commit()

    with S() as s:
        assert serving_v2.get_object_detail(s, wire_id) is None
