"""Object links for the files of a live dataset, and the snapshot
reconciliation of a full-state change set on the legacy engine.

The legacy pipeline keys an ingested file on ``Object.link``. For a local
live folder that is ``file://<host path>``; for a URL-sourced dataset the
adapter decides (``GitSourceAdapter.link_for`` gives the GitHub blob URL,
non-GitHub remotes fall back to ``file://<work-tree path>``). Every
"does this file already exist?" check must build the link the same way the
ingest did, or a re-delivered file is taken for a new one and ingested a
second time — which is what happened whenever a git working tree was lost
(``docker system prune --volumes`` on a rebuild): the fresh ``--depth=1``
clone no longer contains ``last_synced_sha``, ``fetch_changes`` emits the
whole tree as ``new_files`` with ``full_state=True``, and the ``file://``
check matched nothing.

Two layers fix that:

* :func:`find_existing_file_identifiers` resolves links through the
  adapter, so ``process_queue`` replaces (and re-embeds) a known file
  instead of duplicating it.
* :func:`reconcile_full_state` applies a full-state change set as a
  snapshot: files whose link is already in the dataset are skipped
  (unchanged — see the note below), links in the dataset but absent from
  the tree are deleted, only genuinely new files are ingested.

Why "link present" counts as "unchanged": legacy ``object`` rows carry no
content identity — no content hash, and the blob URL names the branch,
not a commit (``commit_sha`` exists only in the author-chunked metadata
table). The git sync therefore tries first to recover the lost commit
from the remote and diff against it (``GitRepoSync._try_fetch_commit``),
which makes the sync a real delta and re-ingests exactly the files that
changed. Only when the commit is unreachable (force-pushed away, or a host
that refuses fetch-by-SHA) does the snapshot path run, and then a file
that changed between the lost commit and HEAD keeps its previous content
until the next delta sync touches it or the owner runs ``/reprocess``. It
is never duplicated.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Iterable, Optional

from shared.database import get_database, Object
from shared.utils.logging import get_logger

logger = get_logger()

# Where the datasets volume is mounted inside the processing container.
# The watcher reports container paths; ``get_data_from_folder`` stores the
# HOST path (``DATASETS_PATH``) in ``Object.link`` for local live folders.
CONTAINER_DATASETS_DIR = "/app/datasets"

# Rows per ``IN`` clause: pg8000 caps a statement at 65535 binds.
_IN_CHUNK = 1000

# A path no real file has, used to learn an adapter's link shape.
_PROBE_NAME = "__latentlab_link_probe__"


def host_path(file_path: str) -> str:
    """Translate a container path under the datasets mount to the host path
    the legacy ingest stored (same rule as ``file_deletion``)."""
    datasets_path = os.getenv("DATASETS_PATH", "")
    if datasets_path and file_path.startswith(CONTAINER_DATASETS_DIR):
        return file_path.replace(CONTAINER_DATASETS_DIR, datasets_path, 1)
    return file_path


def build_source_adapter(dataset):
    """The dataset's live-source adapter, or None for a local folder or when
    the adapter cannot be built (logged)."""
    if not getattr(dataset, "source_type", None):
        return None
    try:
        from shared.live_sources import build_adapter

        return build_adapter(dataset)
    except Exception as e:  # noqa: BLE001 — never fail a sync over a link
        logger.warning(
            f"live_source[{getattr(dataset, 'id', '?')}]: failed to build "
            f"adapter for link resolution ({e}); falling back to file://"
        )
        return None


def link_for_item(adapter, item_id: str) -> str:
    """The ``Object.link`` the ingest stores for ``item_id`` under
    ``adapter`` (None = local folder): the adapter's link, else file://."""
    if adapter is None:
        return f"file://{host_path(item_id)}"
    try:
        link = adapter.link_for(item_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(
            f"live_source: link_for({item_id!r}) failed ({e}); "
            f"falling back to file://"
        )
        link = None
    return link or f"file://{item_id}"


def object_links_for_files(dataset, files: Iterable[str], adapter=None) -> dict:
    """``{file: link}`` for every file, resolved the way the ingest stores
    links for this dataset. The adapter is built once."""
    files = list(files)
    if not files:
        return {}
    if adapter is None:
        adapter = build_source_adapter(dataset)
    return {f: link_for_item(adapter, f) for f in files}


def strip_fragment(link: str) -> str:
    """Author-chunked regions (ADR-058) store ``<blob url>#L<s>-L<e>``; the
    file identity is the part before the fragment."""
    return link.split("#", 1)[0] if link else link


def existing_identifiers_by_link(dataset_id: int, links: Iterable[str]) -> dict:
    """``{link: identifier}`` for the given links that exist on the dataset
    (first row per link; fragments stripped so an author-chunked file
    matches its bare blob URL)."""
    wanted = {strip_fragment(l) for l in links if l}
    if not wanted:
        return {}
    found: dict = {}
    with next(get_database()) as session:
        wanted_list = sorted(wanted)
        for i in range(0, len(wanted_list), _IN_CHUNK):
            chunk = wanted_list[i : i + _IN_CHUNK]
            rows = (
                session.query(Object.link, Object.identifier)
                .filter(Object.dataset_id == dataset_id)
                .filter(Object.link.in_(chunk))
                .all()
            )
            for link, identifier in rows:
                found.setdefault(link, identifier)
        # Author-chunked rows carry a fragment, so an exact IN never finds
        # them; look those up by prefix only for links still unmatched.
        missing = [l for l in wanted_list if l not in found]
        if missing:
            from sqlalchemy import or_

            for i in range(0, len(missing), _IN_CHUNK):
                chunk = missing[i : i + _IN_CHUNK]
                rows = (
                    session.query(Object.link, Object.identifier)
                    .filter(Object.dataset_id == dataset_id)
                    .filter(or_(*[Object.link.like(l + "#%") for l in chunk]))
                    .all()
                )
                for link, identifier in rows:
                    found.setdefault(strip_fragment(link), identifier)
    return found


def find_existing_file_identifiers(dataset, files: Iterable[str], adapter=None) -> dict:
    """``{file: identifier}`` for the files that are already ingested in
    ``dataset`` — source-aware (adapter links for live-URL datasets, host
    ``file://`` paths for local folders). Files not present are absent."""
    links = object_links_for_files(dataset, files, adapter=adapter)
    if not links:
        return {}
    by_link = existing_identifiers_by_link(dataset.id, links.values())
    return {
        f: by_link[strip_fragment(link)]
        for f, link in links.items()
        if strip_fragment(link) in by_link
    }


def link_prefix_for(adapter, work_tree: Optional[str]) -> Optional[str]:
    """The prefix every link of a file under ``work_tree`` carries, learned
    by asking the adapter for a path no file has. None when the adapter's
    links are not path-shaped (e.g. Drive ids resolved via a manifest)."""
    if not work_tree:
        return None
    probe = os.path.join(work_tree, _PROBE_NAME)
    link = link_for_item(adapter, probe)
    if link and link.endswith(_PROBE_NAME):
        return link[: -len(_PROBE_NAME)]
    return None


@dataclass
class FullStateReconciliation:
    """Outcome of comparing a full-state change set with the dataset."""

    new_files: list = field(default_factory=list)       # not in the dataset → ingest
    unchanged_files: list = field(default_factory=list)  # link present → skip
    deleted_files: list = field(default_factory=list)   # item ids in the dataset, gone from the tree
    unmatched_links: list = field(default_factory=list)  # dataset links not under the tree's link prefix

    def summary(self) -> str:
        return (
            f"{len(self.unchanged_files)} unchanged (skipped), "
            f"{len(self.new_files)} new, {len(self.deleted_files)} deleted"
            + (
                f", {len(self.unmatched_links)} link(s) outside the source tree left alone"
                if self.unmatched_links
                else ""
            )
        )


def reconcile_full_state(
    dataset_id: int,
    files: Iterable[str],
    adapter,
    work_tree: Optional[str] = None,
) -> FullStateReconciliation:
    """Apply a full-state change set (the ENTIRE current tree as ``files``)
    as a snapshot against the legacy ``object`` rows of ``dataset_id``.

    Files whose link the dataset already holds are unchanged (skipped);
    files it does not hold are new; links the dataset holds under the
    tree's link prefix that no file produces are deleted (returned as the
    work-tree item ids ``file_deletion`` expects). Links that do not share
    the prefix — an adapter whose links are not path-shaped, or rows from
    a different ref — are reported but never deleted.
    """
    files = list(files)
    if work_tree is None:
        work_tree = getattr(adapter, "work_tree", None)
    tree_links = {f: link_for_item(adapter, f) for f in files}
    tree_link_set = {strip_fragment(l) for l in tree_links.values()}

    with next(get_database()) as session:
        db_links = {
            strip_fragment(link)
            for (link,) in session.query(Object.link)
            .filter(Object.dataset_id == dataset_id, Object.link.isnot(None))
            .distinct()
            .all()
            if link
        }

    rec = FullStateReconciliation()
    for f, link in tree_links.items():
        if strip_fragment(link) in db_links:
            rec.unchanged_files.append(f)
        else:
            rec.new_files.append(f)

    orphans = db_links - tree_link_set
    if orphans:
        prefix = link_prefix_for(adapter, work_tree)
        for link in sorted(orphans):
            if prefix and link.startswith(prefix) and work_tree:
                rel = link[len(prefix):]
                rec.deleted_files.append(os.path.join(work_tree, rel))
            else:
                rec.unmatched_links.append(link)
        if rec.unmatched_links:
            logger.warning(
                f"live_source[{dataset_id}]: full-state sync found "
                f"{len(rec.unmatched_links)} object link(s) that do not match "
                f"the source tree's link shape (prefix={prefix!r}); leaving "
                f"them in place, e.g. {rec.unmatched_links[0]!r}"
            )
    return rec
