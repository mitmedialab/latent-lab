from abc import ABC, abstractmethod
from typing import Dict, Any, Optional


class BaseImageProvider(ABC):
    """Base class for image generation providers."""
    
    def __init__(self):
        """Initialize the provider."""
        pass
    
    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return the provider name."""
        pass
    
    @abstractmethod
    def image_generation(self, **kwargs) -> str:
        """
        Generate image and return the image URL.
        
        Args:
            **kwargs: Provider-specific parameters (prompt, model, size, etc.)
            
        Returns:
            str: The URL of the generated image
        """
        pass
    
    @abstractmethod
    def is_configured(self) -> bool:
        """
        Check if the provider is properly configured.
        
        Returns:
            bool: True if the provider has all required configuration
        """
        pass
    
    def supports_image_generation(self) -> bool:
        """
        Check if provider supports image generation.
        
        Returns:
            bool: True if provider supports image generation
        """
        return True 