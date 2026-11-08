"""Raw-batch retention + true re-ingest (Phase 4).

The v2 CSV door keeps the translated deliveries (not the raw CSV text —
the canonical, field-mapped form the engine actually consumes) in object
storage, so ``/reprocess`` can re-run the REAL ingest instead of only
refitting the layout: the ``reingest`` job replays every retained batch
through ``upsert_batch`` (snapshot mode) and force-heals any active item
whose derived rows (chunks / embeddings) have gone missing — the
recovery the invariant demands ("a content key certifies work only while
its outputs exist") when outputs were lost outside the engine's own
paths.

Retention is best-effort: a storage failure at upload time downgrades
reprocess to the refit-only path, never fails the upload.
"""

import datetime
import json
import logging
from typing import List, Optional

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from shared.database.v2.models import Source
from shared.jobs import step

from .engine import (
    ContentPart,
    ItemDelivery,
    heal_missing_embeddings,
    schedule_batch_followups,
    upsert_batch,
)

logger = logging.getLogger(__name__)


def _delivery_to_payload(d: ItemDelivery) -> dict:
    return {
        "native_id": d.native_id,
        "parts": [p.to_payload() for p in (d.resolved_parts() or [])],
        "title": d.title,
        "link": d.link,
        "event_date": d.event_date.isoformat() if d.event_date else None,
        "metadata": d.metadata,
        "vector": d.vector,
    }


def _payload_to_delivery(p: dict) -> ItemDelivery:
    event_date = None
    if p.get("event_date"):
        try:
            event_date = datetime.datetime.fromisoformat(p["event_date"])
        except ValueError:
            pass
    return ItemDelivery(
        native_id=p["native_id"],
        parts=[
            ContentPart(
                field=part.get("field") or "text",
                text=part.get("text"),
                media_ref=part.get("media_ref"),
                modality=part.get("modality") or "text",
            )
            for part in (p.get("parts") or [])
        ],
        title=p.get("title"),
        link=p.get("link"),
        event_date=event_date,
        metadata=p.get("metadata"),
        vector=p.get("vector"),
    )


def raw_batch_key(dataset_id: int, ordinal: int) -> str:
    return f"v2/raw/{dataset_id}/batch-{ordinal:04d}.json"


def persist_raw_batch(
    session: Session,
    source: Source,
    deliveries: List[ItemDelivery],
    replace: bool = False,
) -> Optional[str]:
    """Store one batch's deliveries in object storage and record the key on
    the source row. Best-effort: returns the key, or None on failure.

    ``replace=True`` is for SNAPSHOT sources (each batch is the source's
    complete state — the generate door): the new batch supersedes the
    retained list instead of appending, so live refreshes don't grow
    storage without bound and reingest's union-replay can't resurrect
    items a later snapshot retracted. Superseded blobs are deleted
    best-effort AFTER the new key is committed.
    """
    from shared.storage.operations import upload_file

    config = dict(source.config or {})
    existing = list(config.get("raw_batches") or [])
    key = raw_batch_key(source.dataset_id, len(existing) + 1)
    body = json.dumps(
        [_delivery_to_payload(d) for d in deliveries], separators=(",", ":")
    )
    try:
        if not upload_file(body, key, "application/json"):
            logger.warning(
                f"raw-batch retention failed for dataset {source.dataset_id} "
                f"({key}); /reprocess will fall back to refit-only"
            )
            return None
    except Exception as e:
        logger.warning(
            f"raw-batch retention failed for dataset {source.dataset_id} "
            f"({key}): {e}; /reprocess will fall back to refit-only"
        )
        return None
    config["raw_batches"] = [key] if replace else existing + [key]
    source.config = config
    flag_modified(source, "config")
    session.commit()
    if replace and existing:
        # Old snapshots are unreferenced now; reclaim best-effort (a
        # leaked blob is preferable to a lost current one).
        try:
            from shared.storage.operations import delete_file

            for old_key in existing:
                if old_key != key:
                    delete_file(old_key)
        except Exception as e:  # pragma: no cover
            logger.warning(
                f"dataset {source.dataset_id}: could not prune superseded "
                f"raw batches: {e}"
            )
    logger.info(
        f"dataset {source.dataset_id}: retained raw batch {key} "
        f"({len(deliveries)} deliveries{', replace' if replace else ''})"
    )
    return key


def load_raw_deliveries(source: Source) -> List[ItemDelivery]:
    """Replay every retained batch, later batches overriding earlier ones
    by native id (upsert semantics of the original uploads)."""
    from shared.storage.operations import get_file

    by_native: dict = {}
    for key in (source.config or {}).get("raw_batches") or []:
        blob = get_file(key)
        if blob is None:
            raise RuntimeError(
                f"retained raw batch missing from storage: {key}"
            )
        for payload in json.loads(blob.decode("utf-8")):
            by_native[payload["native_id"]] = payload
    return [_payload_to_delivery(p) for p in by_native.values()]


@step("reingest")
def reingest(session: Session, payload: dict) -> dict:
    """Replay the retained raw batches through the real ingest path.

    Content hashes make unchanged items no-ops, so the interesting work is
    exactly what drifted: rows edited out of later batches retract
    (snapshot mode), and any active item whose derived rows were lost gets
    its DAG force-re-enqueued (the content parts come from the retained
    delivery — nothing else still has them)."""
    dataset_id = payload["dataset_id"]
    source = (
        session.query(Source)
        .filter(Source.dataset_id == dataset_id)
        .order_by(Source.id)
        .first()
    )
    if source is None:
        raise RuntimeError(f"no v2 source for dataset {dataset_id}")
    if not (source.config or {}).get("raw_batches"):
        return {"skipped": "no retained raw batches"}

    from shared.ingest.spaces import ensure_primary_space

    deliveries = load_raw_deliveries(source)
    # The stored dataset settings decide the pair, and a space that has
    # embedded nothing yet follows them (the recovery path after a bad
    # pair was fixed via PATCH /dataset/{id}/settings) — the same rule
    # every re-run applies, not just Generate's.
    space = ensure_primary_space(
        session,
        dataset_id,
        payload.get("dataset_settings") or {},
        heal_unfrozen=True,
    )
    result = upsert_batch(
        session, source, deliveries, space.id, snapshot=True
    )

    # Heal: active items whose item-level embedding vanished (derived rows
    # lost outside the engine) or never landed (a failed embed step). Their
    # content keys are 'done'/'failed', so only a force re-enqueue can
    # recompute — and only we still hold the parts.
    healed = heal_missing_embeddings(
        session, dataset_id, space.id, deliveries, result
    )

    followups = schedule_batch_followups(
        session,
        dataset_id,
        space.id,
        result,
        batch_label=f"reingest-{len((source.config or {}).get('raw_batches') or [])}",
        dataset_status=payload.get("dataset_status"),
        dataset_settings=payload.get("dataset_settings"),
        rebuild_analysis=bool(payload.get("rebuild_analysis")),
    )
    return {
        "created": len(result.created),
        "modified": len(result.modified),
        "retracted": len(result.retracted),
        "unchanged": len(result.unchanged),
        "healed": healed,
        "followups": followups,
    }
