"""``shared/analysis/topic_labels`` — the label hygiene every v2 topic
producer applies before inserting a ``topic_node`` (``uq_topic_canonical``
is UNIQUE on (topic_set_id, canonical_text)). Pure; no database."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shared.analysis.topic_labels import (  # noqa: E402
    MAX_LABEL_CHARS,
    normalize_label,
    unique_label,
)


def test_first_use_of_a_label_is_returned_normalised():
    seen = set()
    assert unique_label("  Daily   Show\tsegments ", seen) == "Daily Show segments"
    assert seen == {"Daily Show segments"}


def test_collisions_get_numbered_suffixes_in_order():
    seen = set()
    assert unique_label("daily show segments", seen) == "daily show segments"
    assert unique_label("daily show segments", seen) == "daily show segments (2)"
    assert unique_label("daily  show segments", seen) == "daily show segments (3)"
    # A label that happens to equal a generated suffix is itself a collision.
    again = unique_label("daily show segments (2)", seen)
    assert again.startswith("daily show segments (2)") and again != "daily show segments (2)"
    assert len(seen) == 4


def test_empty_label_takes_the_fallback_and_the_fallback_dedupes_too():
    seen = set()
    assert unique_label("", seen, fallback="cluster 3") == "cluster 3"
    assert unique_label(None, seen, fallback="cluster 3") == "cluster 3 (2)"
    assert unique_label("   ", seen, fallback="") == "cluster"


def test_suffixed_labels_stay_within_the_cap():
    seen = set()
    long = "x" * (MAX_LABEL_CHARS + 20)
    first = unique_label(long, seen)
    second = unique_label(long, seen)
    third = unique_label(long, seen)
    assert len(first) == MAX_LABEL_CHARS
    assert len(second) == MAX_LABEL_CHARS and second.endswith(" (2)")
    assert len(third) == MAX_LABEL_CHARS and third.endswith(" (3)")
    assert len({first, second, third}) == 3


def test_normalize_label_truncates_and_falls_back():
    assert normalize_label("a" * 100, "f") == "a" * MAX_LABEL_CHARS
    assert normalize_label("", "  fall  back ") == "fall back"
    assert normalize_label(None, "") == "cluster"
