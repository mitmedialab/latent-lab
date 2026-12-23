"""Regression test for the upload_folder multipart payload shape.

Catches the httpx 0.28.x quirk that bit dataset 624's folder-upload
attempt: ``data=[(key, val), ...]`` (list-of-tuples for repeated form
keys) alongside ``files=`` builds an ``IteratorByteStream`` body,
which ``AsyncClient.post()`` rejects with "Attempted to send an sync
request with an AsyncClient instance."

The fix folds every part — files AND repeated form keys — into a
single ``files=`` list using ``(None, value, None)`` tuples for
non-file parts, which yields a ``MultipartStream`` (the async-
compatible variant).

This test intercepts the outbound request at the transport layer and
verifies the body stream is an ``AsyncByteStream``. If a future
refactor reintroduces the sync-only shape, this test fails before the
agent ever sees a 500.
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

    for name in ("storage", "client"):
        spec = importlib.util.spec_from_file_location(
            f"latentlab.mcp.{name}",
            os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp", f"{name}.py"),
        )
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"latentlab.mcp.{name}"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["latentlab.mcp.client"]


@pytest.fixture()
def client(client_mod, tmp_path):
    from latentlab.mcp.storage import CredentialsStore, StoredCredential

    store = CredentialsStore(path=tmp_path / "creds.json")
    store.put(StoredCredential(api_url="https://test", api_key="lk_live_x"))
    return client_mod.LatentLabClient(api_url="https://test", store=store)


def test_upload_folder_produces_async_compatible_body(client, tmp_path, monkeypatch):
    """End-to-end intercept: build the request, ensure the stream is
    ``AsyncByteStream``-compatible. The previous bug used
    ``data=[(k,v),...]`` which built a sync-only IteratorByteStream
    and made AsyncClient.post raise mid-upload."""
    import httpx
    from httpx._transports.mock import MockTransport

    # Stage a tiny folder with two PDFs (extension matters — server rejects
    # otherwise, but here we just intercept).
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.pdf").write_bytes(b"%PDF-1.4\nfile a")
    (folder / "b.pdf").write_bytes(b"%PDF-1.4\nfile b")

    captured = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        # Snapshot the request's stream class before the body is read.
        captured["stream_cls"] = type(request.stream)
        captured["stream_mro"] = type(request.stream).__mro__
        captured["url"] = str(request.url)
        # Read body so httpx doesn't error on cleanup. Mock returns 200
        # and we sidestep the get-dataset-by-slug follow-up below.
        request.read()
        return httpx.Response(200, json=True)

    # Replace the client's AsyncClient with one that uses MockTransport
    # AND a no-op for the slug-lookup follow-up.
    client._http = httpx.AsyncClient(transport=MockTransport(_handler))

    async def _fake_slug_lookup(slug):
        return {"id": 42, "slug": slug, "status": "pending"}
    monkeypatch.setattr(client, "get_dataset_by_slug", _fake_slug_lookup)

    result = asyncio.run(
        client.upload_folder(
            path=str(folder),
            name="Docs",
            description="test",
            extensions=[".pdf"],
        )
    )

    assert result["id"] == 42
    assert result["file_count"] == 2

    # The critical assertion: the stream is AsyncByteStream-compatible.
    # MultipartStream is the only httpx body type that's *both*
    # SyncByteStream and AsyncByteStream — sufficient for AsyncClient.
    assert "AsyncByteStream" in {c.__name__ for c in captured["stream_mro"]}, (
        f"Request stream {captured['stream_cls']!r} is not AsyncByteStream-"
        f"compatible. mro={captured['stream_mro']}. The httpx 0.28.x quirk "
        f"is back — see comment in upload_folder."
    )
    assert captured["url"].endswith("/upload/folder")
