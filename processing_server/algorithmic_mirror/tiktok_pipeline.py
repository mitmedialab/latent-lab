"""TikTok enrichment for Algorithmic Mirror: a caption and thumbnail per video.

A TikTok export carries only a link and a date per video, so the caption has
to be read from the video's page. That used to be thorough and slow: a full
page load per video waiting for the network to go idle (30 s timeout, five
at a time) plus a blocking oEmbed call that froze the processing server's
event loop for up to 10 s each. TikTok throttles server IPs, so most pages
timed out and a 2,000-video export spent hours here — for captions the map
can live without.

Now it is fast and good enough:
- the page is read as soon as its HTML is in (``domcontentloaded``: the
  ``og:description`` / ``og:image`` meta tags are in the initial document),
  with images, media and fonts never downloaded, and a 12 s timeout;
- eight pages at a time;
- a time budget for the whole stage (15 min by default): videos not reached
  by then are not loaded at all;
- a video that ends with no caption is dropped instead of entering the map
  as "No description available" (those all embedded alike and formed one
  meaningless cluster, and each cost a harmonisation call).
The oEmbed call is gone: TikTok's oEmbed no longer returns a title.

Tunable without a rebuild: ``TIKTOK_PAGE_TIMEOUT_MS``, ``TIKTOK_CONCURRENCY``,
``TIKTOK_ENRICH_BUDGET_SEC`` (0 = no budget).
"""

import asyncio
import os
import time
from asyncio import Semaphore
from datetime import datetime

import pandas as pd
from playwright.async_api import async_playwright

COLUMNS = ["title", "text", "date", "link", "image", "group"]

# Requests a caption never needs.
_SKIP_RESOURCES = {"image", "media", "font", "stylesheet"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _settings():
    return (
        _env_int("TIKTOK_PAGE_TIMEOUT_MS", 12000),
        max(1, _env_int("TIKTOK_CONCURRENCY", 8)),
        _env_int("TIKTOK_ENRICH_BUDGET_SEC", 900),
    )


def _now() -> float:
    # Its own seam, so a test can move the clock without moving asyncio's.
    return time.monotonic()


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _format_date(date):
    try:
        return datetime.strptime(date, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return date


async def _skip_heavy(route):
    if route.request.resource_type in _SKIP_RESOURCES:
        await route.abort()
    else:
        await route.continue_()


async def fetch_tiktok_metadata(row, browser, sem, logger, deadline=None, timeout_ms=12000):
    """One video's caption and thumbnail, or None when there is none to be had
    (a page that failed, or a video the time budget did not reach)."""
    link = row["link"]
    title = _text(row.get("title"))
    text = _text(row.get("text"))
    image = _text(row.get("image"))

    async with sem:
        if deadline is not None and _now() > deadline:
            return None
        page = None
        try:
            page = await browser.new_page()
            await page.route("**/*", _skip_heavy)
            await page.goto(link, wait_until="domcontentloaded", timeout=timeout_ms)
            video_url = page.url

            og_description, og_image = "", ""
            meta_desc = await page.query_selector("meta[property='og:description']")
            if meta_desc:
                og_description = _text(await meta_desc.get_attribute("content"))
            meta_img = await page.query_selector("meta[property='og:image']")
            if meta_img:
                og_image = _text(await meta_img.get_attribute("content"))
        except Exception as e:
            # One line, no Playwright call log: with a throttled server this
            # fires hundreds of times per build.
            logger.warning(f"[TikTok] no caption for {link}: {str(e).splitlines()[0][:160]}")
            video_url, og_description, og_image = link, "", ""
        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass

    desc = text or og_description
    if not (desc or title):
        return None
    return {
        "title": title,
        "text": desc or title,
        "date": _format_date(row["date"]),
        "link": video_url,
        "image": image or og_image,
        "group": row["group"],
    }


async def process_tiktok_df_async(df, logger, concurrency=None, on_progress=None):
    """Enrich every TikTok row it can within the budget; rows left without a
    caption are dropped. ``on_progress(done, total)`` (async) is awaited after
    every video, reached or skipped, so the tile keeps moving."""
    timeout_ms, default_concurrency, budget = _settings()
    concurrency = concurrency or default_concurrency
    rows = df.to_dict("records")
    if not rows:
        return pd.DataFrame([], columns=COLUMNS)

    logger.info(
        f"TikTok enrichment: {len(rows)} videos, {concurrency} at a time, "
        f"{timeout_ms} ms per page, budget {budget or 'none'} s"
    )
    started = _now()
    deadline = started + budget if budget > 0 else None
    sem = Semaphore(concurrency)
    results, done = [], 0

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            tasks = [
                fetch_tiktok_metadata(row, browser, sem, logger, deadline, timeout_ms)
                for row in rows
            ]
            for coro in asyncio.as_completed(tasks):
                try:
                    result = await coro
                    if result is not None:
                        results.append(result)
                except Exception as e:
                    logger.error(f"[TikTok] task failed: {e}")
                done += 1
                if on_progress is not None:
                    try:
                        await on_progress(done, len(rows))
                    except Exception as e:
                        logger.warning(f"[TikTok] progress callback failed: {e}")
        finally:
            await browser.close()

    logger.info(
        f"TikTok enrichment done in {_now() - started:.0f} s: "
        f"{len(results)} of {len(rows)} videos kept with a caption, "
        f"{len(rows) - len(results)} dropped (no caption, failed or over budget)"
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
