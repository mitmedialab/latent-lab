"""Shared scaffolding for HuggingFace dual-tower vision providers (CLIP, SigLIP2).

These models ship a single checkpoint that contains *both* an image encoder
and a text encoder trained with contrastive loss, so vectors from the two
towers are directly comparable. The wrapper providers expose:

- ``image_embedding[_async]`` — encode one image
- ``text_embedding[_async]``  — encode one or many strings into the same space

Heavy imports (``torch``, ``transformers``, ``PIL``) are deferred to first
use so that environments which never invoke a joint-space provider don't pay
the import cost. Model loading is thread-locked and cached per process so a
processing-server worker only pays the warm-up tax once.
"""

from __future__ import annotations

import asyncio
import io
import os
import threading
from typing import Any, List, Optional, Tuple, Union

from .base import BaseVisionProvider
from ...utils.logging import get_logger

logger = get_logger()


class HFJointEmbeddingProvider(BaseVisionProvider):
    """Base for CLIP-style providers that embed text + images jointly.

    Subclasses must override:

    - ``provider_name``
    - ``default_model`` — HF repo id used when no model is requested
    - ``_load_model_and_processor(repo_id)`` — return ``(model, processor)``
    - ``_encode_image(model, processor, pil_images)`` → list of vectors
    - ``_encode_text(model, processor, texts)`` → list of vectors
    """

    default_model: str = ""

    # Process-wide cache: ``{repo_id: (model, processor)}``. Distinct repo_ids
    # can coexist; in practice a worker uses one. We use an RLock because the
    # public methods may call helpers that re-acquire it.
    _MODEL_CACHE: dict = {}
    _MODEL_LOCK = threading.RLock()

    def __init__(self):
        super().__init__()

    # ── BaseVisionProvider overrides ───────────────────────────────────────

    def get_client(self):
        """No persistent client — returns the (model, processor) pair, lazy-loaded."""
        return self._get_model_and_processor(self._resolve_model_id())

    def supports_text_embedding(self) -> bool:
        return True

    def is_vision_embedding_enabled(self) -> bool:
        # Joint-space providers are always considered "enabled" once selected
        # (the model id can come from VISION_EMBEDDING_MODEL or fall back to
        # the provider's default — both are valid).
        return True

    def get_vision_embedding_model(self) -> str:
        return self._resolve_model_id()

    # ── Image embedding ────────────────────────────────────────────────────

    def image_embedding(self, image_input: Union[str, bytes], model: str, **kwargs) -> List[float]:
        repo_id = self._resolve_model_id(model)
        pil = self._load_image(image_input)
        m, p = self._get_model_and_processor(repo_id)
        with self._MODEL_LOCK:
            vecs = self._encode_image(m, p, [pil])
        return vecs[0]

    async def image_embedding_async(self, image_input: Union[str, bytes], model: str, **kwargs) -> List[float]:
        # transformers + torch are sync; off-load to a worker thread so we
        # don't block the event loop.
        return await asyncio.to_thread(self.image_embedding, image_input, model, **kwargs)

    def image_embedding_batch(self, image_inputs: List[Union[str, bytes]], model: str, **kwargs) -> List[List[float]]:
        repo_id = self._resolve_model_id(model)
        pils = [self._load_image(x) for x in image_inputs]
        m, p = self._get_model_and_processor(repo_id)
        with self._MODEL_LOCK:
            return self._encode_image(m, p, pils)

    async def image_embedding_batch_async(self, image_inputs: List[Union[str, bytes]], model: str, **kwargs) -> List[List[float]]:
        return await asyncio.to_thread(self.image_embedding_batch, image_inputs, model, **kwargs)

    # ── Text embedding (joint space) ───────────────────────────────────────

    def text_embedding(self, text: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
        repo_id = self._resolve_model_id(model)
        is_single = isinstance(text, str)
        texts = [text] if is_single else list(text)
        m, p = self._get_model_and_processor(repo_id)
        with self._MODEL_LOCK:
            vecs = self._encode_text(m, p, texts)
        return vecs[0] if is_single else vecs

    async def text_embedding_async(self, text: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
        return await asyncio.to_thread(self.text_embedding, text, model, **kwargs)

    # ── Hooks subclasses must implement ────────────────────────────────────

    def _load_model_and_processor(self, repo_id: str) -> Tuple[Any, Any]:
        raise NotImplementedError

    def _encode_image(self, model: Any, processor: Any, pil_images: List[Any]) -> List[List[float]]:
        raise NotImplementedError

    def _encode_text(self, model: Any, processor: Any, texts: List[str]) -> List[List[float]]:
        raise NotImplementedError

    # ── Internals ──────────────────────────────────────────────────────────

    def _resolve_model_id(self, requested: Optional[str] = None) -> str:
        """Decide which HF repo id to use.

        Precedence: explicit ``requested`` arg → ``VISION_EMBEDDING_MODEL`` env
        var → the subclass ``default_model``.
        """
        if requested and requested.strip():
            return requested.strip()
        env_model = os.getenv("VISION_EMBEDDING_MODEL", "").strip()
        if env_model:
            return env_model
        if not self.default_model:
            raise ValueError(
                f"{self.provider_name}: no model configured. Set "
                "VISION_EMBEDDING_MODEL or pass model=... explicitly."
            )
        return self.default_model

    def _get_model_and_processor(self, repo_id: str) -> Tuple[Any, Any]:
        """Return cached (model, processor); load on first miss."""
        cached = self._MODEL_CACHE.get(repo_id)
        if cached is not None:
            return cached
        with self._MODEL_LOCK:
            cached = self._MODEL_CACHE.get(repo_id)
            if cached is not None:
                return cached
            logger.info(f"{self.provider_name}: loading {repo_id} (one-time)…")
            model, processor = self._load_model_and_processor(repo_id)
            self._MODEL_CACHE[repo_id] = (model, processor)
            logger.info(f"{self.provider_name}: {repo_id} ready")
            return model, processor

    @staticmethod
    def _load_image(image_input: Union[str, bytes]):
        """Decode a path / file:// URI / http(s) URL / raw bytes into a PIL.Image (RGB)."""
        from PIL import Image  # deferred import

        if isinstance(image_input, (bytes, bytearray)):
            return Image.open(io.BytesIO(image_input)).convert("RGB")

        path = image_input
        # Cloud deployments store image paths as HTTP(S) URLs (e.g. GCS). PIL's
        # Image.open() only handles local files, so fetch the bytes over HTTP.
        if isinstance(path, str) and (path.startswith("http://") or path.startswith("https://")):
            import requests  # deferred import (already a dependency)

            resp = requests.get(path, timeout=30)
            resp.raise_for_status()
            return Image.open(io.BytesIO(resp.content)).convert("RGB")

        if isinstance(path, str) and path.startswith("file://"):
            path = path[7:]
        return Image.open(path).convert("RGB")

    @staticmethod
    def _select_torch_device():
        import torch  # deferred import

        if torch.cuda.is_available():
            return torch.device("cuda")
        if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            return torch.device("mps")
        return torch.device("cpu")
