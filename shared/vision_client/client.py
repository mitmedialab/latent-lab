from typing import List, Optional, Union
import aiohttp

from .factory import get_vision_client
from ..utils.logging import get_logger

logger = get_logger()


def get_image_embedding_response(image_input: Union[str, bytes], model: str, **kwargs) -> List[float]:
    """
    Get image embedding using the configured vision provider.

    Args:
        image_input: Image URL, file path, or image bytes
        model: The vision model to use
        **kwargs: Additional parameters

    Returns:
        List[float]: The image embedding
    """
    provider = get_vision_client()
    return provider.image_embedding(image_input=image_input, model=model, **kwargs)


async def get_image_embedding_response_async(image_input: Union[str, bytes], model: str, session: Optional[aiohttp.ClientSession] = None, **kwargs) -> List[float]:
    """
    Get image embedding asynchronously using the configured vision provider.

    Args:
        image_input: Image URL, file path, or image bytes
        model: The vision model to use
        session: Optional aiohttp session (not used by all providers)
        **kwargs: Additional parameters

    Returns:
        List[float]: The image embedding
    """
    provider = get_vision_client()
    return await provider.image_embedding_async(image_input=image_input, model=model, **kwargs)


def is_vision_embedding_enabled() -> bool:
    """
    Check if vision embedding is configured and enabled.

    Returns:
        bool: True if vision embedding is available, False otherwise
    """
    try:
        provider = get_vision_client()
        return provider.is_vision_embedding_enabled()
    except Exception:
        # If we can't create a provider or check configuration, assume disabled
        return False


def get_vision_embedding_model() -> str:
    """
    Get the configured vision embedding model.

    Returns:
        str: The vision embedding model name

    Raises:
        ValueError: If vision embedding is not configured
    """
    provider = get_vision_client()
    return provider.get_vision_embedding_model()


# ── Joint-space (CLIP / SigLIP2) helpers ───────────────────────────────────


def is_joint_space_vision_active() -> bool:
    """True when the configured vision provider produces text + image
    embeddings in a single shared space (CLIP, SigLIP2).

    Used by the embedding pipeline to decide whether to route *all* items
    (text and image) through the vision client instead of mixing two
    incompatible vector spaces.
    """
    try:
        provider = get_vision_client()
        return provider.supports_text_embedding()
    except Exception:
        return False


def get_text_embedding_response(text: Union[str, List[str]], model: str, **kwargs):
    """Embed text in the joint vision/text space (CLIP, SigLIP2)."""
    provider = get_vision_client()
    return provider.text_embedding(text=text, model=model, **kwargs)


async def get_text_embedding_response_async(text: Union[str, List[str]], model: str, **kwargs):
    """Async equivalent of :func:`get_text_embedding_response`."""
    provider = get_vision_client()
    return await provider.text_embedding_async(text=text, model=model, **kwargs)
