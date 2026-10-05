import os
from typing import Optional

from .providers import BaseAIProvider, OpenAIProvider, AzureOpenAIProvider, OllamaProvider, AnthropicProvider, GeminiProvider, CohereProvider, HuggingFaceProvider
from ..utils.logging import get_logger

logger = get_logger()


class AIProviderFactory:
    """Factory class for creating AI providers based on configuration."""
    
    @staticmethod
    def create_provider() -> BaseAIProvider:
        """Create the appropriate AI provider based on environment configuration."""
        from .settings import detect_default_provider
        provider = detect_default_provider()
        
        if provider == "openai":
            logger.debug("Creating OpenAI provider")
            return OpenAIProvider()
        elif provider == "azure-openai":
            logger.debug("Creating Azure OpenAI provider")
            return AzureOpenAIProvider()
        elif provider == "ollama":
            logger.debug("Creating Ollama provider")
            return OllamaProvider()
        elif provider == "gemini":
            logger.debug("Creating Gemini provider")
            return GeminiProvider()
        elif provider == "cohere":
            logger.debug("Creating Cohere provider")
            return CohereProvider()
        elif provider == "huggingface":
            logger.debug("Creating HuggingFace provider")
            return HuggingFaceProvider()
        else:
            raise ValueError(f"Unsupported AI provider: {provider}. Supported: openai, azure-openai, ollama, gemini, cohere, huggingface")
    
    @staticmethod
    def get_provider_type() -> str:
        """Get the current provider type."""
        from .settings import detect_default_provider
        return detect_default_provider()
    
    @staticmethod
    def is_openai_provider() -> bool:
        """Check if current provider is OpenAI."""
        return AIProviderFactory.get_provider_type() == "openai"
    
    @staticmethod
    def is_azure_openai_provider() -> bool:
        """Check if current provider is Azure OpenAI."""
        return AIProviderFactory.get_provider_type() == "azure-openai"
    
    @staticmethod
    def is_ollama_provider() -> bool:
        """Check if current provider is Ollama."""
        return AIProviderFactory.get_provider_type() == "ollama"


def get_ai_client() -> BaseAIProvider:
    """
    Role-agnostic provider from the AI_PROVIDER env var (the global default).

    Uses AI_PROVIDER to pick the provider ("openai" | "azure-openai" |
    "ollama" | "anthropic" | "gemini" | "cohere" | "huggingface"); defaults
    to "openai" if unset.

    For chat vs embedding work prefer the role-specific clients
    `get_chat_client()` / `get_embedding_client()`, which honor the
    homescreen settings and the CHAT_PROVIDER / EMBEDDING_PROVIDER env
    overrides (so a deployment can run e.g. Anthropic chat + OpenAI
    embeddings). This function intentionally ignores those role overrides.

    Returns:
        BaseAIProvider: The configured AI provider instance
    """
    return AIProviderFactory.create_provider()


def create_ai_client(provider_type: str) -> BaseAIProvider:
    """
    Create an AI client with explicit provider type.
    
    Args:
        provider_type: The type of provider ("openai", "azure-openai", "ollama")
        
    Returns:
        BaseAIProvider: The configured AI provider instance
    """
    # Temporarily set the AI_PROVIDER env var to create the specific provider
    original_provider = os.getenv("AI_PROVIDER")
    os.environ["AI_PROVIDER"] = provider_type
    
    try:
        provider = AIProviderFactory.create_provider()
    finally:
        # Restore original provider setting
        if original_provider is not None:
            os.environ["AI_PROVIDER"] = original_provider
        else:
            os.environ.pop("AI_PROVIDER", None)
    
    return provider


def _create_provider_for(provider_name: str, api_key: str = None) -> BaseAIProvider:
    """Create a provider instance by name with an optional injected API key."""
    provider_name = provider_name.lower()
    if provider_name == "openai":
        return OpenAIProvider(api_key=api_key)
    elif provider_name == "azure-openai":
        return AzureOpenAIProvider(api_key=api_key)
    elif provider_name == "ollama":
        return OllamaProvider()
    elif provider_name == "anthropic":
        return AnthropicProvider(api_key=api_key)
    elif provider_name == "gemini":
        return GeminiProvider(api_key=api_key)
    elif provider_name == "cohere":
        return CohereProvider(api_key=api_key)
    elif provider_name == "huggingface":
        return HuggingFaceProvider(api_key=api_key)
    else:
        raise ValueError(f"Unsupported AI provider: {provider_name}")


def get_chat_client() -> BaseAIProvider:
    """Return a provider configured for chat based on system settings (DB > env)."""
    from .settings import get_chat_provider, get_api_key_for_provider

    provider_name = get_chat_provider()
    api_key = get_api_key_for_provider(provider_name)
    return _create_provider_for(provider_name, api_key)


def get_embedding_client() -> BaseAIProvider:
    """Return a provider configured for embeddings based on system settings (DB > env)."""
    from .settings import get_embedding_provider, get_api_key_for_provider

    provider_name = get_embedding_provider()
    api_key = get_api_key_for_provider(provider_name)
    return _create_provider_for(provider_name, api_key)


def create_embedding_client(provider_name: str) -> BaseAIProvider:
    """Embedding client for an EXPLICIT provider (a frozen v2 embedding
    space's), with its API key resolved exactly as ``get_embedding_client``
    resolves the deployment's: AI Settings (system_settings row) first,
    then the environment. Built by name — never through ``create_ai_client``,
    which mutates ``AI_PROVIDER`` in ``os.environ`` (a race for the app
    server's threadpool) and constructs providers without a key, so a key
    entered only in AI Settings worked for legacy datasets and failed v2
    ones with "<PROVIDER>_API_KEY must be set"."""
    from .settings import get_api_key_for_provider

    return _create_provider_for(provider_name, get_api_key_for_provider(provider_name))