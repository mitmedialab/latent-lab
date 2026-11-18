"""Whether the OCR parser service is known to be DOWN in this deployment.

``OCR_PARSING=true`` is configuration: it says a parser service is meant to
run, not that it does. Where a launcher supervises the parser itself (the
desktop app: ``electron-app/native/parser-readiness.js``) it records the
outcome in a small JSON file and names it in ``OCR_PARSER_STATUS_FILE``::

    {"state": "starting" | "ready" | "failed" | "unavailable", "detail": "..."}

``failed`` (the service died or never became healthy) and ``unavailable``
(nothing was started) mean the parser will not answer in this session, so
callers treat it as off: files only it can read are skipped with a reason
instead of failing one by one, and the paired vision lane is not offered.
``starting`` is NOT down — a first run can spend many minutes installing,
and work that reaches the parser meanwhile fails softly per item and is
retried by ``/reprocess``.

Without the env var (every Docker stack) this module answers None and
nothing changes. It never raises.
"""

from __future__ import annotations

import json
import os
import time
from typing import Optional, Tuple

STATUS_FILE_ENV = "OCR_PARSER_STATUS_FILE"
DOWN_STATES = ("failed", "unavailable")
_TTL_SECONDS = 2.0

# (path, read_at, reason)
_cache: Tuple[Optional[str], float, Optional[str]] = (None, 0.0, None)


def _read_reason(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None  # no file / half-written: no evidence the parser is down
    if not isinstance(data, dict):
        return None
    state = str(data.get("state") or "").strip().lower()
    if state not in DOWN_STATES:
        return None
    detail = str(data.get("detail") or "").strip()
    first_line = detail.splitlines()[0] if detail else ""
    return first_line or f"the OCR parser service is {state}"


def parser_down_reason() -> Optional[str]:
    """A one-line reason when the launcher reported the parser down, else
    None (up, starting, or nobody is supervising it)."""
    global _cache
    path = (os.environ.get(STATUS_FILE_ENV) or "").strip()
    if not path:
        return None
    now = time.monotonic()
    cached_path, read_at, reason = _cache
    if cached_path == path and now - read_at < _TTL_SECONDS:
        return reason
    reason = _read_reason(path)
    _cache = (path, now, reason)
    return reason


def reset_cache() -> None:
    """Tests only."""
    global _cache
    _cache = (None, 0.0, None)
