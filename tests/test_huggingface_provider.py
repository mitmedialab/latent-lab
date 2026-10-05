"""Unit tests for ``shared.ai_client.providers.huggingface_provider``.

These tests are hermetic — no network access. We exercise the parts of the
provider that make it a valid ``BaseAIProvider`` for the LatentLab pipeline:

- URL resolution (serverless vs. dedicated endpoint)
- auth header construction
- response normalisation (sentence-level vs. token-level embeddings)
- pipeline integration: the routing test suite treats HuggingFace as a
  text-only hosted provider, same shape as OpenAI.

Live tests (real HF API calls) are deferred to a follow-up; this file
provides the static + structural safety net.
"""

from __future__ import annotations

import pytest

from shared.ai_client.providers.huggingface_provider import HuggingFaceProvider


@pytest.fixture
def hf(monkeypatch):
    # Keep URL resolution deterministic across tests.
    monkeypatch.delenv("HUGGINGFACE_BASE_URL", raising=False)
    monkeypatch.delenv("HUGGINGFACE_ENDPOINT_URL", raising=False)
    monkeypatch.setenv("HUGGINGFACE_API_TOKEN", "hf_fake_token")
    return HuggingFaceProvider()


# ── Identity ─────────────────────────────────────────────────────────────────


class TestIdentity:
    def test_provider_name(self, hf):
        assert hf.provider_name == "huggingface"

    def test_is_text_only(self, hf):
        """HF curated registry is text-only; flipping this silently would
        cause multimodal routing to target HF — break the test loudly."""
        assert hf.supports_multimodal_embedding() is False


# ── Auth + config ────────────────────────────────────────────────────────────


class TestAuth:
    def test_headers_include_bearer_token(self, hf):
        headers = hf.get_request_headers()
        assert headers["Authorization"] == "Bearer hf_fake_token"
        assert headers["Content-Type"] == "application/json"

    def test_missing_token_raises(self, monkeypatch):
        monkeypatch.delenv("HUGGINGFACE_API_TOKEN", raising=False)
        monkeypatch.delenv("HF_TOKEN", raising=False)
        provider = HuggingFaceProvider()
        with pytest.raises(ValueError, match="HUGGINGFACE_API_TOKEN"):
            provider.get_api_key()

    def test_fallback_to_hf_token_env(self, monkeypatch):
        """HuggingFace's own SDK uses ``HF_TOKEN``; accept that too."""
        monkeypatch.delenv("HUGGINGFACE_API_TOKEN", raising=False)
        monkeypatch.setenv("HF_TOKEN", "alt-token")
        assert HuggingFaceProvider().get_api_key() == "alt-token"

    def test_check_health_true_with_token(self, hf):
        assert hf.check_health() is True

    def test_check_health_false_without_token(self, monkeypatch):
        monkeypatch.delenv("HUGGINGFACE_API_TOKEN", raising=False)
        monkeypatch.delenv("HF_TOKEN", raising=False)
        assert HuggingFaceProvider().check_health() is False


# ── URL resolution ───────────────────────────────────────────────────────────


class TestEndpointUrl:
    def test_default_is_serverless(self, hf):
        url = hf._endpoint_url("nomic-ai/nomic-embed-text-v1.5")
        assert url.startswith("https://api-inference.huggingface.co")
        assert url.endswith("pipeline/feature-extraction/nomic-ai/nomic-embed-text-v1.5")

    def test_dedicated_endpoint_wins(self, hf, monkeypatch):
        monkeypatch.setenv(
            "HUGGINGFACE_ENDPOINT_URL",
            "https://fake.endpoints.huggingface.cloud",
        )
        url = hf._endpoint_url("Qwen/Qwen3-Embedding-8B")
        # When a dedicated endpoint is set, the model path is NOT appended —
        # the endpoint is already model-bound.
        assert url == "https://fake.endpoints.huggingface.cloud"


# ── Embedding model + context resolution ─────────────────────────────────────


class TestEmbeddingConfig:
    def test_embedding_enabled_when_model_set(self, hf, monkeypatch):
        monkeypatch.setenv("EMBEDDING_MODEL", "Qwen/Qwen3-Embedding-8B")
        assert hf.is_embedding_enabled() is True

    def test_get_embedding_model_requires_env(self, hf, monkeypatch):
        monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
        # Also blank out system_settings cache
        from shared.ai_client import settings as s
        s.invalidate_cache()
        with pytest.raises(ValueError, match="EMBEDDING_MODEL must be set"):
            hf.get_embedding_model()

    def test_known_model_context_length(self, hf):
        assert hf.get_model_context_length("Qwen/Qwen3-Embedding-8B") == 32768
        assert hf.get_model_context_length("nomic-ai/nomic-embed-text-v1.5") == 8192

    def test_unknown_model_context_length_is_none(self, hf):
        assert hf.get_model_context_length("not/a/model") is None


# ── Chat is unsupported ──────────────────────────────────────────────────────


class TestChatUnsupported:
    def test_sync_chat_raises(self, hf):
        with pytest.raises(NotImplementedError):
            hf.chat_completion(model="any", messages=[])

    async def _call_async(self, hf):
        await hf.chat_completion_async(model="any", messages=[])

    def test_async_chat_raises(self, hf):
        import asyncio
        with pytest.raises(NotImplementedError):
            asyncio.run(self._call_async(hf))


# ── Response normalisation ───────────────────────────────────────────────────


class TestNormaliseResponse:
    """HF returns several shapes; ``_normalise_response`` must flatten them."""

    def test_sentence_level_vectors_single_input(self, hf):
        # HF sometimes strips the outer list for single-input calls.
        payload = [0.1, 0.2, 0.3]
        vectors = hf._normalise_response(payload)
        assert vectors == [[0.1, 0.2, 0.3]]

    def test_sentence_level_vectors_batch(self, hf):
        payload = [[0.1, 0.2], [0.3, 0.4]]
        vectors = hf._normalise_response(payload)
        assert vectors == [[0.1, 0.2], [0.3, 0.4]]

    def test_token_level_gets_mean_pooled(self, hf):
        # Decoder-style response: [[token_vec, token_vec, ...]]
        payload = [
            [
                [1.0, 2.0],
                [3.0, 4.0],
            ],
            [
                [0.0, 0.0],
                [2.0, 2.0],
            ],
        ]
        vectors = hf._normalise_response(payload)
        assert vectors == [
            [2.0, 3.0],   # mean of [1,2] and [3,4]
            [1.0, 1.0],   # mean of [0,0] and [2,2]
        ]

    def test_bad_shape_raises(self, hf):
        with pytest.raises(Exception, match="Unexpected HF response"):
            hf._normalise_response("not a list")
