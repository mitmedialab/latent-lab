"""Tests for ``shared.live_sources`` — the URL-sourced adapter registry.

Covers:
- Static spec catalogue (git + push registered with the right flags).
- ``LiveSourceChangeSet`` shape + emptiness semantics.
- ``LiveSourceItem`` dataclass defaults.
- ``ingest_push_batch`` validation, idempotency, atomic write.
- ``soft_delete_push_items`` writes the deletion-flagged batch.
- ``github_blob_url`` and ``working_tree_path`` helpers.
- ``build_adapter`` raises a clean error for unknown source types.

These are pure-Python tests with no DB, no network. We bypass
``shared/__init__.py`` (which eagerly loads AI providers) by loading
``shared.live_sources`` directly via ``importlib`` — same pattern other
shared-internals tests use when avoiding heavy provider deps.

See ADR-052 / ADR-053.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import tempfile
import types

import pytest


# ---------------------------------------------------------------------------
# Module loader (avoids triggering shared/__init__.py and its provider imports)
# ---------------------------------------------------------------------------


def _load_live_sources():
    """Load shared/live_sources.py without importing the rest of `shared`."""
    if "shared.live_sources" in sys.modules:
        return sys.modules["shared.live_sources"]

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.live_sources")
    sys.modules["shared.utils.logging"] = log_stub

    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)
    path = os.path.join(repo_root, "shared", "live_sources.py")
    spec = importlib.util.spec_from_file_location("shared.live_sources", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["shared.live_sources"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def ls():
    return _load_live_sources()


# ---------------------------------------------------------------------------
# Registry contents
# ---------------------------------------------------------------------------


def test_registry_contains_git_with_expected_flags(ls):
    spec = ls.get_source_spec("git")
    assert spec is not None
    assert spec.label == "Git repository"
    assert spec.materialises_on_disk is True
    assert spec.supports_webhooks is True
    assert spec.provides_embeddings is False
    assert spec.is_multi_tenant is False
    assert spec.accepts_push is False
    assert spec.default_sync_interval_seconds == 300


def test_registry_contains_push_with_push_flags(ls):
    spec = ls.get_source_spec("push")
    assert spec is not None
    assert spec.materialises_on_disk is False
    assert spec.provides_embeddings is True
    assert spec.is_multi_tenant is True
    assert spec.accepts_push is True
    # Push sources poll more aggressively because batches are local file moves.
    assert spec.default_sync_interval_seconds == 60


def test_all_source_specs_returns_a_list(ls):
    specs = ls.all_source_specs()
    keys = {s.source_type for s in specs}
    assert {"git", "push"}.issubset(keys)


def test_unknown_source_type_returns_none(ls):
    assert ls.get_source_spec("not-a-real-source") is None


def test_build_adapter_raises_for_unknown_type(ls):
    class FakeDataset:
        source_type = "totally-made-up"

    with pytest.raises(ValueError, match="Unknown live source type"):
        ls.build_adapter(FakeDataset())


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------


def test_change_set_emptiness(ls):
    cs = ls.LiveSourceChangeSet()
    assert cs.is_empty() is True
    cs.new_files.append("a")
    assert cs.is_empty() is False


def test_change_set_as_watcher_changes_returns_dict_shape(ls):
    cs = ls.LiveSourceChangeSet(
        new_files=["a"],
        modified_files=["b"],
        deleted_files=["c"],
        renamed_files=[("x", "y")],
    )
    out = cs.as_watcher_changes()
    assert out == {
        "new_files": ["a"],
        "modified_files": ["b"],
        "deleted_files": ["c"],
        "renamed_files": [("x", "y")],
    }


def test_live_source_item_defaults(ls):
    item = ls.LiveSourceItem(id="k", title="t", text="hello")
    assert item.link is None
    assert item.image is None
    assert item.embedding is None
    assert item.metadata == {}
    assert item.deleted is False


# ---------------------------------------------------------------------------
# GitHub URL builder
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,ref,rel,expected",
    [
        (
            "https://github.com/owner/repo.git",
            "main",
            "src/x.py",
            "https://github.com/owner/repo/blob/main/src/x.py",
        ),
        (
            "https://github.com/owner/repo",
            "dev",
            "/foo/bar.md",
            "https://github.com/owner/repo/blob/dev/foo/bar.md",
        ),
        # Trailing slash ok
        (
            "https://github.com/owner/repo/",
            "main",
            "x",
            "https://github.com/owner/repo/blob/main/x",
        ),
    ],
)
def test_github_blob_url_handles_common_shapes(ls, url, ref, rel, expected):
    assert ls.github_blob_url(url, ref, rel) == expected


def test_github_blob_url_returns_none_for_non_github_remotes(ls):
    assert ls.github_blob_url("https://gitlab.com/x/y.git", "main", "a.py") is None
    assert ls.github_blob_url("", "main", "x") is None


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def test_repos_root_and_working_tree_path(ls, monkeypatch):
    monkeypatch.setenv("GIT_REPOS_PATH", "/tmp/repos")
    assert ls.repos_root() == "/tmp/repos"
    assert ls.working_tree_path(42) == "/tmp/repos/42"


def test_live_sources_root_and_push_source_path(ls, monkeypatch):
    monkeypatch.setenv("LIVE_SOURCES_PATH", "/tmp/sources")
    assert ls.live_sources_root() == "/tmp/sources"
    assert ls.push_source_path("push", 7) == "/tmp/sources/push/7"


def test_generate_webhook_secret_shape(ls):
    s = ls.generate_webhook_secret()
    assert len(s) == 64
    assert all(c in "0123456789abcdef" for c in s)


# ---------------------------------------------------------------------------
# ingest_push_batch / soft_delete_push_items
# ---------------------------------------------------------------------------


def test_ingest_push_batch_writes_jsonl(ls, tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path))
    items = [
        {"dedupKey": "x:1", "text": "hello", "embedding": [0.1]},
        {"dedupKey": "x:2", "text": "world", "embedding": [0.2]},
    ]
    batch_id = ls.ingest_push_batch("push", 1, {"items": items})
    assert batch_id  # non-empty
    pending = tmp_path / "push" / "1" / "pending"
    assert pending.is_dir()
    files = list(pending.iterdir())
    assert len(files) == 1
    lines = files[0].read_text().splitlines()
    assert len(lines) == 2


def test_ingest_push_batch_is_idempotent_with_provided_batch_id(ls, tmp_path, monkeypatch):
    """Passing the same batch_id twice is a no-op (no double-write)."""
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path))
    fixed_id = "1700000000000-batchA"
    items = [{"dedupKey": "k1", "text": "hi"}]
    a = ls.ingest_push_batch("push", 2, {"batch_id": fixed_id, "items": items})
    b = ls.ingest_push_batch("push", 2, {"batch_id": fixed_id, "items": items})
    assert a == b == fixed_id
    pending = tmp_path / "push" / "2" / "pending"
    assert len(list(pending.iterdir())) == 1


def test_ingest_push_batch_rejects_empty_items(ls, tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path))
    with pytest.raises(ValueError, match="non-empty list"):
        ls.ingest_push_batch("push", 3, {"items": []})


def test_ingest_push_batch_rejects_items_missing_id(ls, tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path))
    with pytest.raises(ValueError, match="dedupKey or _id"):
        ls.ingest_push_batch("push", 4, {"items": [{"text": "no id"}]})


def test_soft_delete_push_items_writes_deletion_flagged_rows(ls, tmp_path, monkeypatch):
    monkeypatch.setenv("LIVE_SOURCES_PATH", str(tmp_path))
    batch_id = ls.soft_delete_push_items("push", 5, ["x:1", "x:2"])
    assert batch_id
    pending = tmp_path / "push" / "5" / "pending"
    files = list(pending.iterdir())
    assert len(files) == 1
    import json as _json
    rows = [_json.loads(line) for line in files[0].read_text().splitlines()]
    assert len(rows) == 2
    for r in rows:
        assert r["activeCollected"] is False
        assert r["dedupKey"] in {"x:1", "x:2"}
