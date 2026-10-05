"""ADR-059: GitSourceAdapter.from_dataset composes is_supported_extension
with dataset.settings.exclude_extensions.

The composition rule: a file passes iff
    is_supported_extension(path) AND
    splitext(path)[1].lower() NOT IN dataset.settings.exclude_extensions

This test pins the predicate construction at the registry hook so a
future refactor (e.g. moving the composition into a shared helper)
doesn't silently break the contract.

Stubs git_sync.GitRepoSync because the real implementation does heavy
clone/fetch work at __init__ time we don't want here.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_shared_live_sources(monkeypatch):
    """Load shared.live_sources without triggering shared/__init__.py,
    which transitively imports aiohttp etc. that aren't in the
    unit-test image.

    All sys.modules writes go through ``monkeypatch.setitem`` so the
    real ``shared`` package is restored after the test. Without that
    cleanup, sibling test modules that do ``from shared import
    is_vision_embedding_enabled`` would resolve against this minimal
    stub and ImportError."""
    # Make `shared` a minimal package shim that has a real __path__ so
    # `from shared.live_sources import ...` resolves through filesystem
    # without executing shared/__init__.py's heavy AI-client imports.
    shared_pkg = types.ModuleType("shared")
    shared_pkg.__path__ = [os.path.join(REPO_ROOT, "shared")]
    monkeypatch.setitem(sys.modules, "shared", shared_pkg)

    # Load shared.live_sources directly from its file.
    spec = importlib.util.spec_from_file_location(
        "shared.live_sources",
        os.path.join(REPO_ROOT, "shared", "live_sources.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "shared.live_sources", mod)
    spec.loader.exec_module(mod)

    # Same for shared.utils.logging which live_sources / git_sync read.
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


@pytest.fixture
def adapter_module(monkeypatch):
    """Load GitSourceAdapter without dragging in the rest of the
    processing-server. Stubs out GitRepoSync so __init__ doesn't run
    real git commands; stubs out utils.data.is_supported_extension to
    a small test allowlist; stubs out the crypto decrypt to a no-op."""
    pytest.importorskip("pydantic")

    # Snapshot whatever sibling tests have left in sys.modules under
    # `shared*` and remove those entries during this test. monkeypatch
    # restores the originals on teardown so subsequent tests see the
    # real `shared` package (which exports symbols like
    # `is_vision_embedding_enabled` from shared/__init__.py).
    for k in list(sys.modules.keys()):
        if k == "shared" or k.startswith("shared."):
            monkeypatch.delitem(sys.modules, k, raising=False)

    _load_shared_live_sources(monkeypatch)

    # Ensure processing_server/ is importable so the adapter can do
    # `from git_sync import GitRepoSync` and `from utils.data import ...`.
    monkeypatch.syspath_prepend(os.path.join(REPO_ROOT, "processing_server"))
    monkeypatch.syspath_prepend(REPO_ROOT)

    # Stub the GitRepoSync constructor — we never actually run git here.
    captured = {}
    fake_git_sync = types.ModuleType("git_sync")

    class _FakeSync:
        def __init__(self, **kwargs):
            captured["kwargs"] = kwargs
            self.kwargs = kwargs

    fake_git_sync.GitRepoSync = _FakeSync
    monkeypatch.setitem(sys.modules, "git_sync", fake_git_sync)

    # Stub utils.data.is_supported_extension to a tiny allowlist so the
    # test is independent of the real supported-extension table.
    fake_utils = types.ModuleType("utils")
    fake_utils_data = types.ModuleType("utils.data")

    def _fake_is_supported(path: str) -> bool:
        return os.path.splitext(path)[1].lower() in {".py", ".ts", ".json", ".csv"}

    fake_utils_data.is_supported_extension = _fake_is_supported
    fake_utils.data = fake_utils_data
    monkeypatch.setitem(sys.modules, "utils", fake_utils)
    monkeypatch.setitem(sys.modules, "utils.data", fake_utils_data)

    # Crypto stub — we only need decrypt(None) to be benign here so we
    # skip loading the real Fernet machinery and its dependencies.
    fake_crypto = types.ModuleType("shared.auth.crypto")
    fake_crypto.decrypt = lambda x: None if x is None else "decrypted"
    monkeypatch.setitem(sys.modules, "shared.auth.crypto", fake_crypto)

    from processing_server.live_sources import git_adapter

    return git_adapter, captured


def _make_dataset(settings=None):
    """Minimal dataset shim — only the attributes from_dataset reads."""
    d = types.SimpleNamespace()
    d.id = 42
    d.source_url = "https://github.com/example/repo.git"
    d.source_ref = "main"
    d.auth_secret_ciphertext = None
    d.settings = settings or {}
    return d


def test_no_exclusion_uses_bare_allowlist(adapter_module):
    """With no exclude_extensions set, the predicate is exactly
    is_supported_extension. We verify by passing in a file that
    the allowlist accepts and confirming it passes."""
    git_adapter, captured = adapter_module
    git_adapter.GitSourceAdapter.from_dataset(_make_dataset())
    predicate = captured["kwargs"]["is_processable"]
    assert predicate("foo.py") is True
    assert predicate("foo.json") is True  # supported, no exclusion
    assert predicate("foo.unknown") is False  # not in allowlist


def test_exclusion_filters_supported_files(adapter_module):
    """Excluded extensions get rejected even though the allowlist
    would otherwise accept them. This is the headline use case from
    ADR-059: a user excluding `.json` and `.csv` to clean noise."""
    git_adapter, captured = adapter_module
    ds = _make_dataset({"exclude_extensions": [".json", ".csv"]})
    git_adapter.GitSourceAdapter.from_dataset(ds)
    predicate = captured["kwargs"]["is_processable"]
    assert predicate("src/foo.py") is True
    assert predicate("src/foo.ts") is True
    assert predicate("data/big.json") is False
    assert predicate("fixtures/x.csv") is False


def test_exclusion_case_insensitive_match(adapter_module):
    """A repo with uppercase-extension files (e.g. README.MD) should
    still be filtered if the exclusion list contains the lowercase
    form. The list is stored canonical-lowercase already; the
    predicate compares lowercased file extensions."""
    git_adapter, captured = adapter_module
    ds = _make_dataset({"exclude_extensions": [".json"]})
    git_adapter.GitSourceAdapter.from_dataset(ds)
    predicate = captured["kwargs"]["is_processable"]
    assert predicate("PACKAGE.JSON") is False
    assert predicate("Package.Json") is False


def test_unsupported_extension_still_rejected_with_exclusion_set(adapter_module):
    """Adding an exclusion list doesn't accidentally widen the
    allowlist. Files outside SUPPORTED_EXTENSIONS still get filtered
    first."""
    git_adapter, captured = adapter_module
    ds = _make_dataset({"exclude_extensions": [".json"]})
    git_adapter.GitSourceAdapter.from_dataset(ds)
    predicate = captured["kwargs"]["is_processable"]
    assert predicate("binary.bin") is False
    assert predicate("README") is False
