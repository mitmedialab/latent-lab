"""generate_worker/collectors/web_fetch.py over canned HTTP (ADR-073):
no DNS, no network — the SSRF resolver is stubbed and httpx is given a
MockTransport keyed on the Host header the pinning sets.

Pins the behaviour behind the "no items collected — web_fetch: 0 items"
failure this collector used to produce silently: API responses (JSON,
XML/Atom, CSV) collect one item per record instead of being rejected as
non-text; pagination follows next links up to ``max_pages``; every
skipped URL is counted with a classified reason in the returned stats;
a connection failure on one resolved address falls through to the next;
and a CapReached from ``emit`` still propagates.
"""

import asyncio
import json
import os
import sys
from types import SimpleNamespace

import pytest

httpx = pytest.importorskip("httpx")
pytest.importorskip("bs4")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "generate_worker"))
os.environ.setdefault("DB_LOCAL", "true")

from collectors import web_fetch  # noqa: E402
from shared.generate.collectors import CapReached  # noqa: E402

ADDRESS = "93.184.216.34"
ADDRESS_V6 = "2606:2800:220:1:248:1893:25c8:1946"
# Captured before any fixture replaces it (scheme refusals need no DNS).
_REAL_RESOLVE = web_fetch.resolve_public_addresses


@pytest.fixture()
def fake_web(monkeypatch):
    """(routes, calls): routes maps "host/path?query" → response spec
    {status, ctype, body, headers, raise}; calls records (key, pinned
    address) per request so pinning and fallbacks can be asserted."""
    routes = {}
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.headers.get("host", "")
        key = host + request.url.raw_path.decode()
        calls.append((key, request.url.host))
        spec = routes.get(key)
        if spec is None:
            return httpx.Response(404)
        if spec.get("raise") is not None:
            exc = spec["raise"]
            if callable(exc):
                exc = exc(request)
            if exc is not None:
                raise exc
        headers = {"content-type": spec.get("ctype", "text/html; charset=utf-8")}
        headers.update(spec.get("headers") or {})
        return httpx.Response(spec.get("status", 200), headers=headers, content=spec.get("body", b""))

    monkeypatch.setattr(web_fetch, "resolve_public_addresses", lambda url: [ADDRESS])
    monkeypatch.setattr(web_fetch, "POLITE_DELAY_SECONDS", 0)
    monkeypatch.setattr(
        web_fetch.WebFetchCollector,
        "_client",
        lambda self: httpx.AsyncClient(
            transport=httpx.MockTransport(handler), follow_redirects=False
        ),
    )
    return routes, calls


def _collect(params, emit=None, caps=None):
    collected = []

    async def _emit(item):
        collected.append(item)

    collector = web_fetch.WebFetchCollector(SimpleNamespace(kind="web_fetch"))
    stats = asyncio.run(collector.collect(params, None, caps or {}, emit or _emit))
    return collected, stats


def _bills(page, total_pages=1):
    body = {
        "results": [
            {"id": f"{page}-{i}", "title": f"Bill {page}-{i}", "abstract": f"text {page} {i}"}
            for i in range(2)
        ]
    }
    if page < total_pages:
        body["next"] = f"/v1/bills?page={page + 1}"
    return json.dumps(body).encode()


def test_json_api_response_collects_one_item_per_record(fake_web):
    routes, calls = fake_web
    routes["api.example/v1/bills"] = {"ctype": "application/json", "body": _bills(1)}

    items, stats = _collect({"urls": ["https://api.example/v1/bills"]})

    assert [i["title"] for i in items] == ["Bill 1-0", "Bill 1-1"]
    assert items[0]["fields"]["abstract"] == "text 1 0"
    assert items[0]["native_id"] == "https://api.example/v1/bills#1-0"
    assert items[0]["source_url"] == "https://api.example/v1/bills"
    assert stats == {
        "cost_usd": 0.0, "urls": 1, "pages": 1, "items": 2, "skipped": [], "reasons": {},
    }
    # The request went to the pinned address, with the real host in Host.
    assert calls[-1] == ("api.example/v1/bills", ADDRESS)


def test_pagination_follows_json_next_up_to_max_pages(fake_web):
    routes, calls = fake_web
    for page in (1, 2, 3):
        routes[f"api.example/v1/bills?page={page}" if page > 1 else "api.example/v1/bills"] = {
            "ctype": "application/json", "body": _bills(page, total_pages=3),
        }

    items, stats = _collect({"urls": ["https://api.example/v1/bills"], "max_pages": 2})
    assert [i["title"] for i in items] == ["Bill 1-0", "Bill 1-1", "Bill 2-0", "Bill 2-1"]
    assert stats["pages"] == 2 and stats["items"] == 4
    assert not any(k.endswith("page=3") for k, _ in calls)

    # Default: one page per URL.
    items, stats = _collect({"urls": ["https://api.example/v1/bills"]})
    assert len(items) == 2 and stats["pages"] == 1


def test_html_pages_follow_link_header_next_and_atom_feeds_expand(fake_web):
    routes, _calls = fake_web
    routes["site.example/list"] = {
        "body": b"<html><head><title>Page 1</title></head><body><p>One</p><script>x()</script></body></html>",
        "headers": {"link": '<https://site.example/list?p=2>; rel="next"'},
    }
    routes["site.example/list?p=2"] = {
        "body": b"<html><head><title>Page 2</title></head><body><p>Two</p></body></html>",
    }
    routes["feeds.example/atom"] = {
        "ctype": "application/atom+xml",
        "body": (
            b'<feed xmlns="http://www.w3.org/2005/Atom">'
            b"<entry><id>a</id><title>A</title><summary>Alpha</summary></entry>"
            b"<entry><id>b</id><title>B</title><summary>Beta</summary></entry></feed>"
        ),
    }

    items, stats = _collect(
        {"urls": ["https://site.example/list", "https://feeds.example/atom"], "max_pages": 5}
    )
    # An HTML page's extracted text keeps its <title> line (existing
    # extractor behaviour); scripts are dropped.
    assert [(i["title"], i["fields"].get("content", i["fields"].get("summary"))) for i in items] == [
        ("Page 1", "Page 1\nOne"), ("Page 2", "Page 2\nTwo"), ("A", "Alpha"), ("B", "Beta"),
    ]
    assert stats["pages"] == 3 and stats["items"] == 4 and stats["reasons"] == {}


def test_csv_and_plain_text_bodies(fake_web):
    routes, _calls = fake_web
    routes["data.example/rows.csv"] = {"ctype": "text/csv", "body": b"id,text\n1,hello\n2,world\n"}
    routes["data.example/notes.txt"] = {"ctype": "text/plain", "body": b"  plain notes  "}

    items, stats = _collect({"urls": ["https://data.example/rows.csv", "https://data.example/notes.txt"]})
    assert [i["fields"] for i in items] == [
        {"id": "1", "text": "hello"}, {"id": "2", "text": "world"}, {"content": "plain notes"},
    ]
    assert stats["items"] == 3


def test_every_skipped_url_is_counted_with_a_reason(fake_web):
    routes, _calls = fake_web
    routes["a.example/robots.txt"] = {"ctype": "text/plain", "body": b"User-agent: *\nDisallow: /private\n"}
    routes["a.example/private/x"] = {"body": b"<p>secret</p>"}
    routes["a.example/doc.pdf"] = {"ctype": "application/pdf", "body": b"%PDF-1.7"}
    routes["a.example/blob"] = {"ctype": "application/octet-stream", "body": b"\x00\x01"}
    routes["a.example/forbidden"] = {"status": 403, "body": b"no"}
    routes["a.example/shell"] = {"body": b"<html><body><script>render()</script></body></html>"}
    routes["a.example/ids"] = {"ctype": "application/json", "body": b'{"items": [{"id": 1}]}'}
    routes["a.example/slow"] = {"raise": httpx.ReadTimeout("slow")}
    routes["a.example/down"] = {"raise": httpx.ConnectError("refused")}
    routes["a.example/loop"] = {"status": 302, "headers": {"location": "https://a.example/loop"}}

    urls = [
        "https://a.example/private/x", "https://a.example/doc.pdf", "https://a.example/blob",
        "https://a.example/forbidden", "https://a.example/shell", "https://a.example/ids",
        "https://a.example/slow", "https://a.example/down", "https://a.example/missing",
        "https://a.example/loop",
    ]
    items, stats = _collect({"urls": urls})

    assert items == [] and stats["items"] == 0 and stats["pages"] == 0
    assert stats["urls"] == len(urls)
    assert stats["reasons"] == {
        "disallowed by robots.txt": 1,
        "PDF (web_fetch cannot read PDFs)": 1,
        "unsupported content type application/octet-stream": 1,
        "HTTP 403": 1,
        "no text extracted (empty or script-rendered page)": 1,
        "1 record(s) at items but none carries a text field to embed": 1,
        "timeout": 1,
        "connection failed (ConnectError)": 1,
        "HTTP 404": 1,
        "too many redirects (> 3)": 1,
    }
    assert {s["url"] for s in stats["skipped"]} == set(urls)
    assert stats["skipped"][0] == {"url": urls[0], "reason": "disallowed by robots.txt"}


def test_guard_refusals_are_reported_not_raised(fake_web, monkeypatch):
    routes, _calls = fake_web

    def resolve(url):
        if "internal" in url:
            raise ValueError("'internal' resolves to non-public address 10.0.0.1 — refusing (SSRF guard)")
        if "nxdomain" in url:
            raise ValueError("DNS resolution failed for 'nxdomain.example': gaierror")
        if not url.startswith("http"):
            _REAL_RESOLVE(url)  # the real guard refuses non-http schemes before DNS
        return [ADDRESS]

    monkeypatch.setattr(web_fetch, "resolve_public_addresses", resolve)
    routes["ok.example/"] = {"body": b"<p>fine</p>"}
    items, stats = _collect(
        {"urls": ["http://internal/", "https://nxdomain.example/", "ftp://x/", "https://ok.example/"]}
    )
    assert len(items) == 1
    assert stats["reasons"] == {
        "host resolves to a non-public address (SSRF guard)": 1,
        "DNS resolution failed": 1,
        "unsupported URL scheme": 1,
    }


def test_connection_failure_falls_through_to_the_next_resolved_address(fake_web, monkeypatch):
    routes, calls = fake_web
    monkeypatch.setattr(web_fetch, "resolve_public_addresses", lambda url: [ADDRESS_V6, ADDRESS])
    routes["dual.example/"] = {
        "body": b"<p>reached</p>",
        "raise": lambda request: httpx.ConnectError("unreachable") if request.url.host == ADDRESS_V6 else None,
    }
    items, stats = _collect({"urls": ["https://dual.example/"]})
    assert len(items) == 1 and stats["reasons"] == {}
    assert [addr for key, addr in calls if key == "dual.example/"] == [ADDRESS_V6, ADDRESS]


def test_redirects_are_followed_with_every_hop_guarded(fake_web, monkeypatch):
    routes, calls = fake_web
    resolved = []

    def resolve(url):
        resolved.append(url)
        return [ADDRESS]

    monkeypatch.setattr(web_fetch, "resolve_public_addresses", resolve)
    routes["old.example/x"] = {"status": 301, "headers": {"location": "https://new.example/y"}}
    routes["new.example/y"] = {"body": b"<html><head><title>New</title></head><body>moved</body></html>"}
    items, stats = _collect({"urls": ["https://old.example/x"]})
    assert len(items) == 1 and items[0]["title"] == "New"
    # The item keeps the URL the user planned as its identity.
    assert items[0]["native_id"] == "https://new.example/y"
    assert "https://old.example/x" in resolved and "https://new.example/y" in resolved


def test_cap_reached_from_emit_propagates(fake_web):
    routes, _calls = fake_web
    routes["api.example/v1/bills"] = {"ctype": "application/json", "body": _bills(1)}

    async def emit(_item):
        raise CapReached("max_items (1) reached")

    with pytest.raises(CapReached):
        _collect({"urls": ["https://api.example/v1/bills"]}, emit=emit)


def test_fetch_page_compat_and_probe(fake_web):
    routes, _calls = fake_web
    routes["site.example/p"] = {"body": b"<html><head><title>T</title></head><body>Body text</body></html>"}
    routes["api.example/v1/bills"] = {"ctype": "application/json", "body": _bills(1)}
    routes["a.example/doc.pdf"] = {"ctype": "application/pdf", "body": b"%PDF"}

    async def _page():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(404)), follow_redirects=False
        ):
            pass
        collector = web_fetch.WebFetchCollector(None)
        async with collector._client() as client:
            robots = web_fetch.RobotsCache()
            return await web_fetch.fetch_page(client, "https://site.example/p", robots)

    assert asyncio.run(_page()) == ("T", "T\nBody text")

    collector = web_fetch.WebFetchCollector(None)
    probe = asyncio.run(
        collector.probe(
            {"urls": ["https://api.example/v1/bills", "https://a.example/doc.pdf", "https://site.example/p"]},
            None,
        )
    )
    assert probe["estimated_items"] == 3 and probe["estimated_cost_usd"] == 0.0
    assert [s["title"] for s in probe["sample"]] == ["Bill 1-0", "Bill 1-1", "T"]
    assert probe["reasons"] == {"PDF (web_fetch cannot read PDFs)": 1}
