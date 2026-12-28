import pandas as pd
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

def _process_single_youtube_row(row, youtube_api_key, logger):
    title = row['title']
    link = row['link']
    date = row['date']
    text = row['text'] if pd.notna(row['text']) else ""
    image = row['image'] if pd.notna(row['image']) else ""
    group = row['group']

    # Extract video_id from link
    video_id = ""
    if isinstance(link, str) and "watch?v=" in link:
        idx = link.find("watch?v=")
        video_id = link[idx + 8:].split("&")[0]

    desc = text
    thumb_url = image

    # Fetch info from YouTube Data API if needed
    if (not text or not image) and video_id:
        try:
            # The key travels as a query parameter built by requests, never
            # inside a URL string that could end up in a log line.
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "snippet", "id": video_id, "key": youtube_api_key},
                timeout=10,
            )
            data = resp.json()
            items = data.get('items', [])
            if items:
                snippet = items[0].get('snippet', {})
                if not text:
                    desc = snippet.get('description', '').strip() or title
                if not image:
                    thumbnails = snippet.get('thumbnails', {})
                    thumb_url = (
                        thumbnails.get('high', {}).get('url')
                        or thumbnails.get('standard', {}).get('url')
                        or thumbnails.get('default', {}).get('url')
                    ) or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
            logger.info(f"[YouTube] Processed API for: {title}")
        except Exception as e:
            # The exception text can quote the request URL (and so the key):
            # log the class only.
            logger.error(f"[YouTube] API fetch error for '{title}': {type(e).__name__}")
            if not image and video_id:
                thumb_url = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
            if not text:
                desc = title

    # No AI summarization – pass through description or fallback
    return {
        "title": title,
        "text": desc,
        "date": date,
        "link": link,
        "image": thumb_url,
        "group": group
    }

def process_youtube_df(df, youtube_api_key, logger, max_workers=24):
    logger.info(f"Starting YouTube pipeline with {len(df)} rows")
    rows = df.to_dict('records')
    results = []
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_process_single_youtube_row, row, youtube_api_key, logger): row for row in rows}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as e:
                logger.error(f"[YouTube] Row processing failed: {e}")
    logger.info("YouTube pipeline complete.")
    return pd.DataFrame(results, columns=["title", "text", "date", "link", "image", "group"])
