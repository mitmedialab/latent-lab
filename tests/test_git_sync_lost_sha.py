"""A git working tree that no longer holds ``last_synced_sha`` must not turn
into a full re-ingest.

The repos volume is pruned on every deployment rebuild, so the next sync
starts from a fresh ``--depth=1`` clone that does not contain the commit the
dataset last synced at. ``fetch_and_diff`` used to answer that with a
full-state change set (every file as new); on the legacy engine that was a
second copy of every object plus a complete re-embed.

Pins, with ``_run_git`` scripted:

* the lost commit is fetched by id (shallow, like the clone) and the sync
  becomes a real delta (``full_state=False``, only the changed files);
* when the remote refuses the fetch the full-state fallback is unchanged;
* a token that is not a commit id is never handed to ``git fetch``.

Loads git_sync directly with a minimal ``shared`` shim, as
test_git_sync_fetch_depth.py does.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OLD = "a" * 40
HEAD = "b" * 40


def _load_git_sync(monkeypatch):
    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)

    shared_pkg = types.ModuleType("shared")
    shared_pkg.__path__ = [os.path.join(REPO_ROOT, "shared")]
    monkeypatch.setitem(sys.modules, "shared", shared_pkg)

    utils_pkg = types.ModuleType("shared.utils")
    utils_pkg.__path__ = [os.path.join(REPO_ROOT, "shared", "utils")]
    monkeypatch.setitem(sys.modules, "shared.utils", utils_pkg)
    log_spec = importlib.util.spec_from_file_location(
        "shared.utils.logging",
        os.path.join(REPO_ROOT, "shared", "utils", "logging.py"),
    )
    log_mod = importlib.util.module_from_spec(log_spec)
    monkeypatch.setitem(sys.modules, "shared.utils.logging", log_mod)
    log_spec.loader.exec_module(log_mod)

    gs_spec = importlib.util.spec_from_file_location(
        "git_source",
        os.path.join(REPO_ROOT, "shared", "git_source.py"),
    )
    gs_mod = importlib.util.module_from_spec(gs_spec)
    monkeypatch.setitem(sys.modules, "shared.git_source", gs_mod)
    gs_spec.loader.exec_module(gs_mod)

    spec = importlib.util.spec_from_file_location(
        "git_sync",
        os.path.join(REPO_ROOT, "processing_server", "git_sync.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "git_sync", mod)
    spec.loader.exec_module(mod)
    return mod


def _scripted_sync(monkeypatch, git_sync, tmp_path, *, remote_serves_sha, last_sha=OLD):
    """A GitRepoSync over a fake git: the clone holds only HEAD; a fetch of
    ``OLD`` succeeds (and makes it present) only when the remote serves it."""
    calls: list[list[str]] = []
    present = {HEAD}

    async def fake_run_git(args, cwd=None, log_args=None, timeout=None, env=None):
        calls.append(list(args))
        cmd = args[0]
        if cmd == "rev-parse":
            return HEAD + "\n"
        if cmd == "cat-file":
            sha = args[-1].split("^", 1)[0]
            if sha in present:
                return ""
            raise git_sync.GitCommandError(f"git cat-file: {sha} missing")
        if cmd == "fetch":
            target = args[-1]
            if target == OLD:
                if not remote_serves_sha:
                    raise git_sync.GitCommandError(
                        "git fetch exited 128: fatal: remote error: "
                        "upload-pack: not our ref " + OLD
                    )
                present.add(OLD)
            return ""
        if cmd == "diff":
            assert args[-2] == OLD and args[-1] == HEAD
            return "M\0docs/a.md\0A\0docs/new.md\0D\0docs/gone.md\0"
        return ""

    monkeypatch.setattr(git_sync, "_run_git", fake_run_git)

    work_tree = str(tmp_path / "wt")
    os.makedirs(work_tree)
    sync = git_sync.GitRepoSync(
        dataset_id=7,
        source_url="https://github.com/example/repo.git",
        source_ref="main",
        auth_token="secret-token",
    )
    sync.work_tree = work_tree

    async def no_clone():
        return work_tree

    sync._ensure_cloned_locked = no_clone
    sync._walk_processable_relpaths = lambda: iter(["docs/a.md", "docs/b.md", "docs/new.md"])
    cs = asyncio.run(sync.fetch_and_diff(last_sha))
    return cs, calls, work_tree


def test_lost_commit_is_fetched_and_the_sync_is_a_delta(monkeypatch, tmp_path):
    git_sync = _load_git_sync(monkeypatch)
    cs, calls, wt = _scripted_sync(monkeypatch, git_sync, tmp_path, remote_serves_sha=True)

    assert cs.full_state is False
    assert cs.head_sha == HEAD
    assert cs.modified_files == [os.path.join(wt, "docs/a.md")]
    assert cs.new_files == [os.path.join(wt, "docs/new.md")]
    assert cs.deleted_files == [os.path.join(wt, "docs/gone.md")]

    sha_fetches = [c for c in calls if c[0] == "fetch" and c[-1] == OLD]
    assert len(sha_fetches) == 1
    # Shallow like the clone; the URL in argv is the plain one (the token
    # authenticates through the environment — test_git_sync_hardening.py).
    assert "--depth=1" in sha_fetches[0]
    assert sha_fetches[0][-2] == "https://github.com/example/repo.git"
    assert "secret-token" not in " ".join(sha_fetches[0])


def test_unreachable_commit_falls_back_to_full_state(monkeypatch, tmp_path):
    git_sync = _load_git_sync(monkeypatch)
    cs, calls, wt = _scripted_sync(monkeypatch, git_sync, tmp_path, remote_serves_sha=False)

    assert cs.full_state is True
    assert sorted(cs.new_files) == sorted(
        os.path.join(wt, p) for p in ("docs/a.md", "docs/b.md", "docs/new.md")
    )
    assert cs.modified_files == [] and cs.deleted_files == []
    assert [c for c in calls if c[0] == "diff"] == []
    assert len([c for c in calls if c[0] == "fetch" and c[-1] == OLD]) == 1


def test_non_commit_token_is_never_fetched(monkeypatch, tmp_path):
    git_sync = _load_git_sync(monkeypatch)
    cs, calls, _ = _scripted_sync(
        monkeypatch, git_sync, tmp_path, remote_serves_sha=True, last_sha="not a sha; rm -rf"
    )
    assert cs.full_state is True
    fetches = [c for c in calls if c[0] == "fetch"]
    assert len(fetches) == 1 and fetches[0][-1] == "main"


def test_known_commit_needs_no_recovery_fetch(monkeypatch, tmp_path):
    git_sync = _load_git_sync(monkeypatch)
    cs, calls, _ = _scripted_sync(monkeypatch, git_sync, tmp_path, remote_serves_sha=True, last_sha=HEAD)
    assert cs.is_empty() and cs.full_state is False
    assert len([c for c in calls if c[0] == "fetch"]) == 1
