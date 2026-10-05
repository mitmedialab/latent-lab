"""
nomic-embed-vision integration for direct image embedding.

nomic-embed-vision shares the same 768-dim embedding space as nomic-embed-text
(trained via LiT — Locked Image Tuning). This module loads the model natively
on macOS with MPS (Apple Silicon) and generates embeddings without text captioning.
"""

import logging
import os
import threading
from typing import Optional

import numpy as np
import torch
from PIL import Image

log = logging.getLogger(__name__)

# Model cache and GPU lock — uses RLock (reentrant) because public functions
# acquire the lock and then call load_vision_embed_model() which also acquires it.
_vision_model = None
_vision_processor = None
_vision_lock = threading.RLock()

VISION_EMBED_MODEL = os.getenv("VISION_EMBED_MODEL", "nomic-ai/nomic-embed-vision-v1.5")
VISION_EMBED_DIM = 768


def _get_device():
    """Get the best available device (MPS for Apple Silicon, else CPU)."""
    if torch.backends.mps.is_available():
        return torch.device("mps")
    elif torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def load_vision_embed_model():
    """Load nomic-embed-vision-v1.5 via transformers + MPS (Apple Silicon).

    Returns (model, processor) tuple. Thread-safe — only loads once.
    """
    global _vision_model, _vision_processor

    if _vision_model is not None and _vision_processor is not None:
        return _vision_model, _vision_processor

    with _vision_lock:
        # Double-check after acquiring lock
        if _vision_model is not None and _vision_processor is not None:
            return _vision_model, _vision_processor

        from transformers import AutoModel, AutoProcessor

        log.info(f"Loading vision embedding model: {VISION_EMBED_MODEL}")
        device = _get_device()
        log.info(f"Using device: {device}")

        _vision_processor = AutoProcessor.from_pretrained(VISION_EMBED_MODEL, trust_remote_code=True)
        _vision_model = AutoModel.from_pretrained(VISION_EMBED_MODEL, trust_remote_code=True)
        _vision_model = _vision_model.to(device)
        _vision_model.eval()

        log.info(f"Vision embedding model loaded on {device}")
        return _vision_model, _vision_processor


def get_image_embedding(pil_image: Image.Image) -> Optional[list]:
    """Generate 768-dim embedding from a PIL Image.

    Thread-locked for GPU serialization (same pattern as VLM).

    Returns:
        list[float] of length 768, or None on failure.
    """
    with _vision_lock:
        try:
            model, processor = load_vision_embed_model()
            device = next(model.parameters()).device

            inputs = processor(images=pil_image, return_tensors="pt")
            inputs = {k: v.to(device) for k, v in inputs.items()}

            with torch.no_grad():
                outputs = model(**inputs)

            # Use CLS token or mean pooling depending on model architecture
            if hasattr(outputs, "last_hidden_state"):
                embedding = outputs.last_hidden_state[:, 0, :]  # CLS token
            else:
                embedding = outputs.pooler_output

            embedding = torch.nn.functional.normalize(embedding, p=2, dim=1)
            embedding_list = embedding.squeeze().cpu().numpy().tolist()

            if len(embedding_list) != VISION_EMBED_DIM:
                log.warning(
                    f"Unexpected embedding dimension: {len(embedding_list)} "
                    f"(expected {VISION_EMBED_DIM})"
                )

            return embedding_list

        except Exception as e:
            log.error(f"Vision embedding failed: {e}")
            return None


def get_image_embeddings_batch(pil_images: list) -> list:
    """Generate embeddings for a batch of PIL Images.

    Returns:
        list of (list[float] | None) — one embedding per input image.
    """
    with _vision_lock:
        try:
            model, processor = load_vision_embed_model()
            device = next(model.parameters()).device

            inputs = processor(images=pil_images, return_tensors="pt", padding=True)
            inputs = {k: v.to(device) for k, v in inputs.items()}

            with torch.no_grad():
                outputs = model(**inputs)

            if hasattr(outputs, "last_hidden_state"):
                embeddings = outputs.last_hidden_state[:, 0, :]
            else:
                embeddings = outputs.pooler_output

            embeddings = torch.nn.functional.normalize(embeddings, p=2, dim=1)
            return embeddings.cpu().numpy().tolist()

        except Exception as e:
            log.error(f"Batch vision embedding failed: {e}")
            return [None] * len(pil_images)


def is_vision_embed_available() -> bool:
    """Check if the vision embedding model can be loaded."""
    try:
        load_vision_embed_model()
        return True
    except Exception as e:
        log.warning(f"Vision embedding not available: {e}")
        return False
