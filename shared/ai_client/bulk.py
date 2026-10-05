import logging
import json

from .models import BulkProcessingConfig
from .processor import BulkProcessor

logger = logging.getLogger(__name__)


def _get_provider_for_request_type(request_type: str):
    """Return the correct AI provider based on request type, using DB settings."""
    if request_type == "vision":
        from ..vision_client import get_vision_client
        return get_vision_client()
    elif request_type == "embedding":
        from .factory import get_embedding_client
        return get_embedding_client()
    elif request_type == "chat":
        from .factory import get_chat_client
        return get_chat_client()
    else:
        # Fallback: use embedding client for "default" since most bulk
        # processing is embeddings; chat_client would also work.
        from .factory import get_embedding_client
        return get_embedding_client()


def _detect_request_type(requests_filepath: str) -> str:
    """Detect if requests are for embeddings, vision, or chat by checking the first request."""
    try:
        with open(requests_filepath, 'r') as file:
            first_line = file.readline().strip()
            if first_line:
                request_json = json.loads(first_line)
                # Check for embedding type first
                embedding_type = request_json.get("embedding_type")
                if embedding_type == "image":
                    return "vision"
                elif embedding_type == "text" or ("input" in request_json and "messages" not in request_json):
                    return "embedding"
                elif "messages" in request_json or "prompt" in request_json:
                    return "chat"
        return "default"
    except Exception:
        return "default"

async def process_api_requests_from_file(
    requests_filepath: str,
    save_filepath: str,
):
    """
    Process API requests from a JSONL file using bulk processing.

    Configuration is automatically retrieved from the current AI provider or vision provider.
    This is the main entry point for bulk processing and is used by:
    - Chat/topic extraction requests
    - Text embedding requests
    - Vision/image embedding requests
    """

    # Detect request type to get appropriate configuration
    request_type = _detect_request_type(requests_filepath)
    logger.info(f"Detected request type: {request_type}")

    # Get provider using DB-aware settings resolution
    provider = _get_provider_for_request_type(request_type)

    # Get provider-specific configuration
    if request_type == "vision":
        provider_config = provider.get_bulk_processing_config("embedding")  # Vision embeddings
        logger.info(f"Using {provider.provider_name} vision config: {provider_config['max_requests_per_minute']} req/min, {provider_config['max_tokens_per_minute']} tokens/min")
    else:
        provider_config = provider.get_bulk_processing_config(request_type)
        logger.info(f"Using {provider.provider_name} config: {provider_config['max_requests_per_minute']} req/min, {provider_config['max_tokens_per_minute']} tokens/min")
    
    # Create configuration from provider settings
    config = BulkProcessingConfig(
        max_requests_per_minute=provider_config["max_requests_per_minute"],
        max_tokens_per_minute=provider_config["max_tokens_per_minute"],
        token_encoding_name=provider_config["token_encoding_name"],
        max_attempts=provider_config["max_attempts"],
        max_concurrent_requests=provider_config.get("max_concurrent_requests", 0),
        logging_level=logging.INFO,
    )
    
    # Create and run bulk processor, passing the resolved provider
    processor = BulkProcessor(config)
    status_tracker = await processor.process_requests_from_file(
        requests_filepath=requests_filepath,
        save_filepath=save_filepath,
        provider=provider,
    )
    
    return status_tracker


def create_bulk_processor(request_type: str = "default", **override_config) -> BulkProcessor:
    """Create a configured BulkProcessor instance with provider defaults."""
    # Get provider using DB-aware settings resolution
    provider = _get_provider_for_request_type(request_type)
    provider_config = provider.get_bulk_processing_config(request_type)
    
    # Allow overriding specific config values
    final_config = {**provider_config, **override_config}
    
    config = BulkProcessingConfig(
        max_requests_per_minute=final_config["max_requests_per_minute"],
        max_tokens_per_minute=final_config["max_tokens_per_minute"],
        token_encoding_name=final_config.get("token_encoding_name", "cl100k_base"),
        max_attempts=final_config.get("max_attempts", 3),
        max_concurrent_requests=final_config.get("max_concurrent_requests", 0),
        logging_level=final_config.get("logging_level", logging.INFO),
    )
    return BulkProcessor(config)