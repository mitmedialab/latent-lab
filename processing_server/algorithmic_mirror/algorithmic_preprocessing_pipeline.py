import asyncio
import os
import pandas as pd
from io import StringIO
from pathlib import Path
from dotenv import load_dotenv
from concurrent.futures import ThreadPoolExecutor, as_completed
from utils.data import get_data_from_csv
from shared.utils.logging import get_logger
from shared.storage.operations import upload_csv
from shared.ai_client import get_chat_completion_response, get_chat_model

# Import refactored pipelines
from algorithmic_mirror.netflix_pipeline import process_netflix_df
from algorithmic_mirror.youtube_pipeline import process_youtube_df
from algorithmic_mirror.tiktok_pipeline import process_tiktok_df_async
from algorithmic_mirror.text_cleanup import clean_text, is_placeholder

logger = get_logger()

class HarmonizationError(Exception):
    """A row's rewrite failed; the raw text is used instead."""


def harmonize_text(title, text, model=None):
    """One LLM rewrite. ``model`` is the deployment's configured chat model
    (AI Settings → CHAT_MODEL) — never a hard-coded name: this used to send
    "gpt-4o" to whatever provider was configured, which on an Anthropic
    deployment was a 404 for every single row."""
    model = model or get_chat_model()
    # One plain English phrase in the style of a short video title, so a
    # caption, a synopsis and a YouTube description all read alike and the
    # map clusters by subject, not by platform (the Mirror study's target
    # style; a text-only platform classifier fell from 0.80 to 0.71).
    system_prompt = (
        "You rewrite descriptions of media people watched into one plain English phrase "
        "of about 4 to 15 words, like a short, descriptive video title. "
        "Translate anything that is not English. "
        "Name the subject directly; never say 'video', 'episode', 'movie' or 'this'. "
        "Fold the meaning of hashtags into the phrase and drop the tags themselves, "
        "emoji, @handles, calls to action and platform words (YouTube, TikTok, Netflix, "
        "Shorts, creator jargon). "
        "Keep public figures, bands, shows and brands by name; replace private people "
        "and small creators with a generic role such as 'a creator duo' or 'a high-school girl'. "
        "Reply with the phrase only."
    )
    user_prompt = f"Title: {title}\n\nDescription:\n{text}"
    try:
        summary = get_chat_completion_response(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            temperature=0.3,
            max_tokens=60
        )
        return clean_text(summary.strip().strip('"'))
    except Exception as e:
        raise HarmonizationError(f"{title!r}: {e}") from e


# Harmonisation is one chat call per row; this many rows go to the thread
# pool between two progress reports.
HARMONIZE_BATCH = 32


def _harmonize_batch(records, model):
    """Harmonise a batch concurrently. Returns ``(texts, failures, first_error)``
    — texts in order (a failed row keeps its raw text), how many failed, and
    the first error message, so the caller can log one line per batch rather
    than one per row."""
    texts = [None] * len(records)
    failures, first_error = 0, None
    with ThreadPoolExecutor(max_workers=16) as executor:
        futures = {
            executor.submit(harmonize_text, row["title"], row["text"], model): i
            for i, row in enumerate(records)
        }
        for future in as_completed(futures):
            i = futures[future]
            try:
                # an empty rewrite keeps the (cleaned) raw text
                texts[i] = future.result() or records[i].get("text") or ""
            except Exception as e:
                failures += 1
                first_error = first_error or str(e)
                texts[i] = records[i].get("text") or ""
    return texts, failures, first_error


async def _noop_report(step_key, fraction=None, message=None):
    return None


async def algorithmic_preprocessing_pipeline(sparse_dataset, report=None):
    """Enrich (per-platform metadata) then harmonise (LLM rewrite) the sparse
    CSV the merge endpoint uploaded, write it back (the rebuild source for a
    later /reprocess), and return the enriched rows for this run's pipeline.

    ``report(step_key, fraction, message)`` is awaited at every stage
    boundary and periodically inside the long ones; parallel_processor
    routes it to send_progress_update. Everything synchronous — the
    YouTube / Netflix thread pools and every harmonisation batch — runs
    via asyncio.to_thread so the processing server's event loop (which
    also serves the progress HTTP API and the WebSocket) keeps turning;
    it used to block for the whole of both stages.
    """
    report = report or _noop_report

    env_path = Path(__file__).parent / ".env"
    load_dotenv(dotenv_path=env_path, override=True)

    tmdb_api_token = os.environ.get("TMDB_API_TOKEN")
    youtube_api_key = os.environ.get("YOUTUBE_API_KEY")
    if not youtube_api_key:
        logger.warning("YOUTUBE_API_KEY is not set: YouTube rows keep their bare titles (no descriptions or thumbnails)")
    if not tmdb_api_token:
        logger.warning("TMDB_API_TOKEN is not set: Netflix rows get no synopsis or poster")

    # --- Load Data ---
    rows = get_data_from_csv(sparse_dataset)
    df = pd.DataFrame(rows)
    logger.info(f"Loaded {len(df)} rows")

    # --- Split by Platform ---
    groups = df["group"].astype(str).str.lower() if len(df) else pd.Series(dtype=str)
    youtube_df = df[groups == "youtube"].copy()
    tiktok_df = df[groups == "tiktok"].copy()
    netflix_df = df[groups == "netflix"].copy()
    total = len(df)
    # Weight of each platform in the ENRICHING bar, by row count.
    done_before = {"youtube": 0, "tiktok": len(youtube_df), "netflix": len(youtube_df) + len(tiktok_df)}

    def enrich_fraction(platform, done):
        return (done_before[platform] + done) / total if total else 1.0

    # --- Process Each Subset ---
    await report("ENRICHING", enrich_fraction("youtube", 0),
                 f"Fetching titles and descriptions · {len(youtube_df)} YouTube videos")
    logger.info(f"Processing {len(youtube_df)} YouTube rows")
    processed_youtube_df = await asyncio.to_thread(process_youtube_df, youtube_df, youtube_api_key, logger)

    async def tiktok_progress(done, count):
        await report("ENRICHING", enrich_fraction("tiktok", done),
                     f"Fetching titles and descriptions · {done}/{count} TikTok videos")

    await report("ENRICHING", enrich_fraction("tiktok", 0),
                 f"Fetching titles and descriptions · {len(tiktok_df)} TikTok videos")
    logger.info(f"Processing {len(tiktok_df)} TikTok rows")
    processed_tiktok_df = await process_tiktok_df_async(tiktok_df, logger, on_progress=tiktok_progress)

    await report("ENRICHING", enrich_fraction("netflix", 0),
                 f"Fetching titles and descriptions · {len(netflix_df)} Netflix titles")
    logger.info(f"Processing {len(netflix_df)} Netflix rows")
    processed_netflix_df = await asyncio.to_thread(process_netflix_df, netflix_df, tmdb_api_token, logger)

    # --- Combine Results (preserving original order if needed) ---
    out_df = pd.concat([processed_youtube_df, processed_tiktok_df, processed_netflix_df], ignore_index=True)

    # --- One cleanup for every platform, then drop rows that say nothing ---
    # (hashtags, @handles, emoji, bracket tags, Netflix season boilerplate,
    # platform words: text_cleanup.py). Runs before the rewrite so no
    # handle reaches the chat model.
    if not out_df.empty:
        out_df["title"] = out_df["title"].map(clean_text)
        out_df["text"] = out_df["text"].map(clean_text)
        empty = out_df["title"].map(is_placeholder) & out_df["text"].map(is_placeholder)
        if empty.any():
            logger.info(f"Dropped {int(empty.sum())} rows with no content (placeholder titles)")
        out_df = out_df[~empty].reset_index(drop=True)

    # --- Harmonize All Text Columns ---
    chat_model = get_chat_model()
    logger.info(f"Harmonizing all text fields for embedding consistency (chat model: {chat_model or 'unset'})...")
    records = out_df.to_dict("records")
    harmonized_texts = []
    count = len(records)
    total_failures = 0
    await report("HARMONIZING", 0.0, f"Rewriting descriptions into one common form · 0/{count}")
    for start in range(0, count, HARMONIZE_BATCH):
        batch = records[start:start + HARMONIZE_BATCH]
        texts, failures, first_error = await asyncio.to_thread(_harmonize_batch, batch, chat_model)
        harmonized_texts.extend(texts)
        total_failures += failures
        done = len(harmonized_texts)
        if failures:
            logger.warning(
                f"[Harmonization] {failures}/{len(batch)} rows in this batch kept their raw text; "
                f"first error: {first_error}"
            )
        logger.info(f"[Harmonization] {done}/{count} rows processed ({(done / count) * 100:.1f}%)")
        await report("HARMONIZING", done / count, f"Rewriting descriptions into one common form · {done}/{count}")
        if start == 0 and failures == len(batch) and count > len(batch):
            # Every row of the first batch failed the same way — a
            # misconfigured chat provider/model, not bad rows. Paying a
            # failed round-trip for each remaining row would only add an
            # hour of 404s before the same outcome, so keep the raw text
            # for the rest and say so once, loudly.
            logger.error(
                "[Harmonization] every row in the first batch failed — skipping the rewrite for the "
                f"remaining {count - done} rows (raw descriptions are embedded instead). Check "
                "CHAT_PROVIDER / CHAT_MODEL (AI Settings) for this deployment. First error: "
                f"{first_error}"
            )
            harmonized_texts.extend(r.get("text") or "" for r in records[done:])
            total_failures += count - done
            await report("HARMONIZING", 1.0, f"Rewriting descriptions into one common form · {count}/{count}")
            break
    if total_failures:
        logger.warning(f"[Harmonization] {total_failures}/{count} rows were embedded with their raw text")

    out_df["text"] = harmonized_texts

    # --- Save as CSV ---
    csv_string = out_df.to_csv(index=False)
    destination = f"data/{sparse_dataset.slug}/converted_data.csv"
    if upload_csv(csv_string, destination):
        logger.info(f"All done! Processed CSV uploaded and saved to {destination}")
    else:
        logger.error(
            f"Could not save the enriched CSV to {destination}; this build uses the "
            f"enriched rows directly, but a later /reprocess would start from the raw export"
        )

    # Hand the enriched rows to the pipeline directly instead of letting it
    # read the file back. This run read the raw export from the same path a
    # minute ago, and on GCS the read right after the overwrite can return
    # that cached raw copy: every row then reaches the embedder with empty
    # text ("nan") and the map collapses to one
    # point per platform. Parsed exactly as utils.data.get_data_from_csv
    # parses the stored file, so the pipeline sees the same rows either way.
    if out_df.empty:
        return []
    return pd.read_csv(StringIO(csv_string)).to_dict(orient="records")
