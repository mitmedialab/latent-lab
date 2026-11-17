"""V2 ingest engine: batch upsert + diff + DAG fan-out (Phase 2 core).

Every front door (CSV upload, folder, git, gdrive, push) reduces to: *a
source delivered a batch of items* — this module turns that batch into the
minimal set of work. The universal diff rule (spec §2.1):

    upsert by native identity → compare content hashes →
      unchanged → no-op (no jobs, no events)
      changed   → new item version, targeted invalidation
      new       → create; but if its hash matches an item the same batch
                  would retract, it's a RENAME → relink, don't reprocess
      missing   → (snapshot batches only) retract + clean derived rows

This is where the legacy system's dead "modified files" leg becomes the
primary path, and where rename+edit decomposes into both operations.

Diffing is two-pass: retraction *candidates* are collected first but not
touched, so rename detection can rescue them with all derived rows intact
(a renamed item keeps its chunks and embeddings — zero recompute). Only
unrescued candidates are actually retracted.

``upsert_batch`` applies the diff and enqueues the per-item DAG
(parse → chunk → embed → item_embed) on the Phase 1 job queue;
``drain_queue_sync`` executes it in-process for tests and single-process
callers that don't run the worker pool.
"""

import dataclasses
import datetime
import logging
from typing import List, Optional, Sequence

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    ChunkSet,
    Item,
    ItemEmbedding,
    ItemVersion,
    Source,
)
from shared.events import append_event
from shared.jobs import claim, complete, enqueue, fail, get_handler
from .hashing import content_hash_text

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class ContentPart:
    """One unstructured field of an item (spec §2.3): a CSV row's
    description, title, or header-image column each become a part. Text
    parts carry inline text; media parts carry a ref (URL or object key)."""

    field: str
    text: Optional[str] = None
    media_ref: Optional[str] = None
    modality: str = "text"
    # Content identity of a media part when the deliverer knows it (a local
    # file's bytes): the ref alone cannot tell an edited image at the same
    # path from the old one. Becomes the chunk's content hash, so vector
    # reuse follows the bytes.
    content_hash: Optional[str] = None

    def part_hash(self) -> str:
        if self.content_hash:
            return self.content_hash
        if self.text is not None:
            return content_hash_text(self.text)
        if self.media_ref is not None:
            # Media identity is the ref until the media lane fetches bytes;
            # a changed URL is a changed part, which is the right default.
            return content_hash_text(f"{self.modality}:{self.media_ref}")
        return content_hash_text("")

    def to_payload(self) -> dict:
        payload = {
            "field": self.field,
            "text": self.text,
            "media_ref": self.media_ref,
            "modality": self.modality,
        }
        if self.content_hash:
            payload["content_hash"] = self.content_hash
        return payload


@dataclasses.dataclass
class ItemDelivery:
    """One item as delivered by a source adapter.

    Single-content items use ``text`` (shorthand for one part). Multi-field
    items (tabular rows — spec §2.3) use ``parts``; the item's content hash
    canonicalizes over all parts in order, so editing any one field marks
    the item modified while per-part hashes keep re-embedding scoped to the
    changed field."""

    native_id: str
    text: Optional[str] = None          # inline text content …
    parts: Optional[List[ContentPart]] = None  # … or multi-field parts …
    raw_ref: Optional[str] = None       # … or object-storage ref for binary
    content_hash: Optional[str] = None  # required when no text/parts
    title: Optional[str] = None
    link: Optional[str] = None
    event_date: Optional[datetime.datetime] = None
    metadata: Optional[dict] = None
    mime: Optional[str] = None
    modality: str = "text"
    # Pre-computed item-level embedding (provides_embeddings sources —
    # push streams per ADR-053, and legacy migration per spec §9): the
    # embed step stores it against the frozen space instead of calling
    # the provider. Callers pair it with the "whole" chunk strategy so
    # the one chunk carries exactly this vector.
    vector: Optional[List[float]] = None

    def resolved_parts(self) -> Optional[List[ContentPart]]:
        if self.parts:
            return self.parts
        if self.text is not None:
            return [ContentPart(field="text", text=self.text)]
        return None

    def resolved_hash(self) -> str:
        if self.content_hash:
            return self.content_hash
        parts = self.resolved_parts()
        if parts is not None:
            return content_hash_text(
                "\x1e".join(f"{p.field}\x1f{p.part_hash()}" for p in parts)
            )
        raise ValueError(
            f"delivery {self.native_id!r} has neither content parts nor a "
            "precomputed content_hash"
        )


@dataclasses.dataclass
class BatchResult:
    created: List[int] = dataclasses.field(default_factory=list)    # item ids
    modified: List[int] = dataclasses.field(default_factory=list)
    renamed: List[int] = dataclasses.field(default_factory=list)
    retracted: List[int] = dataclasses.field(default_factory=list)
    unchanged: List[int] = dataclasses.field(default_factory=list)
    # Unchanged CONTENT whose descriptive fields (metadata, title, link)
    # were brought up to date — a subset of ``unchanged``; no jobs.
    refreshed: List[int] = dataclasses.field(default_factory=list)
    jobs: List[int] = dataclasses.field(default_factory=list)       # enqueued job ids

    def touched(self) -> List[int]:
        return self.created + self.modified


def _drop_derived_rows(session: Session, item_id: int) -> None:
    """Chunk sets (chunks + chunk embeddings cascade at the DB level) and
    the item-level embedding. Used on retraction — a retracted item keeps
    nothing."""
    session.query(ChunkSet).filter(ChunkSet.item_id == item_id).delete()
    session.query(ItemEmbedding).filter(ItemEmbedding.item_id == item_id).delete()


def _supersede_derived_rows(session: Session, item_id: int) -> None:
    """Used on modification: old chunk sets are kept (status='superseded')
    until the new version's item_embed completes, so the embed step can
    reuse vectors by chunk content_hash for fields that didn't change
    (spec §2.3). item_embed GC's superseded sets afterwards."""
    session.query(ChunkSet).filter(ChunkSet.item_id == item_id).update(
        {"status": "superseded"}
    )
    session.query(ItemEmbedding).filter(ItemEmbedding.item_id == item_id).delete()


def _same_json(a, b) -> bool:
    """Equality the way JSONB stores it (key order and NaN-insensitive)."""
    import json

    try:
        return json.dumps(a, sort_keys=True, default=str) == json.dumps(
            b, sort_keys=True, default=str
        )
    except (TypeError, ValueError):
        return a == b


def _refresh_descriptive_fields(item: Item, d: "ItemDelivery") -> bool:
    """Bring an UNCHANGED item's metadata / title / link up to date with its
    delivery. Content identity covers the embedded text only, so a
    metadata-only edit (a CSV row's category, a file lane that starts
    recording per-file metadata) used to be dropped as "unchanged" and
    never reach the map. Nothing derived depends on these fields, so no
    version bump and no jobs. A field the delivery leaves None is kept."""
    changed = False
    if d.metadata is not None and not _same_json(item.item_metadata, d.metadata):
        item.item_metadata = d.metadata
        changed = True
    if d.title is not None and item.title != d.title:
        item.title = d.title
        changed = True
    if d.link is not None and item.link != d.link:
        item.link = d.link
        changed = True
    return changed


def _enqueue_item_dag(
    session: Session,
    dataset_id: int,
    item: Item,
    space_id: int,
    chunk_params: Optional[dict] = None,
    content_parts: Optional[List[ContentPart]] = None,
    force: bool = False,
    provided_vector: Optional[List[float]] = None,
) -> List[int]:
    """parse → chunk → embed → item_embed for one item version. Content keys
    make re-enqueues of unchanged work no-ops. Content parts ride in the
    parse/chunk payloads (enqueue-time, so concurrent workers never see a
    half-built job); binary content flows via item.raw_ref instead.

    ``provided_vector`` (provides_embeddings sources) rides in the embed
    payload — the embed step stores it verbatim (after the signature check)
    instead of calling the provider.

    ``force`` bypasses done-key dedupe — required whenever prior OUTPUTS were
    deleted (reactivation after retraction): a content key only certifies the
    work while its outputs still exist."""
    identity = {"item_id": item.id, "content_hash": item.content_hash}
    parts_payload = (
        [p.to_payload() for p in content_parts] if content_parts else None
    )
    parse_payload = {"item_id": item.id, "version": item.version}
    if parts_payload is not None:
        parse_payload["parts"] = parts_payload
    parse = enqueue(
        session,
        "parse",
        dataset_id=dataset_id,
        payload=parse_payload,
        key_inputs=identity,
        force=force,
    )
    chunk_payload = {
        "item_id": item.id,
        "version": item.version,
        "params": chunk_params or {},
    }
    if parts_payload is not None:
        chunk_payload["parts"] = parts_payload
    else:
        # A raw_ref item: the chunk step reads its text from this parse
        # job's result (a deduped parse resolves to the finished row).
        chunk_payload["parse_job_id"] = parse.id
    chunk = enqueue(
        session,
        "chunk",
        dataset_id=dataset_id,
        payload=chunk_payload,
        key_inputs=identity,
        params=chunk_params or {},
        depends_on=[parse.id],
        weight_class="cpu",
        force=force,
    )
    embed_payload = {
        "item_id": item.id, "version": item.version, "space_id": space_id,
    }
    if provided_vector is not None:
        embed_payload["provided_vector"] = provided_vector
    embed = enqueue(
        session,
        "embed",
        dataset_id=dataset_id,
        payload=embed_payload,
        key_inputs={**identity, "space_id": space_id},
        params=chunk_params or {},
        depends_on=[chunk.id],
        force=force,
    )
    item_embed = enqueue(
        session,
        "item_embed",
        dataset_id=dataset_id,
        payload={"item_id": item.id, "space_id": space_id},
        key_inputs={**identity, "space_id": space_id, "agg": "mean"},
        depends_on=[embed.id],
        force=force,
    )
    return [j.id for j in (parse, chunk, embed, item_embed) if j.state == "queued"]


def heal_missing_embeddings(
    session: Session,
    dataset_id: int,
    space_id: int,
    deliveries: List[ItemDelivery],
    result: "BatchResult",
) -> int:
    """Force-re-enqueue the item DAG for every active item that has no
    item-level embedding in ``space_id`` and that this batch did not
    already touch.

    Such items exist when an earlier attempt's outputs were lost outside
    the engine, or when its embed step failed (a provider outage, or a
    space declared with a provider/model pair that could never work):
    their content keys read 'done' or 'failed', so a plain re-delivery is
    a no-op and only a force re-enqueue recomputes — and only the caller's
    deliveries still hold the content parts. Shared by the reingest job and
    every Generate collection, so a re-collect after the settings are fixed
    actually embeds. Healed ids are appended to ``result.modified`` so the
    projection places them; their job ids join ``result.jobs`` so the
    follow-ups gate on them. Returns the number of items healed.
    """
    from shared.database.v2.models import ItemEmbedding

    by_native = {d.native_id: d for d in deliveries}
    covered = set(result.touched())
    missing = (
        session.query(Item)
        .outerjoin(
            ItemEmbedding,
            (ItemEmbedding.item_id == Item.id) & (ItemEmbedding.space_id == space_id),
        )
        .filter(
            Item.dataset_id == dataset_id,
            Item.lifecycle == "active",
            ItemEmbedding.item_id.is_(None),
        )
        .all()
    )
    healed = 0
    for item in missing:
        if item.id in covered:
            continue  # this batch already re-enqueued it
        d = by_native.get(item.native_id)
        if d is None:
            continue
        result.jobs += _enqueue_item_dag(
            session,
            dataset_id,
            item,
            space_id,
            content_parts=d.resolved_parts(),
            force=True,
            provided_vector=d.vector,
        )
        # Count healed items as touched so the projection step places them.
        result.modified.append(item.id)
        healed += 1
    if healed:
        logger.info(
            f"dataset {dataset_id}: re-enqueued the item DAG for {healed} "
            "active item(s) with no embedding in the primary space"
        )
    return healed


def upsert_batch(
    session: Session,
    source: Source,
    deliveries: List[ItemDelivery],
    space_id: int,
    snapshot: bool = False,
    retractions: Optional[List[str]] = None,
    chunk_params: Optional[dict] = None,
) -> BatchResult:
    """Apply the universal diff and enqueue per-item work.

    ``snapshot=True`` means the batch is the source's complete current state:
    active items absent from it are retracted. Delta sources (push, git
    change sets) use snapshot=False and pass explicit ``retractions``
    (native ids). Both feed the same two-pass flow, so rename rescue works
    for deltas too: a retraction whose content hash matches a new delivery
    relinks with zero recompute.
    """
    result = BatchResult()
    dataset_id = source.dataset_id

    # Duplicate native_ids within one batch collapse to the FIRST delivery
    # (matching csv_door's behavior) — without this, the second insert would
    # violate uq_item_native mid-batch.
    unique_deliveries: List[ItemDelivery] = []
    seen_native_ids: set = set()
    for d in deliveries:
        if d.native_id in seen_native_ids:
            logger.warning(
                f"batch for source {source.id}: duplicate native_id "
                f"{d.native_id!r}; keeping the first delivery"
            )
            continue
        seen_native_ids.add(d.native_id)
        unique_deliveries.append(d)
    deliveries = unique_deliveries

    existing = {
        it.native_id: it
        for it in session.query(Item).filter(Item.source_id == source.id).all()
    }
    delivered_ids = {d.native_id for d in deliveries}

    # Pass 1 — collect retraction candidates WITHOUT touching them, so
    # rename detection can rescue them with derived rows intact.
    retract_candidates: dict = {}
    candidate_ids: set = set()
    if snapshot:
        for native_id, item in existing.items():
            if native_id not in delivered_ids and item.lifecycle == "active":
                retract_candidates.setdefault(item.content_hash, []).append(item)
                candidate_ids.add(item.id)
    for native_id in retractions or []:
        item = existing.get(native_id)
        if (
            item is not None
            and item.lifecycle == "active"
            and native_id not in delivered_ids
            and item.id not in candidate_ids
        ):
            retract_candidates.setdefault(item.content_hash, []).append(item)
            candidate_ids.add(item.id)

    # Pass 2 — process deliveries.
    for d in deliveries:
        new_hash = d.resolved_hash()
        item = existing.get(d.native_id)

        if item is not None and item.lifecycle == "active":
            if item.content_hash == new_hash:
                result.unchanged.append(item.id)
                if _refresh_descriptive_fields(item, d):
                    result.refreshed.append(item.id)
                continue
            # MODIFIED — the leg the legacy system computed and never consumed.
            item.content_hash = new_hash
            item.version += 1
            item.title = d.title if d.title is not None else item.title
            item.link = d.link if d.link is not None else item.link
            item.event_date = d.event_date or item.event_date
            item.item_metadata = (
                d.metadata if d.metadata is not None else item.item_metadata
            )
            item.raw_ref = d.raw_ref or item.raw_ref
            _supersede_derived_rows(session, item.id)
            session.add(
                ItemVersion(
                    item_id=item.id,
                    version=item.version,
                    content_hash=new_hash,
                    raw_ref=d.raw_ref,
                )
            )
            session.flush()
            result.modified.append(item.id)
            result.jobs += _enqueue_item_dag(
                session, dataset_id, item, space_id, chunk_params,
                content_parts=d.resolved_parts(), force=True,
                provided_vector=d.vector,
            )
            continue

        if item is not None and item.lifecycle == "retracted":
            # Re-delivery of a previously retracted native_id: reactivate as
            # a new version (its derived rows were dropped at retraction).
            item.lifecycle = "active"
            item.content_hash = new_hash
            item.version += 1
            session.add(
                ItemVersion(
                    item_id=item.id,
                    version=item.version,
                    content_hash=new_hash,
                    raw_ref=d.raw_ref,
                )
            )
            session.flush()
            result.modified.append(item.id)
            result.jobs += _enqueue_item_dag(
                session, dataset_id, item, space_id, chunk_params,
                content_parts=d.resolved_parts(), force=True,
                provided_vector=d.vector,
            )
            continue

        # Unknown native_id. Same content as a retraction candidate →
        # RENAME: relink identity; every derived row survives untouched and
        # the DAG's content keys make any re-enqueue a no-op.
        candidates = retract_candidates.get(new_hash)
        if candidates:
            renamed = candidates.pop(0)
            if not candidates:
                del retract_candidates[new_hash]
            renamed.native_id = d.native_id
            renamed.title = d.title if d.title is not None else renamed.title
            renamed.link = d.link if d.link is not None else renamed.link
            # Where an item lives is often what its metadata says (a file's
            # folder, a message's mailbox): a move must carry it along.
            if d.metadata is not None:
                renamed.item_metadata = d.metadata
            result.renamed.append(renamed.id)
            continue

        item = Item(
            dataset_id=dataset_id,
            source_id=source.id,
            native_id=d.native_id,
            content_hash=new_hash,
            version=1,
            mime=d.mime,
            modality=d.modality,
            title=d.title,
            link=d.link,
            event_date=d.event_date,
            item_metadata=d.metadata,
            raw_ref=d.raw_ref,
        )
        session.add(item)
        session.flush()
        session.add(
            ItemVersion(
                item_id=item.id, version=1, content_hash=new_hash, raw_ref=d.raw_ref
            )
        )
        result.created.append(item.id)
        result.jobs += _enqueue_item_dag(
            session, dataset_id, item, space_id, chunk_params,
            content_parts=d.resolved_parts(),
            provided_vector=d.vector,
        )

    # Pass 3 — retract the unrescued candidates.
    now = datetime.datetime.now(datetime.timezone.utc)
    for items in retract_candidates.values():
        for item in items:
            item.lifecycle = "retracted"
            item.updated_at = now
            _drop_derived_rows(session, item.id)
            result.retracted.append(item.id)

    session.commit()

    if (
        result.created or result.modified or result.renamed
        or result.retracted or result.refreshed
    ):
        payload = {
            "created": len(result.created),
            "modified": len(result.modified),
            "renamed": len(result.renamed),
            "retracted": len(result.retracted),
        }
        if result.refreshed:
            payload["refreshed"] = len(result.refreshed)
        append_event(session, dataset_id, "items_changed", payload)
    return result


TOPIC_MODES = ("bottom_up", "top_down")
# Most item ids a thumbnails_v2 payload names for a tile redraw.
THUMBNAIL_REFRESH_CAP = 20000


def resolve_topic_modes(dataset_settings: Optional[dict]) -> tuple:
    """Which topic producers a dataset runs, by the SAME precedence the
    legacy pipeline applies: the dataset's own ``topic_methods`` /
    ``topic_mode`` (request, user or tenant tier), else the admin AI
    Settings (``topic_methods``, legacy ``topic_mode``), else the
    ``TOPIC_MODE`` environment variable, else top-down. The v2 scheduler
    used to read only the dataset key and the environment variable and to
    default to BOTTOM-UP — one chat call per row — so a deployment whose
    admin had chosen top-down in AI Settings got the opposite, costlier
    producer on v2. Both producers run when both are selected (the serving
    layer prefers the top-down set for cluster colours)."""
    import os as _os

    settings = dataset_settings or {}
    chosen = settings.get("topic_methods")
    if not (isinstance(chosen, list) and chosen):
        single = settings.get("topic_mode")
        chosen = [single] if single else None
    if not chosen:
        try:
            from shared.ai_client.settings import get_topic_methods

            chosen = list(get_topic_methods() or [])
        except Exception as exc:  # no DB / stubbed settings: env, then default
            logger.debug(f"topic mode: AI Settings unavailable ({exc}); using env")
            chosen = [_os.getenv("TOPIC_MODE") or "top_down"]
    modes = tuple(m for m in TOPIC_MODES if m in chosen)
    return modes or ("top_down",)


def _has_ready_topic_set(session: Session, dataset_id: int, producer: str) -> bool:
    from shared.database.v2.models import TopicSet as _TopicSet

    return (
        session.query(_TopicSet.id)
        .filter(
            _TopicSet.dataset_id == dataset_id,
            _TopicSet.producer == producer,
            _TopicSet.state == "ready",
        )
        .first()
        is not None
    )


def _has_active_items(session: Session, dataset_id: int) -> bool:
    return (
        session.query(Item.id)
        .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active")
        .first()
        is not None
    )


TOPIC_BUILD_KIND = {"top_down": "topics_top_down", "bottom_up": "topics_rebuild"}


def schedule_missing_topic_sets(
    session: Session,
    dataset_id: int,
    space_id: int,
    dataset_settings: Optional[dict],
    depends_on: List[int],
    batch_label: str,
    producers: Optional[Sequence[str]] = None,
) -> List[int]:
    """Enqueue a FULL build for every selected topic producer that has no
    ``ready`` set, when the dataset has items to label. Returns the job ids.

    This is the recovery leg: a topic build that failed (a parked
    ``topics_top_down`` / ``topics_rebuild``) leaves the dataset with
    embeddings, a layout and no labels, and a replay of unchanged content
    (``reingest``, a live re-sync, a refit) touches nothing — so the
    per-batch scheduling above never re-enqueued the build and
    ``/reprocess`` "completed" the dataset without topics. Idempotent: a
    ready set means nothing to do.

    ``producers`` narrows the check to the given ones (callers that already
    scheduled incremental work for a producer leave it out); default: the
    dataset's resolved topic modes."""
    modes = list(producers) if producers is not None else list(resolve_topic_modes(dataset_settings))
    jobs: List[int] = []
    for producer in modes:
        kind = TOPIC_BUILD_KIND.get(producer)
        if kind is None or _has_ready_topic_set(session, dataset_id, producer):
            continue
        if not _has_active_items(session, dataset_id):
            break
        job = enqueue(
            session,
            kind,
            dataset_id=dataset_id,
            payload={
                "dataset_id": dataset_id,
                "space_id": space_id,
                "settings": dataset_settings or {},
            },
            key_inputs={"dataset_id": dataset_id, "kind": kind, "batch": batch_label},
            depends_on=list(depends_on),
            weight_class="cpu",
            force=True,
        )
        logger.info(
            f"dataset {dataset_id}: no ready {producer} topic set — {kind} "
            f"enqueued as job {job.id} ({batch_label})"
        )
        jobs.append(job.id)
    return jobs


def schedule_analysis_rebuild(
    session: Session,
    dataset_id: int,
    space_id: int,
    dataset_settings: Optional[dict],
    depends_on: List[int],
    batch_label: str,
) -> List[int]:
    """The analysis plane from scratch, gated on ``depends_on``: a refit of
    the layout as a new PROMOTED generation (method through
    ``resolve_projection_method`` — the dataset's / deployment's choice,
    else UMAP where installed — Procrustes-aligned to the current frame so
    the map keeps its orientation), then a full build of every selected
    topic producer on it. The owner's Reprocess, and the recovery path for
    a dataset whose labels came out of the pre-parity producer. Returns the
    job ids (finalize should wait on all of them)."""
    from sqlalchemy import func as _func

    from shared.analysis.projection import resolve_projection_method
    from shared.database.v2.models import Projection as _Projection

    settings = dataset_settings or {}
    next_gen = (
        session.query(_func.max(_Projection.generation))
        .filter(_Projection.dataset_id == dataset_id, _Projection.unit_type == "item")
        .scalar()
        or 0
    ) + 1
    method = resolve_projection_method(settings)
    refit = enqueue(
        session,
        "project_refit",
        dataset_id=dataset_id,
        payload={
            "dataset_id": dataset_id,
            "space_id": space_id,
            "generation": next_gen,
            "method": method,
            "auto_promote": True,
        },
        key_inputs={
            "dataset_id": dataset_id, "space_id": space_id,
            "kind": "refit", "generation": next_gen, "batch": batch_label,
        },
        depends_on=list(depends_on),
        weight_class="cpu",
        force=True,
    )
    jobs = [refit.id]
    for producer in resolve_topic_modes(settings):
        kind = TOPIC_BUILD_KIND[producer]
        job = enqueue(
            session,
            kind,
            dataset_id=dataset_id,
            payload={"dataset_id": dataset_id, "space_id": space_id, "settings": settings},
            key_inputs={"dataset_id": dataset_id, "kind": kind, "batch": batch_label, "rebuild": next_gen},
            depends_on=[refit.id],
            weight_class="cpu",
            force=True,
        )
        jobs.append(job.id)
    logger.info(
        f"dataset {dataset_id}: analysis rebuild — {method} layout generation {next_gen} "
        f"+ {', '.join(resolve_topic_modes(settings))} topics ({batch_label})"
    )
    return jobs


def schedule_batch_followups(
    session: Session,
    dataset_id: int,
    space_id: int,
    result: BatchResult,
    batch_label: str,
    dataset_status: Optional[str] = None,
    dataset_settings: Optional[dict] = None,
    rebuild_analysis: bool = False,
) -> List[int]:
    """Reconciliation-based post-batch scheduling (shared by live sync and
    re-ingest): projection + finalize gate on this batch's jobs UNION the
    dataset's still-active item jobs — scheduling derived from the diff
    alone marks datasets complete while an earlier attempt's DAG is still
    draining (reviewed failure). Returns the follow-up job ids.

    ``dataset_status``: the legacy status at call time; finalize (which
    flips it to complete) is enqueued only when it isn't already
    'complete'.

    ``rebuild_analysis`` (a manual /reprocess): instead of the incremental
    legs, a NEW promoted layout generation (``schedule_analysis_rebuild``)
    and a full build of EVERY selected topic producer, whatever the batch
    changed — a replay of unchanged content used to touch nothing, so an
    owner had no way to regenerate labels or move a PCA map to UMAP."""
    from shared.database.v2.models import Job as V2Job

    active_item_jobs = [
        jid
        for (jid,) in session.query(V2Job.id).filter(
            V2Job.dataset_id == dataset_id,
            V2Job.state.in_(("queued", "running")),
            V2Job.kind.in_(("parse", "chunk", "embed", "item_embed")),
        )
    ]
    deps = sorted(set(result.jobs) | set(active_item_jobs))

    from shared.analysis import enqueue_projection_for_batch, get_promoted_projection

    need_projection = bool(result.touched() or result.retracted)
    if not need_projection and get_promoted_projection(session, dataset_id) is None:
        # Nothing changed in this batch but the dataset has no layout —
        # the retry-after-crash case. Re-fit over whatever exists/lands.
        need_projection = (
            session.query(Item.id)
            .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active")
            .first()
            is not None
        )

    followups: List[int] = []
    touched = result.touched()
    if rebuild_analysis:
        followups = schedule_analysis_rebuild(
            session, dataset_id, space_id, dataset_settings, deps, batch_label
        )
    else:
        if need_projection:
            project_job = enqueue_projection_for_batch(
                session, dataset_id, space_id, result, depends_on=deps,
                dataset_settings=dataset_settings,
            )
            followups.append(project_job.id)

        # Topics (Phase 5): the dataset's topic_mode selects the producer.
        # Bottom-up runs incrementally per batch (§7.4); top-down builds once
        # per fitted layout (its per-batch nearest-centroid assignment lands
        # with the streaming-assign work). Gated on the item DAG + projection
        # so extraction sees chunks and anchoring sees points.
        topic_modes = resolve_topic_modes(dataset_settings)
        scheduled_producers: set = set()
        if "bottom_up" in topic_modes and (touched or result.retracted):
            import hashlib as _hashlib
            import json as _json

            digest = _hashlib.sha256(
                _json.dumps(
                    [sorted(touched), sorted(result.retracted)],
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            topics_job = enqueue(
                session,
                "topics_update",
                dataset_id=dataset_id,
                payload={
                    "dataset_id": dataset_id,
                    "space_id": space_id,
                    "item_ids": touched,
                    "retracted_ids": result.retracted,
                },
                key_inputs={
                    "dataset_id": dataset_id, "kind": "topics_update",
                    "changes": digest,
                },
                depends_on=deps + followups,
                force=True,
            )
            followups.append(topics_job.id)
            scheduled_producers.add("bottom_up")  # topics_update creates the set
        if "top_down" in topic_modes and (touched or result.retracted):
            has_ready = _has_ready_topic_set(session, dataset_id, "top_down")
            if has_ready:
                # Streaming assign: later batches join the nearest existing
                # cluster (and retracted items leave theirs) instead of waiting
                # for the next full rebuild — so appended / synced / pushed
                # points are coloured and counted like the rest of the map.
                import hashlib as _hashlib
                import json as _json

                digest = _hashlib.sha256(
                    _json.dumps(
                        [sorted(touched), sorted(result.retracted)],
                        separators=(",", ":"),
                    ).encode()
                ).hexdigest()
                assign_job = enqueue(
                    session,
                    "topics_assign",
                    dataset_id=dataset_id,
                    payload={
                        "dataset_id": dataset_id,
                        "space_id": space_id,
                        "item_ids": touched,
                        "retracted_ids": result.retracted,
                    },
                    key_inputs={
                        "dataset_id": dataset_id, "kind": "topics_assign",
                        "changes": digest,
                    },
                    depends_on=deps + followups,
                    force=True,
                )
                followups.append(assign_job.id)
                scheduled_producers.add("top_down")
        # Producers the batch gave no work to but that have no ready set (a
        # failed earlier build, replayed unchanged content): full build now,
        # gated like the rest, so the dataset never completes without topics.
        followups.extend(
            schedule_missing_topic_sets(
                session,
                dataset_id,
                space_id,
                dataset_settings,
                depends_on=deps + followups,
                batch_label=batch_label,
                producers=[m for m in topic_modes if m not in scheduled_producers],
            )
        )

    # Thumbnails / atlases for items that carry image chunks (phase E):
    # one cheap job per batch that touched items; a no-op for text-only
    # datasets. Needs the dataset slug, which lives on the legacy row.
    if touched:
        slug = _dataset_slug(session, dataset_id)
        if slug:
            import hashlib as _hashlib
            import json as _json

            digest = _hashlib.sha256(
                _json.dumps(sorted(touched), separators=(",", ":")).encode()
            ).hexdigest()
            # Not a finalize dependency: the map is complete without its
            # tiles, and a slow image host must never hold the dataset on
            # 'processing' (the step itself never fails a job either).
            enqueue(
                session,
                "thumbnails_v2",
                dataset_id=dataset_id,
                # refresh_items: the items this batch created or modified. A
                # stored tile is normally kept, but a LOCAL file edited in
                # place (same item, new bytes) needs its tile redrawn.
                payload={
                    "dataset_id": dataset_id,
                    "dataset_slug": slug,
                    "refresh_items": sorted(touched)[:THUMBNAIL_REFRESH_CAP],
                },
                key_inputs={"dataset_id": dataset_id, "kind": "thumbnails_v2", "changes": digest},
                depends_on=deps,
                weight_class="io",
                force=True,
            )

    if (dataset_status or "") != "complete":
        enqueue(
            session,
            "finalize_ingest",
            dataset_id=dataset_id,
            payload={"dataset_id": dataset_id, "batch": batch_label},
            key_inputs={"dataset_id": dataset_id, "batch": batch_label},
            depends_on=deps + followups,
            force=True,
        )
    return followups


def _dataset_slug(session: Session, dataset_id: int) -> Optional[str]:
    """The legacy dataset row's slug (lazy import: the legacy database module
    connects at import time, and this module must stay import-safe)."""
    from sqlalchemy import text as _text

    try:
        # A savepoint: a schema without the column (the redesign suites'
        # minimal dataset table) must not poison the caller's transaction.
        with session.begin_nested():
            row = session.execute(
                _text("SELECT slug FROM dataset WHERE id = :id"), {"id": dataset_id}
            ).first()
        return row[0] if row else None
    except Exception as exc:
        logger.debug(f"dataset {dataset_id}: slug lookup skipped: {exc}")
        return None


def _dataset_settings(session: Session, dataset_id: int) -> dict:
    """The legacy dataset row's ``settings`` JSON (``{}`` when the row,
    the column or the table is missing — the redesign suites' minimal
    dataset table). Same savepoint discipline as ``_dataset_slug``: a
    failed lookup must not poison the caller's transaction."""
    import json as _json

    from sqlalchemy import text as _text

    try:
        with session.begin_nested():
            row = session.execute(
                _text("SELECT settings FROM dataset WHERE id = :id"), {"id": dataset_id}
            ).first()
    except Exception as exc:
        logger.debug(f"dataset {dataset_id}: settings lookup skipped: {exc}")
        return {}
    value = row[0] if row else None
    if isinstance(value, (str, bytes)):
        try:
            value = _json.loads(value)
        except Exception:
            return {}
    return dict(value) if isinstance(value, dict) else {}


def drain_queue_sync(
    session_factory, worker: str = "inline", max_jobs: int = 10_000
) -> int:
    """Claim-and-execute registered handlers until the queue is empty.

    In-process execution path for tests and for callers that don't run the
    worker pool. Uses the same claim/complete/fail flow as real workers, so
    the DAG semantics exercised here are the ones production gets."""
    executed = 0
    while executed < max_jobs:
        with session_factory() as session:
            job = claim(session, worker=worker)
            if job is None:
                return executed
            handler = get_handler(job.kind)
            job_id, kind, payload = job.id, job.kind, job.payload
            job_dataset_id = job.dataset_id
        try:
            if handler is None:
                raise RuntimeError(f"no handler for job kind '{kind}'")
            with session_factory() as session:
                result = handler(session, payload)
            with session_factory() as session:
                complete(session, job_id, result, worker=worker)
        except Exception as e:
            logger.error(f"inline job {job_id} ({kind}) failed: {e}")
            with session_factory() as session:
                final_state = fail(session, job_id, str(e), worker=worker)
            if final_state == "failed" and job_dataset_id is not None:
                # Same terminal-failure propagation the real worker does:
                # parked job (+ cascaded dependents) → dataset status 'error'.
                from .steps import mark_dataset_error

                try:
                    mark_dataset_error(job_dataset_id)
                except Exception as e2:
                    logger.error(
                        f"could not mark dataset {job_dataset_id} error: {e2}"
                    )
        executed += 1
    return executed


def ingest_batch_sync(
    session_factory,
    source_id: int,
    deliveries: List[ItemDelivery],
    space_id: int,
    snapshot: bool = False,
    chunk_params: Optional[dict] = None,
) -> BatchResult:
    """upsert_batch + inline queue drain (single-process convenience)."""
    with session_factory() as session:
        source = session.get(Source, source_id)
        if source is None:
            raise ValueError(f"source {source_id} not found")
        result = upsert_batch(
            session,
            source,
            deliveries,
            space_id,
            snapshot=snapshot,
            chunk_params=chunk_params,
        )
    drain_queue_sync(session_factory)
    return result
