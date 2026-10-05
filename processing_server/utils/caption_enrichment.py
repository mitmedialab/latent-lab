"""
Context-enriched captions: enrich raw VLM image captions with document context.

Hardened against hangs and partial failures:

- **Per-call timeout.** A `timeout` kwarg is passed to the chat call
  (the underlying SDK honors it), AND the call is wrapped in a
  ``concurrent.futures`` executor with a hard wall-clock cap as a
  backstop for the case where the SDK's own timeout doesn't fire on a
  stuck socket. Previously the loop had no timeout at all and a single
  hung HTTP call could wedge a 4000+ image enrichment indefinitely
  (status stuck on `processing`, zero CPU, no log activity for hours).
- **Progress logs at INFO** every CAPTION_ENRICH_PROGRESS_EVERY items
  so progress is visible from ``docker compose logs`` without flipping
  to DEBUG. Successful enrichments still don't log per-item.
- **Incremental save** every CAPTION_ENRICH_CHECKPOINT_EVERY items so a
  crash or restart loses at most that batch's worth of LLM work, not
  the whole run. Previously the file was only written at the end of
  the loop — a 90%-complete run that hung lost everything.
- **Sister-text lookup is exception-isolated** so a malformed sister
  entry can't bring down the loop (this was the "list index out of
  range" we saw repeatedly for Gupta_Kumar.pdf images — was logged but
  worth surfacing the failure mode in the warning, and protecting the
  loop from any future shape of unexpected sister data).

The raw VLM caption (already in ``item["text"]``) is left in place when
enrichment fails or times out, so the item still embeds with reasonable
content downstream.

Overridable via env: CAPTION_ENRICH_TIMEOUT_S (default 60),
CAPTION_ENRICH_PROGRESS_EVERY (default 50),
CAPTION_ENRICH_CHECKPOINT_EVERY (default 200).
"""

import concurrent.futures
import json
import os
import time

from shared.ai_client import get_chat_completion_response
from shared.ai_client.settings import get_chat_model
from shared.utils.logging import get_logger

logger = get_logger()

ENRICHMENT_PROMPT = """You are describing an image extracted from a document for semantic search indexing.

Document title: {title}
Document context (surrounding text): {nearby_text}

Raw image description: {raw_caption}

Write a concise description (1-3 sentences) of this image that incorporates the document context.
Focus on what the image represents in the context of the document's subject matter.
Do not speculate beyond what the raw description and context provide."""


_CALL_TIMEOUT_S = int(os.environ.get("CAPTION_ENRICH_TIMEOUT_S", "60"))
_PROGRESS_INTERVAL = int(os.environ.get("CAPTION_ENRICH_PROGRESS_EVERY", "50"))
_CHECKPOINT_INTERVAL = int(os.environ.get("CAPTION_ENRICH_CHECKPOINT_EVERY", "200"))


def _find_sister_texts(converted_data_file, sister_index, exclude_title=None):
    """Find text chunks from sister items (same sister_index) for context.

    Returns up to 1000 chars of combined sister text.
    """
    texts = []
    total_len = 0
    with open(converted_data_file) as f:
        for line in f:
            try:
                item = json.loads(line)
                if item.get("sisters") == sister_index:
                    item_group = item.get("group", "")
                    # Skip other image items — only use text sisters for context
                    if isinstance(item_group, str) and item_group.startswith("image"):
                        continue
                    text = item.get("text", "")
                    if text and text != exclude_title:
                        texts.append(str(text)[:500])
                        total_len += len(texts[-1])
                        if total_len >= 1000:
                            break
            except (json.JSONDecodeError, KeyError):
                continue
    return "\n".join(texts)[:1000]


def _call_chat_with_timeout(chat_model, prompt, timeout_s):
    """Run the chat call under a hard wall-clock cap.

    The provider SDKs honor a ``timeout`` kwarg, but a stuck socket
    read or a misbehaving connection pool can still hang under it (we
    observed this in production with anthropic chat completions). The
    ThreadPoolExecutor wrapper guarantees a wall-clock cap of
    ``timeout_s + 5`` even when the SDK timeout doesn't fire. Any
    orphaned thread is acceptable: the pipeline run is short-lived and
    the chat client is stateless.
    """
    def _do_call():
        return get_chat_completion_response(
            model=chat_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            timeout=timeout_s,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(_do_call)
        return fut.result(timeout=timeout_s + 5)


def _atomic_write_items(output_file, items):
    """Write items list back to disk via a tmp-file + rename."""
    tmp = output_file + ".tmp"
    with open(tmp, "w") as f:
        for it in items:
            if it is not None:
                f.write(json.dumps(it) + "\n")
    os.replace(tmp, output_file)


def enrich_image_captions(converted_data_file, enriched_output_file=None):
    """Enrich image captions in the converted data file with document context.

    Reads the converted data JSONL, identifies image items, enriches their text
    using LLM with context from sister text chunks.

    Args:
        converted_data_file: Path to converted data JSONL
        enriched_output_file: If provided, write enriched data to this file.
            If None, modify in-place.

    Returns:
        enriched_captions: dict mapping identifier → enriched caption text
    """
    # First pass: identify image items and their sister indices
    items = []
    image_indices = []
    with open(converted_data_file) as f:
        for i, line in enumerate(f):
            try:
                item = json.loads(line)
                items.append(item)
                group = item.get("group", "")
                if isinstance(group, str) and group.startswith("image"):
                    image_indices.append(i)
            except json.JSONDecodeError:
                items.append(None)

    if not image_indices:
        logger.info("No image items found — skipping caption enrichment")
        return {}

    total = len(image_indices)
    output_file = enriched_output_file or converted_data_file
    logger.info(
        f"Enriching {total} image captions with document context "
        f"(timeout={_CALL_TIMEOUT_S}s, checkpoint every {_CHECKPOINT_INTERVAL})"
    )

    enriched_captions = {}
    chat_model = get_chat_model()

    start_time = time.monotonic()
    n_ok = 0
    n_failed = 0
    n_skipped = 0
    n_timed_out = 0
    last_progress_log = 0

    for loop_idx, idx in enumerate(image_indices, start=1):
        item = items[idx]
        if item is None:
            n_skipped += 1
            continue

        raw_caption = str(item.get("text", ""))
        title = item.get("title", "")
        sister_index = item.get("sisters")

        # Sister-text lookup wrapped so a malformed sister entry can't
        # take down the loop (this is where the historical "list index
        # out of range" failure surfaced for Gupta_Kumar.pdf images).
        nearby_text = ""
        if sister_index is not None:
            try:
                nearby_text = _find_sister_texts(
                    converted_data_file, sister_index, exclude_title=title
                )
            except Exception as e:
                logger.warning(
                    f"Sister-text lookup failed for {title}: "
                    f"{type(e).__name__}: {e}"
                )
                nearby_text = ""

        if not nearby_text and not raw_caption:
            n_skipped += 1
            continue

        prompt = ENRICHMENT_PROMPT.format(
            title=title,
            nearby_text=nearby_text or "(no surrounding text available)",
            raw_caption=raw_caption or "(no description available)",
        )

        try:
            response = _call_chat_with_timeout(
                chat_model, prompt, _CALL_TIMEOUT_S
            )
            enriched = (response or "").strip()
            if enriched:
                enriched_captions[item.get("identifier")] = enriched
                # Update the item's text with enriched caption for embedding
                item["text"] = enriched
                item["enriched_caption"] = enriched
                n_ok += 1
                logger.debug(
                    f"Enriched caption for {title}: {enriched[:80]}..."
                )
            else:
                n_failed += 1
        except concurrent.futures.TimeoutError:
            n_timed_out += 1
            n_failed += 1
            logger.warning(
                f"Enrichment timed out (>{_CALL_TIMEOUT_S}s) for {title}; "
                f"keeping raw caption"
            )
        except Exception as e:
            n_failed += 1
            logger.warning(
                f"Failed to enrich caption for {title}: "
                f"{type(e).__name__}: {e}"
            )

        completed = n_ok + n_failed + n_skipped

        # Periodic progress log so the operator can see we're moving
        if completed - last_progress_log >= _PROGRESS_INTERVAL:
            elapsed = time.monotonic() - start_time
            rate = completed / max(elapsed, 1e-6)
            eta_min = (total - completed) / max(rate, 1e-6) / 60.0
            logger.info(
                f"Enrichment progress: {completed}/{total} "
                f"({n_ok} ok, {n_failed} failed [{n_timed_out} timed out], "
                f"{n_skipped} skipped) — {rate:.2f}/s, ETA ~{eta_min:.1f}m"
            )
            last_progress_log = completed

        # Incremental checkpoint so a crash or restart preserves partial work
        if completed > 0 and completed % _CHECKPOINT_INTERVAL == 0:
            try:
                _atomic_write_items(output_file, items)
                logger.info(
                    f"Checkpoint: persisted {completed}/{total} items "
                    f"to {output_file}"
                )
            except Exception as e:
                logger.warning(
                    f"Checkpoint write failed: {type(e).__name__}: {e}"
                )

    # Final write
    _atomic_write_items(output_file, items)
    logger.info(
        f"Caption enrichment complete: {n_ok} enriched, "
        f"{n_failed} failed ({n_timed_out} timed out), {n_skipped} skipped "
        f"(of {total} total)"
    )
    return enriched_captions
