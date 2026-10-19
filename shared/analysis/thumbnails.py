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

The image work itself — HTTP download + validation, PIL resize, storage
upload, atlas packing — is the processing server's ``utils/thumbnail.py``,
reached through ``_backend()`` so this module stays import-safe (no PIL at
import time) and the step degrades to ``skipped`` where that module is not
on the path (the app server's inline drains, the unit-test harnesses).
Tests inject a fake backend through the same seam.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import and_
from sqlalchemy.orm import Session

from shared.database.v2.models import Chunk, ChunkSet, Item
from shared.events import append_event
from shared.jobs import step

logger = logging.getLogger(__name__)

WIRE_ID_OFFSET = 10**12  # serving_v2.V2_ID_OFFSET; app_server is not importable here
THUMBNAIL_PX = 512


def _backend() -> Optional[Any]:
    """The thumbnail toolkit: ``processing_server/utils/thumbnail.py`` when
    this process is the processing server (or one of its job workers), else
    None. Monkeypatched by tests."""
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
                return None
        return toolkit
    except Exception:
        return None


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


def _thumbnails_v2(session: Session, payload: dict) -> dict:
    dataset_id = payload["dataset_id"]
    slug = payload.get("dataset_slug")
    if not slug:
        return {"skipped": "no dataset slug in payload"}
    toolkit = _backend()
    if toolkit is None:
        return {"skipped": "thumbnail toolkit unavailable in this process"}

    wanted = _image_items(session, dataset_id)
    if not wanted:
        return {"skipped": "no image chunks", "thumbnails": 0}

    existing_keys = set(toolkit.get_thumbnails_in_storage(slug) or [])
    prefix = f"thumbnails/{slug}/"

    def _key(wire_id: int) -> str:
        return f"{prefix}{wire_id}.png"

    downloaded = 0
    failed = 0
    for item_id, url in wanted:
        wire_id = WIRE_ID_OFFSET + item_id
        if _key(wire_id) in existing_keys:
            continue
        try:
            img = toolkit.download_and_validate_image(url)
            if img is None:
                failed += 1
                continue
            img.thumbnail((THUMBNAIL_PX, THUMBNAIL_PX))
            key = toolkit.upload_thumbnail_to_storage(img, wire_id, slug, "image/url")
            if key:
                existing_keys.add(key)
                downloaded += 1
            else:
                failed += 1
        except Exception as exc:  # one bad image never fails the dataset
            failed += 1
            logger.warning(f"thumbnails_v2[{dataset_id}]: item {item_id} ({url}): {exc}")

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
