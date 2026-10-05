"""Rebuild texture atlases for an existing dataset without re-running the pipeline.

Use when the atlas defaults in utils/thumbnail.py change (per-tile size or
max atlas dimension) and you want to regenerate just the atlas files from
already-uploaded per-object thumbnails. The full-resolution per-object
thumbnails are NOT regenerated — only the atlases that the visualization
client downloads are rewritten at the new size.

Usage (inside the processing-server container):
    python rebuild_atlas.py <dataset_id_or_slug> [<dataset_id_or_slug> ...]

Or from the host:
    docker compose -f docker-compose.cloud.yaml exec processing-server \\
        python rebuild_atlas.py 645
"""
import json
import os
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import or_, select

from shared.database import get_database, Dataset, Object
from shared.storage.operations import get_file, upload_file
from shared.utils.logging import get_logger
from utils.thumbnail import (
    delete_atlas_metadata_from_storage,
    delete_atlases_from_storage,
    generate_texture_atlas_from_images,
    get_thumbnails_in_storage,
    load_image_from_storage,
)

load_dotenv()
logger = get_logger()


def _resolve_dataset(token: str):
    """Look up a dataset by numeric id, slug, or name. Returns (id, slug) or None."""
    with next(get_database()) as session:
        if token.isdigit():
            d = session.get(Dataset, int(token))
        else:
            d = (
                session.query(Dataset)
                .filter(or_(Dataset.slug == token, Dataset.name == token))
                .first()
            )
        if not d:
            return None
        return d.id, d.slug


def _add_sibling_aliases(dataset_id: int, slug: str, metadata_key: str) -> int:
    """Restore the same-title sibling aliases the full pipeline adds.

    A PDF gets chunked into multiple Objects sharing the same title; only
    the lowest-id (primary) chunk has its own tile in the atlas, the rest
    are aliased to it so the visualization shows the same first-page
    thumbnail on every chunk of the same document. The pipeline does this
    in thumbnail.py:820 after generate_texture_atlas_from_images returns;
    rebuild_atlas calls that function directly and so needs to replicate
    the alias step or sibling chunks render as bare dots.
    """
    with next(get_database()) as session:
        rows = session.execute(
            select(Object.id, Object.title)
            .where(Object.dataset_id == dataset_id)
            .order_by(Object.title, Object.id)
        ).all()

    by_title: dict[str, list[int]] = defaultdict(list)
    for obj_id, title in rows:
        if title:
            by_title[title].append(obj_id)

    aliases: list[tuple[str, str]] = []
    for ids in by_title.values():
        if len(ids) < 2:
            continue
        primary_key = f"{ids[0]}.png"
        for sib_id in ids[1:]:
            aliases.append((f"{sib_id}.png", primary_key))

    if not aliases:
        logger.info("No sibling groups found — nothing to alias")
        return 0

    raw = get_file(metadata_key)
    if not raw:
        logger.error(f"Could not read atlas metadata at {metadata_key}")
        return 0
    meta = json.loads(raw)

    added = 0
    for atlas_entries in meta.values():
        if not isinstance(atlas_entries, dict):
            continue
        for sibling_key, primary_key in aliases:
            if primary_key in atlas_entries and sibling_key not in atlas_entries:
                atlas_entries[sibling_key] = atlas_entries[primary_key]
                added += 1

    upload_file(
        file_content=json.dumps(meta, indent=4),
        destination_file_name=metadata_key,
        content_type="application/json",
        metadata={"dataset_slug": slug},
    )
    logger.info(f"Added {added} sibling aliases to atlas metadata")
    return added


def rebuild_atlas_for(dataset_id: int, slug: str) -> bool:
    logger.info(f"=== Rebuilding atlas for {slug} ===")

    thumbnail_keys = get_thumbnails_in_storage(slug)
    if not thumbnail_keys:
        logger.warning(
            f"No per-object thumbnails found for {slug}; nothing to rebuild. "
            f"Run the full pipeline if thumbnails were never generated."
        )
        return False

    # Parallelize the per-thumbnail GCS download. shared.storage.connector
    # creates a fresh client per call, so sequential loads stall on auth +
    # connect overhead — for ~5k thumbs that's 15–20 min. With 16 workers
    # the network/auth overhead overlaps and the whole batch loads in
    # roughly the time of one. Override the worker count via
    # REBUILD_ATLAS_WORKERS if needed.
    workers = int(os.environ.get("REBUILD_ATLAS_WORKERS", "16"))
    logger.info(
        f"Loading {len(thumbnail_keys)} stored thumbnails "
        f"with {workers} parallel workers..."
    )

    def _load_one(key: str):
        try:
            return key, load_image_from_storage(key), None
        except Exception as e:
            return key, None, str(e)

    atlas_input = []
    completed = 0
    progress_every = max(1, len(thumbnail_keys) // 20)  # ~20 progress lines
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_load_one, k) for k in thumbnail_keys]
        for fut in as_completed(futures):
            key, img, err = fut.result()
            completed += 1
            if completed % progress_every == 0 or completed == len(thumbnail_keys):
                logger.info(
                    f"  loaded {completed}/{len(thumbnail_keys)}"
                )
            if img is None:
                logger.warning(f"  skipping {key}: {err or 'no image'}")
                continue
            # Atlas metadata is keyed by the basename — must match what the
            # visualization client looks up at render time.
            atlas_input.append((img, Path(key).name))

    if not atlas_input:
        logger.error(f"No loadable thumbnails for {slug}")
        return False

    logger.info(f"Clearing old atlases + metadata for {slug}...")
    delete_atlases_from_storage(slug)
    delete_atlas_metadata_from_storage(slug)

    logger.info(
        f"Generating new atlas(es) from {len(atlas_input)} thumbnails..."
    )
    atlases, metadata_key = generate_texture_atlas_from_images(slug, atlas_input)
    logger.info(
        f"Wrote {len(atlases)} atlas(es) for {slug}; metadata key: {metadata_key}"
    )

    if metadata_key:
        _add_sibling_aliases(dataset_id, slug, metadata_key)
    return True


def main():
    if len(sys.argv) < 2:
        print("Usage: python rebuild_atlas.py <dataset_id_or_slug> [...]")
        sys.exit(1)

    failures: list[str] = []
    for token in sys.argv[1:]:
        resolved = _resolve_dataset(token)
        if resolved is None:
            logger.error(f"No dataset found for '{token}'")
            failures.append(token)
            continue
        dataset_id, slug = resolved
        try:
            if not rebuild_atlas_for(dataset_id, slug):
                failures.append(token)
        except Exception as e:
            logger.error(
                f"Failed to rebuild '{token}' (id={dataset_id}, slug={slug}): {e}",
                exc_info=True,
            )
            failures.append(token)

    if failures:
        logger.error(f"Failed: {failures}")
        sys.exit(1)
    logger.info("All atlases rebuilt successfully.")


if __name__ == "__main__":
    main()
