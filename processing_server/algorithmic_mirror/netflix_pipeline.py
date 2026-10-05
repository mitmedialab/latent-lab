import pandas as pd
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

def _use_tmdb(title, tmdb_api_token):
    url = (
        f"https://api.themoviedb.org/3/search/multi?query={requests.utils.quote(str(title))}&include_adult=false&language=en-US&page=1"
    )
    headers = {
        "accept": "application/json",
        "Authorization": f"Bearer {tmdb_api_token}"
    }
    try:
        return requests.get(url, headers=headers, timeout=10).json()
    except Exception:
        return {}

def _resolve_tmdb_data(original_title, tmdb_api_token, logger=None):
    current_title = str(original_title) if original_title else ""
    overview = "No overview available"
    poster_path = None

    while current_title:
        data = _use_tmdb(current_title, tmdb_api_token)
        results = data.get("results", [])
        if results:
            result = results[0]
            overview = result.get("overview", overview) or overview
            poster_path = result.get("poster_path", None)
            break
        # Retry with shorter title (before last colon) if present
        if ":" not in current_title:
            break
        current_title = ":".join(current_title.split(":")[:-1]).strip()

    # Compose image url or empty string
    image = f"https://image.tmdb.org/t/p/w500{poster_path}" if poster_path else ""
    if logger:
        logger.info(f"[Netflix] '{original_title}' → overview found: {bool(results)}, title used: '{current_title}'")
    return overview, image

def _process_single_netflix_row(row, tmdb_api_token, logger=None):
    title = row['title']
    date = row['date']
    link = row['link'] if pd.notna(row['link']) else ""
    group = row['group']
    text = row['text'] if pd.notna(row['text']) and row['text'] else ""
    image = row['image'] if pd.notna(row['image']) and row['image'] else ""

    # If either text or image is missing, use TMDB
    if not text or not image:
        overview, poster_url = _resolve_tmdb_data(title, tmdb_api_token, logger)
        text = text or overview
        image = image or poster_url

    # Always return the correct schema
    return {
        "title": title,
        "text": text,
        "date": date,
        "link": link,
        "image": image,
        "group": group
    }

def process_netflix_df(df, tmdb_api_token, logger, max_workers=20):
    logger.info(f"Starting Netflix pipeline with {len(df)} rows")
    rows = df.to_dict('records')
    results = [None] * len(rows)
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_process_single_netflix_row, row, tmdb_api_token, logger): i
            for i, row in enumerate(rows)
        }
        for future in as_completed(futures):
            i = futures[future]
            try:
                results[i] = future.result()
            except Exception as e:
                logger.error(f"[Netflix] Row processing failed: {e}")
                results[i] = {
                    "title": rows[i].get("title", ""),
                    "text": "No overview available",
                    "date": rows[i].get("date", ""),
                    "link": rows[i].get("link", ""),
                    "image": "",
                    "group": rows[i].get("group", "")
                }
    logger.info("Netflix pipeline complete.")
    return pd.DataFrame(results, columns=["title", "text", "date", "link", "image", "group"])
