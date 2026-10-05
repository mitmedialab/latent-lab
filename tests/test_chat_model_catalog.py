"""Tests for the curated chat-model catalog.

The catalog is the single source of truth for which chat models the UI
exposes. These tests guard the four user-facing models and the startup
pre-pull list that keeps them installed in the Ollama container.
"""

from __future__ import annotations

import pytest

from shared.ai_client.model_catalog import (
    CHAT_MODEL_CATALOG,
    ChatModelEntry,
    catalog_as_dicts,
    find_entry_for_model_name,
    get_catalog,
    get_entry,
    ollama_models_to_preload,
)


EXPECTED_IDS = {"llama-3.1-8b", "gemma3-1b", "gpt-4o-mini", "mistral-7b"}


class TestCatalogContents:
    def test_catalog_contains_requested_models(self) -> None:
        ids = {e.id for e in CHAT_MODEL_CATALOG}
        missing = EXPECTED_IDS - ids
        assert not missing, f"catalog missing: {missing}"

    def test_get_catalog_returns_copy(self) -> None:
        a = get_catalog()
        b = get_catalog()
        assert a == b
        a.clear()
        # Mutating the returned list must not drain the module-level catalog.
        assert len(get_catalog()) == len(CHAT_MODEL_CATALOG)

    @pytest.mark.parametrize("model_id", sorted(EXPECTED_IDS))
    def test_every_requested_model_has_a_provider_mapping(self, model_id: str) -> None:
        entry = get_entry(model_id)
        assert entry is not None, f"{model_id} missing from catalog"
        assert entry.providers(), f"{model_id} has no usable providers"
        # The primary provider must be able to serve the model.
        assert entry.model_name_for(entry.primary_provider), (
            f"{model_id}: primary_provider={entry.primary_provider} has no model name"
        )

    def test_llama_has_correct_ollama_tag(self) -> None:
        entry = get_entry("llama-3.1-8b")
        assert entry is not None
        assert entry.ollama_name == "llama3.1:8b"
        assert entry.primary_provider == "ollama"

    def test_gemma_has_correct_ollama_tag(self) -> None:
        entry = get_entry("gemma3-1b")
        assert entry is not None
        assert entry.ollama_name == "gemma3:1b"
        assert entry.primary_provider == "ollama"

    def test_mistral_has_correct_ollama_tag(self) -> None:
        entry = get_entry("mistral-7b")
        assert entry is not None
        assert entry.ollama_name == "mistral:7b"
        assert entry.primary_provider == "ollama"

    def test_gpt4o_mini_is_hosted_only(self) -> None:
        entry = get_entry("gpt-4o-mini")
        assert entry is not None
        assert entry.primary_provider == "openai"
        assert entry.openai_name == "gpt-4o-mini"
        # No local Ollama option for gpt-4o-mini.
        assert entry.ollama_name is None
        assert entry.model_name_for("ollama") is None
        # Azure is listed as a fallback since it serves the same model name.
        assert "azure-openai" in entry.providers()


class TestReverseLookup:
    def test_find_by_ollama_tag(self) -> None:
        entry = find_entry_for_model_name("ollama", "llama3.1:8b")
        assert entry is not None and entry.id == "llama-3.1-8b"

    def test_find_by_openai_name(self) -> None:
        entry = find_entry_for_model_name("openai", "gpt-4o-mini")
        assert entry is not None and entry.id == "gpt-4o-mini"

    def test_unknown_model_returns_none(self) -> None:
        assert find_entry_for_model_name("ollama", "definitely-not-a-model") is None
        assert find_entry_for_model_name("openai", "gpt-99") is None

    def test_empty_inputs(self) -> None:
        assert find_entry_for_model_name("ollama", "") is None
        assert get_entry("") is None


class TestSerialisation:
    def test_catalog_as_dicts_is_json_safe(self) -> None:
        import json

        dicts = catalog_as_dicts()
        # round-trip through json to make sure nothing non-serialisable slipped in
        json.dumps(dicts)
        assert {d["id"] for d in dicts} >= EXPECTED_IDS

    def test_catalog_as_dicts_shape(self) -> None:
        dicts = catalog_as_dicts()
        required_keys = {
            "id", "display_name", "family", "size", "primary_provider",
            "providers", "ollama_name", "openai_name", "azure_deployment_hint",
            "hf_reference", "description",
        }
        for d in dicts:
            assert required_keys <= set(d.keys())


class TestPreloadList:
    def test_preload_list_matches_ollama_entries(self) -> None:
        expected = [e.ollama_name for e in CHAT_MODEL_CATALOG if e.ollama_name]
        assert ollama_models_to_preload() == expected

    def test_preload_list_is_non_empty(self) -> None:
        # The whole point of the catalog is to ship local-first defaults.
        assert ollama_models_to_preload(), "no Ollama models in catalog"

    def test_preload_list_contains_three_user_requested_models(self) -> None:
        assert "llama3.1:8b" in ollama_models_to_preload()
        assert "gemma3:1b" in ollama_models_to_preload()
        assert "mistral:7b" in ollama_models_to_preload()


class TestProviderDispatch:
    """The provider ordering doubles as a fallback plan."""

    def test_ollama_first_for_open_source_models(self) -> None:
        for model_id in ("llama-3.1-8b", "gemma3-1b", "mistral-7b"):
            entry = get_entry(model_id)
            assert entry is not None
            assert entry.providers()[0] == "ollama"

    def test_providers_list_is_unique(self) -> None:
        for entry in CHAT_MODEL_CATALOG:
            providers = entry.providers()
            assert len(providers) == len(set(providers))

    def test_providers_list_only_contains_servable_providers(self) -> None:
        for entry in CHAT_MODEL_CATALOG:
            for p in entry.providers():
                assert entry.model_name_for(p), (
                    f"{entry.id}: listed provider {p} cannot serve this model"
                )
