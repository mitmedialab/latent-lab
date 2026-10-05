"""web_fetch collector (ADR-073 §3): direct HTTP fetch + extraction.

Self-hosted, credential-free, and deliberately conservative:

- SSRF guard: http/https only, and EVERY address a hostname resolves to
  must be globally routable — private / loopback / link-local /
  reserved / multicast / unspecified / non-global (and IPv4-mapped IPv6
  forms of the same) reject the URL. Re-run on every redirect hop.
- DNS-rebinding defense: the guard's resolution is the ONLY one. Each
  request is pinned to a validated address (IP-literal URL + Host
  header + ``sni_hostname`` extension for TLS), so httpx never
  re-resolves at connect time — a TTL-0 rebind after the check cannot
  swap in an internal address. On a connection failure the next
  validated address is tried (a host whose first answer is an
  unreachable IPv6 address still collects over IPv4).
- robots.txt honored per host (urllib.robotparser, cached; a robots
  fetch error assumes allowed — the conventional fail-open posture).
  The robots fetch follows up to 2 redirect hops manually, each hop
  guard-checked and pinned like any page fetch.
- Redirects followed manually (client redirects disabled) with a hop
  cap so the guard sees every intermediate URL.
- Response size capped at 2 MiB (streamed and cut).
- Bodies: an HTML page → one item of its extracted text; a JSON, XML
  (Atom / RSS / generic) or CSV response → one item PER RECORD, via
  ``shared.generate.records`` — the same code the planning agent's
  ``fetch_url`` preview runs, so what the agent saw is what the build
  collects; ``text/*`` → one item; PDFs and binaries are skipped with a
  reason (the previous ``text/*``-only rule silently dropped every API
  response the agent had verified).
- Pagination: ``params.max_pages`` > 1 follows next-page links — a
  ``Link: rel="next"`` header, an Atom ``<link rel="next">``, or a JSON
  next-URL (auto-detected, or ``params.next_path``) — each hop
  guard-checked like any URL.

Per-URL failures never fail the build, but they are not silent either:
``collect`` returns ``{"urls", "pages", "items", "skipped": [{url,
reason}], "reasons": {reason: count}}`` next to ``cost_usd``, and the
builder carries those into the job outcome and — when nothing at all
was collected — into the failure message the user sees. CapReached
raised by ``emit`` propagates untouched: the builder lands what was
collected and records the partial outcome.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib import robotparser
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

from shared.generate.collectors import CapReached
from shared.generate.records import (
    RECORD_KINDS,
    classify_content_type,
    extract_records,
)

logger = logging.getLogger(__name__)

USER_AGENT = "LatentLab-Generate/1.0"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_REDIRECTS = 3
ROBOTS_MAX_REDIRECTS = 2
FETCH_TIMEOUT = 15.0
ROBOTS_TIMEOUT = 5.0
POLITE_DELAY_SECONDS = 0.5
DEFAULT_MAX_PAGES = 1
MAX_PAGES_CAP = 100
MAX_SKIP_DETAILS = 25  # per-URL reasons kept verbatim in the stats
_PROBE_SAMPLE_CHARS = 500
_PROBE_URLS = 3
_PROBE_SAMPLE_ITEMS = 3

_CONNECT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout)
_LINK_NEXT_RE = re.compile(r'<([^>]+)>\s*;[^,]*\brel="?next"?', re.IGNORECASE)


# ─────────────────────────────────────────────────────────────────────
# SSRF guard + connection pinning
# ─────────────────────────────────────────────────────────────────────

def _assert_public_address(host: str, raw: str) -> None:
    """Reject ``raw`` (one resolved address for ``host``) unless it is
    globally routable. The explicit negative checks are kept as
    belt-and-braces even though ``not is_global`` subsumes most of them;
    ``is_global`` additionally rejects ranges the negatives miss —
    shared address space 100.64.0.0/10 (CGN/Tailscale/EKS pods),
    192.0.0.0/24, benchmarking 198.18.0.0/15, etc."""
    addr = ipaddress.ip_address(raw)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped  # ::ffff:127.0.0.1 is still loopback
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
        or not addr.is_global
    ):
        raise ValueError(
            f"{host!r} resolves to non-public address {addr} — "
            "refusing (SSRF guard)"
        )


def resolve_public_addresses(url: str) -> List[str]:
    """Validate ``url`` as plain http(s) to a publicly-routable host and
    return every address its host resolves to (deduplicated, resolver
    order preserved, IPv6 zone ids stripped).

    Refuses if ANY resolved address is non-global — a multi-answer
    record with one internal address is an SSRF vector, not a
    partially-usable target. Callers must pin their connection to one of
    the returned addresses (see ``build_pinned_request``): letting the
    HTTP client re-resolve at connect time reopens the TTL-0
    DNS-rebinding hole this check exists to close.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ValueError(f"unsupported URL scheme {parts.scheme!r} in {url!r}")
    host = parts.hostname
    if not host:
        raise ValueError(f"URL has no host: {url!r}")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ValueError(f"DNS resolution failed for {host!r}: {e}")
    if not infos:
        raise ValueError(f"DNS returned no addresses for {host!r}")
    addresses: List[str] = []
    for info in infos:
        raw = str(info[4][0]).split("%", 1)[0]  # strip IPv6 zone id
        _assert_public_address(host, raw)
        if raw not in addresses:
            addresses.append(raw)
    return addresses


def assert_public_url(url: str) -> None:
    """Guard-only form of ``resolve_public_addresses`` (raises on any
    non-public resolution; resolved addresses discarded)."""
    resolve_public_addresses(url)


def build_pinned_request(
    url: str, address: str
) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
    """Pin a request for ``url`` to the already-validated ``address``.

    Returns ``(pinned_url, headers, extensions)``: the URL with its host
    replaced by the IP literal (bracketed for IPv6, original port kept)
    so httpx connects to exactly the address the guard validated; a Host
    header carrying the original hostname (with port when nonstandard);
    and, for https, the ``sni_hostname`` request extension so TLS SNI
    and certificate verification still run against the real hostname.
    """
    parts = urlsplit(url)
    host = parts.hostname or ""
    default_port = 443 if parts.scheme == "https" else 80
    port = parts.port or default_port
    ip_literal = f"[{address}]" if ":" in address else address
    netloc = ip_literal if port == default_port else f"{ip_literal}:{port}"
    pinned_url = urlunsplit(
        (parts.scheme, netloc, parts.path or "/", parts.query, "")
    )
    host_header = host if port == default_port else f"{host}:{port}"
    headers = {"Host": host_header}
    extensions: Dict[str, Any] = {}
    if parts.scheme == "https":
        extensions["sni_hostname"] = host
    return pinned_url, headers, extensions


# ─────────────────────────────────────────────────────────────────────
# robots.txt
# ─────────────────────────────────────────────────────────────────────

class RobotsCache:
    """Per-host robots.txt cache. Missing file or fetch error ⇒ allowed."""

    def __init__(self) -> None:
        self._parsers: Dict[str, Optional[robotparser.RobotFileParser]] = {}

    async def allowed(self, client: httpx.AsyncClient, url: str) -> bool:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._parsers:
            self._parsers[origin] = await self._fetch(client, origin)
        parser = self._parsers[origin]
        if parser is None:
            return True
        return parser.can_fetch(USER_AGENT, url)

    async def _fetch(
        self, client: httpx.AsyncClient, origin: str
    ) -> Optional[robotparser.RobotFileParser]:
        """Fetch and parse ``origin``'s robots.txt.

        Follows up to ROBOTS_MAX_REDIRECTS redirect hops manually (the
        client has redirects disabled) — an http→https upgrade or www
        canonicalization 301 must not parse as an empty (allow-all)
        ruleset. Every hop runs through the same SSRF guard + IP pinning
        as page fetches. Any invalid or unreachable outcome keeps the
        conventional fail-open posture: assume allowed (return None).
        """
        try:
            current = origin + "/robots.txt"
            resp: Optional[httpx.Response] = None
            for _hop in range(ROBOTS_MAX_REDIRECTS + 1):
                addresses = resolve_public_addresses(current)
                pinned_url, pin_headers, pin_extensions = build_pinned_request(
                    current, addresses[0]
                )
                resp = await client.get(
                    pinned_url,
                    timeout=ROBOTS_TIMEOUT,
                    headers={"User-Agent": USER_AGENT, **pin_headers},
                    extensions=pin_extensions,
                )
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        return None  # broken redirect → assume allowed
                    current = urljoin(current, location)
                    continue
                break
            else:
                return None  # too many redirects → assume allowed
            if resp is None or resp.status_code >= 400:
                return None  # no robots.txt → everything allowed
            parser = robotparser.RobotFileParser()
            parser.parse(resp.text.splitlines())
            return parser
        except Exception as e:
            logger.debug(
                f"robots.txt fetch failed for {origin}: {e} — assuming allowed"
            )
            return None


# ─────────────────────────────────────────────────────────────────────
# fetch
# ─────────────────────────────────────────────────────────────────────

class FetchSkipped(Exception):
    """A URL that yielded nothing, with the short reason the stats carry."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class FetchedDocument:
    url: str                    # final URL after redirects
    content_type: str           # "type/subtype", lowercased ("" when absent)
    body: bytes
    encoding: Optional[str]
    next_link: Optional[str] = None  # Link: rel="next" header, if any

    def text(self) -> str:
        try:
            return self.body.decode(self.encoding or "utf-8", errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def _link_header_next(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    match = _LINK_NEXT_RE.search(value)
    return match.group(1).strip() if match else None


def skip_reason(exc: BaseException) -> str:
    """The short, classified reason a URL was skipped — what the stats
    histogram and the failure message carry."""
    if isinstance(exc, FetchSkipped):
        return exc.reason
    if isinstance(exc, ValueError):  # SSRF guard / DNS refusals
        message = str(exc)
        if "DNS" in message:
            return "DNS resolution failed"
        if "non-public" in message:
            return "host resolves to a non-public address (SSRF guard)"
        if "scheme" in message:
            return "unsupported URL scheme"
        if "no host" in message.lower():
            return "URL has no host"
        return message[:80]
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.TransportError):
        return f"transport error ({type(exc).__name__})"
    return f"{type(exc).__name__}: {str(exc)[:60]}".rstrip(": ")


async def _stream_pinned(
    client: httpx.AsyncClient, url: str, addresses: List[str]
) -> httpx.Response:
    """Open a streaming GET for ``url`` pinned to the first validated
    address that accepts a connection. The caller closes the response."""
    last: Optional[Exception] = None
    for index, address in enumerate(addresses):
        pinned_url, pin_headers, pin_extensions = build_pinned_request(url, address)
        request = client.build_request(
            "GET",
            pinned_url,
            headers={"User-Agent": USER_AGENT, **pin_headers},
            extensions=pin_extensions,
        )
        try:
            return await client.send(request, stream=True)
        except _CONNECT_ERRORS as exc:
            last = exc
            if index + 1 < len(addresses):
                logger.debug(
                    f"web_fetch: {url} via {address} failed ({exc}); "
                    "trying the next resolved address"
                )
                continue
    raise FetchSkipped(
        f"connection failed ({type(last).__name__ if last else 'no address'})"
    ) from last


async def fetch_document(
    client: httpx.AsyncClient, url: str, robots: RobotsCache
) -> FetchedDocument:
    """Fetch one public URL → the raw document (final URL, content type,
    capped body). Raises FetchSkipped (or the guard's ValueError) with a
    short reason on any failure.

    Redirects are followed manually — the client must be built with
    ``follow_redirects=False`` — so the SSRF guard and robots check run
    on every hop. Each hop is pinned to an address the guard validated
    (IP-literal URL + Host header + SNI extension), so httpx never
    re-resolves the hostname at connect time.
    """
    current = url
    for _hop in range(MAX_REDIRECTS + 1):
        addresses = resolve_public_addresses(current)
        if not await robots.allowed(client, current):
            raise FetchSkipped("disallowed by robots.txt")
        try:
            resp = await _stream_pinned(client, current, addresses)
        except httpx.TimeoutException as exc:
            raise FetchSkipped("timeout") from exc
        except httpx.TransportError as exc:
            raise FetchSkipped(f"transport error ({type(exc).__name__})") from exc
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("location")
                if not location:
                    raise FetchSkipped("redirect without Location")
                current = urljoin(current, location)
                continue
            if resp.status_code >= 400:
                raise FetchSkipped(f"HTTP {resp.status_code}")
            content_type = (
                (resp.headers.get("content-type") or "")
                .split(";")[0]
                .strip()
                .lower()
            )
            size = 0
            chunks: List[bytes] = []
            async for chunk in resp.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size >= MAX_RESPONSE_BYTES:
                    break  # cut: keep the first 2 MiB, drop the rest
            return FetchedDocument(
                url=current,
                content_type=content_type,
                body=b"".join(chunks)[:MAX_RESPONSE_BYTES],
                encoding=resp.charset_encoding,
                next_link=_link_header_next(resp.headers.get("link")),
            )
        except httpx.TimeoutException as exc:
            raise FetchSkipped("timeout") from exc
        except httpx.TransportError as exc:
            raise FetchSkipped(f"transport error ({type(exc).__name__})") from exc
        finally:
            await resp.aclose()
    raise FetchSkipped(f"too many redirects (> {MAX_REDIRECTS})")


# ─────────────────────────────────────────────────────────────────────
# extract
# ─────────────────────────────────────────────────────────────────────

def _extract(html: str) -> Tuple[Optional[str], str]:
    """(title, text) from an HTML document. Text is get_text("\\n") with
    per-line whitespace stripped and runs of blank lines collapsed to one."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    title: Optional[str] = None
    if soup.title is not None:
        title = soup.title.get_text(strip=True) or None
    text = soup.get_text("\n")
    text = "\n".join(line.strip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return title, text


def _item(url: str, title: Optional[str], text: str) -> Dict[str, Any]:
    return {
        "native_id": url,
        "title": title,
        "fields": {"content": text},
        "link": url,
        "source_url": url,
    }


def document_items(
    doc: FetchedDocument,
    records_path: Optional[str] = None,
    next_path: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Optional[str], str]:
    """(items, next_url, note) for a fetched document. Raises FetchSkipped
    with the reason when the body yields nothing collectable."""
    kind = classify_content_type(doc.content_type, doc.body[:64])
    if kind == "pdf":
        raise FetchSkipped("PDF (web_fetch cannot read PDFs)")
    if kind == "unsupported":
        raise FetchSkipped(
            f"unsupported content type {doc.content_type or 'unknown'}"
        )
    text = doc.text()
    if kind == "html":
        title, extracted = _extract(text)
        if not extracted:
            raise FetchSkipped("no text extracted (empty or script-rendered page)")
        return [_item(doc.url, title, extracted)], doc.next_link, "html page"
    if kind == "text":
        stripped = text.strip()
        if not stripped:
            raise FetchSkipped("empty body")
        return [_item(doc.url, None, stripped)], doc.next_link, "text document"
    record_set = extract_records(
        kind, text, doc.url, records_path=records_path, next_path=next_path
    )
    if not record_set.items:
        raise FetchSkipped(record_set.note or "no records found")
    for item in record_set.items:
        item.setdefault("source_url", doc.url)
    return record_set.items, record_set.next_url or doc.next_link, record_set.note


def _page_text(items: List[Dict[str, Any]]) -> str:
    if len(items) == 1 and "content" in (items[0].get("fields") or {}):
        return str(items[0]["fields"]["content"])
    lines = []
    for item in items:
        fields = item.get("fields") or {}
        lines.append(" | ".join(f"{k}: {v}" for k, v in fields.items()))
    return "\n\n".join(lines)


async def fetch_page(
    client: httpx.AsyncClient, url: str, robots: RobotsCache
) -> Tuple[Optional[str], str]:
    """One page → (title, text). The web_search collector's full-page
    upgrade uses this; a record response reads as its records' text.
    Raises on any failure (FetchSkipped or the guard's ValueError)."""
    doc = await fetch_document(client, url, robots)
    items, _next_url, _note = document_items(doc)
    title = items[0].get("title") if len(items) == 1 else None
    return title, _page_text(items)


# ─────────────────────────────────────────────────────────────────────
# collector
# ─────────────────────────────────────────────────────────────────────

def _urls_from_params(params: Dict[str, Any]) -> List[str]:
    urls = params.get("urls")
    if isinstance(urls, str):
        urls = [urls]
    out = [u.strip() for u in (urls or []) if isinstance(u, str) and u.strip()]
    single = params.get("url")
    if isinstance(single, str) and single.strip() and single.strip() not in out:
        out.append(single.strip())
    return out


def _parse_params(
    params: Dict[str, Any],
) -> Tuple[List[str], Optional[str], Optional[str], int]:
    """(urls, records_path, next_path, max_pages) — the contract
    ``validate_plan`` enforces at propose time, re-read leniently here."""
    urls = _urls_from_params(params)
    records_path = params.get("records_path")
    records_path = records_path.strip() if isinstance(records_path, str) and records_path.strip() else None
    next_path = params.get("next_path")
    next_path = next_path.strip() if isinstance(next_path, str) and next_path.strip() else None
    try:
        max_pages = int(params.get("max_pages") or DEFAULT_MAX_PAGES)
    except (TypeError, ValueError):
        max_pages = DEFAULT_MAX_PAGES
    return urls, records_path, next_path, max(1, min(max_pages, MAX_PAGES_CAP))


def _new_stats(n_urls: int) -> Dict[str, Any]:
    return {
        "cost_usd": 0.0,
        "urls": n_urls,
        "pages": 0,
        "items": 0,
        "skipped": [],
        "reasons": {},
    }


def _record_skip(stats: Dict[str, Any], url: str, reason: str) -> None:
    stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
    if len(stats["skipped"]) < MAX_SKIP_DETAILS:
        stats["skipped"].append({"url": url, "reason": reason})


class WebFetchCollector:
    def __init__(self, spec):
        self.spec = spec

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(follow_redirects=False, timeout=FETCH_TIMEOUT)

    async def _walk(
        self,
        client: httpx.AsyncClient,
        robots: RobotsCache,
        seed_url: str,
        records_path: Optional[str],
        next_path: Optional[str],
        max_pages: int,
        on_items: Callable[[List[Dict[str, Any]]], Awaitable[None]],
        stats: Dict[str, Any],
    ) -> None:
        """Fetch ``seed_url`` and up to ``max_pages - 1`` next pages,
        handing each page's items to ``on_items`` (CapReached propagates).
        A page that yields nothing is recorded in the stats and ends this
        seed's pagination — never the build."""
        visited: set = set()
        current: Optional[str] = seed_url
        pages = 0
        while current and pages < max_pages and current not in visited:
            visited.add(current)
            if stats["pages"] or stats["reasons"]:
                await asyncio.sleep(POLITE_DELAY_SECONDS)  # politeness
            try:
                doc = await fetch_document(client, current, robots)
                items, next_url, _note = document_items(doc, records_path, next_path)
            except CapReached:  # defensive: never swallow the cap
                raise
            except Exception as exc:
                reason = skip_reason(exc)
                _record_skip(stats, current, reason)
                logger.warning(f"web_fetch: {current} skipped: {reason}")
                return
            pages += 1
            stats["pages"] += 1
            # on_items sits outside the try above so CapReached propagates.
            await on_items(items)
            current = urljoin(doc.url, next_url) if next_url else None

    async def probe(self, params: dict, credential: Optional[str]) -> dict:
        urls, records_path, next_path, max_pages = _parse_params(params)
        stats = _new_stats(len(urls))
        sample: List[Dict[str, Any]] = []
        found = 0
        robots = RobotsCache()
        async with self._client() as client:
            for url in urls[:_PROBE_URLS]:

                async def on_items(items: List[Dict[str, Any]]) -> None:
                    nonlocal found
                    found += len(items)
                    for item in items[: max(0, _PROBE_SAMPLE_ITEMS - len(sample))]:
                        fields = {
                            k: (v[:_PROBE_SAMPLE_CHARS] if isinstance(v, str) else v)
                            for k, v in (item.get("fields") or {}).items()
                        }
                        sample.append(dict(item, fields=fields))

                await self._walk(
                    client, robots, url, records_path, next_path, 1, on_items, stats
                )
        probed = min(len(urls), _PROBE_URLS)
        if probed and probed < len(urls):
            estimated = int(found / probed * len(urls))
        else:
            estimated = found
        return {
            "estimated_items": estimated * max_pages,
            "estimated_cost_usd": 0.0,
            "sample": sample,
            "urls": stats["urls"],
            "skipped": stats["skipped"],
            "reasons": stats["reasons"],
        }

    async def collect(
        self, params: dict, credential: Optional[str], caps: dict, emit
    ) -> dict:
        urls, records_path, next_path, max_pages = _parse_params(params)
        stats = _new_stats(len(urls))
        robots = RobotsCache()

        async def on_items(items: List[Dict[str, Any]]) -> None:
            for item in items:
                await emit(item)  # CapReached propagates
                stats["items"] += 1

        async with self._client() as client:
            for url in urls:
                await self._walk(
                    client,
                    robots,
                    url,
                    records_path,
                    next_path,
                    max_pages,
                    on_items,
                    stats,
                )
        return stats
