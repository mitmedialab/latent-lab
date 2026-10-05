import os
from typing import Dict, Type, Optional

from .providers.base import BaseImageProvider
from .providers.openai_image_provider import OpenAIImageProvider
from .providers.azure_openai_image_provider import AzureOpenAIImageProvider
from ..utils.logging import get_logger

logger = get_logger()


class ImageProviderFactory:
    """Factory for creating image providers."""
    
    _providers: Dict[str, Type[BaseImageProvider]] = {
        "openai": OpenAIImageProvider,
        "azure-openai": AzureOpenAIImageProvider,
    }
    
    @classmethod
    def get_available_providers(cls) -> Dict[str, Type[BaseImageProvider]]:
        """Get all available image providers."""
        return cls._providers.copy()
    
    @classmethod
    def create_provider(cls, provider_name: str) -> BaseImageProvider:
        """Create a provider instance by name."""
        if provider_name not in cls._providers:
            available = list(cls._providers.keys())
            raise ValueError(f"Unknown image provider: {provider_name}. Available providers: {available}")
        
        provider_class = cls._providers[provider_name]
        return provider_class()
    
    @classmethod
    def get_configured_provider(cls) -> Optional[BaseImageProvider]:
        """Get the first configured provider based on environment variables."""
        # Check each provider to see if it's configured
        for provider_name, provider_class in cls._providers.items():
            try:
                provider = provider_class()
                if provider.is_configured():
                    logger.info(f"Using configured image provider: {provider_name}")
                    return provider
            except Exception as e:
                logger.debug(f"Provider {provider_name} not configured: {e}")
                continue
        
        return None


# Global instance
_image_provider_instance: Optional[BaseImageProvider] = None


def create_image_client(provider_name: Optional[str] = None) -> BaseImageProvider:
    """
    Create an image client instance.
    
    Args:
        provider_name: Optional provider name. If not provided, uses IMAGE_PROVIDER env var
        
    Returns:
        BaseImageProvider: The image provider instance
    """
    if provider_name is None:
        provider_name = os.getenv("IMAGE_PROVIDER", "openai")
    
    return ImageProviderFactory.create_provider(provider_name)


def get_image_client() -> BaseImageProvider:
    """
    Get the global image client instance.
    
    Returns:
        BaseImageProvider: The global image provider instance
    """
    global _image_provider_instance
    
    if _image_provider_instance is None:
        # Try to get from environment variable first
        provider_name = os.getenv("IMAGE_PROVIDER")
        
        if provider_name:
            # Use specified provider
            _image_provider_instance = create_image_client(provider_name)
        else:
            # Auto-detect configured provider
            _image_provider_instance = ImageProviderFactory.get_configured_provider()
            
            if _image_provider_instance is None:
                # Fallback to OpenAI if no provider is configured
                logger.warning("No image provider is configured. Using OpenAI as fallback.")
                _image_provider_instance = create_image_client("openai")
    
    return _image_provider_instance 