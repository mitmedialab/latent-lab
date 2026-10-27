"""Reconcile a FULL-STATE change set against what a legacy dataset holds.

A pull-mode adapter (git, Google Drive) answers with ``full_state=True``
when its sync token is unknown to the local working tree — after the
repos volume was pruned by a rebuild, a force-push, a lost Drive
manifest. ``new_files`` is then every file in the tree, not a delta.

The v2 engine applies such a set as a snapshot. The legacy pipeline used
to stage it as-is: ``process_queue`` recognises a file it already holds
only by its ``file://`` link, while a git- or Drive-sourced object carries
the adapter's public URL, so every file was ingested AGAIN beside the copy
already in the map (a doubled dataset and a full re-embed, on every
rebuild). This module splits the tree by the link each file would carry:

* unknown link → a genuinely new file, staged for ingest;
* known link → already in the map, skipped (its content is assumed
  unchanged: the git lane fetches the lost commit first so a real diff
  covers edits, and a Drive manifest loss has no cheaper signal);
* a link the dataset holds, under the adapter's own namespace, that no
  file in the tree produces → stale, deleted by link.

Pure: the caller supplies the adapter's ``link_for`` and the dataset's
current links, and acts on the result.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Iterable, Optional


@dataclass
class FullStateReconciliation:
    new_paths: list[str] = field(default_factory=list)
    known_paths: list[str] = field(default_factory=list)
    stale_links: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"{len(self.new_paths) + len(self.known_paths)} file(s) in the tree: "
            f"{len(self.known_paths)} already ingested (skipped), "
            f"{len(self.new_paths)} new, {len(self.stale_links)} stale link(s) removed"
        )


def link_for_path(link_for: Callable[[str], Optional[str]], path: str) -> str:
    """The link an ingested object gets for ``path`` — the adapter's URL,
    or the ``file://`` form the pipeline falls back to."""
    try:
        link = link_for(path)
    except Exception:
        link = None
    return link or f"file://{path}"


def strip_fragment(link: str) -> str:
    """A link without its ``#…`` fragment: author-chunked git objects
    carry ``#L<start>-L<end>`` on the file's blob URL (ADR-058), and all
    of them belong to the one file ``link_for(path)`` names."""
    return link.split("#", 1)[0]


_PROBE = "__latentlab_link_probe__"


def link_namespace(link_for: Callable[[str], Optional[str]], root: Optional[str]) -> Optional[str]:
    """The prefix every path-derived link of this source shares
    (``https://github.com/o/r/blob/main/``, ``file:///data/root/``), found
    by asking the adapter for a probe path under ``root``. None when the
    adapter's links are not path-derived (Drive URLs by file id) — then
    no stale deletion happens, which is the safe side."""
    if not root:
        return None
    probe = link_for_path(link_for, os.path.join(root, _PROBE))
    if not probe.endswith(_PROBE):
        return None
    return probe[: -len(_PROBE)]


def reconcile_full_state(
    paths: Iterable[str],
    link_for: Callable[[str], Optional[str]],
    known_links: Iterable[str],
    namespace: Optional[str] = None,
) -> FullStateReconciliation:
    """Split the tree into new and already-ingested files, and name the
    stale links.

    A dataset's links are matched without their fragment. Only a link
    under ``namespace`` can be stale: an object whose link lives
    elsewhere (an image extracted into a temp dir, a Drive URL) is never
    something the tree can vouch for, so it is left alone; with no
    namespace nothing is deleted.
    """
    known_raw = list(known_links)
    known = {strip_fragment(link) for link in known_raw}
    out = FullStateReconciliation()
    seen: set[str] = set()
    for path in paths:
        link = strip_fragment(link_for_path(link_for, path))
        seen.add(link)
        if link in known:
            out.known_paths.append(path)
        else:
            out.new_paths.append(path)
    if namespace:
        out.stale_links = sorted(
            link
            for link in set(known_raw)
            if link.startswith(namespace) and strip_fragment(link) not in seen
        )
    return out


async def apply_full_state(
    cs,
    link_for: Callable[[str], Optional[str]],
    root: Optional[str],
    known_links: Iterable[str],
    delete_links: Callable[[list[str]], Awaitable[None]],
    log: Optional[Callable[[str], None]] = None,
) -> FullStateReconciliation:
    """Turn a full-state change set into a delta, in place: ``new_files``
    keeps only the files the dataset does not hold, the modified and
    deleted legs are cleared (a snapshot carries neither), and the stale
    links are handed to ``delete_links``. The caller supplies the IO: the
    dataset's current links and the deletion."""
    rec = reconcile_full_state(
        cs.new_files, link_for, known_links,
        namespace=link_namespace(link_for, root),
    )
    if log:
        log(f"full-state resync — {rec.summary()}")
    if rec.stale_links:
        await delete_links(rec.stale_links)
    cs.new_files = list(rec.new_paths)
    cs.modified_files = []
    cs.deleted_files = []
    return rec
