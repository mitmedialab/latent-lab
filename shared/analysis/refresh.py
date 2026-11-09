"""Server-side bulk refresh of the v2 analysis plane (ADR-072 follow-up).

Brings existing v2 datasets up to the current analysis fidelity WITHOUT
re-embedding: for each dataset the audit (``audit.py``) classifies as
stale — or every selected dataset with ``force`` — the driver does exactly
what the owner's ``POST /dataset/{id}/reprocess`` does on a CSV-backed v2
dataset without retained raw batches:

1. optionally pin the requested producers on the row
   (``settings.topic_methods``, normalised through ``PipelineSettings``, a
   conflicting ``topic_mode`` cleared);
2. flip the dataset to ``updating`` (the map keeps serving the promoted
   generation meanwhile);
3. ``schedule_analysis_rebuild`` — a ``project_refit`` of the layout as a
   new PROMOTED generation (``resolve_projection_method``: UMAP where
   umap-learn is installed unless the dataset pins PCA) plus one full
   build per selected topic producer — and a ``finalize_ingest`` job that
   depends on all of them and restores ``complete``;
4. wait for the dataset's jobs to drain (the job table is polled; ``inline``
   runs the queue in this process instead, like ``make migrate-v2
   inline=1``) before the next dataset starts.

``chunk_embedding`` / ``item_embedding`` are never touched — only
derived rows are written, and the previous topic sets are retired by the
producers themselves. Re-running is a no-op for datasets whose latest
sets and layout are stamped current (``force`` rebuilds anyway).

Dry run is the default: nothing is written until ``apply`` is set.

Live-source datasets (git / push / gdrive / folder) are skipped unless
``include_live``: their watcher keeps syncing on its own schedule, and a
batch landing mid-rebuild is placed into the new generation by the next
sync's transform (``place_missing``) rather than by the refit. With
``include_live`` they get the same rebuild from their stored vectors; no
sync is triggered (``/reprocess``'s live branch runs a manual sync, which
never rebuilds a stale layout or stale labels).
"""

import argparse
import dataclasses
import json
import logging
import time
from typing import Callable, List, Optional, Sequence

from .audit import (
    AnalysisAudit,
    DatasetRow,
    audit_dataset,
    format_table,
    list_datasets,
    parse_producers,
)

logger = logging.getLogger(__name__)

FINAL_JOB_STATES = ("done", "failed")


# How long the driver waits on ONE dataset before moving to the next. A
# bottom-up build is one chat call per item without a cached extraction, on
# a single worker: several thousand items take hours, and a driver that
# stops waiting early starts the next dataset behind the same worker.
DEFAULT_TIMEOUT_SECONDS = 4 * 3600.0


@dataclasses.dataclass
class RefreshOptions:
    ids: Optional[List[int]] = None
    public: bool = False
    all: bool = False
    producers: Optional[List[str]] = None
    apply: bool = False
    include_live: bool = False
    force: bool = False
    inline: bool = False
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    poll_seconds: float = 5.0
    umap: Optional[bool] = None

    def validate(self) -> None:
        if not (self.ids or self.public or self.all):
            raise ValueError("select datasets with ids, public or all")


@dataclasses.dataclass
class RefreshOutcome:
    dataset_id: int
    name: Optional[str]
    classification_before: str
    action: str  # skipped | planned | refreshed | failed | timeout
    reason: str
    jobs: List[int] = dataclasses.field(default_factory=list)
    seconds: float = 0.0
    classification_after: Optional[str] = None
    label: Optional[str] = None

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


# ─────────────────────────────────────────────────────────────────────
# Decision (pure)
# ─────────────────────────────────────────────────────────────────────


def decide(audit: AnalysisAudit, options: RefreshOptions) -> tuple:
    """``("refresh", why)`` or ``("skip", why)`` for one audited dataset."""
    if audit.engine != "v2":
        return "skip", "legacy engine dataset"
    if "busy" in audit.flags:
        why = [r for r in audit.reasons if "job(s)" in r or r.startswith("status is")]
        return "skip", "busy: " + ("; ".join(why) if why else "not complete or jobs active")
    if "blocked" in audit.flags:
        why = next((r for r in audit.reasons if "no API key" in r), "provider key missing")
        return "skip", "blocked: " + why
    if audit.live and not options.include_live:
        return "skip", f"live source (adapter {audit.adapter_type!r}); pass include_live=1 to refresh it"
    if audit.space is None or not audit.space.frozen:
        return "skip", "no frozen embedding space to rebuild from"
    if audit.item_count < 2:
        return "skip", f"{audit.item_count} item(s): nothing to lay out or cluster"
    if audit.needs_refresh:
        stale = [f for f in audit.flags if f in ("stale_layout", "stale_topics", "missing_producer")]
        return "refresh", ", ".join(stale)
    if (audit.status or "") == "error":
        # Sets and layout are current but the dataset is parked in error
        # (say, the finalize failed): the rebuild's finalize completes it.
        return "refresh", "status is 'error'"
    if options.force:
        return "refresh", "forced (analysis is current)"
    return "skip", "current"


# ─────────────────────────────────────────────────────────────────────
# Row writes (plain SQL; the legacy ORM connects at import)
# ─────────────────────────────────────────────────────────────────────


def pinned_settings(settings: Optional[dict], producers: Sequence[str]) -> dict:
    """The row's settings with ``topic_methods`` set to ``producers``
    (normalised through ``PipelineSettings``) and a conflicting single
    ``topic_mode`` cleared. Keys the schema does not know (``copied_from``,
    …) are kept as they are."""
    from shared.ai_client.settings_schema import PipelineSettings

    normalised = PipelineSettings(topic_methods=list(producers)).model_dump(exclude_none=True)
    out = dict(settings or {})
    out.update(normalised)
    out.pop("topic_mode", None)
    return out


def write_settings(session, dataset_id: int, settings: dict) -> None:
    from sqlalchemy import text

    session.execute(
        text("UPDATE dataset SET settings = CAST(:settings AS JSON) WHERE id = :id"),
        {"settings": json.dumps(settings), "id": dataset_id},
    )
    session.commit()


def set_status(session, dataset_id: int, status: str) -> None:
    from sqlalchemy import text

    session.execute(
        text("UPDATE dataset SET status = :status WHERE id = :id"),
        {"status": status, "id": dataset_id},
    )
    session.commit()


def read_status(session, dataset_id: int) -> Optional[str]:
    from sqlalchemy import text

    row = session.execute(
        text("SELECT status FROM dataset WHERE id = :id"), {"id": dataset_id}
    ).first()
    return row[0] if row else None


# ─────────────────────────────────────────────────────────────────────
# Enqueue + wait
# ─────────────────────────────────────────────────────────────────────


def enqueue_refresh(session, row: DatasetRow, space_id: int, settings: dict, label: str) -> List[int]:
    """The ``/reprocess`` no-raw-batches branch: status ``updating``, the
    analysis rebuild, and a ``finalize_ingest`` that waits on it. Returns
    every job id (finalize included)."""
    from shared.ingest.engine import schedule_analysis_rebuild
    from shared.jobs import enqueue

    set_status(session, row.id, "updating")
    analysis_jobs = schedule_analysis_rebuild(session, row.id, space_id, settings, [], label)
    finalize = enqueue(
        session,
        "finalize_ingest",
        dataset_id=row.id,
        payload={"dataset_id": row.id, "batch": label},
        key_inputs={"dataset_id": row.id, "batch": label},
        depends_on=analysis_jobs,
        force=True,
    )
    return [*analysis_jobs, finalize.id]


def job_states(session, job_ids: Sequence[int]) -> dict:
    from shared.database.v2.models import Job

    if not job_ids:
        return {}
    return {
        jid: state
        for jid, state in session.query(Job.id, Job.state).filter(Job.id.in_(list(job_ids)))
    }


def wait_for_jobs(
    session_factory: Callable,
    dataset_id: int,
    job_ids: Sequence[int],
    *,
    timeout_seconds: float,
    poll_seconds: float,
    inline: bool = False,
    log: Callable[[str], None] = logger.info,
) -> str:
    """Block until every job in ``job_ids`` is final (``refreshed``), one
    has failed (``failed``) or the timeout passes (``timeout``). ``inline``
    drains the queue in this process first (every queued job, this
    dataset's and others', like ``make migrate-v2 inline=1``)."""
    if inline:
        from shared.ingest import drain_queue_sync

        executed = drain_queue_sync(session_factory, worker="refresh-cli")
        log(f"dataset {dataset_id}: inline drain executed {executed} job(s)")
    deadline = time.monotonic() + max(0.0, timeout_seconds)
    last_report = None
    while True:
        with session_factory() as session:
            states = job_states(session, job_ids)
        counts = {}
        for state in states.values():
            counts[state] = counts.get(state, 0) + 1
        if "failed" in counts:
            return "failed"
        if all(s == "done" for s in states.values()) and len(states) == len(job_ids):
            return "refreshed"
        if time.monotonic() >= deadline:
            return "timeout"
        report = tuple(sorted(counts.items()))
        if report != last_report:
            log(f"dataset {dataset_id}: waiting on jobs {dict(counts)}")
            last_report = report
        if inline:
            # Nothing else will execute them in this process.
            return "timeout" if any(s in ("queued", "running") for s in states.values()) else "failed"
        time.sleep(max(0.2, poll_seconds))


# ─────────────────────────────────────────────────────────────────────
# Driver
# ─────────────────────────────────────────────────────────────────────


def select_rows(session, options: RefreshOptions) -> List[DatasetRow]:
    if options.ids:
        return list_datasets(session, ids=options.ids)
    return list_datasets(session, public_only=options.public and not options.all)


def refresh_one(
    session_factory: Callable,
    row: DatasetRow,
    options: RefreshOptions,
    log: Callable[[str], None] = logger.info,
) -> RefreshOutcome:
    """Audit, decide, and (when applying) rebuild one dataset end to end."""
    with session_factory() as session:
        audit = audit_dataset(session, row, producers=options.producers, umap=options.umap)
    action, reason = decide(audit, options)
    outcome = RefreshOutcome(
        dataset_id=row.id,
        name=row.name,
        classification_before=audit.classification,
        action="skipped" if action == "skip" else "planned",
        reason=reason,
    )
    if action == "skip":
        log(f"dataset {row.id} ({row.name!r}): skipped — {reason}")
        return outcome
    producers = list(options.producers or audit.selected_producers)
    calls = audit.estimated_chat_calls.get("total", 0)
    log(
        f"dataset {row.id} ({row.name!r}): {'refresh' if options.apply else 'would refresh'} — "
        f"{reason}; layout → {audit.projection_method}, producers {', '.join(producers)}, "
        f"~{calls} chat call(s)"
    )
    if not options.apply:
        return outcome

    started = time.monotonic()
    label = f"refresh-{int(time.time())}-{row.id}"
    outcome.label = label
    with session_factory() as session:
        settings = dict(row.settings or {})
        if options.producers:
            settings = pinned_settings(settings, options.producers)
            write_settings(session, row.id, settings)
            log(f"dataset {row.id}: settings.topic_methods = {settings.get('topic_methods')}")
        job_ids = enqueue_refresh(session, row, audit.space.id, settings, label)
    outcome.jobs = list(job_ids)
    log(f"dataset {row.id}: enqueued {len(job_ids)} job(s) {job_ids} ({label})")
    state = wait_for_jobs(
        session_factory,
        row.id,
        job_ids,
        timeout_seconds=options.timeout_seconds,
        poll_seconds=options.poll_seconds,
        inline=options.inline,
        log=log,
    )
    outcome.seconds = round(time.monotonic() - started, 1)
    outcome.action = state
    with session_factory() as session:
        fresh = list_datasets(session, ids=[row.id])
        after = audit_dataset(session, fresh[0], producers=options.producers, umap=options.umap) if fresh else None
        outcome.classification_after = after.classification if after else None
        status = read_status(session, row.id)
    if state == "refreshed":
        log(
            f"dataset {row.id}: refreshed in {outcome.seconds}s — now {outcome.classification_after} "
            f"(status {status!r})"
        )
    elif state == "failed":
        with session_factory() as session:
            from shared.jobs.status import root_failure

            failure = root_failure(session, row.id)
        outcome.reason = f"job failed: {failure.get('kind')}: {failure.get('error')}" if failure else "a job failed"
        log(f"dataset {row.id}: FAILED — {outcome.reason} (status {status!r}; /reprocess recovers it)")
    else:
        outcome.reason = (
            f"still building after {options.timeout_seconds:.0f}s: the driver stopped waiting, "
            "its jobs keep running (not a failure; re-audit later)"
        )
        log(f"dataset {row.id}: {outcome.reason}")
    return outcome


def run(
    session_factory: Callable,
    options: RefreshOptions,
    log: Callable[[str], None] = logger.info,
) -> List[RefreshOutcome]:
    options.validate()
    with session_factory() as session:
        rows = select_rows(session, options)
        audits = [audit_dataset(session, r, producers=options.producers, umap=options.umap) for r in rows]
    log(format_table(audits))
    log("")
    log("dry run — pass --apply to enqueue" if not options.apply else "applying")
    outcomes: List[RefreshOutcome] = []
    for row in rows:
        outcomes.append(refresh_one(session_factory, row, options, log=log))
    log("")
    log(summary_text(outcomes, options))
    return outcomes


def summary_text(outcomes: Sequence[RefreshOutcome], options: RefreshOptions) -> str:
    counts = {}
    for o in outcomes:
        counts[o.action] = counts.get(o.action, 0) + 1
    head = "summary (dry run)" if not options.apply else "summary"
    lines = [f"{head}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))]
    for o in outcomes:
        if o.action == "skipped" and o.reason == "current":
            continue
        tail = f" → {o.classification_after}" if o.classification_after else ""
        secs = f" in {o.seconds}s" if o.seconds else ""
        lines.append(f"  {o.dataset_id} {o.name!r}: {o.action}{secs} — {o.reason}{tail}")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="refresh_analysis",
        description=(
            "Rebuild stale v2 layouts and topic sets from the stored embeddings, one "
            "dataset at a time. Dry run unless --apply."
        ),
    )
    parser.add_argument("ids", nargs="*", type=int, help="dataset ids")
    parser.add_argument("--public", action="store_true", help="every public v2 dataset")
    parser.add_argument("--all", action="store_true", help="every v2 dataset")
    parser.add_argument(
        "--producers", type=parse_producers, default=None,
        help="pin these producers on each refreshed row (top_down,bottom_up)",
    )
    parser.add_argument("--apply", action="store_true", help="enqueue the rebuilds (default: dry run)")
    parser.add_argument("--dry-run", action="store_true", help="explicit dry run (the default)")
    parser.add_argument("--include-live", action="store_true", help="also refresh live-source datasets")
    parser.add_argument("--force", action="store_true", help="rebuild datasets whose analysis is current")
    parser.add_argument("--inline", action="store_true", help="run the queue in this process (no workers needed)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="seconds to wait per dataset before moving on (its jobs keep running)",
    )
    parser.add_argument("--poll", type=float, default=5.0, help="job-table poll interval in seconds")
    parser.add_argument("--json", action="store_true", help="print the outcomes as JSON at the end")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    if args.dry_run and args.apply:
        print("pick one of --apply and --dry-run")
        return 2
    options = RefreshOptions(
        ids=args.ids or None,
        public=args.public,
        all=args.all,
        producers=args.producers,
        apply=bool(args.apply),
        include_live=args.include_live,
        force=args.force,
        inline=args.inline,
        timeout_seconds=args.timeout,
        poll_seconds=args.poll,
    )
    try:
        options.validate()
    except ValueError as exc:
        print(f"error: {exc} (ids…, --public or --all)")
        return 2
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass
    import shared.analysis  # noqa: F401 — registers the producers' job steps
    import shared.ingest  # noqa: F401 — finalize_ingest and the item DAG
    from shared.database.database import get_database

    def _factory():
        return next(get_database())

    outcomes = run(_factory, options, log=print)
    if args.json:
        print(json.dumps([o.to_dict() for o in outcomes], indent=2, default=str))
    # A dataset the driver stopped waiting on is still building: only a
    # failed build is a non-zero exit.
    return 1 if any(o.action == "failed" for o in outcomes) else 0


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.exit(main(sys.argv[1:]))
