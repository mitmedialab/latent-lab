"""Parser-service backend of the v2 ``parse`` step (ADR-081, phase 2).

A file the in-process extractors cannot read — a scanned PDF (no text
layer), a legacy ``.doc`` / ``.ppt`` / ``.xls`` — is delivered by the v2
live sync as a ``raw_ref`` (``file://<path>``) and read HERE, one file per
``parse`` job, through the same OCR parser service the legacy pipeline's
step 2 uses (``utils.data.parse_files_batch``: auth headers, streaming,
its own connection retries). Per item, so a slow parse is parallel with
the worker pool, visible on the progress ladder, and never holds the
``source_sync`` job.

``parse_raw_file`` never raises: every problem is a reason for the step's
soft failure. The path is checked against the roots a live source may
live under before anything is opened.
"""

from __future__ import annotations

import os
from typing import Optional, Tuple

PARSER_ID = "parser-service"


def parser_enabled() -> bool:
    """Whether this deployment runs the OCR parser service: configured
    (``OCR_PARSING``) and not reported down by the launcher that supervises
    it (``shared.parser_status``; the desktop app)."""
    if os.environ.get("OCR_PARSING", "false").strip().lower() != "true":
        return False
    from shared.parser_status import parser_down_reason

    return parser_down_reason() is None


def local_path_for(raw_ref: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """``(path, None)`` or ``(None, reason)`` — see
    ``shared.live_sources.local_source_file``."""
    from shared.live_sources import local_source_file

    return local_source_file(raw_ref)


def _parse_with_service(path: str, mime: Optional[str], name: str) -> dict:
    """One file through the parser service. Seam: tests monkeypatch."""
    from utils.data import parse_files_batch

    results = parse_files_batch([(name, path, mime or "application/octet-stream")])
    if name in results:
        return results[name] or {}
    # The service may echo a normalised filename; one file in, one out.
    return next(iter(results.values()), {}) or {}


def parse_raw_file(
    raw_ref: Optional[str], mime: Optional[str], name: str
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """``(text, parser_id, reason)``; ``text`` is None on any miss."""
    if not parser_enabled():
        from shared.parser_status import parser_down_reason

        down = parser_down_reason()
        if down:
            return None, None, f"the parser service is not running ({down})"
        return None, None, "the parser service is disabled (OCR_PARSING is not true)"
    path, reason = local_path_for(raw_ref)
    if path is None:
        return None, None, reason
    try:
        result = _parse_with_service(path, mime, name)
    except Exception as exc:  # noqa: BLE001 — transport, auth, bad response
        return None, None, f"parser service call failed ({type(exc).__name__}: {exc})"
    text = (result.get("text") or "").strip()
    if result.get("error") and not text:
        return None, None, f"parser service: {result['error']}"
    if not text:
        return None, None, "the parser service returned no text"
    return text, PARSER_ID, None
