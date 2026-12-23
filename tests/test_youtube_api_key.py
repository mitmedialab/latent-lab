"""The Mirror YouTube enrichment sends the Data API key as a request
parameter (never inside a URL string that could end up in a log) and logs
only an exception's class when the call fails — the message can quote the
request URL, key included.
"""

from __future__ import annotations

import logging
import os
import sys

import pytest

pytest.importorskip("pandas")

ROOT = os.path.join(os.path.dirname(__file__), "..")
PS_DIR = os.path.join(ROOT, "processing_server")
for p in (ROOT, PS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from algorithmic_mirror import youtube_pipeline as yp  # noqa: E402


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _row(**kw):
    base = {"title": "A video", "link": "https://www.youtube.com/watch?v=abc123&t=1", "date": "2024-01-01",
            "text": "", "image": "", "group": "youtube"}
    base.update(kw)
    return base


def test_key_goes_in_params_not_the_url(monkeypatch):
    seen = {}

    def fake_get(url, params=None, timeout=None, **kw):
        seen.update(url=url, params=params, timeout=timeout)
        return _Resp({"items": [{"snippet": {"description": "desc", "thumbnails": {"high": {"url": "https://i/hq.jpg"}}}}]})

    monkeypatch.setattr(yp.requests, "get", fake_get)
    out = yp._process_single_youtube_row(_row(), "SECRET-KEY", logging.getLogger("t"))
    assert seen["url"] == "https://www.googleapis.com/youtube/v3/videos"
    assert "SECRET-KEY" not in seen["url"]
    assert seen["params"] == {"part": "snippet", "id": "abc123", "key": "SECRET-KEY"}
    assert seen["timeout"] == 10
    assert out["text"] == "desc" and out["image"] == "https://i/hq.jpg"


def test_failures_log_the_exception_class_only(monkeypatch, caplog):
    def fake_get(url, params=None, timeout=None, **kw):
        raise RuntimeError("GET https://www.googleapis.com/youtube/v3/videos?key=SECRET-KEY failed")

    monkeypatch.setattr(yp.requests, "get", fake_get)
    with caplog.at_level(logging.ERROR, logger="t"):
        out = yp._process_single_youtube_row(_row(), "SECRET-KEY", logging.getLogger("t"))
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "RuntimeError" in messages and "SECRET-KEY" not in messages
    # The fallbacks still apply.
    assert out["image"] == "https://i.ytimg.com/vi/abc123/hqdefault.jpg" and out["text"] == "A video"
