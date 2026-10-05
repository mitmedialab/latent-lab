"""Value/readiness-weighted convergence tests (spec addendum A1/A2/A6):
log10 taming of dollar outliers, the target (mid-readiness) kernel,
missing-value policies, company-level dedupe of region value totals, and
the rank_by=value / value_trl re-ranking — all generic numeric-metadata
weighting, no flagship field names required.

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
    ConvergenceError,
    ConvergenceParams,
    WeightSpec,
    build_payload,
    compute_convergence_field,
    compute_point_weights,
    region_side_stats,
)


def _blob(n, cx, cy, std=0.5, seed=7):
    rng = np.random.default_rng(seed)
    return rng.normal((cx, cy), std, size=(n, 2))


# ---------------------------------------------------------------------------
# compute_point_weights
# ---------------------------------------------------------------------------

def test_log10_tames_dollar_outlier_weights():
    """One $10B row vs 100 × $1M rows: raw ratio 10,000×; after log10 +
    min-max-to-[0.1, 1] the per-point weight ratio is bounded at 10×."""
    values = [1e10] + [1e6] * 100
    spec = WeightSpec(field="value_usd", transform="log10", kernel="none")
    weights, raw = compute_point_weights(values, spec)
    assert weights[0] == pytest.approx(1.0)
    assert weights[1:].min() == pytest.approx(0.1)
    assert weights[0] / weights[1:].min() <= 10.0 + 1e-9
    assert raw[0] == pytest.approx(1e10)


def test_log10_outlier_cannot_dominate_the_density():
    """Density-level version of the same guarantee: a blob of 100 × $1M
    points outweighs a single $10B point's blob under log10 weighting."""
    coords_b = np.concatenate([
        _blob(1, -5, -5, seed=1),    # the lone $10B row
        _blob(100, 5, 5, seed=2),    # the $1M crowd
    ])
    values = [1e10] + [1e6] * 100
    spec = WeightSpec(field="v", transform="log10", kernel="none")
    weights, _ = compute_point_weights(values, spec)
    coords_a = np.concatenate([_blob(50, -5, -5, seed=3), _blob(50, 5, 5, seed=4)])
    field, bounds = compute_convergence_field(
        coords_a, coords_b,
        ConvergenceParams(mode="density", grid=64),
        weights_b=weights,
    )
    xmin, ymin, xmax, ymax = bounds

    def value_at(x, y):
        col = int((x - xmin) / (xmax - xmin) * 64)
        row = int((y - ymin) / (ymax - ymin) * 64)
        return field[row, col]

    assert value_at(5, 5) > value_at(-5, -5)


def test_target_kernel_peaks_at_center():
    values = [1, 2, 3, 4, 4.5, 5, 6, 7, 8, 9]
    spec = WeightSpec(field="trl", kernel="target",
                      kernel_center=4.5, kernel_width=2.0)
    weights, _ = compute_point_weights(values, spec)
    assert weights[values.index(4.5)] == pytest.approx(1.0)
    assert np.argmax(weights) == values.index(4.5)
    # Symmetric decay away from the sweet spot: TRL 1 and TRL 8 both weigh
    # well under the mid-band.
    assert weights[0] < 0.3 and weights[-2] < 0.3
    assert weights[0] == pytest.approx(weights[-2], rel=1e-6)  # 1 and 8 are equidistant


def test_missing_policy_median_keeps_totals_stable():
    rng = np.random.default_rng(3)
    values = list(rng.uniform(10, 100, size=200))
    spec = WeightSpec(field="f")
    full, _ = compute_point_weights(values, spec)
    # Knock out 10% of the values → median fill keeps total mass stable.
    holed = list(values)
    for i in range(0, 200, 10):
        holed[i] = None
    holed_weights, _ = compute_point_weights(holed, spec, "median")
    assert abs(holed_weights.sum() - full.sum()) / full.sum() < 0.1


def test_missing_policy_drop_and_one():
    values = [1.0, None, 3.0]
    spec = WeightSpec(field="f")
    dropped, _ = compute_point_weights(values, spec, "drop")
    assert dropped[1] == 0.0
    ones, _ = compute_point_weights(values, spec, "one")
    assert ones[1] == 1.0


def test_all_missing_gives_uniform_weights():
    weights, raw = compute_point_weights([None, "n/a", None],
                                         WeightSpec(field="f"))
    assert (weights == 1.0).all()
    assert np.isnan(raw).all()


def test_non_numeric_strings_are_missing_but_numeric_strings_parse():
    weights, raw = compute_point_weights(
        ["abc", "5", None, "7.5"], WeightSpec(field="f")
    )
    assert np.isnan(raw[0]) and np.isnan(raw[2])
    assert raw[1] == pytest.approx(5.0) and raw[3] == pytest.approx(7.5)


def test_constant_values_weigh_one():
    weights, _ = compute_point_weights([42, 42, 42], WeightSpec(field="f"))
    assert (weights == 1.0).all()


# ---------------------------------------------------------------------------
# WeightSpec parsing / validation / cache signature
# ---------------------------------------------------------------------------

def test_weight_spec_parses_wire_shape():
    spec = WeightSpec.from_json_value(
        '{"field": "trl", "transform": "linear", '
        '"kernel": {"type": "target", "center": 4.5, "width": 2.0}}',
        "a",
    )
    assert spec.field == "trl" and spec.kernel == "target"
    assert spec.kernel_center == 4.5 and spec.kernel_width == 2.0
    dict_spec = WeightSpec.from_json_value(
        {"field": "value_usd", "transform": "log10",
         "kernel": {"type": "none"}, "dedupe_field": "company"},
        "b",
    )
    assert dict_spec.transform == "log10"
    assert dict_spec.dedupe_field == "company"
    assert dict_spec.to_payload() == {
        "field": "value_usd", "transform": "log10",
        "kernel": {"type": "none"}, "dedupe_field": "company",
    }


@pytest.mark.parametrize("bad", [
    "not json",
    "[1, 2]",
    '{"transform": "linear"}',                       # no field
    '{"field": "x", "transform": "sqrt"}',           # unknown transform
    '{"field": "x", "kernel": {"type": "bump"}}',    # unknown kernel
    '{"field": "x", "kernel": {"type": "target", "width": 0}}',
    '{"field": "x", "kernel": {"type": "target", "center": "mid"}}',
])
def test_weight_spec_rejects_malformed(bad):
    with pytest.raises(ConvergenceError):
        WeightSpec.from_json_value(bad, "a")


def test_signature_changes_with_weights_and_rank():
    base = ConvergenceParams()
    weighted = ConvergenceParams(weight_b=WeightSpec(field="value_usd"))
    ranked = ConvergenceParams(rank_by="value")
    assert len({base.signature(), weighted.signature(), ranked.signature()}) == 3


# ---------------------------------------------------------------------------
# Region stats + dedupe
# ---------------------------------------------------------------------------

def test_region_total_dedupes_by_company():
    member = np.ones(7, dtype=bool)
    raw = np.array([1e6, 1e6, 1e6, 1e6, 1e6, 2e6, 5e5])
    dedupe = ["X", "X", "X", "X", "X", "Y", None]
    stats = region_side_stats(member, raw, dedupe, "value_usd")
    # Five $1M rows from company X count once (their max), Y once, and the
    # keyless row individually: 1M + 2M + 0.5M.
    assert stats["total_value_usd"] == pytest.approx(3.5e6)
    assert stats["median_value_usd"] == pytest.approx(1e6)
    assert stats["count"] == 7


def test_region_total_without_dedupe_sums_everything():
    member = np.ones(3, dtype=bool)
    stats = region_side_stats(member, np.array([1.0, 2.0, 3.0]), None, "v")
    assert stats["total_v"] == pytest.approx(6.0)


def test_region_stats_without_field_is_count_only():
    member = np.array([True, False, True])
    assert region_side_stats(member, None, None, None) == {"count": 2}


def test_region_stats_ignore_missing_values():
    member = np.ones(3, dtype=bool)
    raw = np.array([np.nan, 4.0, np.nan])
    stats = region_side_stats(member, raw, None, "trl")
    assert stats["median_trl"] == pytest.approx(4.0)
    assert stats["total_trl"] == pytest.approx(4.0)


# ---------------------------------------------------------------------------
# rank_by re-ranking (build_payload level)
# ---------------------------------------------------------------------------

BOUNDS = (0.0, 0.0, 64.0, 64.0)


def _field_with_blobs(blobs):
    field = np.zeros((64, 64))
    for row, col, size, peak in blobs:
        field[row:row + size, col:col + size] = peak
    return field


def _points(prefix, coords, raw_values=None, weights=None, dedupe=None):
    n = len(coords)
    points = {
        "coords": np.asarray(coords, dtype=float),
        "object_ids": [prefix * 100 + i for i in range(n)],
        "titles": [f"doc {prefix}-{i}" for i in range(n)],
        "links": [None] * n,
        "sisters": [None] * n,
    }
    if raw_values is not None:
        points["raw_values"] = np.asarray(raw_values, dtype=float)
    if weights is not None:
        points["weights"] = np.asarray(weights, dtype=float)
    if dedupe is not None:
        points["dedupe_values"] = list(dedupe)
    return points


# Region 1 (peak 1.0) around cells (10, 10); region 2 (peak 0.8) around
# (40, 40). Region 2 carries almost all of side B's value.
_RANK_FIELD = _field_with_blobs([(8, 8, 4, 1.0), (40, 40, 4, 0.8)])
_POINTS_A = _points(
    1,
    [[10.0, 10.0], [41.0, 41.0]],
    raw_values=[8.0, 4.5],      # region 2's research sits at the sweet spot
    weights=[0.1, 1.0],         # ...and region 1's is far from it
)
_POINTS_B = _points(
    2,
    [[10.5, 10.5], [41.0, 41.0], [42.0, 41.0], [41.0, 42.0]],
    raw_values=[1e3, 1e9, 2e9, 1.5e9],
)


def _rank_payload(rank_by):
    params = ConvergenceParams(
        top_n=5, region_pctile=10, rank_by=rank_by,
        weight_a=WeightSpec(field="trl", kernel="target"),
        weight_b=WeightSpec(field="value_usd", transform="log10"),
    )
    return build_payload(
        1, 2, 3, params, _RANK_FIELD, BOUNDS, _POINTS_A, _POINTS_B,
        "A", "B", "key", label_fn=None,
    )


def test_rank_by_score_keeps_peak_order():
    payload = _rank_payload("score")
    assert [r["score"] for r in payload["regions"]] == [1.0, 0.8]
    assert [r["rank_score"] for r in payload["regions"]] == [1.0, 0.8]


def test_rank_by_value_promotes_the_valuable_region():
    """The highest-score region has negligible value; rank_by=value must
    put the $4.5B region first (addendum A6)."""
    payload = _rank_payload("value")
    regions = payload["regions"]
    assert [r["score"] for r in regions] == [0.8, 1.0]
    assert regions[0]["id"] == 1  # ids follow the NEW order
    assert regions[0]["rank_score"] > regions[1]["rank_score"]
    assert regions[0]["stats_b"]["total_value_usd"] == pytest.approx(4.5e9)
    assert regions[1]["stats_b"]["total_value_usd"] == pytest.approx(1e3)


def test_rank_by_value_trl_discounts_offband_research():
    payload = _rank_payload("value_trl")
    regions = payload["regions"]
    # Same value ordering here, but the mean side-A kernel weight scales the
    # rank: region 2's sweet-spot research (weight 1.0) keeps its lead over
    # region 1's off-band research (weight 0.1).
    assert [r["score"] for r in regions] == [0.8, 1.0]
    value_payload = _rank_payload("value")
    top_value_rank = value_payload["regions"][0]["rank_score"]
    assert regions[0]["rank_score"] == pytest.approx(top_value_rank * 1.0)
    # And the off-band region got discounted relative to plain value rank.
    bottom_value_rank = value_payload["regions"][1]["rank_score"]
    assert regions[1]["rank_score"] == pytest.approx(bottom_value_rank * 0.1)


def test_rank_by_value_without_weight_b_degrades_with_warning():
    params = ConvergenceParams(top_n=5, region_pctile=10, rank_by="value")
    payload = build_payload(
        1, 2, 3, params, _RANK_FIELD, BOUNDS,
        _points(1, [[10.0, 10.0]]), _points(2, [[10.5, 10.5]]),
        "A", "B", "key", label_fn=None,
    )
    assert any("ranked by score" in w for w in payload["warnings"])
    assert [r["score"] for r in payload["regions"]] == [1.0, 0.8]


def test_label_fn_receives_region_stats():
    seen = []

    def label_fn(mode, name_a, name_b, titles_a, titles_b, stats_a, stats_b):
        seen.append((stats_a, stats_b))
        return "L", "S"

    params = ConvergenceParams(
        top_n=5, region_pctile=10, rank_by="value",
        weight_a=WeightSpec(field="trl", kernel="target"),
        weight_b=WeightSpec(field="value_usd", transform="log10"),
    )
    build_payload(
        1, 2, 3, params, _RANK_FIELD, BOUNDS, _POINTS_A, _POINTS_B,
        "A", "B", "key", label_fn=label_fn,
    )
    assert seen and "total_value_usd" in seen[0][1]
    assert "median_trl" in seen[0][0]


def test_payload_echoes_weight_configuration_and_warnings():
    params = ConvergenceParams(
        weight_b=WeightSpec(field="value_usd", transform="log10",
                            dedupe_field="company"),
        rank_by="value",
    )
    payload = build_payload(
        1, 2, 3, params, _RANK_FIELD, BOUNDS, _POINTS_A, _POINTS_B,
        "A", "B", "key", label_fn=None, warnings=["preset note"],
    )
    assert payload["rank_by"] == "value"
    assert payload["weights"]["b"]["field"] == "value_usd"
    assert payload["weights"]["a"] is None
    assert payload["warnings"] == ["preset note"]
