"""Summary / single-field views of the metadata-fields document.

``GET /dataset/{id}/metadata`` (and the slug twin) serve one entry per
metadata column with EVERY value: for a 100k-row dataset that is tens of
MB the browser must download and parse before the colour-by dropdown can
even list the field names. The map now loads lazily instead:

* ``?fields=summary`` — every field, ``values`` empty, plus what the UI
  needs to list, pick and pre-classify a field: ``count`` (usable values),
  ``min`` / ``max`` / ``all_integers`` for numeric fields, ``unique_values``
  for categorical ones (as before), and a ``sample`` of up to
  ``SAMPLE_SIZE`` values so the timeline picker can run its date heuristic
  before the column is fetched.
* ``?field=<name>`` — that one field with its full ``values``.

These helpers derive both views from a full Python document (the SQLite /
v2 / fallback paths); the PostgreSQL path computes the same shapes in SQL
(``get_metadata_fields_json`` in main.py). Pure module.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

SAMPLE_SIZE = 200
# A categorical field's ``unique_values`` list is capped at this many
# entries (sorted, so the cap is deterministic); ``unique_count`` carries
# the true number of distinct values and ``unique_values_truncated`` is
# set when the cap applied. Patent ids, titles, URLs — any text column of
# a 100k-row dataset — used to ship every distinct value (a 109k-row
# dataset's summary was 3.9 MB gzipped), and the Metadata Filters panel
# then rendered one checkbox per value: 1.7 million DOM nodes, an 18 s
# style + layout pass and Chrome's "Page Unresponsive" dialog.
MAX_UNIQUE_VALUES = 1000
# Columns of the dynamic metadata table that are never fields.
RESERVED_COLUMNS = ("object_id", "dataset_id", "sisters")


def cap_unique_values(field: Dict[str, Any]) -> Dict[str, Any]:
    """Apply ``MAX_UNIQUE_VALUES`` to one field entry in place (and return
    it): sets ``unique_count`` for every categorical field and truncates
    ``unique_values`` (sorted) when it is longer than the cap."""
    if not field.get("is_categorical"):
        return field
    uniques = field.get("unique_values")
    if uniques is None:
        return field
    uniques = sorted(str(u) for u in uniques)
    # A document that was already capped (the PostgreSQL path, a stored
    # summary) carries the true count; a raw list is its own count.
    prior = field.get("unique_count")
    count = prior if isinstance(prior, int) and prior >= len(uniques) else len(uniques)
    field["unique_count"] = count
    if len(uniques) > MAX_UNIQUE_VALUES:
        field["unique_values"] = uniques[:MAX_UNIQUE_VALUES]
    else:
        field["unique_values"] = uniques
    if count > MAX_UNIQUE_VALUES:
        field["unique_values_truncated"] = True
    return field


def summarize_field(field: Dict[str, Any]) -> Dict[str, Any]:
    """The summary view of one full field entry."""
    values = field.get("values") or []
    out = cap_unique_values({k: v for k, v in field.items() if k != "values"})
    out["values"] = []
    out["count"] = len(values)
    if field.get("is_numeric"):
        nums = [float(v["value"]) for v in values if v.get("value") is not None]
        nums = [n for n in nums if math.isfinite(n)]
        if nums:
            out["min"] = min(nums)
            out["max"] = max(nums)
            out["all_integers"] = all(n == math.floor(n) for n in nums)
        out["sample"] = nums[:SAMPLE_SIZE]
    elif field.get("is_categorical"):
        out["sample"] = [v["value"] for v in values[:SAMPLE_SIZE]]
    return out


def summarize_fields(fields: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [summarize_field(f) for f in fields]


def pick_field(fields: List[Dict[str, Any]], name: str) -> List[Dict[str, Any]]:
    """``[field]`` for the field called ``name`` (full values), else ``[]``
    — the same list shape as the full document, so clients can treat the
    three views uniformly."""
    return [cap_unique_values(dict(f)) for f in fields if f.get("name") == name]


def metadata_view_mode(fields_param: Optional[str], field_param: Optional[str]) -> str:
    """'field' | 'summary' | 'full' from the two query params (``field``
    wins when both are given)."""
    if field_param:
        return "field"
    if fields_param == "summary":
        return "summary"
    return "full"
