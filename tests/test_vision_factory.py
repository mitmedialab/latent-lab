"""Tests for ``shared.vision_client.factory``.

The factory selects a vision provider based on ``VISION_PROVIDER``. We
verify the dispatch table is correct (Ollama / CLIP / SigLIP2) and that
joint-space providers are detectable via ``is_joint_space_provider``.

CLIP and SigLIP2 instantiation is skipped when ``transformers`` / ``torch``
aren't importable in the test environment — those two libraries are pinned
in ``processing_server/pyproject.toml`` for production use.
"""

from __future__ import annotations

import importlib

import pytest

from shared.vision_client import factory
from shared.vision_client.providers.base import BaseVisionProvider
from shared.vision_client.providers.ollama_vision_provider import OllamaVisionProvider


_HF_AVAILABLE = (
    importlib.util.find_spec("transformers") is not None
    and importlib.util.find_spec("torch") is not None
)


def test_default_provider_is_ollama(monkeypatch):
    monkeypatch.delenv("VISION_PROVIDER", raising=False)
    p = factory.get_vision_client()
    assert isinstance(p, OllamaVisionProvider)
    assert p.provider_name == "ollama"


def test_unsupported_provider_raises(monkeypatch):
    monkeypatch.setenv("VISION_PROVIDER", "definitely-not-a-provider")
    with pytest.raises(ValueError, match="Unsupported vision provider"):
        factory.get_vision_client()


def test_supported_providers_listed():
    assert "ollama" in factory.SUPPORTED_PROVIDERS
    assert "clip" in factory.SUPPORTED_PROVIDERS
    assert "siglip2" in factory.SUPPORTED_PROVIDERS


def test_is_joint_space_provider_true_for_clip(monkeypatch):
    monkeypatch.setenv("VISION_PROVIDER", "clip")
    assert factory.VisionProviderFactory.is_joint_space_provider() is True


def test_is_joint_space_provider_true_for_siglip2(monkeypatch):
    monkeypatch.setenv("VISION_PROVIDER", "siglip2")
    assert factory.VisionProviderFactory.is_joint_space_provider() is True


def test_is_joint_space_provider_false_for_ollama(monkeypatch):
    monkeypatch.setenv("VISION_PROVIDER", "ollama")
    assert factory.VisionProviderFactory.is_joint_space_provider() is False


# ── Capability flags on the base class ──────────────────────────────────────


def test_base_provider_does_not_claim_text_embedding():
    """Default provider must not pretend to be joint-space."""
    p = OllamaVisionProvider()
    assert p.supports_text_embedding() is False


def test_base_text_embedding_raises_not_implemented():
    p = OllamaVisionProvider()
    with pytest.raises(NotImplementedError):
        p.text_embedding("hello", model="any")


# ── CLIP / SigLIP2 instantiation ────────────────────────────────────────────


@pytest.mark.skipif(not _HF_AVAILABLE, reason="torch/transformers not installed")
def test_clip_provider_instantiates(monkeypatch):
    monkeypatch.setenv("VISION_PROVIDER", "clip")
    p = factory.get_vision_client()
    assert isinstance(p, BaseVisionProvider)
    assert p.provider_name == "clip"
    assert p.supports_text_embedding() is True
    # default_model should resolve when no env override is set.
    monkeypatch.delenv("VISION_EMBEDDING_MODEL", raising=False)
    assert p.get_vision_embedding_model().startswith("openai/clip-vit-")


@pytest.mark.skipif(not _HF_AVAILABLE, reason="torch/transformers not installed")
def test_siglip2_provider_instantiates(monkeypatch):
    monkeypatch.setenv("VISION_PROVIDER", "siglip2")
    p = factory.get_vision_client()
    assert isinstance(p, BaseVisionProvider)
    assert p.provider_name == "siglip2"
    assert p.supports_text_embedding() is True
    monkeypatch.delenv("VISION_EMBEDDING_MODEL", raising=False)
    assert "siglip2" in p.get_vision_embedding_model()
