"""Minimal YAML-frontmatter scanning for article dating (ADR-064).

Deliberately dependency-light (stdlib only) so unit tests can import it
without the heavyweight optional dependencies that
``processing_server.utils.data`` pulls in (pypdfium2, google-cloud-storage,
minio, docling, …). Mirrors the design note at the top of
``processing_server/utils/file_io.py``.

We only need to pull a *scalar* value (a date string) out of the leading
``---`` … ``---`` block, so this does NOT attempt to be a full YAML
parser. It scans the top-level ``key: value`` lines of the frontmatter
block and returns raw string values. Nested mappings / sequences are
ignored — a date is always a top-level scalar in the newsletter corpus
this was built for, and a partial parser can't silently mis-read a
complex document body the way ``yaml.safe_load`` on untrusted input
might.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional


# Candidate keys tried, in order, when the caller passes ``"auto"`` (or
# leaves the setting unset — auto is the default, see ``resolve_date_keys``).
# Ordered so a specific dedicated field wins over a generic one.
AUTO_DATE_KEYS: List[str] = [
    "date", "issue_date", "published", "publish_date",
    "publication_date", "article_date", "pubdate", "created",
    "created_at", "timestamp",
]

# Case-insensitive values that explicitly turn frontmatter dating OFF and
# force the legacy file-mtime fallback.
DISABLE_TOKENS: frozenset = frozenset({
    "off", "none", "false", "no", "mtime", "disabled",
})

# Normalized shape written back onto items — plain ISO, no timezone, so it
# round-trips through the folder pipeline's ``datetime.fromisoformat`` date
# parser (see ``dataset_processor``).
_ISO_FORMAT = "%Y-%m-%dT%H:%M:%S"


# A frontmatter block opens with `---` on the very first line and closes
# with `---` or `...` on its own line. We tolerate a leading UTF-8 BOM and
# both LF / CRLF endings but otherwise require the strict opening so we
# don't misread a `---` horizontal rule partway down a Markdown body.
_FENCE = re.compile(r"^(?:---|\.\.\.)\s*$")
_KEY_VALUE = re.compile(r"^(?P<key>[A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:\s?(?P<value>.*?)\s*$")


def extract_frontmatter_block(text: str) -> Optional[str]:
    """Return the raw text between the opening and closing fences.

    ``None`` if ``text`` doesn't begin with a ``---`` fence or the block
    is never closed.
    """
    if not text:
        return None
    # Strip a leading BOM if present; the opening fence must otherwise be
    # the very first line.
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    body: List[str] = []
    for line in lines[1:]:
        if _FENCE.match(line):
            return "\n".join(body)
        body.append(line)
    # Unclosed block — treat as no frontmatter rather than swallowing the
    # whole document.
    return None


def frontmatter_scalars(text: str) -> Dict[str, str]:
    """Parse top-level ``key: value`` scalar pairs from the frontmatter.

    Returns an empty dict when there is no frontmatter block. Indented
    (nested) lines and list items are skipped. Surrounding single/double
    quotes are stripped from values. Later duplicate keys win, matching
    YAML semantics.
    """
    block = extract_frontmatter_block(text)
    if block is None:
        return {}
    out: Dict[str, str] = {}
    for line in block.splitlines():
        # Skip blank lines, comments, indented (nested) content and list
        # items — we only read top-level scalars.
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[:1] in (" ", "\t", "-"):
            continue
        m = _KEY_VALUE.match(line)
        if not m:
            continue
        value = m.group("value").strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        out[m.group("key")] = value
    return out


def extract_frontmatter_value(text: str, keys: List[str]) -> Optional[str]:
    """Return the first non-empty frontmatter value among ``keys`` (in order).

    Key matching is case-insensitive. ``None`` when no key is present or
    all matching values are empty.
    """
    if not keys:
        return None
    scalars = frontmatter_scalars(text)
    if not scalars:
        return None
    lowered = {k.lower(): v for k, v in scalars.items()}
    for key in keys:
        value = lowered.get(key.lower())
        if value:
            return value
    return None


def resolve_date_keys(key_spec: Optional[str]) -> List[str]:
    """Turn a ``date_frontmatter_key`` setting into an ordered key list.

    Frontmatter dating is ON by default (ADR-064): an unset / blank value
    means ``auto``. To force the legacy file-mtime behaviour, set an
    explicit disable token (``off`` / ``none`` / ``mtime`` — see
    :data:`DISABLE_TOKENS`).

    - ``None`` / ``""`` / whitespace / non-str → :data:`AUTO_DATE_KEYS`
    - ``"auto"``                               → :data:`AUTO_DATE_KEYS`
    - ``"off"`` / ``"none"`` / ``"mtime"`` …   → ``[]`` (disabled)
    - ``"a, b"``                               → ``["a", "b"]``
    - ``"issue_date"``                         → ``["issue_date"]``
    """
    if not isinstance(key_spec, str) or not key_spec.strip():
        return list(AUTO_DATE_KEYS)
    spec = key_spec.strip()
    low = spec.lower()
    if low in DISABLE_TOKENS:
        return []
    if low == "auto":
        return list(AUTO_DATE_KEYS)
    return [k for k in re.split(r"[,\s]+", spec) if k]


def frontmatter_date_string(text: str, keys: List[str]) -> Optional[str]:
    """Extract + normalize a frontmatter date to ``YYYY-MM-DDTHH:MM:SS``.

    Returns ``None`` when no candidate key is present or the value can't be
    parsed as a date. ``dateutil`` is imported lazily so this module stays
    stdlib-only at import time.
    """
    raw = extract_frontmatter_value(text, keys)
    if not raw:
        return None
    from dateutil.parser import parse as _parse_date

    try:
        parsed = _parse_date(raw)
    except (ValueError, TypeError, OverflowError):
        return None
    return parsed.strftime(_ISO_FORMAT)
