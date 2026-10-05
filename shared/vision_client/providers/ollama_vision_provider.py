import aiohttp
import asyncio
import json
import os
import requests
from typing import Dict, Any, List, Union
from ...utils.logging import get_logger

from .base import BaseVisionProvider

logger = get_logger()


class OllamaVisionProvider(BaseVisionProvider):
    """Ollama vision provider for image embeddings and analysis."""
    
    def __init__(self, request_timeout: int = 300):
        super().__init__()
        self.request_timeout = request_timeout
        self._session = None
        
    @property
    def provider_name(self) -> str:
        return "ollama"
    
    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create aiohttp session."""
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session
    
    async def close(self):
        """Close the aiohttp session."""
        if self._session and not self._session.closed:
            await self._session.close()
    
    def __del__(self):
        """Cleanup when object is destroyed."""
        if hasattr(self, '_session') and self._session and not self._session.closed:
            # Create a new event loop if one doesn't exist
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    # If loop is running, schedule the close for later
                    loop.create_task(self.close())
                else:
                    # If loop is not running, run the close operation
                    loop.run_until_complete(self.close())
            except RuntimeError:
                # If we can't get a loop, create a new one
                asyncio.run(self.close())
    
    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        """Get Ollama vision-specific bulk processing configuration.
        
        Args:
            request_type: Type of request ("embedding", "default")
        """
        # Get base rate limit from environment
        base_requests_per_minute = int(os.getenv("OLLAMA_MAX_REQUESTS_PER_MINUTE", "10"))
        
        if request_type == "embedding":
            # Vision embeddings are similar to text embeddings - just forward pass
            max_requests_per_minute = base_requests_per_minute * 2  # Vision is a bit slower than text
            max_tokens_per_minute = max_requests_per_minute * 150  # Vision uses fewer tokens
        else:
            # Default to embedding settings (conservative)
            max_requests_per_minute = base_requests_per_minute
            max_tokens_per_minute = max_requests_per_minute * 150
        
        return {
            "max_requests_per_minute": max_requests_per_minute,
            "max_tokens_per_minute": max_tokens_per_minute,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }
    
    def get_client(self):
        """Ollama doesn't use a client, we make direct HTTP requests."""
        return None
    
    def _get_base_url(self) -> str:
        """Get the base URL from environment variables."""
        return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    
    def _get_embedding_url(self) -> str:
        """Get the embedding URL."""
        base_url = self._get_base_url()
        return f"{base_url}/api/embeddings"
    
    def image_embedding(self, image_input: Union[str, bytes], model: str, **kwargs) -> List[float]:
        """Get image embedding using Ollama's vision models."""
        endpoint = self._get_embedding_url()
        logger.debug(f"Using Ollama vision embedding endpoint: {endpoint}")
        
        headers = {"Content-Type": "application/json"}
        data = {
            "model": model,
            "images": [image_input],  # Ollama expects images as a list
            **kwargs,
        }

        response = requests.post(endpoint, json=data, headers=headers, timeout=self.request_timeout)

        if response.status_code == 200:
            response_data = response.json()
            return response_data["embedding"]
        else:
            raise Exception(
                f"Failed to get vision embedding response from {endpoint}: {response.status_code}, {response.text}"
            )
    
    async def image_embedding_async(self, image_input: Union[str, bytes], model: str, **kwargs) -> List[float]:
        """Get image embedding using Ollama's vision models asynchronously."""
        session = await self._get_session()
        endpoint = self._get_embedding_url()
        logger.debug(f"Using Ollama vision embedding endpoint (async): {endpoint}")
        
        headers = {"Content-Type": "application/json"}
        data = {
            "model": model,
            "images": [image_input],  # Ollama expects images as a list
            **kwargs,
        }

        async with session.post(endpoint, json=data, headers=headers) as response:
            if response.status == 200:
                response_data = await response.json()
                return response_data["embedding"]
            else:
                response_text = await response.text()
                raise Exception(
                    f"Failed to get vision embedding response from {endpoint}: {response.status}, {response_text}"
                )
    
    def supports_image_embedding(self) -> bool:
        """Ollama supports image embeddings through vision models like nomic-embed-vision."""
        return True 