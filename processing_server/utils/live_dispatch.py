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
