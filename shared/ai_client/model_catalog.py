"""Canonical catalog of recommended chat models.

This module is the single source of truth for which chat models LatentLab
officially supports out-of-the-box. Both the backend and the client UI consume
this catalog so a new recommended model only has to be added in one place.

Design notes
------------
- We prefer Ollama (local) for every open-source model. Ollama can serve
  HuggingFace GGUF weights directly via the ``hf.co/<repo>`` pull syntax, so
  "HuggingFace support" does not require a dedicated provider — see
  ``hf_reference`` below and ``docs/chat-models.md``.
- ``fallback_providers`` lists hosted alternatives, in preference order, that
  the app will accept when the user cannot (or does not want to) run Ollama.
- ``gpt-4o-mini`` is hosted-only (OpenAI / Azure OpenAI); no Ollama option.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class ChatModelEntry:
    """One curated chat model the UI exposes to end users."""

    id: str
    display_name: str
    family: str
    size: str
    primary_provider: str
    ollama_name: Optional[str] = None
    openai_name: Optional[str] = None
    azure_deployment_hint: Optional[str] = None
    hf_reference: Optional[str] = None
    fallback_providers: List[str] = field(default_factory=list)
    description: str = ""

    def model_name_for(self, provider: str) -> Optional[str]:
        """Return the model identifier to pass to ``chat_completion`` for
        the given provider, or ``None`` if this model is not available there.
        """
        if provider == "ollama":
            return self.ollama_name
        if provider in ("openai", "azure-openai"):
            return self.openai_name
        return None

    def providers(self) -> List[str]:
        """Providers (in preference order) that can serve this model."""
        order = [self.primary_provider, *self.fallback_providers]
        # de-dupe while preserving order
        seen = set()
        out: List[str] = []
        for p in order:
            if p in seen:
                continue
            if self.model_name_for(p) is None:
                continue
            seen.add(p)
            out.append(p)
        return out


# Canonical catalog. Order here is the order we present in the UI.
CHAT_MODEL_CATALOG: List[ChatModelEntry] = [
    ChatModelEntry(
        id="llama-3.1-8b",
        display_name="Llama 3.1 8B",
        family="llama",
        size="8B",
        primary_provider="ollama",
        ollama_name="llama3.1:8b",
        hf_reference="meta-llama/Meta-Llama-3.1-8B-Instruct",
        fallback_providers=[],
        description=(
            "Meta Llama 3.1 8B instruction-tuned. Balanced quality and speed; "
            "good default for topic labeling on a workstation with a recent GPU."
        ),
    ),
    ChatModelEntry(
        id="gemma3-1b",
        display_name="Gemma 3 1B",
        family="gemma",
        size="1B",
        primary_provider="ollama",
        ollama_name="gemma3:1b",
        hf_reference="google/gemma-3-1b-it",
        fallback_providers=[],
        description=(
            "Google Gemma 3 1B instruction-tuned. Tiny and fast — ideal for "
            "laptops or CPU-only machines where throughput matters more than "
            "nuance."
        ),
    ),
    ChatModelEntry(
        id="gpt-4o-mini",
        display_name="GPT-4o mini",
        family="gpt",
        size="hosted",
        primary_provider="openai",
        openai_name="gpt-4o-mini",
        azure_deployment_hint="gpt-4o-mini",
        fallback_providers=["azure-openai"],
        description=(
            "OpenAI GPT-4o mini. Hosted; best label quality in the catalog "
            "but requires an API key and sends data to OpenAI / Azure."
        ),
    ),
    ChatModelEntry(
        id="mistral-7b",
        display_name="Mistral 7B",
        family="mistral",
        size="7B",
        primary_provider="ollama",
        ollama_name="mistral:7b",
        hf_reference="mistralai/Mistral-7B-Instruct-v0.3",
        fallback_providers=[],
        description=(
            "Mistral 7B Instruct. Strong general-purpose open model; slightly "
            "heavier than Llama 3.1 8B on CPU but often punchier at labeling."
        ),
    ),
]


def get_catalog() -> List[ChatModelEntry]:
    """Return the curated chat-model catalog."""
    return list(CHAT_MODEL_CATALOG)


def get_entry(model_id: str) -> Optional[ChatModelEntry]:
    """Look up a catalog entry by its stable ``id``."""
    for entry in CHAT_MODEL_CATALOG:
        if entry.id == model_id:
            return entry
    return None


def find_entry_for_model_name(provider: str, model_name: str) -> Optional[ChatModelEntry]:
    """Reverse-lookup a catalog entry given the provider-specific model name
    the user currently has configured (e.g. ``llama3.1:8b`` → the Llama entry).
    """
    if not model_name:
        return None
    for entry in CHAT_MODEL_CATALOG:
        if entry.model_name_for(provider) == model_name:
            return entry
    return None


def catalog_as_dicts() -> List[Dict[str, object]]:
    """Serialize the catalog for the JSON API / client UI."""
    out: List[Dict[str, object]] = []
    for entry in CHAT_MODEL_CATALOG:
        out.append(
            {
                "id": entry.id,
                "display_name": entry.display_name,
                "family": entry.family,
                "size": entry.size,
                "primary_provider": entry.primary_provider,
                "providers": entry.providers(),
                "ollama_name": entry.ollama_name,
                "openai_name": entry.openai_name,
                "azure_deployment_hint": entry.azure_deployment_hint,
                "hf_reference": entry.hf_reference,
                "description": entry.description,
            }
        )
    return out


def ollama_models_to_preload() -> List[str]:
    """Ollama tags for every catalog entry that has an Ollama option.

    Consumed by ``ollama/startup.sh`` to pre-pull the curated set so the UI
    never shows a "model not installed" dead-end for a recommended model.
    """
    return [entry.ollama_name for entry in CHAT_MODEL_CATALOG if entry.ollama_name]
