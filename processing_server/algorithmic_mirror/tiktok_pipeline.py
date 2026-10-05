import pandas as pd
import requests
import asyncio
from playwright.async_api import async_playwright
from asyncio import Semaphore
from datetime import datetime

async def fetch_tiktok_metadata(row, browser, sem, logger):
    link = row['link']
    date = row['date']
    title = row['title'] if pd.notna(row['title']) else ""
    text = row['text'] if pd.notna(row['text']) else ""
    image = row['image'] if pd.notna(row['image']) else ""
    group = row['group']

    async with sem:
        try:
            page = await browser.new_page()
            await page.goto(link, wait_until="networkidle", timeout=30000)
            video_url = page.url

            # Try oEmbed
            oembed_title, oembed_thumbnail = "", ""
            try:
                oembed_api = f"https://www.tiktok.com/oembed?url={video_url}"
                r = requests.get(oembed_api, timeout=10)
                if r.ok:
                    o = r.json()
                    oembed_title = o.get("title", "").strip()
                    oembed_thumbnail = o.get("thumbnail_url", "").strip()
                    logger.info(f"[TikTok] oEmbed success for: {video_url}")
            except Exception as e:
                logger.warning(f"[TikTok] oEmbed error for '{video_url}': {e}")

            # Scrape meta tags with Playwright
            og_description = ""
            og_image = ""
            try:
                meta_desc = await page.query_selector("meta[property='og:description']")
                if meta_desc:
                    og_description = (await meta_desc.get_attribute("content") or "").strip()
                meta_img = await page.query_selector("meta[property='og:image']")
                if meta_img:
                    og_image = (await meta_img.get_attribute("content") or "").strip()
            except Exception as e:
                logger.warning(f"[TikTok] Playwright meta scrape error: {e}")

            await page.close()

            # Fallback for date formatting
            try:
                dt = datetime.strptime(date, "%Y-%m-%d %H:%M:%S")
                date_time = dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                date_time = date

            # Compose best fields
            best_title = title or oembed_title
            best_img = image or oembed_thumbnail or og_image
            raw_desc = text or og_description or oembed_title

            logger.info(f"[TikTok] Processed: {video_url}")

            return {
                "title": best_title,
                "text": raw_desc,  # <-- No AI summarization, just pass raw scraped description
                "date": date_time,
                "link": video_url,
                "image": best_img,
                "group": group
            }

        except Exception as e:
            logger.error(f"[TikTok] Playwright error for '{link}': {e}")
            return {
                "title": title,
                "text": "No description available",
                "date": date,
                "link": link,
                "image": image,
                "group": group
            }

async def process_tiktok_df_async(df, logger, concurrency=5, on_progress=None):
    """``on_progress(done, total)`` (async) is awaited after every completed
    video — this is the slowest stage of a Mirror build (a headless page
    load per video), so it is the one the tile most needs to hear from."""
    logger.info(f"Starting TikTok Playwright pipeline with {len(df)} rows (concurrency={concurrency})")
    sem = Semaphore(concurrency)
    rows = df.to_dict('records')
    results = []
    if not rows:
        return pd.DataFrame(results, columns=["title", "text", "date", "link", "image", "group"])

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        tasks = [
            fetch_tiktok_metadata(row, browser, sem, logger)
            for row in rows
        ]
        for coro in asyncio.as_completed(tasks):
            try:
                results.append(await coro)
            except Exception as e:
                logger.error(f"[TikTok] Task failed: {e}")
            if on_progress is not None:
                try:
                    await on_progress(len(results), len(rows))
                except Exception as e:
                    logger.warning(f"[TikTok] progress callback failed: {e}")
        await browser.close()

    logger.info("TikTok Playwright pipeline complete.")
    return pd.DataFrame(results, columns=["title", "text", "date", "link", "image", "group"])

def process_tiktok_df(df, logger, concurrency=5):
    """
    Universal entry point. If in a running event loop (Jupyter, FastAPI, etc), 
    must be awaited! Otherwise safe to call from sync code.
    """
    try:
        loop = asyncio.get_running_loop()
        # If this line runs, we're in an event loop (Jupyter/FastAPI)
        # Must be called from async code! So error is raised if called from sync
        raise RuntimeError("process_tiktok_df must be called as 'await process_tiktok_df_async(...)' inside an async context.")
    except RuntimeError:
        # Not in an event loop, safe to run synchronously
        return asyncio.run(process_tiktok_df_async(df, logger, concurrency=concurrency))
