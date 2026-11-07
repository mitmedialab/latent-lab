"""Tests for the Cohere embedding provider.

These are split into two groups:

* **Unit tests** — pure Python, no network. Verify response parsing,
  input-type translation, data-URL encoding, and capability flags.
* **Live tests** — marked ``live``; hit the real Cohere API. Skipped
  automatically when ``COHERE_API_KEY`` is not set. Run them with::

      COHERE_API_KEY=... pytest tests/test_cohere_provider.py -m live
"""

from __future__ import annotations

import asyncio
import base64
import math
import os

import pytest

from shared.ai_client.providers.cohere_provider import (
    CohereProvider,
    _bytes_to_data_url,
    _guess_mime,
)


# A minimal 2×2 PNG (hand-crafted, 83 bytes). Avoids pulling in Pillow.
_TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAG0lEQVQIHWP4z8D"
    "wn4GBgYGBgYGBgYGBAQAaCwP5XaphJwAAAABJRU5ErkJggg=="
)
TINY_PNG_BYTES = base64.b64decode(_TINY_PNG_B64)


# ── Unit tests ────────────────────────────────────────────────────────────────


class TestCohereUnit:
    def test_supports_multimodal_embedding(self):
        p = CohereProvider(api_key="x")
        assert p.supports_multimodal_embedding() is True

    def test_provider_name(self):
        assert CohereProvider(api_key="x").provider_name == "cohere"

    def test_check_health_requires_key(self, monkeypatch):
        monkeypatch.delenv("COHERE_API_KEY", raising=False)
        p = CohereProvider()
        assert p.check_health() is False

    def test_check_health_with_key(self):
        p = CohereProvider(api_key="x")
        assert p.check_health() is True

    def test_get_embedding_model_from_env(self, monkeypatch):
        monkeypatch.setenv("EMBEDDING_MODEL", "embed-v4.0")
        p = CohereProvider(api_key="x")
        assert p.get_embedding_model() == "embed-v4.0"

    # ── Per-request text cap ────────────────────────────────────────────
    # Cohere refuses more than 96 texts per request ("invalid request: at
    # most 96 texts..."). The v2 bottom-up producer hands ``embedding`` every
    # unmatched topic form of a dataset in ONE list (thousands for a 2,000-row
    # CSV), so the provider must split the list itself and keep the order.

    @staticmethod
    def _fake_post(calls):
        class _Resp:
            def __init__(self, texts):
                self.status_code = 200
                self.text = ""
                self._texts = texts

            def json(self):
                # One distinguishable vector per text: [index-of-text-in-call].
                return {"embeddings": {"float": [[float(len(t))] for t in self._texts]}}

        def post(url, headers=None, json=None, timeout=None):
            calls.append(list(json["texts"]))
            return _Resp(json["texts"])

        return post

    def test_embedding_splits_at_96_texts_and_keeps_order(self, monkeypatch):
        from shared.ai_client.providers import cohere_provider as mod

        calls = []
        monkeypatch.setattr(mod.requests, "post", self._fake_post(calls))
        texts = ["x" * (i + 1) for i in range(250)]  # 250 distinct lengths
        p = CohereProvider(api_key="x")
        vectors = p.embedding(input=texts, model="embed-v4.0")

        assert [len(c) for c in calls] == [96, 96, 58]
        assert [c for call in calls for c in call] == texts
        assert vectors == [[float(len(t))] for t in texts]

    def test_embedding_small_list_is_one_request(self, monkeypatch):
        from shared.ai_client.providers import cohere_provider as mod

        calls = []
        monkeypatch.setattr(mod.requests, "post", self._fake_post(calls))
        p = CohereProvider(api_key="x")
        assert p.embedding(input=["a", "bb"], model="embed-v4.0") == [[1.0], [2.0]]
        assert len(calls) == 1
        # A single string still returns a flat vector.
        assert p.embedding(input="abc", model="embed-v4.0") == [3.0]

    def test_embedding_empty_list_makes_no_request(self, monkeypatch):
        from shared.ai_client.providers import cohere_provider as mod

        calls = []
        monkeypatch.setattr(mod.requests, "post", self._fake_post(calls))
        p = CohereProvider(api_key="x")
        assert p.embedding(input=[], model="embed-v4.0") == []
        assert calls == []

    def test_embedding_async_splits_at_96_texts(self, monkeypatch):
        """``embedding_async`` delegates to ``batch_embedding_async``, so an
        async caller with a long list is split the same way."""
        p = CohereProvider(api_key="x")
        seen = []

        async def fake_batch(texts, model, session=None, **kwargs):
            seen.append(list(texts))
            return [[float(len(t))] for t in texts]

        monkeypatch.setattr(p, "batch_embedding_async", fake_batch)
        texts = ["x" * (i + 1) for i in range(100)]
        out = asyncio.run(p.embedding_async(input=texts, model="embed-v4.0"))
        assert out == [[float(len(t))] for t in texts]
        assert seen == [texts]
        assert asyncio.run(p.embedding_async(input="ab", model="embed-v4.0")) == [2.0]

    def test_text_batches_helper(self):
        from shared.ai_client.providers.cohere_provider import (
            COHERE_TEXT_BATCH_SIZE,
            _text_batches,
        )

        assert COHERE_TEXT_BATCH_SIZE == 96
        assert list(_text_batches([])) == []
        assert [len(b) for b in _text_batches(list(range(97)))] == [96, 1]

    def test_translate_task_type(self):
        t = CohereProvider._translate_task_type
        assert t("RETRIEVAL_QUERY") == "search_query"
        assert t("SEARCH_QUERY") == "search_query"
        assert t("RETRIEVAL_DOCUMENT") == "search_document"
        assert t("SEARCH_DOCUMENT") == "search_document"
        assert t("CLASSIFICATION") == "classification"
        assert t("CLUSTERING") == "clustering"
        assert t(None) == "search_document"
        assert t("anything-else") == "search_document"

    def test_extract_float_embeddings_v2_shape(self):
        payload = {"embeddings": {"float": [[0.1, 0.2, 0.3]]}}
        assert CohereProvider._extract_float_embeddings(payload) == [[0.1, 0.2, 0.3]]

    def test_extract_float_embeddings_v1_shape(self):
        payload = {"embeddings": [[0.1, 0.2, 0.3]]}
        assert CohereProvider._extract_float_embeddings(payload) == [[0.1, 0.2, 0.3]]

    def test_extract_float_embeddings_missing_raises(self):
        with pytest.raises(Exception, match="missing 'embeddings'"):
            CohereProvider._extract_float_embeddings({})

    def test_extract_float_embeddings_v2_missing_float_raises(self):
        with pytest.raises(Exception, match=r"missing 'embeddings.float'"):
            CohereProvider._extract_float_embeddings({"embeddings": {"int8": []}})

    def test_bytes_to_data_url(self):
        url = _bytes_to_data_url(b"hello", "image/png")
        assert url == "data:image/png;base64,aGVsbG8="

    def test_guess_mime(self):
        assert _guess_mime("foo.png") == "image/png"
        assert _guess_mime("foo.JPG") == "image/jpeg"
        assert _guess_mime("foo.jpeg") == "image/jpeg"
        assert _guess_mime("foo.webp") == "image/webp"
        assert _guess_mime("foo.unknown") == "image/jpeg"

    def test_bulk_processing_config_embedding_shape(self):
        cfg = CohereProvider(api_key="x").get_bulk_processing_config("embedding")
        assert set(cfg) >= {
            "max_requests_per_minute",
            "max_tokens_per_minute",
            "token_encoding_name",
            "max_attempts",
        }
        assert cfg["max_requests_per_minute"] > 0

    def test_chat_completion_not_implemented(self):
        p = CohereProvider(api_key="x")
        with pytest.raises(NotImplementedError):
            p.chat_completion(model="embed-v4.0", messages=[{"role": "user", "content": "hi"}])


# ── Live tests (skipped without an API key) ───────────────────────────────────

live = pytest.mark.live
pytestmark_live = pytest.mark.skipif(
    not os.getenv("COHERE_API_KEY"),
    reason="COHERE_API_KEY not set; skipping live Cohere API tests",
)


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return dot / (na * nb) if na and nb else 0.0


@live
@pytestmark_live
class TestCohereLive:
    """Hit the real Cohere embed endpoint. Network required."""

    MODEL = "embed-v4.0"

    @pytest.fixture(scope="class")
    def provider(self):
        return CohereProvider()  # reads COHERE_API_KEY from env

    def test_text_embedding_sync_single(self, provider):
        v = provider.embedding("A red apple on a wooden table", model=self.MODEL)
        assert isinstance(v, list) and len(v) > 0
        assert all(isinstance(x, (int, float)) for x in v)

    def test_text_embedding_sync_batch(self, provider):
        vs = provider.embedding(["a cat", "a dog", "a car"], model=self.MODEL)
        assert len(vs) == 3
        dim = len(vs[0])
        assert dim > 0
        assert all(len(v) == dim for v in vs)

    def test_search_query_input_type(self, provider):
        vq = provider.embedding(
            "a feline pet", model=self.MODEL, task_type="RETRIEVAL_QUERY"
        )
        vd = provider.embedding("a cat", model=self.MODEL)  # document
        assert len(vq) == len(vd)

    def test_text_embedding_async(self, provider):
        v = asyncio.run(provider.embedding_async("hello world", model=self.MODEL))
        assert isinstance(v, list) and len(v) > 0

    def test_batch_embedding_async(self, provider):
        vs = asyncio.run(
            provider.batch_embedding_async(
                ["cats are cute", "dogs are loyal", "birds can fly"],
                model=self.MODEL,
            )
        )
        assert len(vs) == 3

    def test_multimodal_sync(self, provider):
        v = provider.multimodal_embedding(
            image_bytes=TINY_PNG_BYTES, mime_type="image/png", model=self.MODEL
        )
        assert isinstance(v, list) and len(v) > 0

    def test_multimodal_async(self, provider):
        v = asyncio.run(
            provider.multimodal_embedding_async(
                image_bytes=TINY_PNG_BYTES, mime_type="image/png", model=self.MODEL
            )
        )
        assert isinstance(v, list) and len(v) > 0

    def test_multimodal_batch(self, provider):
        vs = asyncio.run(
            provider.multimodal_embedding_batch_async(
                items=[{"image_bytes": TINY_PNG_BYTES, "mime_type": "image/png"}] * 3,
                model=self.MODEL,
            )
        )
        assert len(vs) == 3

    def test_text_and_image_share_vector_space(self, provider):
        """Text and image embeddings must come back with the same dimension."""
        v_text = provider.embedding("a red image", model=self.MODEL)
        v_image = provider.multimodal_embedding(
            image_bytes=TINY_PNG_BYTES, mime_type="image/png", model=self.MODEL
        )
        assert len(v_text) == len(v_image), (
            f"text dim {len(v_text)} != image dim {len(v_image)} — "
            "Cohere embed-v4 should share a vector space across modalities"
        )

    def test_cross_modal_retrieval_sanity(self, provider):
        """A 2×2 red image should match 'red' text more than 'green' text."""
        v_red = provider.embedding(
            "a solid red image", model=self.MODEL, task_type="RETRIEVAL_QUERY"
        )
        v_green = provider.embedding(
            "a solid green image", model=self.MODEL, task_type="RETRIEVAL_QUERY"
        )
        v_img = provider.multimodal_embedding(
            image_bytes=TINY_PNG_BYTES, mime_type="image/png", model=self.MODEL
        )
        s_red = _cosine(v_red, v_img)
        s_green = _cosine(v_green, v_img)
        assert s_red > s_green, (
            f"cross-modal retrieval failed: cos(red, img)={s_red:.4f}, "
            f"cos(green, img)={s_green:.4f}"
        )
