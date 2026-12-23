"""Symbolic links are never followed or read by the ingest walkers.

A link inside a watched folder or a synced repository can point anywhere on
the worker's disk (``/etc``, another dataset's tree, the object store's
data directory), so every path that lists or reads files refuses one — the
file itself or any directory between the root and it. Temp trees with a
link to a file OUTSIDE the tree pin:

- ``git_sync.symlink_in_path`` and ``GitRepoSync._walk_processable_relpaths``
  / ``_accepts_rel`` (the diff path);
- ``FolderSourceAdapter._walk_processable``;
- ``ingest_v2._materialize_delivery`` (the v2 sync's reader);
- ``utils.file_io._read_path_bytes`` (the legacy folder reader).
"""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
PS_DIR = os.path.join(ROOT, "processing_server")
for p in (ROOT, PS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)


def _evict_stubbed_shared():
    """Other suites in the same process may leave a stub ``shared`` module
    (not a package) in ``sys.modules``; drop it so the real one imports."""
    stub = sys.modules.get("shared")
    if stub is not None and not hasattr(stub, "__path__"):
        for name in list(sys.modules):
            if name == "shared" or name.startswith("shared."):
                del sys.modules[name]


@pytest.fixture(autouse=True)
def _real_shared():
    _evict_stubbed_shared()


def _tree(tmp_path):
    """root/ with a real file, a nested real file, a link to an outside
    file, a link to an outside directory holding a file, and a link to an
    inside file."""
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("outside secret")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "deep.md").write_text("outside deep")

    root = tmp_path / "root"
    (root / "docs").mkdir(parents=True)
    (root / "real.md").write_text("real")
    (root / "docs" / "nested.md").write_text("nested")
    os.symlink(outside / "secret.md", root / "linked.md")
    os.symlink(outside_dir, root / "linked_dir")
    os.symlink(root / "real.md", root / "inside_link.md")
    return root


def test_symlink_in_path_sees_the_file_and_every_component(tmp_path):
    import git_sync

    root = _tree(tmp_path)
    assert git_sync.symlink_in_path(str(root), str(root / "real.md")) is False
    assert git_sync.symlink_in_path(str(root), str(root / "docs" / "nested.md")) is False
    assert git_sync.symlink_in_path(str(root), str(root / "linked.md")) is True
    assert git_sync.symlink_in_path(str(root), str(root / "linked_dir" / "deep.md")) is True
    assert git_sync.symlink_in_path(str(root), str(root / "inside_link.md")) is True
    # Outside the root altogether is never acceptable either.
    assert git_sync.symlink_in_path(str(root), str(tmp_path / "outside" / "secret.md")) is True
    # A missing file (a deletion) that is not a link passes the check.
    assert git_sync.symlink_in_path(str(root), str(root / "gone.md")) is False


def test_git_walker_and_diff_filter_skip_links(tmp_path):
    import git_sync

    root = _tree(tmp_path)
    sync = git_sync.GitRepoSync(dataset_id=1, source_url="https://github.com/example/repo.git", source_ref="main")
    sync.work_tree = str(root)
    assert sorted(sync._walk_processable_relpaths()) == ["docs/nested.md", "real.md"]
    # The diff path goes through _accepts_rel with git's relative names.
    assert sync._accepts_rel("real.md") is True
    assert sync._accepts_rel("linked.md") is False
    assert sync._accepts_rel("linked_dir/deep.md") is False
    assert sync._accepts_rel("inside_link.md") is False
    assert sync._accepts_rel("docs/gone.md") is True  # a deletion: nothing on disk to refuse


def test_folder_adapter_walk_skips_links(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    monkeypatch.setenv("LATENTLAB_LOCAL_FOLDER_ROOTS", str(tmp_path))
    from live_sources.folder_adapter import FolderSourceAdapter

    adapter = FolderSourceAdapter(dataset_id=3, source_url=str(root))
    assert adapter._walk_processable() == ["docs/nested.md", "real.md"]


def test_v2_sync_reader_skips_links(tmp_path):
    import ingest_v2

    root = _tree(tmp_path)

    class _Adapter:
        def __init__(self, work_tree):
            self.work_tree = str(work_tree)

        def link_for(self, identifier):
            return f"file://{identifier}"

    adapter = _Adapter(root)
    skipped: dict = {}
    assert ingest_v2._materialize_delivery(adapter, str(root / "real.md"), skipped=skipped) is not None
    assert ingest_v2._materialize_delivery(adapter, str(root / "linked.md"), skipped=skipped) is None
    assert ingest_v2._materialize_delivery(adapter, str(root / "linked_dir" / "deep.md"), skipped=skipped) is None
    assert ingest_v2._materialize_delivery(adapter, str(root / "inside_link.md"), skipped=skipped) is None
    assert skipped == {ingest_v2.SKIP_SYMLINK: 3}


def test_legacy_reader_refuses_links(tmp_path):
    from processing_server.utils.file_io import _read_path_bytes

    root = _tree(tmp_path)
    assert _read_path_bytes(str(root / "real.md")) == b"real"
    assert _read_path_bytes(str(root / "linked.md")) is None
    assert _read_path_bytes(str(root / "inside_link.md")) is None


def test_every_git_runs_with_symlinks_off_and_prompts_disabled(monkeypatch):
    """``_run_git`` adds ``-c core.symlinks=false`` to every invocation and
    ``GIT_TERMINAL_PROMPT=0`` to its environment, so a repository's own
    symlinks are checked out as plain files and a bad credential fails
    instead of hanging on a prompt."""
    import asyncio

    import git_sync

    seen = {}

    class _Proc:
        returncode = 0

        async def communicate(self):
            return b"out\n", b""

    async def fake_exec(*argv, cwd=None, env=None, stdout=None, stderr=None):
        seen["argv"] = list(argv)
        seen["env"] = dict(env or {})
        return _Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    out = asyncio.run(
        git_sync._run_git(["fetch", "--", "https://github.com/x/y.git", "main"], env={"GIT_CONFIG_COUNT": "1"})
    )
    assert out == "out\n"
    assert seen["argv"][:3] == ["git", "-c", "core.symlinks=false"]
    assert seen["argv"][3:] == ["fetch", "--", "https://github.com/x/y.git", "main"]
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0" and seen["env"]["GIT_CONFIG_COUNT"] == "1"
