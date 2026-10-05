"""Central registry of supported embedding models.

Every embedding model that LatentLab ships a first-class selector for lives
here with enough metadata to:

- tell the client which provider to call (``primary_provider``) and which
  alternative to fall back to (``fallbacks``);
- show the model in the AI Settings modal (``display_name``, ``description``,
  ``mteb_note``);
- warn before a user switches a dataset's embedding model (``dimensions``,
  ``context_length``);
- document how to get each model running (``install_hint``).

The registry is intentionally explicit rather than discovered dynamically
from Ollama / HuggingFace — it is the curated list we surface in the UI.
Users can still type in any model name manually; the registry is the set we
actively support and test.

Priority order for ``fallbacks`` is: Ollama first (cheapest, local, already
wired in), then HuggingFace (hosted, good for large MTEB leaders), then
OpenAI/Cohere (paid hosted with best SLAs).
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class EmbeddingModelSpec:
    """Metadata for a single embedding model we support."""

    # ── identity ──
    id: str                        # stable key used by the UI / settings
    display_name: str              # user-facing label
    description: str               # one-liner for tooltips / docs

    # ── routing ──
    # Provider name used when the user has *only* checked the "default"
    # routing for this model. ``fallbacks`` is the ordered list tried if the
    # primary is not configured (e.g. Ollama not installed → fall back to HF).
    primary_provider: str          # "ollama" | "openai" | "huggingface" | "cohere" | …
    fallbacks: List[str] = field(default_factory=list)

    # Provider-specific model names. Keyed by provider id. The value is the
    # exact string the provider expects (Ollama tag, HF repo, OpenAI model).
    provider_models: Dict[str, str] = field(default_factory=dict)

    # ── vector-space info ──
    dimensions: Optional[int] = None          # output dim; ``None`` if configurable
    context_length: Optional[int] = None      # max input tokens

    # ── display ──
    tags: List[str] = field(default_factory=list)    # e.g. ["mteb-clustering-leader"]
    mteb_note: Optional[str] = None                  # short MTEB-leaderboard line
    install_hint: Optional[str] = None               # how to make it work

    # ── capability hints ──
    supports_multimodal: bool = False   # True for models that embed text+image jointly

    # True for *joint-space* vision providers (CLIP, SigLIP2, Nomic Vision +
    # Nomic Text pair) where the same model emits both modalities into one
    # shared vector space. The processing pipeline detects this and routes
    # text items through the vision provider's text encoder instead of the
    # configured text embedder, so the dataset stays single-space.
    joint_space: bool = False

    # Optional: vision_client provider name to use when this entry is
    # selected (e.g. "clip", "siglip2"). When set, the pipeline will spin up
    # this vision provider instead of relying on the default VISION_PROVIDER
    # env var.
    vision_provider: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ─────────────────────────────────────────────────────────────────────────────
# The curated set of embedding models LatentLab officially supports.
#
# Adding a new model? Update this list **and** add a routing test to
# tests/test_embedding_registry.py so the UI + backend stay in sync.
# ─────────────────────────────────────────────────────────────────────────────

EMBEDDING_MODELS: List[EmbeddingModelSpec] = [
    EmbeddingModelSpec(
        id="nomic-embed-text",
        display_name="Nomic Embed Text (local)",
        description=(
            "Fast, open-weight 768-dim text embedder with a 8K context. "
            "Pairs with nomic-embed-vision in the same vector space for "
            "vision embedding. Runs entirely on-device via Ollama."
        ),
        primary_provider="ollama",
        fallbacks=["huggingface"],
        provider_models={
            "ollama": "nomic-embed-text",
            "huggingface": "nomic-ai/nomic-embed-text-v1.5",
        },
        dimensions=768,
        context_length=8192,
        tags=["local", "open-weight", "multimodal-pair"],
        mteb_note="Strong generalist baseline; MTEB ~62 avg.",
        install_hint=(
            "`ollama pull nomic-embed-text` (bundled automatically when running "
            "`make run dev` or `make run electron-dev`)."
        ),
    ),
    EmbeddingModelSpec(
        id="all-minilm",
        display_name="all-MiniLM (small)",
        description=(
            "Tiny 384-dim sentence encoder — a go-to small model for "
            "lightweight clustering and quick experiments. Under 100 MB, "
            "runs in real time on CPU."
        ),
        primary_provider="ollama",
        fallbacks=["huggingface"],
        provider_models={
            "ollama": "all-minilm:l6-v2",
            "huggingface": "sentence-transformers/all-MiniLM-L6-v2",
        },
        dimensions=384,
        context_length=512,
        tags=["local", "open-weight", "small"],
        mteb_note="Lightweight baseline; MTEB ~57 avg, but 10× smaller than leaders.",
        install_hint="`ollama pull all-minilm:l6-v2`  (≈23 MB)",
    ),
    EmbeddingModelSpec(
        id="openai-text-embedding-3-large",
        display_name="OpenAI text-embedding-3-large",
        description=(
            "OpenAI's highest-quality hosted text embedder. 3072-dim native, "
            "supports Matryoshka dimension reduction via the `dimensions` "
            "request parameter."
        ),
        primary_provider="openai",
        fallbacks=[],
        provider_models={
            "openai": "text-embedding-3-large",
            "azure-openai": "text-embedding-3-large",
        },
        dimensions=3072,
        context_length=8191,
        tags=["hosted", "matryoshka"],
        mteb_note="MTEB ~64 avg; strong on retrieval and classification.",
        install_hint="Set `OPENAI_API_KEY` (or Azure equivalents) in .env.",
    ),
    EmbeddingModelSpec(
        id="f2llm-v2-14b",
        display_name="F2LLM-v2 14B (MTEB clustering leader)",
        description=(
            "14 B-parameter fine-tuned LLM embedder. Top of the MTEB "
            "clustering leaderboard but heavy — requires a HuggingFace "
            "Inference Endpoint or a GPU-backed TEI server."
        ),
        primary_provider="huggingface",
        fallbacks=[],
        provider_models={
            "huggingface": "ByteDance-Seed/F2LLM-v2-14B",
        },
        dimensions=4096,
        context_length=8192,
        tags=["hosted", "mteb-clustering-leader", "large"],
        mteb_note="#1 MTEB clustering task as of 2026-04.",
        install_hint=(
            "Requires a HuggingFace Inference Endpoint (the free serverless "
            "API does not host 14 B embedders). Set `HUGGINGFACE_API_TOKEN` "
            "and `HUGGINGFACE_ENDPOINT_URL` to your dedicated endpoint URL."
        ),
    ),
    EmbeddingModelSpec(
        id="qwen3-embedding-8b",
        display_name="Qwen3 Embedding 8B (MTEB pair-classification leader)",
        description=(
            "Alibaba's 8 B-parameter embedder. Multilingual, strong at "
            "pair classification (NLI/paraphrase). Runs locally via "
            "Ollama (~6 GB quantized) or hosted via HuggingFace."
        ),
        primary_provider="ollama",
        fallbacks=["huggingface"],
        provider_models={
            "ollama": "qwen3-embedding:8b",
            "huggingface": "Qwen/Qwen3-Embedding-8B",
        },
        dimensions=4096,
        context_length=32768,
        tags=["local", "hosted", "mteb-pair-classification-leader", "multilingual"],
        mteb_note="#1 MTEB pair-classification task as of 2026-04.",
        install_hint=(
            "`ollama pull qwen3-embedding:8b` (~6 GB Q4) — requires an 8 GB GPU "
            "or 16 GB+ RAM. Hosted fallback: HuggingFace Inference Endpoint."
        ),
    ),
    # ─── Joint-space (text + image) vision embedders ────────────────────
    # These models live in their own bucket: selecting one means *all*
    # embeddings for the dataset (text and image) are produced by the same
    # checkpoint, so the vector space stays consistent.

    EmbeddingModelSpec(
        id="nomic-embed-vision-v1.5",
        display_name="Nomic Embed Vision v1.5 (image)",
        description=(
            "Image encoder paired with nomic-embed-text-v1.5 in the same "
            "768-dim vector space (LiT-trained). Pick this when you want "
            "direct image embedding alongside Nomic text embeddings, "
            "without round-tripping through a VLM caption."
        ),
        primary_provider="ollama",
        fallbacks=[],
        provider_models={
            "ollama": "nomic-embed-vision",
        },
        dimensions=768,
        context_length=None,
        tags=["local", "open-weight", "vision", "joint-space"],
        mteb_note="Paired with nomic-embed-text in same 768-dim space.",
        install_hint=(
            "Available via the macOS parser service (PARSER_VISION_EMBEDS=true) "
            "or via Ollama (`ollama pull nomic-embed-vision`)."
        ),
        supports_multimodal=True,
        joint_space=True,
    ),
    EmbeddingModelSpec(
        id="clip-vit-base-patch32",
        display_name="CLIP ViT-B/32 (joint text+image)",
        description=(
            "OpenAI CLIP base — the original contrastive image/text model. "
            "Dual-tower architecture means text and image embeddings live in "
            "the same 512-dim space, so a single checkpoint handles both "
            "modalities. Small (≈600 MB) and fast on CPU."
        ),
        primary_provider="huggingface",
        fallbacks=[],
        provider_models={
            "huggingface": "openai/clip-vit-base-patch32",
        },
        dimensions=512,
        context_length=77,
        tags=["local", "open-weight", "vision", "joint-space", "small"],
        mteb_note="Reference baseline for cross-modal retrieval.",
        install_hint=(
            "Set `VISION_PROVIDER=clip` and "
            "`VISION_EMBEDDING_MODEL=openai/clip-vit-base-patch32` (or any "
            "compatible CLIP repo on HuggingFace). Weights download on first use."
        ),
        supports_multimodal=True,
        joint_space=True,
        vision_provider="clip",
    ),
    EmbeddingModelSpec(
        id="clip-vit-large-patch14",
        display_name="CLIP ViT-L/14 (joint text+image, large)",
        description=(
            "OpenAI CLIP large — same architecture as ViT-B/32 but with a "
            "larger vision tower. 768-dim joint space. Better retrieval "
            "quality; ≈1.7 GB; benefits from a GPU."
        ),
        primary_provider="huggingface",
        fallbacks=[],
        provider_models={
            "huggingface": "openai/clip-vit-large-patch14",
        },
        dimensions=768,
        context_length=77,
        tags=["local", "open-weight", "vision", "joint-space", "large"],
        install_hint=(
            "Set `VISION_PROVIDER=clip` and "
            "`VISION_EMBEDDING_MODEL=openai/clip-vit-large-patch14`. "
            "GPU strongly recommended for batch throughput."
        ),
        supports_multimodal=True,
        joint_space=True,
        vision_provider="clip",
    ),
    EmbeddingModelSpec(
        id="siglip2-base-patch16-224",
        display_name="SigLIP2 Base (joint text+image, multilingual)",
        description=(
            "Google SigLIP2 base — sigmoid-loss successor to CLIP. Better "
            "retrieval quality at the same parameter count and strong "
            "multilingual coverage. 768-dim joint space."
        ),
        primary_provider="huggingface",
        fallbacks=[],
        provider_models={
            "huggingface": "google/siglip2-base-patch16-224",
        },
        dimensions=768,
        context_length=64,
        tags=["local", "open-weight", "vision", "joint-space", "multilingual"],
        install_hint=(
            "Set `VISION_PROVIDER=siglip2` and "
            "`VISION_EMBEDDING_MODEL=google/siglip2-base-patch16-224`. "
            "Weights download on first use."
        ),
        supports_multimodal=True,
        joint_space=True,
        vision_provider="siglip2",
    ),
    EmbeddingModelSpec(
        id="siglip2-large-patch16-256",
        display_name="SigLIP2 Large (joint text+image)",
        description=(
            "SigLIP2 large variant — 1024-dim joint space, best retrieval "
            "quality of the SigLIP2 family. ≈1.7 GB; benefits from a GPU."
        ),
        primary_provider="huggingface",
        fallbacks=[],
        provider_models={
            "huggingface": "google/siglip2-large-patch16-256",
        },
        dimensions=1024,
        context_length=64,
        tags=["local", "open-weight", "vision", "joint-space", "multilingual", "large"],
        install_hint=(
            "Set `VISION_PROVIDER=siglip2` and "
            "`VISION_EMBEDDING_MODEL=google/siglip2-large-patch16-256`."
        ),
        supports_multimodal=True,
        joint_space=True,
        vision_provider="siglip2",
    ),

    EmbeddingModelSpec(
        id="octen-embeddings-8b",
        display_name="Octen Embeddings 8B (MTEB STS leader)",
        description=(
            "8 B-parameter embedder tuned for semantic textual similarity. "
            "Top of the MTEB STS leaderboard. Same deployment story as "
            "Qwen3-8B — Ollama locally or HuggingFace for hosted."
        ),
        primary_provider="huggingface",
        fallbacks=["ollama"],
        provider_models={
            "ollama": "octen-embeddings:8b",
            "huggingface": "Octen/Octen-Embeddings-8B",
        },
        dimensions=4096,
        context_length=8192,
        tags=["hosted", "mteb-sts-leader", "large"],
        mteb_note="#1 MTEB STS (semantic textual similarity) as of 2026-04.",
        install_hint=(
            "Set `HUGGINGFACE_API_TOKEN` and point `HUGGINGFACE_ENDPOINT_URL` "
            "to the model's inference endpoint. For a local build, "
            "`ollama pull octen-embeddings:8b` (may not be in the public "
            "Ollama library yet — see docs/spec-embedding-models.md for a "
            "Modelfile template)."
        ),
    ),
]


# Fast lookup table. Keyed by ``id`` so the UI can round-trip the same key it
# shows in the dropdown.
_BY_ID: Dict[str, EmbeddingModelSpec] = {m.id: m for m in EMBEDDING_MODELS}


def list_models() -> List[EmbeddingModelSpec]:
    """Return the curated embedding model registry."""
    return list(EMBEDDING_MODELS)


def get_model(model_id: str) -> Optional[EmbeddingModelSpec]:
    """Look up a model by its registry id.

    Returns ``None`` if the id is not in the registry. Callers should treat a
    ``None`` result as "unregistered model" rather than an error — users are
    still allowed to type in arbitrary model names, we just don't have rich
    metadata for them.
    """
    return _BY_ID.get(model_id)


def resolve_provider_and_model(
    model_id: str,
    available_providers: Optional[List[str]] = None,
) -> Optional[Dict[str, str]]:
    """Pick the best provider for ``model_id`` given the available providers.

    ``available_providers`` is the set of providers the user has credentials
    for (inferred from env vars / system settings). If ``None``, every
    provider in the spec is considered available — useful for surfacing the
    canonical routing in docs / UI tooltips.

    Returns a dict like ``{"provider": "ollama", "model": "nomic-embed-text"}``
    or ``None`` if the model isn't in the registry or no listed provider is
    available.
    """
    spec = get_model(model_id)
    if not spec:
        return None

    candidates: List[str] = [spec.primary_provider, *spec.fallbacks]
    for provider in candidates:
        if available_providers is None or provider in available_providers:
            provider_model = spec.provider_models.get(provider)
            if provider_model:
                return {"provider": provider, "model": provider_model}
    return None


def registry_as_json() -> List[Dict[str, Any]]:
    """Serialise the registry for the ``/embedding-models`` endpoint."""
    return [m.to_dict() for m in EMBEDDING_MODELS]


def find_joint_space_spec(provider: str, model_name: str) -> Optional[EmbeddingModelSpec]:
    """Reverse-lookup: given a (provider, model_name) pair return the
    joint-space registry entry that matches, or ``None``.

    Used by the embedding pipeline to detect that the user has selected a
    CLIP / SigLIP2 / Nomic-Vision model and that text + image items must
    both be routed through the joint-space vision provider.
    """
    for spec in EMBEDDING_MODELS:
        if not spec.joint_space:
            continue
        if spec.provider_models.get(provider) == model_name:
            return spec
    return None


# ─────────────────────────────────────────────────────────────────────────────
# nomic-embed-text ↔ nomic-embed-vision joint-space alignment
# ─────────────────────────────────────────────────────────────────────────────
# nomic-embed-vision-v1.5 is LiT-trained against nomic-embed-text-v1.5 outputs
# computed on inputs prefixed with ``"search_query: "``. Without that prefix,
# text and image embeddings sit in different regions of the 768-dim space —
# UMAP + clustering then group all images into one cluster regardless of
# semantic content. The vision side also L2-normalises its outputs (see
# ``ocr_parser_service/vision_embedder.py``); for cosine-comparable vectors
# we match that on the text side too.
# ─────────────────────────────────────────────────────────────────────────────

NOMIC_TEXT_ALIGNMENT_PREFIX = "search_query: "


def is_nomic_text_model(model_name: Optional[str]) -> bool:
    """True when ``model_name`` is a nomic-embed-text variant (any provider).

    Matches the Ollama tag ``nomic-embed-text`` (with or without ``:latest``
    / ``:v1.5``) and the HuggingFace repo ``nomic-ai/nomic-embed-text-v1.5``.
    """
    if not model_name:
        return False
    lowered = model_name.lower()
    return "nomic-embed-text" in lowered


def get_text_alignment_prefix(model_name: Optional[str]) -> Optional[str]:
    """Return the task-prefix string the model expects for joint-space
    alignment with its paired vision encoder, or ``None`` if no prefix
    applies.

    Currently only nomic-embed-text needs a prefix; other text encoders
    either embed in a separate space (so prefixes are irrelevant) or already
    carry alignment training without a runtime prefix (CLIP / SigLIP2).
    """
    if is_nomic_text_model(model_name):
        return NOMIC_TEXT_ALIGNMENT_PREFIX
    return None
