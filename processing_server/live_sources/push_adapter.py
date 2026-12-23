"""Push-mode source adapter (ADR-053).

Receives signed HTTP-push batches of pre-embedded items, persists them
to disk, and feeds them through the standard `LiveSourceWatcher` →
`process_queue` machinery. Each partner user maps to an independent
LatentLab dataset.

Storage:
    ${LIVE_SOURCES_PATH:-/var/lib/latentlab/sources}/push/<dataset_id>/
        pending/   <batch_id>.jsonl    received, awaiting processing
        processed/ <batch_id>.jsonl    processed (kept forever for replay)

Each line in a batch JSONL is one item exactly as the partner sent it (we
preserve the original field names so re-ingestion / debugging stays
faithful). Materialisation maps the partner's fields → LiveSourceItem on the
fly when the pipeline asks for content.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import hashlib
import json
import os
import shutil
import time
import uuid
from typing import Optional

from shared.live_sources import (
    LiveSourceChangeSet,
    LiveSourceItem,
    public_http_link,
    push_source_path,
)
from shared.utils.logging import get_logger

logger = get_logger()


class PushIngestError(ValueError):
    """Raised when an incoming batch fails validation."""


class PushSourceAdapter:
    source_type = "push"

    def __init__(self, dataset_id: int) -> None:
        self.dataset_id = dataset_id
        self.root = push_source_path(self.source_type, dataset_id)
        self.pending_dir = os.path.join(self.root, "pending")
        self.processed_dir = os.path.join(self.root, "processed")
        # Used by the LiveSourceWatcher; for a push source the "work tree" is
        # just the dataset's pending+processed root. Pipeline reads via
        # `materialize_items`, so the value is informational.
        self.work_tree = self.root
        self._lock = asyncio.Lock()

    # ---- Registry hook ------------------------------------------------

    @classmethod
    def from_dataset(cls, dataset, **overrides) -> "PushSourceAdapter":
        return cls(dataset_id=dataset.id)

    # ---- LiveSourceAdapter --------------------------------------------

    async def ensure_ready(self) -> str:
        """Create the on-disk batch directories. Idempotent."""
        os.makedirs(self.pending_dir, exist_ok=True)
        os.makedirs(self.processed_dir, exist_ok=True)
        return self.root

    async def fetch_changes(self, last_sync_token: Optional[str]) -> LiveSourceChangeSet:
        """Drain `pending/` into a single coalesced change set.

        Items across all pending batches are deduped by their
        adapter-defined id (the partner's `dedupKey`). The newer occurrence
        wins. After staging, the pending JSONLs are moved to
        `processed/` atomically.
        """
        async with self._lock:
            await self.ensure_ready()
            # Sort by mtime (arrival order). Filename alone isn't safe:
            # two batches written in the same millisecond would otherwise
            # sort by their random uuid suffix, making merge order
            # non-deterministic.
            entries = [
                f for f in os.listdir(self.pending_dir) if f.endswith(".jsonl")
            ]
            batches = sorted(
                entries,
                key=lambda f: (
                    os.path.getmtime(os.path.join(self.pending_dir, f)),
                    f,
                ),
            )
            if not batches:
                # No pending work; report the last token we have so the
                # watcher's "no-op" branch fires.
                return LiveSourceChangeSet(sync_token=last_sync_token)

            # Coalesce items across pending batches by merging
            # field-wise, so soft-delete-only rows overlay rather than
            # clobbering full records that may live in earlier batches.
            by_id: dict[str, dict] = {}
            for batch in batches:
                path = os.path.join(self.pending_dir, batch)
                try:
                    with open(path, "r") as f:
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            row = json.loads(line)
                            key = row.get("dedupKey") or row.get("_id")
                            if not key:
                                continue
                            existing = by_id.get(key)
                            if existing is None:
                                by_id[key] = dict(row)
                            else:
                                merged = dict(existing)
                                merged.update(row)
                                by_id[key] = merged
                except Exception as e:
                    logger.error(
                        f"push[{self.dataset_id}]: failed to read batch {batch}: {e}"
                    )

            new_files: list[str] = []
            modified_files: list[str] = []
            deleted_files: list[str] = []

            # Look up which ids are already in DB so we can split
            # new vs modified accurately. Cheap query: just identifiers.
            try:
                from shared.database import get_database, Object
                with next(get_database()) as session:
                    rows = session.query(Object.identifier).filter(
                        Object.dataset_id == self.dataset_id
                    ).all()
                    existing_ids = {r[0] for r in rows if r[0]}
            except Exception as e:
                logger.warning(
                    f"push[{self.dataset_id}]: dataset id lookup failed ({e}); "
                    f"treating all items as new"
                )
                existing_ids = set()

            for key, row in by_id.items():
                # The partner explicitly marks retractions via `activeCollected: false`.
                if row.get("activeCollected") is False:
                    deleted_files.append(key)
                elif key in existing_ids:
                    modified_files.append(key)
                else:
                    new_files.append(key)

            # Latest batch_id becomes the new sync token. Batch ids are
            # sortable (timestamped uuid prefix) so the last filename wins.
            new_token = batches[-1].removesuffix(".jsonl")

            # Persist materialised content for the duration of one
            # processing cycle by atomically moving each pending batch
            # to processed/. The pipeline calls back into
            # `materialize_items` while still holding the change set, so
            # we want the JSONL accessible — keep it in `processed/`,
            # which materialize_items also scans.
            for batch in batches:
                src = os.path.join(self.pending_dir, batch)
                dst = os.path.join(self.processed_dir, batch)
                try:
                    os.replace(src, dst)
                except Exception as e:
                    logger.error(
                        f"push[{self.dataset_id}]: failed to move {batch} to processed/: {e}"
                    )

            cs = LiveSourceChangeSet(
                new_files=new_files,
                modified_files=modified_files,
                deleted_files=deleted_files,
                sync_token=new_token,
            )
            logger.info(
                f"push[{self.dataset_id}]: drained {len(batches)} batch(es) "
                f"new={len(new_files)} mod={len(modified_files)} del={len(deleted_files)}"
            )
            return cs

    async def fetch_changes_v2(
        self, last_sync_token: Optional[str]
    ) -> LiveSourceChangeSet:
        """v2-engine fetch with AT-LEAST-ONCE semantics.

        ``fetch_changes`` (legacy) enumerates only ``pending/`` and moves it
        to ``processed/`` — a crash between that move and the DB commit
        loses the batch forever, because the retry sees an empty pending
        dir. Here the change set is derived from EVERY batch strictly newer
        than the caller's sync token (pending gets moved first, then
        processed is enumerated), so an unacknowledged batch re-delivers
        until the token — persisted only after the upsert commits —
        advances past it. Content hashes make re-delivery a no-op.

        Batch ids are ``<unix_ms>-<suffix>`` (ingest_batch normalizes
        foreign ids to this shape), so lexicographic comparison equals
        arrival order."""
        async with self._lock:
            await self.ensure_ready()
            for fname in sorted(
                f for f in os.listdir(self.pending_dir) if f.endswith(".jsonl")
            ):
                try:
                    os.replace(
                        os.path.join(self.pending_dir, fname),
                        os.path.join(self.processed_dir, fname),
                    )
                except Exception as e:
                    logger.error(
                        f"push[{self.dataset_id}]: failed to move {fname}: {e}"
                    )

            batches = sorted(
                f.removesuffix(".jsonl")
                for f in os.listdir(self.processed_dir)
                if f.endswith(".jsonl")
            )
            newer = [
                b for b in batches
                if last_sync_token is None or b > last_sync_token
            ]
            if not newer:
                return LiveSourceChangeSet(sync_token=last_sync_token)

            by_id: dict[str, dict] = {}
            for batch in newer:
                path = os.path.join(self.processed_dir, f"{batch}.jsonl")
                try:
                    with open(path) as f:
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            row = json.loads(line)
                            key = row.get("dedupKey") or row.get("_id")
                            if not key:
                                continue
                            existing = by_id.get(key)
                            if existing is None:
                                by_id[key] = dict(row)
                            else:
                                merged = dict(existing)
                                merged.update(row)
                                by_id[key] = merged
                except Exception as e:
                    logger.error(
                        f"push[{self.dataset_id}]: failed reading {path}: {e}"
                    )

            new_files: list[str] = []
            deleted_files: list[str] = []
            for key, row in by_id.items():
                if row.get("activeCollected") is False:
                    deleted_files.append(key)
                else:
                    # new-vs-modified doesn't matter to the v2 diff (it
                    # resolves by native id + content hash) — everything
                    # non-deleted goes on the new leg.
                    new_files.append(key)

            cs = LiveSourceChangeSet(
                new_files=new_files,
                deleted_files=deleted_files,
                sync_token=newer[-1],
            )
            logger.info(
                f"push[{self.dataset_id}]: v2 fetch — {len(newer)} batch(es) "
                f"since {last_sync_token!r}: items={len(new_files)} "
                f"deleted={len(deleted_files)}"
            )
            return cs

    async def current_sync_token(self) -> Optional[str]:
        """Return the most recent batch id we've seen (pending or processed)."""
        await self.ensure_ready()
        candidates: list[str] = []
        for d in (self.pending_dir, self.processed_dir):
            try:
                candidates.extend(
                    f.removesuffix(".jsonl")
                    for f in os.listdir(d)
                    if f.endswith(".jsonl")
                )
            except FileNotFoundError:
                continue
        if not candidates:
            return None
        return sorted(candidates)[-1]

    def link_for(self, item_id: str) -> Optional[str]:
        """Return the partner's original `url` for the item, if we have it cached.

        The map UI links straight back to the source post (Reddit URL,
        etc.). We resolve by scanning `processed/` JSONLs lazily — this
        is only called per object during ingest, not in any hot path.
        """
        try:
            row = self._lookup_item(item_id)
        except Exception:
            return None
        return public_http_link(row.get("url")) if row else None

    async def materialize_items(self, item_ids: list[str]) -> list[LiveSourceItem]:
        """Translate adapter-private payloads into canonical LiveSourceItems."""
        items: list[LiveSourceItem] = []
        cache = self._scan_all_batches()
        for iid in item_ids:
            row = cache.get(iid)
            if row is None:
                logger.warning(
                    f"push[{self.dataset_id}]: no cached payload for id {iid!r}"
                )
                continue
            items.append(self._row_to_item(row))
        return items

    def accepts_push(self) -> bool:
        return True

    async def ingest_batch(self, payload: dict) -> str:
        """Validate + persist a pushed batch. Returns its assigned batch_id.

        The batch_id is monotonic (`<unix_ms>-<short_uuid>`) so file
        listings sort newest-last and the most recent token always wins.
        """
        await self.ensure_ready()

        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise PushIngestError("payload.items must be a non-empty list")

        # Normalise: every item must have a stable id
        for it in items:
            if not isinstance(it, dict):
                raise PushIngestError("every item must be an object")
            if not (it.get("dedupKey") or it.get("_id")):
                raise PushIngestError("every item must carry dedupKey or _id")

        provided_id = payload.get("batch_id")
        batch_id = provided_id or self._generate_batch_id()
        # Normalise filename: numeric prefix only at start so sort works.
        if provided_id and not provided_id[:13].isdigit():
            batch_id = f"{int(time.time() * 1000)}-{provided_id}"

        path = os.path.join(self.pending_dir, f"{batch_id}.jsonl")
        # Idempotency: if we've already received this exact batch (same
        # id), don't double-write.
        if os.path.exists(path) or os.path.exists(
            os.path.join(self.processed_dir, f"{batch_id}.jsonl")
        ):
            logger.info(
                f"push[{self.dataset_id}]: batch {batch_id} already received"
            )
            return batch_id

        # Atomic write: stage to .tmp, then rename into pending/.
        tmp_path = path + ".tmp"
        with open(tmp_path, "w") as f:
            for it in items:
                f.write(json.dumps(it, separators=(",", ":")) + "\n")
        os.replace(tmp_path, path)
        logger.info(
            f"push[{self.dataset_id}]: queued batch {batch_id} ({len(items)} items)"
        )
        return batch_id

    def cleanup(self) -> None:
        """Drop everything under this dataset's source root.

        Called when the dataset is deleted. The `processed/` archive is
        intentionally erased here too — keeping batches forever is a
        per-dataset choice, but a deleted dataset shouldn't keep paying
        for storage.
        """
        if os.path.isdir(self.root):
            shutil.rmtree(self.root, ignore_errors=True)
            logger.info(f"push[{self.dataset_id}]: removed {self.root}")

    # ---- Internals ----------------------------------------------------

    def _generate_batch_id(self) -> str:
        millis = int(time.time() * 1000)
        return f"{millis}-{uuid.uuid4().hex[:8]}"

    def _scan_all_batches(self) -> dict[str, dict]:
        """Read every JSONL under pending+processed; return id → merged row.

        Later batches *merge over* earlier (per-field), not replace, so
        a soft-delete batch carrying only ``{dedupKey, activeCollected:
        false}`` overlays the deletion bit on top of the prior full
        record without losing title/text/embedding/etc.
        """
        out: dict[str, dict] = {}
        for d in (self.processed_dir, self.pending_dir):
            if not os.path.isdir(d):
                continue
            entries = [f for f in os.listdir(d) if f.endswith(".jsonl")]
            # Sort by mtime so merge order is deterministic regardless
            # of filename collisions in the same millisecond.
            entries.sort(key=lambda f: (os.path.getmtime(os.path.join(d, f)), f))
            for fname in entries:
                path = os.path.join(d, fname)
                try:
                    with open(path) as f:
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            row = json.loads(line)
                            key = row.get("dedupKey") or row.get("_id")
                            if not key:
                                continue
                            existing = out.get(key)
                            if existing is None:
                                out[key] = dict(row)
                            else:
                                merged = dict(existing)
                                merged.update(row)
                                out[key] = merged
                except Exception as e:
                    logger.warning(
                        f"push[{self.dataset_id}]: failed reading {path}: {e}"
                    )
        return out

    def _lookup_item(self, item_id: str) -> Optional[dict]:
        return self._scan_all_batches().get(item_id)

    def _row_to_item(self, row: dict) -> LiveSourceItem:
        """Map the partner's raw payload shape onto a LiveSourceItem.

        Payload-specific knowledge lives here and nowhere else — the
        rest of the system sees only LiveSourceItems.
        """
        key = row.get("dedupKey") or row.get("_id") or ""
        text = row.get("text") or ""
        title = (row.get("sourceData") or {}).get("title") or text[:80] or key

        # Image: take the first image-typed media entry.
        image_url = None
        for media in row.get("media") or []:
            if isinstance(media, dict) and media.get("type") == "image":
                image_url = media.get("thumbnailUrl") or media.get("url")
                if image_url:
                    break

        # Date: prefer createdAt, fall back to _creationTime, then now.
        created_ms = row.get("createdAt") or row.get("_creationTime")
        if isinstance(created_ms, (int, float)):
            try:
                date_iso = _dt.datetime.utcfromtimestamp(created_ms / 1000).isoformat()
            except (ValueError, OSError):
                date_iso = None
        else:
            date_iso = None

        # Group: prefer subreddit / source for cluster-by-source colouring.
        author_meta = row.get("authorMetadata") or {}
        group = (
            author_meta.get("subredditPrefixed")
            or row.get("source")
            or "push"
        )

        embedding = row.get("embedding")
        if not (isinstance(embedding, list) and embedding):
            embedding = None

        return LiveSourceItem(
            id=key,
            title=title,
            text=text,
            # Only an http(s) URL from the payload becomes the item's link;
            # a file:// or other scheme a partner sends is dropped (the row
            # is kept) — the viewer opens links and workers never read them.
            link=public_http_link(row.get("url")),
            image=image_url,
            embedding=embedding,
            metadata={
                "date": date_iso,
                "group": group,
                "embeddingModel": row.get("embeddingModel"),
                "embeddingDimensions": row.get("embeddingDimensions"),
                "engagementLikes": row.get("engagementLikes"),
                "engagementReplies": row.get("engagementReplies"),
                "platformId": row.get("platformId"),
                "source": row.get("source"),
            },
            deleted=row.get("activeCollected") is False,
        )

    # ---- Hashing helpers used by tests --------------------------------

    @staticmethod
    def hmac_signature(secret: str, body: bytes) -> str:
        import hmac as _hmac
        return (
            "sha256="
            + _hmac.new(
                secret.encode("utf-8"), body, hashlib.sha256
            ).hexdigest()
        )
