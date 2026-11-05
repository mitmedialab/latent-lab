"""Label hygiene shared by the v2 topic producers.

``topic_node`` carries ``UniqueConstraint(topic_set_id, canonical_text)``
(``uq_topic_canonical``). The LLM labels one cluster at a time and sees
nothing of its siblings, so two clusters of repetitive material ("Episode
A · 00:01", "Episode A · 00:02", …) can come back with the same label — and
one IntegrityError used to abort the whole build, leaving the dataset
without any topic set (and ``/reprocess`` could not recover it: see
``shared.ingest.engine.schedule_missing_topic_sets``). Every producer now
passes its labels through ``unique_label`` before inserting a node.
"""

from typing import Optional, Set

# Column is TEXT; this is the producers' own cap (the LLM prompt asks for
# <= 4 words, the normaliser truncates to 80 chars).
MAX_LABEL_CHARS = 80

_SEPARATOR = " "


def normalize_label(label: Optional[str], fallback: str) -> str:
    """Collapse whitespace and trim to ``MAX_LABEL_CHARS``; an empty label
    becomes ``fallback`` (which is itself normalised the same way)."""
    text = _SEPARATOR.join((label or "").split())[:MAX_LABEL_CHARS].strip()
    if text:
        return text
    return _SEPARATOR.join((fallback or "").split())[:MAX_LABEL_CHARS].strip() or "cluster"


def unique_label(label: Optional[str], seen: Set[str], fallback: str = "cluster") -> str:
    """Return ``label`` (normalised) made unique against ``seen`` and record
    it there. A collision is suffixed ``" (2)"``, ``" (3)"``, … — the base
    is shortened so the result still fits ``MAX_LABEL_CHARS``. Comparison
    is exact, like the database constraint."""
    base = normalize_label(label, fallback)
    if base not in seen:
        seen.add(base)
        return base
    n = 2
    while True:
        suffix = f" ({n})"
        candidate = base[: MAX_LABEL_CHARS - len(suffix)].rstrip() + suffix
        if candidate not in seen:
            seen.add(candidate)
            return candidate
        n += 1
