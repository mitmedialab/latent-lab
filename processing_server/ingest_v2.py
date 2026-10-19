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

# Text files larger than this are skipped this phase (the binary/parser
# lane mounts at the parse step later).
MAX_TEXT_BYTES = int(os.getenv("LATENTLAB_V2_MAX_TEXT_BYTES", str(2 * 1024 * 1024)))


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


def _materialize_delivery(
    adapter, identifier: str, date_keys: Optional[list] = None
) -> Optional[ItemDelivery]:
    """Read one changed file into a delivery. Returns None for binary /
    oversized / unreadable files (logged, never silent)."""
    native_id = _relative_native_id(adapter, identifier)
    try:
        size = os.path.getsize(identifier)
    except OSError as e:
        logger.warning(f"v2 sync: cannot stat {identifier}: {e}")
        return None
    if size > MAX_TEXT_BYTES:
        logger.warning(
            f"v2 sync: {native_id} is {size} bytes (> {MAX_TEXT_BYTES}); "
            "skipped until the binary lane lands"
        )
        return None
    try:
        with open(identifier, "rb") as f:
            raw = f.read()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        logger.warning(f"v2 sync: {native_id} not readable as text ({e}); skipped")
        return None
    if not text.strip():
        # Empty/whitespace-only files (a repo's __init__.py, py.typed, …)
        # carry nothing to embed. Delivering them would create items whose
        # parse step fails deterministically — burning its retries and, via
        # the failure cascade, erroring the whole batch. Treat as absent:
        # the caller retracts (no-op if never ingested).
        logger.info(f"v2 sync: {native_id} is empty; treated as absent")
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
    )


def changes_to_batch(
    adapter, change_set, date_keys: Optional[list] = None
) -> Tuple[List[ItemDelivery], List[str]]:
    """Translate a LiveSourceChangeSet into (deliveries, retractions).

    new + modified → deliveries (the modified leg is finally consumed);
    deleted → retractions; renamed (old, new) pairs → retraction of old +
    delivery of new — the engine's content-hash rescue turns pure renames
    into relinks and rename+edit into its honest decomposition.

    A CHANGED file that can no longer be materialized (grew past
    MAX_TEXT_BYTES, became binary/unreadable, or emptied out) is RETRACTED,
    not left alone: keeping the previous version's item would serve stale
    content on the map. The same applies to ``filtered_files`` — changed
    paths the ADAPTER's own filters rejected before they ever reached us
    (git's 1MiB listing cap, extension exclusions added after ingest).
    Retraction of a never-ingested native_id is a harmless no-op in
    upsert_batch, so first-time oversized new files simply don't appear
    (nothing to retract). When the binary lane lands, such items come back
    through the normal delivery path."""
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
        d = _materialize_delivery(adapter, identifier, date_keys)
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


def _ensure_v2_source(session, dataset) -> V2Source:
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
            # field_map.group: live-source items carry their grouping key in
            # metadata["group"] (push streams set subreddit/source there);
            # the serving layer's group column resolves through this map.
            config={
                "source_type": dataset.source_type,
                "field_map": {"group": "group"},
            },
        )
        session.add(source)
        session.commit()
    return source


def sync_dataset_to_v2(session, dataset, adapter=None) -> dict:
    """Core sync: fetch → translate → upsert → projection →
    finalize-if-initial → persist token LAST.

    ``adapter`` is injectable (tests construct a real GitSourceAdapter
    directly against a local repo); production resolves it through the
    registry from the dataset row."""
    if adapter is None:
        import live_sources  # noqa: F401 — registers adapter specs on import

        from shared.live_sources import build_adapter

        adapter = build_adapter(dataset)

    last_token = dataset.last_synced_sha
    # Adapters may expose a v2-specific fetch (``fetch_changes_v2``) with
    # at-least-once semantics — e.g. push adapters re-enumerating batches
    # newer than the token, and manifest adapters emitting a full-state
    # set on token mismatch. Legacy consumers keep calling fetch_changes,
    # whose behavior is unchanged.
    fetch = getattr(adapter, "fetch_changes_v2", None) or adapter.fetch_changes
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
    if getattr(adapter, "accepts_push", lambda: False)():
        # Push adapters have no filesystem: content resolves through
        # materialize_items, vectors ride the deliveries (whole-chunk lane).
        deliveries, retractions, quarantined = materialized_to_batch(
            adapter, change_set, space
        )
        chunk_params = {"strategy": "whole"}
    else:
        deliveries, retractions = changes_to_batch(
            adapter, change_set, date_keys_for(dataset.settings)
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
        "quarantined": quarantined,
        "token": new_token,
    }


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
    if dataset.sync_paused and not payload.get("manual"):
        # ADR-059: pause stops AUTOMATIC syncs only. /reprocess enqueues
        # with manual=True — the documented owner override.
        return {"skipped": "sync paused"}
    return sync_dataset_to_v2(session, dataset)
