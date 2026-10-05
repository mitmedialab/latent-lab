"""shared/generate/records — the record extraction behind the worker's
web_fetch collector AND the planning agent's fetch_url "collection
preview" (ADR-073). Pure functions: no network, no database.

The contract these pin: a JSON / XML / CSV response is one item PER
RECORD (not one blob), the record list is found where APIs usually put
it (or where ``records_path`` says), nested values flatten to dotted
field names the agent can name in ``schema_hint``, pagination hints are
surfaced, and a response that carries no text says so instead of
silently yielding nothing.
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DB_LOCAL", "true")

from shared.generate.records import (  # noqa: E402
    MAX_RECORDS_PER_RESPONSE,
    classify_content_type,
    collection_preview,
    extract_records,
    flatten_record,
    record_to_item,
)


# ─────────────────────────────────────────────────────────────────────
# Content-type classification
# ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "ctype, expected",
    [
        ("text/html; charset=utf-8", "html"),
        ("application/xhtml+xml", "html"),
        ("application/json", "json"),
        ("application/json; charset=utf-8", "json"),
        ("application/vnd.api+json", "json"),
        ("text/json", "json"),
        ("application/x-ndjson", "json"),
        ("application/xml", "xml"),
        ("text/xml", "xml"),
        ("application/rss+xml", "xml"),
        ("application/atom+xml", "xml"),
        ("text/csv", "csv"),
        ("text/csv; header=present", "csv"),
        ("text/tab-separated-values", "csv"),
        ("text/plain", "text"),
        ("text/markdown", "text"),
        ("application/pdf", "pdf"),
        ("application/octet-stream", "unsupported"),
        ("image/png", "unsupported"),
    ],
)
def test_classify_content_type(ctype, expected):
    assert classify_content_type(ctype) == expected


def test_classify_sniffs_when_the_header_is_missing():
    assert classify_content_type("", b'  {"a": 1}') == "json"
    assert classify_content_type(None, b"[1]") == "json"
    assert classify_content_type("", b'<?xml version="1.0"?><a/>') == "xml"
    assert classify_content_type("", b"<rss>") == "xml"
    assert classify_content_type("", b"%PDF-1.7") == "pdf"
    assert classify_content_type("", b"<!doctype html>") == "html"


# ─────────────────────────────────────────────────────────────────────
# JSON
# ─────────────────────────────────────────────────────────────────────

BILLS = {
    "meta": {"count": 2, "page": 1},
    "results": [
        {
            "id": 7,
            "title": "HB 1",
            "abstract": "<p>An act &amp; more</p>",
            "sponsor": {"name": "Jo", "party": "D"},
            "tags": ["a", "b"],
            "votes": [{"y": 1}, {"n": 2}],
            "filed_date": "2025-01-02",
            "html_url": "https://x.gov/hb1",
        },
        {"id": 8, "title": "HB 2", "abstract": "Second", "sponsor": {"name": "Al"}},
    ],
    "next": "/api/bills?page=2",
}


def test_json_wrapper_key_records_flatten_and_carry_provenance():
    rs = extract_records("json", json.dumps(BILLS), "https://x.gov/api/bills?page=1")
    assert rs.mode == "records"
    assert rs.path == "results"
    assert rs.total_seen == 2 and len(rs.items) == 2
    assert rs.next_url == "/api/bills?page=2"
    assert rs.fields == [
        "id", "title", "abstract", "sponsor.name", "sponsor.party", "tags",
        "votes", "filed_date", "html_url",
    ]
    first = rs.items[0]
    # Nested objects flatten to dotted keys; scalar lists join; object
    # lists survive as JSON text; HTML in values is stripped + unescaped.
    assert first["fields"]["sponsor.name"] == "Jo"
    assert first["fields"]["tags"] == "a, b"
    assert json.loads(first["fields"]["votes"]) == [{"y": 1}, {"n": 2}]
    assert first["fields"]["abstract"] == "An act & more"
    # Identity is scoped to the endpoint (query dropped) so pages of one
    # paginated API share it; title/date/link come from the usual keys.
    assert first["native_id"] == "https://x.gov/api/bills#7"
    assert first["title"] == "HB 1"
    assert first["date"] == "2025-01-02"
    assert first["link"] == "https://x.gov/hb1"
    assert first["source_url"] == "https://x.gov/api/bills?page=1"
    # No link-like field → the fetched URL is the link.
    assert rs.items[1]["link"] == "https://x.gov/api/bills?page=1"


def test_json_top_level_list_nested_wrapper_and_ndjson():
    top = extract_records("json", json.dumps([{"t": "a"}, {"t": "b"}]), "https://x/l")
    assert top.mode == "records" and top.path == "$" and len(top.items) == 2

    nested = extract_records(
        "json", json.dumps({"data": {"bills": [{"billId": "HB1", "text": "x"}]}}), "https://x/api"
    )
    assert nested.path == "data.bills"
    assert nested.items[0]["native_id"] == "https://x/api#HB1"

    nd = extract_records("json", '{"id":1,"t":"a"}\n{"id":2,"t":"b"}\n', "https://x/nd")
    assert nd.mode == "records" and nd.total_seen == 2


def test_json_prefers_a_known_wrapper_key_over_other_lists():
    body = {"facets": [{"name": "year", "count": 3}], "results": [{"title": "r"}]}
    rs = extract_records("json", json.dumps(body), "https://x/q")
    assert rs.path == "results"


def test_json_records_path_explicit_map_and_fallback():
    body = {"data": {"bills": [{"billId": "HB1", "text": "x"}], "meta": {"n": 1}}}
    explicit = extract_records("json", json.dumps(body), "https://x/api", records_path="data.bills")
    assert explicit.path == "data.bills" and len(explicit.items) == 1

    keyed = extract_records(
        "json",
        json.dumps({"by_id": {"a": {"text": "one"}, "b": {"text": "two"}}}),
        "https://x/map",
        records_path="by_id",
    )
    assert keyed.mode == "records" and {i["fields"]["_key"] for i in keyed.items} == {"a", "b"}

    wrong = extract_records("json", json.dumps(body), "https://x/api", records_path="nope")
    assert wrong.path == "data.bills"
    assert wrong.note.startswith("records_path 'nope' did not name a list — auto-detected instead.")


def test_json_next_url_detection_and_next_path():
    linked = extract_records(
        "json", json.dumps({"items": [{"t": "a"}], "links": {"next": {"href": "https://x/p2"}}}), "https://x/p1"
    )
    assert linked.next_url == "https://x/p2"
    explicit = extract_records(
        "json",
        json.dumps({"items": [{"t": "a"}], "paging": {"cursor_url": "https://x/c2"}}),
        "https://x/p1",
        next_path="paging.cursor_url",
    )
    assert explicit.next_url == "https://x/c2"
    # An explicit path that resolves to nothing never falls back to guessing.
    none = extract_records(
        "json", json.dumps({"items": [{"t": "a"}], "next": "https://x/p2"}), "https://x/p1", next_path="paging.none"
    )
    assert none.next_url is None


def test_json_document_mode_and_records_without_text():
    doc = extract_records("json", json.dumps({"a": 1, "b": {"c": "d"}}), "https://x/y")
    assert doc.mode == "document" and len(doc.items) == 1
    assert doc.items[0]["native_id"] == "https://x/y"
    assert '"c": "d"' in doc.items[0]["fields"]["content"]
    assert "no record list detected" in doc.note

    ids = extract_records("json", json.dumps({"items": [{"id": 1}, {"id": 2}]}), "https://x/ids")
    assert ids.mode == "records" and ids.items == [] and ids.total_seen == 2
    assert "none carries a text field" in ids.note

    bad = extract_records("json", "not json at all", "https://x/j")
    assert bad.mode == "document" and bad.items[0]["fields"]["content"] == "not json at all"


def test_json_per_response_cap():
    body = json.dumps([{"t": str(i)} for i in range(50)])
    rs = extract_records("json", body, "https://x/big", max_records=10)
    assert len(rs.items) == 10 and rs.total_seen == 50
    assert extract_records("json", body, "https://x/big", max_records=10 ** 9).total_seen == 50
    assert MAX_RECORDS_PER_RESPONSE >= 1000


def test_flatten_and_record_to_item_edge_cases():
    assert flatten_record({"a": {"b": {"c": "d"}}, "n": None, "e": ""}) == {"a.b.c": "d"}
    assert record_to_item({"id": 1}, "https://x/") is None
    assert record_to_item(42, "https://x/") is None
    scalar = record_to_item("just text", "https://x/")
    assert scalar["fields"] == {"content": "just text"} and scalar["native_id"] is None
    # Any string field counts as text (an id-only record still lands; the
    # agent's schema_hint.parts names the real text field), and an
    # id-like key scopes the identity to the endpoint.
    thin = record_to_item({"objectID": "x9", "score": 3}, "https://x/")
    assert thin["native_id"] == "https://x/#x9" and thin["fields"] == {"objectID": "x9", "score": 3}


# ─────────────────────────────────────────────────────────────────────
# XML: Atom, RSS, generic
# ─────────────────────────────────────────────────────────────────────

ATOM = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<feed xmlns="http://www.w3.org/2005/Atom"><title>F</title>'
    '<link rel="next" href="https://x/feed?p=2"/>'
    "<entry><id>urn:1</id><title>T1</title><updated>2025-02-03T00:00:00Z</updated>"
    '<link rel="alternate" href="https://x/1"/>'
    '<summary type="html">&lt;b&gt;Hi&lt;/b&gt; there</summary>'
    "<author><name>Ann</name></author></entry>"
    "<entry><id>urn:2</id><title>T2</title><content>Body two</content></entry></feed>"
)

RSS = (
    "<rss><channel><title>C</title>"
    "<item><title>I1</title><link>https://x/i1</link><description>D1</description>"
    "<pubDate>Mon, 01 Jan 2025</pubDate><guid>g1</guid></item>"
    "<item><title>I2</title><description>D2</description></item></channel></rss>"
)


def test_atom_entries_become_records_with_feed_next_link():
    rs = extract_records("xml", ATOM, "https://x/feed")
    assert rs.mode == "records" and rs.path == "entry" and rs.total_seen == 2
    assert rs.next_url == "https://x/feed?p=2"
    first = rs.items[0]
    assert first["fields"]["link"] == "https://x/1"
    assert first["fields"]["summary"] == "Hi there"  # html-typed summary stripped
    assert first["fields"]["author.name"] == "Ann"
    assert first["native_id"] == "https://x/feed#urn:1"
    assert first["title"] == "T1" and first["date"] == "2025-02-03T00:00:00Z"
    assert first["link"] == "https://x/1"


def test_rss_items_generic_repeats_and_encoding_declaration():
    rss = extract_records("xml", RSS, "https://x/rss")
    assert rss.path == "item"
    assert [i["native_id"] for i in rss.items] == ["https://x/rss#g1", None]
    assert rss.items[0]["link"] == "https://x/i1" and rss.items[0]["date"] == "Mon, 01 Jan 2025"

    generic = extract_records(
        "xml",
        "<records><record><name>a</name><v>1</v></record><record><name>b</name><v>2</v></record></records>",
        "https://x/g",
    )
    assert generic.path == "record" and generic.items[0]["fields"] == {"name": "a", "v": "1"}

    # The body is already-decoded text: a Latin-1 declaration must not
    # re-decode it (the mojibake case).
    latin = (
        '<?xml version="1.0" encoding="ISO-8859-1"?><rss><channel>'
        "<item><title>café</title><description>x</description></item>"
        "<item><title>b</title><description>y</description></item></channel></rss>"
    )
    assert extract_records("xml", latin, "https://x/l").items[0]["title"] == "café"


def test_xml_records_path_document_fallback_and_parse_error():
    explicit = extract_records(
        "xml", "<r><row><t>a</t></row><row><t>b</t></row><other><t>c</t></other></r>", "https://x/r", records_path="row"
    )
    assert explicit.path == "row" and len(explicit.items) == 2

    doc = extract_records("xml", "<doc><title>Only</title><body>Some text</body></doc>", "https://x/d")
    assert doc.mode == "document" and "Some text" in doc.items[0]["fields"]["content"]

    broken = extract_records("xml", "<a><b>unclosed", "https://x/b")
    assert broken.mode == "document" and broken.items[0]["fields"]["content"] == "unclosed"


# ─────────────────────────────────────────────────────────────────────
# CSV
# ─────────────────────────────────────────────────────────────────────

def test_csv_rows_and_tsv_sniffing():
    rs = extract_records("csv", 'id,name,text\n1,A,hello\n2,B,"multi, line"\n', "https://x/data.csv")
    assert rs.mode == "records" and rs.path == "rows" and rs.total_seen == 2
    assert rs.items[1]["fields"] == {"id": "2", "name": "B", "text": "multi, line"}
    assert rs.items[1]["native_id"] == "https://x/data.csv#2"
    assert rs.items[1]["title"] == "B"

    tsv = extract_records("csv", "id\ttext\n1\thello world\n", "https://x/t.tsv")
    assert tsv.items[0]["fields"] == {"id": "1", "text": "hello world"}

    assert extract_records("csv", "id,text\n", "https://x/empty.csv").mode == "document"


def test_extract_records_rejects_non_record_kinds():
    with pytest.raises(ValueError):
        extract_records("html", "<p>x</p>", "https://x/")


# ─────────────────────────────────────────────────────────────────────
# The agent-facing preview
# ─────────────────────────────────────────────────────────────────────

def test_collection_preview_lines():
    rs = extract_records("json", json.dumps(BILLS), "https://x.gov/api/bills")
    line = collection_preview(rs, "json")
    assert line.startswith("Collection preview: web_fetch would collect 2 record(s) from this JSON response (records_path: results; fields: id, title, abstract, sponsor.name")
    assert "A next-page link was found (/api/bills?page=2); set params.max_pages" in line

    doc = extract_records("json", json.dumps({"a": 1}), "https://x/y")
    assert collection_preview(doc, "json").startswith("Collection preview: web_fetch would land this JSON response as ONE item")

    ids = extract_records("json", json.dumps({"items": [{"id": 1}]}), "https://x/ids")
    assert "found 1 record(s) at items in this JSON response but none carries a text field" in collection_preview(ids, "json")

    capped = extract_records("json", json.dumps([{"t": str(i)} for i in range(20)]), "https://x/c", max_records=5)
    assert "(of 20; per-response cap" in collection_preview(capped, "json")
