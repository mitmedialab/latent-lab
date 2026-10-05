"""Processing server: a dead main loop must end the process, and failed or
backlogged datasets must not loop.

The failure this guards against: the processing server loses its database
connections, the main loop gives up after MAX_CONSECUTIVE_ERRORS, and
shutdown then waits without a limit for an in-flight build that never
finishes. The process never exits, so the container stays "Up" and Docker
never restarts it; no pending dataset is picked up. Underneath that:

* Mirror datasets stayed 'pending' through enrichment + harmonisation
  (process_queue only flips to 'processing' when it starts), so a failure
  there left them 'pending' — re-run on the poller's next tick, forever —
  and a crash there was invisible to boot recovery's crash counter.
* The poller started every pending dataset at once; a 12-dataset backlog
  on a small (under ~8 GiB) host is an OOM.

Every other door (CSV / sheet / folder / live URL / push on Latent Lab,
the filescape folder door) shares process_dataset_with_tracking, so the
non-Mirror cases below pin that their outcomes are unchanged.
"""
import asyncio
import datetime
import importlib
import os
import sys
import types

import pytest

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PS = os.path.join(REPO, "processing_server")

for _k, _v in {
    "DB_LOCAL": "true",
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_USER": "postgres",
    "DB_PASSWORD": "unused",
    "DB_NAME": "unused",
}.items():
    os.environ.setdefault(_k, _v)

MIRROR = "algorithmic_mirror_dataset"


# Modules this file imports for real; set aside and restored per test.
_OWN_MODULES = ("parallel_processor", "process_exit")


def _isolated(name):
    return name == "shared" or name.startswith("shared.") or name in _OWN_MODULES


@pytest.fixture()
def real_shared():
    """Import the real `shared` packages for this test only.

    When the whole suite runs in one process, earlier suites
    (test_api_key_helpers, test_agentic_ui_actions, ...) leave stub
    `shared` / `shared.database` modules in sys.modules. Set those aside,
    let this test import the real ones (and its own processing-server
    modules), then put sys.modules back exactly as it was, so nothing
    leaks into later suites either way."""
    saved = {k: v for k, v in sys.modules.items() if _isolated(k)}
    for name in saved:
        del sys.modules[name]
    try:
        yield
    finally:
        for name in [k for k in sys.modules if _isolated(k)]:
            del sys.modules[name]
        sys.modules.update(saved)


@pytest.fixture()
def pp(real_shared, monkeypatch):
    """The real parallel_processor with its heavy imports stubbed. The
    pipeline stubs record what they saw so tests can script failures."""
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    monkeypatch.syspath_prepend(PS)

    calls = {"preprocess": [], "process_queue": [], "preloaded": [], "error_email": [], "success_email": []}

    # shared.* entries are restored by real_shared, so this one is
    # installed directly rather than through monkeypatch.
    email = types.ModuleType("shared.email_tasks.main")
    email.send_success_email = lambda *a, **k: calls["success_email"].append(a)
    email.send_error_email = lambda *a, **k: calls["error_email"].append(a)
    sys.modules["shared.email_tasks.main"] = email

    stubs = {
        "algorithmic_mirror": {},
        "algorithmic_mirror.algorithmic_preprocessing_pipeline": {
            "algorithmic_preprocessing_pipeline": None,  # set by the db fixture
        },
        "dataset_processor": {
            "process_queue": None,  # set by the db fixture
            "send_progress_update": lambda *a, **k: None,
        },
    }
    for name, attrs in stubs.items():
        mod = types.ModuleType(name)
        for attr, value in attrs.items():
            setattr(mod, attr, value)
        monkeypatch.setitem(sys.modules, name, mod)

    module = importlib.import_module("parallel_processor")
    module._test_calls = calls
    return module


@pytest.fixture()
def db(pp, monkeypatch):
    """An in-memory SQLite database with the real legacy schema, wired
    into parallel_processor; the pipeline stubs act on its rows the way
    the real ones do."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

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

    monkeypatch.setattr(pp, "get_database", get_database)
    calls = pp._test_calls

    async def preprocess(sparse_dataset, report=None):
        calls["preprocess"].append(_status(S, sparse_dataset.id))
        return [{"title": "enriched", "text": "rewritten", "group": "YouTube"}]

    async def process_queue(session, dataset, new_files=None, *a, preloaded_rows=None, **k):
        # What the real one does on success: flip to processing, then complete.
        calls["process_queue"].append(dataset.id)
        calls["preloaded"].append(preloaded_rows)
        pp.DatasetTable().update_record(session, dataset, status="complete")
        session.commit()

    monkeypatch.setattr(pp, "algorithmic_preprocessing_pipeline", preprocess)
    monkeypatch.setattr(pp, "process_queue", process_queue)
    return S


def _add(S, id, status="pending", notes=None, data_type="csv"):
    from shared.database import Dataset

    with S() as s:
        s.add(Dataset(
            id=id, name=f"dataset {id}", slug=f"slug-{id}", description="video",
            owner_id="u1", owner_email="owner@example.com", public=False,
            data_type=data_type, notes=notes, status=status,
            created_at=datetime.datetime(2026, 1, 1) + datetime.timedelta(minutes=id),
        ))
        s.commit()


def _status(S, id):
    from shared.database import Dataset

    with S() as s:
        row = s.get(Dataset, id)
        return row.status if row else None


def _track(pp, dataset_id, new_files=None):
    processor = pp.ParallelDatasetProcessor()
    return asyncio.run(processor.process_dataset_with_tracking(dataset_id, new_files))


def _failing(message):
    async def boom(*a, **k):
        raise RuntimeError(message)
    return boom


# ─────────────────────────────────────────────────────────────────────
# Bounded shutdown: a wedged build can no longer keep a dead server alive
# ─────────────────────────────────────────────────────────────────────

def _wedged_task():
    never = asyncio.get_running_loop().create_future()

    async def wedged():
        await never

    return asyncio.create_task(wedged())


def test_wait_for_completion_cancels_tasks_still_running_after_timeout(pp):
    async def scenario():
        processor = pp.ParallelDatasetProcessor()
        task = _wedged_task()
        processor.processing_tasks[150] = task
        await asyncio.wait_for(processor.wait_for_completion(timeout=0.05), timeout=5)
        return processor, task

    processor, task = asyncio.run(scenario())
    assert task.cancelled()
    assert processor.processing_tasks == {}


def test_wait_for_completion_without_timeout_still_waits_for_tasks(pp):
    async def scenario():
        processor = pp.ParallelDatasetProcessor()
        finished = []

        async def short():
            await asyncio.sleep(0.05)
            finished.append(True)

        processor.processing_tasks[1] = asyncio.create_task(short())
        await processor.wait_for_completion()
        return finished

    assert asyncio.run(scenario()) == [True]


def test_shutdown_passes_its_timeout_through(pp):
    async def scenario():
        processor = pp.ParallelDatasetProcessor()
        task = _wedged_task()
        processor.processing_tasks[7] = task
        await asyncio.wait_for(processor.shutdown(timeout=0.05), timeout=5)
        return task

    assert asyncio.run(scenario()).cancelled()


# ─────────────────────────────────────────────────────────────────────
# Poller concurrency cap
# ─────────────────────────────────────────────────────────────────────

def _run_poller(pp, S, monkeypatch, cap, already_running=0):
    monkeypatch.setattr(pp.ParallelDatasetProcessor, "MAX_CONCURRENT_DATASETS", cap)
    processor = pp.ParallelDatasetProcessor()
    for i in range(already_running):
        processor.processing_tasks[1000 + i] = object()
    submitted = []

    async def fake_submit(dataset_id, new_files=None):
        submitted.append(dataset_id)
        processor.processing_tasks[dataset_id] = object()
        return True

    processor.submit_dataset_for_processing = fake_submit
    count = asyncio.run(processor.process_pending_datasets())
    return submitted, count


def test_poller_starts_at_most_the_cap_oldest_first(pp, db, monkeypatch):
    for i in range(1, 13):
        _add(db, i, notes=MIRROR)
    submitted, count = _run_poller(pp, db, monkeypatch, cap=2)
    assert submitted == [1, 2]
    assert count == 2


def test_poller_cap_counts_builds_already_running(pp, db, monkeypatch):
    for i in range(1, 6):
        _add(db, i)
    assert _run_poller(pp, db, monkeypatch, cap=2, already_running=1)[0] == [1]
    assert _run_poller(pp, db, monkeypatch, cap=2, already_running=2)[0] == []


def test_poller_without_a_cap_starts_everything_as_before(pp, db, monkeypatch):
    for i in range(1, 13):
        _add(db, i)
    _add(db, 13, status="complete")
    _add(db, 14, status="error")
    submitted, count = _run_poller(pp, db, monkeypatch, cap=0)
    assert submitted == list(range(1, 13))
    assert count == 12


def test_cap_defaults_to_unlimited(pp):
    assert pp.ParallelDatasetProcessor.MAX_CONCURRENT_DATASETS == 0


# ─────────────────────────────────────────────────────────────────────
# Mirror builds: a real status while enriching, 'error' when they fail
# ─────────────────────────────────────────────────────────────────────

def test_mirror_dataset_is_processing_while_it_enriches(pp, db):
    _add(db, 157, notes=MIRROR)
    assert _track(pp, 157) is True
    # Flipped before enrichment started, so boot recovery counts a crash there.
    assert pp._test_calls["preprocess"] == ["processing"]
    assert pp._test_calls["process_queue"] == [157]
    assert _status(db, 157) == "complete"
    assert len(pp._test_calls["success_email"]) == 1


def test_mirror_rows_go_to_the_pipeline_directly(pp, db):
    """The enriched rows are handed to process_queue, never re-read from
    object storage (which served the cached raw export on GCS)."""
    _add(db, 158, notes=MIRROR)
    assert _track(pp, 158) is True
    assert pp._test_calls["preloaded"] == [[{"title": "enriched", "text": "rewritten", "group": "YouTube"}]]


def test_other_doors_still_read_their_own_data(pp, db):
    _add(db, 25)
    assert _track(pp, 25) is True
    assert pp._test_calls["preloaded"] == [None]


def test_mirror_failure_before_the_pipeline_is_marked_error(pp, db, monkeypatch):
    _add(db, 150, notes=MIRROR)
    monkeypatch.setattr(pp, "algorithmic_preprocessing_pipeline", _failing("TikTok enrichment failed"))

    assert _track(pp, 150) is False
    assert _status(db, 150) == "error"  # not 'pending': the poller would re-run it forever
    assert pp._test_calls["process_queue"] == []
    assert len(pp._test_calls["error_email"]) == 1


def test_mirror_flip_never_overrides_a_delete(pp, db):
    _add(db, 151, status="deleting", notes=MIRROR)
    _track(pp, 151)
    assert pp._test_calls["preprocess"] == ["deleting"]


def test_boot_recovery_now_sees_a_mirror_crash_mid_enrichment(pp, db, monkeypatch):
    """The crash case: the process dies during enrichment. On the next boot
    the row is 'processing', so recovery re-queues it AND counts it."""
    _add(db, 152, notes=MIRROR)

    async def crash(sparse_dataset, report=None):
        raise SystemExit("OOM-killed")  # BaseException: no handler runs

    monkeypatch.setattr(pp, "algorithmic_preprocessing_pipeline", crash)
    with pytest.raises(SystemExit):
        _track(pp, 152)
    assert _status(db, 152) == "processing"

    asyncio.run(pp.ParallelDatasetProcessor().recover_stuck_processing_datasets())
    from shared.database import Dataset

    with db() as s:
        row = s.get(Dataset, 152)
        assert row.status == "pending"
        assert row.settings["_crash_recovery_count"] == 1


# ─────────────────────────────────────────────────────────────────────
# Every other door: outcomes unchanged
# ─────────────────────────────────────────────────────────────────────

def test_non_mirror_success_is_unchanged(pp, db):
    _add(db, 20)
    assert _track(pp, 20) is True
    assert pp._test_calls["preprocess"] == []  # no Mirror stage
    assert _status(db, 20) == "complete"


def test_non_mirror_failure_already_marked_error_by_the_pipeline(pp, db, monkeypatch):
    _add(db, 21)

    async def fails_like_process_queue(session, dataset, *a, **k):
        pp.DatasetTable().update_record(session, dataset, status="error")
        session.commit()
        raise RuntimeError("embedding provider down")

    monkeypatch.setattr(pp, "process_queue", fails_like_process_queue)
    assert _track(pp, 21) is False
    assert _status(db, 21) == "error"
    assert len(pp._test_calls["error_email"]) == 1  # still exactly one email


def test_failure_whose_status_write_was_lost_is_marked_error(pp, db, monkeypatch):
    _add(db, 22)
    monkeypatch.setattr(pp, "process_queue", _failing("could not write status"))
    assert _track(pp, 22) is False
    assert _status(db, 22) == "error"


def test_incremental_live_folder_failure_is_not_marked_error(pp, db, monkeypatch):
    # process_queue restores 'complete' itself for an incremental update so
    # the live-folder watcher stays attached; this path must not override it.
    _add(db, 23, status="complete", data_type="live_folder")

    async def fails_incrementally(session, dataset, new_files=None, *a, **k):
        pp.DatasetTable().update_record(session, dataset, status="updating")
        session.commit()
        raise RuntimeError("incremental update failed")

    monkeypatch.setattr(pp, "process_queue", fails_incrementally)
    assert _track(pp, 23, new_files=["a.txt"]) is False
    assert _status(db, 23) == "updating"


def test_failure_before_the_build_starts_is_left_for_a_retry(pp, db, monkeypatch):
    # A WebSocket send error (or DB blip) before the build is entered: the
    # status is left alone so the poller retries, exactly as before.
    _add(db, 24)

    async def broken_ws(message):
        if "dataset_processing_start" in message:
            raise RuntimeError("client went away")

    processor = pp.ParallelDatasetProcessor(websocket_notify_callback=broken_ws)
    assert asyncio.run(processor.process_dataset_with_tracking(24)) is False
    assert _status(db, 24) == "pending"
    assert pp._test_calls["process_queue"] == []


@pytest.mark.parametrize("status", ["deleting", "complete", "error", "updating"])
def test_mark_failed_leaves_other_statuses_alone(pp, db, status):
    _add(db, 3, status=status)
    pp.ParallelDatasetProcessor()._mark_failed(3)
    assert _status(db, 3) == status


def test_mark_failed_survives_a_database_error(pp, monkeypatch):
    def broken():
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(pp, "get_database", broken)
    pp.ParallelDatasetProcessor()._mark_failed(1)  # logs, never raises


# ─────────────────────────────────────────────────────────────────────
# process_exit: the exit is unconditional and non-zero
# ─────────────────────────────────────────────────────────────────────

@pytest.fixture()
def process_exit(real_shared, monkeypatch):
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    monkeypatch.syspath_prepend(PS)
    module = importlib.import_module("process_exit")
    exits = []
    monkeypatch.setattr(module.os, "_exit", lambda code: exits.append(code))
    monkeypatch.setattr(module.logging, "shutdown", lambda: None)
    return module, exits


def test_exit_for_restart_exits_non_zero(process_exit):
    module, exits = process_exit
    module.exit_for_restart("main loop gave up")
    assert exits == [1]


def test_exit_watchdog_fires_if_shutdown_hangs(process_exit):
    module, exits = process_exit
    timer = module.arm_exit_watchdog(0.05, "main loop gave up")
    timer.join(timeout=5)
    assert exits == [1]
    assert timer.daemon  # never keeps the interpreter alive by itself


@pytest.mark.parametrize("surface, restarts", [
    (None, True),          # Docker stacks: LATENTLAB_SURFACE unset -> web
    ("web", True),
    ("electron", False),   # Latent Lab + filescape DMGs: nothing respawns it
])
def test_forced_exit_only_where_a_supervisor_restarts_the_server(
    process_exit, monkeypatch, surface, restarts
):
    module, _ = process_exit
    if surface is None:
        monkeypatch.delenv("LATENTLAB_SURFACE", raising=False)
    else:
        monkeypatch.setenv("LATENTLAB_SURFACE", surface)
    assert module.supervisor_restarts() is restarts


def test_process_queue_uses_preloaded_rows_before_reading_storage():
    """dataset_processor imports the whole document-parsing stack, so pin
    the branch instead: preloaded rows win over the converted_data.csv read."""
    src = open(os.path.join(PS, "dataset_processor.py")).read()
    signature = src[src.index("async def process_queue("):]
    assert "preloaded_rows=None" in signature[:signature.index('"""')]
    step = src[src.index('"DOWNLOADING_DATA", progress_callback'):]
    step = step[:step.index("CREATING_DATE_PARSER")]
    assert step.index("if preloaded_rows is not None:") < step.index("get_data_from_csv")
    assert "raw_data = list(preloaded_rows)" in step


def test_main_loop_exits_for_restart_after_fatal_errors():
    """main() is too entangled (servers, DB, watchers) to drive in a unit
    test; pin the wiring instead: the fatal branch records a reason; when a
    supervisor restarts the server it arms the watchdog, bounds the
    processor wait and exits. Otherwise (a normal shutdown, or Electron)
    the unbounded wait is unchanged."""
    src = open(os.path.join(PS, "main.py")).read()
    fatal_branch = src[src.index("Too many consecutive errors in main loop"):]
    assert "fatal_reason = (" in fatal_branch.split("break", 1)[0]
    shutdown = src[src.index('logger.info("Shutting down processing server...")'):]
    shutdown = shutdown.split('if __name__ == "__main__":')[0]
    assert "restart_after_shutdown = bool(fatal_reason) and supervisor_restarts()" in shutdown
    assert "arm_exit_watchdog(FATAL_SHUTDOWN_GRACE_S + 30, fatal_reason)" in shutdown
    assert "timeout=FATAL_SHUTDOWN_GRACE_S if restart_after_shutdown else None" in shutdown
    assert "if restart_after_shutdown:\n        exit_for_restart(fatal_reason)" in shutdown
