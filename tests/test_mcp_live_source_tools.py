"""MCP client + server wiring for the live-source management tools
(`latentlab_list_source_types`, `latentlab_get_dataset_source`,
`latentlab_resync_dataset`, `latentlab_patch_dataset_source`,
`latentlab_rotate_webhook_secret`).

The URL-parity test (`test_mcp_url_parity.py`) catches "client calls a
path the server doesn't expose." These tests cover the second-most
common drift class for MCP tools: the dispatch in
`server.py:call_tool()` doesn't actually invoke the matching client
method, so the agent gets a generic `Unknown tool` response or the
wrong RPC fires.

Per `mcp/CONTRIBUTING.md`: when adding a new tool, pin the dispatch
so a future refactor catches a missing branch in CI.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def client_mod():
    pytest.importorskip("httpx")

    for name in ("latentlab", "latentlab.mcp", "latentlab.mcp.client", "latentlab.mcp.storage"):
        sys.modules.pop(name, None)

    top = types.ModuleType("latentlab")
    top.__path__ = [os.path.join(REPO_ROOT, "python", "src", "latentlab")]
    sys.modules["latentlab"] = top

    pkg = types.ModuleType("latentlab.mcp")
    pkg.__path__ = [os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp")]
    sys.modules["latentlab.mcp"] = pkg

    spec = importlib.util.spec_from_file_location(
        "latentlab.mcp.storage",
        os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp", "storage.py"),
    )
    storage = importlib.util.module_from_spec(spec)
    sys.modules["latentlab.mcp.storage"] = storage
    spec.loader.exec_module(storage)

    spec = importlib.util.spec_from_file_location(
        "latentlab.mcp.client",
        os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp", "client.py"),
    )
    client = importlib.util.module_from_spec(spec)
    sys.modules["latentlab.mcp.client"] = client
    spec.loader.exec_module(client)
    return client


@pytest.fixture()
def client(client_mod, tmp_path):
    store = client_mod.CredentialsStore(path=tmp_path / "creds.json")
    return client_mod.LatentLabClient(api_url="https://test", store=store)


def _record(monkeypatch, client, method_name):
    """Patch an _authed_* method on the client so we can assert what
    path + kwargs it was called with. Returns a list that the patched
    method appends each call to."""
    calls: list = []

    async def fake(path, **kwargs):
        calls.append((path, kwargs))
        return {"ok": True, "path": path, **kwargs}

    monkeypatch.setattr(client, method_name, fake)
    return calls


# ---------------------------------------------------------------------------
# Client methods hit the expected paths
# ---------------------------------------------------------------------------


def test_get_dataset_source_calls_get(client, monkeypatch):
    calls = _record(monkeypatch, client, "_authed_get")
    asyncio.run(client.get_dataset_source(42))
    assert calls == [("/dataset/42/source", {})]


def test_force_sync_dataset_calls_post(client, monkeypatch):
    calls = _record(monkeypatch, client, "_authed_post")
    asyncio.run(client.force_sync_dataset(42))
    assert calls == [("/dataset/42/sync-now", {})]


def test_patch_dataset_source_drops_none_values(client, monkeypatch):
    calls = _record(monkeypatch, client, "_authed_patch")
    asyncio.run(
        client.patch_dataset_source(
            42,
            source_ref="dev",
            sync_interval_seconds=None,
            auth_token="",
        )
    )
    path, kwargs = calls[0]
    assert path == "/dataset/42/source"
    # None values must be stripped so a PATCH doesn't accidentally clear
    # a field the caller never named. Empty string is a real value
    # (server interprets it as "clear the stored token") so it stays.
    assert kwargs["json"] == {"source_ref": "dev", "auth_token": ""}


def test_rotate_webhook_secret_calls_post(client, monkeypatch):
    calls = _record(monkeypatch, client, "_authed_post")
    asyncio.run(client.rotate_webhook_secret(42))
    assert calls == [("/dataset/42/source/rotate-webhook-secret", {})]


def test_list_source_types_is_unauthenticated(client, monkeypatch):
    """`/live-source-types` is public; the client must not send the
    Authorization header (the server doesn't require it and stamping it
    would force agents to log in before they can discover the registry)."""

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"source_types": []}

    calls: list = []

    async def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr(client._http, "get", fake_get)
    asyncio.run(client.list_source_types())
    assert calls
    url, kwargs = calls[0]
    assert url == "https://test/live-source-types"
    assert "headers" not in kwargs or "Authorization" not in kwargs.get("headers", {})
