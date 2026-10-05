"""Curated catalog of vision-language models (VLMs) used for image captioning.

LatentLab's "caption + text embed" pipeline runs an image through a VLM to
produce a short description, then embeds that description with the configured
text embedding model. The VLM choice matters for caption quality but is
independent of the embedding model — every text embedder benefits from a
better caption.

This catalog lists the VLMs we recommend out of the box so the UI can show
them as suggestions even before the user has pulled them locally. It mirrors
the structure of ``model_catalog.py`` (chat models) and feeds the
``/vlm-models/catalog`` endpoint.

Adding a new VLM
----------------
- Pick a stable ``id``.
- Set ``ollama_name`` to the exact tag the user would ``ollama pull``.
- Keep ``description`` short — it lands in a tooltip.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class VLMEntry:
    """One curated vision-language model (image captioner)."""

    id: str
    display_name: str
    family: str
    size: str
    primary_provider: str           # "ollama" | "openai" | …
    ollama_name: Optional[str] = None
    openai_name: Optional[str] = None
    hf_reference: Optional[str] = None
    fallback_providers: List[str] = field(default_factory=list)
    description: str = ""

    def model_name_for(self, provider: str) -> Optional[str]:
        if provider == "ollama":
            return self.ollama_name
        if provider in ("openai", "azure-openai"):
            return self.openai_name
        return None

    def providers(self) -> List[str]:
        order = [self.primary_provider, *self.fallback_providers]
        seen, out = set(), []
        for p in order:
            if p in seen or self.model_name_for(p) is None:
                continue
            seen.add(p)
            out.append(p)
        return out


# Order here is the order the UI presents them.
VLM_CATALOG: List[VLMEntry] = [
    # ─── LLaVA family — purpose-built captioners ────────────────────────
    # LLaVA is a vision-language model (CLIP visual encoder + Vicuna/Llama
    # decoder). It's a *captioner*, not an embedder — embeddings extracted
    # from its hidden states do not share a space with any text encoder.
    # We register it here so users can pick it under "VLM Model (Image
    # Captioning)" alongside Ollama's other vision-capable chat models.
    VLMEntry(
        id="llava-7b",
        display_name="LLaVA 1.5 7B (local)",
        family="llava",
        size="7B",
        primary_provider="ollama",
        ollama_name="llava:7b",
        hf_reference="liuhaotian/llava-v1.5-7b",
        description=(
            "LLaVA 1.5 7B — solid baseline image captioner. Good speed/quality "
            "tradeoff on a workstation with a recent GPU. ~4.7 GB."
        ),
    ),
    VLMEntry(
        id="llava-13b",
        display_name="LLaVA 1.5 13B (local)",
        family="llava",
        size="13B",
        primary_provider="ollama",
        ollama_name="llava:13b",
        hf_reference="liuhaotian/llava-v1.5-13b",
        description=(
            "LLaVA 1.5 13B — higher-quality captions than the 7B at the cost "
            "of more VRAM (~8 GB). Recommended when caption fidelity matters."
        ),
    ),
    VLMEntry(
        id="llava-llama3",
        display_name="LLaVA-Llama-3 8B (local)",
        family="llava",
        size="8B",
        primary_provider="ollama",
        ollama_name="llava-llama3:8b",
        hf_reference="xtuner/llava-llama-3-8b-v1_1-transformers",
        description=(
            "LLaVA built on Llama 3 8B. Sharper instruction following and "
            "noticeably better caption phrasing than the original LLaVA 1.5."
        ),
    ),
    # ─── Other recommended captioners ───────────────────────────────────
    VLMEntry(
        id="llama3.2-vision-11b",
        display_name="Llama 3.2 Vision 11B (local)",
        family="llama",
        size="11B",
        primary_provider="ollama",
        ollama_name="llama3.2-vision:11b",
        hf_reference="meta-llama/Llama-3.2-11B-Vision-Instruct",
        description=(
            "Meta's first multimodal Llama. Strong general-purpose captioner; "
            "needs ~8 GB VRAM."
        ),
    ),
    VLMEntry(
        id="gpt-4o-mini-vision",
        display_name="GPT-4o mini (hosted)",
        family="gpt",
        size="hosted",
        primary_provider="openai",
        openai_name="gpt-4o-mini",
        fallback_providers=["azure-openai"],
        description=(
            "OpenAI GPT-4o mini, used as a captioner via image inputs. Best "
            "caption quality in this catalog but hosted — sends image bytes "
            "to OpenAI / Azure."
        ),
    ),
]


def get_catalog() -> List[VLMEntry]:
    return list(VLM_CATALOG)


def get_entry(model_id: str) -> Optional[VLMEntry]:
    for entry in VLM_CATALOG:
        if entry.id == model_id:
            return entry
    return None


def find_entry_for_model_name(provider: str, model_name: str) -> Optional[VLMEntry]:
    if not model_name:
        return None
    for entry in VLM_CATALOG:
        if entry.model_name_for(provider) == model_name:
            return entry
    return None


def catalog_as_dicts() -> List[Dict[str, object]]:
    out: List[Dict[str, object]] = []
    for entry in VLM_CATALOG:
        out.append({
            "id": entry.id,
            "display_name": entry.display_name,
            "family": entry.family,
            "size": entry.size,
            "primary_provider": entry.primary_provider,
            "providers": entry.providers(),
            "ollama_name": entry.ollama_name,
            "openai_name": entry.openai_name,
            "hf_reference": entry.hf_reference,
            "description": entry.description,
        })
    return out


def ollama_tags() -> List[str]:
    """Ollama tags for every catalog entry that has an Ollama option."""
    return [e.ollama_name for e in VLM_CATALOG if e.ollama_name]
