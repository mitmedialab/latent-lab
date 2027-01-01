#!/usr/bin/env python3
"""
Processing Server - Main Entry Point

This is the main entry point for the LatentLab processing server. It handles:
- WebSocket communication with the app server
- Dataset processing and analysis
- File monitoring and management
- Parallel processing coordination

The server operates in a multi-threaded environment with separate threads for:
- WebSocket communication
- File watching
- Processing queue management
"""

import os
import json
import asyncio
import hashlib
from datetime import datetime
from time import time

import websockets
from dotenv import load_dotenv
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from fastapi import FastAPI, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import text
import uvicorn

# Load environment variables
load_dotenv()

# Import shared logging system
from shared.utils.logging import get_logger

# Initialize main logger
logger = get_logger()


def _is_v2_engine_dataset(dataset) -> bool:
    """Backend-redesign opt-in (ADR-069): v2 datasets are processed by the
    job-queue DAG; every legacy dispatch leg must skip them."""
    return ((getattr(dataset, "settings", None) or {}).get("engine")) == "v2"

# Suppress httpx INFO level logs to reduce noise
import logging
logging.getLogger("httpx").setLevel(logging.WARNING)

from shared.database import get_database, DatasetTable, Object, Dataset
from shared.ai_client import get_ai_client
from shared.live_sources import build_adapter, working_tree_path
from parallel_processor import initialize_parallel_processor, get_parallel_processor
from process_exit import arm_exit_watchdog, exit_for_restart, supervisor_restarts
from dataset_processor import file_deletion, process_reducer
from utils.live_dispatch import decrypt_suppressed, file_change_notice, files_to_ingest
from utils.control_auth import log_control_route_policy, require_internal_token
from utils.clustering import run_kmeans_clustering, run_all_clustering
from utils.data import is_supported_extension
from utils.database import update_object_title_in_database, update_cluster_topic_for_reduced_objects, update_kmeans_cluster_assignments
# Importing live_sources eagerly makes adapter import errors surface at
# startup, and ensures the registry-resolved impl path matches the
# package layout used in tests.
import live_sources  # noqa: F401


# Module-level reference so the HTTP endpoint can access the watcher
_multi_watcher: "MultiWatcher | None" = None


def print_object(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            logger.debug(f"{key}: {value}")
    elif isinstance(obj, list):
        for item in obj:
            logger.debug(str(item))
    else:
        logger.debug(str(obj))


# handler for folderpath changes
class Handler(FileSystemEventHandler):
    def __init__(self, dataset_id):
        self.dataset_id = dataset_id
        self.new_files = []
        self.deleted_files = []
        self.modified_files = []
        self.renamed_files = []
        self.file_hashes = {}
        self.attempted_files = set()  # Files submitted for processing (persists across get_changes)
        self.logger = logger

    def hash_file(self, file_path):
        hasher = hashlib.md5()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                chunk = chunk.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                hasher.update(chunk)
        return hasher.hexdigest()

    def is_temporary_file(self, file_path):
        return file_path.endswith(".DS_Store") or ".sb-" in file_path

    def is_processable_file(self, file_path):
        """File is not a temp/system file AND has a supported extension."""
        if self.is_temporary_file(file_path):
            return False
        return is_supported_extension(file_path)

    def on_created(self, event):
        try:
            if not event.is_directory and self.is_processable_file(event.src_path):
                if event.src_path not in self.new_files:
                    self.new_files.append(event.src_path)
                    try:
                        self.file_hashes[event.src_path] = self.hash_file(event.src_path)
                    except Exception:
                        pass  # File may still be writing
                    self.logger.info(f"New file detected (dataset {self.dataset_id}): {event.src_path}")
        except Exception as e:
            self.logger.error(f"Error in on_created handler (dataset {self.dataset_id}): {e}")

    def on_deleted(self, event):
        try:
            if not event.is_directory and self.is_processable_file(event.src_path):
                if event.src_path not in self.deleted_files:
                    self.deleted_files.append(event.src_path)
                    self.file_hashes.pop(event.src_path, None)
                    self.logger.info(f"File deleted (dataset {self.dataset_id}): {event.src_path}")
        except Exception as e:
            self.logger.error(f"Error in on_deleted handler (dataset {self.dataset_id}): {e}")

    def on_modified(self, event):
        try:
            if not event.is_directory and self.is_processable_file(event.src_path):
                try:
                    new_hash = self.hash_file(event.src_path)
                    old_hash = self.file_hashes.get(event.src_path)
                    if new_hash != old_hash:
                        if event.src_path not in self.modified_files:
                            self.modified_files.append(event.src_path)
                            self.logger.info(f"File modified (dataset {self.dataset_id}): {event.src_path}")
                        self.file_hashes[event.src_path] = new_hash
                except FileNotFoundError:
                    self.logger.debug(f"File not found during modification check (dataset {self.dataset_id}): {event.src_path}")
        except Exception as e:
            self.logger.error(f"Error in on_modified handler (dataset {self.dataset_id}): {e}")

    def on_moved(self, event):
        try:
            if (
                not event.is_directory
                and self.is_processable_file(event.src_path)
                and self.is_processable_file(event.dest_path)
            ):
                if (event.src_path, event.dest_path) not in self.renamed_files:
                    self.renamed_files.append((event.src_path, event.dest_path))
                    self.file_hashes[event.dest_path] = self.file_hashes.pop(
                        event.src_path, None
                    )
                    self.logger.info(f"File renamed (dataset {self.dataset_id}): {event.src_path} -> {event.dest_path}")
        except Exception as e:
            self.logger.error(f"Error in on_moved handler (dataset {self.dataset_id}): {e}")

    def get_changes(self):
        changes = {
            "new_files": self.new_files,
            "deleted_files": self.deleted_files,
            "modified_files": self.modified_files,
            "renamed_files": self.renamed_files,
        }
        # Track submitted files so reconciliation won't re-detect them
        self.attempted_files.update(self.new_files)
        # Clear the lists after returning the changes
        self.new_files = []
        self.deleted_files = []
        self.modified_files = []
        self.renamed_files = []
        return changes


# watcher for folderpath changes
class Watcher:
    def __init__(self, folder_path, dataset_id):
        self.folder_path = folder_path
        self.dataset_id = dataset_id
        self.handler = Handler(dataset_id)
        self.observer = Observer()
        self.logger = logger

    def start(self):
        # Check if the folder path exists before trying to watch it
        if not os.path.exists(self.folder_path):
            self.logger.warning(f"Live folder path not found (dataset {self.dataset_id}): {self.folder_path}")
            self.logger.info(f"Please ensure the folder path is accessible: {self.folder_path}")
            return False
        
        try:
            self.observer.schedule(self.handler, self.folder_path, recursive=True)
            self.observer.start()
            self.logger.info(f"Started watching folder (dataset {self.dataset_id}): {self.folder_path}")
            return True
        except Exception as e:
            self.logger.error(f"Failed to start watcher for dataset {self.dataset_id} ({self.folder_path}): {str(e)}")
            return False

    def stop(self):
        if hasattr(self, 'observer') and self.observer.is_alive():
            self.observer.stop()
            self.observer.join()
            self.logger.info(f"Stopped folder watcher for dataset {self.dataset_id}")

    def get_changes(self):
        return self.handler.get_changes()


# Watcher for URL-sourced live folder datasets (any source_type).
# Mirrors the `Watcher` interface (`start`, `stop`, `get_changes`,
# `folder_path`) so MultiWatcher can hold mixed watcher types in the
# same dict. Polymorphic over `LiveSourceAdapter` — see ADR-052.
class LiveSourceWatcher:
    def __init__(self, dataset_id: int, adapter):
        self.dataset_id = dataset_id
        self.adapter = adapter
        # `folder_path` is the on-disk root the ingestion code reads.
        # For adapters that don't materialise files on disk (e.g.
        # http_json) this can be an empty string and the adapter is
        # responsible for satisfying ingest in another way.
        self.folder_path = getattr(adapter, "work_tree", "")
        # Buffer for changes emitted by sync ticks; drained by get_changes().
        self.new_files: list[str] = []
        self.deleted_files: list[str] = []
        self.modified_files: list[str] = []
        self.renamed_files: list[tuple[str, str]] = []
        self.attempted_files: set[str] = set()
        self.last_sync_token: str | None = None
        # Set to True when the next loop iteration should run a sync
        # immediately (used by webhook handler).
        self.sync_due = False
        # True while a background sync tick is in flight for this watcher.
        # Prevents the main loop (which iterates every few seconds) from
        # launching overlapping ticks for a slow adapter — last_synced_at
        # only advances once a tick completes, so `due_by_time` stays true
        # for the whole run.
        self.syncing = False
        self.logger = logger

    def start(self) -> bool:
        # Setup happens lazily on first sync tick so we don't block the
        # main loop here.
        return True

    def stop(self):
        # Local state (work tree, caches) is intentionally NOT removed
        # here — the caller (`remove_watcher`) decides whether to clean
        # it up. Avoids nuking on transient restarts.
        self.logger.info(
            f"Stopped {self.adapter.source_type} watcher for dataset {self.dataset_id}"
        )

    def get_changes(self) -> dict:
        changes = {
            "new_files": list(self.new_files),
            "deleted_files": list(self.deleted_files),
            "modified_files": list(self.modified_files),
            "renamed_files": list(self.renamed_files),
        }
        self.attempted_files.update(self.new_files)
        self.new_files = []
        self.deleted_files = []
        self.modified_files = []
        self.renamed_files = []
        return changes


# Backwards-compat alias for older code paths and tests that referenced
# `GitWatcher` directly. The class is the same.
GitWatcher = LiveSourceWatcher


# Multi-watcher manager for handling multiple live folder datasets
class MultiWatcher:
    def __init__(self):
        self.watchers = {}  # dataset_id -> Watcher
        # dataset_id -> in-flight background sync Task. Holding a reference
        # keeps the task from being garbage-collected mid-run.
        self._tick_tasks: dict = {}
        self.logger = logger

    def add_watcher(self, dataset_id, folder_path):
        """Add a watcher for a specific dataset folder."""
        if dataset_id in self.watchers:
            existing_watcher = self.watchers[dataset_id]
            # Skip the alive-check for non-watchdog watchers (GitWatcher etc.).
            if isinstance(existing_watcher, Watcher) and existing_watcher.folder_path == folder_path:
                # Check if the observer thread is still alive
                if existing_watcher.observer.is_alive():
                    return True  # Already watching correctly
                else:
                    # Observer thread died — restart it
                    self.logger.warning(f"Observer thread died for dataset {dataset_id}, restarting watcher...")
                    self.remove_watcher(dataset_id)
            else:
                # Path changed or different watcher type — restart.
                self.remove_watcher(dataset_id)

        watcher = Watcher(folder_path, dataset_id)
        if watcher.start():
            self.watchers[dataset_id] = watcher
            self.logger.info(f"Added watcher for dataset {dataset_id}")
            # Reconcile disk vs DB to catch changes that happened while unwatched
            self._reconcile_on_startup(watcher, dataset_id, folder_path)
            return True
        else:
            self.logger.warning(f"Failed to add watcher for dataset {dataset_id}")
            return False

    def add_live_source_watcher(self, dataset_id: int, adapter) -> bool:
        """Register a `LiveSourceWatcher` for a URL-sourced dataset.

        The watcher is poll-driven; the main loop calls
        `tick_live_source` to run the adapter's fetch/diff. The first
        tick performs any setup the adapter needs (clone, cache
        warm-up, …).
        """
        existing = self.watchers.get(dataset_id)
        if isinstance(existing, LiveSourceWatcher) and existing.adapter.source_type == adapter.source_type:
            return True
        if dataset_id in self.watchers:
            self.remove_watcher(dataset_id)
        watcher = LiveSourceWatcher(dataset_id, adapter)
        if watcher.start():
            self.watchers[dataset_id] = watcher
            self.logger.info(
                f"Added {adapter.source_type} watcher for dataset {dataset_id} "
                f"-> {watcher.folder_path or '<no local path>'}"
            )
            return True
        return False

    # Back-compat alias.
    def add_git_watcher(self, dataset_id: int, adapter) -> bool:
        return self.add_live_source_watcher(dataset_id, adapter)

    def mark_live_source_sync_due(self, dataset_id: int) -> bool:
        """Flag a URL-sourced dataset for an immediate sync on the next tick.

        Returns True if the dataset is being watched, False otherwise.
        Used by the webhook receiver path.
        """
        watcher = self.watchers.get(dataset_id)
        if isinstance(watcher, LiveSourceWatcher):
            watcher.sync_due = True
            return True
        return False

    # Back-compat alias.
    def mark_git_sync_due(self, dataset_id: int) -> bool:
        return self.mark_live_source_sync_due(dataset_id)

    def _reconcile_on_startup(self, watcher, dataset_id, folder_path):
        """Compare files on disk vs files in DB to detect missed changes.

        Compares using relative paths from folder root because disk paths
        are container-absolute (/app/datasets/...) while DB paths are
        host-absolute (/Users/.../Desktop/...).
        """
        try:
            folder_name = os.path.basename(folder_path)

            # Scan disk files — store relative paths mapped to absolute paths
            disk_rel_to_abs = {}
            for root, dirs, files in os.walk(folder_path):
                for f in files:
                    full_path = os.path.join(root, f)
                    if watcher.handler.is_processable_file(full_path):
                        rel = os.path.relpath(full_path, folder_path)
                        disk_rel_to_abs[rel] = full_path

            # On first reconciliation after watcher creation, seed attempted_files
            # with all current disk files IF the dataset already has objects in DB.
            # This prevents files that failed during initial processing (timeouts,
            # embedding errors) from being immediately re-queued as "new".
            # Files added AFTER the watcher started will be caught by the observer.
            if not watcher.handler.attempted_files:
                with next(get_database()) as session:
                    obj_count = session.query(Object.id).filter(
                        Object.dataset_id == dataset_id
                    ).limit(1).count()
                if obj_count > 0:
                    watcher.handler.attempted_files.update(disk_rel_to_abs.values())
                    self.logger.debug(f"Reconciliation (dataset {dataset_id}): seeded {len(disk_rel_to_abs)} files as attempted")

            # Get file links from DB for this dataset
            with next(get_database()) as session:
                db_links = (
                    session.query(Object.link)
                    .filter(Object.dataset_id == dataset_id, Object.link.like("file://%"))
                    .all()
                )

            # Extract relative paths from DB links (handles both host and container paths)
            # Only include links that resolve to the dataset folder — skip links
            # to temp files (e.g., extracted images in /app/tmp/) so they aren't
            # falsely flagged as deleted.
            db_rel_to_path = {}
            for (link_str,) in db_links:
                path = link_str.replace("file://", "", 1)
                # Find the folder name in the path and take everything after it
                marker = "/" + folder_name + "/"
                idx = path.find(marker)
                if idx >= 0:
                    rel = path[idx + len(marker):]
                    db_rel_to_path[rel] = path

            # Compare using relative paths
            new_rel = set(disk_rel_to_abs.keys()) - set(db_rel_to_path.keys())
            deleted_rel = set(db_rel_to_path.keys()) - set(disk_rel_to_abs.keys())

            if new_rel:
                # Provide absolute container paths for the handler
                # Dedup against files already queued and files previously submitted
                existing = set(watcher.handler.new_files)
                attempted = watcher.handler.attempted_files
                new_abs = [
                    disk_rel_to_abs[r] for r in new_rel
                    if disk_rel_to_abs[r] not in existing
                    and disk_rel_to_abs[r] not in attempted
                ]
                if new_abs:
                    watcher.handler.new_files.extend(new_abs)
                    self.logger.info(f"Reconciliation (dataset {dataset_id}): {len(new_abs)} new file(s) detected")
                skipped = len(new_rel) - len(new_abs)
                if skipped > 0:
                    self.logger.debug(f"Reconciliation (dataset {dataset_id}): skipped {skipped} previously attempted file(s)")
            if deleted_rel:
                # Provide paths as stored in DB (for deletion lookups, dedup against existing)
                existing_del = set(watcher.handler.deleted_files)
                deleted_paths = [db_rel_to_path[r] for r in deleted_rel if db_rel_to_path[r] not in existing_del]
                if deleted_paths:
                    watcher.handler.deleted_files.extend(deleted_paths)
                    self.logger.info(f"Reconciliation (dataset {dataset_id}): {len(deleted_paths)} deleted file(s) detected")
            if not new_rel and not deleted_rel:
                self.logger.debug(f"Reconciliation (dataset {dataset_id}): no changes")
        except Exception as e:
            self.logger.error(f"Reconciliation error for dataset {dataset_id}: {e}")

    def remove_watcher(self, dataset_id):
        """Remove a watcher for a specific dataset."""
        if dataset_id in self.watchers:
            self.watchers[dataset_id].stop()
            del self.watchers[dataset_id]
            self.logger.info(f"Removed watcher for dataset {dataset_id}")
        # Cancel any in-flight background sync tick so an orphaned adapter
        # fetch (e.g. a long Drive listing) doesn't keep running after the
        # dataset is removed.
        task = self._tick_tasks.pop(dataset_id, None)
        if task is not None:
            task.cancel()

    def reconcile(self, dataset_id):
        """Run disk-vs-DB reconciliation for an active watcher.

        This catches files that the observer missed (common on Docker
        Desktop for macOS where filesystem events may stop propagating).
        """
        if dataset_id not in self.watchers:
            return
        watcher = self.watchers[dataset_id]
        # URL-sourced watchers reconcile via the adapter's diff token,
        # not filesystem-vs-DB walks. Skip them here.
        if isinstance(watcher, LiveSourceWatcher):
            return
        self._reconcile_on_startup(watcher, dataset_id, watcher.folder_path)

    async def tick_live_source(self, dataset_id: int) -> bool:
        """Run one sync iteration for a watched URL-sourced dataset.

        Reads `last_synced_sha` (the adapter's opaque sync token) from
        the DB, asks the adapter for changes, and stages them on the
        watcher's buffers (which the main loop drains via
        `get_all_changes()`). Updates `last_synced_*` on success.
        Returns True if any changes were staged.
        """
        watcher = self.watchers.get(dataset_id)
        if not isinstance(watcher, LiveSourceWatcher):
            return False

        # Read fresh from DB so we don't double-process if a prior tick
        # already advanced the sync token on disk.
        with next(get_database()) as session:
            ds = session.query(Dataset).filter_by(id=dataset_id).first()
            if not ds or (ds.status or "") == "deleting":
                # Row gone or DELETE in flight (it marks 'deleting' before
                # purging) — don't start or enqueue a sync that would race it.
                return False
            last_token = ds.last_synced_sha

            # Backend redesign (ADR-069): v2-engine datasets sync via the
            # job queue — a worker runs adapter.fetch_changes off this event
            # loop, feeds the diff engine, and persists the sync token AFTER
            # the batch commits (at-least-once, vs. legacy at-most-once).
            # Nothing is staged on the watcher buffers, so the legacy
            # dispatch legs below never see v2 datasets.
            if _is_v2_engine_dataset(ds):
                from shared.jobs import enqueue as _enqueue_job

                job = _enqueue_job(
                    session,
                    "source_sync",
                    dataset_id=dataset_id,
                    payload={"dataset_id": dataset_id},
                    key_inputs={"dataset_id": dataset_id, "kind": "source_sync"},
                    force=True,
                )
                if job.state == "running":
                    # Our trigger collapsed into a sync that is already
                    # mid-flight — it may have fetched BEFORE the change
                    # that woke us landed. Re-arm so the next loop pass
                    # enqueues a fresh sync once this one finishes;
                    # otherwise a webhook push during a running sync waits
                    # a full interval (or forever, for webhook-only flows).
                    watcher.sync_due = True
                self.logger.info(
                    f"live_source[{dataset_id}]: v2 engine — sync job "
                    f"{job.id} ({job.state})"
                )
                return True

        source_type = watcher.adapter.source_type
        try:
            cs = await watcher.adapter.fetch_changes(last_token)
        except Exception as e:
            self.logger.error(f"live_source[{source_type}][{dataset_id}]: tick failed: {e}")
            return False

        watcher.last_sync_token = cs.sync_token
        if cs.is_empty():
            # No-op tick — still advance last_synced_at so we don't refetch
            # immediately on the next pass.
            self._persist_sync_state(dataset_id, cs.sync_token)
            return False

        # Stage changes on the watcher; main loop will pick them up.
        # Dedup new/modified against files we've already submitted this lifetime.
        attempted = watcher.attempted_files
        new_files = list(cs.new_files)
        deleted_files = list(cs.deleted_files)
        if cs.full_state:
            # The adapter lost its sync point (a fresh clone after the
            # working tree was pruned, a token the remote no longer has)
            # and enumerated the WHOLE tree as new. Apply it as a snapshot,
            # as the v2 lane does: skip the files the dataset already holds
            # (matched on the link the ingest stored), delete the ones it
            # holds that the tree no longer has, ingest only the rest. Fed
            # straight to process_queue this used to re-ingest every file —
            # a second copy of each object plus a full re-embed on every
            # deployment rebuild (utils.source_links has the details).
            from utils.source_links import reconcile_full_state

            try:
                rec = await asyncio.to_thread(
                    reconcile_full_state,
                    dataset_id, new_files, watcher.adapter, watcher.folder_path,
                )
            except Exception as e:
                # Fall through with the whole tree: process_queue's
                # link-aware check still replaces rather than duplicates.
                self.logger.error(
                    f"live_source[{source_type}][{dataset_id}]: full-state "
                    f"reconciliation failed ({e}); staging the whole tree"
                )
            else:
                self.logger.info(
                    f"live_source[{source_type}][{dataset_id}]: full-state "
                    f"sync applied as a snapshot — {rec.summary()}"
                )
                new_files = rec.new_files
                deleted_files = deleted_files + rec.deleted_files
        watcher.new_files.extend(p for p in new_files if p not in attempted)
        watcher.modified_files.extend(p for p in cs.modified_files if p not in attempted)
        watcher.deleted_files.extend(deleted_files)
        watcher.renamed_files.extend(cs.renamed_files)
        # Persist the new sync token now: we've staged the diff for
        # processing, and the next tick should diff from this point
        # regardless of downstream success (failed items surface in
        # dataset.status and can be re-driven manually). This matches
        # local-folder semantics where the watcher never re-emits
        # already-seen events.
        self._persist_sync_state(dataset_id, cs.sync_token)
        return True

    # Back-compat alias.
    async def tick_git(self, dataset_id: int) -> bool:
        return await self.tick_live_source(dataset_id)

    def start_live_source_tick(self, dataset_id: int) -> bool:
        """Launch a sync tick for a URL-sourced dataset as a background task.

        Returns True if a new tick was launched, False if skipped (the
        watcher isn't a live source, or a tick is already in flight).

        The tick is deliberately NOT awaited by the caller. A slow
        adapter `fetch_changes` — e.g. a recursive Google Drive listing
        over thousands of files, which can take minutes — would otherwise
        park the main loop and starve `process_pending_datasets`, leaving
        freshly-uploaded datasets stuck in `pending`. Running it as a task
        lets the loop keep iterating; the tick stages its diff onto the
        watcher buffers, which `get_all_changes()` drains on a later pass.
        """
        watcher = self.watchers.get(dataset_id)
        if not isinstance(watcher, LiveSourceWatcher):
            return False
        if watcher.syncing:
            # A previous tick is still running; leave sync_due as-is so a
            # webhook-flagged sync re-fires once the current one finishes.
            return False
        watcher.syncing = True
        watcher.sync_due = False
        self._tick_tasks[dataset_id] = asyncio.create_task(
            self._run_live_source_tick(dataset_id)
        )
        return True

    async def _run_live_source_tick(self, dataset_id: int) -> None:
        """Background runner that wraps `tick_live_source`.

        Always clears the watcher's `syncing` flag and drops the task
        handle when done, even on error, so the next due interval can
        launch a fresh tick.
        """
        watcher = self.watchers.get(dataset_id)
        try:
            await self.tick_live_source(dataset_id)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.logger.error(
                f"live_source[{dataset_id}]: background sync tick failed: {e}"
            )
        finally:
            if isinstance(watcher, LiveSourceWatcher):
                watcher.syncing = False
            self._tick_tasks.pop(dataset_id, None)

    def _persist_sync_state(self, dataset_id: int, sync_token: str | None) -> None:
        if not sync_token:
            return
        try:
            with next(get_database()) as session:
                ds = session.query(Dataset).filter_by(id=dataset_id).first()
                if ds is None:
                    return
                import datetime as _dt
                ds.last_synced_sha = sync_token
                ds.last_synced_at = _dt.datetime.utcnow()
                session.commit()
        except Exception as e:
            self.logger.warning(
                f"live_source[{dataset_id}]: failed to persist sync state: {e}"
            )

    def get_all_changes(self):
        """Get changes from all active watchers."""
        all_changes = {}
        for dataset_id, watcher in self.watchers.items():
            changes = watcher.get_changes()
            if any(changes.values()):  # If there are any changes
                all_changes[dataset_id] = changes
        return all_changes

    def cleanup(self):
        """Stop all watchers."""
        # Cancel any in-flight background sync ticks (best effort — the
        # underlying adapter thread can't be interrupted, but this detaches
        # the awaiting coroutine so shutdown isn't blocked on it).
        for task in list(self._tick_tasks.values()):
            task.cancel()
        self._tick_tasks.clear()
        for dataset_id in list(self.watchers.keys()):
            self.remove_watcher(dataset_id)
        self.logger.info("Cleaned up all watchers")

    def get_active_watchers_count(self):
        """Get the number of active watchers."""
        return len(self.watchers)

    def get_watched_datasets(self):
        """Get list of dataset IDs currently being watched."""
        return list(self.watchers.keys())


async def merge_topic_responses(topic_responses_file, topic_responses_file_2):
    with open(topic_responses_file, "a") as file:
        with open(topic_responses_file_2, "r") as file_2:
            for line in file_2:
                file.write(line)


############### websocket to communicate folderpath changes to client ################

clients = set()
websocket_logger = logger


async def notify_clients(message):
    if clients:
        await asyncio.gather(*[client.send(message) for client in clients])


# Verbs that mutate a dataset or expose internal state. Anyone can open a
# socket (progress broadcasts are how the client tracks processing), but
# control verbs require a token minted by the app server's
# POST /v1/auth/ws-token (see shared/auth/ws_token.py) — the browser can't
# read the httpOnly session cookie, so this bridges the NextAuth session
# into the WS protocol.
_DATASET_MUTATION_VERBS = {"updateClusterList", "updateKMeans", "rerunUMAP"}
_CONTROL_VERBS = _DATASET_MUTATION_VERBS | {"getProcessorStatus"}


def _authorize_control_message(data):
    """Return None if the message may proceed, else a rejection reason."""
    from shared.auth.ws_token import verify_ws_control_token

    sub = verify_ws_control_token(data.get("token"))
    if not sub:
        return "invalid or missing control token"
    if data.get("type") in _DATASET_MUTATION_VERBS:
        if sub.startswith("service:"):
            return "service identities cannot mutate datasets"
        dataset_id = data.get("dataset_id")
        with next(get_database()) as session:
            ds = DatasetTable().get_record_by_id(session, dataset_id)
            if ds is None:
                return "dataset not found"
            if str(ds.owner_id) != sub:
                return "only the dataset owner can perform this action"
    return None


async def websocket_handler(websocket):
    websocket_logger.info(f"New WebSocket connection established")
    clients.add(websocket)
    try:
        async for message in websocket:
            data = json.loads(message)
            if data.get("type") in _CONTROL_VERBS:
                rejection = _authorize_control_message(data)
                if rejection:
                    websocket_logger.warning(
                        f"Rejected WS control message type={data.get('type')} "
                        f"dataset_id={data.get('dataset_id')}: {rejection}"
                    )
                    await websocket.send(json.dumps({
                        "type": "control_rejected",
                        "requested_type": data.get("type"),
                        "dataset_id": data.get("dataset_id"),
                        "error": rejection,
                    }))
                    continue
            if data["type"] == "updateClusterList":
                dataset_id = data["dataset_id"]
                cluster_list = data["clusterList"]
                websocket_logger.info(f"Updating cluster topics for dataset {dataset_id}")
                # Determine active clustering method from dataset settings
                with next(get_database()) as session:
                    ds_table = DatasetTable()
                    ds = ds_table.get_record_by_id(session, dataset_id)
                    ds_settings = (ds.settings or {}) if ds else {}
                clustering_method = ds_settings.get("clustering_method", "kmeans")
                update_cluster_topic_for_reduced_objects(
                    dataset_id, cluster_list=cluster_list,
                    clustering_method=clustering_method,
                )
            elif data["type"] == "updateKMeans":
                dataset_id = data["dataset_id"]
                k = data["k"]
                websocket_logger.info(f"Running K-means clustering for dataset {dataset_id} (k={k})")
                labels, info = run_kmeans_clustering(dataset_id, settings={"kmeans_k": k})
                update_kmeans_cluster_assignments(
                    list(labels.keys()),
                    [labels[oid] for oid in labels.keys()],
                )
            elif data["type"] == "rerunUMAP":
                dataset_id = data["dataset_id"]
                websocket_logger.info(f"Manual UMAP rerun requested for dataset {dataset_id}")
                # Determine active clustering methods from dataset settings
                with next(get_database()) as session:
                    ds_table = DatasetTable()
                    ds = ds_table.get_record_by_id(session, dataset_id)
                    ds_settings = (ds.settings or {}) if ds else {}
                clustering_method = ds_settings.get("clustering_method", "kmeans")
                process_reducer(dataset_id, new_files=True, force_retrain=True)

                # The retrain replaced the 2D layout without re-running topic
                # extraction: re-anchor the stored cluster labels in the new
                # frame and reapply their membership-exact cluster topics.
                # Datasets from before cluster labels existed fall back to the
                # legacy similarity-based naming.
                from utils.database import (
                    refresh_cluster_label_anchors,
                    get_cluster_labels_from_database,
                    update_cluster_topic_from_membership,
                )
                refresh_cluster_label_anchors(dataset_id)
                level0_labels = get_cluster_labels_from_database(
                    dataset_id, hierarchy_level=0
                )
                level0_labels = [l for l in level0_labels if l.reducer_id is None]
                if level0_labels:
                    by_method = {}
                    for cl in level0_labels:
                        by_method.setdefault(cl.clustering_method, {})[cl.label] = {
                            "member_ids": cl.member_object_ids or [],
                            "centroid_embedding": cl.centroid_embedding,
                        }
                    for method_name, topic_data in by_method.items():
                        update_cluster_topic_from_membership(
                            dataset_id, topic_data, method_name
                        )
                else:
                    update_cluster_topic_for_reduced_objects(
                        dataset_id, clustering_method=clustering_method,
                    )
                # Run all enabled clustering methods (reads from system settings)
                from shared.ai_client.settings import get_pipeline_settings
                pipeline_settings = get_pipeline_settings()
                # Merge any dataset-level overrides
                pipeline_settings.update(ds_settings)
                run_all_clustering(dataset_id, settings=pipeline_settings)
                await notify_clients(json.dumps({
                    "type": "data_updated",
                    "dataset_id": dataset_id,
                }))
            elif data["type"] == "getProcessorStatus":
                processor = get_parallel_processor()
                status_report = processor.get_status_report()
                await websocket.send(json.dumps({
                    "type": "processorStatus",
                    "data": status_report
                }))
            # No echo: the socket is open to anyone who can reach the port,
            # and reflecting every message (control tokens included) back
            # gave nothing the client reads.

    except websockets.exceptions.ConnectionClosed:
        websocket_logger.info("WebSocket connection closed")
    except asyncio.CancelledError:
        websocket_logger.warning("WebSocket handler task was cancelled")
        raise
    finally:
        clients.remove(websocket)
        websocket_logger.info("WebSocket client disconnected")


async def start_websocket_server():
    # Get the WebSocket server host and port from the environment variables
    websocket_server_host = os.getenv("WEBSOCKET_SERVER_HOST", "0.0.0.0")
    websocket_server_port = int(os.getenv("WEBSOCKET_SERVER_PORT", 8765))

    websocket_logger.info("Starting WebSocket server...")
    server = await websockets.serve(
        websocket_handler, websocket_server_host, websocket_server_port
    )
    websocket_logger.info(f"WebSocket server started on ws://{websocket_server_host}:{websocket_server_port}")
    await server.wait_closed()


################ websocket end ###############


################ HTTP API start ###############

# Create FastAPI app for HTTP endpoints
http_app = FastAPI(title="Processing Server API")

# Progress cache to reduce redundant requests
# Format: {dataset_id: (progress_data, timestamp)}
_progress_cache = {}
_cache_ttl_seconds = 2  # Cache for 2 seconds

@http_app.get("/health")
async def health_check(session: Session = Depends(get_database)):
    try:
        session.execute(text("SELECT 1"))
        return {"status": "ok", "db": "ok"}
    except Exception as e:
        return JSONResponse(status_code=503, content={"status": "error", "db": repr(e)})

@http_app.get("/progress/{dataset_id}")
async def get_dataset_progress(dataset_id: int):
    """Get processing progress for a specific dataset (with caching)"""

    # Check cache first
    current_time = time()
    if dataset_id in _progress_cache:
        cached_data, cache_time = _progress_cache[dataset_id]
        if current_time - cache_time < _cache_ttl_seconds:
            return cached_data

    processor = get_parallel_processor()
    if not processor:
        return JSONResponse(
            status_code=503,
            content={"error": "Processor not initialized"}
        )

    progress = processor.get_dataset_progress(dataset_id)

    # Cache the response
    _progress_cache[dataset_id] = (progress, current_time)

    return progress

@http_app.post("/sync-now/{dataset_id}", dependencies=[Depends(require_internal_token)])
async def sync_now(dataset_id: int):
    """Flag a git-sourced dataset for an immediate sync on the next loop tick.

    Called by the app server when a verified GitHub webhook arrives. The
    actual `git fetch` happens on the processing server's main loop within
    ~2 seconds. Requires the ``X-Latentlab-Internal`` token whenever
    ``AUTH_SECRET`` is set (``utils/control_auth.py``).
    """
    if not _multi_watcher:
        return JSONResponse(
            status_code=503, content={"error": "MultiWatcher not initialized"}
        )
    marked = _multi_watcher.mark_git_sync_due(dataset_id)
    if not marked:
        return JSONResponse(
            status_code=404,
            content={"error": f"No git watcher for dataset {dataset_id}"},
        )
    return {"status": "queued", "dataset_id": dataset_id}


@http_app.post("/stop-watching/{dataset_id}", dependencies=[Depends(require_internal_token)])
async def stop_watching(dataset_id: int):
    """Stop watching and cancel any active processing for a dataset (called
    before deletion). Requires the ``X-Latentlab-Internal`` token whenever
    ``AUTH_SECRET`` is set (``utils/control_auth.py``)."""
    result = {"dataset_id": dataset_id, "watcher_stopped": False, "processing_cancelled": False}
    if _multi_watcher and dataset_id in _multi_watcher.watchers:
        _multi_watcher.remove_watcher(dataset_id)
        result["watcher_stopped"] = True
    processor = get_parallel_processor()
    if processor and dataset_id in processor.processing_tasks:
        task = processor.processing_tasks[dataset_id]
        task.cancel()
        processor.active_datasets.discard(dataset_id)
        del processor.processing_tasks[dataset_id]
        processor.clear_dataset_progress(dataset_id)
        result["processing_cancelled"] = True
    logger.info(f"Stop-watching result for dataset {dataset_id}: {result}")
    return result

async def start_http_server():
    """Start the HTTP API server.

    Binds ``PROCESSING_SERVER_HTTP_HOST`` (default ``0.0.0.0``, which the
    Docker stacks need — the app server reaches this port over the compose
    network; the desktop app, where every service is on one machine, sets
    ``127.0.0.1``)."""
    http_host = os.getenv("PROCESSING_SERVER_HTTP_HOST", "0.0.0.0").strip() or "0.0.0.0"
    http_port = int(os.getenv("HTTP_PORT", "8766"))
    log_control_route_policy(logger)
    config = uvicorn.Config(
        http_app,
        host=http_host,
        port=http_port,
        log_level="info"
    )
    server = uvicorn.Server(config)
    logger.info(f"HTTP API server started on http://{http_host}:{http_port}")
    await server.serve()

################ HTTP API end ###############


def _is_persistent_decrypt_error(exc) -> bool:
    """True if ``exc`` is the non-transient auth-token decrypt failure
    raised by ``shared.auth.crypto.decrypt`` (e.g. the encryption key
    rotated, surfaced as an ``InvalidToken``).

    These never recover on their own — the ciphertext is unreadable
    until the token is re-authorized — so the live-source watcher backs
    off instead of re-running a doomed decrypt (and re-logging an ERROR)
    on every tick. Matches the stable sentinel message rather than the
    exception type, since ``decrypt`` re-raises as ``RuntimeError`` with
    the original cause suppressed. Walks the cause/context chain in case
    an adapter ever wraps it.
    """
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if "Failed to decrypt an encrypted settings value" in str(cur):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


async def main():
    logger.info("Initializing core components...")

    # ADR-057 boot check: refuse to start in non-dev environments
    # without an encryption key. Dev falls back to the dev key with
    # a startup warning.
    from shared.auth.crypto import assert_key_configured
    assert_key_configured()

    # Self-hosted object store: the (private) bucket, no-op on GCS (ADR-083).
    # Waits LATENTLAB_OBJECT_STORE_WAIT seconds for a store that is still
    # starting, and raises if it never answers.
    from shared.storage.bootstrap import ensure_bucket
    ensure_bucket()

    multi_watcher = None
    websocket_task = None
    parallel_processor = None

    logger.info("Starting WebSocket and HTTP servers...")
    # Start the WebSocket server
    websocket_task = asyncio.create_task(start_websocket_server())
    # Start the HTTP API server
    http_task = asyncio.create_task(start_http_server())

    logger.info("Testing database connection...")
    try:
        with next(get_database()) as session:
            dataset_table = DatasetTable()
            dataset_table.get_all_records(session)  # simple test call
            logger.info("Database connection successful!")

    except Exception as e:
        logger.error(f"Error connecting to database: {e}")
        raise

    logger.info("Initializing processor...")
    try:
        parallel_processor = await initialize_parallel_processor(websocket_notify_callback=notify_clients)
        await parallel_processor.recover_stuck_processing_datasets()
        logger.info("Processor initialized!")
    except Exception as e:
        logger.error(f"Error initializing processor: {e}")
        raise

    # Redesign Phase 1 (ADR-068): optional job-worker pool. Off unless
    # LATENTLAB_JOB_WORKERS > 0, so legacy behavior is unchanged by default.
    from jobs_worker import maybe_start_worker_pool
    job_worker_pool = maybe_start_worker_pool()

    # ADR-072 follow-up: one INFO line counting the v2 datasets whose layout
    # or topic sets were built before the current producers, naming
    # `make audit-analysis`. A hint only — nothing is ever refreshed here.
    from shared.analysis.audit import log_stale_analysis_hint
    log_stale_analysis_hint(logger)

    logger.info("Initializing Folder watcher...")
    # Initialize multi-watcher for live folder datasets
    multi_watcher = MultiWatcher()
    global _multi_watcher
    _multi_watcher = multi_watcher
    logger.info("Folder watching: ENABLED")
    # Periodic reconciliation interval (seconds).  Docker Desktop for macOS
    # can silently stop forwarding filesystem events through VirtioFS/gRPC-FUSE,
    # so we poll disk-vs-DB periodically as a fallback.
    RECONCILE_INTERVAL = 30
    last_reconcile_time = time()  # Start from now — _reconcile_on_startup already runs at watcher init
    
    # Check if Docker mounted datasets directory is available for convenience
    datasets_path = os.getenv("DATASETS_PATH")
    if datasets_path and os.path.exists("/app/datasets"):
        logger.info("Docker mounted datasets directory: AVAILABLE")
    else:
        logger.info("Docker mounted datasets directory: NOT CONFIGURED (live folders can still use custom paths)")

    consecutive_errors = 0
    MAX_CONSECUTIVE_ERRORS = 10
    # Set when the loop gives up after MAX_CONSECUTIVE_ERRORS. Under Docker
    # (restart: always) shutdown then waits at most FATAL_SHUTDOWN_GRACE_S
    # for in-flight builds and the process exits non-zero so it is
    # restarted (see process_exit.py); under Electron, which never respawns
    # it, shutdown is unchanged.
    fatal_reason = None
    restart_after_shutdown = False
    FATAL_SHUTDOWN_GRACE_S = 60
    # ADR-052/057: datasets whose adapter build fails because their
    # encrypted auth token can no longer be decrypted (rotated /
    # misconfigured key) would otherwise re-log an ERROR and re-run a
    # doomed decrypt on every tick (~every few seconds). Remember the
    # ciphertext we already failed on, per dataset id, so we log once
    # and then skip the wasted decrypt until the token changes (a fresh
    # ``enc::`` blob from re-auth) or the process restarts.
    decrypt_failed_ciphertext = {}
    # v2 event-feed → WS bridge state: dataset_id → last seq broadcast as
    # data_updated. Seeded silently on first sight so a restart doesn't
    # trigger a reload storm.
    v2_event_seq_seen = {}
    try:
        while True:
            try:
                # Use parallel processor to handle pending datasets
                submitted_count = await parallel_processor.process_pending_datasets()
                if submitted_count > 0:
                    logger.info(f"Submitted {submitted_count} datasets for processing")

                # Drive any pending concept-projection jobs (latent manipulation)
                try:
                    from jobs.concept_projection_job import process_pending_concepts
                    await process_pending_concepts(notify=notify_clients)
                except Exception as e:
                    logger.error(f"Error processing pending concepts: {e}")

                # Handle live folder datasets (now supports multiple folders)
                with next(get_database()) as session:
                    dataset_table = DatasetTable()
                    live_folder_datasets = dataset_table.get_all_live_folder_datasets(session)


                    # Track which datasets should be watched
                    current_dataset_ids = set()

                    # Set up watchers for all live folder datasets
                    for live_dataset in live_folder_datasets:
                        if live_dataset.status not in ("complete", "updating", "error"):
                            continue
                        # URL-sourced datasets: dispatch through the
                        # SourceAdapter registry. `source_type` is the
                        # registry key (git, http_json, …); the registry
                        # resolves it to a concrete adapter class. See
                        # ADR-052.
                        if live_dataset.source_type:
                            current_dataset_ids.add(live_dataset.id)
                            # Back off from datasets whose auth token can't be
                            # decrypted (persistent InvalidToken from a rotated
                            # key): skip the doomed decrypt entirely until the
                            # ciphertext changes (re-auth) or the process
                            # restarts. Already logged once below — not per tick.
                            ciphertext = live_dataset.auth_secret_ciphertext
                            # (Membership, not .get(): a source without a
                            # token has ciphertext None, and None == None
                            # skipped every such dataset forever.)
                            if decrypt_suppressed(
                                decrypt_failed_ciphertext, live_dataset.id, ciphertext
                            ):
                                continue
                            try:
                                adapter = build_adapter(live_dataset)
                            except Exception as e:
                                if _is_persistent_decrypt_error(e):
                                    # Log once per (dataset, ciphertext); later
                                    # ticks short-circuit above until re-auth.
                                    decrypt_failed_ciphertext[live_dataset.id] = ciphertext
                                    logger.error(
                                        f"live_source[{live_dataset.id}]: cannot decrypt "
                                        f"auth token for source_type={live_dataset.source_type!r} "
                                        f"({e}); suppressing further sync attempts until the "
                                        f"token is re-authorized or the process restarts."
                                    )
                                else:
                                    # Transient / other failure: keep retrying,
                                    # and drop any stale decrypt suppression.
                                    decrypt_failed_ciphertext.pop(live_dataset.id, None)
                                    logger.error(
                                        f"live_source[{live_dataset.id}]: failed to build "
                                        f"adapter for source_type={live_dataset.source_type!r}: {e}"
                                    )
                                continue
                            # Successful build: clear any prior decrypt failure.
                            decrypt_failed_ciphertext.pop(live_dataset.id, None)
                            multi_watcher.add_live_source_watcher(live_dataset.id, adapter)
                            continue

                        # Local-folder datasets (legacy / electron / docker bind mount)
                        if live_dataset.folder_path:
                            current_dataset_ids.add(live_dataset.id)
                            if os.path.exists(live_dataset.folder_path):
                                multi_watcher.add_watcher(live_dataset.id, live_dataset.folder_path)
                            else:
                                logger.warning(f"Live folder path not accessible for dataset {live_dataset.id}: {live_dataset.folder_path}")

                    # Remove watchers for datasets that are no longer active
                    watched_datasets = set(multi_watcher.get_watched_datasets())
                    for dataset_id in watched_datasets - current_dataset_ids:
                        multi_watcher.remove_watcher(dataset_id)

                    # Periodically reconcile disk vs DB to catch files the
                    # observer missed (Docker Desktop macOS event propagation
                    # can silently stop working).
                    now = time()
                    if now - last_reconcile_time >= RECONCILE_INTERVAL:
                        last_reconcile_time = now
                        for did in list(multi_watcher.get_watched_datasets()):
                            # Skip datasets that are currently processing
                            ds = next((d for d in live_folder_datasets if d.id == did), None)
                            if ds and ds.status not in ("processing", "updating"):
                                multi_watcher.reconcile(did)

                    # Tick URL-sourced watchers when their interval has
                    # elapsed or a webhook flagged them as due. Skip
                    # datasets currently processing — wait for them to settle.
                    for live_dataset in live_folder_datasets:
                        if not live_dataset.source_type:
                            continue
                        if live_dataset.status in ("processing", "updating"):
                            continue
                        # ADR-059: owner-paused datasets stop auto-ticking.
                        # Webhook deliveries are also gated (see /webhooks
                        # handler); manual reprocess still works as an
                        # explicit override. bool(None) is False so a
                        # stale-replica read during deploy is safe.
                        if bool(live_dataset.sync_paused):
                            continue
                        watcher = multi_watcher.watchers.get(live_dataset.id)
                        if not isinstance(watcher, LiveSourceWatcher):
                            continue
                        interval = live_dataset.sync_interval_seconds or 300
                        last_at = live_dataset.last_synced_at
                        due_by_time = (
                            last_at is None
                            or (datetime.utcnow() - last_at).total_seconds() >= interval
                        )
                        if watcher.sync_due or due_by_time:
                            # Fire-and-forget: launch the sync off the main
                            # loop so a slow adapter fetch (e.g. a large
                            # Google Drive listing) can't block pending-dataset
                            # pickup. No-op if a tick is already in flight.
                            multi_watcher.start_live_source_tick(live_dataset.id)

                    # v2 event feed → WS bridge (ADR-070's deferred
                    # data_updated push): v2 syncs run in WORKER processes,
                    # so their commits can't broadcast directly. The workers
                    # append dataset_event rows; this leg watches each v2
                    # dataset's seq counter and broadcasts data_updated when
                    # it advances, so connected clients refresh without a
                    # reload. First sight of a dataset seeds silently.
                    try:
                        v2_ids = [
                            d.id for d in live_folder_datasets
                            if _is_v2_engine_dataset(d)
                        ]
                        if v2_ids:
                            from shared.database.v2.models import DatasetEventSeq

                            for row in session.query(DatasetEventSeq).filter(
                                DatasetEventSeq.dataset_id.in_(v2_ids)
                            ):
                                seen = v2_event_seq_seen.get(row.dataset_id)
                                if seen is not None and row.n > seen:
                                    await notify_clients(json.dumps({
                                        "type": "data_updated",
                                        "dataset_id": row.dataset_id,
                                    }))
                                v2_event_seq_seen[row.dataset_id] = row.n
                    except Exception as e:
                        logger.error(f"v2 event→WS bridge failed: {e}")

                    # Check for changes in all watched folders
                    all_changes = multi_watcher.get_all_changes()

                    for dataset_id, changes in all_changes.items():
                        # Find the corresponding dataset object
                        live_dataset = next((d for d in live_folder_datasets if d.id == dataset_id), None)
                        if not live_dataset:
                            continue

                        # Defense in depth (ADR-069): v2 ticks never stage
                        # buffers, but if anything ever does, the legacy
                        # dispatch legs (process_queue, Object-table deletes
                        # and renames) must not touch a v2 dataset.
                        if _is_v2_engine_dataset(live_dataset):
                            logger.warning(
                                f"Dataset {dataset_id} is on the v2 engine but "
                                f"had staged watcher changes; dropping them "
                                f"(v2 syncs run via the job queue)"
                            )
                            continue

                        # A URL source's modified leg (a git diff 'M')
                        # rides with the new files: process_queue finds the
                        # existing object by its link and replaces it, so
                        # the edit reaches the map (utils/live_dispatch.py;
                        # a local folder's modified events stay undispatched).
                        to_ingest = files_to_ingest(changes, live_dataset.source_type)
                        if to_ingest:
                            n_mod = len(to_ingest) - len(changes["new_files"])
                            logger.info(
                                f"New files detected for dataset {dataset_id}: "
                                f"{len(changes['new_files'])} files"
                                + (f" (+{n_mod} modified)" if n_mod else "")
                            )
                            # Submit live folder update for processing
                            await parallel_processor.submit_dataset_for_processing(
                                dataset_id, to_ingest
                            )
                            await notify_clients(
                                json.dumps(file_change_notice("new_files", dataset_id, len(to_ingest)))
                            )

                        if changes["deleted_files"]:
                            logger.info(f"Deleted files detected for dataset {dataset_id}: {len(changes['deleted_files'])} files")
                            # URL-sourced datasets pass adapter-defined item
                            # ids straight through; `file_deletion`
                            # consults the adapter (via the registry)
                            # to rebuild the matching `link` URL.
                            if live_dataset.source_type:
                                converted_paths = list(changes["deleted_files"])
                            else:
                                # Convert container paths to DB-stored host paths.
                                # Watchdog reports container paths (/app/datasets/...),
                                # but DB stores host paths (file:///Users/.../...).
                                folder_name = os.path.basename(live_dataset.folder_path)
                                converted_paths = []
                                with next(get_database()) as session:
                                    for container_path in changes["deleted_files"]:
                                        rel = os.path.relpath(container_path, live_dataset.folder_path)
                                        marker = f"/{folder_name}/{rel}"
                                        matching = session.query(Object.link).filter(
                                            Object.dataset_id == dataset_id,
                                            Object.link.like(f"file://%{marker}")
                                        ).first()
                                        if matching:
                                            converted_paths.append(matching[0].replace("file://", "", 1))
                                        else:
                                            # Fallback: use container path as-is
                                            converted_paths.append(container_path)
                            await file_deletion(live_dataset, converted_paths)
                            await notify_clients(
                                json.dumps(file_change_notice("deleted_files", dataset_id, len(converted_paths)))
                            )

                        if changes["renamed_files"]:
                            logger.info(f"Renamed files detected for dataset {dataset_id}: {len(changes['renamed_files'])} files")
                            if live_dataset.source_type:
                                # URL-sourced: ask the adapter to rebuild
                                # the old / new `link` values, then update
                                # by exact match.
                                from utils.database import update_object_link_in_database
                                # Reuse the adapter we already attached
                                # to the watcher, falling back to a fresh
                                # build if it's missing for any reason.
                                _w = multi_watcher.watchers.get(live_dataset.id)
                                if isinstance(_w, LiveSourceWatcher):
                                    adapter = _w.adapter
                                else:
                                    try:
                                        adapter = build_adapter(live_dataset)
                                    except Exception as e:
                                        logger.error(
                                            f"live_source[{live_dataset.id}]: "
                                            f"failed to resolve adapter for rename: {e}"
                                        )
                                        adapter = None
                                for old_id, new_id in changes["renamed_files"]:
                                    if adapter is None:
                                        old_link = f"file://{old_id}"
                                        new_link = f"file://{new_id}"
                                    else:
                                        old_link = adapter.link_for(old_id) or f"file://{old_id}"
                                        new_link = adapter.link_for(new_id) or f"file://{new_id}"
                                    update_object_link_in_database(
                                        old_link, new_link, os.path.basename(new_id), live_dataset.id
                                    )
                                await notify_clients(
                                    json.dumps(
                                        file_change_notice("renamed_files", dataset_id, len(changes["renamed_files"]))
                                    )
                                )
                                # Skip the legacy rename path below.
                                continue
                            else:
                                # Convert container paths to DB-stored host paths for renames
                                folder_name = os.path.basename(live_dataset.folder_path)
                                converted_renames = []
                                with next(get_database()) as session:
                                    for old_path, new_path in changes["renamed_files"]:
                                        old_rel = os.path.relpath(old_path, live_dataset.folder_path)
                                        old_marker = f"/{folder_name}/{old_rel}"
                                        matching = session.query(Object.link).filter(
                                            Object.dataset_id == dataset_id,
                                            Object.link.like(f"file://%{old_marker}")
                                        ).first()
                                        if matching:
                                            db_old_path = matching[0].replace("file://", "", 1)
                                            # Derive new host path: take the host base up to folder_name, append new relative path
                                            new_rel = os.path.relpath(new_path, live_dataset.folder_path)
                                            host_base = os.path.dirname(db_old_path).rsplit(folder_name, 1)[0] + folder_name
                                            db_new_path = os.path.join(host_base, new_rel)
                                            converted_renames.append((db_old_path, db_new_path))
                                        else:
                                            converted_renames.append((old_path, new_path))
                            for old_path, new_path in converted_renames:
                                update_object_title_in_database(
                                    old_path, new_path, dataset_id
                                )
                            await notify_clients(
                                json.dumps(file_change_notice("renamed_files", dataset_id, len(converted_renames)))
                            )

                # Log status of multi-watcher periodically
                active_watchers = multi_watcher.get_active_watchers_count()
                if active_watchers > 0:
                    logger.debug(f"Watching {active_watchers} live folder datasets")

                # Check if we have active work, if not sleep longer
                status_report = parallel_processor.get_status_report()
                active_datasets = status_report["active_datasets"]

                if active_datasets == 0 and submitted_count == 0 and active_watchers == 0:
                    await asyncio.sleep(10)
                else:
                    await asyncio.sleep(2)

                # Reset error counter on successful iteration
                consecutive_errors = 0

            except (KeyboardInterrupt, asyncio.CancelledError):
                raise
            except Exception as e:
                consecutive_errors += 1
                logger.exception(
                    f"Error in main loop iteration ({consecutive_errors}/"
                    f"{MAX_CONSECUTIVE_ERRORS}): {e}"
                )
                if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    logger.error(
                        "Too many consecutive errors in main loop — shutting down"
                    )
                    fatal_reason = (
                        f"{MAX_CONSECUTIVE_ERRORS} consecutive main-loop errors, last: {e!r}"
                    )
                    break
                await asyncio.sleep(5)

    except KeyboardInterrupt:
        logger.warning("Received shutdown signal...")
    except asyncio.CancelledError:
        logger.warning("Main loop cancelled...")
    finally:
        logger.info("Shutting down processing server...")
        restart_after_shutdown = bool(fatal_reason) and supervisor_restarts()
        if restart_after_shutdown:
            arm_exit_watchdog(FATAL_SHUTDOWN_GRACE_S + 30, fatal_reason)
        if job_worker_pool:
            job_worker_pool.stop()
        if multi_watcher:
            multi_watcher.cleanup()
        if parallel_processor:
            await parallel_processor.shutdown(
                timeout=FATAL_SHUTDOWN_GRACE_S if restart_after_shutdown else None
            )
        if websocket_task:
            websocket_task.cancel()
            try:
                await websocket_task
            except asyncio.CancelledError:
                pass
        logger.info("Processing server shutdown complete")

    if restart_after_shutdown:
        exit_for_restart(fatal_reason)


if __name__ == "__main__":
    asyncio.run(main())
