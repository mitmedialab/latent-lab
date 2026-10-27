"""Full-state resync reconciliation for the legacy pipeline
(``processing_server/utils/live_reconcile.py``).

A pull-mode adapter answers with the WHOLE tree when its sync token is
unknown locally (the repos volume pruned by a rebuild, a force-push).
The legacy lane used to stage every file as new and, because a git- or
Drive-sourced object stores the adapter's URL rather than ``file://``,
ingest each one a second time beside the copy it already held.
"""

from __future__ import annotations

import importlib.util
import os
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location(
    "live_reconcile",
    os.path.join(REPO_ROOT, "processing_server", "utils", "live_reconcile.py"),
)
lr = importlib.util.module_from_spec(_spec)
sys.modules["live_reconcile"] = lr  # dataclasses resolve annotations through sys.modules
_spec.loader.exec_module(lr)  # type: ignore[union-attr]

ROOT = "/var/lib/latentlab/repos/441"
BLOB = "https://github.com/kevinfd/ai-news-discourse/blob/main/"


def git_link(path: str):
    return BLOB + os.path.relpath(path, ROOT)


def p(rel: str) -> str:
    return os.path.join(ROOT, rel)


def test_known_files_are_skipped_and_only_new_ones_staged():
    tree = [p("a.md"), p("b.md"), p("new.md")]
    known = [git_link(p("a.md")), git_link(p("b.md"))]
    rec = lr.reconcile_full_state(tree, git_link, known, namespace=BLOB)
    assert rec.new_paths == [p("new.md")]
    assert rec.known_paths == [p("a.md"), p("b.md")]
    assert rec.stale_links == []
    assert "2 already ingested" in rec.summary() and "1 new" in rec.summary()


def test_links_no_file_produces_are_stale_only_inside_the_namespace():
    tree = [p("a.md")]
    known = [
        git_link(p("a.md")),
        git_link(p("gone.md")),                      # removed from the repo
        "file:///app/tmp/extracted/img-17.png",      # an extracted image: not the tree's to vouch for
    ]
    rec = lr.reconcile_full_state(tree, git_link, known, namespace=BLOB)
    assert rec.stale_links == [git_link(p("gone.md"))]
    # no namespace → never delete
    assert lr.reconcile_full_state(tree, git_link, known).stale_links == []


def test_author_chunk_fragments_count_as_the_file():
    """ADR-058 objects carry ``#L<start>-L<end>`` on the file's blob URL;
    every region belongs to the one path the tree lists."""
    tree = [p("src/main.py")]
    known = [git_link(p("src/main.py")) + "#L1-L40", git_link(p("src/main.py")) + "#L41-L90"]
    rec = lr.reconcile_full_state(tree, git_link, known, namespace=BLOB)
    assert rec.new_paths == [] and rec.known_paths == tree and rec.stale_links == []


def test_empty_dataset_takes_the_whole_tree():
    tree = [p("a.md"), p("b.md")]
    rec = lr.reconcile_full_state(tree, git_link, [], namespace=BLOB)
    assert rec.new_paths == tree and rec.known_paths == [] and rec.stale_links == []


def test_file_link_fallback_matches_the_legacy_store():
    """An adapter without a public URL (the server-local ``folder`` source)
    answers None; the pipeline stores ``file://<path>`` and so does the
    reconciliation."""
    tree = [p("doc.txt")]
    rec = lr.reconcile_full_state(tree, lambda _path: None, [f"file://{p('doc.txt')}"], namespace=f"file://{ROOT}/")
    assert rec.known_paths == tree and rec.new_paths == []


def test_namespace_is_probed_from_the_adapter():
    assert lr.link_namespace(git_link, ROOT) == BLOB
    assert lr.link_namespace(lambda _path: None, ROOT) == f"file://{ROOT}/"
    # Drive-style links are keyed by file id, not path: no namespace, no deletion
    assert lr.link_namespace(lambda _path: "https://drive.google.com/file/d/abc/view", ROOT) is None
    assert lr.link_namespace(git_link, None) is None


def test_link_for_errors_fall_back_to_file():
    def boom(_path):
        raise ValueError("outside the work tree")

    assert lr.link_for_path(boom, "/x/y.md") == "file:///x/y.md"


def test_apply_full_state_rewrites_the_change_set_in_place():
    import asyncio
    from types import SimpleNamespace

    cs = SimpleNamespace(
        new_files=[p("a.md"), p("new.md")], modified_files=[], deleted_files=[],
        renamed_files=[], full_state=True,
    )
    known = [git_link(p("a.md")) + "#L1-L9", git_link(p("gone.md")), "file:///tmp/x.png"]
    deleted: list[list[str]] = []
    logged: list[str] = []

    async def delete_links(links):
        deleted.append(list(links))

    rec = asyncio.run(lr.apply_full_state(cs, git_link, ROOT, known, delete_links, log=logged.append))
    assert cs.new_files == [p("new.md")]            # the known file is not staged again
    assert cs.deleted_files == [] and cs.modified_files == []
    assert deleted == [[git_link(p("gone.md"))]]    # stale, inside the namespace; the png is left alone
    assert rec.known_paths == [p("a.md")]
    assert logged and "1 already ingested" in logged[0] and "1 stale" in logged[0]


def test_apply_full_state_deletes_nothing_without_a_namespace():
    import asyncio
    from types import SimpleNamespace

    cs = SimpleNamespace(new_files=[p("a.md")], modified_files=[], deleted_files=[], renamed_files=[], full_state=True)
    drive = lambda _path: "https://drive.google.com/file/d/abc/view"  # noqa: E731
    calls = []

    async def delete_links(links):
        calls.append(links)

    asyncio.run(lr.apply_full_state(cs, drive, ROOT, ["https://drive.google.com/file/d/old/view"], delete_links))
    assert calls == [] and cs.new_files == [p("a.md")]
