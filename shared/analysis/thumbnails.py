"""Thumbnails and texture atlases for v2-engine datasets (ADR-078, phase E).

The legacy pipeline's step 9 downloads each row's image, stores a per-object
PNG under ``thumbnails/{slug}/{object_id}.png`` and packs the tiles into
``atlas_N.png`` files plus a metadata document keyed by filename; the map's
thumbnail layers look a point up as ``f"{id}.png"`` and the selection panel
loads ``/dataset/{slug}/thumbnail/{id}.png``. A v2 dataset never ran that
step, so "Show thumbnails" drew nothing for it.

``thumbnails_v2`` does the same work for v2 items — the image chunks their
media parts became (the CSV image column, a push item's image) — keyed by
WIRE id, so the files the client asks for exist under the ids it holds. It
is incremental: thumbnails already in storage are kept, only new items are
downloaded, and the atlases are rebuilt from every stored thumbnail. It is
enqueued after each batch's item DAG and is a no-op (``skipped``) for a
dataset with no image chunks, so text-only datasets pay one cheap job.

Images are fetched by a thread pool (``THUMBNAIL_WORKERS``, default 10 —
the legacy CSV path's knob): one unreachable host used to cost the serial
loop its 10 s timeout per row. The job runs AFTER the dataset is marked
complete (it is not a finalize dependency), which is why ``GET
/dataset/{slug}/atlas`` reports ``pending`` while it is queued or running
and the map keeps polling. Its outcome is one INFO line per run; a skip
says why, and a process without the toolkit warns once with the import
error instead of skipping silently.

The image work itself — HTTP download + validation, PIL resize, storage
upload, atlas packing — is the processing server's ``utils/thumbnail.py``,
reached through ``_backend()`` so this module stays import-safe (no PIL at
import time) and the step degrades to ``skipped`` where that module is not
on the path (the app server's inline drains, the unit-test harnesses).
Tests inject a fake backend through the same seam.
"""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import and_
from sqlalchemy.orm import Session

from shared.database.v2.models import Chunk, ChunkSet, Item
from shared.events import append_event
from shared.jobs import step

logger = logging.getLogger(__name__)

WIRE_ID_OFFSET = 10**12  # serving_v2.V2_ID_OFFSET; app_server is not importable here
THUMBNAIL_PX = 512
# Concurrent downloads per job. Same variable and default as the legacy
# toolkit's CSV image path (processing_server/utils/thumbnail.py).
THUMBNAIL_WORKERS_ENV = "THUMBNAIL_WORKERS"
DEFAULT_THUMBNAIL_WORKERS = 10

# Why the toolkit could not be imported (for the one-time warning), and
# whether that warning was already logged in this process.
_backend_error: Optional[str] = None
_warned_no_backend = False


def _backend() -> Optional[Any]:
    """The thumbnail toolkit: ``processing_server/utils/thumbnail.py`` when
    this process is the processing server (or one of its job workers), else
    None. Monkeypatched by tests."""
    global _backend_error
    try:
        import utils.thumbnail as toolkit  # processing_server/utils

        for name in (
            "download_and_validate_image",
            "upload_thumbnail_to_storage",
            "generate_texture_atlas_from_images",
            "get_thumbnails_in_storage",
            "load_image_from_storage",
        ):
            if not hasattr(toolkit, name):
                _backend_error = f"utils.thumbnail has no {name}()"
                return None
        _backend_error = None
        return toolkit
    except Exception as exc:  # noqa: BLE001 — any import problem means "not here"
        _backend_error = f"{type(exc).__name__}: {exc}"
        return None


def thumbnail_workers(n_items: int) -> int:
    """How many images to fetch at once: ``THUMBNAIL_WORKERS`` (default 10),
    never more than there are items and never fewer than one."""
    raw = os.environ.get(THUMBNAIL_WORKERS_ENV, "")
    try:
        configured = int(raw) if raw.strip() else DEFAULT_THUMBNAIL_WORKERS
    except ValueError:
        configured = DEFAULT_THUMBNAIL_WORKERS
    return max(1, min(configured, max(int(n_items), 1)))


def _warn_no_backend_once(dataset_id: int) -> None:
    global _warned_no_backend
    if _warned_no_backend:
        return
    _warned_no_backend = True
    logger.warning(
        f"thumbnails_v2[{dataset_id}]: the thumbnail toolkit "
        f"(processing_server/utils/thumbnail.py) is not importable in this "
        f"process ({_backend_error or 'unknown reason'}); v2 datasets get no "
        f"tiles from here. Run the job workers inside the processing server."
    )


def _image_items(session: Session, dataset_id: int) -> List[tuple]:
    """``[(item_id, media_ref)]`` for active items whose CURRENT chunk set
    has an image chunk with an http(s) reference (one per item)."""
    rows = (
        session.query(Item.id, Chunk.media_ref)
        .join(ChunkSet, and_(ChunkSet.item_id == Item.id, ChunkSet.item_version == Item.version))
        .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
        .filter(
            Item.dataset_id == dataset_id,
            Item.lifecycle == "active",
            Chunk.modality == "image",
            Chunk.media_ref.isnot(None),
        )
        .order_by(Item.id, Chunk.ordinal)
        .all()
    )
    seen: Dict[int, str] = {}
    for item_id, ref in rows:
        if item_id in seen or not ref:
            continue
        if str(ref).lower().startswith(("http://", "https://")):
            seen[item_id] = ref
    return list(seen.items())


# Metadata column names that usually carry an image URL, checked when a
# dataset has no image chunk at all (lower-cased, exact).
IMAGE_COLUMN_NAMES = ("image", "image_url", "imageurl", "img", "thumbnail", "thumbnail_url", "photo", "picture")


def _unmapped_image_column(session: Session, dataset_id: int) -> Optional[str]:
    """The name of a metadata column of this dataset that looks like an image
    column (``IMAGE_COLUMN_NAMES``) and holds an http(s) URL on some active
    item, or None. A probe: any database error reads as "no hint"."""
    from shared.database.v2.models import MetadataField

    try:
        names = [
            name
            for (name,) in session.query(MetadataField.name)
            .filter(MetadataField.dataset_id == dataset_id)
            .all()
            if str(name).lower() in IMAGE_COLUMN_NAMES
        ]
        if not names:
            return None
        sample = (
            session.query(Item.item_metadata)
            .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active")
            .limit(50)
            .all()
        )
        for name in names:
            for (meta,) in sample:
                value = (meta or {}).get(name)
                if isinstance(value, str) and value.lower().startswith(("http://", "https://")):
                    return name
    except Exception as exc:  # noqa: BLE001 — a hint, never a failure
        logger.debug(f"thumbnails_v2[{dataset_id}]: image-column probe failed: {exc}")
        try:
            session.rollback()
        except Exception:
            pass
    return None


@step("thumbnails_v2")
def thumbnails_v2(session: Session, payload: dict) -> dict:
    """Never raises: a thumbnail problem is reported in the job result, not
    turned into a failed job (which would flip the dataset to 'error')."""
    try:
        return _thumbnails_v2(session, payload)
    except Exception as exc:
        logger.warning(f"thumbnails_v2[{payload.get('dataset_id')}]: {exc}")
        try:
            session.rollback()
        except Exception:
            pass
        return {"error": str(exc)[:400], "thumbnails": 0}


def _fetch_tile(
    toolkit: Any, slug: str, item_id: int, wire_id: int, url: str
) -> Tuple[int, Optional[str], Optional[str]]:
    """Download, shrink and store one tile. ``(wire_id, storage key or None,
    error text or None)`` — runs on a pool thread, so it touches the toolkit
    only (never the session)."""
    try:
        img = toolkit.download_and_validate_image(url)
        if img is None:
            return wire_id, None, None
        img.thumbnail((THUMBNAIL_PX, THUMBNAIL_PX))
        key = toolkit.upload_thumbnail_to_storage(img, wire_id, slug, "image/url")
        return wire_id, (key or None), None
    except Exception as exc:  # one bad image never fails the dataset
        return wire_id, None, f"item {item_id} ({url}): {exc}"


def _thumbnails_v2(session: Session, payload: dict) -> dict:
    dataset_id = payload["dataset_id"]
    slug = payload.get("dataset_slug")
    if not slug:
        logger.info(f"thumbnails_v2[{dataset_id}]: skipped — no dataset slug in payload")
        return {"skipped": "no dataset slug in payload"}
    toolkit = _backend()
    if toolkit is None:
        _warn_no_backend_once(dataset_id)
        return {"skipped": "thumbnail toolkit unavailable in this process"}

    wanted = _image_items(session, dataset_id)
    if not wanted:
        hint = _unmapped_image_column(session, dataset_id)
        if hint:
            # The rows DO carry image URLs — in a metadata column the upload
            # never mapped as the image field (a field map in the
            # /infer_columns vocabulary used to do that). Say so: an empty
            # atlas otherwise reads as a thumbnail bug.
            logger.warning(
                f"thumbnails_v2[{dataset_id}] ({slug}): skipped — no image chunks, "
                f"but metadata column {hint!r} holds http(s) URLs; the upload's "
                f"field map never mapped it to `image`. Re-upload with "
                f"field_map['image'] = {hint!r} to get tiles."
            )
            return {"skipped": "no image chunks", "thumbnails": 0, "unmapped_image_column": hint}
        logger.info(f"thumbnails_v2[{dataset_id}] ({slug}): skipped — no image chunks")
        return {"skipped": "no image chunks", "thumbnails": 0}

    existing_keys = set(toolkit.get_thumbnails_in_storage(slug) or [])
    prefix = f"thumbnails/{slug}/"

    def _key(wire_id: int) -> str:
        return f"{prefix}{wire_id}.png"

    todo = [
        (item_id, WIRE_ID_OFFSET + item_id, url)
        for item_id, url in wanted
        if _key(WIRE_ID_OFFSET + item_id) not in existing_keys
    ]

    downloaded = 0
    failed = 0
    if todo:
        workers = thumbnail_workers(len(todo))
        logger.info(
            f"thumbnails_v2[{dataset_id}] ({slug}): fetching {len(todo)} image(s) "
            f"with {workers} worker(s); {len(wanted) - len(todo)} tile(s) already stored"
        )
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="thumbnails_v2") as pool:
            for wire_id, key, error in pool.map(
                lambda entry: _fetch_tile(toolkit, slug, *entry), todo
            ):
                if key:
                    existing_keys.add(key)
                    downloaded += 1
                else:
                    failed += 1
                    if error:
                        logger.warning(f"thumbnails_v2[{dataset_id}]: {error}")

    # Rebuild the atlases from every stored thumbnail of this dataset's
    # active items (retracted items' tiles are left out of the pack).
    active_wire = {WIRE_ID_OFFSET + item_id for item_id, _ in wanted}
    tiles = []
    for key in sorted(existing_keys):
        name = key.rsplit("/", 1)[-1]
        try:
            wire_id = int(name[:-4])
        except ValueError:
            continue
        if wire_id not in active_wire:
            continue
        try:
            img = toolkit.load_image_from_storage(key)
        except Exception as exc:
            logger.warning(f"thumbnails_v2[{dataset_id}]: could not load {key}: {exc}")
            img = None
        if img is not None:
            tiles.append((img, name))
    atlases: list = []
    metadata_key = None
    if tiles:
        atlases, metadata_key = toolkit.generate_texture_atlas_from_images(slug, tiles)

    logger.info(
        f"thumbnails_v2[{dataset_id}] ({slug}): {len(tiles)} tiles "
        f"({downloaded} downloaded now, {failed} failed), {len(atlases or [])} atlas(es)"
    )
    append_event(
        session,
        dataset_id,
        "thumbnails_updated",
        {"thumbnails": len(tiles), "downloaded": downloaded, "failed": failed, "atlases": len(atlases or [])},
    )
    return {
        "thumbnails": len(tiles),
        "downloaded": downloaded,
        "failed": failed,
        "atlases": len(atlases or []),
        "metadata_key": metadata_key,
    }
