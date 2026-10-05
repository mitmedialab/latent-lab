"""Unit tests for ``OPENAI_BASE_URL`` resolution in the OpenAI provider.

The OpenAI provider can target any OpenAI-compatible server (vLLM,
llama.cpp, LiteLLM, internal gateways) via the ``OPENAI_BASE_URL`` env
var. These tests are hermetic — no network access. They pin:

- the default base URL (api.openai.com) when the env var is unset
- the env override, including trailing-slash normalisation
- that the SDK client created by ``_create_client`` honours the override
  (the sync ``chat_completion`` / ``embedding`` paths go through the SDK,
  while the async paths build URLs from ``_get_base_url()`` directly)
"""

from __future__ import annotations

import pytest

from shared.ai_client.providers.openai_provider import OpenAIProvider


@pytest.fixture
def provider(monkeypatch):
    # Keep URL resolution deterministic across tests.
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake-key")
    return OpenAIProvider()


class TestBaseUrl:
    def test_default_is_openai(self, provider):
        assert provider._get_base_url() == "https://api.openai.com/v1"

    def test_env_override(self, provider, monkeypatch):
        monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.example.com/v1")
        assert provider._get_base_url() == "https://gateway.example.com/v1"

    def test_trailing_slash_stripped(self, provider, monkeypatch):
        """Async paths append ``/chat/completions`` etc. — a trailing slash
        in the env value must not produce ``//`` in request URLs."""
        monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.example.com/v1/")
        assert provider._get_base_url() == "https://gateway.example.com/v1"

    def test_resolved_per_call_not_cached(self, provider, monkeypatch):
        provider._get_base_url()  # resolve once with no override
        monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.example.com/v1")
        assert provider._get_base_url() == "https://gateway.example.com/v1"


class TestSdkClient:
    def test_client_uses_override(self, provider, monkeypatch):
        pytest.importorskip("openai")
        monkeypatch.setenv("OPENAI_BASE_URL", "https://gateway.example.com/v1")
        client = provider._create_client()
        assert str(client.base_url).rstrip("/") == "https://gateway.example.com/v1"

    def test_client_defaults_to_openai(self, provider):
        pytest.importorskip("openai")
        client = provider._create_client()
        assert str(client.base_url).rstrip("/") == "https://api.openai.com/v1"
