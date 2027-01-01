"""Links to a dataset's stored content files (ADR-083).

A folder upload (``POST /upload/folder``) stores each file under
``data/<slug>/content/<filename>`` in the deployment's bucket, and the
legacy ingest gives every object made from that file a ``link`` the browser
can open. That link used to be a plain URL INTO the bucket —
``http://<STORAGE_HOST>/<bucket>/data/<slug>/content/<file>`` on a
self-hosted store, ``https://storage.googleapis.com/<bucket>/…`` on GCS —
which only worked because every object in the bucket was readable
anonymously (ADR-076). The bucket is private now, and the link is a path on
the app server, ``/dataset/<slug>/files/<filename>``, which
``GET /dataset/{slug}/files/{filename}`` serves under the dataset's own
access rules (public datasets to anyone, private ones to their owner, an
admin, or a holder of the signed capability the atlas route hands out).

This module is the one place that knows both shapes. The processing server
writes the API path at ingest (``content_link``), the app server's routes
resolve either shape to a storage key (``parse_content_link``) and rewrite a
legacy link on its way to the browser (``normalize_object_link``), and
``scripts/transfer_dataset.py`` re-slugs copied links with the same helpers.
The Alembic data migration that rewrites stored legacy links cannot import
this package (the migration image ships without ``shared/storage``), so it
carries an equivalent SQL pattern; ``tests/test_content_links.py`` pins the
two to each other.

The content folder is flat (``/upload/folder`` stores each file's basename),
so a filename with a path separator, ``..`` or a control character never
names a stored file: the parser answers None for those.
"""

from __future__ import annotations

import re
from typing import Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

__all__ = [
    "CONTENT_ROUTE_SEGMENT",
    "content_link",
    "content_prefix",
    "content_storage_key",
    "is_legacy_store_link",
    "normalize_object_link",
    "parse_content_link",
]

# The path segment of the app-server route: /dataset/<slug>/files/<filename>.
# "content" and "file" are taken by the by-object-id routes
# GET /dataset/{dataset_id}/content/{object_id} (the document overlay) and
# GET /dataset/{dataset_id}/file/{object_id} (a live folder's download).
CONTENT_ROUTE_SEGMENT = "files"

# The API path, relative (as stored) or under any origin and an optional
# ``/api`` proxy prefix (as the client prefixes it with BASE_URL).
_API_PATH_RE = re.compile(r"^(?:/api)?/dataset/(?P<slug>[^/]+)/files/(?P<name>[^/]+)$")

# A legacy link straight into the bucket: any host and port, the bucket as
# the first segment, then the content prefix. The same shape, as SQL, is in
# migration c8d9e0f1a2b3 (tests/test_content_links.py keeps them in step).
_LEGACY_PATH_RE = re.compile(r"^/[^/]+/data/(?P<slug>[^/]+)/content/(?P<name>[^/]+)$")

_BAD_NAME_CHARS = frozenset("\x00\r\n")


def content_prefix(slug: str) -> str:
    """The storage prefix a dataset's uploaded files live under."""
    return f"data/{slug}/content/"


def content_storage_key(slug: str, filename: str) -> str:
    """The storage key of one uploaded file."""
    return f"{content_prefix(slug)}{filename}"


def content_link(slug: str, filename: str) -> str:
    """The browser-facing link for a stored content file: the app-server
    path, percent-encoded so a filename with spaces or non-ASCII characters
    survives every URL parser between the database and the browser."""
    return f"/dataset/{slug}/{CONTENT_ROUTE_SEGMENT}/{quote(filename, safe='')}"


def _clean_name(raw: str) -> Optional[str]:
    name = unquote(raw)
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return None
    if any(ch in _BAD_NAME_CHARS for ch in name):
        return None
    return name


def parse_content_link(link: object) -> Optional[Tuple[str, str]]:
    """``(slug, filename)`` when ``link`` names a stored content file in
    either shape — the API path (relative or absolute) or a legacy URL into
    the bucket — else None. The filename comes back decoded, ready for
    ``content_storage_key``."""
    if not isinstance(link, str):
        return None
    text = link.strip()
    if not text:
        return None
    if text.startswith("/"):
        path, absolute = text, False
    else:
        parts = urlsplit(text)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return None
        path, absolute = parts.path or "", True
    match = _API_PATH_RE.match(path)
    if match is None and absolute:
        # Only a full URL can be a legacy link: a bare "/<bucket>/data/…"
        # path is nothing this deployment ever stored.
        match = _LEGACY_PATH_RE.match(path)
    if match is None:
        return None
    name = _clean_name(match.group("name"))
    slug = match.group("slug")
    if name is None or not slug or slug in (".", ".."):
        return None
    return slug, name


def is_legacy_store_link(link: object) -> bool:
    """Whether ``link`` is a legacy URL straight into the bucket."""
    if not isinstance(link, str):
        return False
    parts = urlsplit(link.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    return _LEGACY_PATH_RE.match(parts.path or "") is not None and parse_content_link(link) is not None


def normalize_object_link(link: object):
    """The link as a browser should see it: a legacy URL into the bucket
    becomes the API path; everything else (external URLs, ``file://``
    paths, the API path itself, None) is returned unchanged."""
    if is_legacy_store_link(link):
        parsed = parse_content_link(link)
        if parsed is not None:
            slug, name = parsed
            return content_link(slug, name)
    return link
