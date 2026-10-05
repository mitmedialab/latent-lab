"""Job worker processes (Phase 1).

Workers are OS processes, not asyncio tasks — CPU-bound steps (UMAP fit,
HDBSCAN) stop freezing the event loop that serves sync ticks and progress.
Each worker loops: claim → execute registered handler → complete/fail, with a
heartbeat thread keeping the lease alive; a lease-expiry sweep in the pool
supervisor returns dead workers' jobs to the queue.

Off by default: the pool starts only when LATENTLAB_JOB_WORKERS > 0, so
Phase 1 changes no legacy behavior. Electron/single-node sets 1; cloud worker
replicas set N per container.
"""

import logging
import multiprocessing
import os
import signal
import threading
import time
import traceback

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = float(os.getenv("LATENTLAB_JOB_POLL_SECONDS", "2"))
LEASE_SECONDS = int(os.getenv("LATENTLAB_JOB_LEASE_SECONDS", "300"))


def _worker_main(worker_id: str) -> None:
    # Imports happen inside the child so a fork never shares the parent's
    # engine/socket state; get_database builds per-process connections.
    from shared.database.database import get_database
    from shared.jobs import claim, complete, fail, get_handler, heartbeat
    from shared.jobs.registry import registered_kinds

    # Step handlers register on import — a worker that skips these imports
    # would claim jobs and fail every one with "no handler registered".
    import shared.ingest  # noqa: F401 — parse/chunk/embed/item_embed/finalize/reingest
    import shared.analysis  # noqa: F401 — project_fit/project_transform
    import shared.migration_v2  # noqa: F401 — migrate_dataset/migrate_finalize
    try:
        import ingest_v2  # noqa: F401 — source_sync (processing-server only)
    except ImportError as e:
        logger.warning(
            f"[{worker_id}] source_sync step unavailable: {e} — this worker "
            "will not claim source_sync jobs (left for capable workers)"
        )

    # Claim only kinds this process actually has handlers for. A worker
    # missing an import must leave those jobs for capable peers, not claim
    # them and burn their attempts on 'no handler registered'.
    my_kinds = registered_kinds()

    stop = threading.Event()

    def _sigterm(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGTERM, _sigterm)
    signal.signal(signal.SIGINT, _sigterm)

    logger.info(f"[{worker_id}] job worker started")
    while not stop.is_set():
        job_row = None
        try:
            with next(get_database()) as session:
                job_row = claim(session, worker=worker_id, kinds=my_kinds)
                if job_row is None:
                    session.close()
                else:
                    job_id, kind, payload = job_row.id, job_row.kind, job_row.payload
                    job_dataset_id = job_row.dataset_id
        except Exception as e:
            logger.error(f"[{worker_id}] claim failed: {e}")
            time.sleep(POLL_INTERVAL_SECONDS)
            continue

        if job_row is None:
            stop.wait(POLL_INTERVAL_SECONDS)
            continue

        # Delete-while-processing guard (see DELETE /dataset/{id}): the
        # endpoint marks the dataset 'deleting', then purges every v2 row —
        # this job's row included. v2 tables carry no FK into the dataset
        # table, so work started now would leave permanent orphans.
        if job_dataset_id is not None:
            try:
                with next(get_database()) as session:
                    from shared.database.database import Dataset

                    ds_row = (
                        session.query(Dataset.status)
                        .filter(Dataset.id == job_dataset_id)
                        .first()
                    )
                    if ds_row is None:
                        # Dataset row is gone: this job (and anything a
                        # racing handler re-created after the purge) is an
                        # orphan — purge the residue, job rows included.
                        from shared.database.v2.purge import purge_v2_dataset

                        purge_v2_dataset(session, job_dataset_id)
                        session.commit()
                        logger.info(
                            f"[{worker_id}] job {job_id} ({kind}): dataset "
                            f"{job_dataset_id} deleted — purged orphan v2 rows"
                        )
                        continue
                    if (ds_row[0] or "") == "deleting":
                        # Delete in flight: leave the row for its purge. No
                        # terminal write — if the delete fails, the lease
                        # expires and the job requeues for a later retry.
                        logger.info(
                            f"[{worker_id}] job {job_id} ({kind}): dataset "
                            f"{job_dataset_id} is being deleted — skipping"
                        )
                        continue
            except Exception as e:
                logger.warning(
                    f"[{worker_id}] liveness check failed for job {job_id}: {e}"
                )

        handler = get_handler(kind)
        hb_stop = threading.Event()

        def _heartbeat_loop(jid=job_id):
            while not hb_stop.wait(LEASE_SECONDS / 3):
                try:
                    with next(get_database()) as s:
                        heartbeat(s, jid, worker=worker_id)
                except Exception as e:
                    logger.warning(f"[{worker_id}] heartbeat failed for job {jid}: {e}")

        hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
        hb_thread.start()
        try:
            if handler is None:
                raise RuntimeError(f"no handler registered for job kind '{kind}'")
            with next(get_database()) as session:
                result = handler(session, payload)
            with next(get_database()) as session:
                if job_dataset_id is not None:
                    # A DELETE may have purged the dataset while the handler
                    # ran; anything it committed after the purge is orphaned
                    # (no FK reaches it). Re-check and collect the residue.
                    from shared.database.database import Dataset

                    if (
                        session.query(Dataset.id)
                        .filter(Dataset.id == job_dataset_id)
                        .first()
                        is None
                    ):
                        from shared.database.v2.purge import purge_v2_dataset

                        purge_v2_dataset(session, job_dataset_id)
                        session.commit()
                        logger.info(
                            f"[{worker_id}] job {job_id} ({kind}): dataset "
                            f"{job_dataset_id} deleted mid-run — purged residue"
                        )
                        continue
                complete(session, job_id, result, worker=worker_id)
            logger.info(f"[{worker_id}] job {job_id} ({kind}) done")
        except Exception as e:
            logger.error(
                f"[{worker_id}] job {job_id} ({kind}) failed: {e}\n"
                f"{traceback.format_exc()}"
            )
            try:
                with next(get_database()) as session:
                    final_state = fail(session, job_id, f"{e}", worker=worker_id)
                if final_state == "failed" and job_dataset_id is not None:
                    # The job (and, via the cascade, its dependents) is
                    # terminally failed — surface it on the dataset row so
                    # status polling shows 'error' instead of an eternal
                    # 'processing', and /reprocess becomes available.
                    from shared.ingest.steps import mark_dataset_error

                    mark_dataset_error(job_dataset_id)
            except Exception as e2:
                logger.error(f"[{worker_id}] could not record failure: {e2}")
        finally:
            hb_stop.set()
            hb_thread.join(timeout=2)

    logger.info(f"[{worker_id}] job worker stopped")


class WorkerPool:
    """Supervises N worker processes + a periodic stale-lease sweep."""

    def __init__(self, n: int):
        self.n = n
        self.processes: list = []
        self._sweep_stop = threading.Event()
        self._sweep_thread: threading.Thread | None = None

    def start(self) -> None:
        ctx = multiprocessing.get_context("spawn")  # no forked engine state
        for i in range(self.n):
            worker_id = f"{os.getenv('HOSTNAME', 'local')}:worker-{i}"
            p = ctx.Process(target=_worker_main, args=(worker_id,), daemon=True)
            p.start()
            self.processes.append(p)
        self._sweep_thread = threading.Thread(target=self._sweep_loop, daemon=True)
        self._sweep_thread.start()
        logger.info(f"Started {self.n} job worker(s)")

    def _sweep_loop(self) -> None:
        import datetime as _dt

        from shared.database.database import get_database
        from shared.database.v2.models import Job
        from shared.ingest.steps import mark_dataset_error
        from shared.jobs import requeue_stale

        while not self._sweep_stop.wait(LEASE_SECONDS):
            try:
                with next(get_database()) as session:
                    touched = requeue_stale(session, lease_seconds=LEASE_SECONDS)
                if touched:
                    logger.warning(f"requeued {touched} stale job(s)")
                    # The sweep can park exhausted jobs as failed (plus their
                    # dependent cascade) — propagate to the dataset row the
                    # same way a worker-observed failure does. Scoped to
                    # freshly-finished failures so an old, already-recovered
                    # failure can't re-flip a later run.
                    cutoff = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(
                        seconds=LEASE_SECONDS + 60
                    )
                    with next(get_database()) as session:
                        recent_failed_datasets = {
                            row[0]
                            for row in session.query(Job.dataset_id)
                            .filter(
                                Job.state == "failed",
                                Job.dataset_id.isnot(None),
                                Job.finished_at >= cutoff,
                            )
                            .distinct()
                        }
                    for ds_id in recent_failed_datasets:
                        mark_dataset_error(ds_id)
            except Exception as e:
                logger.error(f"stale-lease sweep failed: {e}")

    def stop(self) -> None:
        self._sweep_stop.set()
        for p in self.processes:
            if p.is_alive():
                p.terminate()
        for p in self.processes:
            p.join(timeout=10)
        logger.info("Job workers stopped")


def maybe_start_worker_pool() -> "WorkerPool | None":
    n = int(os.getenv("LATENTLAB_JOB_WORKERS", "0"))
    if n <= 0:
        return None
    pool = WorkerPool(n)
    pool.start()
    return pool
