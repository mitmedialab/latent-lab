from abc import ABC, abstractmethod
from typing import Dict, Any, List, Union


class BaseVisionProvider(ABC):
    """Abstract base class for vision providers."""

    def __init__(self):
        self._client = None

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return the name of the vision provider."""
        pass

    @abstractmethod
    def get_client(self):
        """Get or create the underlying client instance."""
        pass

    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        """Get bulk processing configuration for this provider.

        Args:
            request_type: Type of request ("embedding", "default")
        """
        return {
            "max_requests_per_minute": 60,
            "max_tokens_per_minute": 90000,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }

    @abstractmethod
    def image_embedding(self, image_input: Union[str, bytes], model: str, **kwargs) -> List[float]:
        """Get image embedding response."""
        pass

    @abstractmethod
    async def image_embedding_async(self, image_input: Union[str, bytes], model: str, **kwargs) -> List[float]:
        """Get image embedding response asynchronously."""
        pass

    def supports_image_embedding(self) -> bool:
        """Check if provider supports image embeddings."""
        return True

    # ── Joint-space (text+image) capability ────────────────────────────────
    # CLIP-style models trained with contrastive image/text loss have *both*
    # an image encoder and a text encoder that project into the same vector
    # space. Providers that wrap such a model (CLIP, SigLIP2, …) override
    # ``supports_text_embedding`` and implement ``text_embedding[_async]`` so
    # the same provider can embed both modalities into one space.

    def supports_text_embedding(self) -> bool:
        """Whether this provider can also embed text in the *same* space as
        ``image_embedding`` — i.e. it is a joint-space (CLIP-like) model."""
        return False

    def text_embedding(self, text: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
        """Embed text in the same vector space as ``image_embedding``.

        Default raises NotImplementedError; joint-space providers override.
        """
        raise NotImplementedError(
            f"{self.provider_name} does not provide a text encoder in the "
            "image embedding space."
        )

    async def text_embedding_async(self, text: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
        """Async equivalent of :meth:`text_embedding`."""
        raise NotImplementedError(
            f"{self.provider_name} does not provide a text encoder in the "
            "image embedding space."
        )

    def is_vision_embedding_enabled(self) -> bool:
        """Check if vision embedding is configured and enabled."""
        import os
        vision_model = os.getenv("VISION_EMBEDDING_MODEL")
        return bool(vision_model and vision_model.strip())

    def get_vision_embedding_model(self) -> str:
        """Get the configured vision embedding model."""
        import os
        vision_model = os.getenv("VISION_EMBEDDING_MODEL")
        if not vision_model or not vision_model.strip():
            raise ValueError("VISION_EMBEDDING_MODEL is not configured")
        return vision_model
