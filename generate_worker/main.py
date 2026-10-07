"""generate-worker entrypoint (ADR-073, spec §7.2).

A claim loop modeled on processing_server/jobs_worker.py, with three
deliberate differences:

- Child workers import ``shared.generate`` (whose package import
  registers the generate_collect / generate_probe handlers) and claim
  with an EXPLICIT kinds list (GENERATE_KINDS) — never
  ``registered_kinds()``. The collect handler lazily imports
  ``shared.ingest`` at run time, and that package import registers the
  ingest DAG step handlers in-process; the explicit list keeps this
  worker from claiming them (kind placement decides where work runs).
- The supervisor runs its own stale-lease sweep guarded by a Postgres
  advisory lock, so single-stack deploys don't rely on the
  processing-server pool's global kind-agnostic sweep being up, and N
  replicas of this container don't duplicate the work.
- The supervisor also runs the refresh due-scan (spec §9): live-mode
  generate datasets whose ``last_synced_at`` is older than their
  interval get a ``generate_collect`` enqueued under the
  one-in-flight key (stable content key + force=True; collapsing into
  an already-active job is the intended no-op).

Off by default: ``LATENTLAB_GENERATE_WORKERS`` unset/0 idles the
container (a logged sleep loop, not a crash loop) so hosted stacks can
ship the service entry without forcing the feature on.
"""

import logging
import multiprocessing
import os
import signal
import sys
import threading
import time
import traceback

logger = logging.getLogger("generate_worker")


def _env_int(name: str, default: int) -> int:
    """Guarded int env parse: a malformed value logs and falls back to
    the default instead of crashing the container (compose ``restart:
    always`` would turn that into a crash loop). Mirrors
    app_server/api/v1/generate/router.py:_workers_configured."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning(f"invalid {name}={raw!r} — falling back to {default}")
        return default


def _env_float(name: str, default: float) -> float:
    """Float twin of ``_env_int`` — same fall-back-don't-crash posture."""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning(f"invalid {name}={raw!r} — falling back to {default}")
        return default


POLL_INTERVAL_SECONDS = _env_float("LATENTLAB_JOB_POLL_SECONDS", 2.0)
LEASE_SECONDS = _env_int("LATENTLAB_JOB_LEASE_SECONDS", 300)
REFRESH_SCAN_SECONDS = 30.0
DEFAULT_REFRESH_INTERVAL_SECONDS = 86400

# Advisory-lock key for this container's stale-lease sweep: only one
# holder cluster-wide runs it per tick, so generate-worker replicas do
# not duplicate the processing-server pool's global sweep (requeue_stale
# is kind-agnostic — whoever runs it covers everyone's jobs).
SWEEP_ADVISORY_LOCK_KEY = 823471


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def _worker_main(worker_id: str) -> None:
    # Imports happen inside the child so a spawn never shares the parent's
    # engine/socket state; get_database builds per-process connections.
    _setup_logging()

    from shared.database.database import get_database
    from shared.jobs import (
        NonRetryableStepError,
        claim,
        complete,
        fail,
        get_handler,
        heartbeat,
    )

    # Handler registration: importing shared.generate registers the
    # generate_collect/generate_probe @step handlers. Deliberately NO
    # module-level import of shared.ingest / shared.analysis /
    # shared.migration_v2 — the collect handler pulls shared.ingest in
    # lazily when it lands a batch, and the explicit kinds list below
    # keeps the DAG kinds it registers as a side effect out of our claims.
    import shared.generate  # noqa: F401 — registers generate_* handlers
    from shared.generate import GENERATE_KINDS

    my_kinds = list(GENERATE_KINDS)

    stop = threading.Event()

    def _sigterm(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGTERM, _sigterm)
    signal.signal(signal.SIGINT, _sigterm)

    logger.info(f"[{worker_id}] generate worker started (kinds={my_kinds})")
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
                    final_state = fail(
                        session,
                        job_id,
                        f"{e}",
                        worker=worker_id,
                        # A deterministic failure parks at once; anything
                        # else keeps the queue's backoff ladder.
                        retry=not isinstance(e, NonRetryableStepError),
                    )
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

    logger.info(f"[{worker_id}] generate worker stopped")


class GenerateWorkerPool:
    """Supervises N worker processes + the sweep and refresh due-scan."""

    def __init__(self, n: int):
        self.n = n
        self.processes: list = []
        self._stop = threading.Event()
        self._threads: list = []

    def start(self) -> None:
        ctx = multiprocessing.get_context("spawn")  # no forked engine state
        for i in range(self.n):
            worker_id = f"{os.getenv('HOSTNAME', 'local')}:generate-{i}"
            p = ctx.Process(target=_worker_main, args=(worker_id,), daemon=True)
            p.start()
            self.processes.append(p)
        for target in (self._sweep_loop, self._refresh_scan_loop):
            t = threading.Thread(target=target, daemon=True)
            t.start()
            self._threads.append(t)
        logger.info(f"Started {self.n} generate worker(s)")

    def _sweep_loop(self) -> None:
        """Stale-lease sweep, advisory-lock guarded.

        requeue_stale is kind-agnostic and idempotent; the lock just keeps
        this container from duplicating the processing-server pool's global
        sweep (and generate-worker replicas from duplicating each other)
        while making single-stack deploys independent of start ordering.
        When the sweep parks exhausted jobs as failed, propagate to the
        dataset row exactly like a worker-observed failure would.
        """
        import datetime as _dt

        import sqlalchemy as sa

        from shared.database.database import get_database
        from shared.database.v2.models import Job
        from shared.jobs import requeue_stale

        while not self._stop.wait(LEASE_SECONDS):
            try:
                with next(get_database()) as lock_session:
                    # Session-level advisory lock: held on this connection
                    # (pinned by the open transaction) until the explicit
                    # unlock below; released by Postgres if we die.
                    got = lock_session.execute(
                        sa.text("SELECT pg_try_advisory_lock(:key)"),
                        {"key": SWEEP_ADVISORY_LOCK_KEY},
                    ).scalar()
                    if not got:
                        continue  # another sweeper holds it this tick
                    try:
                        with next(get_database()) as session:
                            touched = requeue_stale(
                                session, lease_seconds=LEASE_SECONDS
                            )
                        if touched:
                            logger.warning(f"requeued {touched} stale job(s)")
                            # The sweep can park exhausted jobs as failed
                            # (plus their dependent cascade) — propagate to
                            # the dataset row the same way a worker-observed
                            # failure does. Scoped to freshly-finished
                            # failures so an old, already-recovered failure
                            # can't re-flip a later run.
                            cutoff = _dt.datetime.now(
                                _dt.timezone.utc
                            ) - _dt.timedelta(seconds=LEASE_SECONDS + 60)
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
                            if recent_failed_datasets:
                                # Lazy: pulling shared.ingest registers the
                                # DAG handlers, which is harmless in the
                                # supervisor (it never claims), but keep it
                                # out of module import all the same.
                                from shared.ingest.steps import mark_dataset_error

                                for ds_id in recent_failed_datasets:
                                    mark_dataset_error(ds_id)
                    finally:
                        lock_session.execute(
                            sa.text("SELECT pg_advisory_unlock(:key)"),
                            {"key": SWEEP_ADVISORY_LOCK_KEY},
                        )
                        lock_session.commit()
            except Exception as e:
                logger.error(f"stale-lease sweep failed: {e}")

    def _refresh_scan_loop(self) -> None:
        """Refresh due-scan (spec §9): re-run live-mode generate plans.

        Every ~30s, find v2 generate sources whose plan says
        refresh.mode == 'live' and whose legacy dataset row is complete,
        unpaused, and past its sync interval — then enqueue
        generate_collect under the one-in-flight key (force=True over a
        done row re-arms; collapsing into an active job is a silent skip).

        Circuit breaker: a dataset whose most recent generate_collect
        terminally failed is skipped — re-enqueueing every tick forever
        would hammer a broken plan with no backoff. The user's explicit
        /reprocess is the recovery path: it force-enqueues regardless,
        and the newer non-failed job row it creates un-trips the breaker.
        """
        import sqlalchemy as sa

        from shared.database.database import get_database
        from shared.database.v2.models import GenerationConversation, Job, Source
        from shared.jobs import enqueue

        due_sql = sa.text(
            """
            SELECT id FROM dataset
            WHERE id = :id
              AND status = 'complete'
              AND COALESCE(sync_paused, false) = false
              AND (
                  last_synced_at IS NULL
                  OR last_synced_at < now() - make_interval(
                      secs => COALESCE(sync_interval_seconds, :default_interval))
              )
            """
        )

        while not self._stop.wait(REFRESH_SCAN_SECONDS):
            try:
                with next(get_database()) as session:
                    sources = (
                        session.query(Source)
                        .filter(Source.adapter_type == "generate")
                        .all()
                    )
                    for source in sources:
                        config = source.config or {}
                        plan = config.get("plan") or {}
                        refresh = plan.get("refresh") or {}
                        if refresh.get("mode") != "live":
                            continue
                        ds_id = source.dataset_id
                        due = session.execute(
                            due_sql,
                            {
                                "id": ds_id,
                                "default_interval": DEFAULT_REFRESH_INTERVAL_SECONDS,
                            },
                        ).first()
                        if due is None:
                            continue
                        last_collect = (
                            session.query(Job.state)
                            .filter(
                                Job.kind == "generate_collect",
                                Job.dataset_id == ds_id,
                            )
                            .order_by(Job.id.desc())
                            .first()
                        )
                        if (
                            last_collect is not None
                            and last_collect[0] == "failed"
                        ):
                            logger.info(
                                f"refresh due-scan: dataset {ds_id} last "
                                f"generate_collect failed — skipping "
                                f"(explicit /reprocess re-arms)"
                            )
                            continue
                        # A cancel belongs to the run it was issued against;
                        # a newly scheduled run starts clean (the flag is
                        # honoured, not consumed, at run entry — so it must
                        # be cleared where runs are enqueued: here, approve,
                        # and /reprocess). Cleared BEFORE the enqueue commits
                        # so a worker polling in between cannot claim the new
                        # job with the old flag still set; clearing when the
                        # enqueue then collapses into an active job is a
                        # harmless no-op.
                        conv_id = config.get("conversation_id")
                        if conv_id is not None:
                            session.query(GenerationConversation).filter(
                                GenerationConversation.id == conv_id
                            ).update(
                                {"cancel_requested": False},
                                synchronize_session=False,
                            )
                        job = enqueue(
                            session,
                            "generate_collect",
                            dataset_id=ds_id,
                            payload={
                                "dataset_id": ds_id,
                                "conversation_id": config.get("conversation_id"),
                            },
                            key_inputs={
                                "dataset_id": ds_id,
                                "kind": "generate_collect",
                            },
                            force=True,
                        )
                        if getattr(job, "_newly_enqueued", False):
                            logger.info(
                                f"refresh due-scan: enqueued generate_collect "
                                f"for dataset {ds_id} (job {job.id})"
                            )
                        # else: collapsed into an active job — silent skip.
            except Exception as e:
                logger.error(f"refresh due-scan failed: {e}")

    def stop(self) -> None:
        self._stop.set()
        for p in self.processes:
            if p.is_alive():
                p.terminate()
        for p in self.processes:
            p.join(timeout=10)
        logger.info("Generate workers stopped")


def _wait_for_database(max_retries: int = 30, delay_seconds: float = 2.0) -> bool:
    """Wait for Postgres before starting the pool (no entrypoint.sh here;
    the retry loop is the bootstrap). The import itself lives inside the
    loop: the legacy shared.database.database connects at import time, so
    a down DB can fail the import — a failed import is not cached and
    retries cleanly."""
    for attempt in range(1, max_retries + 1):
        try:
            import sqlalchemy as sa

            from shared.database.database import get_database

            with next(get_database()) as session:
                session.execute(sa.text("SELECT 1"))
            logger.info("database is reachable")
            return True
        except Exception as e:
            logger.info(
                f"waiting for database ({attempt}/{max_retries}): {e}"
            )
            time.sleep(delay_seconds)
    logger.error(f"database unreachable after {max_retries} attempts")
    return False


def main() -> None:
    _setup_logging()

    stop = threading.Event()

    def _sig(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)

    # Guarded parse: a typo'd value degrades to the idle loop below
    # instead of a ValueError crash loop under compose restart: always.
    n = _env_int("LATENTLAB_GENERATE_WORKERS", 0)
    if n <= 0:
        # Disabled deployments keep the container alive but inert — an
        # idling sleep loop, not exit(0), so compose restart policies
        # don't crash-loop the service when the feature is off.
        logger.info(
            "LATENTLAB_GENERATE_WORKERS is 0 — generate-worker disabled; "
            "idling (set LATENTLAB_GENERATE_WORKERS > 0 to enable)"
        )
        while not stop.wait(3600):
            pass
        return

    # Self-hosted object store: bucket + public-read policy (no-op on GCS);
    # the collectors write dataset content there. Waits
    # LATENTLAB_OBJECT_STORE_WAIT seconds for a store that is still starting.
    from shared.storage.bootstrap import ensure_bucket

    ensure_bucket()

    if not _wait_for_database():
        sys.exit(1)

    pool = GenerateWorkerPool(n)
    pool.start()
    try:
        while not stop.wait(5):
            pass
    finally:
        pool.stop()


if __name__ == "__main__":
    main()
