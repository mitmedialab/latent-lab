"""CLIP joint text+image embeddings via HuggingFace transformers.

CLIP (Contrastive Language-Image Pretraining) ships dual towers — a vision
encoder and a text encoder — trained so that paired (image, caption) vectors
have high cosine similarity. That means a single CLIP checkpoint produces
text and image embeddings in the *same* space, so we can embed mixed text +
image datasets without any external alignment step.

Default checkpoint is ``openai/clip-vit-base-patch32`` (512-dim, ≈600 MB,
fast on CPU). Override with ``VISION_EMBEDDING_MODEL=<repo_id>`` to pick a
larger variant such as ``openai/clip-vit-large-patch14`` (768-dim) or any
OpenCLIP-compatible HF repo.
"""

from __future__ import annotations

from typing import Any, List

import torch  # noqa: F401 — imported eagerly so import failures surface at config time

from ._hf_joint_base import HFJointEmbeddingProvider


class CLIPVisionProvider(HFJointEmbeddingProvider):
    """Joint-space CLIP provider (HF transformers, runs in-container)."""

    default_model = "openai/clip-vit-base-patch32"

    @property
    def provider_name(self) -> str:
        return "clip"

    def _load_model_and_processor(self, repo_id: str):
        from transformers import CLIPModel, CLIPProcessor

        device = self._select_torch_device()
        processor = CLIPProcessor.from_pretrained(repo_id)
        model = CLIPModel.from_pretrained(repo_id).to(device)
        model.eval()
        return model, processor

    def _encode_image(self, model: Any, processor: Any, pil_images: List[Any]) -> List[List[float]]:
        import torch as _t

        device = next(model.parameters()).device
        inputs = processor(images=pil_images, return_tensors="pt")
        inputs = {k: v.to(device) for k, v in inputs.items()}
        with _t.no_grad():
            features = model.get_image_features(**inputs)
        # L2-normalize so cosine similarity == dot product (matches CLIP training).
        features = features / features.norm(p=2, dim=-1, keepdim=True)
        return features.cpu().tolist()

    def _encode_text(self, model: Any, processor: Any, texts: List[str]) -> List[List[float]]:
        import torch as _t

        device = next(model.parameters()).device
        # CLIP's text tower has a hard 77-token cap; truncation is required.
        inputs = processor(
            text=texts,
            return_tensors="pt",
            padding=True,
            truncation=True,
            max_length=77,
        )
        inputs = {k: v.to(device) for k, v in inputs.items() if k != "pixel_values"}
        with _t.no_grad():
            features = model.get_text_features(**inputs)
        features = features / features.norm(p=2, dim=-1, keepdim=True)
        return features.cpu().tolist()
