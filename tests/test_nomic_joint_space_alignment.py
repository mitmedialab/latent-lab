"""Regression tests for nomic-embed-text ↔ nomic-embed-vision joint-space
alignment.

Symptom we are pinning down: when a user runs Ollama with
``nomic-embed-text`` for text and ``nomic-embed-vision-v1.5`` for images
(via the parser service or the joint-space registry entry), every image
ends up in a single cluster regardless of content. Two missing pieces are
responsible:

1. nomic-embed-vision was LiT-trained against text inputs that carried the
   ``"search_query: "`` task prefix. Without the prefix, text and image
   embeddings sit in different regions of the 768-dim space.

2. The parser service L2-normalises every image vector at the source
   (``ocr_parser_service/vision_embedder.py``). Ollama returns
   nomic-embed-text outputs unnormalised, so the two modalities have
   different magnitudes — clustering separates them on magnitude alone.

These tests assert the prefix is added on the request side and the
normalisation runs on the response side, plus that both behaviours are
no-ops for non-nomic embedders.

No network access — heavy modules are stubbed in ``conftest.py``.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from typing import Iterable
from unittest.mock import patch

import pytest

from processing_server.utils import embeddings as emb_mod
from shared.ai_client import embedding_registry as reg
from shared.ai_client.providers.cohere_provider import CohereProvider
from shared.ai_client.providers.huggingface_provider import HuggingFaceProvider
from shared.ai_client.providers.ollama_provider import OllamaProvider
from shared.ai_client.providers.openai_provider import OpenAIProvider


# ── helpers (mirroring tests/test_embedding_routing.py) ──────────────────────


ITEM_TEXT = {
    "identifier": "plain_text",
    "group": "document",
    "link": "file:///tmp/c.txt",
    "title": "c.txt",
    "text": "Just some text",
}

ITEM_IMAGE_CAPTION = {
    "identifier": "img_with_caption",
    "group": "image/png",
    "link": "file:///tmp/a.png",
    "title": "a.png",
    "text": "A red apple on a white table",
}


def _write_jsonl(items: Iterable[dict]) -> str:
    tmp = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    for it in items:
        tmp.write(json.dumps(it) + "\n")
    tmp.close()
    return tmp.name


def _read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return []
    with open(path) as f:
        return [json.loads(line) for line in f]


@pytest.fixture(autouse=True)
def _ensure_embed_env(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    emb_mod._parser_vision_checked = True
    emb_mod._parser_vision_available = False
    monkeypatch.setattr(emb_mod, "OCR_PARSING", False)
    monkeypatch.setattr(emb_mod, "PARSER_EMBEDS", False)
    monkeypatch.setattr(emb_mod, "get_ocr_embeddings_cache", lambda: {})
    yield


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


# ── Registry helpers ─────────────────────────────────────────────────────────


class TestRegistryHelpers:
    """The two new registry helpers must agree on what counts as nomic-text."""

    def test_alignment_prefix_is_search_query(self):
        assert reg.NOMIC_TEXT_ALIGNMENT_PREFIX == "search_query: "

    @pytest.mark.parametrize(
        "name",
        [
            "nomic-embed-text",
            "nomic-embed-text:latest",
            "nomic-embed-text:v1.5",
            "nomic-ai/nomic-embed-text-v1.5",
            "Nomic-Embed-Text",  # case-insensitive
        ],
    )
    def test_is_nomic_text_model_matches_known_variants(self, name):
        assert reg.is_nomic_text_model(name) is True
        assert reg.get_text_alignment_prefix(name) == "search_query: "

    @pytest.mark.parametrize(
        "name",
        [
            None,
            "",
            "nomic-embed-vision",  # the *vision* model, not text
            "nomic-embed-vision-v1.5",
            "all-minilm:l6-v2",
            "text-embedding-3-large",
            "text-embedding-ada-002",
            "embed-v4.0",
            "openai/clip-vit-base-patch32",
            "google/siglip2-base-patch16-224",
            "Qwen/Qwen3-Embedding-8B",
        ],
    )
    def test_is_nomic_text_model_rejects_other_models(self, name):
        assert reg.is_nomic_text_model(name) is False
        assert reg.get_text_alignment_prefix(name) is None


# ── Request-side: prefix is added on the way to Ollama ───────────────────────


class TestRequestPrefix:
    """The text branch must prepend ``search_query: `` for nomic-embed-text."""

    def test_nomic_text_request_carries_search_query_prefix(self, monkeypatch):
        monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")
        ollama = OllamaProvider()
        r = _run_request_creation(
            [ITEM_TEXT],
            provider=ollama,
            embedding_provider_name="ollama",
        )
        assert len(r) == 1
        assert r[0]["embedding_type"] == "text"
        assert r[0]["model"] == "nomic-embed-text"
        assert r[0]["input"] == "search_query: Just some text"

    def test_nomic_text_prefix_applies_to_image_caption_text(self, monkeypatch):
        """Captioned-image items also go through the text branch — they
        must get the prefix too, otherwise mixed datasets stay misaligned."""
        monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")
        ollama = OllamaProvider()
        r = _run_request_creation(
            [ITEM_IMAGE_CAPTION],
            provider=ollama,
            embedding_provider_name="ollama",
        )
        assert len(r) == 1
        assert r[0]["embedding_type"] == "text"
        assert r[0]["input"].startswith("search_query: ")
        assert "A red apple on a white table" in r[0]["input"]

    def test_non_nomic_text_request_has_no_prefix(self, monkeypatch):
        """OpenAI / Azure / Cohere / HF text embeddings stay unchanged."""
        monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-large")
        openai = OpenAIProvider(api_key="fake")
        r = _run_request_creation(
            [ITEM_TEXT],
            provider=openai,
            embedding_provider_name="openai",
        )
        assert len(r) == 1
        assert r[0]["embedding_type"] == "text"
        assert r[0]["input"] == "Just some text"
        assert "search_query:" not in r[0]["input"]

    def test_huggingface_nomic_repo_also_gets_prefix(self, monkeypatch):
        """HF route to the same model id must carry the prefix too."""
        monkeypatch.setenv("EMBEDDING_MODEL", "nomic-ai/nomic-embed-text-v1.5")
        hf = HuggingFaceProvider(api_key="fake")
        r = _run_request_creation(
            [ITEM_TEXT],
            provider=hf,
            embedding_provider_name="huggingface",
        )
        assert len(r) == 1
        assert r[0]["input"] == "search_query: Just some text"

    def test_cohere_text_unchanged(self, monkeypatch):
        """Cohere uses its own ``input_type`` API param — no inline prefix."""
        monkeypatch.setenv("EMBEDDING_MODEL", "embed-v4.0")
        cohere = CohereProvider(api_key="fake")
        r = _run_request_creation(
            [ITEM_TEXT],
            provider=cohere,
            embedding_provider_name="cohere",
        )
        assert len(r) == 1
        assert r[0]["input"] == "Just some text"


# ── Response-side: text vectors are L2-normalised for nomic ──────────────────


def _write_response_line(path: str, model: str, embedding_type: str, embedding, ident="x"):
    request = {"embedding_type": embedding_type, "model": model, "input": "irrelevant"}
    metadata = {"id": ident}
    with open(path, "a") as f:
        f.write(json.dumps([request, embedding, metadata]) + "\n")


def _norm(v):
    return math.sqrt(sum(x * x for x in v))


class TestL2Normalize:
    """``_l2_normalize`` is the workhorse. Lock its semantics directly."""

    def test_unit_vector_unchanged(self):
        v = [1.0, 0.0, 0.0]
        assert emb_mod._l2_normalize(v) == [1.0, 0.0, 0.0]

    def test_scales_to_unit_length(self):
        v = [3.0, 4.0]  # norm = 5
        out = emb_mod._l2_normalize(v)
        assert out == pytest.approx([0.6, 0.8])
        assert _norm(out) == pytest.approx(1.0)

    def test_zero_vector_returned_as_is(self):
        v = [0.0, 0.0, 0.0]
        assert emb_mod._l2_normalize(v) == v

    def test_handles_negative_components(self):
        v = [-3.0, 4.0]
        out = emb_mod._l2_normalize(v)
        assert _norm(out) == pytest.approx(1.0)


class TestResponseNormalisation:
    """End-to-end through ``create_object_identifier_to_embedding``."""

    def test_nomic_text_response_is_l2_normalised(self, monkeypatch):
        emb_mod._precomputed_embeddings = {}
        monkeypatch.setattr(
            emb_mod, "get_embedding_provider", lambda: "ollama"
        )
        out = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out.close()
        try:
            _write_response_line(
                out.name,
                model="nomic-embed-text",
                embedding_type="text",
                embedding=[3.0, 4.0],
                ident="t1",
            )
            d = emb_mod.create_object_identifier_to_embedding(out.name)
            assert "t1" in d
            assert _norm(d["t1"]) == pytest.approx(1.0)
            assert d["t1"] == pytest.approx([0.6, 0.8])
        finally:
            os.unlink(out.name)

    def test_non_nomic_text_response_left_alone(self, monkeypatch):
        """OpenAI / Azure already return normalised vectors per their docs;
        we must not touch them."""
        emb_mod._precomputed_embeddings = {}
        monkeypatch.setattr(
            emb_mod, "get_embedding_provider", lambda: "openai"
        )
        out = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out.close()
        try:
            _write_response_line(
                out.name,
                model="text-embedding-3-large",
                embedding_type="text",
                embedding=[3.0, 4.0],
                ident="t1",
            )
            d = emb_mod.create_object_identifier_to_embedding(out.name)
            assert d["t1"] == [3.0, 4.0]  # untouched
        finally:
            os.unlink(out.name)

    def test_parser_vision_response_left_alone(self, monkeypatch):
        """Vision embeddings are already L2-normalised at the source —
        re-normalising is a no-op but we route around the helper anyway."""
        emb_mod._precomputed_embeddings = {}
        monkeypatch.setattr(
            emb_mod, "get_embedding_provider", lambda: "ollama"
        )
        out = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out.close()
        try:
            unit = [1.0, 0.0, 0.0]
            _write_response_line(
                out.name,
                model="nomic-embed-vision",
                embedding_type="parser_vision",
                embedding=unit,
                ident="v1",
            )
            d = emb_mod.create_object_identifier_to_embedding(out.name)
            # parser_vision branch never runs the normaliser — so the value
            # passes through untouched (it's already unit-length anyway).
            assert d["v1"] == unit
        finally:
            os.unlink(out.name)

    def test_nomic_text_and_vision_share_unit_geometry(self, monkeypatch):
        """The bug we're fixing: text and vision must have the same magnitude
        before clustering. We emulate one of each and confirm both are unit."""
        emb_mod._precomputed_embeddings = {}
        monkeypatch.setattr(
            emb_mod, "get_embedding_provider", lambda: "ollama"
        )
        out = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        out.close()
        try:
            # Unnormalised nomic-embed-text response
            _write_response_line(
                out.name,
                model="nomic-embed-text",
                embedding_type="text",
                embedding=[5.0, 12.0],  # norm = 13
                ident="text_item",
            )
            # Already-normalised parser-vision response
            _write_response_line(
                out.name,
                model="nomic-embed-vision",
                embedding_type="parser_vision",
                embedding=[0.6, 0.8],
                ident="image_item",
            )
            d = emb_mod.create_object_identifier_to_embedding(out.name)
            assert _norm(d["text_item"]) == pytest.approx(1.0)
            assert _norm(d["image_item"]) == pytest.approx(1.0)
        finally:
            os.unlink(out.name)
