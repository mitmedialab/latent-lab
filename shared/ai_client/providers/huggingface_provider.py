"""HuggingFace Inference API embedding provider.

Purpose: host the large MTEB-leader embedders (F2LLM-v2-14B,
Octen-Embeddings-8B) that don't fit in Ollama's public library or that the
user wants to try without setting up GPU infrastructure.

Two URL shapes are supported:

1. **Serverless Inference API** (default when only ``HUGGINGFACE_API_TOKEN``
   is set) — hits ``https://api-inference.huggingface.co/pipeline/feature-extraction/{model}``.
   Works for models in the ~1 B-parameter range.
2. **Dedicated Inference Endpoint** (set ``HUGGINGFACE_ENDPOINT_URL`` to the
   endpoint URL) — posts the payload directly. Required for the 8 B/14 B
   models, which aren't available on the serverless tier.

Only text embeddings are implemented. Chat completion raises
``NotImplementedError`` — pair this provider with OpenAI / Anthropic /
Ollama / Gemini for topic extraction the same way Cohere does.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Dict, List, Optional, Union

import aiohttp
import requests

from .base import BaseAIProvider
from ...utils.logging import get_logger

logger = get_logger()

DEFAULT_SERVERLESS_BASE = "https://api-inference.huggingface.co"

# Known output dimensions for curated HF models. Purely informational — the
# provider does not enforce dimensions; this is used for logging and for the
# /embedding-models endpoint metadata.
HF_MODEL_DIMENSIONS = {
    "nomic-ai/nomic-embed-text-v1.5": 768,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
    "Qwen/Qwen3-Embedding-8B": 4096,
    "ByteDance-Seed/F2LLM-v2-14B": 4096,
    "Octen/Octen-Embeddings-8B": 4096,
}

# Conservative context windows. The serverless API truncates silently, so
# these are used by the bulk processor to decide when to chunk input.
HF_MODEL_CONTEXT_LENGTHS = {
    "nomic-ai/nomic-embed-text-v1.5": 8192,
    "sentence-transformers/all-MiniLM-L6-v2": 512,
    "Qwen/Qwen3-Embedding-8B": 32768,
    "ByteDance-Seed/F2LLM-v2-14B": 8192,
    "Octen/Octen-Embeddings-8B": 8192,
}


class HuggingFaceProvider(BaseAIProvider):
    """Embedding-only provider backed by the HuggingFace Inference API."""

    def __init__(self, api_key: Optional[str] = None):
        super().__init__()
        self._api_key = api_key
        # HF can be slow on cold-start — the serverless API returns 503
        # while the model is loading, which we retry automatically.
        self.request_timeout = 300

    # ── identity ──

    @property
    def provider_name(self) -> str:
        return "huggingface"

    def get_client(self):
        # No SDK client — direct HTTP.
        return None

    def get_api_key(self) -> str:
        if not self._api_key:
            self._api_key = os.getenv("HUGGINGFACE_API_TOKEN") or os.getenv("HF_TOKEN")
        if not self._api_key:
            raise ValueError(
                "HUGGINGFACE_API_TOKEN must be set when using the HuggingFace "
                "embedding provider. Create a read token at "
                "https://huggingface.co/settings/tokens."
            )
        return self._api_key

    def get_request_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.get_api_key()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    # ── configuration ──

    def is_embedding_enabled(self) -> bool:
        from ..settings import get_embedding_model_name
        return bool(get_embedding_model_name() or os.getenv("EMBEDDING_MODEL"))

    def get_embedding_model(self) -> str:
        from ..settings import get_embedding_model_name
        model = get_embedding_model_name() or os.getenv("EMBEDDING_MODEL")
        if not model:
            raise ValueError(
                "EMBEDDING_MODEL must be set when using HuggingFace embeddings "
                "(e.g. 'Qwen/Qwen3-Embedding-8B' or 'nomic-ai/nomic-embed-text-v1.5')."
            )
        return model

    def get_model_context_length(self, model: str) -> Optional[int]:
        return HF_MODEL_CONTEXT_LENGTHS.get(model)

    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        """HF rate limits vary by tier; these defaults are conservative.

        Free / PRO serverless:  ~300 req/min
        Inference Endpoints:    model-dependent (set env to override)
        """
        env_rpm = int(os.getenv("HUGGINGFACE_MAX_REQUESTS_PER_MINUTE", "300"))
        return {
            "max_requests_per_minute": env_rpm,
            "max_tokens_per_minute": env_rpm * 2000,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 5,  # serverless cold-start 503s need extra retries
            "max_concurrent_requests": int(
                os.getenv("HUGGINGFACE_MAX_CONCURRENT_REQUESTS", "4")
            ),
        }

    def check_health(self, timeout: float = 5.0) -> bool:
        try:
            self.get_api_key()
            return True
        except ValueError:
            return False

    # ── URL resolution ──

    def _endpoint_url(self, model: str) -> str:
        """Resolve the URL to POST to for a given model.

        If ``HUGGINGFACE_ENDPOINT_URL`` is set, we use it verbatim — this is
        the "dedicated endpoint" case used for 8 B / 14 B embedders. Otherwise
        we build the serverless feature-extraction URL.
        """
        dedicated = os.getenv("HUGGINGFACE_ENDPOINT_URL")
        if dedicated:
            return dedicated.rstrip("/")
        base = os.getenv("HUGGINGFACE_BASE_URL", DEFAULT_SERVERLESS_BASE).rstrip("/")
        return f"{base}/pipeline/feature-extraction/{model}"

    # ── chat (unsupported) ──

    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        raise NotImplementedError(
            "HuggingFace chat completion is not implemented in this integration. "
            "Use it only as an embedding provider; pair with OpenAI / Anthropic / "
            "Ollama / Gemini for chat + topic extraction."
        )

    async def chat_completion_async(
        self,
        model: str,
        messages: List[Dict[str, str]],
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> str:
        raise NotImplementedError(
            "HuggingFace chat completion is not implemented in this integration."
        )

    # ── embedding ──

    @staticmethod
    def _normalise_response(payload: Any) -> List[List[float]]:
        """HF feature-extraction returns several shapes depending on the model.

        - Sentence-transformers models: ``[[...], [...]]`` (one vector per input).
        - Decoder models (Qwen, F2LLM, Octen) often return one vector per token
          wrapped in a list: ``[[[...], [...], ...]]``. We mean-pool to get a
          single vector per input.

        This helper squeezes both shapes to ``List[List[float]]``.
        """
        if not isinstance(payload, list):
            raise Exception(f"Unexpected HF response shape: {type(payload).__name__}")

        # Single-input path: HF may strip the outer list for single inputs on
        # the serverless API. Wrap it back for uniform handling.
        if payload and isinstance(payload[0], (int, float)):
            payload = [payload]

        vectors: List[List[float]] = []
        for item in payload:
            if not isinstance(item, list):
                raise Exception(f"Unexpected HF response element shape: {type(item).__name__}")
            if item and isinstance(item[0], list):
                # Token-level embeddings — mean-pool to one vector.
                n_tokens = len(item)
                dim = len(item[0])
                pooled = [0.0] * dim
                for tok in item:
                    for i, v in enumerate(tok):
                        pooled[i] += v
                pooled = [v / n_tokens for v in pooled]
                vectors.append(pooled)
            else:
                # Already a sentence-level vector.
                vectors.append(item)
        return vectors

    def embedding(
        self,
        input: Union[str, List[str]],
        model: str,
        **kwargs,
    ) -> Union[List[float], List[List[float]]]:
        single = isinstance(input, str)
        texts = [input] if single else list(input)
        kwargs.pop("task_type", None)  # provider-specific in Gemini; ignored here

        data = {"inputs": texts, "options": {"wait_for_model": True}}
        resp = requests.post(
            self._endpoint_url(model),
            headers=self.get_request_headers(),
            json=data,
            timeout=self.request_timeout,
        )
        if resp.status_code != 200:
            raise Exception(f"HuggingFace embed error: {resp.status_code}, {resp.text}")
        vectors = self._normalise_response(resp.json())
        return vectors[0] if single else vectors

    async def embedding_async(
        self,
        input: Union[str, List[str]],
        model: str,
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> Union[List[float], List[List[float]]]:
        single = isinstance(input, str)
        texts = [input] if single else list(input)
        kwargs.pop("task_type", None)

        data = {"inputs": texts, "options": {"wait_for_model": True}}
        headers = self.get_request_headers()
        url = self._endpoint_url(model)

        async def _post(s: aiohttp.ClientSession):
            async with s.post(url, headers=headers, json=data) as resp:
                body_text = await resp.text()
                if resp.status != 200:
                    raise Exception(
                        f"HuggingFace embed error: {resp.status}, {body_text}"
                    )
                return json.loads(body_text)

        if session is not None:
            payload = await _post(session)
        else:
            async with aiohttp.ClientSession() as s:
                payload = await _post(s)

        vectors = self._normalise_response(payload)
        return vectors[0] if single else vectors

    async def batch_embedding_async(
        self,
        texts: List[str],
        model: str,
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> List[List[float]]:
        """Batch embed texts. HF accepts ``inputs: [...]`` natively."""
        batch_size = int(os.getenv("HUGGINGFACE_EMBED_BATCH_SIZE", "32"))
        results: List[List[float]] = []
        for start in range(0, len(texts), batch_size):
            chunk = texts[start : start + batch_size]
            vectors = await self.embedding_async(
                chunk, model=model, session=session, **kwargs,
            )
            # embedding_async returns a list-of-vectors for list input
            results.extend(vectors if isinstance(vectors[0], list) else [vectors])
        return results

    def supports_multimodal_embedding(self) -> bool:
        # All curated HF models are text-only. Adding a CLIP-style joint
        # encoder would flip this to True and require multimodal plumbing.
        return False
