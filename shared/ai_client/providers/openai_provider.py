import asyncio
import os
from typing import Dict, Any, List, Optional, Union
import aiohttp
import json

from openai import OpenAI

from .base import BaseAIProvider
from ...utils.logging import get_logger

logger = get_logger()

# Known context lengths for OpenAI models
OPENAI_MODEL_CONTEXT_LENGTHS = {
    # Embedding models
    "text-embedding-ada-002": 8191,
    "text-embedding-3-small": 8191,
    "text-embedding-3-large": 8191,
    # Chat models
    "gpt-4o": 128000,
    "gpt-4o-mini": 128000,
    "gpt-4-turbo": 128000,
    "gpt-4": 8192,
    "gpt-3.5-turbo": 16385,
    "o1": 200000,
    "o1-mini": 128000,
    "o3-mini": 200000,
}


class OpenAIProvider(BaseAIProvider):
    """OpenAI provider implementation."""

    def __init__(self, api_key: str = None):
        super().__init__()
        self._api_key = api_key

    def _get_base_url(self) -> str:
        """Resolve the API base URL.

        ``OPENAI_BASE_URL`` points this provider at any OpenAI-compatible
        server (vLLM, llama.cpp, LiteLLM, an internal gateway). Include the
        version suffix the server expects (e.g. ``.../v1``).
        """
        return os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")

    def get_model_context_length(self, model: str) -> Optional[int]:
        """Get context length for an OpenAI model from known values."""
        # Exact match first
        if model in OPENAI_MODEL_CONTEXT_LENGTHS:
            return OPENAI_MODEL_CONTEXT_LENGTHS[model]
        # Prefix match (e.g. "gpt-4o-2024-08-06" -> "gpt-4o")
        for known_model, ctx in OPENAI_MODEL_CONTEXT_LENGTHS.items():
            if model.startswith(known_model):
                return ctx
        logger.debug(f"Unknown context length for OpenAI model: {model}")
        return None
        
    @property
    def provider_name(self) -> str:
        return "openai"
    
    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        """Get OpenAI-specific bulk processing configuration.
        
        Args:
            request_type: Type of request ("chat", "embedding", "default")
        """
        # Based on OpenAI's documented limits for paid accounts
        # These are realistic production limits, not conservative defaults
        if request_type == "embedding":
            # Embeddings can handle higher throughput
            max_requests_per_minute = 10_000
            max_tokens_per_minute = 10_000_000
        elif request_type == "chat":
            # Chat completions with standard limits
            max_requests_per_minute = 10_000
            max_tokens_per_minute = 150_000_000
        else:
            # Default to standard limits
            max_requests_per_minute = 10_000
            max_tokens_per_minute = 10_000_000
        
        return {
            "max_requests_per_minute": max_requests_per_minute,
            "max_tokens_per_minute": max_tokens_per_minute,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }
    
    def get_client(self):
        """Get or create OpenAI client."""
        if self._client is None:
            self._client = self._create_client()
        return self._client
    
    def get_api_key(self) -> str:
        """Get OpenAI API key."""
        if self._api_key is None:
            self._api_key = os.getenv("OPENAI_API_KEY")
            if not self._api_key:
                raise ValueError("OPENAI_API_KEY must be set when using OpenAI")
        return self._api_key
    
    def get_request_headers(self) -> Dict[str, str]:
        """Get request headers for OpenAI API."""
        return {
            "Authorization": f"Bearer {self.get_api_key()}",
            "Content-Type": "application/json"
        }
    
    def is_embedding_enabled(self) -> bool:
        """Check if embedding is enabled for OpenAI."""
        return bool(os.getenv("EMBEDDING_MODEL"))
    
    def get_embedding_model(self) -> str:
        """Get the configured embedding model.
        
        Returns:
            str: The embedding model name
            
        Raises:
            ValueError: If embedding model is not configured
        """
        model = os.getenv("EMBEDDING_MODEL")
        if not model:
            raise ValueError("EMBEDDING_MODEL must be set when using OpenAI embeddings")
        return model
    
    def _create_client(self):
        """Create OpenAI client from environment variables."""
        api_key = self.get_api_key()
        base_url = self._get_base_url()

        logger.debug(f"Creating OpenAI client with base URL: {base_url}")
        return OpenAI(
            api_key=api_key,
            base_url=base_url,
        )
    
    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        """Get chat completion response."""
        client = self.get_client()
        try:
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                **kwargs,
            )
            return response.choices[0].message.content
        except Exception as e:
            logger.error(f"Error in OpenAI chat completion: {str(e)}")
            raise
    
    async def chat_completion_async(self, model: str, messages: List[Dict[str, str]], session: aiohttp.ClientSession = None, **kwargs) -> str:
        """Get chat completion response asynchronously using native aiohttp."""
        request_data = {
            "model": model,
            "messages": messages,
            **kwargs
        }
        
        url = f"{self._get_base_url()}/chat/completions"
        headers = self.get_request_headers()
        
        if session:
            # Use provided session (preferred for bulk operations)
            async with session.post(url=url, headers=headers, json=request_data) as response:
                response_data = await response.json()
                
                if "error" in response_data:
                    error_msg = response_data["error"].get("message", "Unknown error")
                    raise Exception(f"OpenAI API Error: {error_msg}")
                
                return response_data["choices"][0]["message"]["content"]
        else:
            # Create new session for single requests
            async with aiohttp.ClientSession() as session:
                async with session.post(url=url, headers=headers, json=request_data) as response:
                    response_data = await response.json()
                    
                    if "error" in response_data:
                        error_msg = response_data["error"].get("message", "Unknown error")
                        raise Exception(f"OpenAI API Error: {error_msg}")
                    
                    return response_data["choices"][0]["message"]["content"]
    
    def embedding(self, input: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
        """Get embedding response."""
        kwargs.pop("task_type", None)  # Gemini-specific param, ignore here
        client = self.get_client()
        response = client.embeddings.create(input=input, model=model, **kwargs)
        
        if isinstance(input, str):
            return response.data[0].embedding
        else:
            return [item.embedding for item in response.data]
    
    async def embedding_async(self, input: Union[str, List[str]], model: str, session: aiohttp.ClientSession = None, **kwargs) -> Union[List[float], List[List[float]]]:
        """Get embedding response asynchronously using native aiohttp."""
        kwargs.pop("task_type", None)  # Gemini-specific param, ignore here
        request_data = {
            "input": input,
            "model": model,
            **kwargs
        }
        
        url = f"{self._get_base_url()}/embeddings"
        headers = self.get_request_headers()
        
        if session:
            # Use provided session (preferred for bulk operations)
            async with session.post(url=url, headers=headers, json=request_data) as response:
                response_data = await response.json()
                
                if "error" in response_data:
                    error_msg = response_data["error"].get("message", "Unknown error")
                    raise Exception(f"OpenAI API Error: {error_msg}")
                
                if isinstance(input, str):
                    return response_data["data"][0]["embedding"]
                else:
                    return [item["embedding"] for item in response_data["data"]]
        else:
            # Create new session for single requests
            async with aiohttp.ClientSession() as session:
                async with session.post(url=url, headers=headers, json=request_data) as response:
                    response_data = await response.json()
                    
                    if "error" in response_data:
                        error_msg = response_data["error"].get("message", "Unknown error")
                        raise Exception(f"OpenAI API Error: {error_msg}")
                    
                    if isinstance(input, str):
                        return response_data["data"][0]["embedding"]
                    else:
                        return [item["embedding"] for item in response_data["data"]]
    
 