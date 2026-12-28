"""V2 live-source sync (Phase 2 completion): adapters → the diff engine.

The ``source_sync`` job runs in a WORKER process, off the event loop:
build the dataset's LiveSourceAdapter → fetch its change set → materialize
changed files as multi-part deliveries → ``upsert_batch`` (delta mode with
explicit retractions; rename pairs decompose into retraction + delivery and
the engine's hash-rescue relinks unchanged content with zero recompute) →
projection transform → finalize.

Sync-token semantics differ deliberately from legacy (at-most-once): the
token is persisted ONLY AFTER the batch upsert commits. A crash between
upsert and persist re-delivers the same diff on the next sync, and the
engine's content hashes make the re-delivery a no-op — at-least-once with
idempotency, instead of silently lost work.
"""

import asyncio
import logging
import datetime
import os
from typing import List, Optional, Tuple

from shared.database.v2.models import Source as V2Source
from shared.ingest import (
    ContentPart,
    ItemDelivery,
    ensure_primary_space,
    upsert_batch,
)
from shared.jobs import enqueue, step

logger = logging.getLogger(__name__)

# Text files larger than this are skipped (they would ride whole in the job
# payloads).
MAX_TEXT_BYTES = int(os.getenv("LATENTLAB_V2_MAX_TEXT_BYTES", str(2 * 1024 * 1024)))
# Documents (PDF, DOCX, PPTX, XLSX) are read for their text in-process
# (``utils/document_text.py``); the file may be far larger than its text.
MAX_DOCUMENT_BYTES = int(
    os.getenv("LATENTLAB_V2_MAX_DOCUMENT_BYTES", str(200 * 1024 * 1024))
)
# …and the extracted text is clipped to this many characters.
MAX_DOCUMENT_CHARS = int(os.getenv("LATENTLAB_V2_MAX_DOCUMENT_CHARS", "1000000"))

# Why a changed file produced no delivery (keys of the per-sync summary).
SKIP_IMAGE = "image (include_images is off for this dataset)"
SKIP_IMAGE_NO_LANE = (
    "image (this embedding space cannot embed images and no vision-capable "
    "chat model is configured to caption them)"
)
SKIP_PARSER_ONLY = "legacy Office format (needs the parser service; OCR_PARSING is off)"
SKIP_NO_TEXT = "document without extractable text"
SKIP_TOO_LARGE = "too large"
SKIP_UNREADABLE = "not readable as text"
SKIP_EMPTY = "empty"
SKIP_SYMLINK = "symbolic link"


def enqueue_source_sync(session, dataset_id: int):
    """One in-flight sync per dataset: the active-key unique index dedupes
    concurrent enqueues; force=True lets a new sync run after a done one."""
    return enqueue(
        session,
        "source_sync",
        dataset_id=dataset_id,
        payload={"dataset_id": dataset_id},
        key_inputs={"dataset_id": dataset_id, "kind": "source_sync"},
        force=True,
    )


def _relative_native_id(adapter, identifier: str) -> str:
    """Adapters identify items by absolute working-tree paths; the stable
    native identity is the path relative to the tree (clone-location
    independent). Push adapters use opaque keys, which pass through."""
    root = getattr(adapter, "work_tree", None) or getattr(adapter, "root_path", None)
    if root:
        root = str(root).rstrip("/") + "/"
        if identifier.startswith(root):
            return identifier[len(root):]
    return identifier


# Text formats whose YAML frontmatter is scanned for a date (ADR-064; the
# same set the legacy folder ingest scans). Everything else dates by mtime.
_FRONTMATTER_TEXT_EXTENSIONS = {".md", ".markdown", ".mdx", ".txt", ".rst", ".html", ".htm"}
_FRONTMATTER_HEAD_CHARS = 8192


def date_keys_for(settings: Optional[dict]) -> list:
    """The frontmatter date keys a dataset's ``date_frontmatter_key`` setting
    selects (ADR-064: unset = auto; "off" disables). Empty when the
    processing server's frontmatter helper is not importable."""
    try:
        from utils.frontmatter import resolve_date_keys
    except Exception:
        return []
    return resolve_date_keys((settings or {}).get("date_frontmatter_key"))


def _event_date_for(identifier: str, native_id: str, text: str, date_keys: list):
    """ADR-064 dating for a synced file: a frontmatter date when the file is
    a text format and one of ``date_keys`` carries a parseable value, else
    the file's mtime (what the legacy folder ingest records) — so a v2 live
    dataset's timeline is populated like a legacy one's."""
    ext = os.path.splitext(native_id)[1].lower()
    if date_keys and ext in _FRONTMATTER_TEXT_EXTENSIONS:
        try:
            from utils.frontmatter import frontmatter_date_string

            iso = frontmatter_date_string(text[:_FRONTMATTER_HEAD_CHARS], date_keys)
            if iso:
                return datetime.datetime.fromisoformat(iso)
        except Exception as e:  # dating never fails a sync
            logger.debug(f"v2 sync: frontmatter date for {native_id} skipped: {e}")
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(identifier))
    except OSError:
        return None


def _mime_for(native_id: str) -> str:
    """The MIME type the legacy folder ingest records as an item's ``group``
    (extension table first, then the stdlib guess)."""
    import mimetypes

    from shared.utils.file_types import get_mime_for_extension

    return (
        get_mime_for_extension(native_id)
        or mimetypes.guess_type(native_id)[0]
        or "application/octet-stream"
    )


def file_metadata(
    native_id: str,
    mime: str,
    size: int,
    parser: Optional[str] = None,
    units: Optional[int] = None,
) -> dict:
    """Per-file metadata every file-source delivery carries.

    ``group`` is the MIME type — exactly what the legacy folder ingest puts
    in the group column, so a v2 landscape colours by file type like a
    legacy one. The rest is what the legacy lane never recorded and the
    viewer can colour and filter by: ``folder`` (the file's directory
    inside the source), ``top_folder`` (its first path segment — few
    values, a good default colouring for a large tree), ``extension``,
    ``size_bytes`` (numeric), ``parser`` (how the text was read) and
    ``pages`` (PDF pages / slides / sheets). Keys without a value are left
    out, so the metadata panel lists only what applies."""
    rel = native_id.replace(os.sep, "/")
    folder = os.path.dirname(rel)
    meta = {
        "group": mime,
        "folder": folder or "/",
        "top_folder": rel.split("/", 1)[0] if "/" in rel else "/",
        "extension": os.path.splitext(rel)[1].lower() or None,
        "size_bytes": int(size),
        "parser": parser,
        "pages": units,
    }
    return {k: v for k, v in meta.items() if v is not None}


def _note_skip(skipped: Optional[dict], reason: str) -> None:
    if skipped is not None:
        skipped[reason] = skipped.get(reason, 0) + 1


def _is_symlinked(adapter, identifier: str) -> bool:
    """A file that is a symbolic link, or sits below one inside the source's
    tree, is never read: a link in a watched folder or a synced repository
    can point anywhere on the worker's disk. Checked against the adapter's
    root when it has one (``work_tree`` / ``root_path``), else the file
    alone."""
    root = getattr(adapter, "work_tree", None) or getattr(adapter, "root_path", None)
    if root:
        from git_sync import symlink_in_path

        return symlink_in_path(str(root), identifier)
    return os.path.islink(identifier)


def _read_text_file(identifier: str, native_id: str, size: int, skipped: Optional[dict]):
    if size > MAX_TEXT_BYTES:
        logger.warning(
            f"v2 sync: {native_id} is {size} bytes (> {MAX_TEXT_BYTES}); skipped"
        )
        _note_skip(skipped, SKIP_TOO_LARGE)
        return None
    try:
        with open(identifier, "rb") as f:
            raw = f.read()
        return raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        logger.warning(f"v2 sync: {native_id} not readable as text ({e}); skipped")
        _note_skip(skipped, SKIP_UNREADABLE)
        return None


def _rtf_to_text(raw: str) -> Optional[str]:
    """Plain text of an RTF document (striprtf, the legacy lane's
    converter), or None when the converter is missing or the file is
    malformed. Seam: tests may monkeypatch."""
    try:
        from striprtf.striprtf import rtf_to_text

        return rtf_to_text(raw)
    except Exception as exc:  # noqa: BLE001 — optional dependency / bad markup
        logger.debug(f"v2 sync: RTF conversion failed: {exc}")
        return None


def _read_document(identifier: str, native_id: str, size: int, skipped: Optional[dict]):
    """``ExtractedDocument`` for a PDF / DOCX / PPTX / XLSX, or None (the
    reason logged and counted). A sound document that only the parser
    service can read (``needs_parser``: a scan) is returned as it is, with
    ``text=None``, for the caller to route. Seam: tests may monkeypatch."""
    from utils.document_text import extract_document_text

    if size > MAX_DOCUMENT_BYTES:
        logger.warning(
            f"v2 sync: {native_id} is {size} bytes (> {MAX_DOCUMENT_BYTES}); skipped"
        )
        _note_skip(skipped, SKIP_TOO_LARGE)
        return None
    doc = extract_document_text(identifier, max_chars=MAX_DOCUMENT_CHARS)
    if doc.text is None and not (doc.needs_parser and _parser_enabled()):
        logger.info(f"v2 sync: {native_id} skipped: {doc.reason}")
        _note_skip(skipped, SKIP_NO_TEXT)
        return None
    return doc


def _parser_enabled() -> bool:
    """Whether files only the parser service can read are worth delivering
    (``OCR_PARSING``). Seam: tests monkeypatch."""
    from utils.document_parse import parser_enabled

    return parser_enabled()


def _file_sha256(path: str) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _raw_delivery(
    adapter, identifier: str, native_id: str, mime: str, size: int,
    units: Optional[int], skipped: Optional[dict],
) -> Optional[ItemDelivery]:
    """A file only the parser service can read (a scanned PDF, a legacy
    Office document), delivered as a ``raw_ref``: no inline text, content
    identity = the file's bytes. The per-item ``parse`` job sends it to the
    parser (``utils/document_parse.py``) — never this sync job, which would
    sit for hours on a folder of scans."""
    if size > MAX_DOCUMENT_BYTES:
        logger.warning(
            f"v2 sync: {native_id} is {size} bytes (> {MAX_DOCUMENT_BYTES}); skipped"
        )
        _note_skip(skipped, SKIP_TOO_LARGE)
        return None
    try:
        content_hash = _file_sha256(identifier)
    except OSError as e:
        logger.warning(f"v2 sync: cannot read {native_id}: {e}")
        _note_skip(skipped, SKIP_UNREADABLE)
        return None
    link = None
    try:
        link = adapter.link_for(identifier)
    except Exception:
        pass
    return ItemDelivery(
        native_id=native_id,
        raw_ref=f"file://{identifier}",
        content_hash=content_hash,
        title=os.path.basename(native_id),
        link=link,
        event_date=_event_date_for(identifier, native_id, "", []),
        metadata=file_metadata(native_id, mime, size, parser="parser-service", units=units),
        mime=mime,
    )


def _image_delivery(
    adapter, identifier: str, native_id: str, mime: str, size: int,
    skipped: Optional[dict],
) -> Optional[ItemDelivery]:
    """An image file as an image-modality item: one media part whose ref is
    the local file and whose identity is the file's bytes (an image edited
    in place is a modified item; its old vector is not reused). The embed
    step's media lane (ADR-080) embeds or captions it by what the frozen
    space can do, and ``thumbnails_v2`` draws its tile either way."""
    try:
        content_hash = _file_sha256(identifier)
    except OSError as e:
        logger.warning(f"v2 sync: cannot read {native_id}: {e}")
        _note_skip(skipped, SKIP_UNREADABLE)
        return None
    link = None
    try:
        link = adapter.link_for(identifier)
    except Exception:
        pass
    return ItemDelivery(
        native_id=native_id,
        parts=[
            ContentPart(
                field="image",
                media_ref=f"file://{identifier}",
                modality="image",
                content_hash=content_hash,
            )
        ],
        content_hash=content_hash,
        title=os.path.basename(native_id),
        link=link,
        event_date=_event_date_for(identifier, native_id, "", []),
        metadata=file_metadata(native_id, mime, size, parser="image"),
        mime=mime,
        modality="image",
    )


def _materialize_delivery(
    adapter,
    identifier: str,
    date_keys: Optional[list] = None,
    skipped: Optional[dict] = None,
    include_images: bool = True,
    image_skip_reason: str = SKIP_IMAGE,
) -> Optional[ItemDelivery]:
    """Read one changed file into a delivery.

    Text files are delivered as they are; PDF, DOCX, PPTX and XLSX files
    are delivered as their extracted text (``utils/document_text.py`` —
    in-process, no parser round trip). Scanned PDFs and legacy Office
    files are delivered as a ``raw_ref`` for the per-item ``parse`` job when
    the parser service is on (``_raw_delivery``). Every delivery carries
    the file's metadata (``file_metadata``). Image files are image items
    (``_image_delivery``) unless the dataset's ``include_images`` is off.
    Returns None for what this lane cannot read — oversized or undecodable
    files, and the parser-only formats while ``OCR_PARSING`` is off — with
    the reason counted in ``skipped`` (never silent)."""
    from utils.document_text import document_mime, needs_parser_service

    native_id = _relative_native_id(adapter, identifier)
    if _is_symlinked(adapter, identifier):
        logger.info(f"v2 sync: {native_id} skipped: {SKIP_SYMLINK}")
        _note_skip(skipped, SKIP_SYMLINK)
        return None
    # A source whose items are not plain files (Apple Mail messages,
    # ADR-082) reads them itself.
    custom = getattr(adapter, "materialize_delivery", None)
    if callable(custom):
        return custom(identifier, native_id, lambda reason: _note_skip(skipped, reason))
    try:
        size = os.path.getsize(identifier)
    except OSError as e:
        logger.warning(f"v2 sync: cannot stat {identifier}: {e}")
        _note_skip(skipped, SKIP_UNREADABLE)
        return None

    mime = _mime_for(native_id)
    parser = "text"
    units = None
    if document_mime(native_id):
        doc = _read_document(identifier, native_id, size, skipped)
        if doc is None:
            return None
        if doc.text is None:  # a scan, and the parser service is on
            return _raw_delivery(
                adapter, identifier, native_id, mime, size, doc.units, skipped
            )
        text, parser, units = doc.text, doc.parser, doc.units
    elif needs_parser_service(native_id):
        if _parser_enabled():
            return _raw_delivery(
                adapter, identifier, native_id, mime, size, None, skipped
            )
        logger.debug(f"v2 sync: {native_id} skipped: {SKIP_PARSER_ONLY}")
        _note_skip(skipped, SKIP_PARSER_ONLY)
        return None
    elif mime.startswith("image/"):
        if not include_images:
            logger.debug(f"v2 sync: {native_id} skipped: {image_skip_reason}")
            _note_skip(skipped, image_skip_reason)
            return None
        return _image_delivery(adapter, identifier, native_id, mime, size, skipped)
    else:
        text = _read_text_file(identifier, native_id, size, skipped)
        if text is None:
            return None
        if mime == "application/rtf":
            # RTF is text on disk but markup, not prose: embed what the
            # legacy lane embeds (striprtf), not the control words.
            text = _rtf_to_text(text)
            if text is None:
                logger.info(f"v2 sync: {native_id} skipped: RTF could not be converted")
                _note_skip(skipped, SKIP_NO_TEXT)
                return None
            parser = "rtf"
    if not text.strip():
        # Empty/whitespace-only files (a repo's __init__.py, py.typed, …)
        # carry nothing to embed. Delivering them would create items whose
        # parse step fails deterministically — burning its retries and, via
        # the failure cascade, erroring the whole batch. Treat as absent:
        # the caller retracts (no-op if never ingested).
        logger.info(f"v2 sync: {native_id} is empty; treated as absent")
        _note_skip(skipped, SKIP_EMPTY)
        return None

    link = None
    try:
        link = adapter.link_for(identifier)
    except Exception:
        pass
    return ItemDelivery(
        native_id=native_id,
        text=text,
        title=os.path.basename(native_id),
        link=link,
        event_date=_event_date_for(identifier, native_id, text, date_keys or []),
        metadata=file_metadata(native_id, mime, size, parser=parser, units=units),
        mime=mime,
    )


def changes_to_batch(
    adapter,
    change_set,
    date_keys: Optional[list] = None,
    skipped: Optional[dict] = None,
    include_images: bool = True,
    image_skip_reason: str = SKIP_IMAGE,
) -> Tuple[List[ItemDelivery], List[str]]:
    """Translate a LiveSourceChangeSet into (deliveries, retractions).

    ``skipped``, when given, is filled with ``{reason: count}`` for the
    changed files that produced no delivery.

    new + modified → deliveries (the modified leg is finally consumed);
    deleted → retractions; renamed (old, new) pairs → retraction of old +
    delivery of new — the engine's content-hash rescue turns pure renames
    into relinks and rename+edit into its honest decomposition.

    A CHANGED file that can no longer be materialized (grew past
    the size caps, became unreadable, lost its text, or emptied out) is RETRACTED,
    not left alone: keeping the previous version's item would serve stale
    content on the map. The same applies to ``filtered_files`` — changed
    paths the ADAPTER's own filters rejected before they ever reached us
    (git's 1MiB listing cap, extension exclusions added after ingest).
    Retraction of a never-ingested native_id is a harmless no-op in
    upsert_batch, so first-time oversized new files simply don't appear
    (nothing to retract)."""
    deliveries: List[ItemDelivery] = []
    retractions: List[str] = []
    delivered_ids: set = set()

    changed = list(change_set.new_files) + list(change_set.modified_files)
    for old_id, new_id in change_set.renamed_files or []:
        retractions.append(_relative_native_id(adapter, old_id))
        changed.append(new_id)
    for identifier in change_set.deleted_files or []:
        retractions.append(_relative_native_id(adapter, identifier))
    for identifier in getattr(change_set, "filtered_files", None) or []:
        retractions.append(_relative_native_id(adapter, identifier))

    for identifier in changed:
        d = _materialize_delivery(
            adapter, identifier, date_keys, skipped,
            include_images=include_images, image_skip_reason=image_skip_reason,
        )
        if d is None:
            # Unmaterializable change → retract so we never serve the old
            # content as if current (no-op if it was never ingested).
            retractions.append(_relative_native_id(adapter, identifier))
            continue
        if d.native_id not in delivered_ids:
            delivered_ids.add(d.native_id)
            deliveries.append(d)

    # A native_id can't be both delivered and retracted in one batch (e.g. a
    # rename whose new path is also, separately, listed as modified). The
    # delivery wins — dropping it from retractions prevents the two-pass diff
    # from retracting what we just delivered.
    retractions = [r for r in retractions if r not in delivered_ids]
    return deliveries, retractions


def _parse_event_date(value):
    if not value:
        return None
    import datetime as _dt

    if isinstance(value, _dt.datetime):
        return value
    try:
        return _dt.datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def materialized_to_batch(
    adapter, change_set, space
) -> Tuple[List[ItemDelivery], List[str], int]:
    """Translate a change set from a NON-filesystem (push) adapter via
    ``materialize_items`` into (deliveries, retractions, quarantined).

    provides_embeddings sources (ADR-053) ship each item's vector: it rides
    on the delivery (whole-chunk lane, provider never called). A vector that
    contradicts the frozen space signature quarantines the ITEM (skip +
    count), mirroring the legacy 409 — one bad item must not error the
    dataset."""
    changed_ids = list(change_set.new_files) + list(change_set.modified_files)
    retractions = [str(i) for i in change_set.deleted_files or []]
    deliveries: List[ItemDelivery] = []
    quarantined = 0

    items = asyncio.run(adapter.materialize_items(changed_ids)) if changed_ids else []
    for it in items:
        if it.deleted:
            retractions.append(it.id)
            continue
        text = (it.text or "").strip()
        if not text:
            retractions.append(it.id)
            continue
        vector = it.embedding if isinstance(it.embedding, list) and it.embedding else None
        if vector is not None and space.dims not in (0, None) and len(vector) != space.dims:
            logger.warning(
                f"v2 sync: item {it.id!r} carries a {len(vector)}-dim vector "
                f"but the space is locked to {space.dims}; quarantined"
            )
            quarantined += 1
            continue
        parts = [ContentPart(field="text", text=it.text)]
        if it.image:
            parts.append(
                ContentPart(field="image", media_ref=it.image, modality="image")
            )
        metadata = dict(it.metadata or {})
        deliveries.append(
            ItemDelivery(
                native_id=it.id,
                parts=parts,
                title=it.title,
                link=it.link,
                event_date=_parse_event_date(metadata.get("date")),
                metadata=metadata,
                vector=vector,
            )
        )
    return deliveries, retractions, quarantined


def _image_policy(space, settings: dict) -> Tuple[bool, str]:
    """``(deliver image files?, the skip reason when not)``. Image files
    become items only when they can get a vector: ``include_images`` is on
    AND the frozen space has an image lane (joint, native or caption —
    ``shared.ingest.media.space_capabilities``). Otherwise every image
    would be an item with no point on the map, and the dataset's item
    count would not match what the map draws; they are skipped with the
    reason instead, and a full re-read (/reprocess) picks them up once a
    lane exists. Seam: tests monkeypatch."""
    from shared.ingest.media import resolve_include_images, space_capabilities

    if not resolve_include_images(settings):
        return False, SKIP_IMAGE
    try:
        lane = (space_capabilities(space, settings) or {}).get("images")
    except Exception as exc:  # noqa: BLE001 — settings lookups; never fail a sync
        logger.warning(f"v2 sync: image lane lookup failed ({exc}); images skipped")
        lane = "none"
    if lane in (None, "none"):
        return False, SKIP_IMAGE_NO_LANE
    return True, SKIP_IMAGE


def _ensure_v2_source(session, dataset) -> V2Source:
    from shared.live_sources import v2_source_config

    source = (
        session.query(V2Source)
        .filter(V2Source.dataset_id == dataset.id)
        .order_by(V2Source.id)
        .first()
    )
    if source is None:
        source = V2Source(
            dataset_id=dataset.id,
            adapter_type=dataset.source_type or "folder",
            config=v2_source_config(dataset.source_type),
        )
        session.add(source)
        session.commit()
    elif "field_map" not in (source.config or {}):
        # Sources created by the live-URL door before it shared
        # ``v2_source_config`` carry no field map, so the serving layer had
        # no group column to read. Heal in place (a new dict: JSONB columns
        # do not track in-place mutation).
        source.config = {
            **(source.config or {}),
            "field_map": v2_source_config(dataset.source_type)["field_map"],
        }
        session.commit()
    return source


def sync_dataset_to_v2(session, dataset, adapter=None, full_state: bool = False) -> dict:
    """Core sync: fetch → translate → upsert → projection →
    finalize-if-initial → persist token LAST.

    ``full_state`` asks the adapter for its entire current tree (the sync
    token is withheld): what ``/reprocess`` sends, so files an earlier
    version of this lane skipped (PDFs, Office documents) and metadata it
    never recorded reach an existing dataset. Content hashes keep the
    unchanged files a no-op.

    ``adapter`` is injectable (tests construct a real GitSourceAdapter
    directly against a local repo); production resolves it through the
    registry from the dataset row."""
    if adapter is None:
        import live_sources  # noqa: F401 — registers adapter specs on import

        from shared.live_sources import build_adapter

        adapter = build_adapter(dataset)

    last_token = None if full_state else dataset.last_synced_sha
    # Adapters may expose a v2-specific fetch (``fetch_changes_v2``) with
    # at-least-once semantics — e.g. push adapters re-enumerating batches
    # newer than the token, and manifest adapters emitting a full-state
    # set on token mismatch. Legacy consumers keep calling fetch_changes,
    # whose behavior is unchanged.
    fetch = getattr(adapter, "fetch_changes_v2", None) or adapter.fetch_changes
    # A source that admits its backlog in tranches (Apple Mail: newest
    # first, then older mail) takes the next one only when nothing of this
    # dataset is still building — otherwise every 5-minute tick would pile
    # another tranche onto a queue that is hours deep.
    set_ready = getattr(adapter, "set_backfill_ready", None)
    if set_ready is not None:
        set_ready(_dataset_idle(session, dataset))
    change_set = asyncio.run(fetch(last_token))
    new_token = getattr(change_set, "sync_token", None)

    # The fetch above can run for minutes (clone, Drive listing); a DELETE
    # can land — and purge every v2 row — meanwhile. Re-check liveness on a
    # fresh row before the first write (ensure_primary_space re-creates the
    # space, _ensure_v2_source the source): writes after the purge would be
    # permanent orphans, since v2 rows carry no FK into the dataset table.
    gone = _dataset_liveness(session, dataset.id)
    if gone is not None:
        return {"skipped": gone}

    if change_set.is_empty() and not getattr(change_set, "filtered_files", None):
        # A dataset can legitimately finish EMPTY (repo with no supported
        # files): flip it to complete or the watcher never ticks it again
        # and it spins on 'processing' forever with zero diagnostics. Only
        # when no earlier batch is still draining, though — its own
        # finalize_ingest owns the flip in that case. (source_sync is
        # excluded: WE are that job when running under a worker.)
        if (dataset.status or "") != "complete":
            from shared.database.v2.models import Job as V2Job

            draining = (
                session.query(V2Job.id)
                .filter(
                    V2Job.dataset_id == dataset.id,
                    V2Job.state.in_(("queued", "running")),
                    V2Job.kind != "source_sync",
                )
                .first()
                is not None
            )
            if not draining:
                from shared.ingest.steps import _set_dataset_status

                _set_dataset_status(dataset.id, "complete")
        _persist_token(session, dataset.id, new_token)
        return {"changes": 0, "token": new_token}

    # A space that has embedded nothing yet follows the dataset's CURRENT
    # settings (heal_unfrozen): a live dataset created under a bad
    # provider/model pair recovers on its next sync once the pair is fixed
    # via PATCH /dataset/{id}/settings. A frozen space is never touched.
    space = ensure_primary_space(
        session, dataset.id, dataset.settings or {}, heal_unfrozen=True
    )
    source = _ensure_v2_source(session, dataset)

    chunk_params = None
    quarantined = 0
    skipped: dict = {}
    if getattr(adapter, "accepts_push", lambda: False)():
        # Push adapters have no filesystem: content resolves through
        # materialize_items, vectors ride the deliveries (whole-chunk lane).
        deliveries, retractions, quarantined = materialized_to_batch(
            adapter, change_set, space
        )
        chunk_params = {"strategy": "whole"}
    else:
        date_keys = date_keys_for(dataset.settings)
        # Reading a large tree (document text extraction included) can take
        # minutes; end the open transaction first so the connection is not
        # left idle-in-transaction for Postgres to close under us.
        session.commit()
        include_images, image_skip_reason = _image_policy(space, dataset.settings or {})
        deliveries, retractions = changes_to_batch(
            adapter, change_set, date_keys, skipped,
            include_images=include_images, image_skip_reason=image_skip_reason,
        )
        if skipped:
            logger.info(
                f"v2 sync[{dataset.id}]: {sum(skipped.values())} changed file(s) "
                "produced no item — "
                + ", ".join(f"{n} {reason}" for reason, n in sorted(skipped.items()))
            )

    # A full-state change set (initial sync / unknown base SHA) enumerates
    # the source's entire current tree — reconcile as a snapshot so items
    # whose files vanished while we weren't diffing get retracted instead of
    # ghosting on the map. Deltas stay deltas.
    snapshot = bool(getattr(change_set, "full_state", False))

    result = upsert_batch(
        session,
        source,
        deliveries,
        space.id,
        snapshot=snapshot,
        retractions=retractions,
        chunk_params=chunk_params,
    )

    if full_state and chunk_params is None:
        # An explicit full re-read (/reprocess) also retries the items that
        # ended without a vector — a scan parsed while the parser service
        # was down, an embed that failed: their content keys read "done",
        # so only a forced re-enqueue recomputes. (File sources only: a
        # push source's items carry their own vectors and chunk strategy.)
        from shared.ingest.engine import heal_missing_embeddings

        heal_missing_embeddings(session, dataset.id, space.id, deliveries, result)

    # Scheduling state is RECONCILED, not derived from this run's diff
    # alone: a retried sync re-delivers content that hashes unchanged
    # (result.jobs == []), but the previous attempt's item jobs may still
    # be queued/running — the projection and finalize must gate on those
    # too, or a retry marks the dataset complete while its first attempt's
    # DAG is still embedding (and no projection is ever fitted). The
    # finalize (enqueued while status != 'complete') flips the dataset so
    # the watcher starts ticking it.
    from shared.ingest.engine import schedule_batch_followups

    schedule_batch_followups(
        session,
        dataset.id,
        space.id,
        result,
        batch_label=new_token or "initial",
        dataset_status=dataset.status,
        dataset_settings=dataset.settings or {},
    )

    # Stream drift trigger (spec §5.2): when the promoted layout was
    # fitted over a shrinking share of today's items, build (don't
    # promote — D26) the next generation, with the topic rebuild bundled
    # (D23). Cheap count comparison; no-op most ticks.
    from shared.analysis import maybe_enqueue_drift_refit

    maybe_enqueue_drift_refit(
        session, dataset.id, space.id, dataset.settings or {}
    )

    # At-least-once: the token advances only now, after the upsert commit.
    _persist_token(session, dataset.id, new_token)
    return {
        "created": len(result.created),
        "modified": len(result.modified),
        "renamed": len(result.renamed),
        "retracted": len(result.retracted),
        "unchanged": len(result.unchanged),
        "refreshed": len(result.refreshed),
        "quarantined": quarantined,
        "skipped_files": skipped,
        "token": new_token,
        **_backfill_result(adapter),
    }


def _backfill_result(adapter) -> dict:
    status = getattr(adapter, "backfill_status", None)
    if status is None:
        return {}
    try:
        return {"backfill": status()}
    except Exception:
        return {}


def _dataset_idle(session, dataset) -> bool:
    """Complete, with no job queued or running besides the sync asking."""
    if (dataset.status or "") != "complete":
        return False
    from shared.database.v2.models import Job as V2Job

    return (
        session.query(V2Job.id)
        .filter(
            V2Job.dataset_id == dataset.id,
            V2Job.state.in_(("queued", "running")),
            V2Job.kind != "source_sync",
        )
        .first()
        is None
    )


def _dataset_liveness(session, dataset_id: int) -> Optional[str]:
    """Is a DELETE racing us? Returns 'dataset deleted' / 'dataset deleting'
    when the legacy row is gone or marked by DELETE /dataset/{id}, else None.
    Fails open on any query error (a transient DB hiccup must not kill a
    sync; tests run against a stub legacy table without a status column).
    Seam: tests may monkeypatch this like ``_persist_token``."""
    from shared.database.database import Dataset

    try:
        row = (
            session.query(Dataset.status)
            .filter(Dataset.id == dataset_id)
            .first()
        )
    except Exception:
        session.rollback()  # a failed statement aborts the transaction
        return None
    if row is None:
        return "dataset deleted"
    if (row[0] or "") == "deleting":
        return "dataset deleting"
    return None


def _persist_token(session, dataset_id: int, token: Optional[str]) -> None:
    if not token:
        return
    import datetime as _dt

    from shared.database.database import Dataset

    ds = session.query(Dataset).filter(Dataset.id == dataset_id).first()
    if ds is not None:
        ds.last_synced_sha = token
        ds.last_synced_at = _dt.datetime.utcnow()
        session.commit()


@step("source_sync")
def source_sync(session, payload: dict) -> dict:
    from shared.database.database import Dataset

    dataset = session.query(Dataset).filter(Dataset.id == payload["dataset_id"]).first()
    if dataset is None:
        return {"skipped": "dataset deleted"}
    if (dataset.status or "") == "deleting":
        # DELETE /dataset/{id} marks 'deleting' before it purges; syncing now
        # would race the purge and re-create orphan v2 rows.
        return {"skipped": "dataset deleting"}
    # Conversation threads (shared/analysis/threads.py) are recomputed from
    # what the dataset already holds, so they are scheduled BEFORE the fetch
    # — while the dataset is idle, ahead of a backfill tranche that would
    # keep it busy for hours — and for a paused dataset too.
    _schedule_threads(session, dataset)
    if dataset.sync_paused and not payload.get("manual"):
        # ADR-059: pause stops AUTOMATIC syncs only. /reprocess enqueues
        # with manual=True — the documented owner override.
        return {"skipped": "sync paused"}
    result = sync_dataset_to_v2(
        session, dataset, full_state=bool(payload.get("full_state"))
    )
    if isinstance(result, dict) and result.get("refreshed"):
        # Refreshed metadata (a full re-read that added ``thread_ref``)
        # changes the grouping without changing the items' stamp.
        _schedule_threads(session, dataset, refreshed=True)
    return result


def _schedule_threads(session, dataset, refreshed: bool = False) -> None:
    """Enqueue ``thread_trajectories`` when due. Never fails the sync."""
    try:
        from shared.analysis.threads import (
            maybe_enqueue_thread_trajectories, threads_enabled,
        )

        if not threads_enabled(dataset):
            return
        session.refresh(dataset)
        maybe_enqueue_thread_trajectories(
            session, dataset, idle=_dataset_idle(session, dataset), refreshed=refreshed
        )
        session.commit()
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        logger.warning(f"threads[{dataset.id}]: could not schedule ({exc})")
