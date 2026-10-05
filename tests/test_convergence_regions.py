"""Convergence-region extraction tests (spec §6.2): component counts,
ordering by peak score, top_n capping, sister-group collapse in the
representative items, and payload assembly (labels + fallback).

Needs numpy + scipy (skipped where they aren't installed, e.g. minimal CI).
"""
from __future__ import annotations

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

import logging  # noqa: E402
import os  # noqa: E402
import sys  # noqa: E402
import types  # noqa: E402


def _ensure_logging_importable() -> None:
    try:
        from shared.utils.logging import get_logger  # noqa: F401

        return
    except Exception:
        pass
    for name in ("shared", "shared.utils"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)
    mod = sys.modules.get("shared.utils.logging")
    if mod is None or not hasattr(mod, "get_logger"):
        mod = types.ModuleType("shared.utils.logging")
        mod.get_logger = lambda: logging.getLogger("convergence-test")
        sys.modules["shared.utils.logging"] = mod


_ensure_logging_importable()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app_server"))

from convergence import (  # noqa: E402
    ConvergenceParams,
    build_payload,
    extract_regions,
    nearest_region_items,
)

BOUNDS = (0.0, 0.0, 64.0, 64.0)  # 1 raw unit per cell on a 64×64 grid


def _field_with_blobs(blobs):
    """64×64 field with square value plateaus: blobs = [(row, col, size, peak)]."""
    field = np.zeros((64, 64))
    for row, col, size, peak in blobs:
        field[row:row + size, col:col + size] = peak
    return field


# ---------------------------------------------------------------------------
# extract_regions
# ---------------------------------------------------------------------------

def test_counts_ordering_and_ids():
    field = _field_with_blobs([
        (8, 8, 4, 0.6),    # weaker region
        (40, 40, 4, 1.0),  # strongest region
        (55, 10, 3, 0.8),
    ])
    regions = extract_regions(field, BOUNDS, region_pctile=10, top_n=8)
    assert len(regions) == 3
    assert [r["id"] for r in regions] == [1, 2, 3]
    assert [r["score"] for r in regions] == [1.0, 0.8, 0.6]
    # Strongest region's centroid lands inside its blob (rows 40-43 → y, cols → x).
    cx, cy = regions[0]["centroid"]
    assert 40 <= cx <= 44 and 40 <= cy <= 44
    assert regions[0]["cell_count"] == 16
    x0, y0, x1, y1 = regions[0]["bbox"]
    assert (x0, y0, x1, y1) == (40.0, 40.0, 44.0, 44.0)
    assert x0 <= cx <= x1 and y0 <= cy <= y1


def test_top_n_caps_regions():
    field = _field_with_blobs(
        [(i * 12, i * 12, 3, 0.5 + i * 0.1) for i in range(5)]
    )
    regions = extract_regions(field, BOUNDS, region_pctile=10, top_n=3)
    assert len(regions) == 3
    # The kept three are the strongest three, still ordered.
    assert regions[0]["score"] > regions[1]["score"] > regions[2]["score"]


def test_percentile_threshold_drops_weak_mass():
    field = _field_with_blobs([
        (8, 8, 4, 1.0),
        (40, 40, 4, 0.05),  # below the high percentile of nonzero values
    ])
    regions = extract_regions(field, BOUNDS, region_pctile=90, top_n=8)
    assert len(regions) == 1
    assert regions[0]["score"] == 1.0


def test_empty_field_yields_no_regions():
    assert extract_regions(np.zeros((64, 64)), BOUNDS) == []


# ---------------------------------------------------------------------------
# nearest_region_items — sister collapse
# ---------------------------------------------------------------------------

def test_sister_groups_collapse_to_nearest_chunk():
    # Document 1 has three chunks; its chunk id=11 is nearest the centroid.
    coords = np.array([
        [0.1, 0.0],   # id 11, sisters 1  ← nearest of group 1
        [0.4, 0.0],   # id 12, sisters 1
        [5.0, 5.0],   # id 13, sisters 1
        [1.0, 0.0],   # id 21, sisters 2
        [2.0, 0.0],   # id 31, sisters None, title "Legacy A"
        [2.5, 0.0],   # id 32, sisters None, title "Legacy A" (same doc, title fallback)
        [3.0, 0.0],   # id 41, sisters None, title "Legacy B"
    ])
    items = nearest_region_items(
        centroid=[0.0, 0.0],
        coords=coords,
        object_ids=[11, 12, 13, 21, 31, 32, 41],
        titles=["Doc 1", "Doc 1", "Doc 1", "Doc 2", "Legacy A", "Legacy A", "Legacy B"],
        links=[None] * 7,
        sisters=[1, 1, 1, 2, None, None, None],
        m=8,
    )
    # One entry per document, nearest chunk representing each group.
    assert [i["object_id"] for i in items] == [11, 21, 31, 41]
    assert items[0] == {"object_id": 11, "title": "Doc 1", "link": None}


def test_items_capped_at_m():
    coords = np.array([[float(i), 0.0] for i in range(20)])
    items = nearest_region_items(
        centroid=[0.0, 0.0],
        coords=coords,
        object_ids=list(range(100, 120)),
        titles=[f"T{i}" for i in range(20)],
        links=[None] * 20,
        sisters=list(range(20)),  # all distinct documents
        m=8,
    )
    assert len(items) == 8
    assert items[0]["object_id"] == 100  # nearest first


def test_no_points_no_items():
    assert nearest_region_items([0, 0], np.zeros((0, 2)), [], [], [], []) == []


# ---------------------------------------------------------------------------
# build_payload
# ---------------------------------------------------------------------------

def _points(prefix: int, coords):
    n = len(coords)
    return {
        "coords": np.asarray(coords, dtype=float),
        "object_ids": [prefix * 100 + i for i in range(n)],
        "titles": [f"doc {prefix}-{i}" for i in range(n)],
        "links": [None] * n,
        "sisters": [None] * n,
    }


def test_build_payload_shape_and_labels():
    field = _field_with_blobs([(8, 8, 4, 1.0)])
    points_a = _points(1, [[10.0, 10.0], [11.0, 10.0]])
    points_b = _points(2, [[10.0, 11.0]])
    calls = []

    def label_fn(mode, name_a, name_b, titles_a, titles_b, stats_a, stats_b):
        calls.append((mode, name_a, name_b, titles_a, titles_b, stats_a, stats_b))
        return "Test Label", "One sentence."

    payload = build_payload(
        primary_id=1, secondary_id=2, reducer_id=3,
        params=ConvergenceParams(top_n=5, region_pctile=10),
        field=field, bounds=BOUNDS,
        points_a=points_a, points_b=points_b,
        dataset_a_name="A", dataset_b_name="B",
        cache_key="convergence/1_2_3_abc.json",
        label_fn=label_fn,
    )
    assert payload["primary_id"] == 1
    assert payload["secondary_id"] == 2
    assert payload["reducer_id"] == 3
    assert payload["mode"] == "convergence"
    assert payload["bounds"] == [0.0, 0.0, 64.0, 64.0]
    assert payload["grid"]["width"] == 64 and payload["grid"]["height"] == 64
    assert len(payload["grid"]["values"]) == 64 * 64
    # 3 dp serialization.
    assert all(round(v, 3) == v for v in payload["grid"]["values"])
    assert payload["cache_key"] == "convergence/1_2_3_abc.json"
    assert payload["computed_at"].endswith("Z")

    (region,) = payload["regions"]
    assert region["label"] == "Test Label"
    assert region["synthesis"] == "One sentence."
    assert [i["object_id"] for i in region["items_a"]] == [100, 101]
    assert [i["object_id"] for i in region["items_b"]] == [200]
    assert calls and calls[0][0] == "convergence"
    assert calls[0][3] == ["doc 1-0", "doc 1-1"]
    # Unweighted runs still carry the addendum fields in neutral form.
    assert payload["rank_by"] == "score"
    assert payload["weights"] == {"a": None, "b": None}
    assert payload["warnings"] == []
    assert region["rank_score"] == region["score"]
    assert region["stats_a"] == {"count": 2}
    assert region["stats_b"] == {"count": 1}
    assert calls[0][5] == {"count": 2} and calls[0][6] == {"count": 1}


def test_build_payload_label_failure_falls_back():
    field = _field_with_blobs([(8, 8, 4, 1.0)])

    def exploding_label_fn(*args):
        raise RuntimeError("LLM down")

    payload = build_payload(
        1, 2, 3, ConvergenceParams(region_pctile=10),
        field, BOUNDS,
        _points(1, [[10.0, 10.0]]), _points(2, [[10.0, 11.0]]),
        "A", "B", "k", label_fn=exploding_label_fn,
    )
    (region,) = payload["regions"]
    assert region["label"] == "unlabeled region"
    assert region["synthesis"] == ""


def test_build_payload_without_labels_makes_no_llm_calls():
    field = _field_with_blobs([(8, 8, 4, 1.0)])
    calls = []

    def label_fn(*args):
        calls.append(args)
        return "L", "S"

    payload = build_payload(
        1, 2, 3,
        ConvergenceParams(include_labels=False, region_pctile=10),
        field, BOUNDS,
        _points(1, [[10.0, 10.0]]), _points(2, [[10.0, 11.0]]),
        "A", "B", "k",
        label_fn=None,
    )
    assert calls == []
    assert payload["regions"][0]["label"] == "unlabeled region"
