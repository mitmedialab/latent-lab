from .factory import get_ai_client, create_ai_client, create_embedding_client, AIProviderFactory, get_chat_client, get_embedding_client
from .providers.base import BaseAIProvider
from .models import BulkProcessingConfig, StatusTracker
from .processor import BulkProcessor
from .bulk import process_api_requests_from_file, create_bulk_processor
from .utils import validate_request_file
from .model_catalog import (
    CHAT_MODEL_CATALOG,
    ChatModelEntry,
    catalog_as_dicts,
    find_entry_for_model_name,
    get_catalog,
    get_entry,
    ollama_models_to_preload,
)
from . import vlm_catalog as _vlm_catalog
VLM_CATALOG = _vlm_catalog.VLM_CATALOG
VLMEntry = _vlm_catalog.VLMEntry
vlm_catalog_as_dicts = _vlm_catalog.catalog_as_dicts
vlm_ollama_tags = _vlm_catalog.ollama_tags

# Main client functions
from .client import (
    get_chat_completion_response,
    get_embedding_response,
    get_chat_completion_response_async,
    get_embedding_response_async,
    is_embedding_enabled,
    get_embedding_model,
    get_chat_model,
    jsonify_topics,
)

# Define the public API
__all__ = [
    # Factory functions
    'get_ai_client',
    'create_ai_client',
    'get_chat_client',
    'get_embedding_client',
    'AIProviderFactory',
    # Main client functions
    'get_chat_completion_response',
    'get_embedding_response',
    'get_chat_completion_response_async',
    'get_embedding_response_async',
    'is_embedding_enabled',
    'get_embedding_model',
    'get_chat_model',
    'jsonify_topics',
    # Base classes
    'BaseAIProvider',
    # Bulk processing functions and classes
    'process_api_requests_from_file',
    'BulkProcessor',
    'BulkProcessingConfig',
    'StatusTracker',
    'create_bulk_processor',
    'validate_request_file',
    # Chat model catalog
    'CHAT_MODEL_CATALOG',
    'ChatModelEntry',
    'catalog_as_dicts',
    'find_entry_for_model_name',
    'get_catalog',
    'get_entry',
    'ollama_models_to_preload',
    # VLM catalog
    'VLM_CATALOG',
    'VLMEntry',
    'vlm_catalog_as_dicts',
    'vlm_ollama_tags',
]
