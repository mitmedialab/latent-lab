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
    """Whether this deployment runs the OCR parser service."""
    return os.environ.get("OCR_PARSING", "false").strip().lower() == "true"


def local_path_for(raw_ref: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """``(path, None)`` for a ``file://`` ref that resolves inside a root a
    live source may occupy (the folder allowlist, the git / Drive working
    trees), else ``(None, reason)``. Defence in depth: refs are written by
    the sync from adapter-walked paths, never from request bodies."""
    if not raw_ref or not str(raw_ref).startswith("file://"):
        return None, "not a local file reference"
    path = os.path.realpath(str(raw_ref)[len("file://"):])
    from shared.live_sources import allowed_folder_roots, repos_root

    roots = [os.path.realpath(r) for r in list(allowed_folder_roots()) + [repos_root()] if r]
    for root in roots:
        try:
            if os.path.commonpath([root, path]) == root:
                break
        except ValueError:
            continue
    else:
        return None, "the file is outside every allowed source root"
    if not os.path.isfile(path):
        return None, "no such file"
    return path, None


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
