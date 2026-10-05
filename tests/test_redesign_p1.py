"""Phase 1 foundations: content keys, vector type, job queue, event feed.

The queue/event tests need a real PostgreSQL with pgvector (SKIP LOCKED and
partial unique indexes don't exist in SQLite). They run only when
TEST_DATABASE_URL is set, e.g.:

    docker run -d --name p1pg -e POSTGRES_PASSWORD=test -p 55432:5432 \
        pgvector/pgvector:pg15
    TEST_DATABASE_URL=postgresql+pg8000://postgres:test@localhost:55432/postgres \
        pytest tests/test_redesign_p1.py

The pure-logic tests (content_key, vector serialization) always run.
"""

import concurrent.futures
import datetime
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shared.jobs.keys import content_key  # noqa: E402
from shared.database.v2.vector_type import Vector  # noqa: E402

TEST_DB_URL = os.getenv("TEST_DATABASE_URL")

needs_pg = pytest.mark.skipif(
    not TEST_DB_URL, reason="TEST_DATABASE_URL not set (needs pgvector Postgres)"
)


# ─────────────────────────────────────────────────────────────────────
# Pure logic
# ─────────────────────────────────────────────────────────────────────

def test_content_key_deterministic_and_order_independent():
    a = content_key("embed", {"chunk": "abc", "space": 1}, {"model": "m"})
    b = content_key("embed", {"space": 1, "chunk": "abc"}, {"model": "m"})
    assert a == b
    assert len(a) == 64


def test_content_key_sensitive_to_inputs():
    base = content_key("embed", {"chunk": "abc"}, {})
    assert content_key("embed", {"chunk": "abd"}, {}) != base
    assert content_key("parse", {"chunk": "abc"}, {}) != base
    assert content_key("embed", {"chunk": "abc"}, {"p": 1}) != base


def test_vector_type_bind_and_result_roundtrip():
    v = Vector()
    bound = v.bind_processor(None)([1.0, -2.5, 3])
    assert bound == "[1.0,-2.5,3.0]"
    parsed = v.result_processor(None, None)("[1.0,-2.5,3.0]")
    assert parsed == [1.0, -2.5, 3.0]
    assert v.result_processor(None, None)(None) is None
    assert v.bind_processor(None)(None) is None
    assert Vector(768).get_col_spec() == "vector(768)"
    assert Vector().get_col_spec() == "vector"


# ─────────────────────────────────────────────────────────────────────
# Postgres-backed
# ─────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def engine():
    if not TEST_DB_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    import sqlalchemy as sa

    from shared.database.v2.models import V2Base

    eng = sa.create_engine(TEST_DB_URL)
    with eng.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        # Minimal stand-in for the legacy dataset table the v2 FKs point at.
        conn.execute(
            sa.text("CREATE TABLE IF NOT EXISTS dataset (id SERIAL PRIMARY KEY)")
        )
    V2Base.metadata.drop_all(eng)
    V2Base.metadata.create_all(eng)
    yield eng
    V2Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture()
def session_factory(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine)


@pytest.fixture()
def dataset_id(engine):
    import sqlalchemy as sa

    with engine.begin() as conn:
        return conn.execute(
            sa.text("INSERT INTO dataset DEFAULT VALUES RETURNING id")
        ).scalar_one()


@needs_pg
def test_vector_column_roundtrip(engine, session_factory, dataset_id):
    from shared.database.v2.models import (
        Chunk,
        ChunkEmbedding,
        ChunkSet,
        EmbeddingSpace,
        Item,
        Source,
    )

    with session_factory() as s:
        src = Source(dataset_id=dataset_id, adapter_type="upload")
        s.add(src)
        s.flush()
        item = Item(
            dataset_id=dataset_id,
            source_id=src.id,
            native_id="row-1",
            content_hash="0" * 64,
        )
        s.add(item)
        s.flush()
        cs = ChunkSet(item_id=item.id, item_version=1, strategy="row")
        s.add(cs)
        s.flush()
        ch = Chunk(chunk_set_id=cs.id, ordinal=0, text="hello")
        s.add(ch)
        space = EmbeddingSpace(
            dataset_id=dataset_id, provider="openai", model="test-model", dims=3
        )
        s.add(space)
        s.flush()
        s.add(ChunkEmbedding(chunk_id=ch.id, space_id=space.id, vector=[0.1, -0.2, 0.3]))
        s.commit()
        chunk_id, space_id = ch.id, space.id

    with session_factory() as s:
        row = s.get(ChunkEmbedding, (chunk_id, space_id))
        assert row.vector == pytest.approx([0.1, -0.2, 0.3])


@needs_pg
def test_enqueue_dedupes_by_content_key(session_factory, dataset_id):
    from shared.jobs import complete, enqueue

    with session_factory() as s:
        j1 = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"n": 1})
        j2 = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"n": 1})
        assert j1.id == j2.id  # active dedupe

        complete(s, j1.id, {"ok": True})
        j3 = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"n": 1})
        assert j3.id == j1.id and j3.state == "done"  # done satisfies the step

        j4 = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"n": 1}, force=True)
        assert j4.id != j1.id and j4.state == "queued"  # force re-runs


@needs_pg
def test_concurrent_claims_never_double_claim(engine, session_factory, dataset_id):
    from shared.jobs import claim, complete, enqueue

    n_jobs, n_workers = 24, 4
    with session_factory() as s:
        # Drain anything queued by earlier tests so the count is exact.
        while (leftover := claim(s, worker="drain")) is not None:
            complete(s, leftover.id)
        for i in range(n_jobs):
            enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"batch": "cc", "i": i})

    claimed: list = []

    def worker(wid: int):
        got = []
        with session_factory() as s:
            while True:
                job = claim(s, worker=f"w{wid}")
                if job is None:
                    break
                got.append(job.id)
                complete(s, job.id)
        return got

    with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as ex:
        for got in ex.map(worker, range(n_workers)):
            claimed.extend(got)

    assert len(claimed) == n_jobs
    assert len(set(claimed)) == n_jobs  # exactly-once claim


@needs_pg
def test_dependency_gating(session_factory, dataset_id):
    from shared.jobs import claim, complete, enqueue

    with session_factory() as s:
        parent = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"dep": "p"})
        child = enqueue(
            s,
            "noop",
            dataset_id=dataset_id,
            key_inputs={"dep": "c"},
            depends_on=[parent.id],
        )
        # Drain claimable jobs: only the parent must come out.
        first = claim(s, worker="dep-test")
        assert first is not None and first.id == parent.id
        assert claim(s, worker="dep-test") is None  # child gated

        complete(s, parent.id)
        second = claim(s, worker="dep-test")
        assert second is not None and second.id == child.id
        complete(s, child.id)


@needs_pg
def test_fail_backoff_then_park(session_factory, dataset_id):
    from shared.database.v2.models import Job
    from shared.jobs import claim, enqueue, fail

    with session_factory() as s:
        job = enqueue(
            s, "noop", dataset_id=dataset_id, key_inputs={"fb": 1}, max_attempts=2
        )
        jid = job.id

        got = claim(s, worker="fb")
        assert got.id == jid and got.attempts == 1
        fail(s, jid, "boom-1")
        j = s.get(Job, jid)
        s.refresh(j)
        assert j.state == "queued" and j.run_after > datetime.datetime.now(
            datetime.timezone.utc
        )

        # Make it due again, claim, and exhaust attempts. `claim` compares
        # run_after with the DATABASE clock, so back-date it rather than use
        # this process's "now": a database a few milliseconds behind the test
        # host (a Docker VM on macOS) would not see the job as due.
        j.run_after = datetime.datetime.now(
            datetime.timezone.utc
        ) - datetime.timedelta(seconds=5)
        s.commit()
        got = claim(s, worker="fb")
        assert got.id == jid and got.attempts == 2
        fail(s, jid, "boom-2")
        j = s.get(Job, jid)
        s.refresh(j)
        assert j.state == "failed" and "boom-2" in j.error


@needs_pg
def test_requeue_stale_lease(session_factory, dataset_id):
    from shared.database.v2.models import Job
    from shared.jobs import claim, enqueue, requeue_stale

    with session_factory() as s:
        job = enqueue(s, "noop", dataset_id=dataset_id, key_inputs={"stale": 1})
        got = claim(s, worker="dead-worker")
        assert got.id == job.id

        # Backdate the heartbeat past the lease.
        j = s.get(Job, job.id)
        j.heartbeat_at = datetime.datetime.now(
            datetime.timezone.utc
        ) - datetime.timedelta(seconds=9999)
        s.commit()

        touched = requeue_stale(s, lease_seconds=300)
        assert touched == 1
        s.refresh(j)
        assert j.state == "queued" and j.claimed_by is None


@needs_pg
def test_event_feed_seq_monotonic_and_concurrent(session_factory, dataset_id):
    from shared.events import append_event, events_since

    with session_factory() as s:
        append_event(s, dataset_id, "items_added", {"count": 3})
        append_event(s, dataset_id, "points_appended", {"count": 3})

    def appender(i: int):
        with session_factory() as s:
            return append_event(s, dataset_id, "progress", {"i": i}).seq

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        seqs = list(ex.map(appender, range(12)))

    assert len(set(seqs)) == len(seqs)  # no duplicate seq under concurrency

    with session_factory() as s:
        events = events_since(s, dataset_id, since_seq=0)
        got_seqs = [e.seq for e in events]
        assert got_seqs == sorted(got_seqs)
        assert got_seqs[0] == 1 and len(got_seqs) == 14
        after = events_since(s, dataset_id, since_seq=got_seqs[5])
        assert len(after) == 8


@needs_pg
def test_claim_respects_kind_and_weight_filters(session_factory, dataset_id):
    from shared.jobs import claim, complete, enqueue

    with session_factory() as s:
        # Drain leftovers so filter assertions are exact.
        while (leftover := claim(s, worker="drain")) is not None:
            complete(s, leftover.id)

        io_job = enqueue(s, "noop", dataset_id=dataset_id,
                         key_inputs={"filt": "io"}, weight_class="io")
        cpu_job = enqueue(s, "noop", dataset_id=dataset_id,
                          key_inputs={"filt": "cpu"}, weight_class="cpu")

        # Kind filter: no matching kind → nothing claimable.
        assert claim(s, worker="w", kinds=["parse"]) is None
        # Weight filter: gpu-only worker sees nothing.
        assert claim(s, worker="w", weight_classes=["gpu"]) is None
        # cpu-only worker gets exactly the cpu job.
        got = claim(s, worker="w", weight_classes=["cpu"])
        assert got is not None and got.id == cpu_job.id
        complete(s, got.id)
        # Unfiltered claim drains the rest.
        got = claim(s, worker="w")
        assert got is not None and got.id == io_job.id
        complete(s, got.id)


def test_vector_type_edge_cases():
    from shared.database.v2.vector_type import Vector

    v = Vector()
    assert v.result_processor(None, None)("[]") == []
    assert v.bind_processor(None)([]) == "[]"
    # Round-trip a negative/scientific value.
    bound = v.bind_processor(None)([1e-7, -2.5])
    parsed = v.result_processor(None, None)(bound)
    assert parsed == pytest.approx([1e-7, -2.5])


@needs_pg
def test_real_worker_process_drains_jobs(engine, session_factory, dataset_id):
    """Spawn an actual worker OS process (the production entrypoint) against
    the test DB and verify claim → execute → complete → graceful SIGTERM."""
    import signal
    import subprocess
    import time as _time

    from shared.database.v2.models import Job
    from shared.jobs import claim, complete, enqueue

    repo = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

    with session_factory() as s:
        while (leftover := claim(s, worker="drain")) is not None:
            complete(s, leftover.id)
        ids = [
            enqueue(s, "noop", dataset_id=dataset_id,
                    payload={"i": i}, key_inputs={"wp": i}).id
            for i in range(4)
        ]

    # The worker resolves its DB through the legacy connector env contract.
    from urllib.parse import urlparse

    parsed = urlparse(TEST_DB_URL.replace("postgresql+pg8000", "postgresql"))
    env = {
        **os.environ,
        "DB_LOCAL": "true",
        "DB_HOST": parsed.hostname or "localhost",
        "DB_PORT": str(parsed.port or 5432),
        "DB_USER": parsed.username or "postgres",
        "DB_PASSWORD": parsed.password or "",
        "DB_NAME": (parsed.path or "/postgres").lstrip("/"),
        "LATENTLAB_JOB_POLL_SECONDS": "0.3",
        "PYTHONPATH": f"{repo}:{repo}/processing_server",
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys; sys.path.insert(0, r'%s'); "
            "sys.path.insert(0, r'%s/processing_server'); "
            "from jobs_worker import _worker_main; _worker_main('pytest-worker')"
            % (repo, repo),
        ],
        env=env,
    )
    try:
        deadline = _time.time() + 30
        done = 0
        while _time.time() < deadline:
            with session_factory() as s:
                done = (
                    s.query(Job)
                    .filter(Job.id.in_(ids), Job.state == "done")
                    .count()
                )
            if done == len(ids):
                break
            _time.sleep(0.4)
    finally:
        proc.send_signal(signal.SIGTERM)
        rc = proc.wait(timeout=15)

    assert done == len(ids), f"worker completed {done}/{len(ids)} jobs"
    assert rc == 0  # graceful SIGTERM exit
    with session_factory() as s:
        rows = s.query(Job).filter(Job.id.in_(ids)).all()
        assert all(r.claimed_by == "pytest-worker" for r in rows)
        assert all(r.result == {"echo": {"i": r.payload["i"]}} for r in rows)
