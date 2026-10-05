from typing import Dict, List, Optional, Union, Any
import aiohttp
import re
import json

from .factory import get_ai_client, get_chat_client, get_embedding_client
from ..utils.logging import get_logger

logger = get_logger()


def jsonify_topics(topics_string):
    """Convert topics string to JSON format (utility function)."""
    # Convert to lowercase and remove special characters
    topics_list = [
        re.sub(r"[^a-zA-Z0-9\s]", "", topic.strip().lower())
        for topic in topics_string.split(",")
    ]
    return json.dumps({"topics": topics_list})


def get_chat_completion_response(model: str, messages: List[Dict[str, str]] = None, **kwargs) -> str:
    """
    Get chat completion response using the configured AI provider.

    Args:
        model: The model to use
        messages: List of messages for chat completion
        **kwargs: Additional parameters

    Returns:
        str: The completion response
    """
    provider = get_chat_client()
    
    # Handle legacy prompt parameter
    if messages is None and "prompt" in kwargs:
        messages = [{"role": "user", "content": kwargs.pop("prompt")}]
    elif messages is None:
        raise ValueError("Either 'messages' or 'prompt' must be provided")
    
    return provider.chat_completion(model=model, messages=messages, **kwargs)


async def get_chat_completion_response_async(model: str, messages: List[Dict[str, str]] = None, **kwargs) -> str:
    """
    Get chat completion response asynchronously using the configured AI provider.

    Args:
        model: The model to use
        messages: List of messages for chat completion
        **kwargs: Additional parameters

    Returns:
        str: The completion response
    """
    provider = get_chat_client()
    
    # Handle legacy prompt parameter
    if messages is None and "prompt" in kwargs:
        messages = [{"role": "user", "content": kwargs.pop("prompt")}]
    elif messages is None:
        raise ValueError("Either 'messages' or 'prompt' must be provided")
    
    return await provider.chat_completion_async(model=model, messages=messages, **kwargs)


def get_embedding_response(input: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
    """
    Get embedding response using the configured AI provider.

    Args:
        input: Text or list of texts to embed
        model: The embedding model to use
        **kwargs: Additional parameters

    Returns:
        Union[List[float], List[List[float]]]: The embedding(s)
    """
    provider = get_embedding_client()
    return provider.embedding(input=input, model=model, **kwargs)


async def get_embedding_response_async(input: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
    """
    Get embedding response asynchronously using the configured AI provider.

    Args:
        input: Text or list of texts to embed
        model: The embedding model to use
        **kwargs: Additional parameters

    Returns:
        Union[List[float], List[List[float]]]: The embedding(s)
    """
    provider = get_embedding_client()
    return await provider.embedding_async(input=input, model=model, **kwargs)


def is_embedding_enabled() -> bool:
    """Check if embedding is enabled for the current AI provider.

    Returns:
        bool: True if embedding is enabled, False otherwise
    """
    provider = get_embedding_client()
    return provider.is_embedding_enabled()


def get_embedding_model() -> str:
    """Get the configured embedding model.

    Checks system settings first, then falls back to the provider's default.

    Returns:
        str: The embedding model name
    """
    from .settings import get_embedding_model_name
    name = get_embedding_model_name()
    if name:
        return name
    provider = get_embedding_client()
    return provider.get_embedding_model()


def get_chat_model() -> str:
    """Get the configured chat model.

    Checks system settings first, then falls back to CHAT_MODEL env var.

    Returns:
        str: The chat model name
    """
    from .settings import get_chat_model as _get_chat_model
    return _get_chat_model()
