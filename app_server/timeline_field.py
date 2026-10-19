"""Timeline field classification (ADR-075).

The map's timeline slider is driven by the server-parsed ``Object.date``
column by default. A dataset owner can instead map the slider to any
metadata column (``dataset.settings.timeline_field``); non-owners can do
the same for their session only. This module decides whether a column is
*eligible* for that and, if so, in which units the slider runs.

The heuristic here MUST stay identical to the TypeScript twin on the
client (``client/src/utils/timeline.ts``); both are pinned by the
shared fixture ``tests/fixtures/timeline_field_cases.json``:

* Numeric field: every finite value an integer in ``[1000, 3000)`` →
  kind ``year`` (mode ``date``; slider value = epoch ms of Jan 1 UTC of
  that year). Otherwise kind ``number`` (mode ``numeric``; slider value
  = the number itself).
* Categorical (string) field: every non-empty value is parsed as a date
  (``dateutil`` here, ``Date.parse`` on the client; naive results are
  UTC). At least 80% must parse → kind ``date`` (mode ``date``; values
  that fail to parse are omitted, so those points fall back to the
  timeline's max exactly like undated points do today). Below 80% the
  field is not eligible ("values are not dates").
* A field is eligible only if it yields at least 2 mapped values and
  ``max > min`` (otherwise "only one value").

Pure module: only ``math``/``datetime``/``dateutil`` at import time.
``resolve_timeline_capabilities`` imports SQLAlchemy lazily.
"""

from __future__ import annotations

import calendar
import logging
import math
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from dateutil import parser as _date_parser

log = logging.getLogger(__name__)

# Integers in this half-open range are read as calendar years.
YEAR_MIN = 1000
YEAR_MAX_EXCLUSIVE = 3000
# Share of non-empty string values that must parse as dates.
DATE_PARSE_MIN_RATIO = 0.8
# Columns of the dynamic ``metadata-table-{id}`` that are never metadata
# fields (the metadata endpoint skips them too).
RESERVED_COLUMNS = frozenset({"object_id", "dataset_id", "sisters"})
_NULL_TOKENS = frozenset({"nan", "none", "null"})


def _epoch_ms(dt: datetime) -> int:
    """Whole epoch milliseconds for ``dt`` (naive = UTC), truncating
    sub-millisecond precision exactly like JavaScript's ``Date.parse``.
    Integer arithmetic so both sides agree bit-for-bit."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return calendar.timegm(dt.timetuple()) * 1000 + dt.microsecond // 1000


def year_to_epoch_ms(year: int) -> int:
    """Epoch ms of Jan 1 00:00 UTC of ``year`` — the value of
    ``datetime(year, 1, 1, tzinfo=timezone.utc).timestamp() * 1000`` and
    of the client's ``Date.UTC(year, 0, 1)``."""
    return calendar.timegm((year, 1, 1, 0, 0, 0, 0, 0, 0)) * 1000


def parse_date_value(value: Any) -> Optional[int]:
    """Parse one string value the way the client does with ``Date.parse``
    and return epoch ms, or None when it is not a date."""
    s = str(value).strip() if value is not None else ""
    if not s:
        return None
    try:
        dt = _date_parser.parse(s)
    except (ValueError, OverflowError, TypeError):
        # dateutil raises ParserError (a ValueError) on non-dates and
        # OverflowError on absurd magnitudes.
        return None
    try:
        return _epoch_ms(dt)
    except (ValueError, OverflowError):
        return None


def classify_field_values(
    values: Iterable[Any], is_numeric: bool
) -> Optional[Dict[str, Any]]:
    """Classify an already-split metadata field (the ``values`` the
    metadata endpoint serves, plus its ``is_numeric`` flag).

    Returns ``{"kind", "mode", "min", "max", "count", "total",
    "all_integers"}`` — ``min``/``max`` are slider values (epoch ms for the
    ``date``/``year`` kinds, the raw number otherwise) — or None when the
    field is not eligible for the timeline.
    """
    mapped: List[float] = []
    total = 0

    if is_numeric:
        nums: List[float] = []
        for v in values:
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(f):
                continue
            nums.append(f)
        total = len(nums)
        if not nums:
            return None
        if all(f.is_integer() and YEAR_MIN <= f < YEAR_MAX_EXCLUSIVE for f in nums):
            kind, mode = "year", "date"
            mapped = [float(year_to_epoch_ms(int(f))) for f in nums]
        else:
            kind, mode = "number", "numeric"
            mapped = nums
    else:
        for v in values:
            if v is None:
                continue
            s = str(v).strip()
            if not s:
                continue  # empties are not counted in the total
            total += 1
            ms = parse_date_value(s)
            if ms is not None:
                mapped.append(float(ms))
        if total == 0:
            return None
        # ``parsed / total >= 0.8`` (not ``parsed >= 0.8 * total``): the
        # division is correctly rounded in both Python and JS, so an
        # exact 80% share compares equal to the literal on both sides.
        if len(mapped) / total < DATE_PARSE_MIN_RATIO:
            return None  # values are not dates
        kind, mode = "date", "date"

    if len(mapped) < 2:
        return None  # only one value
    lo, hi = min(mapped), max(mapped)
    if not hi > lo:
        return None  # only one value
    return {
        "kind": kind,
        "mode": mode,
        "min": lo,
        "max": hi,
        "count": len(mapped),
        "total": total,
        "all_integers": all(f.is_integer() for f in mapped),
    }


def classify_raw_column(raw_values: Iterable[Any]) -> Optional[Dict[str, Any]]:
    """Classify raw DB column values, splitting them exactly like
    ``get_metadata_fields_for_dataset`` (app_server/main.py) does: a value
    that ``float()`` accepts and is finite is numeric; ANY numeric value
    makes the column numeric and only numeric values are kept (non-finite
    numerics are dropped); otherwise values are trimmed strings, skipping
    '', 'nan', 'none', 'null' case-insensitively."""
    nums: List[float] = []
    cats: List[str] = []
    for val in raw_values:
        if val is None:
            continue
        try:
            f = float(val)
        except (ValueError, TypeError):
            s = str(val).strip()
            if s and s.lower() not in _NULL_TOKENS:
                cats.append(s)
            continue
        if math.isfinite(f):
            nums.append(f)
    if nums:
        return classify_field_values(nums, True)
    if cats:
        return classify_field_values(cats, False)
    return None


def resolve_timeline_capabilities(
    session: Any, dataset_id: int, field_name: Optional[str]
) -> Optional[Dict[str, Any]]:
    """Reflect ``metadata-table-{dataset_id}`` and classify ``field_name``.

    Returns ``classify_raw_column(...)`` plus ``"field": field_name``, or
    None when the table / column is missing, the column is not eligible,
    or anything goes wrong (logged, never raised)."""
    if not isinstance(field_name, str):
        return None
    name = field_name.strip()
    if not name or name in RESERVED_COLUMNS:
        return None
    try:
        from sqlalchemy import MetaData, Table, select
        from sqlalchemy.exc import NoSuchTableError

        try:
            table = Table(
                f"metadata-table-{int(dataset_id)}",
                MetaData(),
                autoload_with=session.bind,
            )
        except NoSuchTableError:
            # No metadata table: a v2-engine dataset keeps its columns in
            # item.metadata (ADR-078) — classify those; a legacy dataset
            # still processing has nothing to map.
            resolved = _resolve_v2(session, dataset_id, name)
            if resolved is None:
                log.debug(
                    "timeline_field: dataset %s has no metadata table; %r unresolved",
                    dataset_id, field_name,
                )
            return resolved
        if name not in table.columns:
            return None
        col = table.columns[name]
        rows = session.execute(select(col).where(col.isnot(None))).fetchall()
        result = classify_raw_column(row[0] for row in rows)
    except Exception as exc:  # noqa: BLE001 — never break the caller
        log.warning(
            "timeline_field: could not resolve %r on dataset %s: %s",
            field_name, dataset_id, exc,
        )
        return None
    if result is None:
        return None
    result["field"] = name
    return result


def _resolve_v2(session: Any, dataset_id: int, name: str) -> Optional[Dict[str, Any]]:
    """``classify_raw_column`` over ``item.metadata[name]`` of the dataset's
    active v2 items (None when there are none, or on any failure)."""
    try:
        from sqlalchemy import select

        from shared.database.v2.models import Item

        col = Item.item_metadata[name].astext
        rows = session.execute(
            select(col).where(
                Item.dataset_id == int(dataset_id),
                Item.lifecycle == "active",
                col.isnot(None),
            )
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 — never break the caller
        log.debug("timeline_field: v2 lookup for dataset %s failed: %s", dataset_id, exc)
        return None
    if not rows:
        return None
    result = classify_raw_column(row[0] for row in rows)
    if result is None:
        return None
    result["field"] = name
    return result

