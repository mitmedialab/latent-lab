"""SigLIP2 joint text+image embeddings via HuggingFace transformers.

SigLIP2 is Google's successor to CLIP/SigLIP. It uses a sigmoid loss instead
of CLIP's softmax contrastive loss, which lets it train with larger batches
and produces noticeably better retrieval quality at the same parameter
count, plus solid multilingual coverage.

Like CLIP it's a dual-tower model — vision encoder + text encoder share an
embedding space — so a single checkpoint embeds both modalities directly.

Default checkpoint is ``google/siglip2-base-patch16-224`` (768-dim).
Override with ``VISION_EMBEDDING_MODEL=<repo_id>`` to pick a larger variant
such as ``google/siglip2-large-patch16-256`` (1024-dim) or
``google/siglip2-so400m-patch16-256`` (1152-dim).
"""

from __future__ import annotations

from typing import Any, List

import torch  # noqa: F401 — imported eagerly so import failures surface at config time

from ._hf_joint_base import HFJointEmbeddingProvider


class SigLIP2VisionProvider(HFJointEmbeddingProvider):
    """Joint-space SigLIP2 provider (HF transformers, runs in-container)."""

    default_model = "google/siglip2-base-patch16-224"

    @property
    def provider_name(self) -> str:
        return "siglip2"

    def _load_model_and_processor(self, repo_id: str):
        # SigLIP2 uses ``AutoModel`` + ``AutoProcessor`` (no model-specific class
        # in older transformers releases). Using Auto* keeps us forward-compatible.
        from transformers import AutoModel, AutoProcessor

        device = self._select_torch_device()
        processor = AutoProcessor.from_pretrained(repo_id)
        model = AutoModel.from_pretrained(repo_id).to(device)
        model.eval()
        return model, processor

    def _encode_image(self, model: Any, processor: Any, pil_images: List[Any]) -> List[List[float]]:
        import torch as _t

        device = next(model.parameters()).device
        inputs = processor(images=pil_images, return_tensors="pt")
        inputs = {k: v.to(device) for k, v in inputs.items()}
        with _t.no_grad():
            features = model.get_image_features(**inputs)
        features = features / features.norm(p=2, dim=-1, keepdim=True)
        return features.cpu().tolist()

    def _encode_text(self, model: Any, processor: Any, texts: List[str]) -> List[List[float]]:
        import torch as _t

        device = next(model.parameters()).device
        # SigLIP processors default to padding="max_length"; pass it explicitly
        # so behaviour is consistent across processor versions.
        inputs = processor(
            text=texts,
            return_tensors="pt",
            padding="max_length",
            truncation=True,
        )
        inputs = {k: v.to(device) for k, v in inputs.items() if k != "pixel_values"}
        with _t.no_grad():
            features = model.get_text_features(**inputs)
        features = features / features.norm(p=2, dim=-1, keepdim=True)
        return features.cpu().tolist()
