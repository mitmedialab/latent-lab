"""Local-folder source adapter: watch a directory on the server's own
filesystem (or a mounted volume) through the same pull-mode contract as
git/gdrive, so the v2 engine's ``source_sync`` job handles it unchanged.

Unlike git/gdrive this adapter does NOT materialise a copy — the watched
folder IS the source of truth and is treated strictly read-only. Sync
state (the manifest) lives OUTSIDE the watched tree, under the push-source
state root (``${LIVE_SOURCES_PATH}/folder/<dataset_id>/``), so the
source folder is never polluted and a manifest file can never ingest
itself.

Diffing is manifest-based: rel path → (mtime_ns, size). The sync token is
a hash over the manifest, giving the same token-mismatch recovery contract
as gdrive: ``fetch_changes_v2`` emits the entire tree as a full-state
change set whenever the caller's token doesn't match the pre-diff
manifest (first sync, lost token, state-dir wipe), and snapshot
reconciliation heals from there.

SECURITY: which paths may be watched is a DEPLOYMENT decision. Dataset
creation validates the requested path against the
``LATENTLAB_LOCAL_FOLDER_ROOTS`` allowlist (see app_server) — this adapter
additionally re-validates at build time so a tampered row can't read
outside the allowed roots either.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from typing import Optional

from shared.live_sources import (
    LiveSourceChangeSet,
    push_source_path,
    resolve_local_folder,
)
from shared.utils.logging import get_logger

logger = get_logger()

_MANIFEST_NAME = "manifest.json"


class FolderSourceAdapter:
    source_type = "folder"

    def __init__(
        self,
        dataset_id: int,
        source_url: str,
        is_processable: Optional[callable] = None,
    ) -> None:
        self.dataset_id = dataset_id
        self.root = resolve_local_folder(source_url)
        self.is_processable = is_processable
        self._state_dir = push_source_path(self.source_type, dataset_id)

    # ---- Registry hook ------------------------------------------------

    @classmethod
    def from_dataset(cls, dataset, **overrides) -> "FolderSourceAdapter":
        import os as _os

        from utils.data import is_supported_extension

        settings = dataset.settings or {}
        excluded = set(settings.get("exclude_extensions") or [])
        if excluded:
            def _is_processable(path: str, _excluded=excluded) -> bool:
                if not is_supported_extension(path):
                    return False
                ext = _os.path.splitext(path)[1].lower()
                return ext not in _excluded
            composed = _is_processable
        else:
            composed = is_supported_extension

        return cls(
            dataset_id=dataset.id,
            source_url=overrides.get("source_url", dataset.source_url),
            is_processable=overrides.get("is_processable", composed),
        )

    # ---- Paths --------------------------------------------------------

    @property
    def work_tree(self) -> str:
        return self.root

    @property
    def _manifest_path(self) -> str:
        return os.path.join(self._state_dir, _MANIFEST_NAME)

    # ---- LiveSourceAdapter --------------------------------------------

    async def ensure_ready(self) -> str:
        if not os.path.isdir(self.root):
            raise RuntimeError(
                f"folder source for dataset {self.dataset_id} does not "
                f"exist or is not a directory: {self.root}"
            )
        os.makedirs(self._state_dir, exist_ok=True)
        return self.root

    async def fetch_changes(
        self, last_sync_token: Optional[str]
    ) -> LiveSourceChangeSet:
        """Plain manifest diff (legacy-shaped; no token recovery)."""
        new, modified, deleted, token, _old = self._diff_and_persist()
        return LiveSourceChangeSet(
            new_files=new,
            modified_files=modified,
            deleted_files=deleted,
            sync_token=token,
        )

    async def fetch_changes_v2(
        self, last_sync_token: Optional[str]
    ) -> LiveSourceChangeSet:
        """Manifest diff with token-mismatch recovery: first sync, a lost
        token, or a wiped state dir all emit the full tree as a snapshot."""
        new, modified, deleted, token, old_hash = self._diff_and_persist()
        if last_sync_token is not None and last_sync_token == old_hash:
            return LiveSourceChangeSet(
                new_files=new,
                modified_files=modified,
                deleted_files=deleted,
                sync_token=token,
            )
        all_current = self._walk_processable()
        logger.info(
            f"folder[{self.dataset_id}]: token mismatch or first sync — "
            f"emitting full state ({len(all_current)} file(s))"
        )
        return LiveSourceChangeSet(
            new_files=[os.path.join(self.root, r) for r in all_current],
            sync_token=token,
            full_state=True,
        )

    async def current_sync_token(self) -> Optional[str]:
        entries = self._scan_entries()
        return self._entries_hash(entries)

    def link_for(self, item_id: str) -> Optional[str]:
        return f"file://{item_id}"

    def cleanup(self) -> None:
        # NEVER touch the watched folder — it's the user's data. Only the
        # adapter's own state dir goes.
        if os.path.isdir(self._state_dir):
            shutil.rmtree(self._state_dir, ignore_errors=True)
            logger.info(
                f"folder[{self.dataset_id}]: removed sync state "
                f"({self._state_dir})"
            )

    # ---- Internals ----------------------------------------------------

    def _walk_processable(self) -> list[str]:
        from git_sync import DEFAULT_IGNORE_GLOBS, matches_any

        rels: list[str] = []
        # Symbolic links are never entered or listed: a link inside the
        # watched folder can point anywhere on this machine, and the folder
        # is read-only user data.
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            # Prune ignored, hidden and symlinked directories early.
            pruned = []
            for d in dirnames:
                if os.path.islink(os.path.join(dirpath, d)):
                    pruned.append(d)
                    continue
                rel_dir = os.path.relpath(os.path.join(dirpath, d), self.root)
                if d.startswith(".") or matches_any(
                    rel_dir, DEFAULT_IGNORE_GLOBS
                ) or matches_any(rel_dir + "/", DEFAULT_IGNORE_GLOBS):
                    pruned.append(d)
            for d in pruned:
                dirnames.remove(d)
            for fname in filenames:
                if fname.startswith("."):
                    continue
                if os.path.islink(os.path.join(dirpath, fname)):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fname), self.root)
                if matches_any(rel, DEFAULT_IGNORE_GLOBS):
                    continue
                if self.is_processable is not None and not self.is_processable(rel):
                    continue
                rels.append(rel)
        return sorted(rels)

    def _scan_entries(self) -> dict:
        entries: dict = {}
        for rel in self._walk_processable():
            abs_path = os.path.join(self.root, rel)
            try:
                st = os.stat(abs_path)
            except OSError:
                continue
            entries[rel] = {"mtime_ns": st.st_mtime_ns, "size": st.st_size}
        return entries

    @staticmethod
    def _entries_hash(entries: dict) -> str:
        parts = sorted(
            f"{rel}:{rec['mtime_ns']}:{rec['size']}"
            for rel, rec in entries.items()
        )
        return hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()

    def _read_manifest(self) -> dict:
        try:
            with open(self._manifest_path) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write_manifest(self, manifest: dict) -> None:
        os.makedirs(self._state_dir, exist_ok=True)
        tmp = self._manifest_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(manifest, f, separators=(",", ":"))
        os.replace(tmp, self._manifest_path)

    def _diff_and_persist(
        self,
    ) -> tuple[list[str], list[str], list[str], str, Optional[str]]:
        """Scan → diff vs stored manifest → persist new manifest. Returns
        (new_abs, modified_abs, deleted_abs, token, old_manifest_hash)."""
        if not os.path.isdir(self.root):
            raise RuntimeError(
                f"folder source for dataset {self.dataset_id} vanished: "
                f"{self.root}"
            )
        entries = self._scan_entries()
        old = self._read_manifest()
        old_hash = self._entries_hash(old) if old else None

        new_files: list[str] = []
        modified_files: list[str] = []
        for rel, rec in entries.items():
            prev = old.get(rel)
            if prev is None:
                new_files.append(os.path.join(self.root, rel))
            elif (
                prev.get("mtime_ns") != rec["mtime_ns"]
                or prev.get("size") != rec["size"]
            ):
                modified_files.append(os.path.join(self.root, rel))
        deleted_files = [
            os.path.join(self.root, rel) for rel in old if rel not in entries
        ]

        self._write_manifest(entries)
        return (
            new_files,
            modified_files,
            deleted_files,
            self._entries_hash(entries),
            old_hash,
        )
