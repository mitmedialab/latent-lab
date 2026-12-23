"""Field-map translation in the MCP upload path.

The /infer_columns endpoint speaks user-facing concept names
(``embedding``, ``color_assignment``, ``image_url``, ``link_url``).
The /upload/sheet endpoint expects processor-schema names (``text``,
``group``, ``image``, ``link``). The web UI translates between the
two; the MCP client must do the same or every row downstream throws
``KeyError: 'text'`` at embedding time — which is what shipped and
crashed dataset 611.

These tests pin the translation so a future refactor of either side
catches the mismatch in CI instead of in production.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------------------
# Loader — import the MCP client without dragging in the MCP SDK or
# building a real httpx connection. We monkey-patch _authed_post so we
# can return a canned /infer_columns response.
# ---------------------------------------------------------------------------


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
    # Steer the credentials store at a tmp file so we don't touch the
    # user's real ~/.config.
    store = client_mod.CredentialsStore(path=tmp_path / "creds.json")
    return client_mod.LatentLabClient(api_url="https://test", store=store)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


PROCESSOR_FIELDS = {"title", "text", "date", "group", "image", "link"}


def test_infer_field_map_translates_to_processor_schema(client, monkeypatch):
    """The bug we shipped: keys returned from /infer_columns weren't
    translated, so we'd send {embedding: ...} where the processor
    expects {text: ...}, causing KeyError on every row."""
    canned = {
        "column_mappings": {
            "embedding": "verse_text",
            "title": "reference",
            "color_assignment": "book",
            "image_url": "img",
            "link_url": "url",
            "date": "publish_date",
        }
    }

    async def fake_post(path, **kwargs):
        assert path == "/infer_columns"
        return canned

    monkeypatch.setattr(client, "_authed_post", fake_post)

    columns = ["verse_text", "reference", "book", "img", "url", "publish_date"]
    out = asyncio.run(client._infer_field_map(columns, sample_rows=[{}]))

    assert set(out.keys()) <= PROCESSOR_FIELDS, (
        f"field_map keys must be in processor schema {PROCESSOR_FIELDS}, "
        f"got {set(out.keys())}"
    )
    assert out["text"] == "verse_text"          # the embedding column
    assert out["title"] == "reference"
    assert out["group"] == "book"
    assert out["image"] == "img"
    assert out["link"] == "url"
    assert out["date"] == "publish_date"


def test_infer_field_map_drops_columns_not_in_csv(client, monkeypatch):
    """If /infer_columns hallucinates a column that doesn't exist in
    the CSV, drop it rather than poisoning the field_map."""
    async def fake_post(path, **kwargs):
        return {"column_mappings": {"embedding": "phantom_column"}}
    monkeypatch.setattr(client, "_authed_post", fake_post)

    out = asyncio.run(client._infer_field_map(["real"], sample_rows=[{}]))
    assert "text" not in out


def test_infer_field_map_returns_empty_on_failure(client, monkeypatch):
    """Inference is best-effort — a 500 from /infer_columns must not
    block the upload."""
    async def fake_post(path, **kwargs):
        raise RuntimeError("upstream is down")
    monkeypatch.setattr(client, "_authed_post", fake_post)

    out = asyncio.run(client._infer_field_map(["a", "b"], sample_rows=[{}]))
    assert out == {}


def test_ensure_required_fields_picks_longest_for_text(client_mod):
    """If inference doesn't pick an embedding column, the heuristic
    must guarantee `text` is mapped — otherwise every row hits
    KeyError downstream and the dataset ingests zero objects."""
    fm = client_mod.LatentLabClient._ensure_required_fields(
        field_map={},
        columns=["book", "chapter", "verse_text"],
        sample_rows=[
            {"book": "Genesis", "chapter": "1", "verse_text": "In the beginning God created the heaven and the earth."},
            {"book": "Genesis", "chapter": "2", "verse_text": "Thus the heavens and the earth were finished, and all the host of them."},
        ],
    )
    assert fm["text"] == "verse_text"
    assert fm["title"] in {"book", "chapter"}     # not the same as text
    assert fm["title"] != fm["text"]


def test_ensure_required_fields_preserves_inferred_text(client_mod):
    """If inference supplied `text`, the heuristic must not stomp it."""
    fm = client_mod.LatentLabClient._ensure_required_fields(
        field_map={"text": "abstract", "title": "headline"},
        columns=["headline", "abstract", "body"],
        sample_rows=[{"headline": "x", "abstract": "x", "body": "x" * 1000}],
    )
    assert fm["text"] == "abstract"
    assert fm["title"] == "headline"


def test_ensure_required_fields_handles_single_column(client_mod):
    """Single-column CSV: text and title both fall back to that column."""
    fm = client_mod.LatentLabClient._ensure_required_fields(
        field_map={},
        columns=["only"],
        sample_rows=[{"only": "hello"}],
    )
    assert fm["text"] == "only"
    assert fm["title"] == "only"


def test_infer_field_map_ignores_unknown_concepts(client, monkeypatch):
    """If /infer_columns adds a new concept name we don't know about,
    skip it rather than crash. Forward-compat with future server
    additions."""
    async def fake_post(path, **kwargs):
        return {
            "column_mappings": {
                "embedding": "txt",
                "future_concept": "txt",  # unknown — should be ignored
            }
        }
    monkeypatch.setattr(client, "_authed_post", fake_post)

    out = asyncio.run(client._infer_field_map(["txt"], sample_rows=[{}]))
    assert out == {"text": "txt"}
