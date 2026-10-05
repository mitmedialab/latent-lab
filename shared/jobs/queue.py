"""Postgres-native job queue (FOR UPDATE SKIP LOCKED).

Broker-free by design: works identically on Docker, K8s (N worker replicas),
and Electron's bundled Postgres. All functions take a SQLAlchemy Session and
commit their own unit of work unless noted.

Semantics:
- ``enqueue`` dedupes on the content key: an existing done row satisfies the
  step (returns it, nothing queued); an existing QUEUED row absorbs the new
  call's ``depends_on`` (union — a later batch collapsing into a queued job
  must still gate it on that batch's work); an existing RUNNING row is
  returned as-is. ``force=True`` queues even over a done row (never over an
  active one — the partial unique index forbids two active jobs with one
  key). Freshly inserted rows carry a transient ``_newly_enqueued`` marker so
  callers can distinguish "created for me" from "collapsed into pre-existing".
- ``claim`` atomically hands one runnable job to one worker. Runnable =
  queued, run_after due, all depends_on done. SKIP LOCKED means concurrent
  claimers never block or double-claim.
- ``fail`` retries with exponential backoff until max_attempts, then parks the
  job as failed AND cascades: queued jobs depending (transitively) on a
  failed job can never run — the claim gate requires deps 'done' — so they
  park as failed too, releasing their active-key slots for re-enqueue.
- ``complete``/``fail``/``heartbeat`` are fenced by ``worker``: after a
  lease expiry hands the job to another worker, the previous holder's
  terminal writes match zero rows instead of corrupting the new holder's run.
- ``requeue_stale`` returns lease-expired running jobs (dead worker) to the
  queue, or fails them (with the same cascade) if attempts are exhausted.
"""

import datetime
import logging
from typing import Optional, Sequence

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from shared.database.v2.models import Job
from .keys import content_key

logger = logging.getLogger(__name__)

DEFAULT_LEASE_SECONDS = 300
_BACKOFF_BASE_SECONDS = 30


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def enqueue(
    session: Session,
    kind: str,
    *,
    dataset_id: Optional[int] = None,
    payload: Optional[dict] = None,
    key_inputs: Optional[dict] = None,
    params: Optional[dict] = None,
    priority: int = 0,
    weight_class: str = "io",
    depends_on: Optional[Sequence[int]] = None,
    max_attempts: int = 3,
    run_after: Optional[datetime.datetime] = None,
    force: bool = False,
) -> Job:
    """Enqueue a step, deduped by content key. Returns the governing Job row
    (which may be a pre-existing done/active one). Freshly inserted rows are
    marked with a transient ``_newly_enqueued = True`` attribute."""
    key = content_key(kind, key_inputs, params)

    last_error: Optional[IntegrityError] = None
    for _attempt in range(3):
        existing = (
            session.query(Job)
            .filter(Job.key == key, Job.state.in_(("queued", "running", "done")))
            .order_by(Job.id.desc())
            .first()
        )
        if existing is not None:
            # The session identity map can hand back the same instance a
            # prior enqueue marked — overwrite so the marker describes THIS
            # call ("collapsed into pre-existing", not "created for me").
            existing._newly_enqueued = False
            if existing.state == "queued":
                # Absorb the caller's dependencies: a batch collapsing into a
                # queued job (e.g. a second sync deduping into a pending fit)
                # must still gate that job on its own item work — dropping
                # depends_on here left later-batch items permanently
                # unscheduled downstream.
                if depends_on and not set(depends_on) <= set(existing.depends_on or []):
                    existing.depends_on = sorted(
                        set(existing.depends_on or []) | set(depends_on)
                    )
                    session.commit()
                return existing
            if existing.state == "running":
                return existing
            if existing.state == "done" and not force:
                return existing

        job = Job(
            dataset_id=dataset_id,
            kind=kind,
            key=key,
            payload=payload,
            priority=priority,
            weight_class=weight_class,
            depends_on=list(depends_on) if depends_on else None,
            max_attempts=max_attempts,
            run_after=run_after or _utcnow(),
        )
        session.add(job)
        try:
            session.commit()
        except IntegrityError as e:
            # Concurrent enqueue of the same key won the partial unique
            # index. Loop back and re-resolve from scratch: the winner may
            # still be active (adopt it), or may already have finished (its
            # done row no longer holds the index, so our insert can succeed
            # on the next pass — giving up here would surface a spurious
            # error for a perfectly serviceable enqueue).
            session.rollback()
            last_error = e
            continue
        job._newly_enqueued = True  # transient, this-session-only marker
        return job
    raise last_error  # three straight index collisions: genuinely stuck


_CLAIM_SQL = text(
    """
    WITH next_job AS (
        SELECT id FROM job
        WHERE state = 'queued'
          AND run_after <= now()
          AND (:kinds_any OR kind = ANY(:kinds))
          AND (:weights_any OR weight_class = ANY(:weights))
          AND NOT EXISTS (
              SELECT 1 FROM unnest(depends_on) AS dep(dep_id)
              JOIN job dj ON dj.id = dep.dep_id
              WHERE dj.state <> 'done'
          )
        ORDER BY priority DESC, id
        FOR UPDATE SKIP LOCKED
        LIMIT 1
    )
    UPDATE job j
    SET state = 'running',
        claimed_by = :worker,
        claimed_at = now(),
        heartbeat_at = now(),
        attempts = attempts + 1
    FROM next_job
    WHERE j.id = next_job.id
    RETURNING j.id
    """
)


def claim(
    session: Session,
    worker: str,
    kinds: Optional[Sequence[str]] = None,
    weight_classes: Optional[Sequence[str]] = None,
) -> Optional[Job]:
    """Atomically claim one runnable job, or None if the queue is drained."""
    row = session.execute(
        _CLAIM_SQL,
        {
            "worker": worker,
            "kinds_any": kinds is None,
            "kinds": list(kinds or ["-"]),
            "weights_any": weight_classes is None,
            "weights": list(weight_classes or ["-"]),
        },
    ).fetchone()
    session.commit()
    if row is None:
        return None
    return session.get(Job, row[0])


def heartbeat(session: Session, job_id: int, worker: Optional[str] = None) -> bool:
    """Refresh the lease. Fenced: with ``worker`` given, a job whose lease
    moved to another holder (requeue_stale → re-claim) matches zero rows.
    Returns True when the lease is still ours."""
    q = session.query(Job).filter(Job.id == job_id, Job.state == "running")
    if worker is not None:
        q = q.filter(Job.claimed_by == worker)
    updated = q.update({"heartbeat_at": _utcnow()})
    session.commit()
    return bool(updated)


def complete(
    session: Session,
    job_id: int,
    result: Optional[dict] = None,
    worker: Optional[str] = None,
) -> bool:
    """Mark a job done. Fenced when the caller identifies itself: with
    ``worker`` given, only the row's current lease holder can write — a
    previous holder whose lease was reclaimed matches zero rows instead of
    overwriting the new holder's run. Anonymous calls (worker=None, e.g.
    administrative completion of an unclaimed job) keep the legacy
    unconditional behavior. Returns True when the write landed."""
    q = session.query(Job).filter(Job.id == job_id)
    if worker is not None:
        q = q.filter(Job.state == "running", Job.claimed_by == worker)
    updated = q.update(
        {
            "state": "done",
            "result": result,
            "error": None,
            "finished_at": _utcnow(),
        }
    )
    session.commit()
    if not updated:
        logger.warning(
            f"complete(job {job_id}) fenced out (lease lost or not running); "
            "result discarded — the current holder's run is authoritative"
        )
    return bool(updated)


class NonRetryableStepError(RuntimeError):
    """Raise from a step handler when a retry cannot help — a deterministic
    failure such as plan params that match nothing. The worker parks the
    job failed at once (no backoff, no attempts left unspent), so the
    failure is visible to the user immediately instead of after the
    full retry ladder."""


def _park_failed(session: Session, job: Job, error: str) -> None:
    """Park one job as failed and cascade to its queued dependents.

    The claim gate requires every dependency 'done', so a queued job
    depending on a failed one can never run — leaving it queued would both
    wedge it forever and hold its active-key unique-index slot, blocking any
    future re-enqueue of the same content key. Parking the whole downstream
    subgraph makes the failure terminal, visible, and recoverable (a later
    force enqueue can create fresh rows)."""
    job.state = "failed"
    job.error = error[:10_000]
    job.finished_at = _utcnow()

    frontier = [job.id]
    failed_ids = {job.id}
    while frontier:
        dependents = (
            session.query(Job)
            .filter(Job.state == "queued", Job.depends_on.overlap(frontier))
            .all()
        )
        frontier = []
        for dep in dependents:
            upstream = sorted(set(dep.depends_on or []) & failed_ids)
            dep.state = "failed"
            dep.error = f"upstream job(s) failed: {upstream}"
            dep.finished_at = _utcnow()
            failed_ids.add(dep.id)
            frontier.append(dep.id)


def fail(
    session: Session,
    job_id: int,
    error: str,
    worker: Optional[str] = None,
    retry: bool = True,
) -> Optional[str]:
    """Retry with exponential backoff, or park as failed (cascading to
    dependents) when attempts are exhausted — or immediately when
    ``retry`` is False (a NonRetryableStepError). Fenced like ``complete``
    when ``worker`` identifies the caller. Returns the job's resulting
    state ('queued' | 'failed'), or None when the write was fenced out or
    the job is gone."""
    job = session.get(Job, job_id)
    if job is None:
        return None
    if worker is not None and (job.state != "running" or job.claimed_by != worker):
        logger.warning(
            f"fail(job {job_id}) fenced out (state={job.state}, "
            f"claimed_by={job.claimed_by!r}); not recording"
        )
        return None
    if not retry or job.attempts >= job.max_attempts:
        _park_failed(session, job, error)
    else:
        job.state = "queued"
        job.error = error[:10_000]
        job.claimed_by = None
        job.run_after = _utcnow() + datetime.timedelta(
            seconds=_BACKOFF_BASE_SECONDS * (2 ** (job.attempts - 1))
        )
    session.commit()
    return job.state


def requeue_stale(
    session: Session, lease_seconds: int = DEFAULT_LEASE_SECONDS
) -> int:
    """Return lease-expired running jobs (dead/hung worker) to the queue;
    park exhausted ones as failed (with the dependent cascade). Returns the
    number of jobs touched."""
    cutoff = _utcnow() - datetime.timedelta(seconds=lease_seconds)
    stale = (
        session.query(Job)
        .filter(Job.state == "running", Job.heartbeat_at < cutoff)
        .with_for_update(skip_locked=True)
        .all()
    )
    for job in stale:
        if job.attempts >= job.max_attempts:
            _park_failed(session, job, (job.error or "") + " | lease expired")
        else:
            job.state = "queued"
            job.claimed_by = None
    session.commit()
    return len(stale)
