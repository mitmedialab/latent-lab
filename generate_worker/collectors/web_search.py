"""web_search collector (ADR-073 §3): search-API discovery + collection.

Provider selected by ``LATENTLAB_SEARCH_PROVIDER`` (tavily | brave |
exa, default tavily) with ``LATENTLAB_SEARCH_API_KEY``. Without a key
both probe and collect refuse loudly — the planning agent then routes
to open_data / web_fetch instead (the registry description says so).

``fetch_pages=True`` upgrades each result from its search snippet to
the full extracted page text by reusing the web_fetch machinery
(same SSRF guard, robots cache, size cap, politeness delay); a failed
page fetch falls back to the snippet rather than dropping the result.

CapReached raised by ``emit`` propagates untouched.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

import httpx

from shared.generate.collectors import CapReached

# Reuse of WebFetchCollector logic (spec §6: robots + SSRF live in
# web_fetch; this module imports rather than re-implements them).
from .web_fetch import (
    FETCH_TIMEOUT,
    POLITE_DELAY_SECONDS,
    RobotsCache,
    fetch_page,
)

logger = logging.getLogger(__name__)

SEARCH_TIMEOUT = 15.0
MAX_RESULTS_CAP = 50
DEFAULT_MAX_RESULTS = 10


def _provider_config() -> Tuple[str, str]:
    provider = (
        os.getenv("LATENTLAB_SEARCH_PROVIDER") or "tavily"
    ).strip().lower() or "tavily"
    api_key = (os.getenv("LATENTLAB_SEARCH_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "web_search needs LATENTLAB_SEARCH_API_KEY; "
            "use open_data/web_fetch instead"
        )
    return provider, api_key


def _query_and_limit(params: Dict[str, Any]) -> Tuple[str, int]:
    query = str(params.get("query") or "").strip()
    if not query:
        raise ValueError("web_search: params.query is required")
    try:
        n = int(params.get("max_results") or DEFAULT_MAX_RESULTS)
    except (TypeError, ValueError):
        n = DEFAULT_MAX_RESULTS
    return query, max(1, min(n, MAX_RESULTS_CAP))


async def _search(
    client: httpx.AsyncClient,
    provider: str,
    api_key: str,
    query: str,
    max_results: int,
) -> List[Dict[str, Any]]:
    """Run one provider search → [{"title", "url", "snippet"}, ...]."""
    if provider == "tavily":
        resp = await client.post(
            "https://api.tavily.com/search",
            json={"api_key": api_key, "query": query, "max_results": max_results},
        )
        resp.raise_for_status()
        results = (resp.json() or {}).get("results") or []
        return [
            {
                "title": r.get("title"),
                "url": r.get("url"),
                "snippet": r.get("content") or "",
            }
            for r in results
            if r.get("url")
        ]
    if provider == "brave":
        resp = await client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": max_results},
            headers={"X-Subscription-Token": api_key, "Accept": "application/json"},
        )
        resp.raise_for_status()
        results = (((resp.json() or {}).get("web") or {}).get("results")) or []
        return [
            {
                "title": r.get("title"),
                "url": r.get("url"),
                "snippet": r.get("description") or "",
            }
            for r in results
            if r.get("url")
        ]
    if provider == "exa":
        resp = await client.post(
            "https://api.exa.ai/search",
            headers={"x-api-key": api_key},
            json={
                "query": query,
                "numResults": max_results,
                "contents": {"text": True},
            },
        )
        resp.raise_for_status()
        results = (resp.json() or {}).get("results") or []
        return [
            {
                "title": r.get("title"),
                "url": r.get("url"),
                "snippet": r.get("text") or "",
            }
            for r in results
            if r.get("url")
        ]
    raise RuntimeError(
        f"unknown LATENTLAB_SEARCH_PROVIDER {provider!r} "
        "(expected tavily | brave | exa)"
    )


def _item(result: Dict[str, Any]) -> Dict[str, Any]:
    url = result["url"]
    return {
        "native_id": url,
        "title": result.get("title"),
        "fields": {"content": result.get("snippet") or ""},
        "link": url,
        "source_url": url,
    }


class WebSearchCollector:
    def __init__(self, spec):
        self.spec = spec

    async def probe(self, params: dict, credential: Optional[str]) -> dict:
        provider, api_key = _provider_config()  # no key → RuntimeError
        query, max_results = _query_and_limit(params)
        async with httpx.AsyncClient(timeout=SEARCH_TIMEOUT) as client:
            results = await _search(
                client, provider, api_key, query, min(max_results, 3)
            )
        return {
            "estimated_items": max_results,
            "estimated_cost_usd": 0.0,
            "sample": [_item(r) for r in results[:3]],
        }

    async def collect(
        self, params: dict, credential: Optional[str], caps: dict, emit
    ) -> dict:
        provider, api_key = _provider_config()  # no key → RuntimeError
        query, max_results = _query_and_limit(params)
        fetch_pages = bool(params.get("fetch_pages", False))

        async with httpx.AsyncClient(timeout=SEARCH_TIMEOUT) as client:
            results = await _search(client, provider, api_key, query, max_results)

        if not fetch_pages:
            for result in results:
                await emit(_item(result))  # CapReached propagates
            return {"cost_usd": 0.0}

        robots = RobotsCache()
        async with httpx.AsyncClient(
            follow_redirects=False, timeout=FETCH_TIMEOUT
        ) as client:
            first = True
            for result in results:
                if not first:
                    await asyncio.sleep(POLITE_DELAY_SECONDS)
                first = False
                item = _item(result)
                try:
                    title, text = await fetch_page(client, result["url"], robots)
                except CapReached:  # defensive: never swallow the cap
                    raise
                except Exception as e:
                    logger.warning(
                        f"web_search: full-page fetch of {result['url']} "
                        f"failed ({e}); falling back to search snippet"
                    )
                else:
                    if text:
                        item = {
                            "native_id": result["url"],
                            "title": title or result.get("title"),
                            "fields": {"content": text},
                            "link": result["url"],
                            "source_url": result["url"],
                        }
                # emit sits outside the try above so CapReached propagates.
                await emit(item)
        return {"cost_usd": 0.0}
