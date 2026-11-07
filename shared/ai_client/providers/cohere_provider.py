import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

import aiohttp
import requests

from .base import BaseAIProvider
from ...utils.logging import get_logger

logger = get_logger()

COHERE_API_URL = "https://api.cohere.com/v2/embed"

# Known context lengths / batch limits for Cohere embed models.
COHERE_MODEL_CONTEXT_LENGTHS = {
    "embed-v4.0": 128000,
    "embed-english-v3.0": 512,
    "embed-multilingual-v3.0": 512,
    "embed-english-light-v3.0": 512,
    "embed-multilingual-light-v3.0": 512,
}

# Cohere embed endpoint limits.
# - texts: 96 per request
# - images: 96 per request for embed-v4.0 (v3 only supports 1)
# - total payload: 20 MB
COHERE_TEXT_BATCH_SIZE = 96
COHERE_IMAGE_BATCH_SIZE = 8  # Conservative to stay under 20 MB payload cap.

IMAGE_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}


def _guess_mime(path_or_ext: str) -> str:
    ext = Path(path_or_ext).suffix.lower()
    return IMAGE_MIME_BY_EXT.get(ext, "image/jpeg")


def _bytes_to_data_url(image_bytes: bytes, mime_type: str = "image/jpeg") -> str:
    b64 = base64.b64encode(image_bytes).decode("ascii")
    return f"data:{mime_type};base64,{b64}"


def _text_batches(texts: List[str]):
    """Yield ``texts`` in slices of at most COHERE_TEXT_BATCH_SIZE, in order.
    An empty list yields nothing (no request is made)."""
    for start in range(0, len(texts), COHERE_TEXT_BATCH_SIZE):
        yield texts[start : start + COHERE_TEXT_BATCH_SIZE]


class CohereProvider(BaseAIProvider):
    """Cohere provider for multimodal embeddings via embed-v4.

    Cohere's embed-v4 model produces text and image embeddings in the same
    vector space, which lets us use a hosted API (no self-hosting required)
    while still mixing text and image items in a single dataset.

    Chat completion is not implemented — Cohere's text model is not wired in
    here; users should pair Cohere embeddings with OpenAI/Anthropic/Gemini/
    Ollama for chat + topic extraction.
    """

    def __init__(self, api_key: Optional[str] = None):
        super().__init__()
        self._api_key = api_key
        self.request_timeout = 300

    @property
    def provider_name(self) -> str:
        return "cohere"

    def get_model_context_length(self, model: str) -> Optional[int]:
        if model in COHERE_MODEL_CONTEXT_LENGTHS:
            return COHERE_MODEL_CONTEXT_LENGTHS[model]
        for known, ctx in COHERE_MODEL_CONTEXT_LENGTHS.items():
            if model.startswith(known):
                return ctx
        return None

    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        # Cohere production tier: 2000 req/min on embed. Stay well under that.
        if request_type == "embedding":
            return {
                "max_requests_per_minute": 1000,
                "max_tokens_per_minute": 2_000_000,
                "token_encoding_name": "cl100k_base",
                "max_attempts": 3,
            }
        return {
            "max_requests_per_minute": 1000,
            "max_tokens_per_minute": 2_000_000,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }

    def get_client(self):
        return None

    def get_api_key(self) -> str:
        if not self._api_key:
            self._api_key = os.getenv("COHERE_API_KEY")
        if not self._api_key:
            raise ValueError("COHERE_API_KEY must be set when using Cohere")
        return self._api_key

    def get_request_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.get_api_key()}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def check_health(self, timeout: float = 5.0) -> bool:
        try:
            key = self.get_api_key()
        except ValueError:
            return False
        return bool(key)

    def is_embedding_enabled(self) -> bool:
        from ..settings import get_embedding_model_name
        return bool(get_embedding_model_name() or os.getenv("EMBEDDING_MODEL"))

    def get_embedding_model(self) -> str:
        from ..settings import get_embedding_model_name
        model = get_embedding_model_name() or os.getenv("EMBEDDING_MODEL")
        if not model:
            raise ValueError("EMBEDDING_MODEL must be set when using Cohere embeddings")
        return model

    def supports_multimodal_embedding(self) -> bool:
        """embed-v4 shares a vector space across text and images."""
        return True

    # ── Chat (unsupported) ──

    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        raise NotImplementedError(
            "Cohere chat is not implemented in this integration. "
            "Configure a separate chat provider (OpenAI, Anthropic, Gemini, or Ollama)."
        )

    async def chat_completion_async(
        self,
        model: str,
        messages: List[Dict[str, str]],
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> str:
        raise NotImplementedError(
            "Cohere chat is not implemented in this integration. "
            "Configure a separate chat provider (OpenAI, Anthropic, Gemini, or Ollama)."
        )

    # ── Text embedding ──

    @staticmethod
    def _translate_task_type(task_type: Optional[str]) -> str:
        """Map generic task types (Gemini-style) to Cohere input_type values."""
        if not task_type:
            return "search_document"
        tt = task_type.upper()
        if tt in ("RETRIEVAL_QUERY", "QUERY", "SEARCH_QUERY"):
            return "search_query"
        if tt in ("RETRIEVAL_DOCUMENT", "DOCUMENT", "SEARCH_DOCUMENT"):
            return "search_document"
        if tt == "CLASSIFICATION":
            return "classification"
        if tt == "CLUSTERING":
            return "clustering"
        return "search_document"

    def embedding(
        self,
        input: Union[str, List[str]],
        model: str,
        **kwargs,
    ) -> Union[List[float], List[List[float]]]:
        single = isinstance(input, str)
        texts = [input] if single else list(input)
        input_type = self._translate_task_type(kwargs.pop("task_type", None))

        # Cohere accepts at most COHERE_TEXT_BATCH_SIZE texts per request
        # ("invalid request: at most 96 texts..."). Callers hand this method
        # whole lists — the v2 bottom-up producer embeds every unmatched
        # topic form of a dataset in one call — so the split lives HERE,
        # not in each caller. Order is preserved across chunks.
        headers = self.get_request_headers()
        vectors: List[List[float]] = []
        for chunk in _text_batches(texts):
            data = {
                "model": model,
                "texts": chunk,
                "input_type": input_type,
                "embedding_types": ["float"],
            }
            resp = requests.post(
                COHERE_API_URL,
                headers=headers,
                json=data,
                timeout=self.request_timeout,
            )
            if resp.status_code != 200:
                raise Exception(f"Cohere embed error: {resp.status_code}, {resp.text}")
            vectors.extend(self._extract_float_embeddings(resp.json()))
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
        vectors = await self.batch_embedding_async(
            texts, model, session=session, **kwargs
        )
        return vectors[0] if single else vectors

    async def batch_embedding_async(
        self,
        texts: List[str],
        model: str,
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> List[List[float]]:
        """Batched text embedding with Cohere's per-request cap (96 texts).
        ``embedding_async`` delegates here, so every async text call is
        split the same way the sync ``embedding`` is."""
        input_type = self._translate_task_type(kwargs.pop("task_type", None))
        results: List[List[float]] = []
        for chunk in _text_batches(list(texts)):
            data = {
                "model": model,
                "texts": chunk,
                "input_type": input_type,
                "embedding_types": ["float"],
            }
            headers = self.get_request_headers()

            async def _post(s: aiohttp.ClientSession):
                async with s.post(COHERE_API_URL, headers=headers, json=data) as resp:
                    body = await resp.json()
                    if resp.status != 200:
                        raise Exception(f"Cohere embed error: {resp.status}, {json.dumps(body)}")
                    return body

            if session is not None:
                payload = await _post(session)
            else:
                async with aiohttp.ClientSession() as s:
                    payload = await _post(s)
            results.extend(self._extract_float_embeddings(payload))
        return results

    # ── Multimodal embedding (image, optionally with text) ──

    def multimodal_embedding(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        text: Optional[str] = None,
        model: Optional[str] = None,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> List[float]:
        model = model or self.get_embedding_model()
        data_url = _bytes_to_data_url(image_bytes, mime_type)
        content: List[Dict[str, Any]] = [{"type": "image_url", "image_url": {"url": data_url}}]
        if text:
            # Cohere v2 does not accept text+image in the same input object for
            # some deployments. We embed the image alone when text is present;
            # the caption is already captured by the parallel text path.
            pass
        data = {
            "model": model,
            "inputs": [{"content": content}],
            "input_type": self._translate_task_type(task_type),
            "embedding_types": ["float"],
        }
        resp = requests.post(
            COHERE_API_URL,
            headers=self.get_request_headers(),
            json=data,
            timeout=self.request_timeout,
        )
        if resp.status_code != 200:
            raise Exception(f"Cohere multimodal embed error: {resp.status_code}, {resp.text}")
        return self._extract_float_embeddings(resp.json())[0]

    async def multimodal_embedding_async(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        text: Optional[str] = None,
        model: Optional[str] = None,
        task_type: str = "RETRIEVAL_DOCUMENT",
        session: aiohttp.ClientSession = None,
    ) -> List[float]:
        model = model or self.get_embedding_model()
        data_url = _bytes_to_data_url(image_bytes, mime_type)
        content: List[Dict[str, Any]] = [{"type": "image_url", "image_url": {"url": data_url}}]
        data = {
            "model": model,
            "inputs": [{"content": content}],
            "input_type": self._translate_task_type(task_type),
            "embedding_types": ["float"],
        }
        headers = self.get_request_headers()

        async def _post(s: aiohttp.ClientSession):
            async with s.post(COHERE_API_URL, headers=headers, json=data) as resp:
                body = await resp.json()
                if resp.status != 200:
                    raise Exception(f"Cohere multimodal embed error: {resp.status}, {json.dumps(body)}")
                return body

        if session is not None:
            payload = await _post(session)
        else:
            async with aiohttp.ClientSession() as s:
                payload = await _post(s)
        return self._extract_float_embeddings(payload)[0]

    async def multimodal_embedding_batch_async(
        self,
        items: List[Dict[str, Any]],
        model: Optional[str] = None,
        task_type: str = "RETRIEVAL_DOCUMENT",
        session: aiohttp.ClientSession = None,
    ) -> List[List[float]]:
        """Embed a batch of {image_bytes, mime_type, text?} dicts.

        Uses Cohere's ``inputs`` payload to send up to ``COHERE_IMAGE_BATCH_SIZE``
        images per request. Returns one vector per item in the same order.
        """
        model = model or self.get_embedding_model()
        results: List[List[float]] = []
        headers = self.get_request_headers()
        input_type = self._translate_task_type(task_type)

        async def _post(s: aiohttp.ClientSession, data: Dict[str, Any]):
            async with s.post(COHERE_API_URL, headers=headers, json=data) as resp:
                body = await resp.json()
                if resp.status != 200:
                    raise Exception(f"Cohere multimodal embed error: {resp.status}, {json.dumps(body)}")
                return body

        async def _run_batches(s: aiohttp.ClientSession):
            for start in range(0, len(items), COHERE_IMAGE_BATCH_SIZE):
                batch = items[start : start + COHERE_IMAGE_BATCH_SIZE]
                inputs = []
                for it in batch:
                    mime = it.get("mime_type", "image/jpeg")
                    data_url = _bytes_to_data_url(it["image_bytes"], mime)
                    inputs.append({
                        "content": [{"type": "image_url", "image_url": {"url": data_url}}],
                    })
                payload = {
                    "model": model,
                    "inputs": inputs,
                    "input_type": input_type,
                    "embedding_types": ["float"],
                }
                resp = await _post(s, payload)
                results.extend(self._extract_float_embeddings(resp))

        if session is not None:
            await _run_batches(session)
        else:
            async with aiohttp.ClientSession() as s:
                await _run_batches(s)
        return results

    # ── Helpers ──

    @staticmethod
    def _extract_float_embeddings(payload: Dict[str, Any]) -> List[List[float]]:
        """Parse Cohere's embed response into a list of float vectors.

        Cohere returns ``embeddings`` either as a list (v1 shape) or as a dict
        keyed by embedding_type (v2 shape). We requested ``embedding_types=
        ["float"]`` so the v2 shape is ``{"float": [...]}`` — handle both.
        """
        embeddings = payload.get("embeddings")
        if embeddings is None:
            raise Exception(f"Cohere embed response missing 'embeddings': {payload}")
        if isinstance(embeddings, dict):
            floats = embeddings.get("float")
            if floats is None:
                raise Exception(f"Cohere embed response missing 'embeddings.float': {payload}")
            return floats
        if isinstance(embeddings, list):
            return embeddings
        raise Exception(f"Cohere embed response has unexpected 'embeddings' shape: {type(embeddings).__name__}")
