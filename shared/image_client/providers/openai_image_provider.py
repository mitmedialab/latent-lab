import os
from typing import Dict, Any

from openai import OpenAI

from .base import BaseImageProvider
from ...utils.logging import get_logger

logger = get_logger()


class OpenAIImageProvider(BaseImageProvider):
    """OpenAI image generation provider implementation."""
    
    def __init__(self):
        super().__init__()
        
    @property
    def provider_name(self) -> str:
        return "openai"
    
    def get_client(self) -> OpenAI:
        """Get OpenAI client."""
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("OPENAI_API_KEY environment variable is required")
        
        return OpenAI(api_key=api_key)
    
    def image_generation(self, **kwargs) -> str:
        """Generate image using OpenAI DALL-E."""
        client = self.get_client()
        
        # Use environment variable for model if not specified in kwargs
        if 'model' not in kwargs:
            default_model = os.getenv("OPENAI_IMAGE_MODEL", "dall-e-3")
            kwargs['model'] = default_model
            logger.debug(f"Using OpenAI image model: {kwargs['model']}")
        
        response = client.images.generate(**kwargs)
        return response.data[0].url
    
    def is_configured(self) -> bool:
        """Check if OpenAI image generation is configured."""
        return bool(os.getenv("OPENAI_API_KEY") and os.getenv("OPENAI_IMAGE_MODEL")) 