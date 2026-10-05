"""DAG step handlers for the v2 ingest engine (Phase 2 core).

Registered on the Phase 1 job queue via @step. Every handler is idempotent
(the queue guarantees at-least-once): re-running a step replaces its own
output for the same (item version, params) and nothing else.

Slice scope: text-modality items with inline text or pre-parsed content.
Binary parsing (Docling structure chunking, captioning) plugs into the
'parse' step when the parser integration lands; the chunker here is the
word-window default strategy, with the strategy field ready for others.
"""

import logging
from typing import List

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Chunk,
    ChunkEmbedding,
    ChunkSet,
    EmbeddingSpace,
    Item,
    ItemEmbedding,
)
from shared.jobs import step

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_STRATEGY = "word_window"
DEFAULT_CHUNK_WORDS = 300
DEFAULT_CHUNK_OVERLAP = 30


class SpaceSignatureError(RuntimeError):
    """A write's vectors don't match the space's frozen signature — the
    generalized ADR-053 409."""


@step("parse")
def parse_item(session: Session, payload: dict) -> dict:
    """Inline content parts ARE the canonical parsed content for text-mode
    deliveries, so parse validates and measures. Binary items (raw_ref, no
    parts) are where the Docling/OCR integration mounts; until then they
    fail loudly rather than silently producing empty content."""
    item = session.get(Item, payload["item_id"])
    if item is None:
        return {"skipped": "item deleted"}
    parts = payload.get("parts")
    if not parts:
        if item.modality != "text" or item.raw_ref:
            raise RuntimeError(
                f"binary/ref parse not implemented in this phase "
                f"(item {item.id}, modality={item.modality})"
            )
        raise RuntimeError(f"item {item.id} delivered no content")
    chars = sum(len(p.get("text") or "") for p in parts)
    media = sum(1 for p in parts if p.get("media_ref"))
    if chars == 0 and media == 0:
        raise RuntimeError(f"item {item.id} delivered only empty parts")
    return {"chars": chars, "parts": len(parts), "media_parts": media}


def _word_window_chunks(text: str, target_words: int, overlap_words: int):
    """Deterministic, offline word-window chunking with char-offset spans.
    Token-budget (tiktoken-ladder) chunking replaces this per strategy when
    the parser integration lands; span/ordinal semantics stay identical."""
    words = text.split()
    if not words:
        return []
    # Recover char offsets for spans.
    offsets = []
    cursor = 0
    for w in words:
        start = text.index(w, cursor)
        offsets.append((start, start + len(w)))
        cursor = start + len(w)

    chunks = []
    step_size = max(1, target_words - overlap_words)
    i = 0
    while i < len(words):
        j = min(len(words), i + target_words)
        char_start = offsets[i][0]
        char_end = offsets[j - 1][1]
        chunks.append(
            {
                "text": text[char_start:char_end],
                "span": {"char_start": char_start, "char_end": char_end},
                "words": j - i,
            }
        )
        if j == len(words):
            break
        i += step_size
    return chunks


@step("chunk")
def chunk_item(session: Session, payload: dict) -> dict:
    item = session.get(Item, payload["item_id"])
    if item is None or item.lifecycle != "active":
        return {"skipped": "item deleted or retracted"}
    version = payload["version"]
    if item.version != version:
        return {"skipped": f"superseded (item at v{item.version}, job for v{version})"}

    params = payload.get("params") or {}
    parts = payload.get("parts")
    if not parts:
        raise RuntimeError(
            f"chunk step for item {item.id} has no content parts (binary "
            "path lands with the parser integration)"
        )
    # Strategy: explicit param wins; multi-field deliveries default to
    # 'fields' (one chunk run per unstructured column, spec §2.3); a lone
    # text part keeps the plain word-window strategy. "whole" (one chunk =
    # the entire part) is used by provides_embeddings sources and legacy
    # migration, where a single pre-computed vector covers the whole item.
    default_strategy = (
        "fields"
        if (len(parts) > 1 or parts[0].get("field") not in (None, "text"))
        else DEFAULT_CHUNK_STRATEGY
    )
    strategy = params.get("strategy", default_strategy)
    target = int(params.get("target_words", DEFAULT_CHUNK_WORDS))
    overlap = int(params.get("overlap_words", DEFAULT_CHUNK_OVERLAP))

    # Idempotent replace: this step owns (item, version, strategy).
    for cs in (
        session.query(ChunkSet)
        .filter(
            ChunkSet.item_id == item.id,
            ChunkSet.item_version == version,
            ChunkSet.strategy == strategy,
        )
        .all()
    ):
        session.delete(cs)  # chunks + chunk embeddings cascade
    session.flush()

    chunk_set = ChunkSet(
        item_id=item.id, item_version=version, strategy=strategy,
        params={"target_words": target, "overlap_words": overlap},
    )
    session.add(chunk_set)
    session.flush()

    from shared.ingest.hashing import content_hash_text

    ordinal = 0
    media_chunks = 0
    for part in parts:
        field = part.get("field") or "text"
        if part.get("media_ref"):
            # Media part: one chunk carrying the ref; embedded when the
            # media lane lands (embed step skips non-text modalities).
            session.add(
                Chunk(
                    chunk_set_id=chunk_set.id,
                    ordinal=ordinal,
                    modality=part.get("modality") or "image",
                    media_ref=part["media_ref"],
                    span={"field": field} if strategy == "fields" else None,
                    content_hash=content_hash_text(
                        f"{part.get('modality') or 'image'}:{part['media_ref']}"
                    ),
                )
            )
            ordinal += 1
            media_chunks += 1
            continue
        text = part.get("text") or ""
        if strategy == "whole":
            pieces = (
                [{
                    "text": text,
                    "span": {"char_start": 0, "char_end": len(text)},
                    "words": len(text.split()),
                }]
                if text.strip()
                else []
            )
        else:
            pieces = _word_window_chunks(text, target, overlap)
        for piece in pieces:
            span = dict(piece["span"])
            if strategy == "fields":
                span["field"] = field
            session.add(
                Chunk(
                    chunk_set_id=chunk_set.id,
                    ordinal=ordinal,
                    modality="text",
                    text=piece["text"],
                    span=span,
                    content_hash=content_hash_text(piece["text"]),
                    token_count=piece["words"],
                )
            )
            ordinal += 1
    session.commit()
    return {
        "chunk_set_id": chunk_set.id,
        "chunks": ordinal,
        "media_chunks": media_chunks,
        "strategy": strategy,
    }


def _embed_texts(space: EmbeddingSpace, texts: List[str]) -> List[List[float]]:
    """Embed against the space's frozen provider+model — never the global
    getters (fixing the legacy written-but-never-read per-dataset model).
    The client is built for that provider with the same key resolution the
    legacy engine uses (AI Settings → env), so both engines reach the same
    hosted model with the same credentials. Tests monkeypatch this seam."""
    from shared.ai_client.factory import create_embedding_client

    client = create_embedding_client(space.provider)
    vectors = client.embedding(input=texts, model=space.model)
    if texts and vectors and isinstance(vectors[0], (int, float)):
        vectors = [vectors]  # single-input providers return a flat vector
    return vectors


def _check_signature(space: EmbeddingSpace, vectors: List[List[float]], session: Session):
    """Freeze dims on first write; reject mismatches thereafter (the
    generalized 409 lock)."""
    if not vectors:
        return
    dims = len(vectors[0])
    if any(len(v) != dims for v in vectors):
        raise SpaceSignatureError("ragged embedding batch")
    if space.dims in (0, None):
        space.dims = dims
        space.signature = {
            "provider": space.provider, "model": space.model, "dims": dims,
            "normalization": space.normalization,
        }
        session.flush()
        _ensure_ann_indexes(session, space)
    elif dims != space.dims:
        raise SpaceSignatureError(
            f"space {space.id} is locked to {space.dims} dims "
            f"({space.provider}/{space.model}); got {dims}"
        )


def _ensure_ann_indexes(session: Session, space: EmbeddingSpace) -> None:
    """Per-space partial HNSW indexes over the dimensionless vector columns
    (expression cast to the frozen dims — verified against pgvector on
    pg15/pg16). Best-effort: an older pgvector without expression-index
    support degrades to sequential scans, which stay CORRECT — the index is
    an optimization, never a dependency."""
    from sqlalchemy import text as sa_text

    for table in ("item_embedding", "chunk_embedding"):
        try:
            session.execute(
                sa_text(
                    f"CREATE INDEX IF NOT EXISTS ix_{table}_hnsw_s{space.id} "
                    f"ON {table} USING hnsw "
                    f"(((vector)::vector({int(space.dims)})) vector_cosine_ops) "
                    f"WHERE space_id = {int(space.id)}"
                )
            )
            session.commit()
        except Exception as e:
            session.rollback()
            logger.warning(
                f"ANN index creation skipped for {table} space {space.id}: {e}"
            )


@step("embed")
def embed_item_chunks(session: Session, payload: dict) -> dict:
    item = session.get(Item, payload["item_id"])
    if item is None or item.lifecycle != "active":
        return {"skipped": "item deleted or retracted"}
    version = payload["version"]
    if item.version != version:
        return {"skipped": f"superseded (item at v{item.version})"}
    space = session.get(EmbeddingSpace, payload["space_id"])
    if space is None:
        raise RuntimeError(f"embedding space {payload['space_id']} not found")

    chunk_set = (
        session.query(ChunkSet)
        .filter(ChunkSet.item_id == item.id, ChunkSet.item_version == version)
        .order_by(ChunkSet.id.desc())
        .first()
    )
    if chunk_set is None:
        raise RuntimeError(f"no chunk set for item {item.id} v{version}")
    all_chunks = (
        session.query(Chunk)
        .filter(Chunk.chunk_set_id == chunk_set.id)
        .order_by(Chunk.ordinal)
        .all()
    )
    chunks = [c for c in all_chunks if c.modality == "text"]
    media_skipped = len(all_chunks) - len(chunks)
    if not chunks:
        return {"embedded": 0, "media_skipped": media_skipped}

    # provides_embeddings lane (push sources, legacy migration): the source
    # delivered the item's vector — store it against every text chunk of
    # this set (callers pair it with the "whole" strategy, so that's one
    # chunk) after the same signature check a provider batch gets. The
    # provider is never called.
    provided = payload.get("provided_vector")
    if provided:
        _check_signature(space, [provided], session)
        session.query(ChunkEmbedding).filter(
            ChunkEmbedding.chunk_id.in_([c.id for c in chunks]),
            ChunkEmbedding.space_id == space.id,
        ).delete(synchronize_session=False)
        for c in chunks:
            session.add(
                ChunkEmbedding(chunk_id=c.id, space_id=space.id, vector=provided)
            )
        session.commit()
        return {
            "embedded": 0,
            "provided": len(chunks),
            "media_skipped": media_skipped,
            "dims": space.dims,
        }

    # Vector reuse by chunk content identity (spec §2.3): an unchanged
    # sibling field of a modified row, or an identical field value on
    # another row, already has a vector in this (dataset, space) —
    # including in superseded chunk sets kept alive until item_embed GC.
    hashes = [c.content_hash for c in chunks if c.content_hash]
    reusable: dict = {}
    if hashes:
        rows = (
            session.query(Chunk.content_hash, ChunkEmbedding.vector)
            .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
            .join(ChunkSet, Chunk.chunk_set_id == ChunkSet.id)
            .join(Item, ChunkSet.item_id == Item.id)
            .filter(
                Item.dataset_id == item.dataset_id,
                ChunkEmbedding.space_id == space.id,
                Chunk.content_hash.in_(set(hashes)),
            )
            .all()
        )
        for h, v in rows:
            reusable.setdefault(h, v)

    to_embed = [c for c in chunks if c.content_hash not in reusable]
    fresh: dict = {}
    if to_embed:
        vectors = _embed_texts(space, [c.text or "" for c in to_embed])
        if len(vectors) != len(to_embed):
            raise RuntimeError(
                f"embedder returned {len(vectors)} vectors for "
                f"{len(to_embed)} chunks"
            )
        _check_signature(space, vectors, session)
        for c, v in zip(to_embed, vectors):
            fresh[c.id] = v
    elif reusable:
        # All reused — still validate signature against a reused vector.
        _check_signature(space, [next(iter(reusable.values()))], session)

    # Idempotent replace for this (chunk set, space). Reused vectors count
    # as writes here — dedupe is about provider spend, not row identity
    # (per-chunk rows keep field-level addressability).
    session.query(ChunkEmbedding).filter(
        ChunkEmbedding.chunk_id.in_([c.id for c in chunks]),
        ChunkEmbedding.space_id == space.id,
    ).delete(synchronize_session=False)
    for c in chunks:
        vector = fresh.get(c.id) or reusable.get(c.content_hash)
        session.add(ChunkEmbedding(chunk_id=c.id, space_id=space.id, vector=vector))
    session.commit()
    return {
        "embedded": len(to_embed),
        "reused": len(chunks) - len(to_embed),
        "media_skipped": media_skipped,
        "dims": space.dims,
    }


@step("item_embed")
def embed_item_level(session: Session, payload: dict) -> dict:
    """Document-level vector (D12): length-weighted mean of chunk vectors.
    Medoid / LLM-summary methods slot in behind ItemEmbedding.method."""
    item = session.get(Item, payload["item_id"])
    if item is None or item.lifecycle != "active":
        return {"skipped": "item deleted or retracted"}
    space_id = payload["space_id"]

    chunk_set = (
        session.query(ChunkSet)
        .filter(ChunkSet.item_id == item.id, ChunkSet.item_version == item.version)
        .order_by(ChunkSet.id.desc())
        .first()
    )
    if chunk_set is None:
        return {"skipped": "no chunk set"}
    rows = (
        session.query(Chunk, ChunkEmbedding)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
        .filter(Chunk.chunk_set_id == chunk_set.id, ChunkEmbedding.space_id == space_id)
        .all()
    )
    if not rows:
        return {"skipped": "no chunk embeddings"}

    weights = [max(1, c.token_count or 1) for c, _ in rows]
    total = float(sum(weights))
    dims = len(rows[0][1].vector)
    mean = [0.0] * dims
    for (c, ce), w in zip(rows, weights):
        for k in range(dims):
            mean[k] += ce.vector[k] * (w / total)

    session.query(ItemEmbedding).filter(
        ItemEmbedding.item_id == item.id, ItemEmbedding.space_id == space_id
    ).delete(synchronize_session=False)
    session.add(
        ItemEmbedding(item_id=item.id, space_id=space_id, vector=mean, method="mean")
    )
    # GC: superseded chunk sets (older versions kept alive for vector
    # reuse) are no longer needed once the new aggregate is written.
    gc_count = 0
    for cs in (
        session.query(ChunkSet)
        .filter(ChunkSet.item_id == item.id, ChunkSet.item_version < item.version)
        .all()
    ):
        session.delete(cs)  # chunks + embeddings cascade
        gc_count += 1
    session.commit()
    return {"dims": dims, "from_chunks": len(rows), "gc_chunk_sets": gc_count}


@step("finalize_ingest")
def finalize_ingest(session: Session, payload: dict) -> dict:
    """Marks the legacy dataset row complete once a batch's DAG has fully
    drained (depends_on all of the batch's item_embed jobs), so the existing
    client status-polling flow works unchanged for v2 datasets.

    The legacy model import is lazy: shared.ingest must stay import-safe
    (the legacy database module connects at import time)."""
    dataset_id = payload["dataset_id"]
    _set_dataset_status(dataset_id, payload.get("status", "complete"))
    from shared.events import append_event

    append_event(session, dataset_id, "ingest_complete", {"batch": payload.get("batch")})
    return {"dataset_id": dataset_id, "status": payload.get("status", "complete")}


def _set_dataset_status(dataset_id: int, status: str) -> None:
    """Seam: tests monkeypatch this to avoid the legacy import chain."""
    from shared.database.database import get_database

    with next(get_database()) as legacy_session:
        from shared.database import DatasetTable

        dataset = DatasetTable().get_record_by_id(legacy_session, dataset_id)
        # 'deleting' is terminal from the pipeline's perspective: DELETE
        # /dataset/{id} owns the row from that mark on — a racing finalize
        # must not flip a mid-delete dataset back to 'complete'.
        if dataset is not None and (dataset.status or "") != "deleting":
            dataset.status = status
            legacy_session.commit()


def mark_dataset_error(dataset_id: int) -> None:
    """Flip a mid-processing dataset to 'error' when one of its DAG jobs
    parks as failed, so status polling surfaces the failure (and /reprocess
    becomes available) instead of spinning on 'processing' forever.

    Conditional on the current status: a job failing AFTER completion (e.g.
    a later incremental transform) degrades that increment, not the whole
    dataset — 'complete' stays 'complete'. Seam: tests monkeypatch this like
    ``_set_dataset_status``."""
    from shared.database.database import get_database

    with next(get_database()) as legacy_session:
        from shared.database import DatasetTable

        dataset = DatasetTable().get_record_by_id(legacy_session, dataset_id)
        if dataset is not None and (dataset.status or "") in ("processing", "updating"):
            dataset.status = "error"
            legacy_session.commit()
