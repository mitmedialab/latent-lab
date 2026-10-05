"""Read-only status view over the job table (no queue mutation).

The queue module (enqueue/claim/complete/fail) is all write paths; this is
the reporting side — a per-dataset summary of the execution plane for
surfaces like the chat agent's get_processing_status tool
(docs/spec-agentic-system-access-v2.md).
"""

from typing import Any, Dict

from sqlalchemy import func
from sqlalchemy.orm import Session

from shared.database.v2.models import Job


def dataset_job_summary(
    session: Session,
    dataset_id: int,
    recent_failed: int = 3,
    error_chars: int = 200,
) -> Dict[str, Any]:
    """Summarize one dataset's jobs:

    {"counts": {kind: {state: n}},                      # GROUP BY kind, state
     "queued": n, "running": n, "failed": n, "done": n, # totals
     "recent_failures": [{"kind", "error", "finished_at"}]}  # newest first

    Uses ix_job_dataset (dataset_id, state); errors are truncated to
    ``error_chars`` so a stack trace can't flood the model's context.
    """
    counts: Dict[str, Dict[str, int]] = {}
    totals = {"queued": 0, "running": 0, "failed": 0, "done": 0}
    rows = (
        session.query(Job.kind, Job.state, func.count(Job.id))
        .filter(Job.dataset_id == dataset_id)
        .group_by(Job.kind, Job.state)
        .all()
    )
    for kind, state, n in rows:
        counts.setdefault(kind, {})[state] = int(n)
        if state in totals:
            totals[state] += int(n)

    failures = (
        session.query(Job.kind, Job.error, Job.finished_at)
        .filter(Job.dataset_id == dataset_id, Job.state == "failed")
        .order_by(Job.finished_at.desc().nulls_last(), Job.id.desc())
        .limit(recent_failed)
        .all()
    )
    recent = [
        {
            "kind": kind,
            "error": (error or "")[:error_chars],
            "finished_at": finished_at.isoformat() if finished_at else None,
        }
        for kind, error, finished_at in failures
    ]
    return {"counts": counts, **totals, "recent_failures": recent}


UPSTREAM_FAILURE_PREFIX = "upstream job(s) failed"


def root_failure(
    session: Session, dataset_id: int, error_chars: int = 400
) -> Dict[str, Any]:
    """The FIRST failed job that is not a cascade victim — the root cause a
    person needs. Cascaded dependents are parked with a later finished_at
    and an 'upstream job(s) failed' error, so newest-first summaries push
    the real failure out of view. Returns {} when nothing failed."""
    row = (
        session.query(Job.kind, Job.error, Job.finished_at)
        .filter(Job.dataset_id == dataset_id, Job.state == "failed")
        .filter(~Job.error.startswith(UPSTREAM_FAILURE_PREFIX))
        .order_by(Job.finished_at.asc().nulls_last(), Job.id.asc())
        .first()
    )
    if row is None:
        return {}
    kind, error, finished_at = row
    return {
        "kind": kind,
        "error": (error or "")[:error_chars],
        "finished_at": finished_at.isoformat() if finished_at else None,
    }
