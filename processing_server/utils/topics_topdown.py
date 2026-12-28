"""
Top-down topic extraction: cluster first, then label clusters with LLM.

Instead of extracting topics per-item (O(n) LLM calls), this module samples
representative items from each HDBSCAN cluster and asks the LLM for a single
concise topic label per cluster (O(k) calls).
"""

import json
import os
import re

import numpy as np
from shared.ai_client import get_chat_completion_response, get_chat_completion_response_async, get_chat_model
from shared.ai_client.settings import get_chat_provider
from shared.database import get_database, Object, Dataset
from shared.utils.logging import get_logger

logger = get_logger()

# Maximum retries when the LLM returns a duplicate label
_MAX_RELABEL_ATTEMPTS = 2

# Threshold for fuzzy/semantic near-duplicate detection (Jaccard word overlap)
_SIMILARITY_THRESHOLD = 0.5

# Member ids per embedding query in _get_nearest_to_centroid.
_MEMBER_PAGE_SIZE = 2000


def _get_nearest_to_centroid(dataset_id, member_ids, centroid_embedding, n=10):
    """Return the N object IDs nearest to the centroid by cosine distance."""
    centroid = np.array(centroid_embedding)
    centroid_norm = np.linalg.norm(centroid)
    if centroid_norm == 0:
        return member_ids[:n]

    def _member_rows():
        # IN-list pages: a large cluster of a 100k-row dataset would
        # otherwise be one long statement (statement_timeout) with more
        # binds than the driver allows.
        ids = list(member_ids)
        with next(get_database()) as session:
            for i in range(0, len(ids), _MEMBER_PAGE_SIZE):
                yield from (
                    session.query(Object.id, Object.embedding)
                    .filter(
                        Object.id.in_(ids[i : i + _MEMBER_PAGE_SIZE]),
                        Object.dataset_id == dataset_id,
                    )
                    .all()
                )

    scored = []
    for obj_id, emb in _member_rows():
        if emb is None:
            continue
        emb_arr = np.array(emb if isinstance(emb, list) else json.loads(emb))
        emb_norm = np.linalg.norm(emb_arr)
        if emb_norm == 0:
            continue
        similarity = np.dot(centroid, emb_arr) / (centroid_norm * emb_norm)
        scored.append((obj_id, similarity))

    # Sort by similarity desc, with obj_id asc as a stable tie-breaker so
    # ties resolve the same way across runs.
    scored.sort(key=lambda x: (-x[1], x[0]))
    return [obj_id for obj_id, _ in scored[:n]]


def _get_object_texts(object_ids):
    """Query title/text — plus image link + group — for sampled items.

    The image fields let a vision-capable chat model label image clusters
    from the actual pictures instead of just their filenames.
    """
    with next(get_database()) as session:
        objects = (
            session.query(
                Object.id, Object.title, Object.text,
                Object.image, Object.link, Object.group,
            )
            .filter(Object.id.in_(object_ids))
            .all()
        )
    return {
        obj.id: {
            "title": obj.title or "",
            "text": str(obj.text or "")[:500],
            "image": obj.image or obj.link or "",
            "group": obj.group or "",
        }
        for obj in objects
    }


def _chat_supports_vision():
    """True when the configured chat model can accept image inputs.

    The allowlist lives in ``shared.ai_client.vision_chat`` (ADR-080) so the
    v2 engine's caption lane and labeller take the same decision; text-only
    / unknown models → False, so labeling falls back to the title/text path.
    """
    from shared.ai_client.vision_chat import chat_supports_vision

    try:
        return chat_supports_vision(get_chat_provider(), get_chat_model())
    except Exception:
        return False


def _local_image_roots(dataset_id):
    """The directories this dataset's items may point into with ``file://``
    image refs (``shared.live_sources.dataset_local_roots``: a watched
    folder, a git / Drive working tree), or None for every other kind of
    dataset — a CSV row's ``image`` / ``link`` column is user data and is
    never read from the worker's disk. Never raises."""
    try:
        from shared.live_sources import dataset_local_roots

        with next(get_database()) as session:
            dataset = session.query(Dataset).filter(Dataset.id == dataset_id).first()
        if dataset is None:
            return None
        return dataset_local_roots(dataset) or None
    except Exception as e:
        logger.debug(f"topic-labeling: no local image roots for dataset {dataset_id}: {e}")
        return None


def _is_local_image_ref(image_ref) -> bool:
    text = str(image_ref or "").strip()
    return text.startswith("file://") or (
        bool(text) and "://" not in text and not text.startswith("data:")
    )


def _image_to_b64(image_ref, local_roots=None):
    """Read an image (GCS/HTTP URL, or a local/file path of a FILE-source
    dataset) → (base64, mime).

    Backed by the shared media fetcher (``shared.ingest.media.fetch_media``:
    SSRF guard, timeout, size cap). A local path is opened only when
    ``local_roots`` (``_local_image_roots``) is given and the real path is
    inside one of them; otherwise it is refused. Returns None on any
    failure so labeling degrades to text rather than erroring.
    """
    from shared.ai_client.vision_chat import image_to_b64

    try:
        ref = image_ref
        allow_local = False
        if _is_local_image_ref(ref):
            if not local_roots:
                logger.debug(f"topic-labeling: local image ref {ref!r} refused (not a file-source dataset)")
                return None
            from shared.live_sources import contained_local_file

            path, reason = contained_local_file(ref, local_roots)
            if path is None:
                logger.warning(f"topic-labeling: local image ref {ref!r} refused: {reason}")
                return None
            ref, allow_local = f"file://{path}", True
        return image_to_b64(ref, allow_local=allow_local)
    except Exception as e:
        logger.warning(f"topic-labeling: could not read image {image_ref}: {e}")
        return None


def _build_vision_user_content(sample_items, provider, max_images=6, local_roots=None):
    """Provider-specific multimodal user message (text + up to N images).

    Returns the message ``content`` value, or None if no image could be
    attached (caller then falls back to the text-only path).
    """
    images, text_lines = [], []
    for it in sample_items.values():
        is_img = str(it.get("group", "")).startswith("image") and it.get("image")
        if is_img and len(images) < max_images:
            enc = _image_to_b64(it["image"], local_roots)
            if enc:
                images.append(enc)
        line = f"Title: {it.get('title', '')}\n{it.get('text', '')}".strip()
        if line:
            text_lines.append(line)
    if not images:
        return None
    text_part = (
        "Below are representative samples from ONE cluster — the images, "
        "plus any titles/text. Base your label on what the images actually show."
    )
    if text_lines:
        text_part += "\n---\n" + "\n---\n".join(text_lines)
    if provider == "anthropic":
        content = [{"type": "text", "text": text_part}]
        content += [
            {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}
            for b64, mime in images
        ]
        return content
    if provider == "openai":
        content = [{"type": "text", "text": text_part}]
        content += [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
            for b64, mime in images
        ]
        return content
    return None


def _word_set(label):
    """Tokenize a label into a set of lowercase words for overlap comparison."""
    return set(re.findall(r'[a-z]+', label.lower()))


def _is_semantically_similar(new_label, existing_labels):
    """Check if new_label is semantically too similar to any existing label.

    Uses Jaccard word overlap — if more than _SIMILARITY_THRESHOLD of the
    words are shared, the labels are considered near-duplicates.
    Also catches cases where one label is a substring/prefix of another.
    """
    new_words = _word_set(new_label)
    if not new_words:
        return False

    for existing in existing_labels:
        existing_words = _word_set(existing)
        if not existing_words:
            continue

        # Substring check: "conceptual relationships subtopic" contains "conceptual relationships"
        if new_label in existing or existing in new_label:
            return True

        # Jaccard word overlap
        intersection = new_words & existing_words
        union = new_words | existing_words
        if len(union) > 0 and len(intersection) / len(union) >= _SIMILARITY_THRESHOLD:
            return True

    return False


async def _llm_label_cluster(sample_texts, item_type, cluster_size, existing_labels=None, local_roots=None):
    """Single LLM call to label a cluster from representative samples.

    When *existing_labels* is provided the prompt instructs the LLM to pick a
    label that is semantically distinct from all previously assigned labels.
    *local_roots* (``_local_image_roots``) says where this dataset's local
    image refs may be read from; None means never.
    """
    item_type = item_type or "item"

    samples_block = "\n---\n".join(
        f"Title: {t['title']}\n{t['text']}" for t in sample_texts.values()
    )

    # Build the system instruction
    parts = []

    if existing_labels:
        labels_list = ", ".join(f'"{l}"' for l in sorted(existing_labels))
        parts.append(
            f"Already used labels: {labels_list}. "
            "Your label MUST be completely different — no shared words."
        )

    parts.append(
        f"Below are {len(sample_texts)} samples from a cluster of {cluster_size} {item_type}s. "
        "Read the samples carefully and pick a 2-3 word label that describes what THESE samples "
        "actually have in common — their subject matter, theme, or shared topic. "
        "Stay grounded in the samples; do not impose a domain that isn't present. "
        "If the samples are nonsense or have no clear shared theme, reply with: unclear theme. "
        "Reply with ONLY the label, lowercase. No explanation, no punctuation, no markdown. "
        "Format examples (these illustrate format only — do NOT copy their topic): "
        "financial scandals, summer recipes, urban planning, family conflict, "
        "ancient pottery, jazz musicians, tax policy, hiking trails. "
        "Bad: the abstract theme, this cluster is about, **bold text**"
    )

    system_msg = " ".join(parts)

    try:
        # IMPORTANT: must be the async variant. processing_server runs
        # the WebSocket server, HTTP API, and the pipeline all in one
        # asyncio.run(main()) event loop (main.py:1087). A blocking
        # sync LLM call here parks the entire process — /health and
        # /progress/{id} stop responding, which shows up as a dataset
        # stalling with the home tile showing no
        # progress and the app-server returning "Unable to fetch
        # progress" (2s timeout on the /progress/{id} forward).
        # When the chat model can see images and this cluster contains images,
        # send the pictures so the label reflects what they actually show
        # (e.g. "handwritten sevens") instead of their filenames. Falls back
        # to the text/title block for text-only models or if fetching fails.
        user_content = samples_block
        if _chat_supports_vision():
            vision_content = _build_vision_user_content(
                sample_texts, get_chat_provider(), local_roots=local_roots
            )
            if vision_content is not None:
                user_content = vision_content

        response = await get_chat_completion_response_async(
            model=get_chat_model(),
            messages=[
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_content},
            ],
            temperature=0,
        )
        label = response.strip().lower().strip('"\'.,;:')
        # Take first phrase if delimited
        if "|" in label:
            label = label.split("|")[0].strip()
        # Strip markdown bold/italic
        label = re.sub(r'\*+', '', label)
        # Replace underscores with spaces
        label = label.replace('_', ' ')
        # Strip file extensions
        label = re.sub(r'\.\w{2,4}\b', '', label).strip()
        # Strip colons and everything before
        if ':' in label:
            label = label.split(':', 1)[-1].strip()
        # Remove leading numbers, bullets, dashes
        label = re.sub(r'^[\d\.\-\*\#]+\s*', '', label).strip()
        # Remove sentences — take only text before first period
        if '.' in label:
            label = label.split('.')[0].strip()
        # Remove stray punctuation
        label = re.sub(r'[,;!\?\(\)\[\]\{\}]', '', label).strip()
        # Collapse multiple spaces
        label = re.sub(r'\s+', ' ', label).strip()
        # Keep only first 3 words max
        words = label.split()
        if len(words) > 3:
            label = ' '.join(words[:3])
        if not label or len(label) < 3:
            label = "unlabeled cluster"
        return label
    except Exception as e:
        logger.error(f"LLM labeling failed: {e}")
        return "unlabeled cluster"


async def extract_topics_topdown(
    dataset_id, cluster_info, item_type=None, sample_size=10,
    prior_labels=None, sample_fn=None,
):
    """
    For each cluster, sample N items nearest centroid, ask LLM for topic label.

    The prompt includes already-assigned labels so the LLM avoids duplicates.
    Both exact duplicates AND semantically similar labels (high word overlap
    or substring matches) trigger re-prompting.

    Args:
        dataset_id: Dataset ID
        cluster_info: from run_hdbscan_clustering — {cluster_id: {centroid_embedding, member_ids, size}}
        item_type: dataset.description for prompt context
        sample_size: items to sample per cluster for LLM
        prior_labels: optional set of labels from parent/sibling levels to
            avoid semantic duplication across the full hierarchy
        sample_fn: optional ``(member_ids, centroid_embedding, n) -> {id:
            {title, text, image, group}}`` replacing the legacy object-table
            sampler (the v2 engine samples its items in memory)

    Returns:
        {topic_label: {cluster_id, member_ids, centroid_embedding, size}}
    """
    if not cluster_info:
        logger.warning("No clusters to label")
        return {}

    logger.info(f"Top-down topic extraction: labeling {len(cluster_info)} clusters (sample_size={sample_size})")

    topic_data = {}
    # Merge any prior labels (from parent/sibling levels) with this level's labels
    seen_labels = set(prior_labels) if prior_labels else set()
    # Where sampled items' file:// image refs may be read from (file-source
    # datasets only); None for a CSV / push / generated dataset.
    local_roots = _local_image_roots(dataset_id)

    for cluster_id, info in sorted(cluster_info.items()):
        # Sample nearest items to centroid
        if sample_fn is not None:
            sample_texts = sample_fn(info["member_ids"], info["centroid_embedding"], sample_size)
        else:
            nearest_ids = _get_nearest_to_centroid(
                dataset_id, info["member_ids"], info["centroid_embedding"], n=sample_size
            )
            sample_texts = _get_object_texts(nearest_ids)

        if not sample_texts:
            logger.warning(f"Cluster {cluster_id}: no text found for samples, skipping")
            continue

        # First attempt — pass existing labels so LLM knows what to avoid
        label = await _llm_label_cluster(sample_texts, item_type, info["size"],
                                         existing_labels=seen_labels if seen_labels else None,
                                         local_roots=local_roots)

        # Re-prompt on exact duplicates OR semantic near-duplicates
        attempts = 0
        while (label in seen_labels or _is_semantically_similar(label, seen_labels)) \
                and attempts < _MAX_RELABEL_ATTEMPTS:
            attempts += 1
            reason = "duplicate" if label in seen_labels else "semantically similar"
            logger.info(
                f"Cluster {cluster_id}: {reason} label \"{label}\", "
                f"re-prompting (attempt {attempts}/{_MAX_RELABEL_ATTEMPTS})"
            )
            label = await _llm_label_cluster(sample_texts, item_type, info["size"],
                                             existing_labels=seen_labels,
                                             local_roots=local_roots)

        # Final fallback — only disambiguate an EXACT duplicate. The topic map
        # is keyed by the label string, so two *distinct* labels (even if
        # word-similar, e.g. "handwritten digit six" vs "handwritten digit
        # four") never collide and need no suffix. Appending a cluster id to a
        # merely-similar label reads as a false index — "six (1)" looks like it
        # names the digit when 1 is just the HDBSCAN cluster id — so leave
        # similar-but-distinct labels clean and only tag true collisions.
        # (The re-prompt loop above still uses semantic similarity to push the
        # LLM toward distinct labels; this only changes the last-resort suffix.)
        if label in seen_labels:
            label = f"{label} ({cluster_id})"
            logger.warning(f"Cluster {cluster_id}: duplicate label, disambiguating as \"{label}\"")

        seen_labels.add(label)

        topic_data[label] = {
            "cluster_id": cluster_id,
            "member_ids": info["member_ids"],
            "centroid_embedding": info["centroid_embedding"],
            "size": info["size"],
        }

        logger.info(f"Cluster {cluster_id} ({info['size']} items) → \"{label}\"")

    logger.info(f"Top-down topic extraction complete: {len(topic_data)} topics labeled")
    return topic_data
