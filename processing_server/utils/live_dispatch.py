"""Which staged files the legacy drain hands to ``process_queue``.

A watcher stages ``new_files``, ``modified_files``, ``deleted_files`` and
``renamed_files``. The drain in ``processing_server/main.py`` dispatched
new and deleted (and renamed) files but never the modified leg, so an
edited file of a URL-sourced dataset (a git diff ``M``) kept its old object
until it was deleted and re-added. ``process_queue`` recognises a file the
dataset already holds by the link its object carries (``utils.source_links``)
and replaces it, so a modified file can ride with the new ones.

Only for URL sources (``dataset.source_type`` set). A local live folder's
``Watcher`` reports a watchdog modified event on every save of every file
under the folder (editors, syncing clients, the OS itself), which would
re-embed on every keystroke; that leg stays undispatched, as before.
"""

from __future__ import annotations

from typing import Optional


def files_to_ingest(changes: dict, source_type: Optional[str]) -> list[str]:
    """``new_files`` plus, for a URL source, the ``modified_files`` that are
    not already among them — in the order they were staged."""
    new = list(changes.get("new_files") or [])
    if not source_type:
        return new
    seen = set(new)
    for path in changes.get("modified_files") or []:
        if path not in seen:
            seen.add(path)
            new.append(path)
    return new


_CHANGE_COUNT_KEYS = {
    "new_files": "new_count",
    "deleted_files": "deleted_count",
    "renamed_files": "renamed_count",
}


def file_change_notice(kind: str, dataset_id: int, count: int) -> dict:
    """The WebSocket broadcast for a live dataset's staged changes: the
    verb (``new_files`` / ``deleted_files`` / ``renamed_files``), the
    dataset and HOW MANY files — never the paths. Every connected socket
    receives every broadcast (the progress channel is open to anyone who
    can reach the server) and the staged paths are absolute server paths
    of a private dataset's files; the client only reloads the dataset on
    these messages, so a count is all it needs."""
    key = _CHANGE_COUNT_KEYS.get(kind)
    if key is None:
        raise ValueError(f"unknown change notice kind {kind!r}")
    return {"type": kind, "dataset_id": dataset_id, key: int(count)}


def decrypt_suppressed(failed: dict, dataset_id: int, ciphertext: Optional[str]) -> bool:
    """Whether the watcher loop should skip building this dataset's adapter
    because the SAME auth ciphertext already failed to decrypt.

    ``failed`` maps dataset id → the ciphertext that failed. A dataset with
    no entry is never suppressed. The loop used to compare
    ``failed.get(dataset_id) == ciphertext``: for a source with no token
    (a local folder, Apple Mail, a public repository) both sides are
    ``None``, so every such dataset was skipped on every pass, got no
    watcher and never synced again after its first sync."""
    return dataset_id in failed and failed[dataset_id] == ciphertext
