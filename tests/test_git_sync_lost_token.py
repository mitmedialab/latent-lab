"""A fresh depth-1 clone does not hold the last synced commit (the repos
volume is pruned by every "Rebuild deployment" run). ``fetch_and_diff``
must fetch that one commit by sha and diff incrementally — the full-state
resync is the fallback for a sha the remote no longer serves.

Loads git_sync with the same minimal ``shared`` shim as
test_git_sync_fetch_depth.py.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import types

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAST = "203a63d0db1065f17c715e6266ca201ff2a6f913"
HEAD = "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"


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
        "shared.utils.logging", os.path.join(REPO_ROOT, "shared", "utils", "logging.py"))
    log_mod = importlib.util.module_from_spec(log_spec)
    monkeypatch.setitem(sys.modules, "shared.utils.logging", log_mod)
    log_spec.loader.exec_module(log_mod)
    gs_spec = importlib.util.spec_from_file_location(
        "shared.git_source", os.path.join(REPO_ROOT, "shared", "git_source.py"))
    gs_mod = importlib.util.module_from_spec(gs_spec)
    monkeypatch.setitem(sys.modules, "shared.git_source", gs_mod)
    gs_spec.loader.exec_module(gs_mod)
    spec = importlib.util.spec_from_file_location(
        "git_sync", os.path.join(REPO_ROOT, "processing_server", "git_sync.py"))
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "git_sync", mod)
    spec.loader.exec_module(mod)
    return mod


def _run(monkeypatch, tmp_path, *, sha_fetch_ok: bool):
    git_sync = _load_git_sync(monkeypatch)
    calls: list[list[str]] = []
    present = {HEAD}

    async def fake_run_git(args, cwd=None, env=None, timeout=None, log_args=None):
        calls.append(list(args))
        if args[0] == "rev-parse":
            return HEAD + "\n"
        if args[0] == "cat-file":
            sha = args[2].split("^")[0]
            if sha in present:
                return ""
            raise git_sync.GitCommandError(f"missing {sha}")
        if args[0] == "fetch" and args[-1] == LAST:
            if not sha_fetch_ok:
                raise git_sync.GitCommandError("upload-pack: not our ref")
            present.add(LAST)
            return ""
        if args[0] == "diff":
            return "M\0changed.md\0A\0added.md\0"
        return ""

    monkeypatch.setattr(git_sync, "_run_git", fake_run_git)
    monkeypatch.setattr(git_sync, "working_tree_path", lambda _id: str(tmp_path))
    sync = git_sync.GitRepoSync(dataset_id=441, source_url="https://github.com/example/repo.git", source_ref="main")

    async def no_clone():
        return str(tmp_path)

    async def no_fetch():
        return None

    monkeypatch.setattr(sync, "_ensure_cloned_locked", no_clone)
    monkeypatch.setattr(sync, "_fetch_and_checkout", no_fetch)
    for name in ("a.md", "b.md", "changed.md", "added.md"):
        (tmp_path / name).write_text(name)  # the diff parser's size cap stats each path
    cs = asyncio.run(sync.fetch_and_diff(LAST))
    return cs, calls


def test_lost_commit_is_fetched_by_sha_and_diffed_incrementally(monkeypatch, tmp_path):
    cs, calls = _run(monkeypatch, tmp_path, sha_fetch_ok=True)
    sha_fetches = [c for c in calls if c[0] == "fetch" and c[-1] == LAST]
    assert len(sha_fetches) == 1 and "--depth=1" in sha_fetches[0]
    assert cs.full_state is False
    assert [os.path.basename(f) for f in cs.modified_files] == ["changed.md"]
    assert [os.path.basename(f) for f in cs.new_files] == ["added.md"]
    assert cs.head_sha == HEAD


def test_unfetchable_commit_falls_back_to_full_state(monkeypatch, tmp_path):
    cs, calls = _run(monkeypatch, tmp_path, sha_fetch_ok=False)
    assert any(c[0] == "fetch" and c[-1] == LAST for c in calls)
    assert cs.full_state is True
    assert sorted(os.path.basename(f) for f in cs.new_files) == ["a.md", "added.md", "b.md", "changed.md"]
    assert not any(c[0] == "diff" for c in calls)


def test_known_commit_never_triggers_a_sha_fetch(monkeypatch, tmp_path):
    git_sync = _load_git_sync(monkeypatch)
    calls: list[list[str]] = []

    async def fake_run_git(args, cwd=None, env=None, timeout=None, log_args=None):
        calls.append(list(args))
        if args[0] == "rev-parse":
            return HEAD + "\n"
        if args[0] == "diff":
            return ""
        return ""

    monkeypatch.setattr(git_sync, "_run_git", fake_run_git)
    monkeypatch.setattr(git_sync, "working_tree_path", lambda _id: str(tmp_path))
    sync = git_sync.GitRepoSync(dataset_id=1, source_url="https://github.com/example/repo.git", source_ref="main")

    async def no_clone():
        return str(tmp_path)

    async def no_fetch():
        return None

    monkeypatch.setattr(sync, "_ensure_cloned_locked", no_clone)
    monkeypatch.setattr(sync, "_fetch_and_checkout", no_fetch)
    cs = asyncio.run(sync.fetch_and_diff(LAST))
    assert cs.full_state is False
    assert not (cs.new_files or cs.modified_files or cs.deleted_files or cs.renamed_files)
    assert not any(c[0] == "fetch" for c in calls)
