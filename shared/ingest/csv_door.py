"""CSV/Sheet front door for the v2 engine (spec §2.3).

Turns the upload payload the app server already receives (rows +
canonical field_map from the existing column-inference flow) into
multi-part ItemDeliveries:

- the row is the item; structured columns land in item.metadata;
- each unstructured column becomes its own content part (→ field-tagged
  chunks → per-field embeddings per row);
- the mapped image column becomes an image-modality media part.

Row identity (native_id), in priority order:
  1. an explicit key column (source config / request),
  2. the mapped link column when present and non-empty (the legacy
     system's identity, kept for continuity),
  3. the content hash of the full canonical row — honest fallback: an
     edited row without a stable key is a retract+create, never a
     silent mismatch.

Part order is deterministic (title, text, other long columns
alphabetically, image) because the item content hash canonicalizes over
parts in order.
"""

import json
import logging
from typing import Dict, List, Optional

from .engine import ContentPart, ItemDelivery
from .hashing import content_hash_text

logger = logging.getLogger(__name__)

# Columns whose mapped role is structural, never content.
_STRUCTURAL_ROLES = {"date", "link", "group"}
# Average length above which an unmapped column is treated as
# unstructured content rather than metadata.
_LONG_TEXT_THRESHOLD = 140


def _http_link(value) -> Optional[str]:
    """The row's link when it is an ``http://`` / ``https://`` URL, else
    None. A CSV cell can hold any string; a ``file://`` or other scheme
    must never become an ``Item.link`` the viewer opens or a worker is
    asked to read (file sources build their own ``file://`` links from
    paths they walked). The row itself is kept."""
    text = str(value or "").strip()
    if text.lower().startswith(("http://", "https://")):
        return text
    return None


def _avg_len(rows: List[dict], col: str, sample: int = 50) -> float:
    vals = [str(r.get(col, "") or "") for r in rows[:sample]]
    return (sum(len(v) for v in vals) / len(vals)) if vals else 0.0


def resolve_content_columns(
    rows: List[dict],
    field_map: Dict[str, str],
    content_columns: Optional[List[str]] = None,
) -> List[str]:
    """Which source columns become content parts (text), in part order.
    The mapped image column is handled separately as a media part."""
    if content_columns:
        return list(content_columns)

    ordered: List[str] = []
    title_col = field_map.get("title")
    text_col = field_map.get("text")
    if title_col:
        ordered.append(title_col)
    if text_col and text_col not in ordered:
        ordered.append(text_col)

    structural = {
        field_map.get(role) for role in _STRUCTURAL_ROLES if field_map.get(role)
    }
    structural.add(field_map.get("image"))
    all_columns = list(rows[0].keys()) if rows else []
    extras = sorted(
        c
        for c in all_columns
        if c not in ordered
        and c not in structural
        and _avg_len(rows, c) >= _LONG_TEXT_THRESHOLD
    )
    return ordered + extras


def _parse_date(value):
    if not value:
        return None
    try:
        from dateutil import parser as date_parser

        return date_parser.parse(str(value))
    except Exception:
        return None


def build_deliveries(
    rows: List[dict],
    field_map: Dict[str, str],
    content_columns: Optional[List[str]] = None,
    key_column: Optional[str] = None,
) -> List[ItemDelivery]:
    if not rows:
        return []

    content_cols = resolve_content_columns(rows, field_map, content_columns)
    image_col = field_map.get("image")
    link_col = field_map.get("link")
    title_col = field_map.get("title")
    date_col = field_map.get("date")
    part_cols = set(content_cols) | ({image_col} if image_col else set())

    deliveries: List[ItemDelivery] = []
    seen_ids: set = set()
    for idx, row in enumerate(rows):
        parts: List[ContentPart] = []
        for col in content_cols:
            value = str(row.get(col, "") or "").strip()
            if value:
                parts.append(ContentPart(field=col, text=value))
        if image_col:
            image_ref = str(row.get(image_col, "") or "").strip()
            if image_ref:
                parts.append(
                    ContentPart(field=image_col, media_ref=image_ref, modality="image")
                )
        if not parts:
            logger.warning(f"csv row {idx}: no content in any content column; skipped")
            continue

        metadata = {
            k: v for k, v in row.items() if k not in part_cols and v not in (None, "")
        }

        native_id = None
        if key_column:
            key_val = str(row.get(key_column, "") or "").strip()
            native_id = f"key:{key_val}" if key_val else None
        if native_id is None and link_col:
            link_val = str(row.get(link_col, "") or "").strip()
            native_id = f"link:{link_val}" if link_val else None
        if native_id is None:
            canonical = json.dumps(row, sort_keys=True, default=str)
            native_id = f"row:{content_hash_text(canonical)}"
        if native_id in seen_ids:
            # Duplicate keys within one upload collapse to the first row —
            # loudly, so a bad key column choice is visible.
            logger.warning(
                f"csv row {idx}: duplicate native_id {native_id!r}; skipped"
            )
            continue
        seen_ids.add(native_id)

        deliveries.append(
            ItemDelivery(
                native_id=native_id,
                parts=parts,
                title=str(row.get(title_col, "") or "").strip() or None
                if title_col
                else None,
                link=_http_link(row.get(link_col)) if link_col else None,
                event_date=_parse_date(row.get(date_col)) if date_col else None,
                metadata=metadata or None,
            )
        )
    return deliveries
