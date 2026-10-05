"""CLI: migrate legacy datasets to the v2 engine (Phase 4, spec §9).

    docker-compose exec processing-server python migrate_v2.py <id> [<id> …]
    docker-compose exec processing-server python migrate_v2.py --inline <id>

Default mode enqueues a ``migrate_dataset`` job per dataset — the worker
pool executes it (LATENTLAB_JOB_WORKERS must be ≥ 1). ``--inline`` runs
the whole DAG in this process instead (no workers needed; useful on
Electron or for a supervised first migration).

Embeddings migrate verbatim (the provider is never called); analysis is
regenerated; the cutover (settings.engine="v2") happens atomically at the
end. Rollback = unset the engine flag on the dataset row.
"""

import sys

from dotenv import load_dotenv

load_dotenv()

from shared.database.database import get_database  # noqa: E402
from shared.utils.logging import get_logger  # noqa: E402

logger = get_logger()


def main(argv: list) -> int:
    inline = "--inline" in argv
    ids = [a for a in argv if not a.startswith("--")]
    if not ids:
        logger.error("Usage: python migrate_v2.py [--inline] <dataset_id> …")
        return 1

    # Step handlers register on import.
    import shared.analysis  # noqa: F401
    import shared.ingest  # noqa: F401
    import shared.migration_v2  # noqa: F401
    from shared.migration_v2 import enqueue_migration

    for raw in ids:
        dataset_id = int(raw)
        with next(get_database()) as session:
            job = enqueue_migration(session, dataset_id)
            logger.info(
                f"dataset {dataset_id}: migration job {job.id} ({job.state})"
            )

    if inline:
        from shared.ingest import drain_queue_sync

        def _factory():
            return next(get_database())

        executed = drain_queue_sync(_factory, worker="migrate-cli")
        logger.info(f"inline drain executed {executed} job(s)")
    else:
        logger.info(
            "jobs enqueued; the worker pool will execute them "
            "(LATENTLAB_JOB_WORKERS must be ≥ 1)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
