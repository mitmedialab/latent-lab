"""Record extraction for fetched bodies (ADR-073, ``web_fetch``).

One fetched URL is not always one item. The sources worth collecting are
often APIs and feeds — a single JSON, XML/Atom/RSS or CSV response that
carries hundreds of records — and a build that lands such a response as
ONE item (or, worse, rejects it for not being ``text/html``) is not the
dataset the user asked for.

This module turns one body into collector-neutral items, and it is the
SAME code in both places that look at a fetched body:

- the app server's ``fetch_url`` discovery tool, which prefixes what it
  shows the planning agent with a "collection preview" line (how many
  records the build would take from this URL, from where, with which
  fields), so the agent plans ``records_path`` / ``schema_hint`` from
  facts rather than guesses;
- the generate-worker's ``web_fetch`` collector, which emits exactly
  those records.

Import-safe and dependency-free (stdlib ``json``, ``xml.etree``, ``csv``
only): both servers import it; neither needs bs4 or httpx for this. HTML
extraction stays with the callers (bs4 in both).
"""

from __future__ import annotations

import csv
import html as html_lib
import io
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit

# Hard backstop per response — the builder's caps bound the total.
MAX_RECORDS_PER_RESPONSE = 5000
MAX_FIELD_CHARS = 20_000
MAX_FLATTEN_DEPTH = 4
# Record lists are looked for this deep inside a JSON object (``{"data":
# {"bills": [...]}}`` is depth 2).
MAX_DETECT_DEPTH = 3

BODY_KINDS = ("html", "json", "xml", "csv", "text", "pdf", "unsupported")
RECORD_KINDS = ("json", "xml", "csv")

# Well-known wrapper keys, in preference order, for JSON responses that
# put their record list under a top-level key. Anything else is found by
# the depth-bounded scan below; these only break ties.
_PREFERRED_LIST_KEYS = (
    "results", "data", "items", "records", "entries", "hits", "docs",
    "rows", "objects", "features", "value", "content", "list", "bills",
    "patents", "articles", "posts", "documents", "elements", "collection",
)
_NEXT_KEYS = (
    "next", "next_url", "nextUrl", "next_page_url", "nextPageUrl",
    "next_page", "nextPage", "next_link", "nextLink",
)
_NEXT_PATHS = ("links.next", "paging.next", "meta.next", "pagination.next")

_TITLE_KEYS = ("title", "name", "headline", "subject", "label")
_DATE_KEYS = (
    "date", "published", "published_at", "publishedAt", "pubdate",
    "pubDate", "pub_date", "datetime", "timestamp", "created_at",
    "createdAt", "created", "updated_at", "updatedAt", "updated",
)
_LINK_KEYS = ("url", "link", "href", "html_url", "web_url", "permalink", "uri")
_ID_KEYS = ("id", "_id", "uuid", "guid", "key", "identifier", "objectID", "doi", "slug")

_HTML_TAG_RE = re.compile(r"<[a-zA-Z/!][^>]*>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")


@dataclass
class RecordSet:
    """What one fetched body yields.

    ``mode`` is ``"records"`` when a list of records was found (one item
    per record) and ``"document"`` when the body is landed as a single
    item. ``path`` names where the records came from (a dotted JSON path
    or an XML tag) so the agent can pin it with ``params.records_path``;
    ``fields`` lists the record keys seen; ``next_url`` is a pagination
    hint found in the body (absolute or relative — callers resolve it
    against the fetched URL); ``note`` is one line for logs and the
    agent preview.
    """

    mode: str
    items: List[Dict[str, Any]] = field(default_factory=list)
    path: Optional[str] = None
    fields: List[str] = field(default_factory=list)
    total_seen: int = 0
    next_url: Optional[str] = None
    note: str = ""


# ─────────────────────────────────────────────────────────────────────
# Content-type classification (shared by both fetchers)
# ─────────────────────────────────────────────────────────────────────

def classify_content_type(content_type: Optional[str], body_head: bytes = b"") -> str:
    """Map a Content-Type header (and, when it is missing, the first bytes
    of the body) onto one of BODY_KINDS."""
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    if not ctype:
        head = body_head.lstrip()[:64].lower()
        if head.startswith((b"{", b"[")):
            return "json"
        if head.startswith((b"<?xml", b"<rss", b"<feed")):
            return "xml"
        if head.startswith(b"%pdf"):
            return "pdf"
        return "html"
    if "html" in ctype:  # text/html, application/xhtml+xml
        return "html"
    if ctype.endswith("json"):  # application/json, text/json, +json, x-ndjson
        return "json"
    if ctype.endswith("xml"):  # application/xml, text/xml, rss/atom +xml
        return "xml"
    if ctype in ("text/csv", "application/csv", "text/tab-separated-values"):
        return "csv"
    if ctype.endswith("pdf"):
        return "pdf"
    if ctype.startswith("text/"):
        return "text"
    return "unsupported"


# ─────────────────────────────────────────────────────────────────────
# Value helpers
# ─────────────────────────────────────────────────────────────────────

def _strip_html(value: str) -> str:
    """Drop markup from a string value that carries HTML (feeds and APIs
    routinely ship ``<p>…</p>`` descriptions) — the embedding text must
    not be tags."""
    if "<" not in value or not _HTML_TAG_RE.search(value):
        return value
    text = _HTML_TAG_RE.sub(" ", value)
    text = html_lib.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def _clean_scalar(value: Any) -> Any:
    if isinstance(value, str):
        text = _strip_html(value).strip()
        return text[:MAX_FIELD_CHARS] if text else None
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    return None if value is None else str(value)[:MAX_FIELD_CHARS]


def flatten_record(record: Any, prefix: str = "", depth: int = 0) -> Dict[str, Any]:
    """Flatten a JSON record into ``{"dotted.key": scalar}``.

    Nested objects become dotted keys (``sponsor.name``); lists of
    scalars join with ", "; lists of objects (and anything past
    MAX_FLATTEN_DEPTH) are kept as compact JSON text so no data is lost
    and the agent can still name the field.
    """
    out: Dict[str, Any] = {}
    if isinstance(record, dict):
        for key, value in record.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, dict) and depth < MAX_FLATTEN_DEPTH:
                out.update(flatten_record(value, name, depth + 1))
            elif isinstance(value, list):
                if all(not isinstance(v, (dict, list)) for v in value):
                    joined = ", ".join(
                        str(_clean_scalar(v)) for v in value if _clean_scalar(v) is not None
                    )
                    if joined:
                        out[name] = joined[:MAX_FIELD_CHARS]
                elif value:
                    out[name] = json.dumps(value, ensure_ascii=False)[:MAX_FIELD_CHARS]
            elif isinstance(value, dict):  # too deep: keep as JSON text
                if value:
                    out[name] = json.dumps(value, ensure_ascii=False)[:MAX_FIELD_CHARS]
            else:
                cleaned = _clean_scalar(value)
                if cleaned is not None:
                    out[name] = cleaned
    elif prefix:
        cleaned = _clean_scalar(record)
        if cleaned is not None:
            out[prefix] = cleaned
    return out


def _first_field(fields: Dict[str, Any], preferred: Iterable[str], suffixes: Tuple[str, ...] = ()) -> Optional[str]:
    """The first key matching ``preferred`` exactly (case-insensitive), else
    the first key ending with one of ``suffixes`` — top-level keys before
    dotted ones."""
    lowered = {k.lower(): k for k in fields}
    for name in preferred:
        key = lowered.get(name.lower())
        if key is not None and fields.get(key) not in (None, ""):
            return key
    if suffixes:
        for key in sorted(fields, key=lambda k: ("." in k, k)):
            low = key.lower().rsplit(".", 1)[-1]
            if low.endswith(suffixes) and fields.get(key) not in (None, ""):
                return key
    return None


def _endpoint(url: str) -> str:
    """The URL without query/fragment — pages of one paginated endpoint
    share it, so record ids stay stable across pages."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def record_to_item(record: Any, url: str) -> Optional[Dict[str, Any]]:
    """One record → the collector-neutral item shape ({native_id, title,
    fields, date, link, source_url}). ``native_id`` is derived from an
    id-like field when the record has one (scoped to the endpoint), and
    left None otherwise so the builder's content-hash identity applies;
    ``schema_hint.native_id`` overrides both. Returns None for a record
    with no usable text at all."""
    fields = flatten_record(record) if isinstance(record, dict) else {}
    if not fields:
        cleaned = _clean_scalar(record)
        if cleaned is None or not str(cleaned).strip():
            return None
        fields = {"content": cleaned}
    if not any(isinstance(v, str) and v.strip() for v in fields.values()):
        return None

    title_key = _first_field(fields, _TITLE_KEYS, ("title",))
    date_key = _first_field(fields, _DATE_KEYS, ("_date", "date"))
    link_key = None
    for key in (_first_field(fields, _LINK_KEYS, ("_url", "url", "link")),):
        value = fields.get(key) if key else None
        if isinstance(value, str) and value.lower().startswith(("http://", "https://")):
            link_key = key
    id_key = _first_field(fields, _ID_KEYS, ("_id", "id"))

    native_id = None
    if id_key is not None:
        raw_id = fields.get(id_key)
        if isinstance(raw_id, (str, int)) and str(raw_id).strip():
            native_id = f"{_endpoint(url)}#{str(raw_id).strip()}"

    title = fields.get(title_key) if title_key else None
    date = fields.get(date_key) if date_key else None
    return {
        "native_id": native_id,
        "title": str(title)[:500] if isinstance(title, (str, int, float)) else None,
        "fields": fields,
        "date": str(date) if isinstance(date, (str, int, float)) else None,
        "link": fields.get(link_key) if link_key else url,
        "source_url": url,
    }


def _records_to_items(records: List[Any], url: str, max_records: int) -> Tuple[List[Dict[str, Any]], List[str]]:
    items: List[Dict[str, Any]] = []
    field_names: List[str] = []
    seen_fields = set()
    for record in records[:max_records]:
        item = record_to_item(record, url)
        if item is None:
            continue
        items.append(item)
        for name in item["fields"]:
            if name not in seen_fields:
                seen_fields.add(name)
                field_names.append(name)
    return items, field_names


# ─────────────────────────────────────────────────────────────────────
# JSON
# ─────────────────────────────────────────────────────────────────────

def _walk(data: Any, path: str) -> Tuple[bool, Any]:
    """Resolve a dotted path (list indices allowed: ``data.0.items``).
    Returns (found, value)."""
    current = data
    for part in [p for p in path.replace("/", ".").split(".") if p not in ("", "$")]:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _is_record_list(value: Any) -> bool:
    if not isinstance(value, list) or not value:
        return False
    dicts = sum(1 for v in value if isinstance(v, dict))
    return dicts * 2 >= len(value)  # a majority of objects


def _detect_record_list(data: Any) -> Tuple[Optional[str], Optional[List[Any]]]:
    """Find the record list in a JSON document: the document itself when
    it is a list; otherwise the best list of objects within
    MAX_DETECT_DEPTH — a well-known wrapper key wins, then the shallowest,
    then the longest."""
    if _is_record_list(data):
        return "$", data
    if not isinstance(data, dict):
        return None, None
    candidates: List[Tuple[int, int, int, str, List[Any]]] = []  # (pref, depth, -len, path, list)
    queue: List[Tuple[Any, str, int]] = [(data, "", 0)]
    while queue:
        node, path, depth = queue.pop(0)
        if not isinstance(node, dict):
            continue
        for key, value in node.items():
            child_path = f"{path}.{key}" if path else str(key)
            if _is_record_list(value):
                pref = (
                    _PREFERRED_LIST_KEYS.index(str(key))
                    if str(key) in _PREFERRED_LIST_KEYS
                    else len(_PREFERRED_LIST_KEYS)
                )
                candidates.append((pref, depth, -len(value), child_path, value))
            elif isinstance(value, dict) and depth + 1 < MAX_DETECT_DEPTH:
                queue.append((value, child_path, depth + 1))
    if not candidates:
        return None, None
    candidates.sort(key=lambda c: (c[0], c[1], c[2], c[3]))
    _pref, _depth, _neglen, path, records = candidates[0]
    return path, records


def _detect_next_url(data: Any, next_path: Optional[str]) -> Optional[str]:
    if next_path:
        found, value = _walk(data, next_path)
        if found and isinstance(value, str) and value.strip():
            return value.strip()
        return None
    if not isinstance(data, dict):
        return None
    for key in _NEXT_KEYS:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, dict):  # {"next": {"href": ...}}
            href = value.get("href") or value.get("url")
            if isinstance(href, str) and href.strip():
                return href.strip()
    for path in _NEXT_PATHS:
        found, value = _walk(data, path)
        if found:
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict):
                href = value.get("href") or value.get("url")
                if isinstance(href, str) and href.strip():
                    return href.strip()
    return None


def _parse_json(body: str) -> Tuple[Optional[Any], Optional[str]]:
    try:
        return json.loads(body), None
    except ValueError:
        pass
    # Newline-delimited JSON (application/x-ndjson, .jsonl exports).
    rows: List[Any] = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            return None, "body is not valid JSON"
    return (rows, None) if rows else (None, "body is not valid JSON")


def _json_records(
    body: str, url: str, records_path: Optional[str], next_path: Optional[str], max_records: int
) -> RecordSet:
    data, error = _parse_json(body)
    if error:
        text = body.strip()
        if not text:
            return RecordSet(mode="document", note=error)
        return RecordSet(
            mode="document",
            items=[_document_item(url, None, text)],
            note=f"{error} — landed as one item",
        )

    path: Optional[str] = None
    records: Optional[List[Any]] = None
    note = ""
    if records_path:
        found, value = _walk(data, records_path)
        if found and isinstance(value, list):
            path, records = records_path, value
        elif found and isinstance(value, dict) and value and all(
            isinstance(v, dict) for v in value.values()
        ):
            # A map keyed by id: the values are the records, the key rides along.
            path = records_path
            records = [dict(v, _key=k) for k, v in value.items()]
        else:
            note = f"records_path {records_path!r} did not name a list — auto-detected instead. "
    if records is None:
        path, records = _detect_record_list(data)

    next_url = _detect_next_url(data, next_path)
    if records is None:
        pretty = json.dumps(data, indent=1, ensure_ascii=False)
        return RecordSet(
            mode="document",
            items=[_document_item(url, None, pretty)],
            fields=["content"],
            next_url=next_url,
            note=note + "no record list detected — landed as one item",
        )
    items, field_names = _records_to_items(records, url, max_records)
    if not items:
        note += (
            f"{len(records)} record(s) at {path} but none carries a text "
            "field to embed"
        )
    else:
        note += f"{len(items)} record(s) at {path}"
    return RecordSet(
        mode="records",
        items=items,
        path=path,
        fields=field_names,
        total_seen=len(records),
        next_url=next_url,
        note=note,
    )


# ─────────────────────────────────────────────────────────────────────
# XML (Atom / RSS / generic)
# ─────────────────────────────────────────────────────────────────────

def _local(tag: Any) -> str:
    tag = str(tag or "")
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _element_record(el: ET.Element, depth: int = 0) -> Dict[str, Any]:
    """An element's children as a flat record. Repeated tags join with a
    newline; ``<link href>`` (Atom) yields the href; attributes of a leaf
    with no text land as ``tag.attr``."""
    record: Dict[str, Any] = {}

    def _put(name: str, value: Any) -> None:
        if value is None or value == "":
            return
        if name in record:
            record[name] = f"{record[name]}\n{value}"
        else:
            record[name] = value

    for child in el:
        name = _local(child.tag)
        text = (child.text or "").strip()
        children = list(child)
        if name == "link" and child.get("href"):
            rel = (child.get("rel") or "alternate").lower()
            _put("link" if rel == "alternate" else f"link.{rel}", child.get("href"))
            continue
        if children and depth < MAX_FLATTEN_DEPTH:
            nested = _element_record(child, depth + 1)
            for key, value in nested.items():
                _put(f"{name}.{key}", value)
            if text:
                _put(name, text)
            continue
        if text:
            _put(name, text)
        for attr, value in child.attrib.items():
            if attr and value and _local(attr) not in ("type", "xmlns"):
                _put(f"{name}.{_local(attr)}", value)
    return record


def _detect_xml_records(root: ET.Element, records_path: Optional[str]) -> Tuple[Optional[str], List[ET.Element]]:
    if records_path:
        wanted = _local(records_path)
        found = [el for el in root.iter() if _local(el.tag) == wanted]
        if found:
            return wanted, found
    for tag in ("entry", "item"):  # Atom, RSS
        found = [el for el in root.iter() if _local(el.tag) == tag]
        if found:
            return tag, found
    # Generic: the most repeated child tag whose elements have children,
    # looked for at the root and one level down.
    best: Tuple[int, str, List[ET.Element]] = (1, "", [])
    for parent in [root] + list(root):
        counts: Dict[str, List[ET.Element]] = {}
        for child in parent:
            if len(child):
                counts.setdefault(_local(child.tag), []).append(child)
        for tag, elements in counts.items():
            if len(elements) > best[0]:
                best = (len(elements), tag, elements)
    return (best[1], best[2]) if best[2] else (None, [])


def _xml_records(
    body: str, url: str, records_path: Optional[str], max_records: int
) -> RecordSet:
    text = body.lstrip("﻿")
    try:
        # The body is already decoded text (the fetcher applied the HTTP
        # charset); parsing the str keeps it that way. Fall back to UTF-8
        # bytes only if this Python's expat refuses a str that carries an
        # encoding declaration.
        try:
            root = ET.fromstring(text)
        except ValueError:
            root = ET.fromstring(text.encode("utf-8", "ignore"))
    except ET.ParseError as exc:
        plain = _strip_html(text).strip()
        if not plain:
            return RecordSet(mode="document", note=f"XML parse error: {exc}")
        return RecordSet(
            mode="document",
            items=[_document_item(url, None, plain)],
            fields=["content"],
            note=f"XML parse error ({exc}) — landed as one item",
        )
    tag, elements = _detect_xml_records(root, records_path)
    if not elements:
        plain = " ".join(t.strip() for t in root.itertext() if t and t.strip())
        if not plain:
            return RecordSet(mode="document", note="XML body carries no text")
        return RecordSet(
            mode="document",
            items=[_document_item(url, None, plain)],
            fields=["content"],
            note="no repeated record element detected — landed as one item",
        )
    records = [_element_record(el) for el in elements]
    items, field_names = _records_to_items(records, url, max_records)
    next_url = None
    for link in root.iter():
        if _local(link.tag) == "link" and (link.get("rel") or "").lower() == "next" and link.get("href"):
            next_url = link.get("href")
            break
    return RecordSet(
        mode="records",
        items=items,
        path=tag,
        fields=field_names,
        total_seen=len(elements),
        next_url=next_url,
        note=f"{len(items)} <{tag}> record(s)",
    )


# ─────────────────────────────────────────────────────────────────────
# CSV / TSV
# ─────────────────────────────────────────────────────────────────────

def _csv_records(body: str, url: str, max_records: int) -> RecordSet:
    sample = body[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(body), dialect=dialect)
    rows: List[Dict[str, Any]] = []
    try:
        for row in reader:
            cleaned = {
                (k or "").strip(): v for k, v in row.items() if k is not None and (k or "").strip()
            }
            if any((v or "").strip() for v in cleaned.values() if isinstance(v, str)):
                rows.append(cleaned)
            if len(rows) >= max_records + 1:
                break
    except csv.Error as exc:
        return RecordSet(mode="document", note=f"CSV parse error: {exc}")
    if not rows:
        return RecordSet(mode="document", note="CSV body carries no rows")
    items, field_names = _records_to_items(rows, url, max_records)
    return RecordSet(
        mode="records",
        items=items,
        path="rows",
        fields=field_names,
        total_seen=len(rows),
        note=f"{len(items)} CSV row(s)",
    )


# ─────────────────────────────────────────────────────────────────────
# Public entry points
# ─────────────────────────────────────────────────────────────────────

def _document_item(url: str, title: Optional[str], text: str) -> Dict[str, Any]:
    return {
        "native_id": url,
        "title": title,
        "fields": {"content": text[:MAX_FIELD_CHARS * 10]},
        "link": url,
        "source_url": url,
    }


def extract_records(
    kind: str,
    body: str,
    url: str,
    records_path: Optional[str] = None,
    next_path: Optional[str] = None,
    max_records: int = MAX_RECORDS_PER_RESPONSE,
) -> RecordSet:
    """Turn a JSON / XML / CSV body into items. ``kind`` is one of
    RECORD_KINDS (see ``classify_content_type``); any other kind is the
    caller's to handle (HTML/text extraction) and raises ValueError."""
    max_records = max(1, min(int(max_records or MAX_RECORDS_PER_RESPONSE), MAX_RECORDS_PER_RESPONSE))
    if kind == "json":
        return _json_records(body, url, records_path, next_path, max_records)
    if kind == "xml":
        return _xml_records(body, url, records_path, max_records)
    if kind == "csv":
        return _csv_records(body, url, max_records)
    raise ValueError(f"extract_records: unsupported kind {kind!r}")


def collection_preview(record_set: RecordSet, kind: str) -> str:
    """One line for the planning agent: what ``web_fetch`` would collect
    from this response, and the knob to turn if that is wrong."""
    label = {"json": "JSON", "xml": "XML/feed", "csv": "CSV"}.get(kind, kind)
    if record_set.mode == "records" and not record_set.items:
        return (
            f"Collection preview: web_fetch found {record_set.total_seen} "
            f"record(s) at {record_set.path} in this {label} response but none "
            "carries a text field to embed — the build would collect nothing "
            "from this URL. Find a response that includes the text (an "
            "abstract, description, body) or a different endpoint."
        )
    if record_set.mode == "records":
        fields = ", ".join(record_set.fields[:12])
        if len(record_set.fields) > 12:
            fields += ", …"
        where = f"records_path: {record_set.path}" if record_set.path else "top level"
        more = ""
        if record_set.total_seen > len(record_set.items):
            more = f" (of {record_set.total_seen}; per-response cap {MAX_RECORDS_PER_RESPONSE})"
        paging = (
            f" A next-page link was found ({record_set.next_url}); set params.max_pages to follow it."
            if record_set.next_url
            else ""
        )
        return (
            f"Collection preview: web_fetch would collect {len(record_set.items)} "
            f"record(s){more} from this {label} response ({where}; fields: {fields}). "
            "Name these fields in schema_hint (parts = the text to embed, metadata = "
            "filter columns, title/date/link/native_id = the matching keys); pass "
            "params.records_path if a different list is the one you want." + paging
        )
    return (
        f"Collection preview: web_fetch would land this {label} response as ONE item "
        f"({record_set.note}). If the records live under a key, pass "
        "params.records_path (dotted, e.g. data.results) so each record becomes an item."
    )
