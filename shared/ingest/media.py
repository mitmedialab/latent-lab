"""The v2 media embedding lane (ADR-080): fetching an image chunk's bytes,
deciding how a frozen embedding space can embed images at all, and the
three ways it does (native multimodal provider, joint-space vision model,
VLM caption embedded as text).

Everything here is keyed on the dataset's FROZEN space (provider + model),
never the deployment globals — the same rule ``steps._embed_texts`` applies
to text — plus the dataset's image settings resolved like every other v2
knob (dataset.settings → AI Settings → env). Import-safe: no PIL, no
provider SDK, no storage client and no database at import time; every
heavy name is imported inside the function that needs it.

Lanes (``space_capabilities(space, settings)["images"]``):

- ``joint``   — the space's model is a registry joint-space entry with a
                ``vision_provider`` (CLIP, SigLIP2): BOTH text and images go
                through ``shared.vision_client``; the space cannot embed
                text any other way, so this wins over every setting.
- ``native``  — the space's provider embeds images into the text space
                (Cohere embed-v4, Gemini Embedding; ``supports_multimodal_
                embedding()``); the image is embedded ALONE, as on legacy.
- ``caption`` — a vision-capable chat model describes the image and the
                caption is embedded as text in the space (the legacy
                default ``image_embedding_method``, with the deployment's
                chat model standing in for the OCR parser's VLM).
- ``none``    — nothing can embed images for this space; image chunks stay
                thumbnails only and the embed step reports ``media_skipped``.

``image_embedding_method`` picks the order of preference between the last
three: ``vision`` tries native first and falls back to a caption, ``caption``
tries the caption first and falls back to native; neither leaves a capable
space unused, and the resolved reason is on the result for the log.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import threading
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote_to_bytes, urlparse

logger = logging.getLogger(__name__)

IMAGE_FETCH_TIMEOUT_ENV = "IMAGE_FETCH_TIMEOUT"
DEFAULT_IMAGE_FETCH_TIMEOUT = 30.0
IMAGE_FETCH_MAX_BYTES_ENV = "IMAGE_FETCH_MAX_BYTES"
DEFAULT_IMAGE_FETCH_MAX_BYTES = 20 * 1024 * 1024
# A media ref that names an object in the deployment's bucket (the binary
# lane's future currency): ``storage://<key>``.
STORAGE_SCHEME = "storage://"

IMAGE_LANES = ("native", "joint", "paired", "caption", "none")

# ── The paired lane (ADR-081 §joint lane) ────────────────────────────
# nomic-embed-vision-v1.5 is trained against nomic-embed-text-v1.5 outputs
# computed on "search_query: "-prefixed inputs, so the two encoders share
# one 768-dim space ONLY when every text of the space carries that prefix.
# A space declared that way records it in ``EmbeddingSpace.task_type``;
# its texts are prefixed by ``steps._embed_texts`` (queries included) and
# its images are embedded by the paired vision backend. A space without
# the marker — every Nomic space frozen before this lane — stays text-only:
# its vectors were computed without the prefix and must never be mixed
# with image vectors.
PAIRED_TEXT_TASK = "search_query"
PAIRED_VISION_BATCH = 8
PAIRED_VISION_TIMEOUT_ENV = "PAIRED_VISION_TIMEOUT"
DEFAULT_PAIRED_VISION_TIMEOUT = 300.0
IMAGE_ITEM_POLICIES = ("blend", "image_only")
DEFAULT_IMAGE_ITEM_POLICY = "blend"
DEFAULT_IMAGE_METHOD = "caption"

_MIME_BY_SUFFIX = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".avif": "image/avif",
    ".heic": "image/heic",
}
DEFAULT_MIME = "image/jpeg"

Image = Tuple[bytes, str]  # (bytes, mime)


# ─────────────────────────────────────────────────────────────────────
# Fetching
# ─────────────────────────────────────────────────────────────────────


def fetch_timeout() -> float:
    raw = os.environ.get(IMAGE_FETCH_TIMEOUT_ENV, "").strip()
    try:
        value = float(raw) if raw else DEFAULT_IMAGE_FETCH_TIMEOUT
    except ValueError:
        value = DEFAULT_IMAGE_FETCH_TIMEOUT
    return value if value > 0 else DEFAULT_IMAGE_FETCH_TIMEOUT


def fetch_max_bytes() -> int:
    raw = os.environ.get(IMAGE_FETCH_MAX_BYTES_ENV, "").strip()
    try:
        value = int(raw) if raw else DEFAULT_IMAGE_FETCH_MAX_BYTES
    except ValueError:
        value = DEFAULT_IMAGE_FETCH_MAX_BYTES
    return value if value > 0 else DEFAULT_IMAGE_FETCH_MAX_BYTES


def mime_from_ref(ref: str) -> Optional[str]:
    """The image mime a ref's suffix implies, or None."""
    path = urlparse(ref).path if "://" in ref else ref
    _, ext = os.path.splitext(path.lower())
    return _MIME_BY_SUFFIX.get(ext)


def _mime_for(ref: str, header: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """(mime, rejection reason). The Content-Type header wins when it names
    an image; a textual body (an HTML login page, a JSON error) is refused;
    anything else (octet-stream, no header) falls back to the suffix, then
    the legacy default."""
    ctype = (header or "").split(";")[0].strip().lower()
    if ctype.startswith("image/"):
        return ctype, None
    if ctype.startswith("text/") or ctype in ("application/json", "application/xml"):
        return None, f"not an image (content-type {ctype})"
    return mime_from_ref(ref) or DEFAULT_MIME, None


def _fetch_http(url: str, timeout: float, max_bytes: int) -> Tuple[Optional[bytes], str]:
    """An http(s) ref through ``shared.safe_http``: public addresses only,
    the connection pinned to the checked address, every redirect
    re-checked, the body capped (declared and streamed). A ref in a CSV
    cell can name anything, including this deployment's own network."""
    from shared import safe_http

    try:
        status, headers, body = safe_http.safe_get(
            url, timeout=timeout, max_bytes=max_bytes, headers={"Accept": "image/*,*/*;q=0.8"}
        )
    except safe_http.ResponseTooLarge:
        return None, f"too large (> {max_bytes} bytes)"
    except safe_http.SafeHttpError as exc:
        return None, f"refused: {exc}"
    if status != 200:
        return None, f"HTTP {status}"
    mime, reason = _mime_for(url, headers.get("Content-Type") if headers is not None else None)
    if reason:
        return None, reason
    if not body:
        return None, "empty response"
    return bytes(body), mime or DEFAULT_MIME


def _fetch_data_url(ref: str, max_bytes: int) -> Tuple[Optional[bytes], str]:
    head, sep, payload = ref[len("data:"):].partition(",")
    if not sep:
        return None, "malformed data URL"
    params = [p.strip() for p in head.split(";")]
    mime = params[0] if params and "/" in params[0] else DEFAULT_MIME
    if not mime.startswith("image/"):
        return None, f"not an image (data URL {mime})"
    is_base64 = "base64" in params[1:]
    # Bound the decode by the encoded length before touching the payload:
    # base64 inflates by 4/3; percent-encoding is at most 3 chars per byte.
    encoded_limit = max_bytes * 4 // 3 + 4 if is_base64 else max_bytes * 3
    if len(payload) > encoded_limit:
        return None, f"too large (data URL payload is {len(payload)} chars; cap {max_bytes} bytes)"
    try:
        data = (
            base64.b64decode(payload, validate=False)
            if is_base64
            else unquote_to_bytes(payload)
        )
    except Exception as exc:  # noqa: BLE001 — any decode failure is a reason
        return None, f"undecodable data URL ({exc})"
    if not data:
        return None, "empty data URL"
    if len(data) > max_bytes:
        return None, f"too large ({len(data)} bytes > {max_bytes})"
    return data, mime


def storage_prefixes_for(dataset_id, slug: Optional[str] = None) -> List[str]:
    """The object-store prefixes a dataset's own ``storage://`` refs may
    name: its v2 raw batches (``v2/raw/<id>/``) and, when the slug is
    known, its legacy data folder (``data/<slug>/``)."""
    prefixes: List[str] = []
    if dataset_id is not None:
        prefixes.append(f"v2/raw/{int(dataset_id)}/")
    if slug:
        prefixes.append(f"data/{slug}/")
    return prefixes


def _fetch_storage(key: str, max_bytes: int, prefixes: Optional[Sequence[str]]) -> Tuple[Optional[bytes], str]:
    """An object of this deployment's bucket — only under one of the
    dataset's own ``prefixes``: a ``storage://`` ref is a string in an
    item's row, and the bucket holds every dataset's files."""
    key = (key or "").lstrip("/")
    if not prefixes:
        return None, "storage refs need the dataset's storage prefixes"
    if not key or any(part in ("", ".", "..") for part in key.split("/")):
        return None, "malformed storage key"
    if not any(key.startswith(p) for p in prefixes if p):
        return None, "storage key outside the dataset's prefixes"
    from shared.storage.operations import get_file

    data = get_file(key)
    if data is None:
        return None, f"object {key!r} not in storage"
    if len(data) > max_bytes:
        return None, f"too large ({len(data)} bytes > {max_bytes})"
    return bytes(data), mime_from_ref(key) or DEFAULT_MIME


def _fetch_local(path: str, max_bytes: int) -> Tuple[Optional[bytes], str]:
    if not os.path.isfile(path):
        return None, "no such file"
    if os.path.getsize(path) > max_bytes:
        return None, f"too large (> {max_bytes} bytes)"
    with open(path, "rb") as fh:
        data = fh.read()
    if not data:
        return None, "empty file"
    return data, mime_from_ref(path) or DEFAULT_MIME


def fetch_media(
    ref: Optional[str],
    *,
    timeout: Optional[float] = None,
    max_bytes: Optional[int] = None,
    allow_local: bool = False,
    storage_prefixes: Optional[Sequence[str]] = None,
) -> Tuple[Optional[bytes], str]:
    """``(bytes, mime)`` for an image ref, or ``(None, reason)``. Never
    raises. Understands ``http(s)://`` (``IMAGE_FETCH_TIMEOUT`` s, streamed
    up to ``IMAGE_FETCH_MAX_BYTES``, through the SSRF guard in
    ``shared.safe_http``), ``data:`` URLs (the encoded length is bounded
    before decoding) and ``storage://<key>`` objects — the last only under
    one of ``storage_prefixes`` (``storage_prefixes_for``: the dataset's
    own ``v2/raw/<id>/`` and ``data/<slug>/``); without prefixes a storage
    ref is refused. Local paths / ``file://`` are read only with
    ``allow_local`` (callers pass it after checking the path against the
    dataset's roots): a ref that arrived in a CSV cell must not read the
    worker's filesystem."""
    if not ref or not str(ref).strip():
        return None, "empty ref"
    ref = str(ref).strip()
    timeout = fetch_timeout() if timeout is None else timeout
    max_bytes = fetch_max_bytes() if max_bytes is None else max_bytes
    try:
        if ref.startswith("data:"):
            return _fetch_data_url(ref, max_bytes)
        if ref.startswith(STORAGE_SCHEME):
            return _fetch_storage(ref[len(STORAGE_SCHEME):], max_bytes, storage_prefixes)
        if ref.startswith(("http://", "https://")):
            return _fetch_http(ref, timeout, max_bytes)
        if ref.startswith("file://") or allow_local:
            if not allow_local:
                return None, "local paths are not fetched by the media lane"
            return _fetch_local(ref[7:] if ref.startswith("file://") else ref, max_bytes)
        if "://" in ref:
            return None, f"unsupported ref scheme ({ref.split('://', 1)[0]})"
        return None, "local paths are not fetched by the media lane"
    except Exception as exc:  # noqa: BLE001 — timeouts, DNS, TLS, storage errors
        return None, f"{type(exc).__name__}: {exc}"


# ─────────────────────────────────────────────────────────────────────
# Settings precedence (dataset.settings → AI Settings → env → default)
# ─────────────────────────────────────────────────────────────────────


def resolve_include_images(dataset_settings: Optional[dict]) -> bool:
    settings = dataset_settings or {}
    if settings.get("include_images") is not None:
        return bool(settings["include_images"])
    try:
        from shared.ai_client.settings import get_include_images

        return bool(get_include_images())
    except Exception:
        return os.getenv("INCLUDE_IMAGES", "true").lower() in ("true", "1", "yes")


def resolve_image_method(dataset_settings: Optional[dict]) -> str:
    """``caption`` | ``vision``, by the legacy precedence."""
    settings = dataset_settings or {}
    method = settings.get("image_embedding_method")
    if not method:
        try:
            from shared.ai_client.settings import get_image_embedding_method

            method = get_image_embedding_method()
        except Exception:
            method = os.getenv("IMAGE_EMBEDDING_METHOD")
    method = str(method or DEFAULT_IMAGE_METHOD).lower()
    return method if method in ("caption", "vision") else DEFAULT_IMAGE_METHOD


def resolve_image_item_policy(dataset_settings: Optional[dict]) -> str:
    """``blend`` | ``image_only`` (ADR-080 §E)."""
    settings = dataset_settings or {}
    policy = settings.get("image_item_policy")
    if not policy:
        try:
            from shared.ai_client.settings import get_image_item_policy

            policy = get_image_item_policy()
        except Exception:
            policy = os.getenv("IMAGE_ITEM_POLICY")
    policy = str(policy or DEFAULT_IMAGE_ITEM_POLICY).lower()
    return policy if policy in IMAGE_ITEM_POLICIES else DEFAULT_IMAGE_ITEM_POLICY


# ─────────────────────────────────────────────────────────────────────
# Capabilities
# ─────────────────────────────────────────────────────────────────────

# Providers whose embedding client answers supports_multimodal_embedding()
# True today; consulted only when the client cannot be built (no key).
_NATIVE_MULTIMODAL_PROVIDERS = frozenset({"cohere", "gemini"})


def modality_coverage_for(space, dataset_settings: Optional[dict] = None) -> List[str]:
    """What ``EmbeddingSpace.modality_coverage`` should say for a space:
    ``["text", "image"]`` when some lane can embed images into it, else
    ``["text"]``. Stamped at declaration (``ensure_primary_space``) and
    extended by the embed step the first time an image vector lands."""
    caps = space_capabilities(space, dataset_settings)
    return ["text", "image"] if caps["images"] != "none" else ["text"]


def paired_vision_backend() -> Optional[str]:
    """Which backend embeds images for the paired lane in THIS deployment:
    ``"parser"`` when the parser service runs with its Nomic vision
    embedder (``OCR_PARSING=true`` and ``PARSER_VISION_EMBEDS=true`` — the
    desktop app's default, and what the legacy engine uses), else None."""
    def _flag(name: str) -> bool:
        return os.getenv(name, "false").strip().lower() == "true"

    if _flag("OCR_PARSING") and _flag("PARSER_VISION_EMBEDS"):
        # Configured is not running: a launcher that supervises the parser
        # (the desktop app) says when it died or was never started.
        from shared.parser_status import parser_down_reason

        if parser_down_reason() is None:
            return "parser"
    return None


def paired_text_task_for(model: Optional[str]) -> Optional[str]:
    """The ``task_type`` a NEW space of ``model`` is declared with: the
    paired marker when the model is a Nomic text model and this deployment
    has the paired vision backend, else None. Pure given the environment."""
    from shared.ai_client.embedding_registry import get_text_alignment_prefix

    if get_text_alignment_prefix(model) and paired_vision_backend():
        return PAIRED_TEXT_TASK
    return None


def is_paired_space(space) -> bool:
    """True when the space was declared for the paired lane (its texts are
    embedded with the alignment prefix)."""
    return (getattr(space, "task_type", None) or "") == PAIRED_TEXT_TASK


def paired_text_prefix(space) -> str:
    """The prefix every text of a paired space is embedded with ("" for
    any other space)."""
    if not is_paired_space(space):
        return ""
    from shared.ai_client.embedding_registry import get_text_alignment_prefix

    return get_text_alignment_prefix(getattr(space, "model", None)) or ""


def joint_space_spec(space):
    """The registry joint-space entry a space's (provider, model) names,
    when that entry has a vision provider to route through; else None."""
    from shared.ai_client.embedding_registry import find_joint_space_spec

    spec = find_joint_space_spec(space.provider or "", space.model or "")
    if spec is not None and spec.joint_space and spec.vision_provider:
        return spec
    return None


def provider_embeds_images(provider_name: Optional[str]) -> bool:
    """Whether the frozen space's provider embeds images natively, asked of
    the client built the way the embed step builds it
    (``create_embedding_client``, never ``create_ai_client``); a client
    that cannot be built here (no key in this process) falls back to the
    provider-name table so a capability probe never fails a step."""
    if not provider_name:
        return False
    try:
        from shared.ai_client.factory import create_embedding_client

        return bool(create_embedding_client(provider_name).supports_multimodal_embedding())
    except Exception as exc:
        logger.debug(f"media lane: could not build {provider_name} client ({exc}); using the provider table")
        return provider_name.lower() in _NATIVE_MULTIMODAL_PROVIDERS


def space_capabilities(space, dataset_settings: Optional[dict] = None) -> Dict[str, Any]:
    """How ``space`` can embed images, as a dict: ``images`` (one of
    ``IMAGE_LANES``), ``vision_provider`` (joint lane), ``chat_provider`` /
    ``chat_model`` (caption lane), ``method`` (the resolved
    ``image_embedding_method``) and ``reason`` (one line for the log).
    Pure given its inputs; never raises."""
    method = resolve_image_method(dataset_settings)
    caps: Dict[str, Any] = {
        "images": "none",
        "vision_provider": None,
        "chat_provider": None,
        "chat_model": None,
        "method": method,
        "reason": "",
    }
    try:
        spec = joint_space_spec(space)
    except Exception as exc:
        logger.debug(f"media lane: registry lookup failed ({exc})")
        spec = None
    if spec is not None:
        caps.update(
            images="joint",
            vision_provider=spec.vision_provider,
            reason=f"{space.provider}/{space.model} is a joint text+image space ({spec.vision_provider})",
        )
        return caps

    if is_paired_space(space):
        backend = paired_vision_backend()
        if backend:
            caps.update(
                images="paired",
                vision_backend=backend,
                reason=(
                    f"{space.provider}/{space.model} is paired with the Nomic vision "
                    f"encoder ({backend}); texts carry the alignment prefix"
                ),
            )
            return caps
        # Declared paired, but the vision backend is not running here: fall
        # through to the caption lane (captions are prefixed text, so they
        # stay in the same space) or to none.

    native = provider_embeds_images(space.provider)
    try:
        from shared.ai_client.vision_chat import resolve_vision_chat

        vlm = resolve_vision_chat(dataset_settings)
    except Exception as exc:
        logger.debug(f"media lane: vision chat resolution failed ({exc})")
        vlm = None

    def _native():
        caps.update(
            images="native",
            reason=f"{space.provider}/{space.model} embeds images natively",
        )

    def _caption():
        caps.update(
            images="caption",
            chat_provider=vlm[0],
            chat_model=vlm[1],
            reason=f"images are captioned by {vlm[0]}/{vlm[1]} and the caption embedded",
        )

    # ``vision`` prefers the direct lane, ``caption`` the caption; either
    # falls back to the other rather than leave a capable space unused.
    preferred = "native" if method == "vision" else "caption"
    order = (("native", native, _native), ("caption", vlm is not None, _caption))
    if preferred == "caption":
        order = order[::-1]
    for name, available, apply in order:
        if available:
            apply()
            if name != preferred:
                caps["reason"] += (
                    f" (image_embedding_method={method}: the {preferred} lane is "
                    "not available for this space)"
                )
            return caps
    caps["reason"] = (
        f"{space.provider}/{space.model} embeds text only and the chat model "
        "cannot see images; image chunks stay thumbnails"
    )
    return caps


# ─────────────────────────────────────────────────────────────────────
# Embedding images (native / joint) and captioning them
# ─────────────────────────────────────────────────────────────────────


def _vision_client(provider_type: str):
    """Seam: the vision provider for the joint lane. Tests monkeypatch."""
    from shared.vision_client import create_vision_client

    return create_vision_client(provider_type)


def _run_coro(coro):
    """``asyncio.run`` from a synchronous job step; when a loop is already
    running in this thread (an inline drain inside an async handler) the
    coroutine runs on a worker thread's loop instead."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    box: Dict[str, Any] = {}

    def _target():
        try:
            box["result"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001 — re-raised below
            box["error"] = exc

    t = threading.Thread(target=_target, name="media-lane-coro")
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box.get("result")


def embed_images_native(space, images: Sequence[Image]) -> List[List[float]]:
    """Cohere / Gemini: the batch API when the provider has one (96 images
    per request on Cohere), else the sync single call per image. Each image
    is embedded ALONE — the legacy rule; the row's text has its own chunks."""
    from shared.ai_client.factory import create_embedding_client

    client = create_embedding_client(space.provider)
    if hasattr(client, "multimodal_embedding_batch_async"):
        items = [{"image_bytes": data, "mime_type": mime} for data, mime in images]
        vectors = _run_coro(client.multimodal_embedding_batch_async(items=items, model=space.model))
        return [list(map(float, v)) for v in vectors]
    return [
        list(map(float, client.multimodal_embedding(image_bytes=data, mime_type=mime, model=space.model)))
        for data, mime in images
    ]


def embed_images_joint(space, caps: Dict[str, Any], images: Sequence[Image]) -> List[List[float]]:
    vision = _vision_client(caps["vision_provider"])
    blobs = [data for data, _ in images]
    if hasattr(vision, "image_embedding_batch"):
        vectors = vision.image_embedding_batch(blobs, model=space.model)
    else:
        vectors = [vision.image_embedding(image_input=b, model=space.model) for b in blobs]
    return [list(map(float, v)) for v in vectors]


def _post_parser_vision_batch(images: Sequence[Image]) -> List[Optional[List[float]]]:
    """Seam: one ``/embed-image-batch`` call to the parser service — a
    vector (or None) per image, in order. Raises on a transport or service
    error. Tests monkeypatch."""
    import requests

    url = os.getenv("OCR_PARSER_URL", "http://ocr-parser:8085").rstrip("/") + "/embed-image-batch"
    try:
        timeout = float(os.getenv(PAIRED_VISION_TIMEOUT_ENV, "") or DEFAULT_PAIRED_VISION_TIMEOUT)
    except ValueError:
        timeout = DEFAULT_PAIRED_VISION_TIMEOUT
    files = [
        ("files", (f"image-{i}", data, "application/octet-stream"))
        for i, (data, _mime) in enumerate(images)
    ]
    response = requests.post(url, files=files, timeout=timeout)
    response.raise_for_status()
    body = response.json()
    if not body.get("success"):
        raise RuntimeError(f"parser vision embedder: {body.get('error') or 'unknown error'}")
    return list(body.get("embeddings") or [])


def embed_images_paired(space, caps: Dict[str, Any], images: Sequence[Image]) -> List[List[float]]:
    """Nomic vision vectors for a paired space, from the parser service's
    embedder, ``PAIRED_VISION_BATCH`` images per request. Raises when the
    service fails or leaves an image without a vector (the job retries,
    like a failed text batch)."""
    backend = caps.get("vision_backend")
    if backend != "parser":
        raise RuntimeError(f"no paired vision backend ({backend!r}) for space {getattr(space, 'id', '?')}")
    out: List[List[float]] = []
    for start in range(0, len(images), PAIRED_VISION_BATCH):
        batch = list(images[start:start + PAIRED_VISION_BATCH])
        vectors = _post_parser_vision_batch(batch)
        if len(vectors) != len(batch) or any(v is None for v in vectors):
            raise RuntimeError(
                f"parser vision embedder returned {sum(v is not None for v in vectors)} "
                f"vector(s) for {len(batch)} image(s)"
            )
        out.extend(list(map(float, v)) for v in vectors)
    return out


def embed_images(space, caps: Dict[str, Any], images: Sequence[Image]) -> List[List[float]]:
    """One vector per image, by the space's lane. Raises on a provider
    error (the job retries like a failed text batch); the caption lane is
    ``caption_images`` + ``steps._embed_texts``, not this."""
    if not images:
        return []
    lane = caps.get("images")
    if lane == "native":
        return embed_images_native(space, images)
    if lane == "joint":
        return embed_images_joint(space, caps, images)
    if lane == "paired":
        return embed_images_paired(space, caps, images)
    raise RuntimeError(f"space {space.id} has no direct image lane (capability {lane!r})")


def _caption_one(provider: str, model: str, image: Image) -> str:
    """Seam: one caption call. Tests monkeypatch."""
    from shared.ai_client.vision_chat import caption_image

    return caption_image(provider, model, image)


def caption_images(caps: Dict[str, Any], images: Sequence[Image]) -> List[Optional[str]]:
    """A caption per image from the resolved vision chat model, None where
    the call failed or came back empty (soft — captions are best-effort on
    legacy too; the embed step records the miss and the item is placed
    from its text, or healed on the next reingest)."""
    out: List[Optional[str]] = []
    for image in images:
        try:
            text = _caption_one(caps["chat_provider"], caps["chat_model"], image)
            out.append(text.strip() or None)
        except Exception as exc:  # noqa: BLE001 — per-image soft failure
            logger.warning(f"media lane: caption call failed ({exc})")
            out.append(None)
    return out


def joint_text_vectors(space, caps: Dict[str, Any], texts: Sequence[str]) -> List[List[float]]:
    """Text through the joint space's vision provider text encoder, with
    the registry's alignment prefix when the model needs one (Nomic)."""
    from shared.ai_client.embedding_registry import get_text_alignment_prefix

    vision = _vision_client(caps["vision_provider"])
    prefix = get_text_alignment_prefix(space.model) or ""
    vectors = vision.text_embedding([f"{prefix}{t}" for t in texts], model=space.model)
    if texts and vectors and isinstance(vectors[0], (int, float)):
        vectors = [vectors]
    return [list(map(float, v)) for v in vectors]
