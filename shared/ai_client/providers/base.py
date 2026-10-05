from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional, Union
import aiohttp

from ..tools import ToolSpec, ToolResult, ToolCallResponse


class BaseAIProvider(ABC):
    """Abstract base class for AI providers."""

    def __init__(self):
        self._client = None

    def get_model_context_length(self, model: str) -> Optional[int]:
        """Get the context window size for a given model.

        Subclasses can override this to provide model-specific values.
        Returns None if unknown.
        """
        return None

    def get_tokenizer_model(self, model: str) -> Optional[str]:
        """Get the HuggingFace tokenizer model ID for a given model.

        Returns None if the provider uses tiktoken or no mapping is available.
        Subclasses (e.g. Ollama) can override to provide model-specific mappings.
        """
        return None
    
    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Return the name of the provider."""
        pass
    
    @abstractmethod
    def get_client(self):
        """Get or create the underlying client instance."""
        pass
    
    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        """Get bulk processing configuration for this provider.
        
        Args:
            request_type: Type of request ("chat", "embedding", "default")
        """
        return {
            "max_requests_per_minute": 60,
            "max_tokens_per_minute": 90000,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }
    
    def supports_multimodal_embedding(self) -> bool:
        """Whether this provider can embed images/audio natively (not just text).

        Only providers like Gemini Embedding 2 return True here.
        """
        return False

    def check_health(self, timeout: float = 5.0) -> bool:
        """Check if the AI provider is reachable.

        Returns True if the provider responds, False otherwise.
        Subclasses can override for provider-specific health checks.
        Default returns True (assume reachable for cloud providers).
        """
        return True

    @abstractmethod
    def is_embedding_enabled(self) -> bool:
        """Check if embedding is enabled for this provider."""
        pass
    
    @abstractmethod
    def get_embedding_model(self) -> str:
        """Get the configured embedding model.
        
        Returns:
            str: The embedding model name
            
        Raises:
            ValueError: If embedding is not enabled or model not configured
        """
        pass
    
    @abstractmethod
    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        """Get chat completion response."""
        pass
    
    @abstractmethod
    async def chat_completion_async(self, model: str, messages: List[Dict[str, str]], session: aiohttp.ClientSession = None, **kwargs) -> str:
        """Get chat completion response asynchronously."""
        pass

    def supports_tool_use(self) -> bool:
        """Whether this provider implements `chat_with_tools`.

        Default False; providers that implement agentic tool use
        (Anthropic in M1 — see ADR-061) override to return True.
        """
        return False

    def chat_with_tools(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: List["ToolSpec"],
        system: Optional[str] = None,
        **kwargs,
    ) -> "ToolCallResponse":
        """One agentic tool-use turn: send messages + tools, return a
        normalized `ToolCallResponse`.

        The provider-agnostic agent loop (docs/spec-agentic-qa.md) calls
        this repeatedly, appending `response.raw_assistant_message` and the
        tool-result message from `tool_result_message()` until
        `stop_reason != "tool_use"`. Additive to `chat_completion` (which
        is unchanged); not all providers implement it.
        """
        raise NotImplementedError(
            f"{self.provider_name} does not implement chat_with_tools"
        )

    def tool_result_message(self, results: List["ToolResult"]) -> Dict[str, Any]:
        """Build the provider-native message that carries tool results back
        to the model. Lets the agent loop stay provider-agnostic — it never
        constructs provider-specific tool-result shapes itself.
        """
        raise NotImplementedError(
            f"{self.provider_name} does not implement tool_result_message"
        )
    
    @abstractmethod
    def embedding(self, input: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
        """Get embedding response."""
        pass
    
    @abstractmethod
    async def embedding_async(self, input: Union[str, List[str]], model: str, session: aiohttp.ClientSession = None, **kwargs) -> Union[List[float], List[List[float]]]:
        """Get embedding response asynchronously."""
        pass
    


