"""open_data collector (ADR-073 §3): clean, ToS-friendly public APIs.

Sources: Wikipedia (REST search + page summaries), arXiv (Atom export
API), Hacker News (Algolia search, paginated). No credential; polite
User-Agent; per-item failures are logged and skipped so one malformed
record never fails a build. CapReached raised by ``emit`` propagates
untouched.
"""

from __future__ import annotations

import asyncio
import logging
import re
import xml.etree.ElementTree as ET
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

USER_AGENT = "LatentLab-Generate/1.0"
TIMEOUT = 15.0
PAGINATE_DELAY_SECONDS = 0.3
MAX_RESULTS_CAP = 500
DEFAULT_MAX_RESULTS = 50
_WIKIPEDIA_PAGE_LIMIT = 100  # the REST search API rejects limit > 100
_HN_HITS_PER_PAGE_CAP = 100

_ATOM_NS = "{http://www.w3.org/2005/Atom}"
_OPENSEARCH_NS = "{http://a9.com/-/spec/opensearch/1.1/}"

_SOURCES = ("wikipedia", "arxiv", "hackernews")


def _headers() -> Dict[str, str]:
    return {"User-Agent": USER_AGENT}


def _strip_tags(html: Optional[str]) -> str:
    return BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)


def _parse_params(params: Dict[str, Any]) -> Tuple[str, str, int]:
    source = str(params.get("source") or "").strip().lower()
    if source not in _SOURCES:
        raise ValueError(
            f"open_data: unknown source {source!r} "
            f"(expected {' | '.join(_SOURCES)})"
        )
    query = str(params.get("query") or "").strip()
    if not query:
        raise ValueError("open_data: params.query is required")
    try:
        n = int(params.get("max_results") or DEFAULT_MAX_RESULTS)
    except (TypeError, ValueError):
        n = DEFAULT_MAX_RESULTS
    return source, query, max(1, min(n, MAX_RESULTS_CAP))


# ─────────────────────────────────────────────────────────────────────
# Wikipedia
# ─────────────────────────────────────────────────────────────────────

async def _wikipedia_search(
    client: httpx.AsyncClient, query: str, limit: int
) -> List[Dict[str, Any]]:
    resp = await client.get(
        "https://en.wikipedia.org/w/rest.php/v1/search/page",
        params={"q": query, "limit": min(limit, _WIKIPEDIA_PAGE_LIMIT)},
        headers=_headers(),
    )
    resp.raise_for_status()
    return (resp.json() or {}).get("pages") or []


def _wikipedia_item(page: Dict[str, Any], text: str) -> Optional[Dict[str, Any]]:
    key = page.get("key")
    page_id = page.get("id")
    if not key or page_id is None or not text:
        return None
    link = f"https://en.wikipedia.org/wiki/{key}"
    return {
        "native_id": f"wikipedia:{page_id}",
        "title": page.get("title"),
        "fields": {"extract": text},
        "link": link,
        "source_url": link,
    }


async def _iter_wikipedia(
    client: httpx.AsyncClient, query: str, max_results: int
) -> AsyncIterator[Dict[str, Any]]:
    pages = await _wikipedia_search(client, query, max_results)
    for page in pages[:max_results]:
        try:
            key = page.get("key")
            extract: Optional[str] = None
            if key:
                # Plain-text extract via the page summary endpoint; on any
                # failure fall back to the stripped search excerpt.
                try:
                    resp = await client.get(
                        "https://en.wikipedia.org/api/rest_v1/page/summary/"
                        + quote(str(key), safe=""),
                        headers=_headers(),
                    )
                    if resp.status_code == 200:
                        extract = (resp.json() or {}).get("extract")
                except Exception:
                    extract = None
            text = (extract or "").strip() or _strip_tags(page.get("excerpt"))
            item = _wikipedia_item(page, text)
            if item is not None:
                yield item
        except Exception as e:
            logger.warning(f"open_data(wikipedia): page skipped: {e}")


# ─────────────────────────────────────────────────────────────────────
# arXiv
# ─────────────────────────────────────────────────────────────────────

async def _arxiv_query(
    client: httpx.AsyncClient, query: str, max_results: int
) -> Tuple[Optional[int], List[ET.Element]]:
    resp = await client.get(
        "http://export.arxiv.org/api/query",
        params={"search_query": f"all:{query}", "max_results": max_results},
        headers=_headers(),
    )
    resp.raise_for_status()
    root = ET.fromstring(resp.text)
    total: Optional[int] = None
    total_el = root.find(f"{_OPENSEARCH_NS}totalResults")
    if total_el is not None and (total_el.text or "").strip().isdigit():
        total = int(total_el.text.strip())
    return total, root.findall(f"{_ATOM_NS}entry")


def _arxiv_item(entry: ET.Element) -> Optional[Dict[str, Any]]:
    native_id = (entry.findtext(f"{_ATOM_NS}id") or "").strip()
    title = re.sub(r"\s+", " ", entry.findtext(f"{_ATOM_NS}title") or "").strip()
    summary = (entry.findtext(f"{_ATOM_NS}summary") or "").strip()
    if not native_id or not summary:
        return None
    published = (entry.findtext(f"{_ATOM_NS}published") or "").strip() or None
    link = native_id  # the entry id is the abstract URL
    for link_el in entry.findall(f"{_ATOM_NS}link"):
        if link_el.get("rel") == "alternate" and link_el.get("href"):
            link = link_el.get("href")
            break
    return {
        "native_id": native_id,
        "title": title or None,
        "fields": {"summary": summary},
        "date": published,
        "link": link,
        "source_url": link,
    }


async def _iter_arxiv(
    client: httpx.AsyncClient, query: str, max_results: int
) -> AsyncIterator[Dict[str, Any]]:
    _, entries = await _arxiv_query(client, query, max_results)
    for entry in entries[:max_results]:
        try:
            item = _arxiv_item(entry)
        except Exception as e:
            logger.warning(f"open_data(arxiv): entry skipped: {e}")
            continue
        if item is not None:
            yield item


# ─────────────────────────────────────────────────────────────────────
# Hacker News (Algolia)
# ─────────────────────────────────────────────────────────────────────

async def _hn_page(
    client: httpx.AsyncClient, query: str, hits_per_page: int, page: int
) -> Dict[str, Any]:
    resp = await client.get(
        "https://hn.algolia.com/api/v1/search",
        params={"query": query, "hitsPerPage": hits_per_page, "page": page},
        headers=_headers(),
    )
    resp.raise_for_status()
    return resp.json() or {}


def _hn_item(hit: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    object_id = hit.get("objectID")
    title = hit.get("title")
    text = hit.get("story_text") or hit.get("comment_text") or ""
    if not object_id or (not title and not text):
        return None  # neither title nor text: nothing to embed
    link = hit.get("url") or f"https://news.ycombinator.com/item?id={object_id}"
    return {
        "native_id": f"hn:{object_id}",
        "title": title,
        "fields": {"title": title or "", "text": text},
        "link": link,
        "date": hit.get("created_at"),
        "metadata": {"points": hit.get("points"), "author": hit.get("author")},
        "source_url": link,
    }


async def _iter_hackernews(
    client: httpx.AsyncClient, query: str, max_results: int
) -> AsyncIterator[Dict[str, Any]]:
    hits_per_page = min(max_results, _HN_HITS_PER_PAGE_CAP)
    page = 0
    emitted = 0
    while emitted < max_results:
        if page > 0:
            await asyncio.sleep(PAGINATE_DELAY_SECONDS)
        data = await _hn_page(client, query, hits_per_page, page)
        hits = data.get("hits") or []
        if not hits:
            break
        for hit in hits:
            if emitted >= max_results:
                break
            try:
                item = _hn_item(hit)
            except Exception as e:
                logger.warning(f"open_data(hackernews): hit skipped: {e}")
                continue
            if item is None:
                continue
            yield item
            emitted += 1
        page += 1
        nb_pages = data.get("nbPages")
        if isinstance(nb_pages, int) and page >= nb_pages:
            break


# ─────────────────────────────────────────────────────────────────────
# collector
# ─────────────────────────────────────────────────────────────────────

class OpenDataCollector:
    def __init__(self, spec):
        self.spec = spec

    def _iter(
        self, client: httpx.AsyncClient, source: str, query: str, max_results: int
    ) -> AsyncIterator[Dict[str, Any]]:
        if source == "wikipedia":
            return _iter_wikipedia(client, query, max_results)
        if source == "arxiv":
            return _iter_arxiv(client, query, max_results)
        return _iter_hackernews(client, query, max_results)

    async def probe(self, params: dict, credential: Optional[str]) -> dict:
        """First page only: a count estimate (nbHits for HN, Atom
        totalResults for arXiv when present) plus ≤3 sample items."""
        source, query, max_results = _parse_params(params)
        estimated = max_results
        sample: List[Dict[str, Any]] = []
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            if source == "hackernews":
                data = await _hn_page(client, query, 3, 0)
                nb_hits = data.get("nbHits")
                if isinstance(nb_hits, int):
                    estimated = min(nb_hits, max_results)
                for hit in data.get("hits") or []:
                    try:
                        item = _hn_item(hit)
                    except Exception:
                        continue
                    if item is not None:
                        sample.append(item)
                    if len(sample) >= 3:
                        break
            elif source == "arxiv":
                total, entries = await _arxiv_query(client, query, 3)
                if total is not None:
                    estimated = min(total, max_results)
                for entry in entries:
                    try:
                        item = _arxiv_item(entry)
                    except Exception:
                        continue
                    if item is not None:
                        sample.append(item)
                    if len(sample) >= 3:
                        break
            else:  # wikipedia — cheap dry-run: excerpts, no summary calls
                pages = await _wikipedia_search(client, query, 3)
                for page in pages:
                    try:
                        item = _wikipedia_item(
                            page, _strip_tags(page.get("excerpt"))
                        )
                    except Exception:
                        continue
                    if item is not None:
                        sample.append(item)
                    if len(sample) >= 3:
                        break
        return {
            "estimated_items": estimated,
            "estimated_cost_usd": 0.0,
            "sample": sample,
        }

    async def collect(
        self, params: dict, credential: Optional[str], caps: dict, emit
    ) -> dict:
        source, query, max_results = _parse_params(params)
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            async for item in self._iter(client, source, query, max_results):
                await emit(item)  # CapReached propagates
        return {"cost_usd": 0.0}
