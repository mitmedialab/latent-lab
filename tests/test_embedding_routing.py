"""Tests for ``processing_server.utils.embeddings.create_embedding_requests_file``.

The function decides *per item* which embedding endpoint will be used (text,
parser vision, Ollama vision, or native multimodal). This suite runs the real
function against a 3-item dataset (image+caption, image-only, plain text) for
each provider/config combination we support and asserts the routing.

No network access. Heavy imports are stubbed in ``conftest.py``.
"""

from __future__ import annotations

import json
import os
import tempfile
from typing import Iterable
from unittest.mock import patch

import pytest

from processing_server.utils import embeddings as emb_mod
from shared.ai_client.providers.cohere_provider import CohereProvider
from shared.ai_client.providers.huggingface_provider import HuggingFaceProvider
from shared.ai_client.providers.ollama_provider import OllamaProvider
from shared.ai_client.providers.openai_provider import OpenAIProvider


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


def _read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return []
    with open(path) as f:
        return [json.loads(line) for line in f]


@pytest.fixture(autouse=True)
def _ensure_embed_env(monkeypatch):
    monkeypatch.setenv("EMBEDDING_MODEL", "nomic-embed-text")
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    # Prevent the parser-vision probe from doing real HTTP.
    emb_mod._parser_vision_checked = True
    emb_mod._parser_vision_available = False
    # Disable OCR-side effects in create_embedding_requests_file.
    monkeypatch.setattr(emb_mod, "OCR_PARSING", False)
    monkeypatch.setattr(emb_mod, "PARSER_EMBEDS", False)
    monkeypatch.setattr(emb_mod, "get_ocr_embeddings_cache", lambda: {})
    yield


def _run(
    items,
    *,
    provider,
    embedding_provider_name,
    parser_vision_available=False,
    vision_model_env=None,
    monkeypatch=None,
):
    """Invoke ``create_embedding_requests_file`` once and return the parsed JSONL."""
    inp = _write_jsonl(items)
    out = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
    out.close()

    # VISION_EMBEDDING_MODEL toggles whether Ollama's "image-only" branch fires.
    if vision_model_env:
        os.environ["VISION_EMBEDDING_MODEL"] = vision_model_env
    else:
        os.environ.pop("VISION_EMBEDDING_MODEL", None)

    emb_mod._parser_vision_available = parser_vision_available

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
        os.environ.pop("VISION_EMBEDDING_MODEL", None)


# ── Fixtures for provider instances ───────────────────────────────────────────


@pytest.fixture
def ollama():
    return OllamaProvider()


@pytest.fixture
def openai():
    return OpenAIProvider(api_key="fake")


@pytest.fixture
def cohere():
    return CohereProvider(api_key="fake")


@pytest.fixture
def huggingface():
    return HuggingFaceProvider(api_key="fake")


# ── Scenarios ─────────────────────────────────────────────────────────────────


class TestOllamaRouting:
    """Ollama — the three image-embedding shapes it can produce."""

    def test_parser_vision_embeds_routes_all_images_to_parser(self, ollama):
        """PARSER_VISION_EMBEDS=true: every image → parser service, regardless of captions."""
        r = _run(
            ITEMS,
            provider=ollama,
            embedding_provider_name="ollama",
            parser_vision_available=True,
        )
        ids_types = [(x["metadata"]["id"], x["embedding_type"]) for x in r]
        assert ids_types == [
            ("img_with_caption", "parser_vision"),
            ("img_no_caption", "parser_vision"),
            ("plain_text", "text"),
        ]

    def test_caption_only_skips_uncaptioned_images(self, ollama):
        """No parser-vision, no VISION_EMBEDDING_MODEL: uncaptioned images are dropped."""
        r = _run(ITEMS, provider=ollama, embedding_provider_name="ollama")
        assert [(x["metadata"]["id"], x["embedding_type"]) for x in r] == [
            ("img_with_caption", "text"),
            ("plain_text", "text"),
        ]

    def test_vision_embedding_model_handles_uncaptioned_images(self, ollama):
        """VISION_EMBEDDING_MODEL set: uncaptioned image uses the vision model."""
        r = _run(
            ITEMS,
            provider=ollama,
            embedding_provider_name="ollama",
            vision_model_env="nomic-embed-vision",
        )
        assert [(x["metadata"]["id"], x["embedding_type"]) for x in r] == [
            ("img_with_caption", "text"),
            ("img_no_caption", "image"),
            ("plain_text", "text"),
        ]
        # The "image" request must carry model + image_input for the bulk processor.
        image_req = next(x for x in r if x["embedding_type"] == "image")
        assert image_req["model"] == "nomic-embed-vision"
        assert image_req["image_input"] == "file:///tmp/b.png"


class TestHostedTextOnlyRouting:
    """OpenAI / Azure — no vision support, uncaptioned images must be skipped."""

    def test_openai_drops_uncaptioned_images(self, openai):
        r = _run(ITEMS, provider=openai, embedding_provider_name="openai")
        assert [(x["metadata"]["id"], x["embedding_type"]) for x in r] == [
            ("img_with_caption", "text"),
            ("plain_text", "text"),
        ]

    def test_openai_text_only_dataset(self, openai, monkeypatch):
        """Pure text dataset is unaffected by all image-related branches."""
        # OpenAI users set their own model — nomic-only alignment prefix
        # must not leak in.
        monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-3-large")
        r = _run([ITEMS[2]], provider=openai, embedding_provider_name="openai")
        assert [x["embedding_type"] for x in r] == ["text"]
        assert r[0]["input"] == "Just some text"


class TestHuggingFaceRouting:
    """HuggingFace — text-only hosted provider; image behaviour mirrors OpenAI."""

    def test_huggingface_drops_uncaptioned_images(self, huggingface):
        r = _run(ITEMS, provider=huggingface, embedding_provider_name="huggingface")
        assert [(x["metadata"]["id"], x["embedding_type"]) for x in r] == [
            ("img_with_caption", "text"),
            ("plain_text", "text"),
        ]

    def test_huggingface_text_only_dataset(self, huggingface, monkeypatch):
        # HF users picking F2LLM / Qwen3 / Octen don't get the nomic prefix.
        monkeypatch.setenv("EMBEDDING_MODEL", "ByteDance-Seed/F2LLM-v2-14B")
        r = _run([ITEMS[2]], provider=huggingface, embedding_provider_name="huggingface")
        assert [x["embedding_type"] for x in r] == ["text"]
        assert r[0]["input"] == "Just some text"

    def test_huggingface_does_not_claim_multimodal(self, huggingface):
        """If this flips to True, the multimodal routing branch would fire
        and we'd start sending images to an endpoint that can't embed them."""
        assert huggingface.supports_multimodal_embedding() is False


class TestCohereRouting:
    """Cohere embed-v4 — every image goes through the native multimodal path."""

    def test_cohere_sends_every_image_as_multimodal(self, cohere):
        r = _run(ITEMS, provider=cohere, embedding_provider_name="cohere")
        assert [(x["metadata"]["id"], x["embedding_type"]) for x in r] == [
            ("img_with_caption", "multimodal"),
            ("img_no_caption", "multimodal"),
            ("plain_text", "text"),
        ]

    def test_cohere_multimodal_request_preserves_caption(self, cohere):
        r = _run(ITEMS, provider=cohere, embedding_provider_name="cohere")
        captioned = next(x for x in r if x["metadata"]["id"] == "img_with_caption")
        uncaptioned = next(x for x in r if x["metadata"]["id"] == "img_no_caption")
        assert captioned["text"] == "A red apple on a white table"
        assert uncaptioned["text"] is None


class TestJointSpaceRouting:
    """Joint-space (CLIP / SigLIP2 / Nomic-Vision) — single provider serves
    both text and image items, so every row produces a ``joint_text`` or
    ``joint_image`` request regardless of whether the user has captions."""

    def _patch_joint_space(self, monkeypatch, vision_provider: str):
        """Force ``_resolve_joint_space_vision_provider`` to claim a model."""
        monkeypatch.setattr(
            emb_mod,
            "_resolve_joint_space_vision_provider",
            lambda: vision_provider,
        )

    def test_clip_routes_every_item_to_joint_space(self, huggingface, monkeypatch):
        """CLIP selected: image → joint_image, text → joint_text."""
        self._patch_joint_space(monkeypatch, "clip")
        r = _run(
            ITEMS,
            provider=huggingface,
            embedding_provider_name="huggingface",
        )
        assert [(x["metadata"]["id"], x["embedding_type"]) for x in r] == [
            ("img_with_caption", "joint_image"),
            ("img_no_caption", "joint_image"),
            ("plain_text", "joint_text"),
        ]
        # Every joint-space request must carry the vision_provider so the
        # batch processor knows which client to spin up.
        for req in r:
            assert req["vision_provider"] == "clip"

    def test_siglip2_routes_text_through_joint_text(self, huggingface, monkeypatch):
        self._patch_joint_space(monkeypatch, "siglip2")
        r = _run(
            [ITEMS[2]],  # plain_text item only
            provider=huggingface,
            embedding_provider_name="huggingface",
        )
        assert len(r) == 1
        assert r[0]["embedding_type"] == "joint_text"
        assert r[0]["vision_provider"] == "siglip2"
        assert r[0]["input"] == "Just some text"

    def test_joint_space_image_request_carries_image_path(self, huggingface, monkeypatch):
        self._patch_joint_space(monkeypatch, "clip")
        r = _run(
            [ITEMS[1]],  # img_no_caption
            provider=huggingface,
            embedding_provider_name="huggingface",
        )
        assert len(r) == 1
        assert r[0]["embedding_type"] == "joint_image"
        assert r[0]["image_path"] == "file:///tmp/b.png"

    def test_joint_space_supersedes_multimodal_provider(self, cohere, monkeypatch):
        """If the user picks a joint-space model, joint-space wins even if
        the provider would otherwise fire the multimodal branch (Cohere)."""
        self._patch_joint_space(monkeypatch, "clip")
        r = _run(
            ITEMS,
            provider=cohere,
            embedding_provider_name="cohere",
        )
        types = {x["embedding_type"] for x in r}
        # No "multimodal" — joint-space short-circuits earlier.
        assert types == {"joint_image", "joint_text"}


class TestPrecomputedEmbeddings:
    """OCR parser pre-computed embeddings bypass the API entirely."""

    def test_precomputed_embeddings_skip_api_request(self, ollama, monkeypatch):
        # Simulate parser having already produced an embedding for "a.png".
        precomputed = {"a.png": [0.1] * 8}
        monkeypatch.setattr(emb_mod, "OCR_PARSING", True)
        monkeypatch.setattr(emb_mod, "PARSER_EMBEDS", True)
        monkeypatch.setattr(emb_mod, "get_ocr_embeddings_cache", lambda: precomputed)

        r = _run(ITEMS, provider=ollama, embedding_provider_name="ollama")

        ids = [x["metadata"]["id"] for x in r]
        assert "img_with_caption" not in ids, (
            "Pre-computed items must not have API requests written"
        )
        assert emb_mod._precomputed_embeddings["img_with_caption"] == [0.1] * 8
