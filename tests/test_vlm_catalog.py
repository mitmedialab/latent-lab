"""Tests for ``shared.ai_client.vlm_catalog``.

The VLM catalog is the single source of truth for the recommended image
captioners surfaced under "VLM Model (Image Captioning)" in AI Settings.
These tests lock in the entries we promise users (LLaVA family, Llama 3.2
Vision, GPT-4o mini hosted) and the JSON shape served by
``GET /vlm-models/catalog``.

No network access — the catalog is a pure in-memory data structure.
"""

from __future__ import annotations

from shared.ai_client import vlm_catalog as cat


EXPECTED_IDS = {
    "llava-7b",
    "llava-13b",
    "llava-llama3",
    "llama3.2-vision-11b",
    "gpt-4o-mini-vision",
}


def test_catalog_contains_llava_variants_and_alternates():
    ids = {e.id for e in cat.get_catalog()}
    assert EXPECTED_IDS.issubset(ids), f"Missing VLM ids: {EXPECTED_IDS - ids}"


def test_every_entry_has_required_metadata():
    for entry in cat.get_catalog():
        assert entry.display_name, entry.id
        assert entry.primary_provider, entry.id
        # Ollama-primary entries must declare an ollama_name; hosted-primary
        # entries (gpt-4o-mini-vision) must declare an openai_name.
        if entry.primary_provider == "ollama":
            assert entry.ollama_name, entry.id
        if entry.primary_provider == "openai":
            assert entry.openai_name, entry.id


def test_get_entry_round_trips():
    for entry in cat.get_catalog():
        assert cat.get_entry(entry.id) is entry


def test_find_entry_for_model_name_returns_llava_7b():
    found = cat.find_entry_for_model_name("ollama", "llava:7b")
    assert found is not None
    assert found.id == "llava-7b"


def test_find_entry_for_model_name_returns_none_for_unknown_tag():
    assert cat.find_entry_for_model_name("ollama", "totally-unknown:1b") is None


def test_ollama_tags_lists_only_ollama_models():
    tags = cat.ollama_tags()
    # Hosted-only entries (gpt-4o-mini) must not leak into the Ollama tag list.
    assert "gpt-4o-mini" not in tags
    assert "llava:7b" in tags
    assert "llava:13b" in tags


class TestCatalogAsDicts:
    """The JSON shape is part of the client contract — don't break it."""

    REQUIRED_KEYS = {
        "id",
        "display_name",
        "family",
        "size",
        "primary_provider",
        "providers",
        "ollama_name",
        "openai_name",
        "hf_reference",
        "description",
    }

    def test_keys_present_for_each_entry(self):
        data = cat.catalog_as_dicts()
        assert len(data) == len(cat.get_catalog())
        for entry in data:
            missing = self.REQUIRED_KEYS - entry.keys()
            assert not missing, f"{entry['id']} missing: {missing}"

    def test_providers_field_is_a_list(self):
        for entry in cat.catalog_as_dicts():
            assert isinstance(entry["providers"], list)
            assert all(isinstance(p, str) for p in entry["providers"])
