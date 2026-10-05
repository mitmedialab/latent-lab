from typing import Optional

from .factory import get_image_client
from ..utils.logging import get_logger

logger = get_logger()


def get_image_response(**kwargs) -> str:
    """
    Generate an image using the configured image provider.
    
    Args:
        **kwargs: Arguments passed to the image generation provider
                 Common parameters include:
                 - prompt: The image prompt
                 - model: The image model to use (optional, uses env var if not provided)
                 - size: Image size (e.g., "1024x1024")
                 - n: Number of images to generate (default 1)
                 - quality: Image quality (for DALL-E 3)
                 - style: Image style (for DALL-E 3)
                 
    Returns:
        str: URL of the generated image
        
    Raises:
        ValueError: If no image provider is configured
        Exception: If image generation fails
    """
    provider = get_image_client()
    
    if not provider.is_configured():
        raise ValueError(f"Image provider {provider.provider_name} is not properly configured")
    
    return provider.image_generation(**kwargs)


def is_image_generation_available() -> bool:
    """
    Check if image generation is available and configured.
    
    Returns:
        bool: True if image generation is available
    """
    try:
        provider = get_image_client()
        return provider.is_configured()
    except Exception as e:
        logger.debug(f"Image generation not available: {e}")
        return False 