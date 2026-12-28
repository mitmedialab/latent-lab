"""Regression: _fetch_and_checkout must honor need_full_history.

A --depth=1 fetch re-shallows a repo even if it was previously
unshallowed. For author-chunking datasets (need_full_history=True) the
incremental fetch must stay full-depth; otherwise every sync tick
re-shallows what _ensure_cloned_locked just unshallowed, starving
`git blame` and churning the shallow boundary — which silently drops
pushed commits from the map.

Loads git_sync directly with a minimal `shared` shim so we don't drag
in shared/__init__.py's heavy AI-client imports.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_git_sync(monkeypatch):
    """Import processing_server/git_sync.py without executing
    shared/__init__.py. All sys.modules writes go through monkeypatch
    so sibling tests see the real packages afterward."""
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


def _capture_fetch(monkeypatch, git_sync, *, need_full_history):
    calls = []

    async def fake_run_git(args, cwd=None, log_args=None, timeout=None, env=None):
        calls.append(list(args))
        return ""

    monkeypatch.setattr(git_sync, "_run_git", fake_run_git)

    sync = git_sync.GitRepoSync(
        dataset_id=1,
        source_url="https://github.com/example/repo.git",
        source_ref="main",
        need_full_history=need_full_history,
    )
    asyncio.run(sync._fetch_and_checkout())

    fetch_calls = [c for c in calls if c and c[0] == "fetch"]
    assert len(fetch_calls) == 1, fetch_calls
    return fetch_calls[0]


def test_full_history_fetch_is_not_shallow(monkeypatch):
    git_sync = _load_git_sync(monkeypatch)
    fetch_args = _capture_fetch(monkeypatch, git_sync, need_full_history=True)
    assert "--depth=1" not in fetch_args


def test_default_fetch_stays_shallow(monkeypatch):
    git_sync = _load_git_sync(monkeypatch)
    fetch_args = _capture_fetch(monkeypatch, git_sync, need_full_history=False)
    assert "--depth=1" in fetch_args
