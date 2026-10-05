"""Re-process a git-sourced dataset under ADR-058 author chunking.

Targeted at the case where a dataset was originally ingested with
``code_chunking_method=none`` (the default) and the operator now wants
to switch it to ``"author"`` without recreating the dataset. The
script:

  1. Loads the dataset by id and validates it's a git-sourced
     live_folder.
  2. Ensures ``dataset.settings["code_chunking_method"] = "author"``
     and any per-dataset overrides the operator passed are merged in.
  3. Wipes the dataset's objects via the existing remove-objects path
     (the working tree is preserved; only DB rows are dropped).
  4. Sets ``dataset.status = "pending"`` so the processing server
     picks it up on its next poll and re-ingests with the new chunker.

What it doesn't do — and why:

  * It doesn't unshallow the working tree itself. ``GitSourceAdapter``
    handles that on the next sync when ``need_full_history`` is True
    (which it now is, because the settings flag is on).
  * It doesn't tear down the UMAP reducer. The reprocess path
    naturally rebuilds it once the new objects exist.

Usage:
    docker compose exec processing-server \\
        python backfill_git_chunks.py <dataset_id> [<dataset_id> ...]

Optional flags:
    --min-region-lines N      Override default 5
    --ignore-whitespace=BOOL  Override default True
"""

from __future__ import annotations

import argparse
import sys
from typing import List

from dotenv import load_dotenv

from shared.database import get_database
from shared.database.database import Dataset
from shared.utils.logging import get_logger

load_dotenv()
logger = get_logger()


def _parse_bool(val: str) -> bool:
    if isinstance(val, bool):
        return val
    s = (val or "").strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise argparse.ArgumentTypeError(f"expected boolean, got {val!r}")


def _clear_metadata_table_rows(dataset_id: int) -> None:
    """Delete rows from the per-dataset metadata table without
    dropping the table itself.

    The metadata table FKs to ``object.id``, so its rows must be gone
    before ``remove_all_objects_from_database`` runs. ``DROP TABLE``
    would also satisfy that constraint, but the re-ingest pipeline's
    ``add_chunk_objects_to_database`` path doesn't reliably recreate
    a dropped table — the next bulk INSERT fails with
    ``relation "metadata-table-<id>" does not exist``. Clearing rows
    while preserving the schema sidesteps that recovery gap.
    """
    from sqlalchemy import inspect, text

    from shared.database import get_database

    table_name = f"metadata-table-{dataset_id}"
    with next(get_database()) as session:
        if table_name in inspect(session.bind).get_table_names():
            session.execute(text(f'DELETE FROM "{table_name}"'))
            session.commit()


def _wipe_dataset_objects(dataset_id: int) -> None:
    """Drop everything tied to a dataset *except* the dataset row itself.

    Mirrors ``remove_entire_dataset_from_database`` but omits two
    things: ``remove_dataset_from_database`` (so the dataset shell —
    settings, source_url, working tree path — is preserved) and the
    metadata-table DROP (so its schema survives for the re-ingest;
    see ``_clear_metadata_table_rows``).
    """
    from utils.database import (
        remove_all_cluster_labels_from_database,
        remove_all_csv_data_for_dataset,
        remove_all_objects_from_database,
        remove_all_reduced_objects_from_database,
        remove_all_reduced_topics_from_database,
        remove_all_reducer_associations_from_database,
        remove_all_reducers_from_database,
        remove_all_topic_associations_from_database,
        remove_all_topics_from_database,
    )

    _clear_metadata_table_rows(dataset_id)
    reducer_ids = remove_all_reducer_associations_from_database(dataset_id)
    remove_all_reduced_objects_from_database(dataset_id, reducer_ids)
    remove_all_reduced_topics_from_database(reducer_ids)
    remove_all_reducers_from_database(reducer_ids)
    remove_all_topic_associations_from_database(dataset_id)
    remove_all_csv_data_for_dataset(dataset_id)
    remove_all_objects_from_database(dataset_id)
    remove_all_topics_from_database(dataset_id)
    remove_all_cluster_labels_from_database(dataset_id)


def backfill_one(
    dataset_id: int,
    *,
    min_region_lines: int | None = None,
    ignore_whitespace: bool | None = None,
) -> bool:
    """Re-queue one dataset under author chunking. Returns True on success."""
    with next(get_database()) as session:
        ds = session.query(Dataset).filter_by(id=dataset_id).first()
        if not ds:
            logger.error(f"Dataset {dataset_id} not found")
            return False
        if ds.data_type != "live_folder" or ds.source_type != "git":
            logger.error(
                f"Dataset {dataset_id} is not a git-sourced live_folder "
                f"(data_type={ds.data_type!r}, source_type={ds.source_type!r}); "
                f"refusing to backfill."
            )
            return False
        if ds.status == "processing":
            logger.error(
                f"Dataset {dataset_id} is currently processing; rerun "
                f"after it finishes."
            )
            return False

        settings = dict(ds.settings or {})
        settings["code_chunking_method"] = "author"
        if min_region_lines is not None:
            settings["code_chunking_min_region_lines"] = int(min_region_lines)
        if ignore_whitespace is not None:
            settings["code_chunking_ignore_whitespace"] = bool(ignore_whitespace)
        ds.settings = settings
        # Reset sync state so the watcher treats this as initial.
        ds.last_synced_sha = None
        ds.last_synced_at = None
        ds.status = "pending"
        session.commit()

    # Drop derived data outside the dataset-update transaction. Each
    # helper opens its own session.
    try:
        _wipe_dataset_objects(dataset_id)
    except Exception as e:
        logger.error(
            f"Failed to drop existing objects for dataset {dataset_id}: {e}",
            exc_info=True,
        )
        return False

    logger.info(
        f"Dataset {dataset_id}: settings updated, derived data dropped, "
        f"status=pending. Re-ingest will start on the next "
        f"processing-server tick."
    )
    return True


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Re-queue git-sourced datasets under author chunking."
    )
    parser.add_argument("dataset_ids", nargs="+", type=int)
    parser.add_argument(
        "--min-region-lines",
        type=int,
        default=None,
        help="Override the default min_region_lines (5).",
    )
    parser.add_argument(
        "--ignore-whitespace",
        type=_parse_bool,
        default=None,
        help="Pass -w to git blame (default: True).",
    )
    args = parser.parse_args(argv)

    successes = 0
    failures: List[int] = []
    for ds_id in args.dataset_ids:
        ok = backfill_one(
            ds_id,
            min_region_lines=args.min_region_lines,
            ignore_whitespace=args.ignore_whitespace,
        )
        if ok:
            successes += 1
        else:
            failures.append(ds_id)

    print("\n" + "=" * 60)
    print("Backfill summary")
    print("=" * 60)
    print(f"Re-queued: {successes}")
    if failures:
        print(f"Failed:    {len(failures)}  ({', '.join(map(str, failures))})")
    print("=" * 60)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
