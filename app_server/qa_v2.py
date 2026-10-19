"""Data access for the chat agent's current-dataset tools on a v2-engine
dataset (ADR-078 follow-up, phase C).

`agentic_qa.py` was written against the legacy tables (`object`,
`metadata-table-{id}`, `cluster_label`); on a v2 dataset every one of its
current-dataset tools read nothing and the model answered from an empty
corpus. This module gives those tools the same facts from the v2 tables —
items, chunks, item embeddings, item metadata, the topic sets — in shapes
the existing formatting code consumes unchanged:

- a v2 ITEM is a DOCUMENT (one row per source record; chunks live under
  it), so document counts, grouping and "expand to chunks" are identities;
- every id that crosses into the model's context is a WIRE id
  (`item.id + 10^12`, `serving_v2.to_wire_id`), the same id the map, the
  citations and `/object/{id}` use;
- cluster labels come from `serving_v2.get_cluster_labels` (the dataset's
  cluster topic set) and are exposed as lightweight rows with the
  `ClusterLabel` attribute names the map-description, topic-reference and
  highlight helpers read.

Imported lazily by `agentic_qa` on v2 datasets only, so the lightweight
agent unit tests (which stub `shared.*`) never load it.
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

import serving_v2
from shared.database.v2.models import Item

# Same caps the legacy helpers apply.
METADATA_SAMPLE = 2000
MAX_FIELD_VALUES = 200
FULL_FIELD_VALUES_CAP = 5000


def _body_text(text: str, title: Optional[str]) -> str:
    """The item's text without a leading chunk that merely repeats its title
    (the CSV door's `fields` strategy makes the title column its own chunk,
    which would otherwise open every snippet and every read)."""
    text = text or ""
    if title:
        head = title.strip()
        if head and text.startswith(head):
            rest = text[len(head):]
            if rest.startswith("\n\n"):
                return rest[2:]
            if not rest:
                return text
    return text


class V2Docs:
    """One v2 dataset's document store, as the agent's tools see it."""

    def __init__(self, session: Session, dataset):
        self.session = session
        self.dataset = dataset
        self.dataset_id = dataset.id
        self._fields_cache: Optional[List[dict]] = None
        self._labels_cache: Optional[List[Any]] = None

    # ── documents ─────────────────────────────────────────────────────

    def _active(self):
        return self.session.query(Item).filter(
            Item.dataset_id == self.dataset_id, Item.lifecycle == "active"
        )

    def document_count(self) -> int:
        return int(self._active().with_entities(func.count(Item.id)).scalar() or 0)

    def list_documents(self, limit: int, offset: int) -> Tuple[int, List[Tuple[int, str]]]:
        """(total, [(wire_id, title)]) in title order — the legacy list
        groups chunks by title; items are already one per document."""
        total = self.document_count()
        rows = (
            self._active()
            .with_entities(Item.id, Item.title)
            .order_by(Item.title, Item.id)
            .offset(offset)
            .limit(limit)
            .all()
        )
        return total, [(serving_v2.to_wire_id(i), t or "") for i, t in rows]

    def semantic_retrieval(self, query: str, k: int) -> List[Tuple[int, str, float, str]]:
        """[(wire_id, title, similarity, snippet)] best first, via the
        dataset's frozen space (pgvector ANN). Empty when the space is not
        frozen yet."""
        try:
            rows = serving_v2.search_items(self.session, self.dataset_id, query, k=k)
        except serving_v2.V2SearchNotReady:
            return []
        texts = dict(serving_v2.get_item_texts(self.session, [r["wire_id"] for r in rows]))
        return [
            (
                r["wire_id"],
                r["title"] or "",
                float(r["score"]),
                _body_text(texts.get(r["wire_id"], ""), r["title"]),
            )
            for r in rows
        ]

    def read_document(self, wire_id: Optional[int], title: Optional[str]):
        """(wire_id, title, text) for an id or an exact title; None when
        nothing matches. ``text`` is the current chunk set reassembled."""
        item = None
        if wire_id is not None:
            if serving_v2.is_v2_wire_id(int(wire_id)):
                item = self._active().filter(Item.id == serving_v2.from_wire_id(int(wire_id))).first()
        elif title:
            item = self._active().filter(Item.title == title).order_by(Item.id).first()
        if item is None:
            return None
        wid = serving_v2.to_wire_id(item.id)
        texts = serving_v2.get_item_texts(self.session, [wid])
        text = _body_text(texts[0][1] if texts else "", item.title)
        return wid, item.title or "", text

    def keyword_matches(self, query: str, limit: int) -> List[Tuple[int, str]]:
        """[(wire_id, title)] of items whose title or text contains the query."""
        ids = serving_v2.get_keyword_match_ids(self.session, self.dataset, query, limit=limit)
        if not ids:
            return []
        titles = dict(
            self.session.query(Item.id, Item.title)
            .filter(Item.id.in_([serving_v2.from_wire_id(w) for w in ids]))
            .all()
        )
        return [(w, titles.get(serving_v2.from_wire_id(w)) or "") for w in ids]

    def titles(self, wire_ids: List[int]) -> Dict[int, str]:
        item_ids = [serving_v2.from_wire_id(w) for w in wire_ids if serving_v2.is_v2_wire_id(w)]
        if not item_ids:
            return {}
        return {
            serving_v2.to_wire_id(i): (t or "")
            for i, t in self.session.query(Item.id, Item.title).filter(Item.id.in_(item_ids)).all()
        }

    def titles_and_links(self, wire_ids: List[int]) -> Tuple[Dict[int, str], Dict[int, Optional[str]]]:
        item_ids = [serving_v2.from_wire_id(w) for w in wire_ids if serving_v2.is_v2_wire_id(w)]
        if not item_ids:
            return {}, {}
        rows = self.session.query(Item.id, Item.title, Item.link).filter(Item.id.in_(item_ids)).all()
        return (
            {serving_v2.to_wire_id(i): (t or "") for i, t, _ in rows},
            {serving_v2.to_wire_id(i): l for i, _, l in rows},
        )

    def exists(self, wire_id: int) -> Optional[str]:
        """The item's title when the wire id names an active item of this
        dataset, else None."""
        if not serving_v2.is_v2_wire_id(int(wire_id)):
            return None
        row = (
            self._active()
            .with_entities(Item.title)
            .filter(Item.id == serving_v2.from_wire_id(int(wire_id)))
            .first()
        )
        return (row[0] or "") if row else None

    def dated_documents(self, reverse: bool, limit: int) -> List[Tuple[int, str, Any]]:
        """[(wire_id, title, event_date)] newest (reverse) or oldest first."""
        q = self._active().filter(Item.event_date.isnot(None)).with_entities(
            Item.id, Item.title, Item.event_date
        )
        q = q.order_by(Item.event_date.desc() if reverse else Item.event_date.asc(), Item.id)
        return [(serving_v2.to_wire_id(i), t or "", d) for i, t, d in q.limit(limit).all()]

    def date_range(self):
        return (
            self._active()
            .filter(Item.event_date.isnot(None))
            .with_entities(func.min(Item.event_date), func.max(Item.event_date))
            .first()
        )

    def id_range(self):
        lo, hi = self._active().with_entities(func.min(Item.id), func.max(Item.id)).first()
        if lo is None:
            return None, None
        return serving_v2.to_wire_id(lo), serving_v2.to_wire_id(hi)

    # ── metadata ──────────────────────────────────────────────────────

    def _full_fields(self) -> List[dict]:
        if self._fields_cache is None:
            self._fields_cache = serving_v2.get_metadata_fields(self.session, self.dataset)
        return self._fields_cache

    def field_names(self) -> List[str]:
        return sorted(f["name"] for f in self._full_fields())

    def metadata_fields(self) -> List[Dict[str, Any]]:
        """The agent's compact field list: numeric → {name, type, min, max};
        categorical → {name, type, values[:MAX_FIELD_VALUES]} (the same shape
        `_metadata_fields` builds from the legacy metadata table)."""
        out: List[Dict[str, Any]] = []
        for f in self._full_fields():
            if f.get("is_numeric"):
                nums = [v["value"] for v in f.get("values") or [] if isinstance(v.get("value"), (int, float))]
                nums = [float(n) for n in nums if math.isfinite(float(n))]
                if nums:
                    out.append({"name": f["name"], "type": "numeric", "min": min(nums), "max": max(nums)})
            elif f.get("is_categorical"):
                values = list(f.get("unique_values") or [])
                if values:
                    out.append({"name": f["name"], "type": "categorical", "values": values[:MAX_FIELD_VALUES]})
        return out

    def field_rows(self, field: str) -> Optional[List[Tuple[int, Any]]]:
        """[(wire_id, raw value)] for one field, or None when the field does
        not exist — the rows `_match_ids_by_value` and
        `_group_and_match_field_values` consume."""
        spec = next((f for f in self._full_fields() if f["name"] == field), None)
        if spec is None:
            return None
        rows: List[Tuple[int, Any]] = []
        for item_id, meta in (
            self._active().with_entities(Item.id, Item.item_metadata).all()
        ):
            value = (meta or {}).get(field)
            if value not in (None, ""):
                rows.append((serving_v2.to_wire_id(item_id), value))
        return rows

    def distinct_field_values(self, field: str) -> Optional[List[str]]:
        rows = self.field_rows(field)
        if rows is None:
            return None
        vals = set()
        for _, v in rows:
            s = str(v).strip()
            if s and s.lower() not in ("nan", "none", "null"):
                vals.add(s)
        return sorted(vals)[:FULL_FIELD_VALUES_CAP]

    # ── clusters / topics ─────────────────────────────────────────────

    def hierarchy_labels(self) -> List[Any]:
        """Every cluster label of the dataset's cluster topic set as rows
        with the `ClusterLabel` attribute names (`id`, `cluster_id`, `label`,
        `member_count`, `centroid_x`, `centroid_y`, `hierarchy_level`,
        `member_object_ids`, `parent_label_id`, `clustering_method`,
        `reducer_id`)."""
        if self._labels_cache is None:
            self._labels_cache = [
                SimpleNamespace(reducer_id=None, **row)
                for row in serving_v2.get_cluster_labels(self.session, self.dataset)
            ]
        return self._labels_cache

    def topic_labels(self) -> List[Any]:
        return [l for l in self.hierarchy_labels() if l.hierarchy_level == 0]

    def cluster_methods(self) -> List[str]:
        methods: List[str] = []
        if serving_v2._group_column(self.session, self.dataset_id):
            methods.append("group")
        if serving_v2.cluster_topic_set(self.session, self.dataset_id) is not None:
            methods += ["kmeans", "hdbscan"]
        return methods

    def embedding_model(self) -> Optional[str]:
        space = serving_v2._primary_space(self.session, self.dataset_id)
        return getattr(space, "model", None) if space is not None else None
