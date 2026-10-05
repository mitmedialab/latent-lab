# AI client functions
from .ai_client import (
    get_chat_completion_response,
    get_embedding_response,
    get_chat_completion_response_async,
    get_embedding_response_async,
    is_embedding_enabled,
    get_embedding_model,
    get_chat_model,
    process_api_requests_from_file,
    create_bulk_processor,
    validate_request_file,
    jsonify_topics,
)

# Vision client functions
from .vision_client import (
    get_image_embedding_response,
    get_image_embedding_response_async,
    is_vision_embedding_enabled,
    get_vision_embedding_model,
)

# Image client functions
from .image_client import (
    get_image_response,
    is_image_generation_available,
)

# Define the public API
__all__ = [
    # AI client functions
    'get_chat_completion_response',
    'get_embedding_response',
    'get_chat_completion_response_async',
    'get_embedding_response_async',
    'is_embedding_enabled',
    'get_embedding_model',
    'get_chat_model',
    'process_api_requests_from_file',
    'create_bulk_processor',
    'validate_request_file',
    'jsonify_topics',
    # Vision client functions
    'get_image_embedding_response',
    'get_image_embedding_response_async',
    'is_vision_embedding_enabled',
    'get_vision_embedding_model',
    # Image client functions
    'get_image_response',
    'is_image_generation_available',
]
