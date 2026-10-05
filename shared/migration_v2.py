"""Legacy → v2 migration (Phase 4, spec §9, decisions D1/D4).

Per-dataset, one-shot, resumable — a DAG like everything else:

- ``migrate_dataset``: legacy ``object`` rows → v2 items on the
  provided-vector "whole"-chunk lane. Embeddings migrate VERBATIM (D4 —
  the provider is never called); rows whose vector contradicts the frozen
  space signature are QUARANTINED (skipped + reported), never silently
  re-embedded. The dynamic ``metadata-table-{id}`` merges into
  ``item.metadata`` JSONB. Enqueues the projection fit (analysis is
  REGENERATED, D4 — the old layout is not migrated) and chains
  ``migrate_finalize``.
- ``migrate_finalize``: the atomic cutover — flips
  ``settings.engine = "v2"`` (serving switches to the compat layer at
  this moment, projection already promoted) and, for live datasets,
  clears ``last_synced_sha`` so the next tick runs a FULL-STATE v2 sync:
  snapshot reconciliation + the content-hash rename rescue relink the
  migrated items (whose native ids are legacy identifiers) to the
  adapter's native identity with zero recompute.

The legacy rows are left untouched — rollback is unsetting the engine
flag. Datasets using author-level chunking (ADR-058) are refused until
the v2 author lane exists: their objects are blame regions, which cannot
round-trip through the whole-file sync above without a full re-ingest.

Import-safe: legacy database modules load lazily inside the handlers.
"""

import logging
from collections import Counter
from typing import List, Optional

from sqlalchemy import text as sa_text
from sqlalchemy.orm import Session

from shared.events import append_event
from shared.ingest.engine import (
    BatchResult,
    ContentPart,
    ItemDelivery,
    schedule_batch_followups,
    upsert_batch,
)
from shared.jobs import enqueue, step

logger = logging.getLogger(__name__)

MIGRATION_BATCH_SIZE = 500


def enqueue_migration(session: Session, dataset_id: int):
    """Idempotent front door: one active migration per dataset."""
    return enqueue(
        session,
        "migrate_dataset",
        dataset_id=dataset_id,
        payload={"dataset_id": dataset_id},
        key_inputs={"dataset_id": dataset_id, "kind": "migrate_dataset"},
        force=True,
    )


def _metadata_rows(session: Session, dataset_id: int) -> dict:
    """object_id → {column: value} from the dynamic metadata table, if it
    exists (best-effort; absence is normal)."""
    table_name = f"metadata-table-{dataset_id}"
    exists = session.execute(
        sa_text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name=:t"
        ),
        {"t": table_name},
    ).first()
    if not exists:
        return {}
    rows = session.execute(
        sa_text(f'SELECT * FROM "{table_name}" WHERE dataset_id = :d'),
        {"d": dataset_id},
    ).mappings()
    out: dict = {}
    for row in rows:
        payload = {
            k: v
            for k, v in dict(row).items()
            if k not in ("object_id", "dataset_id") and v is not None
        }
        if payload:
            out[row["object_id"]] = payload
    return out


def _native_id(obj, seen: set) -> str:
    for candidate in (obj.identifier, obj.link):
        if candidate and candidate not in seen:
            return candidate
    return f"legacy:{obj.id}"


@step("migrate_dataset")
def migrate_dataset(session: Session, payload: dict) -> dict:
    from shared.database.database import Dataset, Object

    dataset_id = payload["dataset_id"]
    dataset = session.query(Dataset).filter(Dataset.id == dataset_id).first()
    if dataset is None:
        return {"skipped": "dataset deleted"}
    settings = dataset.settings or {}
    if settings.get("engine") == "v2":
        return {"skipped": "already on the v2 engine"}
    if settings.get("code_chunking_method") == "author":
        raise RuntimeError(
            "author-chunked datasets cannot migrate yet: their objects are "
            "blame regions, which the v2 whole-file sync cannot preserve. "
            "Wait for the v2 author lane, or recreate the dataset."
        )

    from shared.database.v2.models import Source as V2Source
    from shared.ingest.spaces import ensure_primary_space

    space = ensure_primary_space(session, dataset_id, settings)
    if not settings.get("embedding_model"):
        # The dataset never recorded which model embedded it — the space
        # was resolved from the deployment's current config, which may or
        # may not match the stored vectors' true origin (spec §9.1).
        space.signature_provenance = "assumed"
        session.commit()

    source = (
        session.query(V2Source)
        .filter(V2Source.dataset_id == dataset_id)
        .order_by(V2Source.id)
        .first()
    )
    if source is None:
        source = V2Source(
            dataset_id=dataset_id,
            adapter_type=dataset.source_type or "upload",
            config={
                "source_type": dataset.source_type,
                "field_map": {"group": "group"},
                "migrated_from_legacy": True,
            },
        )
        session.add(source)
        session.commit()

    objects = (
        session.query(Object)
        .filter(Object.dataset_id == dataset_id)
        .order_by(Object.id)
        .all()
    )
    if not objects:
        return {"skipped": "no legacy objects"}

    # Freeze the space signature from the stored vectors themselves: the
    # dominant dimensionality wins, everything else quarantines (spec §9.3
    # — mismatches are reported, never silently re-embedded).
    dims_census = Counter(
        len(obj.embedding)
        for obj in objects
        if isinstance(obj.embedding, list) and obj.embedding
    )
    dominant_dims = dims_census.most_common(1)[0][0] if dims_census else None
    if dominant_dims is not None and space.dims in (0, None):
        from shared.ingest.steps import _check_signature

        probe = next(
            obj.embedding
            for obj in objects
            if isinstance(obj.embedding, list) and len(obj.embedding) == dominant_dims
        )
        _check_signature(space, [probe], session)
        session.commit()

    metadata_by_object = _metadata_rows(session, dataset_id)

    deliveries: List[ItemDelivery] = []
    quarantined = 0
    seen: set = set()
    for obj in objects:
        vector: Optional[List[float]] = None
        if isinstance(obj.embedding, list) and obj.embedding:
            if dominant_dims is not None and len(obj.embedding) != dominant_dims:
                logger.warning(
                    f"migrate[{dataset_id}]: object {obj.id} has a "
                    f"{len(obj.embedding)}-dim vector (space is "
                    f"{dominant_dims}); quarantined"
                )
                quarantined += 1
                continue
            vector = obj.embedding
        if not (obj.text or "").strip():
            quarantined += 1
            continue
        native = _native_id(obj, seen)
        seen.add(native)
        metadata = {"group": obj.group, "legacy_object_id": obj.id}
        if obj.image:
            metadata["image"] = obj.image
        metadata.update(metadata_by_object.get(obj.id, {}))
        parts = [ContentPart(field="text", text=obj.text)]
        if obj.image:
            parts.append(
                ContentPart(field="image", media_ref=obj.image, modality="image")
            )
        deliveries.append(
            ItemDelivery(
                native_id=native,
                parts=parts,
                title=obj.title,
                link=obj.link,
                event_date=obj.date,
                metadata={k: v for k, v in metadata.items() if v is not None},
                vector=vector,
            )
        )

    append_event(
        session, dataset_id, "migration_started",
        {"objects": len(objects), "deliveries": len(deliveries)},
    )

    combined = BatchResult()
    for i in range(0, len(deliveries), MIGRATION_BATCH_SIZE):
        chunk = deliveries[i : i + MIGRATION_BATCH_SIZE]
        result = upsert_batch(
            session,
            source,
            chunk,
            space.id,
            snapshot=False,
            chunk_params={"strategy": "whole"},
        )
        combined.created += result.created
        combined.modified += result.modified
        combined.renamed += result.renamed
        combined.unchanged += result.unchanged
        combined.jobs += result.jobs

    # dataset_status="complete" suppresses the generic finalize_ingest —
    # the status/engine flip belongs to migrate_finalize (the cutover),
    # gated on the entire migration DAG.
    followups = schedule_batch_followups(
        session,
        dataset_id,
        space.id,
        combined,
        batch_label="migration",
        dataset_status="complete",
        dataset_settings=settings,
    )
    from shared.database.v2.models import Job as V2Job

    gate = sorted(
        set(combined.jobs)
        | set(followups)
        | {
            jid
            for (jid,) in session.query(V2Job.id).filter(
                V2Job.dataset_id == dataset_id,
                V2Job.state.in_(("queued", "running")),
                V2Job.kind.in_(("parse", "chunk", "embed", "item_embed")),
            )
        }
    )
    enqueue(
        session,
        "migrate_finalize",
        dataset_id=dataset_id,
        payload={"dataset_id": dataset_id},
        key_inputs={"dataset_id": dataset_id, "kind": "migrate_finalize"},
        depends_on=gate,
        force=True,
    )
    return {
        "objects": len(objects),
        "migrated": len(combined.created) + len(combined.unchanged),
        "quarantined": quarantined,
        "jobs": len(combined.jobs),
    }


@step("migrate_finalize")
def migrate_finalize(session: Session, payload: dict) -> dict:
    """The cutover: serving switches to the v2 compat layer the moment the
    engine flag lands (the projection is already promoted — this job is
    gated on the whole migration DAG)."""
    from sqlalchemy.orm.attributes import flag_modified

    from shared.database.database import Dataset

    dataset_id = payload["dataset_id"]
    dataset = session.query(Dataset).filter(Dataset.id == dataset_id).first()
    if dataset is None:
        return {"skipped": "dataset deleted"}

    settings = dict(dataset.settings or {})
    settings["engine"] = "v2"
    settings["migrated_from_legacy"] = True
    dataset.settings = settings
    flag_modified(dataset, "settings")
    dataset.status = "complete"
    if dataset.data_type == "live_folder":
        # Force the next tick into a FULL-STATE v2 sync: snapshot
        # reconciliation + hash rescue relink the migrated items (legacy
        # native ids) to the adapter's identity with zero recompute, and
        # retract anything the source no longer has.
        dataset.last_synced_sha = None
    session.commit()

    append_event(session, dataset_id, "migration_complete", {})
    logger.info(f"migrate[{dataset_id}]: cutover to v2 engine complete")
    return {"dataset_id": dataset_id, "engine": "v2"}
