import os
import json
import requests
from typing import Callable, Dict, Any, List, Optional, Union
import aiohttp

from .base import BaseAIProvider
from ..tools import ToolSpec, ToolCall, ToolResult, ToolCallResponse
from ...utils.logging import get_logger

logger = get_logger()

ANTHROPIC_API_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

# Known context lengths for Anthropic models
ANTHROPIC_MODEL_CONTEXT_LENGTHS = {
    "claude-sonnet-4-6": 200000,
    "claude-haiku-4-5": 200000,
    "claude-opus-4-6": 200000,
    "claude-3-5-sonnet-20241022": 200000,
    "claude-3-5-haiku-20241022": 200000,
    "claude-3-opus-20240229": 200000,
}


class AnthropicProvider(BaseAIProvider):
    """Anthropic provider implementation (chat-only, no embeddings)."""

    def __init__(self, api_key: str = None):
        super().__init__()
        self._api_key = api_key
        self.request_timeout = 120
        self._sdk_client = None

    @property
    def provider_name(self) -> str:
        return "anthropic"

    def get_model_context_length(self, model: str) -> Optional[int]:
        if model in ANTHROPIC_MODEL_CONTEXT_LENGTHS:
            return ANTHROPIC_MODEL_CONTEXT_LENGTHS[model]
        for known, ctx in ANTHROPIC_MODEL_CONTEXT_LENGTHS.items():
            if model.startswith(known):
                return ctx
        return None

    def get_bulk_processing_config(self, request_type: str = "default") -> Dict[str, Any]:
        return {
            "max_requests_per_minute": 4000,
            "max_tokens_per_minute": 400000,
            "token_encoding_name": "cl100k_base",
            "max_attempts": 3,
        }

    def get_client(self):
        return None

    def get_api_key(self) -> str:
        if self._api_key is None:
            self._api_key = os.getenv("ANTHROPIC_API_KEY")
            if not self._api_key:
                raise ValueError("ANTHROPIC_API_KEY must be set when using Anthropic")
        return self._api_key

    def get_request_headers(self) -> Dict[str, str]:
        return {
            "x-api-key": self.get_api_key(),
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def is_embedding_enabled(self) -> bool:
        return False

    def get_embedding_model(self) -> str:
        raise NotImplementedError("Anthropic does not support embeddings")

    @staticmethod
    def _convert_messages(messages: List[Dict[str, str]]) -> tuple:
        """Convert OpenAI-style messages to Anthropic format.

        Returns (system_text, anthropic_messages).
        """
        system_parts = []
        converted = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                system_parts.append(content)
            else:
                # Anthropic only accepts "user" and "assistant"
                converted.append({"role": role, "content": content})

        # Anthropic requires alternating user/assistant turns.
        # Merge consecutive same-role messages.
        merged = []
        for m in converted:
            if merged and merged[-1]["role"] == m["role"]:
                merged[-1]["content"] += "\n" + m["content"]
            else:
                merged.append(m)

        system_text = "\n".join(system_parts) if system_parts else None
        return system_text, merged

    def chat_completion(self, model: str, messages: List[Dict[str, str]], **kwargs) -> str:
        system_text, api_messages = self._convert_messages(messages)

        data: Dict[str, Any] = {
            "model": model,
            "messages": api_messages,
            "max_tokens": kwargs.pop("max_tokens", 4096),
        }
        if system_text:
            data["system"] = system_text
        if "temperature" in kwargs:
            data["temperature"] = kwargs.pop("temperature")

        headers = self.get_request_headers()

        response = requests.post(
            ANTHROPIC_API_URL,
            headers=headers,
            json=data,
            timeout=self.request_timeout,
        )

        if response.status_code == 200:
            result = response.json()
            return result["content"][0]["text"]
        else:
            raise Exception(
                f"Anthropic API error: {response.status_code}, {response.text}"
            )

    async def chat_completion_async(
        self,
        model: str,
        messages: List[Dict[str, str]],
        session: aiohttp.ClientSession = None,
        **kwargs,
    ) -> str:
        system_text, api_messages = self._convert_messages(messages)

        data: Dict[str, Any] = {
            "model": model,
            "messages": api_messages,
            "max_tokens": kwargs.pop("max_tokens", 4096),
        }
        if system_text:
            data["system"] = system_text
        if "temperature" in kwargs:
            data["temperature"] = kwargs.pop("temperature")

        headers = self.get_request_headers()

        if session:
            async with session.post(ANTHROPIC_API_URL, headers=headers, json=data) as resp:
                resp_data = await resp.json()
                if resp.status != 200:
                    raise Exception(f"Anthropic API error: {resp.status}, {json.dumps(resp_data)}")
                return resp_data["content"][0]["text"]
        else:
            async with aiohttp.ClientSession() as s:
                async with s.post(ANTHROPIC_API_URL, headers=headers, json=data) as resp:
                    resp_data = await resp.json()
                    if resp.status != 200:
                        raise Exception(f"Anthropic API error: {resp.status}, {json.dumps(resp_data)}")
                    return resp_data["content"][0]["text"]

    # ---- Agentic tool use (ADR-061) -------------------------------------
    # Uses the official `anthropic` SDK (not the raw-HTTP path above) for the
    # tool loop + prompt caching, per docs/spec-agentic-qa.md decision 2.

    def supports_tool_use(self) -> bool:
        return True

    def _get_sdk_client(self):
        if self._sdk_client is None:
            import anthropic  # lazy: keeps the SDK optional for services that don't use tools
            self._sdk_client = anthropic.Anthropic(api_key=self.get_api_key())
        return self._sdk_client

    @staticmethod
    def _split_system(
        messages: List[Dict[str, Any]], system: Optional[str]
    ) -> tuple:
        """Pull any `system`-role messages out of the list and merge them with
        the explicit `system` arg. Non-system messages pass through unchanged
        so list-valued content (assistant tool_use blocks, tool_result blocks)
        is preserved verbatim for re-sending.
        """
        system_parts = [system] if system else []
        api_messages = []
        for msg in messages:
            if msg.get("role") == "system":
                system_parts.append(msg.get("content", ""))
            else:
                api_messages.append(msg)
        system_text = "\n".join(p for p in system_parts if p) or None
        return system_text, api_messages

    def _build_tool_request(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
        system: Optional[str],
        **kwargs,
    ) -> Dict[str, Any]:
        """Build the Anthropic messages API request dict with prompt caching.

        Prompt caching: cache_control on the last tool definition caches the
        whole tool block (tools render before system/messages), and a marker
        on the system block caches tools+system together. See
        shared/prompt-caching.md.
        """
        system_text, api_messages = self._split_system(messages, system)
        api_messages = self._with_transcript_cache_marker(api_messages)
        tool_params: List[Dict[str, Any]] = [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in tools
        ]
        if tool_params:
            tool_params[-1]["cache_control"] = {"type": "ephemeral"}
        request: Dict[str, Any] = {
            "model": model,
            "max_tokens": kwargs.pop("max_tokens", 4096),
            "messages": api_messages,
        }
        if tool_params:
            request["tools"] = tool_params
        if system_text:
            request["system"] = [
                {"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}
            ]
        for passthrough in ("temperature", "thinking", "output_config", "tool_choice"):
            if passthrough in kwargs:
                request[passthrough] = kwargs[passthrough]
        return request

    @staticmethod
    def _with_transcript_cache_marker(
        api_messages: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Return a copy of the message list whose LAST content block
        carries a cache_control marker, so the agent loop's re-sent
        transcript prefix (every iteration re-sends the whole history,
        tool results included) is served from the prompt cache instead of
        being re-billed in full. Only the request copy is marked — the
        caller's transcript is never mutated, so earlier turns never
        accumulate markers (the API allows four breakpoints: tools,
        system, and this one leave room to spare). Blocks the API refuses
        to mark (thinking) and empty strings are left alone."""
        if not api_messages:
            return api_messages
        last = api_messages[-1]
        content = last.get("content")
        marker = {"type": "ephemeral"}
        if isinstance(content, str):
            if not content:
                return api_messages
            new_content: List[Dict[str, Any]] = [
                {"type": "text", "text": content, "cache_control": marker}
            ]
        elif isinstance(content, list) and content and isinstance(content[-1], dict):
            block = dict(content[-1])
            if block.get("type") not in ("text", "tool_result", "tool_use", "image", "document"):
                return api_messages
            block["cache_control"] = marker
            new_content = list(content[:-1]) + [block]
        else:
            return api_messages
        return list(api_messages[:-1]) + [{**last, "content": new_content}]

    def _parse_tool_response(self, resp) -> ToolCallResponse:
        """Parse an Anthropic messages response (blocking or streamed final) into ToolCallResponse."""
        text_parts = [b.text for b in resp.content if b.type == "text"]
        tool_calls = [
            ToolCall(id=b.id, name=b.name, input=dict(b.input))
            for b in resp.content
            if b.type == "tool_use"
        ]
        usage = {
            "input_tokens": resp.usage.input_tokens,
            "output_tokens": resp.usage.output_tokens,
            "cache_read_input_tokens": getattr(resp.usage, "cache_read_input_tokens", 0) or 0,
            "cache_creation_input_tokens": getattr(resp.usage, "cache_creation_input_tokens", 0) or 0,
        }
        return ToolCallResponse(
            text="".join(text_parts) or None,
            tool_calls=tool_calls,
            stop_reason=resp.stop_reason,
            usage=usage,
            raw_assistant_message={
                "role": "assistant",
                # Serialize blocks to plain dicts. Passing the raw SDK block
                # objects back inside `messages` on the next turn makes request
                # serialization raise pydantic's "by_alias NoneType -> PyBool" on
                # pydantic 2.10; dicts round-trip cleanly. (Verified against
                # anthropic 0.85.0 / pydantic 2.10.6.)
                "content": [b.model_dump(exclude_none=True) for b in resp.content],
            },
        )

    def chat_with_tools(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
        system: Optional[str] = None,
        **kwargs,
    ) -> ToolCallResponse:
        client = self._get_sdk_client()
        request = self._build_tool_request(model, messages, tools, system, **kwargs)
        resp = client.messages.create(**request)
        return self._parse_tool_response(resp)

    def tool_result_message(self, results: List[ToolResult]) -> Dict[str, Any]:
        content = []
        for r in results:
            block: Dict[str, Any] = {
                "type": "tool_result",
                "tool_use_id": r.tool_call_id,
                "content": r.content,
            }
            if r.is_error:
                block["is_error"] = True
            content.append(block)
        return {"role": "user", "content": content}

    def chat_with_tools_streaming(
        self,
        model: str,
        messages: List[Dict[str, Any]],
        tools: List[ToolSpec],
        on_text_delta: Callable[[str], None],
        system: Optional[str] = None,
        **kwargs,
    ) -> ToolCallResponse:
        """Like chat_with_tools but streams text deltas via on_text_delta.

        For tool-use turns, the model emits no text, so on_text_delta is never
        called. For the final-answer turn, on_text_delta receives each chunk as
        it arrives. Returns the same ToolCallResponse shape as chat_with_tools.
        """
        client = self._get_sdk_client()
        request = self._build_tool_request(model, messages, tools, system, **kwargs)
        with client.messages.stream(**request) as stream:
            for chunk in stream.text_stream:
                on_text_delta(chunk)
            final = stream.get_final_message()
        return self._parse_tool_response(final)

    def embedding(self, input: Union[str, List[str]], model: str, **kwargs):
        raise NotImplementedError("Anthropic does not support embeddings")

    async def embedding_async(self, input: Union[str, List[str]], model: str, session=None, **kwargs):
        raise NotImplementedError("Anthropic does not support embeddings")
