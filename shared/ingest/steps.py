"""DAG step handlers for the v2 ingest engine (Phase 2 core).

Registered on the Phase 1 job queue via @step. Every handler is idempotent
(the queue guarantees at-least-once): re-running a step replaces its own
output for the same (item version, params) and nothing else.

Slice scope: text-modality items with inline text or pre-parsed content,
plus image chunks through the media lane (ADR-080, ``shared/ingest/media``:
native multimodal provider, joint-space vision model, or a VLM caption
embedded as text — decided by the frozen space). Items delivered as a
``raw_ref`` with no inline parts (scanned PDFs, legacy Office files —
ADR-081 phase 2) are read by the parser service in the 'parse' step; the
text travels to the 'chunk' step in the parse job's result. The chunker
here is the word-window default strategy, with the strategy field ready
for others.
"""

import logging
import os
from typing import List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    Chunk,
    ChunkEmbedding,
    ChunkSet,
    EmbeddingSpace,
    Item,
    ItemEmbedding,
    ItemVersion,
    Job,
)
from shared.jobs import step

logger = logging.getLogger(__name__)

DEFAULT_CHUNK_STRATEGY = "word_window"
DEFAULT_CHUNK_WORDS = 300
DEFAULT_CHUNK_OVERLAP = 30
# An embedded image chunk has no token count; under the ``blend`` item
# policy it weighs like one full text chunk (ADR-080 §E).
IMAGE_CHUNK_WEIGHT = DEFAULT_CHUNK_WORDS


class SpaceSignatureError(RuntimeError):
    """A write's vectors don't match the space's frozen signature — the
    generalized ADR-053 409."""


# Parsed text travels in the parse job's result; clip it like the sync
# clips in-process document text (same variable, same default).
MAX_PARSED_CHARS = int(os.getenv("LATENTLAB_V2_MAX_DOCUMENT_CHARS", "1000000"))


def _version_row(session: Session, item_id: int, version: int) -> Optional[ItemVersion]:
    return (
        session.query(ItemVersion)
        .filter(ItemVersion.item_id == item_id, ItemVersion.version == version)
        .first()
    )


def _parse_raw(raw_ref: str, mime: Optional[str], name: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Seam: ``(text, parser_id, reason)`` for a raw file from the parser
    backend — ``processing_server/utils/document_parse.py`` when this
    process is a processing-server job worker. Never raises; a process
    without the backend answers with a reason. Tests monkeypatch."""
    try:
        from utils.document_parse import parse_raw_file
    except Exception as exc:  # noqa: BLE001 — not the processing server
        return None, None, f"no parser backend in this process ({type(exc).__name__}: {exc})"
    try:
        return parse_raw_file(raw_ref, mime, name)
    except Exception as exc:  # noqa: BLE001 — a parser problem is per-item
        return None, None, f"{type(exc).__name__}: {exc}"


def _parse_raw_item(session: Session, item: Item, version: int) -> dict:
    """Read a ``raw_ref`` item through the parser service.

    A miss (parser disabled or unreachable, a file it cannot read) is a
    per-item SOFT failure: one WARNING, a ``parse_failed`` result, and the
    downstream steps skip — the item stays active without a vector, exactly
    like an image the media lane could not fetch, so one unreadable scan
    never errors a dataset. ``/reprocess`` re-enqueues such items
    (``heal_missing_embeddings`` on the full re-read)."""
    row = _version_row(session, item.id, version)
    raw_ref = (row.raw_ref if row is not None else None) or item.raw_ref
    item_id, mime = item.id, item.mime
    name = os.path.basename(item.native_id or "") or f"item-{item_id}"
    if not _is_file_source_item(session, item):
        session.commit()
        logger.warning(f"parse: item {item_id} ({name}) carries a raw_ref but is not a file-source item")
        return {"parse_failed": "raw files are read for file sources only", "chars": 0}
    # A parse can take minutes: end the transaction first so the connection
    # is not left idle-in-transaction for Postgres to close under us.
    session.commit()

    text, parser_id, reason = _parse_raw(raw_ref, mime, name)
    text = (text or "").strip()
    if not text:
        reason = reason or "the parser returned no text"
        logger.warning(f"parse: item {item_id} ({name}) produced no content: {reason}")
        return {"parse_failed": str(reason)[:400], "chars": 0}
    if len(text) > MAX_PARSED_CHARS:
        text = text[:MAX_PARSED_CHARS].rstrip()
    row = _version_row(session, item_id, version)
    if row is not None:
        row.parser_id = (parser_id or "parser-service")[:64]
        session.commit()
    return {"chars": len(text), "parser": parser_id, "text": text}


@step("parse")
def parse_item(session: Session, payload: dict) -> dict:
    """Inline content parts ARE the canonical parsed content for text-mode
    deliveries, so parse validates and measures. An item delivered as a
    ``raw_ref`` with no parts is read by the parser service here
    (``_parse_raw_item``); its text rides in this job's result, where the
    chunk step picks it up."""
    item = session.get(Item, payload["item_id"])
    if item is None:
        return {"skipped": "item deleted"}
    parts = payload.get("parts")
    if not parts:
        version = payload.get("version", item.version)
        row = _version_row(session, item.id, version)
        if (row is not None and row.raw_ref) or (row is None and item.raw_ref):
            if item.lifecycle != "active":
                return {"skipped": "item retracted"}
            if item.version != version:
                return {"skipped": f"superseded (item at v{item.version}, job for v{version})"}
            return _parse_raw_item(session, item, version)
        if item.modality != "text":
            raise RuntimeError(
                f"no parse lane for modality {item.modality!r} without a raw_ref "
                f"(item {item.id})"
            )
        raise RuntimeError(f"item {item.id} delivered no content")
    chars = sum(len(p.get("text") or "") for p in parts)
    media = sum(1 for p in parts if p.get("media_ref"))
    if chars == 0 and media == 0:
        raise RuntimeError(f"item {item.id} delivered only empty parts")
    return {"chars": chars, "parts": len(parts), "media_parts": media}


def _parsed_text(session: Session, item: Item, version: int, parse_job_id: Optional[int]) -> Optional[str]:
    """The text the parse step extracted for a raw item: the result of the
    parse job this chunk job depends on, else the newest finished parse job
    for this item version."""
    job = session.get(Job, parse_job_id) if parse_job_id else None
    if job is None or job.kind != "parse" or job.state != "done":
        job = None
        for candidate in (
            session.query(Job)
            .filter(
                Job.dataset_id == item.dataset_id,
                Job.kind == "parse",
                Job.state == "done",
                Job.payload["item_id"].as_integer() == item.id,
            )
            .order_by(Job.id.desc())
            .all()
        ):
            if (candidate.payload or {}).get("version") == version:
                job = candidate
                break
    text = ((job.result or {}).get("text") if job is not None else None) or ""
    return text if text.strip() else None


def _is_raw_version(session: Session, item: Item, version: int) -> bool:
    row = _version_row(session, item.id, version)
    return bool(row.raw_ref) if row is not None else bool(item.raw_ref)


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
        if not _is_raw_version(session, item, version):
            raise RuntimeError(
                f"chunk step for item {item.id} has no content parts"
            )
        text = _parsed_text(session, item, version, payload.get("parse_job_id"))
        if text is None:
            # The parse step's soft failure: nothing to chunk, nothing to
            # embed. The item keeps no chunk set and no vector.
            return {"skipped": "no parsed content", "chunks": 0}
        parts = [{"field": "text", "text": text}]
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
            # Media part: one chunk carrying the ref; the embed step's media
            # lane fetches and embeds it when the space can (ADR-080).
            session.add(
                Chunk(
                    chunk_set_id=chunk_set.id,
                    ordinal=ordinal,
                    modality=part.get("modality") or "image",
                    media_ref=part["media_ref"],
                    span={"field": field} if strategy == "fields" else None,
                    content_hash=part.get("content_hash") or content_hash_text(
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
    hosted model with the same credentials. Tests monkeypatch this seam.

    THE text seam: the embed step, the search bar / query projection /
    semantic axes (``serving_v2``), concept projections and the bottom-up
    topic producer all come through here, so a joint-space model (CLIP,
    SigLIP2 — registry entries with a ``vision_provider``) routes every
    text of the dataset through the vision provider's text encoder (with
    the Nomic alignment prefix where the model needs one) and queries land
    in the same space as the images (ADR-080 §B)."""
    from shared.ingest.media import joint_space_spec, joint_text_vectors

    spec = joint_space_spec(space)
    if spec is not None:
        return joint_text_vectors(space, {"vision_provider": spec.vision_provider}, texts)

    from shared.ai_client.factory import create_embedding_client
    from shared.ingest.media import paired_text_prefix

    # A space paired with the Nomic vision encoder (ADR-081): every text —
    # chunks, captions, search queries — carries the alignment prefix, or
    # text and images would not share the space.
    prefix = paired_text_prefix(space)
    if prefix:
        texts = [f"{prefix}{t}" for t in texts]

    client = create_embedding_client(space.provider)
    vectors = client.embedding(input=texts, model=space.model)
    if texts and vectors and isinstance(vectors[0], (int, float)):
        vectors = [vectors]  # single-input providers return a flat vector
    return vectors


def _embed_images(space: EmbeddingSpace, caps: dict, images: Sequence[Tuple[bytes, str]]) -> List[List[float]]:
    """Seam: one vector per ``(bytes, mime)`` through the space's direct
    image lane (native multimodal provider or joint-space vision model).
    Tests monkeypatch this like ``_embed_texts``."""
    from shared.ingest.media import embed_images

    return embed_images(space, caps, images)


def _caption_images(caps: dict, images: Sequence[Tuple[bytes, str]]) -> List[Optional[str]]:
    """Seam: a caption per image from the resolved vision chat model (None
    where the call failed). Tests monkeypatch."""
    from shared.ingest.media import caption_images

    return caption_images(caps, images)


def _fetch_media(ref: str) -> Tuple[Optional[bytes], str]:
    """Seam: ``(bytes, mime)`` or ``(None, reason)``. Tests monkeypatch."""
    from shared.ingest.media import fetch_media

    return fetch_media(ref)


def _is_file_source_item(session: Session, item: Item) -> bool:
    """True when the item came from a source whose items are files on this
    server's disk (``FILE_SOURCE_TYPES``) — the only items whose
    ``file://`` refs a worker may open."""
    from shared.database.v2.models import Source
    from shared.live_sources import FILE_SOURCE_TYPES

    source = session.get(Source, item.source_id) if item.source_id else None
    return source is not None and (source.adapter_type or "") in FILE_SOURCE_TYPES


def _fetch_item_media(session: Session, item: Item, ref: str) -> Tuple[Optional[bytes], str]:
    """``_fetch_media`` for an item's image chunk, plus the one case it
    refuses: a ``file://`` ref on a file-source item (a watched folder's
    image, ADR-081 phase 3), read after the path is checked against the
    allowed source roots. Any other item's ``file://`` ref stays refused."""
    ref_text = str(ref or "")
    if ref_text.startswith("storage://"):
        # An object of our own bucket: only under this dataset's own prefix.
        from shared.ingest.media import fetch_media, storage_prefixes_for

        return fetch_media(ref_text, storage_prefixes=storage_prefixes_for(item.dataset_id))
    if not ref_text.startswith("file://"):
        return _fetch_media(ref)
    if not _is_file_source_item(session, item):
        return None, "local paths are not fetched for this source"
    from shared.live_sources import local_source_file

    path, reason = local_source_file(ref)
    if path is None:
        return None, reason
    from shared.ingest.media import fetch_media

    return fetch_media(f"file://{path}", allow_local=True)


def _space_capabilities(space: EmbeddingSpace, dataset_settings: Optional[dict]) -> dict:
    """Seam: how the frozen space can embed images. Tests monkeypatch."""
    from shared.ingest.media import space_capabilities

    return space_capabilities(space, dataset_settings)


def _dataset_settings(session: Session, dataset_id: int) -> dict:
    """Seam: the dataset row's ``settings`` (``{}`` without a legacy
    dataset table). Tests monkeypatch."""
    from .engine import _dataset_settings as _lookup

    return _lookup(session, dataset_id)


def _check_signature(space: EmbeddingSpace, vectors: List[List[float]], session: Session):
    """Freeze dims on first write; reject mismatches thereafter (the
    generalized 409 lock)."""
    if not vectors:
        return
    if space.dims not in (0, None):
        # Frozen: every vector of the batch (text, image or caption alike)
        # must match the lock — named per offender, not as "ragged".
        for v in vectors:
            if len(v) != space.dims:
                raise SpaceSignatureError(
                    f"space {space.id} is locked to {space.dims} dims "
                    f"({space.provider}/{space.model}); got {len(v)}"
                )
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
        if _is_raw_version(session, item, version):
            return {"skipped": "no chunk set (the parse step produced no content)", "embedded": 0}
        raise RuntimeError(f"no chunk set for item {item.id} v{version}")
    all_chunks = (
        session.query(Chunk)
        .filter(Chunk.chunk_set_id == chunk_set.id)
        .order_by(Chunk.ordinal)
        .all()
    )
    chunks = [c for c in all_chunks if c.modality == "text"]
    image_chunks = [c for c in all_chunks if c.modality == "image" and c.media_ref]
    # Non-text, non-image media (audio, video) has no lane yet.
    other_media = len(all_chunks) - len(chunks) - len(image_chunks)

    # provides_embeddings lane (push sources, legacy migration): the source
    # delivered the item's vector — store it against every text chunk of
    # this set (callers pair it with the "whole" strategy, so that's one
    # chunk) after the same signature check a provider batch gets. The
    # provider is never called, for text or images.
    provided = payload.get("provided_vector")
    if provided:
        if not chunks:
            return {"embedded": 0, "media_skipped": len(all_chunks)}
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
            "media_skipped": len(all_chunks) - len(chunks),
            "dims": space.dims,
        }

    # Media lane (ADR-080): image chunks are embedded when the dataset
    # includes images and the frozen space has a lane for them; otherwise
    # they stay thumbnails and are counted as skipped, with the reason once
    # per item at DEBUG (the capability is a per-dataset fact, not an error).
    caps: Optional[dict] = None
    if image_chunks:
        from shared.ingest.media import resolve_include_images

        settings = _dataset_settings(session, item.dataset_id)
        if not resolve_include_images(settings):
            logger.debug(f"item {item.id}: include_images=false; {len(image_chunks)} image chunk(s) skipped")
        else:
            resolved = _space_capabilities(space, settings)
            if resolved.get("images") in ("native", "joint", "paired", "caption"):
                caps = resolved
            else:
                logger.debug(f"item {item.id}: {resolved.get('reason')}")
    media_skipped = other_media + (0 if caps else len(image_chunks))
    lane_chunks = image_chunks if caps else []
    if not chunks and not lane_chunks:
        return {"embedded": 0, "media_skipped": media_skipped}

    # Vector reuse by chunk content identity (spec §2.3): an unchanged
    # sibling field of a modified row, or an identical field value on
    # another row, already has a vector in this (dataset, space) —
    # including in superseded chunk sets kept alive until item_embed GC.
    # Image chunks reuse the same way: their hash is ``image:<ref>``, so a
    # re-delivered or shared image URL is never fetched or embedded twice.
    hashes = [c.content_hash for c in chunks + lane_chunks if c.content_hash]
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
        for c, v in zip(to_embed, vectors):
            fresh[c.id] = v

    media_embedded = 0
    media_failed: List[dict] = []
    pending_images = [c for c in lane_chunks if c.content_hash not in reusable]
    media_reused = len(lane_chunks) - len(pending_images)
    if pending_images:
        media_embedded = _embed_image_chunks(
            session, item, space, caps, pending_images, fresh, media_failed
        )

    # ONE dims gate for every vector this step writes — text, image and
    # caption alike (native and joint spaces share dims across modalities;
    # a mismatch is the SpaceSignatureError that parks the job).
    writes = []
    for c in chunks + lane_chunks:
        vector = fresh.get(c.id)
        if vector is None:
            vector = reusable.get(c.content_hash)
        if vector is not None:
            writes.append((c, vector))
    if not writes:
        session.commit()  # caption metadata / nothing else to keep
        return {
            "embedded": 0,
            "reused": 0,
            "media_embedded": 0,
            "media_reused": media_reused,
            "media_failed": media_failed,
            "media_skipped": media_skipped,
        }
    _check_signature(space, [v for _, v in writes], session)

    # Idempotent replace for this (chunk set, space). Reused vectors count
    # as writes here — dedupe is about provider spend, not row identity
    # (per-chunk rows keep field-level addressability). An image chunk
    # whose fetch / caption / embed failed gets NO row: the item is placed
    # from its text, or stays vector-less so heal_missing_embeddings
    # retries it on the next reingest.
    session.query(ChunkEmbedding).filter(
        ChunkEmbedding.chunk_id.in_([c.id for c in chunks + lane_chunks]),
        ChunkEmbedding.space_id == space.id,
    ).delete(synchronize_session=False)
    for c, vector in writes:
        session.add(ChunkEmbedding(chunk_id=c.id, space_id=space.id, vector=vector))
    if any(c.modality == "image" for c, _ in writes):
        coverage = list(space.modality_coverage or ["text"])
        if "image" not in coverage:
            space.modality_coverage = coverage + ["image"]
    session.commit()
    return {
        "embedded": len(to_embed),
        "reused": len(chunks) - len(to_embed),
        "media_embedded": media_embedded,
        "media_reused": media_reused,
        "media_failed": media_failed,
        "media_skipped": media_skipped,
        "dims": space.dims,
    }


def _embed_image_chunks(
    session: Session,
    item: Item,
    space: EmbeddingSpace,
    caps: dict,
    pending: List[Chunk],
    fresh: dict,
    media_failed: List[dict],
) -> int:
    """Fetch and embed the image chunks that found no vector to reuse,
    filling ``fresh`` (chunk id → vector) and ``media_failed``
    (``{chunk_id, ref, reason}`` per miss). A fetch or caption miss is a
    soft, per-image failure with one WARNING naming the item and the ref;
    a provider error while embedding raises, so the job retries like a
    failed text batch. Returns the number of images embedded."""

    def _miss(chunk: Chunk, reason: str) -> None:
        media_failed.append({"chunk_id": chunk.id, "ref": chunk.media_ref, "reason": reason})
        logger.warning(
            f"dataset {item.dataset_id}: item {item.id} image {chunk.media_ref!r} "
            f"not embedded: {reason}"
        )

    fetched: List[Tuple[Chunk, Tuple[bytes, str]]] = []
    for chunk in pending:
        data, mime_or_reason = _fetch_item_media(session, item, chunk.media_ref)
        if data is None:
            _miss(chunk, mime_or_reason)
        else:
            fetched.append((chunk, (data, mime_or_reason)))
    if not fetched:
        return 0

    images = [img for _, img in fetched]
    if caps["images"] == "caption":
        captions = _caption_images(caps, images)
        if len(captions) != len(fetched):
            raise RuntimeError(f"captioner returned {len(captions)} captions for {len(fetched)} images")
        captioned: List[Tuple[Chunk, str]] = []
        for (chunk, _), caption in zip(fetched, captions):
            if caption:
                captioned.append((chunk, caption))
            else:
                _miss(chunk, "caption failed")
        if not captioned:
            return 0
        vectors = _embed_texts(space, [caption for _, caption in captioned])
        if len(vectors) != len(captioned):
            raise RuntimeError(f"embedder returned {len(vectors)} vectors for {len(captioned)} captions")
        model_ref = f"{caps.get('chat_provider')}/{caps.get('chat_model')}"
        for (chunk, caption), vector in zip(captioned, vectors):
            fresh[chunk.id] = vector
            chunk.chunk_metadata = {
                **(chunk.chunk_metadata or {}),
                "caption": caption,
                "caption_model": model_ref,
            }
        return len(captioned)

    if caps["images"] == "paired":
        # The paired vision encoder lives in the parser service — a local,
        # optional process (it may be down, or running without its vision
        # model). Its failure is a per-image soft miss like a failed
        # caption, never a failed job: the text items of the dataset must
        # not go to 'error' with it. /reprocess retries the vector-less
        # image items.
        try:
            vectors = _embed_images(space, caps, images)
        except Exception as exc:  # noqa: BLE001 — see above
            for chunk, _ in fetched:
                _miss(chunk, f"paired vision embedder failed ({type(exc).__name__}: {exc})")
            return 0
    else:
        vectors = _embed_images(space, caps, images)
    if len(vectors) != len(fetched):
        raise RuntimeError(f"image embedder returned {len(vectors)} vectors for {len(fetched)} images")
    for (chunk, _), vector in zip(fetched, vectors):
        fresh[chunk.id] = vector
    return len(fetched)


def aggregate_item_vector(
    entries: Sequence[Tuple[str, Optional[int], Sequence[float]]], policy: str = "blend"
) -> Tuple[List[float], str]:
    """The item-level vector from ``(modality, token_count, vector)`` chunk
    entries under an ``image_item_policy`` (ADR-080 §E). Returns
    ``(vector, method)`` where ``method`` is what ``ItemEmbedding.method``
    records:

    - no image entry → the token-weighted mean, ``"mean"`` (unchanged);
    - ``blend`` → the same mean with every embedded image weighing
      ``IMAGE_CHUNK_WEIGHT`` (one full text chunk), ``"blend"``;
    - ``image_only`` → the mean of the image vectors alone (the image IS
      the item — mnist / emoji maps), ``"image_only"``; the text chunks
      keep their own vectors for per-field search."""
    if not entries:
        raise ValueError("no chunk vectors to aggregate")
    images = [e for e in entries if e[0] == "image"]
    if images and policy == "image_only":
        chosen = images
        method = "image_only"
    else:
        chosen = list(entries)
        method = "blend" if images else "mean"
    weights = [
        float(IMAGE_CHUNK_WEIGHT) if modality == "image" else float(max(1, tokens or 1))
        for modality, tokens, _ in chosen
    ]
    total = float(sum(weights))
    dims = len(chosen[0][2])
    mean = [0.0] * dims
    for (_, _, vector), w in zip(chosen, weights):
        scale = w / total
        for k in range(dims):
            mean[k] += float(vector[k]) * scale
    return mean, method


@step("item_embed")
def embed_item_level(session: Session, payload: dict) -> dict:
    """Document-level vector (D12): length-weighted mean of chunk vectors,
    with embedded image chunks folded in by the dataset's
    ``image_item_policy`` (``aggregate_item_vector``). Medoid / LLM-summary
    methods slot in behind ItemEmbedding.method."""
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

    policy = "blend"
    if any(c.modality == "image" for c, _ in rows):
        from shared.ingest.media import resolve_image_item_policy

        policy = resolve_image_item_policy(_dataset_settings(session, item.dataset_id))
    mean, method = aggregate_item_vector(
        [(c.modality, c.token_count, ce.vector) for c, ce in rows], policy
    )
    dims = len(mean)

    session.query(ItemEmbedding).filter(
        ItemEmbedding.item_id == item.id, ItemEmbedding.space_id == space_id
    ).delete(synchronize_session=False)
    session.add(
        ItemEmbedding(item_id=item.id, space_id=space_id, vector=mean, method=method)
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
    return {"dims": dims, "from_chunks": len(rows), "method": method, "gc_chunk_sets": gc_count}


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
