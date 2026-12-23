"""Vision-capable chat: which chat models can look at an image, and how to
put one into a chat message (ADR-080).

These helpers used to live in ``processing_server/utils/topics_topdown.py``
(``_chat_supports_vision`` / ``_image_to_b64`` / the provider-specific
message builder) where only the legacy top-down labeller could reach them.
The v2 engine needs the same decisions in ``shared/``: the caption lane of
the media embedding step (an image becomes the text that is embedded) and
the v2 top-down labeller (sampled images go to the labelling model, as on
legacy). Import-safe: no PIL, no provider SDK, no database at import time;
the legacy module keeps its names as thin wrappers over these.
"""

from __future__ import annotations

import base64
import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# Providers whose multimodal message shape is built below. Text-only /
# unknown models answer False, so callers fall back to the text path.
_OPENAI_VISION_MARKERS = ("gpt-4o", "gpt-4.1", "gpt-4-turbo", "gpt-5", "o1", "o3", "o4-")

Image = Tuple[bytes, str]  # (bytes, mime)


def chat_supports_vision(provider: Optional[str], model: Optional[str]) -> bool:
    """True when ``model`` on ``provider`` accepts image inputs in the
    message shapes this module builds (Anthropic Claude, OpenAI / Azure
    OpenAI GPT-4-class and o-series). Conservative on purpose: a wrong
    "yes" is a 400 per call, a wrong "no" is a text-only label."""
    provider = (provider or "").lower()
    model = (model or "").lower()
    if not provider or not model:
        return False
    if provider == "anthropic":
        return "claude" in model
    if provider in ("openai", "azure-openai"):
        return any(marker in model for marker in _OPENAI_VISION_MARKERS)
    return False


def resolve_vision_chat(dataset_settings: Optional[dict] = None) -> Optional[Tuple[str, str]]:
    """The ``(provider, model)`` chat pair that will look at images for a
    dataset, or None when the resolved chat model cannot. The dataset's own
    ``chat_provider`` / ``chat_model`` win, then the deployment's (AI
    Settings → ``CHAT_PROVIDER`` / ``CHAT_MODEL`` env), the same precedence
    every other v2 LLM call follows. Never raises: a deployment without a
    reachable settings table resolves from the environment."""
    settings = dataset_settings or {}
    provider = settings.get("chat_provider") or None
    model = settings.get("chat_model") or None
    try:
        from shared.ai_client.settings import get_chat_model, get_chat_provider

        provider = provider or get_chat_provider()
        model = model or get_chat_model()
    except Exception as exc:  # no database / stubbed settings
        logger.debug(f"vision chat: settings unavailable ({exc})")
    if chat_supports_vision(provider, model):
        return str(provider), str(model)
    return None


def image_block(provider: str, image: Image) -> Optional[Dict[str, Any]]:
    """One image as a message content block in ``provider``'s shape."""
    data, mime = image
    b64 = base64.b64encode(data).decode("ascii")
    if provider == "anthropic":
        return {
            "type": "image",
            "source": {"type": "base64", "media_type": mime, "data": b64},
        }
    if provider in ("openai", "azure-openai"):
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
    return None


def build_image_content(provider: str, text: str, images: Sequence[Image]) -> Optional[List[Dict[str, Any]]]:
    """A user-message ``content`` value: the text, then every image. None
    when the provider's shape is unknown or no image was given (callers
    then send the text alone)."""
    blocks = [image_block(provider, img) for img in images]
    blocks = [b for b in blocks if b is not None]
    if not blocks:
        return None
    return [{"type": "text", "text": text}] + blocks


def image_to_b64(image_ref: str, *, allow_local: bool = False) -> Optional[Tuple[str, str]]:
    """Read an image ref (http(s) / data: / storage://, and a local path
    or ``file://`` only with ``allow_local``) → ``(base64, mime)``, or None
    on any failure. The legacy labeller's helper, backed by the media
    fetcher so both engines read refs the same way (SSRF guard, timeouts,
    size cap). ``allow_local`` is the caller's assertion that the path was
    already checked against the dataset's own local roots
    (``shared.live_sources.contained_local_file``); an ``Object.image`` /
    ``link`` value is a string in a row, so the default is off."""
    if not image_ref:
        return None
    from shared.ingest.media import fetch_media

    data, mime = fetch_media(image_ref, allow_local=allow_local)
    if data is None:
        logger.warning(f"could not read image {image_ref}: {mime}")
        return None
    return base64.b64encode(data).decode("ascii"), mime


CAPTION_PROMPT = (
    "Describe this image in one or two plain sentences for a search index: "
    "the subject, the setting, and any visible text. Reply with the "
    "description only."
)


def caption_image(provider: str, model: str, image: Image, prompt: str = CAPTION_PROMPT) -> str:
    """One chat call that captions one image with ``model`` on ``provider``
    (key resolved like every other role client: AI Settings → env).
    Raises on a provider error; the caller decides whether that is soft."""
    from shared.ai_client.factory import _create_provider_for
    from shared.ai_client.settings import get_api_key_for_provider

    content = build_image_content(provider, prompt, [image])
    if content is None:
        raise RuntimeError(f"chat provider {provider!r} has no image message shape")
    client = _create_provider_for(provider, get_api_key_for_provider(provider))
    reply = client.chat_completion(
        model=model,
        messages=[{"role": "user", "content": content}],
        temperature=0,
        max_tokens=200,
    )
    text = reply if isinstance(reply, str) else str(reply)
    return " ".join(text.split())
