import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse
import base64

from shared.ai_client import process_api_requests_from_file
from shared.ai_client.settings import get_embedding_provider
from shared.ai_client.embedding_registry import (
    find_joint_space_spec,
    get_text_alignment_prefix,
    is_nomic_text_model,
)
from shared.vision_client import get_vision_client

from .general import clear_file, append_to_jsonl, delete_file
from .data import get_ocr_embeddings_cache, PARSER_EMBEDS, OCR_PARSING
from shared.utils.logging import get_logger

# Initialize logger
logger = get_logger()

# Track which items have pre-computed embeddings from OCR parser
_precomputed_embeddings: dict = {}

# Container mount path for datasets (host DATASETS_PATH → /app/datasets)
_CONTAINER_DATASETS_MOUNT = "/app/datasets"

# Dataset embeddings are produced for clustering / UMAP visualisation, not
# retrieval — so we ask providers that expose task-typed subspaces (Cohere v3+,
# Gemini text-embedding) to return their CLUSTERING-tuned vectors. Providers
# without the concept (OpenAI, Ollama, HuggingFace) silently pop the kwarg.
# Search and QA queries continue to use RETRIEVAL_QUERY at the call site so
# they are paired with these stored vectors as well as Cohere's cross-subspace
# similarity allows. See ADR-047.
DATASET_EMBEDDING_TASK_TYPE = "CLUSTERING"


def _resolve_local_image_path(image_path: str) -> str:
    """Resolve an image path to a local file path accessible in this environment.

    Handles:
    - file:// URIs with host DATASETS_PATH → remaps to container /app/datasets mount
    - Plain local paths
    """
    local_path = image_path
    if local_path.startswith("file://"):
        local_path = local_path[7:]

    # If the path doesn't exist, try remapping host DATASETS_PATH to container mount
    if not os.path.exists(local_path):
        host_datasets = os.environ.get("DATASETS_PATH", "")
        if host_datasets and local_path.startswith(host_datasets):
            remapped = local_path.replace(host_datasets, _CONTAINER_DATASETS_MOUNT, 1)
            if os.path.exists(remapped):
                logger.debug(f"Remapped image path: {local_path} → {remapped}")
                return remapped

    return local_path

# Parser vision embedding availability cache
_parser_vision_checked = False
_parser_vision_available = False


def _resolve_joint_space_vision_provider() -> str | None:
    """Detect whether the user has selected a joint-space vision embedder.

    Returns the vision_client provider name (e.g. ``"clip"``, ``"siglip2"``)
    when the configured ``embedding_provider``+``embedding_model`` pair maps
    to a registry entry flagged ``joint_space=True`` *and* the spec names a
    ``vision_provider`` to use. Returns ``None`` otherwise.

    The result drives a separate routing branch: every item in the dataset
    (text or image) is embedded by the same joint-space provider, so the
    final vector space is consistent regardless of modality.
    """
    try:
        from shared.ai_client.settings import get_embedding_model_name

        provider = get_embedding_provider()
        model = get_embedding_model_name()
        if not provider or not model:
            return None
        spec = find_joint_space_spec(provider, model)
        if spec and spec.joint_space and spec.vision_provider:
            return spec.vision_provider
    except Exception as e:
        logger.debug(f"Joint-space resolution skipped: {e}")
    return None


def _is_parser_vision_available():
    """Check if the parser service has the /embed-image endpoint available."""
    global _parser_vision_checked, _parser_vision_available

    if _parser_vision_checked:
        return _parser_vision_available

    _parser_vision_checked = True

    if not OCR_PARSING:
        _parser_vision_available = False
        return False

    try:
        import httpx
        from .data import OCR_PARSER_URL
        resp = httpx.get(f"{OCR_PARSER_URL}/health", timeout=5)
        if resp.status_code == 200:
            # Check if embed-image endpoint is available by trying OPTIONS or
            # just assume it's there if the parser is healthy and the env flag is set
            parser_vision_enabled = os.environ.get("PARSER_VISION_EMBEDS", "false").lower() == "true"
            _parser_vision_available = parser_vision_enabled
            if parser_vision_enabled:
                logger.info("Parser vision embedding enabled (PARSER_VISION_EMBEDS=true)")
        else:
            _parser_vision_available = False
    except Exception as e:
        logger.debug(f"Parser service not reachable for vision check: {e}")
        _parser_vision_available = False

    return _parser_vision_available

def create_embedding_requests_file(
    converted_data_file, embedding_requests_file, new_files_with_identifiers=None
):
    global _precomputed_embeddings
    _precomputed_embeddings = {}  # Reset at start
    
    clear_file(embedding_requests_file)
    
    # Get pre-computed embeddings from OCR parser if available
    ocr_embeddings = {}
    if OCR_PARSING and PARSER_EMBEDS:
        ocr_embeddings = get_ocr_embeddings_cache()
        if ocr_embeddings:
            logger.info(f"Found {len(ocr_embeddings)} pre-computed embeddings from OCR parser")
    
    skipped_count = 0
    created_count = 0
    
    with open(converted_data_file) as file:
        line = file.__iter__()
        file_not_finished = True

        while file_not_finished:
            try:
                item = json.loads(next(line))

                item_link = urlparse(item["link"]).path if item.get("link") else ""
                logger.debug(f"item_link: {item_link}")
                if (
                    new_files_with_identifiers
                    and item_link in new_files_with_identifiers
                ):
                    id = new_files_with_identifiers[item_link]
                    logger.debug(f"in create_embedding_requests_file id: {id}, item link: {item['link']}")
                else:
                    id = item["identifier"]

                # Check if this item has a pre-computed embedding from OCR parser
                item_title = item.get("title", "")
                if item_title in ocr_embeddings:
                    # Store pre-computed embedding and skip API call
                    _precomputed_embeddings[id] = ocr_embeddings[item_title]
                    skipped_count += 1
                    logger.debug(f"Using pre-computed embedding for: {item_title}")
                    continue  # Skip creating API request for this item

                # Check if this is an image item and vision embedding is configured
                from shared import is_vision_embedding_enabled, get_vision_embedding_model
                from shared.ai_client.factory import get_embedding_client

                is_image = (
                    item.get("group")
                    and isinstance(item["group"], str)
                    and item["group"].startswith("image")
                )
                item_text = item.get("text")
                has_text = bool(item_text and str(item_text).strip())

                # Check if embedding provider supports native multimodal (e.g. Gemini)
                _embed_provider = get_embedding_client()
                _supports_multimodal = _embed_provider.supports_multimodal_embedding()

                # Joint-space (CLIP / SigLIP2 / Nomic-Vision) routing.
                # When the user has selected a joint-space vision model the
                # SAME checkpoint embeds both text and images into one space,
                # so we send every item through the joint-space request type
                # regardless of modality. This branch comes first because it
                # supersedes both the multimodal and the text-only paths.
                _joint_vision_provider = _resolve_joint_space_vision_provider()
                if _joint_vision_provider and (is_image or has_text):
                    if is_image:
                        request_object = {
                            "embedding_type": "joint_image",
                            "image_path": item["link"],
                            "vision_provider": _joint_vision_provider,
                            "metadata": {"id": id},
                        }
                        logger.debug(
                            f"Creating joint-space image embedding request "
                            f"({_joint_vision_provider}) for: {item['link']}"
                        )
                    else:
                        import re as _re
                        clean_text = _re.sub(r'<\s*/?end_of_utterance\s*>', '', str(item_text))
                        clean_text = _re.sub(r'<\s*end\s*_\s*of\s*_\s*utterance\s*>', '', clean_text).strip()
                        request_object = {
                            "embedding_type": "joint_text",
                            "input": clean_text,
                            "vision_provider": _joint_vision_provider,
                            "metadata": {"id": id},
                        }
                    append_to_jsonl(json.dumps(request_object), embedding_requests_file)
                    created_count += 1
                    continue

                if is_image and _supports_multimodal:
                    # Native multimodal embedding (Gemini Embedding 2, Cohere embed-v4, …)
                    # Embeds image + optional text caption in a single API call.
                    # Text and image share the same vector space.
                    image = item["link"]
                    import re as _re
                    clean_text = None
                    if has_text:
                        clean_text = _re.sub(r'<\s*/?end_of_utterance\s*>', '', str(item_text))
                        clean_text = _re.sub(r'<\s*end\s*_\s*of\s*_\s*utterance\s*>', '', clean_text).strip()
                        if not clean_text:
                            clean_text = None
                    request_object = {
                        "embedding_type": "multimodal",
                        "image_path": image,
                        "text": clean_text,
                        "model": _embed_provider.get_embedding_model(),
                        "task_type": DATASET_EMBEDDING_TASK_TYPE,
                        "metadata": {
                            "id": id,
                        },
                    }
                    logger.debug(f"Creating native multimodal embedding request for image: {image}")
                elif is_image and _is_parser_vision_available() and get_embedding_provider() == "ollama":
                    # Use parser service nomic-embed-vision for direct image embedding
                    # (shared 768-dim space with nomic-embed-text — only valid with Ollama embeddings)
                    image = item["link"]
                    request_object = {
                        "embedding_type": "parser_vision",
                        "image_path": image,
                        "metadata": {
                            "id": id,
                        },
                    }
                    logger.debug(f"Creating parser vision embedding request for image: {image}")
                elif is_image and not has_text and is_vision_embedding_enabled():
                    # Use vision embedding only when image has no text content
                    # (e.g., VLM captioning failed and no parser text available)
                    image = item["link"]
                    vision_model = get_vision_embedding_model()
                    request_object = {
                        "embedding_type": "image",
                        "image_input": image,
                        "model": vision_model,
                        "metadata": {
                            "id": id,
                        },
                    }
                    logger.debug(f"Creating vision embedding request for image: {image} with model: {vision_model}")
                elif has_text:
                    # Use text embedding when text content is available
                    # This covers: images with parser captions, PDFs, text files, etc.
                    from shared import get_embedding_model
                    text_model = get_embedding_model()

                    # Clean VLM artifacts that bias embeddings
                    import re as _re
                    clean_text = _re.sub(r'<\s*/?end_of_utterance\s*>', '', str(item_text))
                    clean_text = _re.sub(r'<\s*end\s*_\s*of\s*_\s*utterance\s*>', '', clean_text).strip()

                    # nomic-embed-vision is LiT-trained against "search_query:"-prefixed
                    # nomic-embed-text outputs. Without the prefix, text and image
                    # embeddings live in different regions of the 768-dim space and
                    # clustering separates images into a single cluster regardless of
                    # content. See ADR-046.
                    alignment_prefix = get_text_alignment_prefix(text_model)
                    if alignment_prefix:
                        clean_text = f"{alignment_prefix}{clean_text}"

                    request_object = {
                        "embedding_type": "text",
                        "input": clean_text,
                        "model": text_model,
                        "task_type": DATASET_EMBEDDING_TASK_TYPE,
                        "metadata": {
                            "id": id,
                        },
                    }
                else:
                    # No text and no vision embedding — skip this item
                    logger.warning(f"Skipping embedding for id {id}: no text content and vision embedding not enabled")
                    continue

                append_to_jsonl(json.dumps(request_object), embedding_requests_file)
                created_count += 1

            except StopIteration:
                file_not_finished = False
    
    if skipped_count > 0:
        logger.info(f"Embedding requests: {created_count} created, {skipped_count} skipped (pre-computed)")


def _l2_normalize(vec):
    """L2-normalize a vector, returning the input unchanged if its norm is zero.

    Image embeddings produced by the parser service (and CLIP / SigLIP2 vision
    providers) are already L2-normalised to unit length. Ollama's
    nomic-embed-text returns raw vectors. Without matching the normalisation
    on the text side, text and image embeddings end up with different
    magnitudes and clustering separates them spuriously.
    """
    norm_sq = 0.0
    for v in vec:
        norm_sq += v * v
    if norm_sq == 0.0:
        return vec
    inv = 1.0 / (norm_sq ** 0.5)
    return [v * inv for v in vec]


def create_object_identifier_to_embedding(embedding_responses_file):
    global _precomputed_embeddings

    # Start with pre-computed embeddings from OCR parser
    embedding_dict = dict(_precomputed_embeddings)
    
    if embedding_dict:
        logger.info(f"Starting with {len(embedding_dict)} pre-computed embeddings from OCR parser")

    # Check if responses file exists and has content
    if not os.path.exists(embedding_responses_file):
        logger.debug("No embedding responses file found")
        return embedding_dict
    
    if os.path.getsize(embedding_responses_file) == 0:
        logger.debug("Embedding responses file is empty")
        return embedding_dict

    skipped_count = 0

    with open(embedding_responses_file) as file:
        line = file.__iter__()
        file_not_finished = True

        while file_not_finished:
            try:
                embedding_json = json.loads(next(line))

                # Check the request type to determine how to parse response
                request_data = embedding_json[0]
                embedding_type = request_data.get("embedding_type", "text")

                if embedding_type in (
                    "image",
                    "parser_vision",
                    "multimodal",
                    "gemini_multimodal",
                    "joint_image",
                    "joint_text",
                ):
                    # Vision embedding response (already in compatible space)
                    logger.debug(f"Processing {embedding_type} embedding response")
                    embedding_response = embedding_json[1]
                elif get_embedding_provider() == "ollama":
                    # Text embedding response from Ollama
                    logger.debug("Processing Ollama text embedding response")
                    embedding_response = embedding_json[1]
                else:
                    # Text embedding response from OpenAI/Azure
                    logger.debug("Processing OpenAI/Azure text embedding response")
                    embedding_response = embedding_json[1]

                id = embedding_json[2]["id"]

                # Validate that the embedding is a list of numbers, not an error string
                if not isinstance(embedding_response, list):
                    logger.warning(f"Skipping non-list embedding for id {id}: type={type(embedding_response).__name__}")
                    skipped_count += 1
                    continue

                if len(embedding_response) == 0:
                    logger.warning(f"Skipping empty embedding for id {id}")
                    skipped_count += 1
                    continue

                # Check that elements are numeric (not error strings)
                if not all(isinstance(v, (int, float)) for v in embedding_response):
                    logger.warning(
                        f"Skipping invalid embedding for id {id}: "
                        f"contains non-numeric values (first element: {type(embedding_response[0]).__name__})"
                    )
                    skipped_count += 1
                    continue

                # Match nomic-embed-vision's L2-normalisation on the text side
                # so the two modalities share unit-length geometry. See ADR-046.
                if embedding_type == "text" and is_nomic_text_model(
                    request_data.get("model")
                ):
                    embedding_response = _l2_normalize(embedding_response)

                embedding_dict[id] = embedding_response

            except StopIteration:
                file_not_finished = False

            except (KeyError, IndexError, ValueError, TypeError) as e:
                logger.error(f"Error: {e} in embedding_json: {embedding_json}")
                skipped_count += 1
                continue

    if skipped_count > 0:
        logger.warning(f"Skipped {skipped_count} invalid/failed embeddings")
    logger.info(f"Total valid embeddings: {len(embedding_dict)} (including pre-computed)")
    return embedding_dict


EMBEDDING_BATCH_SIZE = int(os.environ.get("EMBEDDING_BATCH_SIZE", "50"))

# Per-provider image-batch sizes for multimodal embeds.
# Gemini's embed_content endpoint accepts up to 6 images per call; Cohere's
# v2 embed accepts up to 96 but we stay conservative to fit the 20MB cap.
_MULTIMODAL_BATCH_SIZES = {
    "gemini": 6,
    "cohere": 8,
}
_DEFAULT_MULTIMODAL_BATCH_SIZE = 6


def _multimodal_batch_size(provider_name: str) -> int:
    return _MULTIMODAL_BATCH_SIZES.get(provider_name, _DEFAULT_MULTIMODAL_BATCH_SIZE)


# Joint-space (CLIP / SigLIP2 / Nomic-Vision) batch size. The HF backends run
# in-process so the limit is GPU memory rather than an external API quota.
_JOINT_SPACE_BATCH_SIZE = int(os.environ.get("JOINT_SPACE_BATCH_SIZE", "16"))


async def _process_joint_space_batch(
    embedding_requests_file,
    embedding_responses_file,
):
    """Process joint-space (CLIP / SigLIP2) embedding requests.

    Both ``joint_text`` and ``joint_image`` requests are dispatched to the
    same vision provider — its text and image encoders share a vector space,
    so the resulting embeddings remain comparable across modalities.
    """
    from shared.vision_client import create_vision_client

    text_requests: list = []
    image_requests: list = []
    other_requests: list = []
    provider_name: str | None = None

    with open(embedding_requests_file) as f:
        for line in f:
            req = json.loads(line.strip())
            etype = req.get("embedding_type")
            if etype == "joint_text":
                text_requests.append(req)
                provider_name = provider_name or req.get("vision_provider")
            elif etype == "joint_image":
                image_requests.append(req)
                provider_name = provider_name or req.get("vision_provider")
            else:
                other_requests.append(req)

    if not text_requests and not image_requests:
        return False  # nothing to do — let the caller fall through

    if not provider_name:
        logger.error("Joint-space requests present but no vision_provider field set")
        return False

    logger.info(
        f"Joint-space embedding via {provider_name}: "
        f"{len(text_requests)} text, {len(image_requests)} image"
    )
    vision = create_vision_client(provider_name)
    model = vision.get_vision_embedding_model()

    # ─── Text batches ───────────────────────────────────────────────────
    for batch_start in range(0, len(text_requests), _JOINT_SPACE_BATCH_SIZE):
        batch = text_requests[batch_start : batch_start + _JOINT_SPACE_BATCH_SIZE]
        texts = [r["input"] for r in batch]
        try:
            vectors = await vision.text_embedding_async(texts, model)
        except Exception as e:
            logger.error(
                f"Joint-space text batch failed ({provider_name}): {e} — "
                "falling back to per-item"
            )
            vectors = []
            for r in batch:
                try:
                    vectors.append(await vision.text_embedding_async(r["input"], model))
                except Exception as e2:
                    logger.error(
                        f"Joint-space text item failed ({r.get('metadata')}): {e2}"
                    )
                    vectors.append(None)
        with open(embedding_responses_file, "a") as out:
            for r, vec in zip(batch, vectors):
                if vec is None:
                    continue
                out.write(json.dumps([r, vec, r.get("metadata", {})]) + "\n")

    # ─── Image batches ──────────────────────────────────────────────────
    if image_requests and hasattr(vision, "image_embedding_batch_async"):
        for batch_start in range(0, len(image_requests), _JOINT_SPACE_BATCH_SIZE):
            batch = image_requests[batch_start : batch_start + _JOINT_SPACE_BATCH_SIZE]
            paths = [_resolve_local_image_path(r["image_path"]) for r in batch]
            try:
                vectors = await vision.image_embedding_batch_async(paths, model)
            except Exception as e:
                logger.error(
                    f"Joint-space image batch failed ({provider_name}): {e} — "
                    "falling back to per-item"
                )
                vectors = []
                for p in paths:
                    try:
                        vectors.append(await vision.image_embedding_async(p, model))
                    except Exception as e2:
                        logger.error(f"Joint-space image item failed ({p}): {e2}")
                        vectors.append(None)
            with open(embedding_responses_file, "a") as out:
                for r, vec in zip(batch, vectors):
                    if vec is None:
                        continue
                    out.write(json.dumps([r, vec, r.get("metadata", {})]) + "\n")
    else:
        # Fallback: sequential per-image (Ollama vision provider has no batch API).
        for r in image_requests:
            try:
                local_path = _resolve_local_image_path(r["image_path"])
                vec = await vision.image_embedding_async(local_path, model)
            except Exception as e:
                logger.error(f"Joint-space image item failed ({r.get('image_path')}): {e}")
                continue
            with open(embedding_responses_file, "a") as out:
                out.write(json.dumps([r, vec, r.get("metadata", {})]) + "\n")

    # Rewrite the requests file without the joint-space entries so any
    # downstream processor (rare, but possible) only sees what it knows about.
    with open(embedding_requests_file, "w") as f:
        for req in other_requests:
            f.write(json.dumps(req) + "\n")

    return True


async def _process_multimodal_batch(
    embedding_requests_file,
    embedding_responses_file,
):
    """Process all embedding requests for a natively-multimodal provider.

    Handles both text and multimodal (image+text) requests. Text requests are
    batched via ``provider.embedding_async``. Multimodal requests prefer the
    provider's ``multimodal_embedding_batch_async`` when available and fall
    back to ``multimodal_embedding_async`` per item otherwise.

    Works with any provider whose ``supports_multimodal_embedding()`` returns
    True (Gemini, Cohere, …).
    """
    import aiofiles
    from shared.ai_client.factory import get_embedding_client

    provider = get_embedding_client()
    provider_name = getattr(provider, "provider_name", "multimodal")
    mm_batch_size = _multimodal_batch_size(provider_name)

    text_requests = []
    multimodal_requests = []

    with open(embedding_requests_file) as f:
        for line in f:
            req = json.loads(line.strip())
            etype = req.get("embedding_type")
            if etype in ("multimodal", "gemini_multimodal"):
                multimodal_requests.append(req)
            elif etype == "text":
                text_requests.append(req)
            else:
                # Fall back: treat anything with a text "input" as text.
                if req.get("input"):
                    text_requests.append(req)

    logger.info(
        f"{provider_name} batch embedding: {len(text_requests)} text, "
        f"{len(multimodal_requests)} multimodal requests"
    )

    # Per-batch ``task_type`` is read from the request rows. All dataset
    # embeddings carry ``CLUSTERING`` (set in ``create_embedding_requests_file``);
    # this kwarg is what makes Cohere route to its clustering subspace and what
    # makes Gemini select the matching task_type. Providers without the concept
    # silently pop it.
    text_task_type = (
        text_requests[0].get("task_type") if text_requests else None
    )
    mm_task_type = (
        multimodal_requests[0].get("task_type") if multimodal_requests else None
    )

    # --- Text embeddings (batched) ---
    if text_requests:
        model = text_requests[0]["model"]
        text_kwargs = {"task_type": text_task_type} if text_task_type else {}
        for batch_start in range(0, len(text_requests), EMBEDDING_BATCH_SIZE):
            batch = text_requests[batch_start : batch_start + EMBEDDING_BATCH_SIZE]
            texts = [r["input"] for r in batch]
            metas = [r.get("metadata", {}) for r in batch]

            batch_num = batch_start // EMBEDDING_BATCH_SIZE + 1
            total_batches = (len(text_requests) + EMBEDDING_BATCH_SIZE - 1) // EMBEDDING_BATCH_SIZE
            logger.info(f"{provider_name} text batch {batch_num}/{total_batches}: {len(batch)} items")

            try:
                embeddings = await provider.embedding_async(texts, model, **text_kwargs)
                with open(embedding_responses_file, "a") as out:
                    for req, emb, meta in zip(batch, embeddings, metas):
                        out.write(json.dumps([req, emb, meta]) + "\n")
            except Exception as e:
                logger.error(f"{provider_name} text batch {batch_num} failed: {e}")
                # Fall back to individual requests
                for req in batch:
                    try:
                        emb = await provider.embedding_async(req["input"], model, **text_kwargs)
                        meta = req.get("metadata", {})
                        with open(embedding_responses_file, "a") as out:
                            out.write(json.dumps([req, emb, meta]) + "\n")
                    except Exception as e2:
                        logger.error(f"{provider_name} individual text embedding failed for {meta}: {e2}")

    # --- Multimodal embeddings (image + optional text) ---
    if multimodal_requests:
        model = multimodal_requests[0].get("model") or provider.get_embedding_model()
        has_batch_api = hasattr(provider, "multimodal_embedding_batch_async")
        mm_kwargs = {"task_type": mm_task_type} if mm_task_type else {}

        for batch_start in range(0, len(multimodal_requests), mm_batch_size):
            batch = multimodal_requests[batch_start : batch_start + mm_batch_size]
            batch_num = batch_start // mm_batch_size + 1
            total_batches = (len(multimodal_requests) + mm_batch_size - 1) // mm_batch_size
            logger.info(f"{provider_name} multimodal batch {batch_num}/{total_batches}: {len(batch)} items")

            # Read image bytes for each item
            items_data = []
            for req in batch:
                image_path = req["image_path"]
                try:
                    if image_path.startswith(("http://", "https://")):
                        # Cloud object storage (GCS/S3): fetch over HTTP. A URL
                        # can't be opened as a local file — the cloud image bug.
                        import requests as _requests
                        _resp = await asyncio.to_thread(_requests.get, image_path, timeout=30)
                        _resp.raise_for_status()
                        file_bytes = _resp.content
                        ext = Path(urlparse(image_path).path).suffix.lower()
                    else:
                        local_path = _resolve_local_image_path(image_path)
                        async with aiofiles.open(local_path, "rb") as f:
                            file_bytes = await f.read()
                        ext = Path(local_path).suffix.lower()
                    mime_map = {
                        ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                        ".png": "image/png", ".gif": "image/gif",
                        ".webp": "image/webp", ".bmp": "image/bmp",
                    }
                    mime_type = mime_map.get(ext, "image/jpeg")

                    items_data.append({
                        "req": req,
                        "image_bytes": file_bytes,
                        "mime_type": mime_type,
                        "text": req.get("text"),
                    })
                except Exception as e:
                    logger.error(f"Failed to read image {image_path}: {e}")

            if not items_data:
                continue

            # Prefer the provider's native batch API (Cohere accepts many images
            # per request). Fall back to per-item calls for providers that
            # only expose the single-item API (or when the batch call fails).
            batched = False
            if has_batch_api:
                try:
                    embeddings = await provider.multimodal_embedding_batch_async(
                        items=items_data,
                        model=model,
                        **mm_kwargs,
                    )
                    with open(embedding_responses_file, "a") as out:
                        for item, emb in zip(items_data, embeddings):
                            meta = item["req"].get("metadata", {})
                            out.write(json.dumps([item["req"], emb, meta]) + "\n")
                    batched = True
                except Exception as e:
                    logger.warning(
                        f"{provider_name} multimodal batch call failed, "
                        f"falling back to per-item: {e}"
                    )

            if not batched:
                for item in items_data:
                    try:
                        emb = await provider.multimodal_embedding_async(
                            image_bytes=item["image_bytes"],
                            mime_type=item["mime_type"],
                            text=item["text"],
                            model=model,
                            **mm_kwargs,
                        )
                        meta = item["req"].get("metadata", {})
                        with open(embedding_responses_file, "a") as out:
                            out.write(json.dumps([item["req"], emb, meta]) + "\n")
                    except Exception as e:
                        logger.error(
                            f"{provider_name} multimodal embedding failed for "
                            f"{item['req'].get('image_path', '?')}: {e}"
                        )


# Legacy alias (older code paths may still import this).
_process_gemini_batch = _process_multimodal_batch


async def _process_embeddings_batch(
    embedding_requests_file,
    embedding_responses_file,
):
    """Process text embeddings in batches via Ollama /api/embed.

    Reads text embedding requests from the JSONL file, groups them into
    batches, and sends each batch in a single HTTP request.  Vision/image
    embedding requests are collected and processed separately via the
    standard bulk processor (they can't be batched).
    """
    import aiohttp
    from shared.ai_client.factory import get_embedding_client

    provider = get_embedding_client()

    # Separate text vs parser_vision vs other requests
    text_requests = []           # text embeddings
    parser_vision_requests = []  # parser service nomic-embed-vision
    other_requests = []          # lines that need the old bulk processor

    with open(embedding_requests_file) as f:
        for line in f:
            req = json.loads(line.strip())
            if req.get("embedding_type") == "text":
                text_requests.append(req)
            elif req.get("embedding_type") == "parser_vision":
                parser_vision_requests.append(req)
            else:
                other_requests.append(req)

    logger.info(
        f"Batch embedding: {len(text_requests)} text, "
        f"{len(parser_vision_requests)} parser_vision, "
        f"{len(other_requests)} other requests"
    )

    # --- Batch text embeddings via /api/embed ---
    if text_requests:
        model = text_requests[0]["model"]
        request_timeout = getattr(provider, "request_timeout", 300)
        connect_timeout = getattr(provider, "connect_timeout", 30)
        timeout = aiohttp.ClientTimeout(total=request_timeout, connect=connect_timeout)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            for batch_start in range(0, len(text_requests), EMBEDDING_BATCH_SIZE):
                batch = text_requests[batch_start : batch_start + EMBEDDING_BATCH_SIZE]
                texts = [r["input"] for r in batch]
                metas = [r.get("metadata", {}) for r in batch]

                batch_num = batch_start // EMBEDDING_BATCH_SIZE + 1
                total_batches = (len(text_requests) + EMBEDDING_BATCH_SIZE - 1) // EMBEDDING_BATCH_SIZE
                logger.info(f"Embedding batch {batch_num}/{total_batches}: {len(batch)} items")

                try:
                    embeddings = await provider.batch_embedding_async(
                        texts, model, session=session
                    )
                    # Write responses in the same format the bulk processor uses:
                    # [request_json, embedding_list, metadata_dict]
                    with open(embedding_responses_file, "a") as out:
                        for req, emb, meta in zip(batch, embeddings, metas):
                            out.write(json.dumps([req, emb, meta]) + "\n")
                except Exception as e:
                    logger.error(f"Batch embedding failed: {e}, falling back to individual requests")
                    # Fall back: write these to a temp file and use bulk processor
                    fallback_file = embedding_requests_file + ".fallback"
                    clear_file(fallback_file)
                    for req in batch:
                        append_to_jsonl(json.dumps(req), fallback_file)
                    await process_api_requests_from_file(
                        requests_filepath=fallback_file,
                        save_filepath=embedding_responses_file,
                    )
                    delete_file(fallback_file)

    # --- Parser vision (nomic-embed-vision via parser service) ---
    if parser_vision_requests:
        import aiohttp as _aiohttp
        import aiofiles
        from .data import OCR_PARSER_URL

        PV_BATCH_SIZE = 8
        logger.info(f"Processing {len(parser_vision_requests)} parser vision embedding requests")
        # First request may load the model — give it extra time
        pv_first_timeout = _aiohttp.ClientTimeout(total=300, connect=30)
        pv_timeout = _aiohttp.ClientTimeout(total=120, connect=15)

        async with _aiohttp.ClientSession() as pv_session:
            for batch_start in range(0, len(parser_vision_requests), PV_BATCH_SIZE):
                batch = parser_vision_requests[batch_start : batch_start + PV_BATCH_SIZE]
                batch_num = batch_start // PV_BATCH_SIZE + 1
                total_batches = (len(parser_vision_requests) + PV_BATCH_SIZE - 1) // PV_BATCH_SIZE
                is_first = batch_start == 0
                timeout = pv_first_timeout if is_first else pv_timeout

                logger.info(f"Parser vision batch {batch_num}/{total_batches}: {len(batch)} images")

                # Read all image bytes
                files_data = []
                for req in batch:
                    image_path = req["image_path"]
                    try:
                        local_path = _resolve_local_image_path(image_path)
                        async with aiofiles.open(local_path, "rb") as f:
                            file_bytes = await f.read()
                        files_data.append((req, file_bytes, Path(local_path).name))
                    except Exception as e:
                        logger.error(f"Failed to read image {image_path}: {e}")

                if not files_data:
                    continue

                # Use batch endpoint
                try:
                    data = _aiohttp.FormData()
                    for _, file_bytes, filename in files_data:
                        data.add_field(
                            "files", file_bytes,
                            filename=filename,
                            content_type="application/octet-stream",
                        )

                    async with pv_session.post(
                        f"{OCR_PARSER_URL}/embed-image-batch",
                        data=data,
                        timeout=timeout,
                    ) as resp:
                        result = await resp.json()

                    if result.get("success") and result.get("embeddings"):
                        embeddings = result["embeddings"]
                        succeeded = 0
                        with open(embedding_responses_file, "a") as out:
                            for (req, _, _), emb in zip(files_data, embeddings):
                                if emb is not None:
                                    meta = req.get("metadata", {})
                                    out.write(json.dumps([req, emb, meta]) + "\n")
                                    succeeded += 1
                                else:
                                    logger.warning(f"Null embedding for {req['image_path']}")
                        logger.info(f"Parser vision batch {batch_num}: {succeeded}/{len(files_data)} succeeded")
                    else:
                        logger.error(
                            f"Parser vision batch {batch_num} failed: "
                            f"{result.get('error', 'unknown error')}"
                        )
                except Exception as e:
                    logger.error(f"Parser vision batch {batch_num} error: {type(e).__name__}: {e}")

    # --- Non-text (vision) requests via standard bulk processor ---
    if other_requests:
        logger.info(f"Processing {len(other_requests)} non-text embedding requests via bulk processor")
        other_file = embedding_requests_file + ".other"
        clear_file(other_file)
        for req in other_requests:
            append_to_jsonl(json.dumps(req), other_file)
        await process_api_requests_from_file(
            requests_filepath=other_file,
            save_filepath=embedding_responses_file,
        )
        delete_file(other_file)


async def process_embeddings_requests(
    converted_data_file,
    embedding_requests_file,
    embedding_responses_file,
    new_files_with_identifiers=None,
    rate_limit_multiplier=0.75,
    logging_level=20,
):
    logger.info("STARTING EMBEDDING PROCESSING")

    # IMPORTANT: processing_server runs the WebSocket server, HTTP API
    # (/health, /progress/{id}), and this pipeline in one
    # asyncio.run(main()) event loop (main.py:1087). Any sync call here
    # parks the entire loop until it returns — /progress goes
    # unanswered and the app-server's progress fetch surfaces "Unable
    # to fetch progress" in the home tile. Push known-sync sections to
    # the default executor so the loop keeps serving requests during
    # them.

    # Pre-flight: check if the AI provider is reachable before doing any work
    from shared.ai_client.factory import get_embedding_client
    provider = get_embedding_client()
    if hasattr(provider, 'check_health'):
        healthy = await asyncio.to_thread(provider.check_health)
        if not healthy:
            provider_name = getattr(provider, 'provider_name', 'unknown')
            raise ConnectionError(
                f"AI provider '{provider_name}' is not reachable. "
                f"Cannot generate embeddings. Please ensure the service is running."
            )

    await asyncio.to_thread(
        create_embedding_requests_file,
        converted_data_file=converted_data_file,
        embedding_requests_file=embedding_requests_file,
        new_files_with_identifiers=new_files_with_identifiers,
    )
    await asyncio.to_thread(clear_file, embedding_responses_file)

    # Joint-space (CLIP / SigLIP2 / Nomic-Vision) path. When the user has
    # selected a joint-space vision model the request file contains
    # ``joint_text`` / ``joint_image`` records; route them through the
    # vision provider's text + image encoders (single shared space).
    if _resolve_joint_space_vision_provider() is not None:
        try:
            handled = await _process_joint_space_batch(
                embedding_requests_file, embedding_responses_file
            )
            if handled:
                logger.info("COMPLETED EMBEDDING PROCESSING via JOINT-SPACE VISION")
                delete_file(embedding_requests_file)
                return
        except Exception as e:
            logger.warning(f"Joint-space embedding failed, falling back: {e}")

    # Use the native multimodal path for any provider that supports it
    # (Gemini embed-2, Cohere embed-v4, …). Handles both text and image+text
    # embedding requests in a single provider-specific code path.
    if hasattr(provider, "supports_multimodal_embedding") and provider.supports_multimodal_embedding():
        try:
            provider_name = getattr(provider, "provider_name", "multimodal")
            logger.info(f"Using native multimodal embedding path ({provider_name})")
            await _process_multimodal_batch(
                embedding_requests_file, embedding_responses_file
            )
            logger.info(f"COMPLETED EMBEDDING PROCESSING via {provider_name.upper()} MULTIMODAL BATCH")
            delete_file(embedding_requests_file)
            return
        except Exception as e:
            logger.warning(f"Multimodal batch embedding failed, falling back to bulk processor: {e}")

    # Use batch embedding for Ollama (much faster than individual requests)
    if get_embedding_provider() == "ollama":
        try:
            from shared.ai_client.factory import get_embedding_client
            provider = get_embedding_client()
            if hasattr(provider, "batch_embedding_async"):
                logger.info("Using Ollama batch embedding path")
                await _process_embeddings_batch(
                    embedding_requests_file, embedding_responses_file
                )
                logger.info("COMPLETED EMBEDDING PROCESSING via BATCH")
                delete_file(embedding_requests_file)
                return
        except Exception as e:
            logger.warning(f"Batch embedding setup failed, falling back to bulk processor: {e}")

    # Extract parser_vision requests before calling bulk processor
    # (bulk processor doesn't know how to handle parser_vision)
    await _extract_and_process_parser_vision(
        embedding_requests_file, embedding_responses_file
    )

    # Standard bulk processor path (OpenAI, Azure, or fallback)
    logger.info(f"CALLING BULK PROCESSOR for EMBEDDING requests - File: {embedding_requests_file}")
    await process_api_requests_from_file(
        requests_filepath=embedding_requests_file,
        save_filepath=embedding_responses_file,
    )

    logger.info("COMPLETED EMBEDDING PROCESSING via BULK PROCESSOR")
    delete_file(embedding_requests_file)


async def _extract_and_process_parser_vision(embedding_requests_file, embedding_responses_file):
    """Extract parser_vision requests from the JSONL file, process them, and
    rewrite the file without those requests so the bulk processor can handle the rest."""
    remaining = []
    pv_requests = []

    if not os.path.exists(embedding_requests_file):
        return

    with open(embedding_requests_file) as f:
        for line in f:
            req = json.loads(line.strip())
            if req.get("embedding_type") == "parser_vision":
                pv_requests.append(req)
            else:
                remaining.append(line)

    if not pv_requests:
        return

    logger.info(f"Processing {len(pv_requests)} parser_vision requests before bulk processor")

    import aiohttp as _aiohttp
    import aiofiles
    from .data import OCR_PARSER_URL

    PV_BATCH_SIZE = 8
    pv_first_timeout = _aiohttp.ClientTimeout(total=300, connect=30)
    pv_timeout = _aiohttp.ClientTimeout(total=120, connect=15)

    async with _aiohttp.ClientSession() as pv_session:
        for batch_start in range(0, len(pv_requests), PV_BATCH_SIZE):
            batch = pv_requests[batch_start : batch_start + PV_BATCH_SIZE]
            is_first = batch_start == 0
            timeout = pv_first_timeout if is_first else pv_timeout

            files_data = []
            for req in batch:
                image_path = req["image_path"]
                try:
                    local_path = _resolve_local_image_path(image_path)
                    async with aiofiles.open(local_path, "rb") as f:
                        file_bytes = await f.read()
                    files_data.append((req, file_bytes, Path(local_path).name))
                except Exception as e:
                    logger.error(f"Failed to read image {image_path}: {e}")

            if not files_data:
                continue

            try:
                data = _aiohttp.FormData()
                for _, file_bytes, filename in files_data:
                    data.add_field(
                        "files", file_bytes,
                        filename=filename,
                        content_type="application/octet-stream",
                    )

                async with pv_session.post(
                    f"{OCR_PARSER_URL}/embed-image-batch",
                    data=data,
                    timeout=timeout,
                ) as resp:
                    result = await resp.json()

                if result.get("success") and result.get("embeddings"):
                    with open(embedding_responses_file, "a") as out:
                        for (req, _, _), emb in zip(files_data, result["embeddings"]):
                            if emb is not None:
                                meta = req.get("metadata", {})
                                out.write(json.dumps([req, emb, meta]) + "\n")
                else:
                    logger.error(
                        f"Parser vision batch failed: {result.get('error', 'unknown error')}"
                    )
            except Exception as e:
                logger.error(f"Parser vision batch error: {type(e).__name__}: {e}")

    # Rewrite requests file without parser_vision entries
    with open(embedding_requests_file, "w") as f:
        for line in remaining:
            f.write(line)
