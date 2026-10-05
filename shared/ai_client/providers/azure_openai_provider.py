import asyncio
import os
from typing import Dict, Any, List, Optional, Union
from openai import AzureOpenAI
import httpx
import aiohttp

from .base import BaseAIProvider
from .openai_provider import OPENAI_MODEL_CONTEXT_LENGTHS
from ...utils.logging import get_logger

logger = get_logger()


class AzureOpenAIProvider(BaseAIProvider):
    """Azure OpenAI provider implementation."""

    def __init__(self, api_key: str = None):
        super().__init__()
        self._api_key = api_key
        self._azure_endpoint = None
        self._api_version = None

    def get_model_context_length(self, model: str) -> Optional[int]:
        """Get context length for an Azure OpenAI model (same underlying models as OpenAI)."""
        if model in OPENAI_MODEL_CONTEXT_LENGTHS:
            return OPENAI_MODEL_CONTEXT_LENGTHS[model]
        for known_model, ctx in OPENAI_MODEL_CONTEXT_LENGTHS.items():
            if model.startswith(known_model):
                return ctx
        return None
        
    @property
    def provider_name(self) -> str:
        return "azure-openai"
    
    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        """Get Azure OpenAI-specific bulk processing configuration.
        
        Args:
            request_type: Type of request ("chat", "embedding", "default")
        """
        # Azure OpenAI has similar limits to OpenAI
        # These are realistic production limits, not conservative defaults
        if request_type == "embedding":
            # Embeddings can handle higher throughput
            max_requests_per_minute = 3500
            max_tokens_per_minute = 350000
        elif request_type == "chat":
            # Chat completions with standard limits
            max_requests_per_minute = 3500
            max_tokens_per_minute = 350000
        else:
            # Default to standard limits
            max_requests_per_minute = 3500
            max_tokens_per_minute = 350000
        
        return {
            "max_requests_per_minute": max_requests_per_minute,
            "max_tokens_per_minute": max_tokens_per_minute,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }
    
    def get_client(self):
        """Get or create Azure OpenAI client."""
        if self._client is None:
            self._client = self._create_client()
        return self._client
        
    def get_api_key(self) -> str:
        """Get Azure OpenAI API key (constructor-injected, then env var fallback)."""
        if not self._api_key:
            self._api_key = os.getenv("AZURE_OPENAI_API_KEY")
            if not self._api_key:
                raise ValueError("AZURE_OPENAI_API_KEY must be set when using Azure OpenAI")
        return self._api_key
        
    def get_azure_endpoint(self) -> str:
        """Get Azure OpenAI endpoint."""
        if self._azure_endpoint is None:
            self._azure_endpoint = os.getenv("AZURE_OPENAI_BASE_URL")
            if not self._azure_endpoint:
                raise ValueError("AZURE_OPENAI_BASE_URL must be set when using Azure OpenAI")
        return self._azure_endpoint
        
    def get_api_version(self) -> str:
        """Get Azure OpenAI API version."""
        if self._api_version is None:
            self._api_version = os.getenv("AZURE_OPENAI_API_VERSION")
            if not self._api_version:
                raise ValueError("AZURE_OPENAI_API_VERSION must be set when using Azure OpenAI")
        return self._api_version
        
    def get_request_headers(self) -> Dict[str, str]:
        """Get request headers for Azure OpenAI API."""
        return {
            "api-key": self.get_api_key(),
            "Content-Type": "application/json"
        }
    
    def is_embedding_enabled(self) -> bool:
        """Check if embedding is enabled for Azure OpenAI."""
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
            raise ValueError("EMBEDDING_MODEL must be set when using Azure OpenAI embeddings")
        return model
    
    def _create_client(self):
        """Create Azure OpenAI client from environment variables."""
        api_key = self.get_api_key()
        azure_endpoint = self.get_azure_endpoint()
        api_version = self.get_api_version()
        
        logger.debug(f"Creating Azure OpenAI client with endpoint: {azure_endpoint}, version: {api_version}")
        
        http_client = httpx.Client(
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10)
        )
        
        return AzureOpenAI(
            api_key=api_key,
            azure_endpoint=azure_endpoint,                        
            api_version=api_version,
            http_client=http_client,
        )
    
    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        """Get chat completion response."""
        client = self.get_client()
        try:
            # For Azure OpenAI, the model param should be the deployment name
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                **kwargs,
            )
            return response.choices[0].message.content
        except Exception as e:
            logger.error(f"Error in Azure OpenAI chat completion: {str(e)}")
            raise
    
    async def chat_completion_async(self, model: str, messages: List[Dict[str, str]], session: aiohttp.ClientSession = None, **kwargs) -> str:
        """Get chat completion response asynchronously using native aiohttp."""
        request_data = {
            "model": model,
            "messages": messages,
            **kwargs
        }
        
        azure_endpoint = self.get_azure_endpoint()
        api_version = self.get_api_version()
        url = f"{azure_endpoint}/openai/deployments/{model}/chat/completions?api-version={api_version}"
        headers = self.get_request_headers()
        
        if session:
            # Use provided session (preferred for bulk operations)
            async with session.post(url=url, headers=headers, json=request_data) as response:
                response_data = await response.json()
                
                if "error" in response_data:
                    error_msg = response_data["error"].get("message", "Unknown error")
                    raise Exception(f"Azure OpenAI API Error: {error_msg}")
                
                return response_data["choices"][0]["message"]["content"]
        else:
            # Create new session for single requests
            async with aiohttp.ClientSession() as session:
                async with session.post(url=url, headers=headers, json=request_data) as response:
                    response_data = await response.json()
                    
                    if "error" in response_data:
                        error_msg = response_data["error"].get("message", "Unknown error")
                        raise Exception(f"Azure OpenAI API Error: {error_msg}")
                    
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
        
        azure_endpoint = self.get_azure_endpoint()
        api_version = self.get_api_version()
        url = f"{azure_endpoint}/openai/deployments/{model}/embeddings?api-version={api_version}"
        headers = self.get_request_headers()
        
        if session:
            # Use provided session (preferred for bulk operations)
            async with session.post(url=url, headers=headers, json=request_data) as response:
                response_data = await response.json()
                
                if "error" in response_data:
                    error_msg = response_data["error"].get("message", "Unknown error")
                    raise Exception(f"Azure OpenAI API Error: {error_msg}")
                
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
                        raise Exception(f"Azure OpenAI API Error: {error_msg}")
                    
                    if isinstance(input, str):
                        return response_data["data"][0]["embedding"]
                    else:
                        return [item["embedding"] for item in response_data["data"]]
    
 