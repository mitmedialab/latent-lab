"""A link that arrives in user data becomes an item link only when it is an
http(s) URL.

- ``shared/ingest/csv_door.py``: the mapped link column of a CSV / sheet
  row — a ``file://`` or ``javascript:`` cell is dropped, the row is kept
  (its identity may still be derived from the cell);
- ``shared.live_sources.public_http_link``: the rule the push adapter
  applies to a partner's ``url`` (``processing_server/live_sources/
  push_adapter.py``, materialisation and ``link_for``).
"""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.join(os.path.dirname(__file__), "..")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _evict_stubbed_shared():
    """Other suites in the same process may leave a stub ``shared`` module
    (not a package) in ``sys.modules``; drop it so the real one imports."""
    stub = sys.modules.get("shared")
    if stub is not None and not hasattr(stub, "__path__"):
        for name in list(sys.modules):
            if name == "shared" or name.startswith("shared."):
                del sys.modules[name]


def test_public_http_link_rule():
    _evict_stubbed_shared()
    from shared.live_sources import public_http_link

    assert public_http_link("https://example.org/a") == "https://example.org/a"
    assert public_http_link("  HTTP://example.org/b  ") == "HTTP://example.org/b"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://x/y", "storage://data/x", "/local/path", "", None, 12):
        assert public_http_link(bad) is None


def test_csv_rows_keep_only_http_links():
    _evict_stubbed_shared()
    csv_door = pytest.importorskip("shared.ingest.csv_door")
    rows = [
        {"title": "ok", "body": "text one", "url": "https://example.org/1"},
        {"title": "local", "body": "text two", "url": "file:///etc/passwd"},
        {"title": "script", "body": "text three", "url": "javascript:alert(1)"},
        {"title": "blank", "body": "text four", "url": ""},
    ]
    field_map = {"title": "title", "text": "body", "link": "url"}
    deliveries = csv_door.build_deliveries(rows, field_map)
    assert [d.title for d in deliveries] == ["ok", "local", "script", "blank"]  # every row kept
    assert [d.link for d in deliveries] == ["https://example.org/1", None, None, None]
    # Identity still comes from the link column where one was given.
    assert deliveries[0].native_id == "link:https://example.org/1"
    assert deliveries[1].native_id == "link:file:///etc/passwd"
