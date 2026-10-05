import os
import json
import base64
from typing import Dict, Any, List, Optional, Union
from pathlib import Path
import aiohttp

from .base import BaseAIProvider
from ...utils.logging import get_logger

logger = get_logger()

# Gemini model context lengths
GEMINI_MODEL_CONTEXT_LENGTHS = {
    "gemini-embedding-2-preview": 8192,
    "gemini-embedding-001": 2048,
    "gemini-2.0-flash": 1048576,
    "gemini-2.0-flash-lite": 1048576,
    "gemini-1.5-flash": 1048576,
    "gemini-1.5-pro": 2097152,
}

# Default embedding dimensions
DEFAULT_EMBEDDING_DIMENSIONS = 768


class GeminiProvider(BaseAIProvider):
    """Google Gemini provider via Vertex AI.

    Uses the google-genai SDK with Vertex AI authentication (service account
    credentials from GOOGLE_APPLICATION_CREDENTIALS_JSON env var).

    Supports:
    - Chat completions via Gemini models
    - Text embeddings via gemini-embedding-2-preview
    - Multimodal embeddings (text + images) via gemini-embedding-2-preview
    """

    def __init__(self, api_key: str = None):
        super().__init__()
        self._api_key = api_key
        self._genai_client = None
        self.request_timeout = 120
        self._embedding_dimensions = int(
            os.getenv("GEMINI_EMBEDDING_DIMENSIONS", str(DEFAULT_EMBEDDING_DIMENSIONS))
        )

    @property
    def provider_name(self) -> str:
        return "gemini"

    def get_model_context_length(self, model: str) -> Optional[int]:
        if model in GEMINI_MODEL_CONTEXT_LENGTHS:
            return GEMINI_MODEL_CONTEXT_LENGTHS[model]
        for known, ctx in GEMINI_MODEL_CONTEXT_LENGTHS.items():
            if model.startswith(known):
                return ctx
        return None

    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        if request_type == "embedding":
            return {
                "max_requests_per_minute": 1500,
                "max_tokens_per_minute": 5_000_000,
                "token_encoding_name": "cl100k_base",
                "max_attempts": 3,
            }
        elif request_type == "chat":
            return {
                "max_requests_per_minute": 1000,
                "max_tokens_per_minute": 4_000_000,
                "token_encoding_name": "cl100k_base",
                "max_attempts": 3,
            }
        return {
            "max_requests_per_minute": 1000,
            "max_tokens_per_minute": 4_000_000,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }

    def _get_genai_client(self):
        """Get or create the google-genai client configured for Vertex AI."""
        if self._genai_client is not None:
            return self._genai_client

        from google import genai

        # Vertex AI auth via service account JSON
        creds_json = os.getenv("GOOGLE_APPLICATION_CREDENTIALS_JSON")
        if creds_json:
            import tempfile
            # google-genai can use ADC; write creds to temp file if not already on disk
            creds_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
            if not creds_path:
                tmp = tempfile.NamedTemporaryFile(
                    mode="w", suffix=".json", delete=False, prefix="gemini_creds_"
                )
                tmp.write(creds_json)
                tmp.flush()
                tmp.close()
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = tmp.name
                creds_path = tmp.name

            # Extract project ID from credentials
            creds_data = json.loads(creds_json)
            project_id = creds_data.get("project_id", "")

            gcp_region = os.getenv("GCP_REGION", "us-central1")

            self._genai_client = genai.Client(
                vertexai=True,
                project=project_id,
                location=gcp_region,
            )
        else:
            # Fallback: API key auth (public Gemini API)
            api_key = self._api_key or os.getenv("GEMINI_API_KEY")
            if not api_key:
                raise ValueError(
                    "Either GOOGLE_APPLICATION_CREDENTIALS_JSON (Vertex AI) or "
                    "GEMINI_API_KEY must be set when using Gemini provider"
                )
            self._genai_client = genai.Client(api_key=api_key)

        logger.info("Gemini client initialized")
        return self._genai_client

    def get_client(self):
        return self._get_genai_client()

    def is_embedding_enabled(self) -> bool:
        return bool(os.getenv("EMBEDDING_MODEL"))

    def get_embedding_model(self) -> str:
        model = os.getenv("EMBEDDING_MODEL")
        if not model:
            raise ValueError("EMBEDDING_MODEL must be set when using Gemini embeddings")
        return model

    def supports_multimodal_embedding(self) -> bool:
        """Gemini Embedding 2 natively supports text + image in one call."""
        return True

    # ── Chat ──

    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        client = self._get_genai_client()
        from google.genai import types

        system_text, contents = self._convert_messages(messages)

        config_kwargs = {}
        if "temperature" in kwargs:
            config_kwargs["temperature"] = kwargs.pop("temperature")
        if "max_tokens" in kwargs:
            config_kwargs["max_output_tokens"] = kwargs.pop("max_tokens")

        generate_kwargs: Dict[str, Any] = {
            "model": model,
            "contents": contents,
        }
        if system_text:
            generate_kwargs["config"] = types.GenerateContentConfig(
                system_instruction=system_text,
                **config_kwargs,
            )
        elif config_kwargs:
            generate_kwargs["config"] = types.GenerateContentConfig(**config_kwargs)

        response = client.models.generate_content(**generate_kwargs)
        return response.text

    async def chat_completion_async(
        self,
        model: str,
        messages: List[Dict[str, str]],
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> str:
        client = self._get_genai_client()
        from google.genai import types

        system_text, contents = self._convert_messages(messages)

        config_kwargs = {}
        if "temperature" in kwargs:
            config_kwargs["temperature"] = kwargs.pop("temperature")
        if "max_tokens" in kwargs:
            config_kwargs["max_output_tokens"] = kwargs.pop("max_tokens")

        generate_kwargs: Dict[str, Any] = {
            "model": model,
            "contents": contents,
        }
        if system_text:
            generate_kwargs["config"] = types.GenerateContentConfig(
                system_instruction=system_text,
                **config_kwargs,
            )
        elif config_kwargs:
            generate_kwargs["config"] = types.GenerateContentConfig(**config_kwargs)

        response = await client.aio.models.generate_content(**generate_kwargs)
        return response.text

    # ── Text Embedding ──

    def embedding(
        self,
        input: Union[str, List[str]],
        model: str,
        **kwargs,
    ) -> Union[List[float], List[List[float]]]:
        client = self._get_genai_client()
        from google.genai import types

        task_type = kwargs.pop("task_type", "RETRIEVAL_DOCUMENT")

        if isinstance(input, str):
            input = [input]
            single = True
        else:
            single = False

        contents = [types.Content(parts=[types.Part(text=t)]) for t in input]

        result = client.models.embed_content(
            model=model,
            contents=contents,
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self._embedding_dimensions,
            ),
        )

        embeddings = [e.values for e in result.embeddings]
        return embeddings[0] if single else embeddings

    async def embedding_async(
        self,
        input: Union[str, List[str]],
        model: str,
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> Union[List[float], List[List[float]]]:
        client = self._get_genai_client()
        from google.genai import types

        task_type = kwargs.pop("task_type", "RETRIEVAL_DOCUMENT")

        if isinstance(input, str):
            input = [input]
            single = True
        else:
            single = False

        contents = [types.Content(parts=[types.Part(text=t)]) for t in input]

        result = await client.aio.models.embed_content(
            model=model,
            contents=contents,
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self._embedding_dimensions,
            ),
        )

        embeddings = [e.values for e in result.embeddings]
        return embeddings[0] if single else embeddings

    # ── Multimodal Embedding ──

    def multimodal_embedding(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        text: Optional[str] = None,
        model: str = None,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> List[float]:
        """Embed an image (optionally with text) into a single vector."""
        client = self._get_genai_client()
        from google.genai import types

        model = model or self.get_embedding_model()

        parts = [types.Part.from_bytes(data=image_bytes, mime_type=mime_type)]
        if text:
            parts.append(types.Part(text=text))

        result = client.models.embed_content(
            model=model,
            contents=[types.Content(parts=parts)],
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self._embedding_dimensions,
            ),
        )
        return result.embeddings[0].values

    async def multimodal_embedding_async(
        self,
        image_bytes: bytes,
        mime_type: str = "image/jpeg",
        text: Optional[str] = None,
        model: str = None,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> List[float]:
        """Embed an image (optionally with text) into a single vector (async)."""
        client = self._get_genai_client()
        from google.genai import types

        model = model or self.get_embedding_model()

        parts = [types.Part.from_bytes(data=image_bytes, mime_type=mime_type)]
        if text:
            parts.append(types.Part(text=text))

        result = await client.aio.models.embed_content(
            model=model,
            contents=[types.Content(parts=parts)],
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self._embedding_dimensions,
            ),
        )
        return result.embeddings[0].values

    async def multimodal_embedding_batch_async(
        self,
        items: List[Dict[str, Any]],
        model: str = None,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> List[List[float]]:
        """Embed a batch of multimodal items.

        Each item dict should have:
        - image_bytes: bytes
        - mime_type: str (default "image/jpeg")
        - text: Optional[str]
        """
        client = self._get_genai_client()
        from google.genai import types

        model = model or self.get_embedding_model()

        contents = []
        for item in items:
            parts = [
                types.Part.from_bytes(
                    data=item["image_bytes"],
                    mime_type=item.get("mime_type", "image/jpeg"),
                )
            ]
            if item.get("text"):
                parts.append(types.Part(text=item["text"]))
            contents.append(types.Content(parts=parts))

        result = await client.aio.models.embed_content(
            model=model,
            contents=contents,
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self._embedding_dimensions,
            ),
        )
        return [e.values for e in result.embeddings]

    # ── Helpers ──

    @staticmethod
    def _convert_messages(messages: List[Dict[str, str]]) -> tuple:
        """Convert OpenAI-style messages to Gemini format.

        Returns (system_text, contents_list).
        """
        system_parts = []
        contents = []

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                system_parts.append(content)
            else:
                # Gemini uses "user" and "model" (not "assistant")
                gemini_role = "model" if role == "assistant" else "user"
                contents.append({"role": gemini_role, "parts": [{"text": content}]})

        # Merge consecutive same-role turns
        merged = []
        for c in contents:
            if merged and merged[-1]["role"] == c["role"]:
                merged[-1]["parts"].extend(c["parts"])
            else:
                merged.append(c)

        system_text = "\n".join(system_parts) if system_parts else None
        return system_text, merged
