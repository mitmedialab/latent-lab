import json
import os
import requests
from typing import Dict, Any, List, Optional, Union
import aiohttp
from urllib.parse import urlparse

from .base import BaseAIProvider
from ...utils.logging import get_logger

logger = get_logger()


# A text Ollama refuses as over the context length is cut to this share of
# its length and retried, down to a floor below which the refusal is real.
_CONTEXT_SHRINK_FACTOR = 0.6
_CONTEXT_SHRINK_FLOOR = 200


def _shrink_for_context(text: str):
    """The head of ``text`` to retry with, or None when it is already too
    short for a context-length refusal to be about its length."""
    if len(text) <= _CONTEXT_SHRINK_FLOOR:
        return None
    return text[: max(_CONTEXT_SHRINK_FLOOR, int(len(text) * _CONTEXT_SHRINK_FACTOR))]


class OllamaProvider(BaseAIProvider):
    """Ollama provider implementation."""

    def __init__(self, api_key: str = None):
        super().__init__()
        self._session = None
        # Hardcoded timeouts for Ollama (CPU inference can be slow)
        self.request_timeout = 600  # 10 minutes for slow CPU inference
        self.connect_timeout = 10   # 10 seconds for connection (fails fast if Ollama is down)
        self._model_context_lengths = {}  # Cache: model_name -> num_ctx
        
    async def _get_session(self) -> aiohttp.ClientSession:
        """Get or create HTTP session with proper timeout configuration."""
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(
                total=self.request_timeout,
                connect=self.connect_timeout,
            )
            self._session = aiohttp.ClientSession(timeout=timeout)
            logger.debug(f"Created Ollama session with {self.request_timeout}s timeout")
        return self._session
    
    async def _close_session(self):
        """Close the HTTP session if it exists."""
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
    
    def __del__(self):
        """Cleanup session on destruction."""
        if self._session and not self._session.closed:
            import asyncio
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.create_task(self._close_session())
            except RuntimeError:
                # Event loop not running, can't clean up properly
                pass
    
    @property
    def provider_name(self) -> str:
        return "ollama"
    
    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        """Get Ollama-specific bulk processing configuration.

        Args:
            request_type: Type of request ("chat", "embedding", "default")
        """
        # Get base rate limit from environment
        base_requests_per_minute = int(os.getenv("OLLAMA_MAX_REQUESTS_PER_MINUTE", "10"))

        if request_type == "embedding":
            # Embeddings are much faster - just forward pass, no generation
            # Can handle 3-4x more requests than chat
            max_requests_per_minute = base_requests_per_minute * 3
            max_tokens_per_minute = max_requests_per_minute * 200  # Embeddings use fewer tokens
        elif request_type == "chat":
            # Chat is slower due to iterative token generation
            max_requests_per_minute = base_requests_per_minute
            max_tokens_per_minute = max_requests_per_minute * 500  # Chat uses more tokens
        else:
            # Default to chat settings (conservative)
            max_requests_per_minute = base_requests_per_minute
            max_tokens_per_minute = max_requests_per_minute * 500

        # Concurrency limit: match Ollama's OLLAMA_NUM_PARALLEL setting
        num_parallel = int(os.getenv("OLLAMA_NUM_PARALLEL", "4"))
        if request_type == "embedding":
            max_concurrent_requests = num_parallel
        elif request_type == "chat":
            # Allow parallel chat — small models (e.g. llama3.2:1b) fit
            # comfortably in GPU memory alongside concurrent requests
            max_concurrent_requests = max(1, num_parallel // 2)
        else:
            max_concurrent_requests = 1

        config = {
            "max_requests_per_minute": max_requests_per_minute,
            "max_tokens_per_minute": max_tokens_per_minute,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
            "max_concurrent_requests": max_concurrent_requests,
        }

        # Include model context length if available (useful for callers
        # that need to know the max input size for prompt truncation)
        model_name = os.getenv("CHAT_MODEL") if request_type == "chat" else os.getenv("EMBEDDING_MODEL")
        if model_name:
            ctx = self.get_model_context_length(model_name)
            if ctx:
                config["model_context_length"] = ctx

        return config
    
    def get_client(self):
        """Ollama doesn't use a client, we make direct HTTP requests."""
        return None
    
    def is_embedding_enabled(self) -> bool:
        """Check if embedding is enabled for Ollama."""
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
            raise ValueError("EMBEDDING_MODEL must be set when using Ollama embeddings")
        return model
    
    def _get_base_url(self) -> str:
        """Get the base URL from environment variables."""
        return os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

    def check_health(self, timeout: float = 5.0) -> bool:
        """Check if Ollama is reachable by hitting its root endpoint."""
        try:
            response = requests.get(self._get_base_url(), timeout=timeout)
            return response.status_code == 200
        except Exception:
            return False

    def get_model_context_length(self, model: str) -> Optional[int]:
        """Query Ollama for a model's context length (num_ctx).

        Results are cached after the first lookup per model.
        For chat models, uses OLLAMA_CHAT_CTX env var to cap context
        (prevents OOM with OLLAMA_NUM_PARALLEL > 1).
        Embedding models always use their native context length.
        """
        if model in self._model_context_lengths:
            return self._model_context_lengths[model]

        # Apply OLLAMA_CHAT_CTX only to the configured chat model
        chat_model = os.getenv("CHAT_MODEL", "")
        if model == chat_model:
            env_chat_ctx = os.getenv("OLLAMA_CHAT_CTX") or os.getenv("OLLAMA_NUM_CTX")
            if env_chat_ctx:
                try:
                    ctx = int(env_chat_ctx)
                    self._model_context_lengths[model] = ctx
                    logger.info(f"Using chat context limit {ctx} for model {model}")
                    return ctx
                except ValueError:
                    logger.warning(f"Invalid OLLAMA_CHAT_CTX value: {env_chat_ctx}")

        # Query Ollama /api/show for the model's actual context length
        try:
            base_url = self._get_base_url()
            response = requests.post(
                f"{base_url}/api/show",
                json={"name": model},
                timeout=self.connect_timeout,
            )
            if response.status_code == 200:
                data = response.json()
                # num_ctx is in model_info or model parameters
                model_info = data.get("model_info", {})
                # Look for context length in model_info keys
                for key, value in model_info.items():
                    if "context_length" in key:
                        self._model_context_lengths[model] = int(value)
                        logger.info(f"Ollama model {model} context length: {value}")
                        return int(value)
                # Fallback: check parameters string for num_ctx
                params = data.get("parameters", "")
                if params:
                    for line in params.split("\n"):
                        if "num_ctx" in line:
                            parts = line.strip().split()
                            if len(parts) >= 2:
                                ctx = int(parts[-1])
                                self._model_context_lengths[model] = ctx
                                logger.info(f"Ollama model {model} num_ctx from parameters: {ctx}")
                                return ctx
            else:
                logger.warning(f"Failed to query model info for {model}: {response.status_code}")
        except Exception as e:
            logger.warning(f"Could not query Ollama for model context length: {e}")

        self._model_context_lengths[model] = None
        return None

    def get_tokenizer_model(self, model: str) -> Optional[str]:
        """Get the HuggingFace tokenizer model ID for an Ollama model.

        Queries /api/show for model metadata and maps known architectures
        to HuggingFace tokenizer model IDs.
        """
        # Known mappings from Ollama model families to HF tokenizer IDs
        OLLAMA_TO_HF = {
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

        base_name = model.split(":")[0].lower()

        # Exact match
        if base_name in OLLAMA_TO_HF:
            return OLLAMA_TO_HF[base_name]

        # Try /api/show for architecture info
        try:
            base_url = self._get_base_url()
            response = requests.post(
                f"{base_url}/api/show",
                json={"name": model},
                timeout=self.connect_timeout,
            )
            if response.status_code == 200:
                data = response.json()
                model_info = data.get("model_info", {})
                arch = model_info.get("general.architecture", "").lower()
                if arch:
                    for prefix, hf_id in sorted(OLLAMA_TO_HF.items(), key=lambda x: -len(x[0])):
                        if arch.startswith(prefix):
                            return hf_id
        except Exception as e:
            logger.debug(f"Could not query Ollama /api/show for tokenizer model: {e}")

        # Prefix match against model name
        for prefix, hf_id in sorted(OLLAMA_TO_HF.items(), key=lambda x: -len(x[0])):
            if base_name.startswith(prefix):
                return hf_id

        return None

    def _get_chat_url(self) -> str:
        """Get the chat completion URL."""
        base_url = self._get_base_url()
        return f"{base_url}/api/generate"
    
    def _get_embedding_url(self) -> str:
        """Get the embedding URL."""
        base_url = self._get_base_url()
        return f"{base_url}/api/embeddings"
    
    def _build_options(self, model: str, kwargs: dict) -> dict:
        """Build Ollama options dict, injecting num_ctx if available."""
        options = kwargs.pop("options", {})
        if "num_ctx" not in options:
            ctx = self.get_model_context_length(model)
            if ctx:
                options["num_ctx"] = ctx
        return options

    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        """Get chat completion response."""
        endpoint = self._get_chat_url()
        logger.debug(f"Using Ollama chat endpoint: {endpoint}")
        options = self._build_options(model, kwargs)

        # Handle vision requests
        if kwargs.get("image_bool"):
            headers = {"Content-Type": "application/json"}
            data = {
                "model": model,
                "prompt": kwargs.get("prompt"),
                "images": kwargs.get("images"),
                "options": options,
                **{k: v for k, v in kwargs.items() if k not in ("image_bool", "prompt", "images")}
            }
            response = requests.post(endpoint, json=data, headers=headers, timeout=self.request_timeout)
        else:
            # Convert messages to a single prompt
            prompt = "\n".join([msg["content"] for msg in messages])
            headers = {"Content-Type": "application/json"}
            data = {
                "model": model,
                "prompt": prompt,
                "options": options,
                **{k: v for k, v in kwargs.items() if k not in ("image_bool",)}
            }
            response = requests.post(endpoint, json=data, headers=headers, timeout=self.request_timeout)

        if response.status_code == 200:
            text_data = response.text.splitlines()
            generated_text = ""
            for line in text_data:
                if line.strip():  # Only process non-empty lines
                    response_data = json.loads(line)
                    generated_text += response_data.get("response", "")

            return generated_text.strip()
        else:
            raise Exception(
                f"Failed to get chat completion response from {endpoint}: {response.status_code}, {response.text}"
            )
    
    async def chat_completion_async(self, model: str, messages: List[Dict[str, str]], session: aiohttp.ClientSession = None, **kwargs) -> str:
        """Get chat completion response asynchronously.

        Uses provided session if available, otherwise falls back to internal session management.
        """
        # Use provided session if available, otherwise use internal session
        if session:
            http_session = session
        else:
            http_session = await self._get_session()

        endpoint = self._get_chat_url()
        logger.debug(f"Using Ollama chat endpoint (async): {endpoint}")
        options = self._build_options(model, kwargs)

        # Handle vision requests
        if kwargs.get("image_bool"):
            headers = {"Content-Type": "application/json"}
            data = {
                "model": model,
                "prompt": kwargs.get("prompt"),
                "images": kwargs.get("images"),
                "options": options,
                **{k: v for k, v in kwargs.items() if k not in ("image_bool", "prompt", "images")}
            }
            data_json = json.dumps(data)

            async with http_session.post(endpoint, data=data_json, headers=headers) as response:
                if response.status == 200:
                    text_data = (await response.text()).splitlines()
                    generated_text = ""
                    for line in text_data:
                        if line.strip():
                            response_data = json.loads(line)
                            generated_text += response_data.get("response", "")
                    return generated_text.strip()
                else:
                    response_text = await response.text()
                    raise Exception(
                        f"Failed to get chat completion response from {endpoint}: {response.status}, {response_text}"
                    )
        else:
            # Convert messages to a single prompt
            prompt = "\n".join([msg["content"] for msg in messages])
            headers = {"Content-Type": "application/json"}
            data = {
                "model": model,
                "prompt": prompt,
                "options": options,
                **{k: v for k, v in kwargs.items() if k not in ("image_bool",)}
            }

            async with http_session.post(endpoint, json=data, headers=headers) as response:
                if response.status == 200:
                    text_data = (await response.text()).splitlines()
                    generated_text = ""
                    for line in text_data:
                        if line.strip():
                            response_data = json.loads(line)
                            generated_text += response_data.get("response", "")
                    return generated_text.strip()
                else:
                    response_text = await response.text()
                    raise Exception(
                        f"Failed to get chat completion response from {endpoint}: {response.status}, {response_text}"
                    )
    
    def embedding(self, input: Union[str, List[str]], model: str, **kwargs) -> Union[List[float], List[List[float]]]:
        """Get embedding response."""
        kwargs.pop("task_type", None)  # Gemini-specific param, ignore here
        if not isinstance(input, str):
            return self._embed_list(list(input), model, **kwargs)

        endpoint = self._get_embedding_url()
        logger.debug(f"Using Ollama embedding endpoint: {endpoint}")

        headers = {"Content-Type": "application/json"}
        data = {
            "model": model,
            "prompt": input,
            **kwargs,
        }

        response = requests.post(endpoint, json=data, headers=headers, timeout=self.request_timeout)

        if response.status_code == 200:
            response_data = response.json()
            return response_data["embedding"]
        else:
            raise Exception(
                f"Failed to get embedding response from {endpoint}: {response.status_code}, {response.text}"
            )
    
    def _embed_list(self, inputs: List[str], model: str, **kwargs) -> List[List[float]]:
        """One vector per text, in order, for a LIST input.

        `/api/embeddings` takes a single string `prompt` (a list is a 400:
        "cannot unmarshal array into ... prompt of type string"), so a list
        goes to the batch endpoint `/api/embed`. A batch that exceeds the
        model's context is split in half and retried; a server without
        `/api/embed` (404) gets one `/api/embeddings` call per text.
        """
        if not inputs:
            return []
        endpoint = self._get_batch_embedding_url()
        headers = {"Content-Type": "application/json"}
        response = requests.post(
            endpoint,
            json={"model": model, "input": inputs, **kwargs},
            headers=headers,
            timeout=self.request_timeout,
        )
        if response.status_code == 200:
            vectors = response.json().get("embeddings") or []
            if len(vectors) != len(inputs):
                raise Exception(
                    f"Ollama {endpoint} returned {len(vectors)} embeddings for {len(inputs)} inputs"
                )
            return vectors
        if response.status_code == 404 and "model" not in response.text.lower():
            logger.warning("Ollama /api/embed not available, falling back to sequential")
            return [self.embedding(text, model, **kwargs) for text in inputs]
        if response.status_code == 400 and "context length" in response.text.lower():
            if len(inputs) > 1:
                mid = len(inputs) // 2
                return self._embed_list(inputs[:mid], model, **kwargs) + self._embed_list(
                    inputs[mid:], model, **kwargs
                )
            # ONE text over the model's context. Ollama's own truncation does
            # not rescue token-dense text (URLs, encoded data, long ids), so
            # embed its head: keep shrinking until the model accepts it.
            shorter = _shrink_for_context(inputs[0])
            if shorter is not None:
                logger.warning(
                    f"Ollama embedding input of {len(inputs[0])} chars exceeds {model}'s "
                    f"context length; embedding its first {len(shorter)} chars"
                )
                return self._embed_list([shorter], model, **kwargs)
        raise Exception(
            f"Failed to get embedding response from {endpoint}: {response.status_code}, {response.text}"
        )

    def _get_batch_embedding_url(self) -> str:
        """Get the batch embedding URL (/api/embed)."""
        base_url = self._get_base_url()
        return f"{base_url}/api/embed"

    async def batch_embedding_async(
        self,
        inputs: List[str],
        model: str,
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> List[List[float]]:
        """Get embeddings for multiple inputs in a single request via /api/embed.

        Falls back to sequential /api/embeddings if /api/embed is unavailable.
        On context-length errors, retries with smaller batch sizes.

        Text chunking is handled upstream by tokenize_divide_text() which splits
        text to fit the model's context window with a safety margin.
        """
        if session:
            http_session = session
        else:
            http_session = await self._get_session()

        return await self._batch_embed_with_split(
            inputs, model, http_session, min_batch=1, **kwargs,
        )

    async def _batch_embed_with_split(
        self,
        inputs: List[str],
        model: str,
        session: aiohttp.ClientSession,
        min_batch: int = 1,
        **kwargs,
    ) -> List[List[float]]:
        """Try batch embedding; on context-length 400 errors, split in half and retry."""
        endpoint = self._get_batch_embedding_url()
        data = {"model": model, "input": inputs}

        try:
            async with session.post(endpoint, json=data) as response:
                if response.status == 200:
                    result = await response.json()
                    return result["embeddings"]
                elif response.status == 404:
                    logger.warning("Ollama /api/embed not available, falling back to sequential")
                    embeddings = []
                    for text in inputs:
                        emb = await self.embedding_async(text, model, session=session, **kwargs)
                        embeddings.append(emb)
                    return embeddings
                elif response.status == 400:
                    response_text = await response.text()
                    if "context length" in response_text.lower() and len(inputs) == 1:
                        shorter = _shrink_for_context(inputs[0])
                        if shorter is None:
                            raise Exception(
                                f"Failed to get embedding response from {endpoint}: {response.status}, {response_text}"
                            )
                        logger.warning(
                            f"Ollama embedding input of {len(inputs[0])} chars exceeds {model}'s "
                            f"context length; embedding its first {len(shorter)} chars"
                        )
                        return await self._batch_embed_with_split(
                            [shorter], model, session, min_batch, **kwargs,
                        )
                    if "context length" in response_text.lower() and len(inputs) > min_batch:
                        # Split batch in half and retry each half
                        mid = len(inputs) // 2
                        logger.warning(
                            f"Batch of {len(inputs)} exceeded context length, "
                            f"splitting into {mid} + {len(inputs) - mid}"
                        )
                        left = await self._batch_embed_with_split(
                            inputs[:mid], model, session, min_batch, **kwargs,
                        )
                        right = await self._batch_embed_with_split(
                            inputs[mid:], model, session, min_batch, **kwargs,
                        )
                        return left + right
                    else:
                        raise Exception(
                            f"Batch embedding failed: {response.status}, {response_text}"
                        )
                else:
                    response_text = await response.text()
                    raise Exception(
                        f"Batch embedding failed: {response.status}, {response_text}"
                    )
        except aiohttp.ClientError as e:
            logger.warning(f"Batch embedding request error, falling back to sequential: {e}")
            embeddings = []
            for text in inputs:
                emb = await self.embedding_async(text, model, session=session, **kwargs)
                embeddings.append(emb)
            return embeddings

    async def embedding_async(self, input: Union[str, List[str]], model: str, session: aiohttp.ClientSession = None, **kwargs) -> Union[List[float], List[List[float]]]:
        """Get embedding response asynchronously.

        Uses provided session if available, otherwise falls back to internal session management.
        """
        kwargs.pop("task_type", None)  # Gemini-specific param, ignore here
        # Use provided session if available, otherwise use internal session
        if session:
            http_session = session
        else:
            http_session = await self._get_session()

        if not isinstance(input, str):
            return await self.batch_embedding_async(list(input), model, session=session, **kwargs)

        endpoint = self._get_embedding_url()
        logger.debug(f"Using Ollama embedding endpoint (async): {endpoint}")

        headers = {"Content-Type": "application/json"}
        data = {
            "model": model,
            "prompt": input,
            **kwargs,
        }

        async with http_session.post(endpoint, json=data, headers=headers) as response:
            if response.status == 200:
                response_data = await response.json()
                return response_data["embedding"]
            else:
                response_text = await response.text()
                raise Exception(
                    f"Failed to get embedding response from {endpoint}: {response.status}, {response_text}"
                )
    
    def supports_image_generation(self) -> bool:
        """Ollama generally doesn't support image generation."""
        return False
