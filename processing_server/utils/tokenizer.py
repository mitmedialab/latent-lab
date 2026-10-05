"""
Tokenizer factory for embedding text chunking.

Provides the correct tokenizer for the configured AI provider and model:
- OpenAI/Azure: tiktoken cl100k_base (always correct)
- Ollama: tries HuggingFace tokenizer for the model, falls back to tiktoken

The tokenizer is loaded once at init and cached for the lifetime of the process.
"""

import os
from typing import List, Optional

import tiktoken

from shared.utils.logging import get_logger

logger = get_logger()

# Built-in mapping of Ollama model families to HuggingFace tokenizer model IDs.
# Used when auto-detecting fails and no explicit env var is set.
OLLAMA_TO_HF_TOKENIZER = {
    "nomic-embed-text": "nomic-ai/nomic-embed-text-v1.5",
    "llama": "meta-llama/Meta-Llama-3-8B",
    "llama2": "meta-llama/Llama-2-7b-hf",
    "llama3": "meta-llama/Meta-Llama-3-8B",
    "mistral": "mistralai/Mistral-7B-v0.1",
    "mixtral": "mistralai/Mistral-7B-v0.1",
    "qwen": "Qwen/Qwen2-7B",
    "qwen2": "Qwen/Qwen2-7B",
    "gemma": "google/gemma-2b",
    "gemma2": "google/gemma-2b",
    "phi": "microsoft/phi-2",
    "phi3": "microsoft/phi-2",
}


class TokenizerWrapper:
    """Unified tokenizer interface wrapping either tiktoken or HuggingFace tokenizer."""

    def __init__(self):
        self._tiktoken_encoder = None
        self._hf_tokenizer = None
        self._is_hf = False
        self._name = "uninitialized"

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_exact(self) -> bool:
        """True if this tokenizer matches the model's actual tokenizer (not a fallback)."""
        return self._is_hf or self._name == "tiktoken-openai"

    def encode(self, text: str) -> List[int]:
        if self._is_hf:
            return self._hf_tokenizer.encode(text, add_special_tokens=False)
        return self._tiktoken_encoder.encode(text)

    def decode(self, tokens: List[int]) -> str:
        if self._is_hf:
            return self._hf_tokenizer.decode(tokens, skip_special_tokens=True)
        return self._tiktoken_encoder.decode(tokens)


def _load_hf_tokenizer(model_id: str) -> Optional[object]:
    """Try to load a HuggingFace tokenizer. Returns None on failure."""
    try:
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
        logger.info(f"Loaded HuggingFace tokenizer: {model_id}")
        return tokenizer
    except Exception as e:
        logger.warning(f"Failed to load HuggingFace tokenizer '{model_id}': {e}")
        return None


def _guess_hf_model_from_ollama(ollama_model_name: str) -> Optional[str]:
    """Map an Ollama model name to a HuggingFace tokenizer model ID.

    Tries exact match first, then prefix match against known families.
    """
    # Normalize: strip tag (e.g. "nomic-embed-text:latest" -> "nomic-embed-text")
    base_name = ollama_model_name.split(":")[0].lower()

    # Exact match
    if base_name in OLLAMA_TO_HF_TOKENIZER:
        return OLLAMA_TO_HF_TOKENIZER[base_name]

    # Prefix match (e.g. "llama3.1" starts with "llama3")
    for prefix, hf_id in sorted(OLLAMA_TO_HF_TOKENIZER.items(), key=lambda x: -len(x[0])):
        if base_name.startswith(prefix):
            return hf_id

    return None


def _try_ollama_api_show(model_name: str) -> Optional[str]:
    """Query Ollama /api/show and try to extract a HuggingFace model name."""
    try:
        import requests
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        response = requests.post(
            f"{base_url}/api/show",
            json={"name": model_name},
            timeout=10,
        )
        if response.status_code != 200:
            return None

        data = response.json()
        model_info = data.get("model_info", {})

        # Try to find the general.name or general.architecture
        general_name = model_info.get("general.name", "")
        general_arch = model_info.get("general.architecture", "")

        # Try matching architecture to our dict
        if general_arch:
            hf_id = _guess_hf_model_from_ollama(general_arch)
            if hf_id:
                logger.info(f"Mapped Ollama architecture '{general_arch}' -> HF tokenizer '{hf_id}'")
                return hf_id

        # Try matching general.name
        if general_name:
            hf_id = _guess_hf_model_from_ollama(general_name)
            if hf_id:
                logger.info(f"Mapped Ollama model name '{general_name}' -> HF tokenizer '{hf_id}'")
                return hf_id

    except Exception as e:
        logger.debug(f"Could not query Ollama /api/show for tokenizer info: {e}")

    return None


# Module-level cached tokenizer instance
_cached_tokenizer: Optional[TokenizerWrapper] = None


def get_tokenizer() -> TokenizerWrapper:
    """Get or create the cached tokenizer for the current embedding model.

    Resolution order for Ollama:
    1. Explicit env var EMBEDDING_TOKENIZER_MODEL (HuggingFace model ID)
    2. Auto-detect from Ollama /api/show + built-in model family dict
    3. Built-in dict lookup from EMBEDDING_MODEL name
    4. Fall back to tiktoken cl100k_base (with increased safety margin)

    For OpenAI/Azure, always returns tiktoken cl100k_base.
    """
    global _cached_tokenizer
    if _cached_tokenizer is not None:
        return _cached_tokenizer

    wrapper = TokenizerWrapper()
    # This tokenizer is for the *embedding* model, so resolve the embedding
    # provider (honors EMBEDDING_PROVIDER / homescreen), not the global default.
    from shared.ai_client.settings import get_embedding_provider

    ai_provider = get_embedding_provider()
    embedding_model = os.getenv("EMBEDDING_MODEL", "")

    if ai_provider in ("openai", "azure-openai"):
        # tiktoken is the correct tokenizer for OpenAI models
        wrapper._tiktoken_encoder = tiktoken.get_encoding("cl100k_base")
        wrapper._name = "tiktoken-openai"
        wrapper._is_hf = False
        logger.info("Using tiktoken cl100k_base tokenizer (correct for OpenAI)")
        _cached_tokenizer = wrapper
        return wrapper

    # Ollama path: try to load the correct HF tokenizer
    hf_model_id = None

    # 1. Explicit env var
    env_tokenizer = os.getenv("EMBEDDING_TOKENIZER_MODEL")
    if env_tokenizer:
        hf_model_id = env_tokenizer
        logger.info(f"Using explicit EMBEDDING_TOKENIZER_MODEL: {hf_model_id}")

    # 2. Auto-detect from Ollama /api/show
    if not hf_model_id and embedding_model:
        hf_model_id = _try_ollama_api_show(embedding_model)

    # 3. Built-in dict lookup
    if not hf_model_id and embedding_model:
        hf_model_id = _guess_hf_model_from_ollama(embedding_model)
        if hf_model_id:
            logger.info(f"Mapped Ollama model '{embedding_model}' -> HF tokenizer '{hf_model_id}' via built-in dict")

    # Try loading the HF tokenizer
    if hf_model_id:
        hf_tok = _load_hf_tokenizer(hf_model_id)
        if hf_tok:
            wrapper._hf_tokenizer = hf_tok
            wrapper._is_hf = True
            wrapper._name = f"hf:{hf_model_id}"
            _cached_tokenizer = wrapper
            return wrapper

    # 4. Fallback to tiktoken
    wrapper._tiktoken_encoder = tiktoken.get_encoding("cl100k_base")
    wrapper._name = "tiktoken-fallback"
    wrapper._is_hf = False
    logger.warning(
        f"Using tiktoken cl100k_base as FALLBACK tokenizer for Ollama model '{embedding_model}'. "
        f"Token counts may be inaccurate. Set EMBEDDING_TOKENIZER_MODEL env var for exact tokenization."
    )
    _cached_tokenizer = wrapper
    return wrapper
