"""TikTok enrichment for Algorithmic Mirror: a caption per video, from oEmbed.

A TikTok export carries only a date and a link per video. TikTok's public
oEmbed endpoint (the one websites use to embed a video) answers
``https://www.tiktok.com/oembed?url=https://www.tiktok.com/video/<id>``
with JSON holding the video's caption (``title``), the creator's display
name and a thumbnail, with no login or key. One small request per unique
video ID, eight at a time: the hand-run study did 22,231 IDs in about 25
minutes, 17,708 with a caption (the rest deleted or private: 400/404).

This replaced a headless browser per video (30 s network-idle loads, five at
a time, which TikTok throttled into hours for a 2,000-video export, plus a
blocking oEmbed call that froze the event loop serving /progress).

Privacy: @handles are cut from the caption here, before the text goes to the
harmonisation model, and the creator's name is never kept.
A video with no caption (deleted, private, empty) is dropped rather than
entering the map as filler.

Tunable: ``TIKTOK_CONCURRENCY`` (8), ``TIKTOK_REQUEST_TIMEOUT_SEC`` (10),
``TIKTOK_ENRICH_BUDGET_SEC`` (900; 0 = none) — videos the budget does not
reach are dropped.
"""

import asyncio
import os
import re
import time
from datetime import datetime

import aiohttp
import pandas as pd

from algorithmic_mirror.text_cleanup import strip_handles

COLUMNS = ["title", "text", "date", "link", "image", "group"]
OEMBED = "https://www.tiktok.com/oembed"
_VIDEO_ID = re.compile(r"/(?:video|v)/(\d{6,})")
_RETRY_STATUSES = {429, 500, 502, 503, 504}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _settings():
    return (
        max(1, _env_int("TIKTOK_CONCURRENCY", 8)),
        max(1, _env_int("TIKTOK_REQUEST_TIMEOUT_SEC", 10)),
        _env_int("TIKTOK_ENRICH_BUDGET_SEC", 900),
    )


def _now() -> float:
    # Its own seam, so a test can move the clock without moving asyncio's.
    return time.monotonic()


def video_id(link) -> str:
    """The numeric video ID in any TikTok link (tiktokv share links included)."""
    m = _VIDEO_ID.search(link) if isinstance(link, str) else None
    return m.group(1) if m else ""


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _format_date(date):
    try:
        return datetime.strptime(date, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return date


async def fetch_caption(session, vid, timeout, attempts=3):
    """``(caption, thumbnail)`` for one video ID; ``("", "")`` when TikTok has
    none (deleted, private) or keeps failing."""
    params = {"url": f"https://www.tiktok.com/video/{vid}"}
    for attempt in range(attempts):
        try:
            async with session.get(
                OEMBED, params=params, timeout=aiohttp.ClientTimeout(total=timeout)
            ) as r:
                if r.status == 200:
                    data = await r.json(content_type=None)
                    return (
                        strip_handles(_text(data.get("title"))),
                        _text(data.get("thumbnail_url")),
                    )
                if r.status not in _RETRY_STATUSES:
                    return "", ""
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            pass
        await asyncio.sleep(0.5 * 2 ** attempt)
    return "", ""


async def process_tiktok_df_async(df, logger, concurrency=None, on_progress=None, session=None):
    """Caption every TikTok row oEmbed can, within the time budget; rows left
    without one are dropped. ``on_progress(done, total)`` (async) is awaited
    as unique videos finish, reached or not, so the tile keeps moving."""
    default_concurrency, timeout, budget = _settings()
    concurrency = concurrency or default_concurrency
    rows = df.to_dict("records")
    if not rows:
        return pd.DataFrame([], columns=COLUMNS)

    ids = sorted({video_id(r.get("link")) for r in rows} - {""})
    logger.info(
        f"TikTok enrichment (oEmbed): {len(rows)} views, {len(ids)} unique videos, "
        f"{concurrency} at a time, budget {budget or 'none'} s"
    )
    started = _now()
    deadline = started + budget if budget > 0 else None
    sem = asyncio.Semaphore(concurrency)
    found = {}
    done = 0

    async def one(sess, vid):
        async with sem:
            if deadline is not None and _now() > deadline:
                return vid, ("", "")
            return vid, await fetch_caption(sess, vid, timeout)

    async def run(sess):
        nonlocal done
        for coro in asyncio.as_completed([one(sess, v) for v in ids]):
            vid, result = await coro
            found[vid] = result
            done += 1
            if on_progress is not None:
                try:
                    await on_progress(done, len(ids))
                except Exception as e:
                    logger.warning(f"[TikTok] progress callback failed: {e}")

    if session is not None:
        await run(session)
    else:
        async with aiohttp.ClientSession(headers={"User-Agent": "AlgorithmicMirror/1.0"}) as sess:
            await run(sess)

    results = []
    for r in rows:
        caption, thumb = found.get(video_id(r.get("link")), ("", ""))
        text = strip_handles(_text(r.get("text"))) or caption
        title = strip_handles(_text(r.get("title"))) or caption
        if not (text or title):
            continue
        results.append({
            "title": title,
            "text": text or title,
            "date": _format_date(r.get("date")),
            "link": r.get("link"),
            "image": _text(r.get("image")) or thumb,
            "group": r.get("group"),
        })

    with_caption = sum(1 for v in found.values() if v[0])
    logger.info(
        f"TikTok enrichment done in {_now() - started:.0f} s: {with_caption}/{len(ids)} videos "
        f"had a caption; {len(results)}/{len(rows)} views kept"
    )
    return pd.DataFrame(results, columns=COLUMNS)


def process_tiktok_df(df, logger, concurrency=None):
    """Synchronous entry point; inside an event loop await
    ``process_tiktok_df_async`` instead."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(process_tiktok_df_async(df, logger, concurrency=concurrency))
    raise RuntimeError(
        "process_tiktok_df must be awaited as process_tiktok_df_async(...) inside an event loop."
    )
