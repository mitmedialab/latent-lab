"""Backfill missing per-object thumbnails for a dataset.

Finds Objects whose primary chunk has ``image IS NULL`` (i.e. the primary
never got a thumbnail during the original processing run), tries to
regenerate from the on-disk source file, uploads to storage, and updates
the DB. Doesn't touch atlas files — re-run rebuild_atlas.py afterward to
fold the new thumbnails into atlases (and pick up the sibling aliases for
all the chunks that share each primary).

Diagnostics: every failure is categorised so we know *why* each missing
item missed (file not on disk vs. PDF render exception vs. upload error
vs. ...). A summary breakdown prints at the end.

Usage (inside the processing-server container):
    python backfill_missing_thumbnails.py <dataset_id_or_slug>

Or from the host:
    docker compose -f docker-compose.cloud.yaml exec processing-server \\
        python backfill_missing_thumbnails.py <dataset-slug>
"""
import os
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

from dotenv import load_dotenv
from sqlalchemy import or_, select

from shared.database import get_database, Dataset, Object
from shared.utils.logging import get_logger
from utils.thumbnail import (
    _local_thumbnail_roots,
    generate_individual_thumbnail_in_memory,
    update_database_with_thumbnail,
    upload_thumbnail_to_storage,
)

load_dotenv()
logger = get_logger()


SUPPORTED_TYPE_PREFIXES = ("image/", "application/pdf", "text/", "application/rtf")


def _resolve_dataset(token: str):
    """Look up by id, slug, or name. Returns Dataset or None."""
    with next(get_database()) as session:
        if token.isdigit():
            return session.get(Dataset, int(token))
        return (
            session.query(Dataset)
            .filter(or_(Dataset.slug == token, Dataset.name == token))
            .first()
        )


def _build_disk_index(folder_path: str) -> dict[str, str]:
    """Walk a folder tree and index files by basename.

    Works for gdrive live folders (files at {folder_path}/{drive_id}/{name})
    and regular local folders alike — os.walk recurses, basename strips to
    the filename, and the lookup is the same in both shapes.
    """
    index: dict[str, str] = {}
    if not folder_path or not os.path.isdir(folder_path):
        return index
    for root, _, filenames in os.walk(folder_path):
        for fn in filenames:
            if fn.startswith("."):
                continue
            # First write wins — for the very rare case of a name collision
            # across two subdirs, deterministic and harmless (we just pick
            # one source). This matches the existing pipeline's behaviour at
            # data.py:1266 which does the same first-match scan.
            index.setdefault(fn, os.path.join(root, fn))
    return index


def backfill_for_dataset(dataset: Dataset) -> Counter:
    logger.info(
        f"=== Backfilling missing thumbnails for dataset "
        f"{dataset.id} (slug={dataset.slug}) ==="
    )
    reasons: Counter = Counter()

    # 1. Pull every Object in the dataset, group by title, find titles whose
    # PRIMARY (lowest-id) chunk has image=None — those are the ones that
    # need backfilling. Sibling chunks of a successful primary are picked up
    # naturally via atlas-metadata aliases by rebuild_atlas.py and don't
    # need their own per-object thumbnail.
    with next(get_database()) as session:
        rows = session.execute(
            select(Object.id, Object.title, Object.group, Object.image)
            .where(Object.dataset_id == dataset.id)
            .order_by(Object.title, Object.id)
        ).all()

    by_title: dict[tuple[str, str], list[tuple[int, str | None]]] = defaultdict(list)
    for obj_id, title, group, image in rows:
        if not title:
            reasons["no_title"] += 1
            continue
        if not group or not any(
            group.startswith(p) for p in SUPPORTED_TYPE_PREFIXES
        ):
            reasons["unsupported_type"] += 1
            continue
        by_title[(title, group)].append((obj_id, image))

    work: list[tuple[str, str, int]] = []
    for (title, group), entries in by_title.items():
        # entries is sorted by id ascending (order_by Object.id in query)
        primary_id, primary_image = entries[0]
        if primary_image:
            reasons["already_thumbnailed"] += 1
            continue
        work.append((title, group, primary_id))

    if not work:
        logger.info("No missing thumbnails to backfill")
        return reasons

    logger.info(f"Found {len(work)} unique source files needing thumbnails")

    # 2. Build on-disk index once. The pipeline's _thumb_path expects a
    # file:// URI pointing at the local source; we use the same convention.
    disk_index = _build_disk_index(dataset.folder_path or "")
    logger.info(
        f"Indexed {len(disk_index)} files in {dataset.folder_path or '(none)'}"
    )
    # The renderer opens a file:// source only inside the dataset's roots.
    local_roots = _local_thumbnail_roots(dataset)

    # 3. Generate + upload in parallel. Each task returns a categorised
    # outcome so we get a useful summary at the end.
    def _backfill_one(args: tuple[str, str, int]):
        title, group, primary_id = args
        full_path = disk_index.get(title)
        if not full_path:
            return primary_id, "file_not_on_disk", None
        try:
            img = generate_individual_thumbnail_in_memory(
                file_path=f"file://{full_path}",
                object_id=primary_id,
                dataset_slug=dataset.slug,
                file_type=group,
                local_roots=local_roots,
            )
        except Exception as e:
            return primary_id, f"render_exception:{type(e).__name__}", None
        if img is None:
            # generate_individual_thumbnail_in_memory catches all exceptions
            # internally and logs them — grep processing-server logs for
            # "Error generating thumbnail for" to see the specific reason.
            return primary_id, "render_returned_none", None
        try:
            key = upload_thumbnail_to_storage(
                img, primary_id, dataset.slug, group
            )
        except Exception as e:
            return primary_id, f"upload_exception:{type(e).__name__}", None
        if not key:
            return primary_id, "upload_failed", None
        return primary_id, "ok", key

    workers = int(os.environ.get("BACKFILL_THUMBNAIL_WORKERS", "8"))
    successes: list[tuple[int, str]] = []
    completed = 0
    progress_every = max(1, len(work) // 20)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_backfill_one, w) for w in work]
        for fut in as_completed(futures):
            primary_id, reason, key = fut.result()
            completed += 1
            if completed % progress_every == 0 or completed == len(work):
                logger.info(f"  processed {completed}/{len(work)}")
            reasons[reason] += 1
            if reason == "ok" and key:
                successes.append((primary_id, key))

    # 4. Apply DB updates sequentially — they're fast and parallelism would
    # just cause connection pool contention.
    logger.info(f"Updating image column for {len(successes)} primaries")
    for primary_id, key in successes:
        try:
            update_database_with_thumbnail(primary_id, dataset.id, key)
        except Exception as e:
            logger.warning(f"  DB update failed for {primary_id}: {e}")
            reasons["db_update_failed"] += 1
            reasons["ok"] -= 1

    return reasons


def main():
    if len(sys.argv) < 2:
        print("Usage: python backfill_missing_thumbnails.py <dataset_id_or_slug> [...]")
        sys.exit(1)

    overall: Counter = Counter()
    for token in sys.argv[1:]:
        dataset = _resolve_dataset(token)
        if dataset is None:
            logger.error(f"No dataset found for '{token}'")
            overall["dataset_not_found"] += 1
            continue
        reasons = backfill_for_dataset(dataset)
        for k, v in reasons.items():
            overall[k] += v

    logger.info("=" * 60)
    logger.info("BACKFILL SUMMARY:")
    for reason, count in sorted(overall.items(), key=lambda x: -x[1]):
        logger.info(f"  {reason}: {count}")

    if overall.get("ok", 0) > 0:
        logger.info("")
        logger.info(
            f"Next: re-run rebuild_atlas.py to fold the {overall['ok']} "
            f"new thumbnails into atlases (sibling aliases will be regenerated)."
        )


if __name__ == "__main__":
    main()
