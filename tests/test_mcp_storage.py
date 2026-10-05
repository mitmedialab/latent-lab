"""Tests for ``latentlab.mcp.storage`` (ADR-055).

The credentials store is a leaf module with no MCP dependency, so we
load it directly via importlib.
"""

from __future__ import annotations

import importlib.util
import os
import stat
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def storage_module():
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)
    spec = importlib.util.spec_from_file_location(
        "latentlab_mcp_storage_test",
        os.path.join(repo_root, "python", "src", "latentlab", "mcp", "storage.py"),
    )
    m = importlib.util.module_from_spec(spec)
    sys.modules["latentlab_mcp_storage_test"] = m
    spec.loader.exec_module(m)
    return m


def test_get_returns_none_when_empty(storage_module, tmp_path):
    store = storage_module.CredentialsStore(path=tmp_path / "creds.json")
    assert store.get("https://example.test") is None


def test_put_then_get_round_trips(storage_module, tmp_path):
    store = storage_module.CredentialsStore(path=tmp_path / "creds.json")
    cred = storage_module.StoredCredential(
        api_url="https://example.test",
        api_key="lk_live_abc",
        api_key_prefix="lk_live_a",
        user_email="u@example.test",
    )
    store.put(cred)
    out = store.get("https://example.test")
    assert out is not None
    assert out.api_key == "lk_live_abc"
    assert out.api_key_prefix == "lk_live_a"
    assert out.user_email == "u@example.test"


def test_trailing_slashes_normalised(storage_module, tmp_path):
    store = storage_module.CredentialsStore(path=tmp_path / "creds.json")
    store.put(
        storage_module.StoredCredential(
            api_url="https://example.test/", api_key="lk_live_xyz"
        )
    )
    assert store.get("https://example.test").api_key == "lk_live_xyz"
    assert store.get("https://example.test/").api_key == "lk_live_xyz"


def test_delete_removes_only_one_entry(storage_module, tmp_path):
    store = storage_module.CredentialsStore(path=tmp_path / "creds.json")
    store.put(storage_module.StoredCredential(api_url="https://a.test", api_key="lk_live_a"))
    store.put(storage_module.StoredCredential(api_url="https://b.test", api_key="lk_live_b"))
    assert store.delete("https://a.test") is True
    assert store.get("https://a.test") is None
    assert store.get("https://b.test").api_key == "lk_live_b"
    # Idempotent: deleting again returns False, no exception.
    assert store.delete("https://a.test") is False


def test_file_is_user_only_readable(storage_module, tmp_path):
    p = tmp_path / "creds.json"
    store = storage_module.CredentialsStore(path=p)
    store.put(storage_module.StoredCredential(api_url="https://a.test", api_key="lk_live_a"))
    mode = stat.S_IMODE(os.stat(p).st_mode)
    # Owner read+write only — no group/world bits.
    assert mode & 0o077 == 0
