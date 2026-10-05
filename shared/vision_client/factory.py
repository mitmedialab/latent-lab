import os
from typing import Optional

from .providers import (
    BaseVisionProvider,
    OllamaVisionProvider,
    _lazy_clip,
    _lazy_siglip2,
)
from ..utils.logging import get_logger

logger = get_logger()


# Supported VISION_PROVIDER values. Registered here so the error message and
# the introspection helpers stay in sync as we add providers.
SUPPORTED_PROVIDERS = ("ollama", "clip", "siglip2")


class VisionProviderFactory:
    """Factory class for creating vision providers based on configuration."""

    @staticmethod
    def create_provider() -> BaseVisionProvider:
        """Create the appropriate vision provider based on environment configuration."""
        provider = os.getenv("VISION_PROVIDER", "ollama").lower()

        if provider == "ollama":
            logger.debug("Creating Ollama vision provider")
            return OllamaVisionProvider()
        elif provider == "clip":
            logger.debug("Creating CLIP vision provider (HuggingFace)")
            return _lazy_clip()()
        elif provider == "siglip2":
            logger.debug("Creating SigLIP2 vision provider (HuggingFace)")
            return _lazy_siglip2()()
        else:
            raise ValueError(
                f"Unsupported vision provider: {provider}. "
                f"Supported: {', '.join(SUPPORTED_PROVIDERS)}"
            )

    @staticmethod
    def get_provider_type() -> str:
        """Get the current vision provider type."""
        return os.getenv("VISION_PROVIDER", "ollama").lower()

    @staticmethod
    def is_ollama_provider() -> bool:
        """Check if current provider is Ollama."""
        return VisionProviderFactory.get_provider_type() == "ollama"

    @staticmethod
    def is_joint_space_provider() -> bool:
        """Check if the configured provider produces joint text+image embeddings.

        Joint-space providers (CLIP, SigLIP2) embed text and images into the
        same vector space and so can serve as the *only* embedding source for
        a dataset — no separate text embedder is required.
        """
        return VisionProviderFactory.get_provider_type() in ("clip", "siglip2")


def get_vision_client() -> BaseVisionProvider:
    """
    Factory function to create the appropriate vision provider based on environment variables.

    Uses VISION_PROVIDER environment variable to determine which provider to use:
    - "ollama"  -> Ollama Vision (e.g. nomic-embed-vision via Ollama)
    - "clip"    -> HuggingFace CLIP (joint text+image space)
    - "siglip2" -> HuggingFace SigLIP2 (joint text+image space)

    Defaults to "ollama" if VISION_PROVIDER is not set.

    Returns:
        BaseVisionProvider: The configured vision provider instance
    """
    return VisionProviderFactory.create_provider()


def create_vision_client(provider_type: str) -> BaseVisionProvider:
    """
    Create a vision client with explicit provider type.

    Args:
        provider_type: The type of provider ("ollama", "clip", "siglip2")

    Returns:
        BaseVisionProvider: The configured vision provider instance
    """
    # Temporarily set the VISION_PROVIDER env var to create the specific provider
    original_provider = os.getenv("VISION_PROVIDER")
    os.environ["VISION_PROVIDER"] = provider_type

    try:
        provider = VisionProviderFactory.create_provider()
    finally:
        # Restore original provider setting
        if original_provider is not None:
            os.environ["VISION_PROVIDER"] = original_provider
        else:
            os.environ.pop("VISION_PROVIDER", None)

    return provider
