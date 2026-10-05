from .base import BaseVisionProvider
from .ollama_vision_provider import OllamaVisionProvider

# CLIP / SigLIP2 providers pull in torch + transformers when imported.
# Both are already in processing_server/pyproject.toml, but app_server uses
# this package without those deps. Defer the heavy imports so importing
# ``shared.vision_client`` from anywhere stays cheap.
def _lazy_clip():
    from .clip_provider import CLIPVisionProvider
    return CLIPVisionProvider


def _lazy_siglip2():
    from .siglip2_provider import SigLIP2VisionProvider
    return SigLIP2VisionProvider


__all__ = [
    "BaseVisionProvider",
    "OllamaVisionProvider",
    "_lazy_clip",
    "_lazy_siglip2",
]
