"""Tests for ``shared.ai_client.embedding_registry``.

The registry is the source of truth for the curated embedding models that the
AI Settings modal exposes to users. These tests lock in:

- every user-facing model is present and resolvable;
- ``resolve_provider_and_model`` honours the Ollama-first fallback chain;
- the shape returned by ``registry_as_json`` matches what the client consumes
  via ``GET /embedding-models``.

No network access — the registry is a pure in-memory data structure.
"""

from __future__ import annotations

import pytest

from shared.ai_client import embedding_registry as reg


EXPECTED_IDS = {
    "nomic-embed-text",
    "all-minilm",
    "openai-text-embedding-3-large",
    "f2llm-v2-14b",
    "qwen3-embedding-8b",
    "octen-embeddings-8b",
    # Joint-space (text + image) vision embedders
    "nomic-embed-vision-v1.5",
    "clip-vit-base-patch32",
    "clip-vit-large-patch14",
    "siglip2-base-patch16-224",
    "siglip2-large-patch16-256",
}


def test_registry_contains_all_requested_models():
    """The six user-requested models must all be registered."""
    ids = {m.id for m in reg.list_models()}
    assert EXPECTED_IDS.issubset(ids), (
        f"Missing model ids: {EXPECTED_IDS - ids}"
    )


def test_every_spec_has_required_metadata():
    """Each spec must be wired with enough metadata for the UI to render."""
    for model in reg.list_models():
        assert model.display_name, model.id
        assert model.description, model.id
        assert model.primary_provider, model.id
        # Provider routing must actually point at a real model name for the
        # primary provider. Fallbacks may or may not map (e.g. a hosted-only
        # model has no Ollama mapping).
        assert model.primary_provider in model.provider_models, (
            f"{model.id}: primary_provider {model.primary_provider} has no "
            f"entry in provider_models"
        )
        for fb in model.fallbacks:
            # Fallbacks listed but missing a provider_models entry are a bug.
            assert fb in model.provider_models, (
                f"{model.id}: fallback {fb!r} missing provider_models entry"
            )


def test_get_model_by_id_round_trips():
    for model in reg.list_models():
        assert reg.get_model(model.id) is model


def test_get_model_returns_none_for_unknown():
    assert reg.get_model("does-not-exist") is None


# ── Provider routing ─────────────────────────────────────────────────────────


class TestResolveProviderAndModel:
    """The resolver is what the UI / backend use to pick a provider."""

    def test_nomic_prefers_ollama_over_huggingface(self):
        """Ollama-first: when both are available, pick Ollama."""
        r = reg.resolve_provider_and_model(
            "nomic-embed-text",
            available_providers=["openai", "ollama", "huggingface"],
        )
        assert r == {"provider": "ollama", "model": "nomic-embed-text"}

    def test_nomic_falls_back_to_huggingface_when_no_ollama(self):
        r = reg.resolve_provider_and_model(
            "nomic-embed-text",
            available_providers=["huggingface"],
        )
        assert r == {
            "provider": "huggingface",
            "model": "nomic-ai/nomic-embed-text-v1.5",
        }

    def test_qwen3_prefers_ollama(self):
        """Qwen3 is listed as Ollama-first per the registry spec."""
        r = reg.resolve_provider_and_model(
            "qwen3-embedding-8b",
            available_providers=["openai", "ollama", "huggingface"],
        )
        assert r["provider"] == "ollama"

    def test_f2llm_routes_to_huggingface_only(self):
        """F2LLM is a HuggingFace-only model — no Ollama fallback exists."""
        r = reg.resolve_provider_and_model(
            "f2llm-v2-14b",
            available_providers=["ollama", "huggingface"],
        )
        assert r == {
            "provider": "huggingface",
            "model": "ByteDance-Seed/F2LLM-v2-14B",
        }

    def test_f2llm_unavailable_without_huggingface(self):
        """No HF credentials → no resolution, no silent wrong provider."""
        assert (
            reg.resolve_provider_and_model(
                "f2llm-v2-14b",
                available_providers=["ollama"],
            )
            is None
        )

    def test_openai_3_large_routes_to_openai(self):
        r = reg.resolve_provider_and_model(
            "openai-text-embedding-3-large",
            available_providers=["openai"],
        )
        assert r == {"provider": "openai", "model": "text-embedding-3-large"}

    def test_unknown_model_returns_none(self):
        assert (
            reg.resolve_provider_and_model(
                "totally-made-up-model",
                available_providers=["ollama", "openai"],
            )
            is None
        )

    def test_none_available_providers_resolves_primary(self):
        """When ``available_providers`` is None (e.g. docs contexts), the
        primary provider is returned without filtering."""
        r = reg.resolve_provider_and_model("nomic-embed-text", available_providers=None)
        assert r == {"provider": "ollama", "model": "nomic-embed-text"}


# ── JSON serialisation for the /embedding-models endpoint ────────────────────


class TestRegistryAsJson:
    """The JSON shape is part of the client contract — don't break it."""

    def test_keys_present_for_each_entry(self):
        data = reg.registry_as_json()
        assert len(data) == len(reg.list_models())
        required = {
            "id",
            "display_name",
            "description",
            "primary_provider",
            "fallbacks",
            "provider_models",
            "dimensions",
            "context_length",
            "tags",
            "mteb_note",
            "install_hint",
            "supports_multimodal",
            "joint_space",
            "vision_provider",
        }
        for entry in data:
            missing = required - entry.keys()
            assert not missing, f"{entry['id']} missing: {missing}"

    def test_provider_models_are_strings(self):
        for entry in reg.registry_as_json():
            for provider, model_name in entry["provider_models"].items():
                assert isinstance(provider, str) and provider
                assert isinstance(model_name, str) and model_name


# ── Joint-space (CLIP / SigLIP2 / Nomic-Vision) entries ──────────────────────


class TestJointSpaceEntries:
    """Joint-space models embed text + images into one vector space and so
    must declare both ``joint_space=True`` and a ``vision_provider``."""

    JOINT_SPACE_IDS = {
        "nomic-embed-vision-v1.5",
        "clip-vit-base-patch32",
        "clip-vit-large-patch14",
        "siglip2-base-patch16-224",
        "siglip2-large-patch16-256",
    }

    def test_all_joint_space_models_are_flagged(self):
        for spec in reg.list_models():
            if spec.id in self.JOINT_SPACE_IDS:
                assert spec.joint_space is True, f"{spec.id} should be joint_space"
                assert spec.supports_multimodal is True, (
                    f"{spec.id} joint-space implies supports_multimodal"
                )

    def test_clip_models_route_to_clip_vision_provider(self):
        for spec in reg.list_models():
            if spec.id.startswith("clip-"):
                assert spec.vision_provider == "clip", spec.id

    def test_siglip2_models_route_to_siglip2_vision_provider(self):
        for spec in reg.list_models():
            if spec.id.startswith("siglip2-"):
                assert spec.vision_provider == "siglip2", spec.id

    def test_find_joint_space_spec_resolves_clip_b32(self):
        spec = reg.find_joint_space_spec(
            "huggingface", "openai/clip-vit-base-patch32"
        )
        assert spec is not None
        assert spec.id == "clip-vit-base-patch32"
        assert spec.vision_provider == "clip"

    def test_find_joint_space_spec_resolves_siglip2_base(self):
        spec = reg.find_joint_space_spec(
            "huggingface", "google/siglip2-base-patch16-224"
        )
        assert spec is not None
        assert spec.vision_provider == "siglip2"

    def test_find_joint_space_spec_misses_text_only_model(self):
        """Plain text embedders must not match the joint-space lookup."""
        assert (
            reg.find_joint_space_spec("openai", "text-embedding-3-large") is None
        )
        assert (
            reg.find_joint_space_spec("ollama", "nomic-embed-text") is None
        )
