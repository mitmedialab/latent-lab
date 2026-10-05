import os
from typing import Dict, Any

from openai import AzureOpenAI

from .base import BaseImageProvider
from ...utils.logging import get_logger

logger = get_logger()


class AzureOpenAIImageProvider(BaseImageProvider):
    """Azure OpenAI image generation provider implementation."""
    
    def __init__(self):
        super().__init__()
        
    @property
    def provider_name(self) -> str:
        return "azure-openai"
    
    def get_client(self) -> AzureOpenAI:
        """Get Azure OpenAI client."""
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        azure_endpoint = os.getenv("AZURE_OPENAI_BASE_URL")
        api_version = os.getenv("AZURE_OPENAI_API_VERSION", "2024-02-01")
        
        if not api_key:
            raise ValueError("AZURE_OPENAI_API_KEY environment variable is required")
        if not azure_endpoint:
            raise ValueError("AZURE_OPENAI_BASE_URL environment variable is required")
        
        return AzureOpenAI(
            api_key=api_key,
            api_version=api_version,
            azure_endpoint=azure_endpoint,
        )
    
    def image_generation(self, **kwargs) -> str:
        """Generate image using Azure OpenAI DALL-E."""
        client = self.get_client()
        
        # Use environment variable for model if not specified in kwargs
        if 'model' not in kwargs:
            default_model = os.getenv("AZURE_OPENAI_IMAGE_MODEL", "dall-e-3")
            kwargs['model'] = default_model
            logger.debug(f"Using Azure OpenAI image model: {kwargs['model']}")
        
        response = client.images.generate(**kwargs)
        return response.data[0].url
    
    def is_configured(self) -> bool:
        """Check if Azure OpenAI image generation is configured."""
        return bool(
            os.getenv("AZURE_OPENAI_API_KEY") and 
            os.getenv("AZURE_OPENAI_BASE_URL") and
            os.getenv("AZURE_OPENAI_IMAGE_MODEL")
        ) 