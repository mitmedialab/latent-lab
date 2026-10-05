"""Tests covering the end-to-end chat-model selection path.

These tests exercise the resolution layer (``get_chat_model`` / ``get_chat_client``)
that every backend caller goes through, plus the factory's provider dispatch.
They avoid importing the heavy providers so they can run under the same
lightweight test environment used for the embedding routing tests.
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

from shared.ai_client import settings as ai_settings
from shared.ai_client.factory import _create_provider_for


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    """Every test starts from a clean settings-cache state so one test's
    DB-override doesn't leak into the next."""
    ai_settings.invalidate_cache()
    yield
    ai_settings.invalidate_cache()


@pytest.fixture
def db_settings_patch():
    """Stub out the DB-backed settings getter so tests can drive the
    resolution path without touching PostgreSQL."""

    with patch.object(ai_settings, "get_system_settings") as mock:
        mock.return_value = {}
        yield mock


class TestProviderModelInference:
    """Provider is inferred from the model when unpinned; mismatches warn."""

    def test_infers_anthropic_from_claude_model_when_key_present(
        self, db_settings_patch, monkeypatch
    ):
        # The headline footgun fix: CHAT_MODEL=claude-… + both keys, no pinned
        # provider → resolve to anthropic (not autodetect openai).
        monkeypatch.delenv("AI_PROVIDER", raising=False)
        monkeypatch.delenv("CHAT_PROVIDER", raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
        monkeypatch.setenv("CHAT_MODEL", "claude-sonnet-4-6")
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_provider() == "anthropic"
        assert ai_settings.provider_model_warnings() == []

    def test_claude_model_without_anthropic_key_falls_back_and_warns(
        self, db_settings_patch, monkeypatch
    ):
        monkeypatch.delenv("AI_PROVIDER", raising=False)
        monkeypatch.delenv("CHAT_PROVIDER", raising=False)
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
        monkeypatch.setenv("CHAT_MODEL", "claude-sonnet-4-6")
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_provider() == "openai"
        assert any("not valid" in w for w in ai_settings.provider_model_warnings())

    def test_pinned_provider_is_not_overridden_by_inference(
        self, db_settings_patch, monkeypatch
    ):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
        db_settings_patch.return_value = {
            "chat_provider": "openai", "chat_model": "claude-sonnet-4-6"}
        assert ai_settings.get_chat_provider() == "openai"  # pin wins
        assert any("not valid" in w for w in ai_settings.provider_model_warnings())

    def test_clean_openai_config_has_no_warnings(self, db_settings_patch, monkeypatch):
        monkeypatch.delenv("AI_PROVIDER", raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-o")
        monkeypatch.setenv("CHAT_MODEL", "gpt-4o-mini")
        monkeypatch.setenv("EMBEDDING_MODEL", "text-embedding-ada-002")
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_provider() == "openai"
        assert ai_settings.provider_model_warnings() == []


class TestChatModelResolution:
    """``get_chat_model()`` must prefer DB settings and fall back to env."""

    def test_db_setting_wins_over_env(self, db_settings_patch, monkeypatch):
        monkeypatch.setenv("CHAT_MODEL", "gpt-4o-mini")
        db_settings_patch.return_value = {"chat_model": "llama3.1:8b"}
        assert ai_settings.get_chat_model() == "llama3.1:8b"

    def test_env_fallback_when_db_empty(self, db_settings_patch, monkeypatch):
        monkeypatch.setenv("CHAT_MODEL", "gpt-4o-mini")
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_model() == "gpt-4o-mini"

    def test_empty_when_nothing_configured(self, db_settings_patch, monkeypatch):
        monkeypatch.delenv("CHAT_MODEL", raising=False)
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_model() == ""


class TestChatProviderResolution:
    """``get_chat_provider()`` likewise prefers DB then env detection."""

    def test_db_provider_wins(self, db_settings_patch, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-something")
        db_settings_patch.return_value = {"chat_provider": "ollama"}
        assert ai_settings.get_chat_provider() == "ollama"

    def test_env_detected_provider_when_db_empty(self, db_settings_patch, monkeypatch):
        monkeypatch.delenv("AI_PROVIDER", raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-something")
        monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_provider() == "openai"

    def test_ollama_detected_from_base_url(self, db_settings_patch, monkeypatch):
        monkeypatch.delenv("AI_PROVIDER", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("AZURE_OPENAI_API_KEY", raising=False)
        monkeypatch.delenv("COHERE_API_KEY", raising=False)
        monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_provider() == "ollama"

    def test_embedding_provider_resolves_independently(self, db_settings_patch):
        # Chat and embedding providers must be independently switchable so
        # e.g. GPT-4o-mini can label clusters while Cohere embeds images.
        db_settings_patch.return_value = {
            "chat_provider": "openai",
            "embedding_provider": "cohere",
        }
        assert ai_settings.get_chat_provider() == "openai"
        assert ai_settings.get_embedding_provider() == "cohere"

    def test_chat_provider_env_overrides_ai_provider(self, db_settings_patch, monkeypatch):
        # CHAT_PROVIDER beats AI_PROVIDER/autodetect when the DB is empty.
        monkeypatch.delenv("AI_PROVIDER", raising=False)
        monkeypatch.setenv("OPENAI_API_KEY", "sk-something")  # would autodetect openai
        monkeypatch.setenv("CHAT_PROVIDER", "anthropic")
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_provider() == "anthropic"

    def test_db_wins_over_chat_provider_env(self, db_settings_patch, monkeypatch):
        monkeypatch.setenv("CHAT_PROVIDER", "anthropic")
        db_settings_patch.return_value = {"chat_provider": "ollama"}
        assert ai_settings.get_chat_provider() == "ollama"

    def test_role_env_split_chat_vs_embedding(self, db_settings_patch, monkeypatch):
        # The heterogeneous config — Anthropic chat + OpenAI embeddings —
        # configurable from env alone (no homescreen).
        monkeypatch.delenv("AI_PROVIDER", raising=False)
        monkeypatch.setenv("CHAT_PROVIDER", "anthropic")
        monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
        db_settings_patch.return_value = {}
        assert ai_settings.get_chat_provider() == "anthropic"
        assert ai_settings.get_embedding_provider() == "openai"


class TestFactoryDispatch:
    """The factory must return the right provider class for every catalog provider."""

    @pytest.mark.parametrize("provider_name", [
        "openai",
        "azure-openai",
        "ollama",
        "anthropic",
        "gemini",
        "cohere",
    ])
    def test_create_provider_for_supported(self, provider_name):
        instance = _create_provider_for(provider_name, api_key="test-key")
        assert instance is not None
        assert instance.provider_name == provider_name

    def test_create_provider_for_unsupported(self):
        with pytest.raises(ValueError):
            _create_provider_for("not-a-provider")

    def test_case_insensitive_provider_name(self):
        instance = _create_provider_for("Ollama")
        assert instance.provider_name == "ollama"


class TestApiKeyLookup:
    """``get_api_key_for_provider()`` pulls from DB first, then env."""

    def test_db_api_key_wins(self, db_settings_patch, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "env-key")
        db_settings_patch.return_value = {"openai_api_key": "db-key"}
        assert ai_settings.get_api_key_for_provider("openai") == "db-key"

    def test_env_api_key_fallback(self, db_settings_patch, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "env-key")
        db_settings_patch.return_value = {}
        assert ai_settings.get_api_key_for_provider("openai") == "env-key"

    def test_unknown_provider_returns_none(self, db_settings_patch):
        db_settings_patch.return_value = {}
        assert ai_settings.get_api_key_for_provider("mystery-inc") is None


class TestCallSitesUseDynamicModel:
    """Every chat call site must route through ``get_chat_model()`` so the
    user's dropdown choice is honoured. This is a static check against the
    known call sites captured in the ADR — if a new one lands that hard-codes
    a model name, this test will flag it for review.
    """

    CALL_SITES = [
        "processing_server/utils/topics.py",
        "processing_server/utils/topics_topdown.py",
        "processing_server/utils/date.py",
        "processing_server/utils/caption_enrichment.py",
        "app_server/main.py",
        "app_server/format/fields.py",
        "app_server/convergence.py",
    ]

    def test_every_call_site_imports_get_chat_model(self):
        import pathlib

        repo_root = pathlib.Path(__file__).resolve().parents[1]
        offenders = []
        for rel in self.CALL_SITES:
            path = repo_root / rel
            if not path.exists():
                continue
            src = path.read_text(encoding="utf-8", errors="ignore")
            # Either imports get_chat_model from ai_client, or uses get_chat_client()
            # (which defers model naming to the caller but still lets the user swap).
            if "get_chat_model" not in src and "get_chat_client" not in src:
                offenders.append(rel)
        assert not offenders, (
            "These call sites don't use the dynamic chat-model resolver, "
            "so switching models in AI Settings won't affect them: "
            f"{offenders}"
        )
