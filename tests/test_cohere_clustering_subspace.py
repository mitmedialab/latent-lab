"""Cohere ``input_type=clustering`` wiring for dataset embeddings.

Cohere v3+ projects the same input into different subspaces depending on
``input_type``. LatentLab uses the embeddings primarily for clustering /
UMAP visualisation, so dataset items must be tagged with
``task_type=CLUSTERING`` (Cohere translates this to ``input_type=clustering``)
when they're handed to the provider.

These tests lock in two flows:

1. ``create_embedding_requests_file`` writes ``task_type: "CLUSTERING"`` into
   every text / multimodal request row.
2. ``_process_multimodal_batch`` reads that field off the request and forwards
   it as a kwarg to the provider's text / multimodal embedding methods, where
   Cohere's ``_translate_task_type`` maps it to the ``"clustering"`` API
   parameter.

We also assert the existing query-time call sites (search, QA) still send
``RETRIEVAL_QUERY`` so we haven't accidentally broken the matched
search_query / search_document → search_query / clustering pairing.

No network access — Cohere HTTP calls are mocked at the provider boundary.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from typing import Any, Dict, Iterable, List
from unittest.mock import patch

import pytest

from processing_server.utils import embeddings as emb_mod
from shared.ai_client.providers.cohere_provider import CohereProvider


ITEMS = [
    {
        "identifier": "img_with_caption",
        "group": "image/png",
        "link": "file:///tmp/a.png",
        "title": "a.png",
        "text": "A red apple on a white table",
    },
    {
        "identifier": "img_no_caption",
        "group": "image/png",
        "link": "file:///tmp/b.png",
        "title": "b.png",
        "text": "",
    },
    {
        "identifier": "plain_text",
        "group": "document",
        "link": "file:///tmp/c.txt",
        "title": "c.txt",
        "text": "Just some text",
    },
]


def _write_jsonl(items: Iterable[dict]) -> str:
    tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for it in items:
        tmp.write(json.dumps(it) + "\n")
    tmp.close()
    return tmp.name


def _read_jsonl(path: str) -> List[dict]:
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return []
    with open(path) as f:
        return [json.loads(line) for line in f]


@pytest.fixture(autouse=True)
def _cohere_env(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "embed-v4.0")
    monkeypatch.setenv("AI_PROVIDER", "cohere")
    monkeypatch.setenv("COHERE_API_KEY", "fake")
    emb_mod._parser_vision_checked = True
    emb_mod._parser_vision_available = False
    monkeypatch.setattr(emb_mod, "OCR_PARSING", False)
    monkeypatch.setattr(emb_mod, "PARSER_EMBEDS", False)
    monkeypatch.setattr(emb_mod, "get_ocr_embeddings_cache", lambda: {})


@pytest.fixture
def cohere() -> CohereProvider:
    return CohereProvider(api_key="fake")


def _run_request_creation(items, *, provider, embedding_provider_name):
    inp = _write_jsonl(items)
    out = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    out.close()
    try:
        with patch(
            "shared.ai_client.factory.get_embedding_client",
            return_value=provider,
        ), patch.object(
            emb_mod, "get_embedding_provider", return_value=embedding_provider_name
        ):
            emb_mod.create_embedding_requests_file(inp, out.name)
        return _read_jsonl(out.name)
    finally:
        os.unlink(inp)
        os.unlink(out.name)


# ── Constant ─────────────────────────────────────────────────────────────────


class TestConstant:
    def test_constant_value(self):
        # If anyone changes the constant, every downstream test should change
        # in lockstep — make the value explicit.
        assert emb_mod.DATASET_EMBEDDING_TASK_TYPE == "CLUSTERING"


# ── Request-side: every dataset row carries task_type=CLUSTERING ─────────────


class TestRequestRowsCarryClustering:
    def test_text_request_carries_clustering_task_type(self, cohere):
        r = _run_request_creation(
            [ITEMS[2]],  # plain_text
            provider=cohere,
            embedding_provider_name="cohere",
        )
        assert len(r) == 1
        assert r[0]["embedding_type"] == "text"
        assert r[0]["task_type"] == "CLUSTERING"

    def test_multimodal_request_carries_clustering_task_type(self, cohere):
        r = _run_request_creation(
            [ITEMS[0], ITEMS[1]],  # image with + without caption
            provider=cohere,
            embedding_provider_name="cohere",
        )
        assert len(r) == 2
        for row in r:
            assert row["embedding_type"] == "multimodal"
            assert row["task_type"] == "CLUSTERING"

    def test_mixed_dataset_all_rows_tagged_clustering(self, cohere):
        r = _run_request_creation(
            ITEMS, provider=cohere, embedding_provider_name="cohere"
        )
        assert len(r) == 3
        types = {row["task_type"] for row in r}
        assert types == {"CLUSTERING"}


# ── Cohere translation: CLUSTERING → "clustering" API param ──────────────────


class TestCohereTranslation:
    """Locks Cohere's task_type → input_type mapping for the ``CLUSTERING``
    case. Other mappings already covered by ``test_cohere_provider.py``."""

    def test_clustering_maps_to_clustering_input_type(self):
        assert CohereProvider._translate_task_type("CLUSTERING") == "clustering"

    def test_lowercase_clustering_also_maps(self):
        assert CohereProvider._translate_task_type("clustering") == "clustering"

    def test_default_is_search_document(self):
        # Sanity: regression guard — if Cohere ever flipped the default we'd
        # silently change every legacy dataset's vector space.
        assert CohereProvider._translate_task_type(None) == "search_document"


# ── Forwarding: _process_multimodal_batch passes task_type to the provider ──


def _make_request_file(rows: List[Dict[str, Any]]) -> str:
    tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for r in rows:
        tmp.write(json.dumps(r) + "\n")
    tmp.close()
    return tmp.name


class _StubMultimodalProvider:
    """Captures kwargs for both text and multimodal calls so the test can
    inspect what _process_multimodal_batch forwarded."""

    provider_name = "cohere"

    def __init__(self):
        self.text_calls: List[Dict[str, Any]] = []
        self.batch_mm_calls: List[Dict[str, Any]] = []
        self.per_item_mm_calls: List[Dict[str, Any]] = []

    def supports_multimodal_embedding(self) -> bool:
        return True

    def get_embedding_model(self) -> str:
        return "embed-v4.0"

    async def embedding_async(self, input, model, **kwargs):
        self.text_calls.append({"input": input, "model": model, **kwargs})
        # One vector per input.
        return [[0.0] * 4 for _ in input]

    async def multimodal_embedding_batch_async(self, items, model, **kwargs):
        self.batch_mm_calls.append({"n_items": len(items), "model": model, **kwargs})
        return [[0.0] * 4 for _ in items]

    async def multimodal_embedding_async(
        self, image_bytes, mime_type, text, model, **kwargs
    ):
        self.per_item_mm_calls.append(
            {"text": text, "model": model, "mime_type": mime_type, **kwargs}
        )
        return [0.0] * 4


class TestBatchProcessorForwardsTaskType:
    def test_text_call_receives_task_type(self, monkeypatch):
        stub = _StubMultimodalProvider()
        monkeypatch.setattr(
            "shared.ai_client.factory.get_embedding_client", lambda: stub
        )

        req_file = _make_request_file(
            [
                {
                    "embedding_type": "text",
                    "input": "Just some text",
                    "model": "embed-v4.0",
                    "task_type": "CLUSTERING",
                    "metadata": {"id": "t1"},
                },
            ]
        )
        out_file = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out_file.close()
        try:
            asyncio.run(emb_mod._process_multimodal_batch(req_file, out_file.name))
        finally:
            os.unlink(req_file)
            os.unlink(out_file.name)

        assert len(stub.text_calls) == 1
        assert stub.text_calls[0]["task_type"] == "CLUSTERING"

    def test_multimodal_batch_call_receives_task_type(self, monkeypatch, tmp_path):
        # Write a fake image file that the batch processor can read.
        img_path = tmp_path / "x.png"
        img_path.write_bytes(b"\x89PNG\r\n\x1a\nfake")

        stub = _StubMultimodalProvider()
        monkeypatch.setattr(
            "shared.ai_client.factory.get_embedding_client", lambda: stub
        )

        req_file = _make_request_file(
            [
                {
                    "embedding_type": "multimodal",
                    "image_path": str(img_path),
                    "text": None,
                    "model": "embed-v4.0",
                    "task_type": "CLUSTERING",
                    "metadata": {"id": "i1"},
                },
            ]
        )
        out_file = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out_file.close()
        try:
            asyncio.run(emb_mod._process_multimodal_batch(req_file, out_file.name))
        finally:
            os.unlink(req_file)
            os.unlink(out_file.name)

        assert len(stub.batch_mm_calls) == 1
        assert stub.batch_mm_calls[0]["task_type"] == "CLUSTERING"

    def test_per_item_fallback_also_forwards_task_type(self, monkeypatch, tmp_path):
        """If the batch API is missing, the per-item path must still forward
        task_type so providers without a batch endpoint behave the same."""
        img_path = tmp_path / "y.png"
        img_path.write_bytes(b"\x89PNG\r\n\x1a\nfake")

        class _NoBatchStub(_StubMultimodalProvider):
            multimodal_embedding_batch_async = None  # remove attr

            def __getattribute__(self, name):
                # ``hasattr`` check in _process_multimodal_batch flips on this.
                if name == "multimodal_embedding_batch_async":
                    raise AttributeError(name)
                return object.__getattribute__(self, name)

        stub = _NoBatchStub()
        monkeypatch.setattr(
            "shared.ai_client.factory.get_embedding_client", lambda: stub
        )

        req_file = _make_request_file(
            [
                {
                    "embedding_type": "multimodal",
                    "image_path": str(img_path),
                    "text": None,
                    "model": "embed-v4.0",
                    "task_type": "CLUSTERING",
                    "metadata": {"id": "i1"},
                },
            ]
        )
        out_file = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out_file.close()
        try:
            asyncio.run(emb_mod._process_multimodal_batch(req_file, out_file.name))
        finally:
            os.unlink(req_file)
            os.unlink(out_file.name)

        assert len(stub.per_item_mm_calls) == 1
        assert stub.per_item_mm_calls[0]["task_type"] == "CLUSTERING"

    def test_missing_task_type_does_not_crash(self, monkeypatch):
        """A request file without ``task_type`` (e.g. legacy in-flight job)
        must still process — the provider just gets no kwarg and falls back
        to its own default."""
        stub = _StubMultimodalProvider()
        monkeypatch.setattr(
            "shared.ai_client.factory.get_embedding_client", lambda: stub
        )

        req_file = _make_request_file(
            [
                {
                    "embedding_type": "text",
                    "input": "legacy row",
                    "model": "embed-v4.0",
                    "metadata": {"id": "t1"},
                },
            ]
        )
        out_file = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out_file.close()
        try:
            asyncio.run(emb_mod._process_multimodal_batch(req_file, out_file.name))
        finally:
            os.unlink(req_file)
            os.unlink(out_file.name)

        assert len(stub.text_calls) == 1
        assert "task_type" not in stub.text_calls[0]


# ── Query-time stays on RETRIEVAL_QUERY (regression guard) ───────────────────


class TestQueryTimeUnchanged:
    """The whole point of using CLUSTERING for storage was that we keep
    queries on RETRIEVAL_QUERY (→ ``search_query`` for Cohere) so retrieval
    is reasonable across subspaces. These tests pin the existing call sites
    so a future refactor doesn't silently flip them."""

    # File-grep rather than import, so we don't need to install heavy app_server
    # / processing_server runtime deps (numpy, FastAPI, etc.) just to run unit
    # tests against text-level invariants.
    REPO_ROOT = os.path.normpath(
        os.path.join(os.path.dirname(__file__), os.pardir)
    )

    def test_search_endpoint_uses_retrieval_query(self):
        path = os.path.join(self.REPO_ROOT, "app_server", "main.py")
        with open(path) as f:
            src = f.read()
        # /dataset/{id}/search and /qa-search both pass RETRIEVAL_QUERY.
        # Two occurrences minimum — one per endpoint.
        assert src.count('"RETRIEVAL_QUERY"') + src.count("'RETRIEVAL_QUERY'") >= 2

    def test_concept_description_now_clustering(self):
        """Concept description is compared against object embeddings (which
        live in the CLUSTERING subspace) — it must be embedded with the same
        task_type so cosine similarity is meaningful."""
        path = os.path.join(
            self.REPO_ROOT,
            "processing_server",
            "jobs",
            "concept_projection_job.py",
        )
        with open(path) as f:
            src = f.read()
        assert (
            'task_type="CLUSTERING"' in src
            or "task_type='CLUSTERING'" in src
        )
