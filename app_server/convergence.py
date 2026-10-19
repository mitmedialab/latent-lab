"""Convergence Lens — scalar convergence field over two overlaid datasets.

Given a primary dataset A and a secondary dataset B whose points share one
2D reducer space (B is projected through A's reducer, exactly as
`GET /dataset/{id}/data` does for `addl` overlays), compute a grid field
highlighting where both datasets are dense and semantically aligned
(spec: docs "Convergence Lens" §2), extract labeled peak regions, and cache
the result as an object-storage JSON artifact.

The top half of this module is pure numpy/scipy (testable without FastAPI
or a database); the bottom half is the DB/storage/LLM orchestration used by
the `GET /dataset/{id}/convergence` endpoint and the agent's
`find_convergence` tool. Heavy shared.* imports are deferred into the
orchestration functions so importing this module stays cheap.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from shared.utils.logging import get_logger

logger = get_logger()

MODES = ("convergence", "density", "gap")

# Value/readiness weighting (spec addendum A1-A3). Everything is generic
# numeric-metadata weighting; the OPPORTUNITY_* names are the flagship
# DEFAULTS the `opportunity` preset looks for — expand_preset detects them
# per dataset and degrades with a warning, never assumes them.
WEIGHT_TRANSFORMS = ("linear", "log10")
WEIGHT_KERNELS = ("none", "target")
MISSING_POLICIES = ("median", "drop", "one")
RANK_MODES = ("score", "value", "value_trl")
PRESET_OPPORTUNITY = "opportunity"
OPPORTUNITY_VALUE_FIELD = "value_usd"       # side B (overlay) $-at-stake
OPPORTUNITY_READINESS_FIELD = "trl"         # side A (primary) readiness
OPPORTUNITY_DEDUPE_FIELD = "company"        # dollar sums dedupe key
OPPORTUNITY_TARGET_CENTER = 4.5             # mid-TRL investment sweet spot
OPPORTUNITY_TARGET_WIDTH = 2.0

# kernel 'none' min-max floor: no point's weight drops to zero (A1.1).
_WEIGHT_FLOOR = 0.1
# When rank_by needs region stats, rank across this many peak-score
# candidates before cutting to top_n, so a high-value region that isn't a
# top-peak region can still surface.
_RANK_CANDIDATE_CAP = 50

# Grid values below this (after normalization) are zeroed so the empty map
# stays clean and the JSON compresses well.
_FIELD_EPS = 1e-3
# Representative items returned per region per dataset (spec §2.3, m=8).
_ITEMS_PER_REGION = 8
# Fallback label when the LLM call fails (precedent: topics_topdown.py).
_UNLABELED = "unlabeled region"
# Cells are processed in batches for the affinity term so the gathered
# embedding blocks stay bounded in memory (batch × k × dims floats).
_AFFINITY_CELL_BATCH = 2048


class ConvergenceError(ValueError):
    """User-actionable convergence failure (bad pairing, incompatible
    embedding models, no processed points). The endpoint maps this to a 422;
    the chat tool returns the message as a plain string."""


@dataclass(frozen=True)
class WeightSpec:
    """Per-side density weight from a numeric metadata field (addendum A1).

    Each point contributes `kernel(transform(field_value))` to its dataset's
    density histogram instead of 1. `dedupe_field` names a metadata column
    used to deduplicate the region SUM of the raw field (one contribution per
    distinct value — e.g. per company — so five rows from one customer don't
    quintuple the value at stake; the max row of each group is kept)."""

    field: str
    transform: str = "linear"
    kernel: str = "none"
    kernel_center: float = OPPORTUNITY_TARGET_CENTER
    kernel_width: float = OPPORTUNITY_TARGET_WIDTH
    dedupe_field: Optional[str] = None

    def validate(self) -> None:
        if not (self.field or "").strip():
            raise ConvergenceError("A weight spec needs a 'field' name.")
        if self.transform not in WEIGHT_TRANSFORMS:
            raise ConvergenceError(
                f"Unknown weight transform {self.transform!r}; expected one "
                f"of {list(WEIGHT_TRANSFORMS)}."
            )
        if self.kernel not in WEIGHT_KERNELS:
            raise ConvergenceError(
                f"Unknown weight kernel {self.kernel!r}; expected one of "
                f"{list(WEIGHT_KERNELS)}."
            )
        if self.kernel == "target" and self.kernel_width <= 0:
            raise ConvergenceError("target kernel width must be positive.")

    @classmethod
    def from_json_value(cls, value: Any, side: str) -> "WeightSpec":
        """Parse the wire shape {"field", "transform", "kernel": {"type",
        "center", "width"}, "dedupe_field"} from a dict or JSON string."""
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                raise ConvergenceError(
                    f"weight_{side} must be a JSON object like "
                    '{"field": "trl", "transform": "linear", '
                    '"kernel": {"type": "none"}}.'
                )
        if not isinstance(value, dict):
            raise ConvergenceError(f"weight_{side} must be a JSON object.")
        kernel = value.get("kernel") or {}
        if not isinstance(kernel, dict):
            raise ConvergenceError(
                f"weight_{side}.kernel must be an object with a 'type'."
            )
        try:
            spec = cls(
                field=str(value.get("field") or "").strip(),
                transform=str(value.get("transform") or "linear").strip().lower(),
                kernel=str(kernel.get("type") or "none").strip().lower(),
                kernel_center=float(kernel.get("center", OPPORTUNITY_TARGET_CENTER)),
                kernel_width=float(kernel.get("width", OPPORTUNITY_TARGET_WIDTH)),
                dedupe_field=(
                    str(value["dedupe_field"]).strip() or None
                    if value.get("dedupe_field") else None
                ),
            )
        except (TypeError, ValueError):
            raise ConvergenceError(
                f"weight_{side}.kernel center/width must be numbers."
            )
        spec.validate()
        return spec

    def to_payload(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "field": self.field,
            "transform": self.transform,
            "kernel": {"type": self.kernel},
        }
        if self.kernel == "target":
            payload["kernel"]["center"] = self.kernel_center
            payload["kernel"]["width"] = self.kernel_width
        if self.dedupe_field:
            payload["dedupe_field"] = self.dedupe_field
        return payload


@dataclass(frozen=True)
class ConvergenceParams:
    """Tuning parameters for the convergence field (spec §2.2). The cache key
    hashes ALL of these, so any change recomputes rather than serving a stale
    artifact."""

    mode: str = "convergence"
    grid: int = 128
    top_n: int = 8
    bandwidth_frac: float = 0.02
    density_floor: float = 0.05
    a_lo: float = 0.5
    a_hi: float = 0.9
    knn_k: int = 10
    affinity_sample_cap: int = 20_000
    region_pctile: float = 60.0
    include_labels: bool = True
    # Addendum A1-A2: optional per-side density weights + region ranking.
    weight_a: Optional[WeightSpec] = None
    weight_b: Optional[WeightSpec] = None
    rank_by: str = "score"
    missing_policy: str = "median"

    def validate(self) -> None:
        if self.mode not in MODES:
            raise ConvergenceError(
                f"Unknown mode {self.mode!r}; expected one of {list(MODES)}."
            )
        if not (16 <= self.grid <= 256):
            raise ConvergenceError("grid must be between 16 and 256.")
        if not (1 <= self.top_n <= 25):
            raise ConvergenceError("top_n must be between 1 and 25.")
        if not (0 < self.bandwidth_frac <= 0.5):
            raise ConvergenceError("bandwidth_frac must be in (0, 0.5].")
        if not (0 <= self.region_pctile < 100):
            raise ConvergenceError("region_pctile must be in [0, 100).")
        if self.a_hi <= self.a_lo:
            raise ConvergenceError("a_hi must be greater than a_lo.")
        if self.rank_by not in RANK_MODES:
            raise ConvergenceError(
                f"Unknown rank_by {self.rank_by!r}; expected one of "
                f"{list(RANK_MODES)}."
            )
        if self.missing_policy not in MISSING_POLICIES:
            raise ConvergenceError(
                f"Unknown missing_policy {self.missing_policy!r}; expected "
                f"one of {list(MISSING_POLICIES)}."
            )
        if self.weight_a is not None:
            self.weight_a.validate()
        if self.weight_b is not None:
            self.weight_b.validate()

    def signature(self) -> str:
        """Stable 10-hex-char digest of the params for the cache key."""
        canonical = json.dumps(asdict(self), sort_keys=True)
        return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:10]


# =========================================================================
# Pure field computation (numpy/scipy only)
# =========================================================================

def compute_point_weights(
    values: Sequence[Any],
    spec: WeightSpec,
    missing_policy: str = "median",
) -> Tuple[np.ndarray, np.ndarray]:
    """Per-point density weights from a numeric metadata field (addendum A1).

    Returns (weights, raw_values): `weights` in [0, 1] aligned with `values`
    (the fallback is all-ones when NO value parses — unlabeled datasets are
    never erased); `raw_values` are the parsed floats with NaN where missing,
    for the region statistics.

    - transform: linear | log10 (log10 of max(value, 1) — dollar figures span
      4+ orders of magnitude, without it a single $10B row erases the rest);
    - kernel: none (identity, min-max normalized to [0.1, 1] so no point
      drops to zero) | target (Gaussian bump around kernel_center, normalized
      to max 1 — 'high TRL' is not the investment sweet spot, mid-TRL is);
    - missing_policy: median (missing points get the median weight — never
      zero, unlabeled mass isn't silently erased) | drop (0) | one (1).
    """
    spec.validate()
    if missing_policy not in MISSING_POLICIES:
        raise ConvergenceError(
            f"Unknown missing_policy {missing_policy!r}; expected one of "
            f"{list(MISSING_POLICIES)}."
        )
    n = len(values)
    raw = np.full(n, np.nan, dtype=np.float64)
    for i, value in enumerate(values):
        if value is None:
            continue
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(parsed):
            raw[i] = parsed
    present = ~np.isnan(raw)
    weights = np.ones(n, dtype=np.float64)
    if present.any():
        vals = raw[present]
        if spec.transform == "log10":
            vals = np.log10(np.maximum(vals, 1.0))
        if spec.kernel == "target":
            w = np.exp(
                -((vals - spec.kernel_center) ** 2)
                / (2.0 * spec.kernel_width ** 2)
            )
            peak = w.max()
            if peak > 0:
                w = w / peak
        else:  # 'none'
            lo, hi = vals.min(), vals.max()
            if hi - lo < 1e-12:
                w = np.ones_like(vals)
            else:
                w = _WEIGHT_FLOOR + (1.0 - _WEIGHT_FLOOR) * (vals - lo) / (hi - lo)
        weights[present] = w
        if missing_policy == "median":
            fill = float(np.median(w))
        elif missing_policy == "drop":
            fill = 0.0
        else:
            fill = 1.0
        weights[~present] = fill
    return weights, raw


def compute_bounds(
    coords_a: np.ndarray, coords_b: np.ndarray, pad_frac: float = 0.05
) -> Tuple[float, float, float, float]:
    """Union bounding box of both point sets, padded by `pad_frac` per side.
    Degenerate (zero-extent) axes are widened so the grid always has area."""
    pts = np.concatenate([np.asarray(coords_a, dtype=np.float64),
                          np.asarray(coords_b, dtype=np.float64)], axis=0)
    if pts.size == 0:
        raise ConvergenceError("No points to compute a convergence field over.")
    xmin, ymin = pts.min(axis=0)
    xmax, ymax = pts.max(axis=0)
    if xmax - xmin < 1e-9:
        xmin, xmax = xmin - 0.5, xmax + 0.5
    if ymax - ymin < 1e-9:
        ymin, ymax = ymin - 0.5, ymax + 0.5
    pad_x = (xmax - xmin) * pad_frac
    pad_y = (ymax - ymin) * pad_frac
    return (float(xmin - pad_x), float(ymin - pad_y),
            float(xmax + pad_x), float(ymax + pad_y))


def _density(
    coords: np.ndarray,
    bounds: Tuple[float, float, float, float],
    grid: int,
    bandwidth_frac: float,
    weights: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Smoothed 2D histogram of `coords` on the grid, normalized to [0, 1] by
    its own max — so a 47k-row dataset and a 1.8k-row dataset contribute
    equally (dataset-size imbalance is the norm). `weights` (addendum A1)
    makes each point contribute w instead of 1. Returned array is
    (grid, grid), rows = y ascending, cols = x ascending."""
    xmin, ymin, xmax, ymax = bounds
    coords = np.asarray(coords, dtype=np.float64)
    hist, _, _ = np.histogram2d(
        coords[:, 0], coords[:, 1],
        bins=grid, range=[[xmin, xmax], [ymin, ymax]],
        weights=None if weights is None else np.asarray(weights, dtype=np.float64),
    )
    # histogram2d returns [x_bin, y_bin]; transpose to [row=y, col=x].
    density = ndimage.gaussian_filter(hist.T, sigma=bandwidth_frac * grid)
    peak = density.max()
    if peak > 0:
        density = density / peak
    return density


def _normalize_rows(matrix: np.ndarray) -> np.ndarray:
    """L2-normalize embedding rows once (float32) so cosine = dot product."""
    m = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return m / norms


def _cell_centers(
    bounds: Tuple[float, float, float, float], grid: int,
    rows: np.ndarray, cols: np.ndarray,
) -> np.ndarray:
    """Raw-coordinate centers of the grid cells at (rows, cols)."""
    xmin, ymin, xmax, ymax = bounds
    cw = (xmax - xmin) / grid
    ch = (ymax - ymin) / grid
    return np.stack(
        [xmin + (cols + 0.5) * cw, ymin + (rows + 0.5) * ch], axis=1
    )


def _affinity_weights(
    centers: np.ndarray,
    tree_a: cKDTree,
    tree_b: cKDTree,
    emb_a: np.ndarray,
    emb_b: np.ndarray,
    k: int,
    a_lo: float,
    a_hi: float,
) -> np.ndarray:
    """Semantic affinity weight in [0, 1] per candidate cell (spec §2.2.3).

    For each cell center: the k nearest A-points and k nearest B-points in 2D,
    affinity = mean pairwise cosine similarity between the two groups in the
    original embedding space. With rows pre-normalized, the mean pairwise dot
    product equals dot(mean_of_A_group, mean_of_B_group), so no k×k matrix is
    materialized. Rescaled to [0,1] between a_lo and a_hi."""
    n_cells = len(centers)
    weights = np.zeros(n_cells, dtype=np.float64)
    if n_cells == 0 or len(emb_a) == 0 or len(emb_b) == 0:
        return weights
    k_a = min(k, len(emb_a))
    k_b = min(k, len(emb_b))
    for start in range(0, n_cells, _AFFINITY_CELL_BATCH):
        batch = centers[start:start + _AFFINITY_CELL_BATCH]
        _, idx_a = tree_a.query(batch, k=k_a)
        _, idx_b = tree_b.query(batch, k=k_b)
        idx_a = np.asarray(idx_a).reshape(len(batch), -1)
        idx_b = np.asarray(idx_b).reshape(len(batch), -1)
        mean_a = emb_a[idx_a].mean(axis=1)
        mean_b = emb_b[idx_b].mean(axis=1)
        affinity = np.einsum("nd,nd->n", mean_a, mean_b)
        weights[start:start + len(batch)] = np.clip(
            (affinity - a_lo) / (a_hi - a_lo), 0.0, 1.0
        )
    return weights


def compute_convergence_field(
    coords_a: np.ndarray,
    coords_b: np.ndarray,
    params: ConvergenceParams,
    emb_a: Optional[np.ndarray] = None,
    emb_b: Optional[np.ndarray] = None,
    emb_coords_a: Optional[np.ndarray] = None,
    emb_coords_b: Optional[np.ndarray] = None,
    weights_a: Optional[np.ndarray] = None,
    weights_b: Optional[np.ndarray] = None,
) -> Tuple[np.ndarray, Tuple[float, float, float, float]]:
    """Compute the convergence field (spec §2.2). Returns (field, bounds):
    field is a (grid, grid) array in [0, 1], rows = y ascending; bounds are
    raw reducer coordinates [xmin, ymin, xmax, ymax].

    `emb_*` are only needed for mode='convergence': the raw (un-normalized)
    embedding matrices, with `emb_coords_*` the matching 2D coordinates
    (defaults to coords_* when every point has an embedding). Densities
    always use ALL points; if a dataset exceeds `affinity_sample_cap`, its
    embedding side is uniformly subsampled for the affinity term only.

    `weights_*` (addendum A1) are optional per-point density weights aligned
    with `coords_*`; they only reshape the density inputs — the affinity
    term, combine modes, and normalization are unchanged."""
    params.validate()
    coords_a = np.asarray(coords_a, dtype=np.float64).reshape(-1, 2)
    coords_b = np.asarray(coords_b, dtype=np.float64).reshape(-1, 2)
    if len(coords_a) == 0 or len(coords_b) == 0:
        raise ConvergenceError(
            "Both datasets need at least one projected point to compare."
        )
    if weights_a is not None and len(weights_a) != len(coords_a):
        raise ConvergenceError("weights_a must align with coords_a.")
    if weights_b is not None and len(weights_b) != len(coords_b):
        raise ConvergenceError("weights_b must align with coords_b.")
    bounds = compute_bounds(coords_a, coords_b)
    d_a = _density(coords_a, bounds, params.grid, params.bandwidth_frac, weights_a)
    d_b = _density(coords_b, bounds, params.grid, params.bandwidth_frac, weights_b)

    if params.mode == "density":
        field = np.sqrt(d_a * d_b)
    elif params.mode == "gap":
        field = d_a * (1.0 - d_b)
    else:  # convergence
        if emb_a is None or emb_b is None:
            raise ConvergenceError(
                "mode='convergence' needs both datasets' embeddings; use "
                "mode='density' for a co-location-only field."
            )
        coords_ea = (np.asarray(emb_coords_a, dtype=np.float64).reshape(-1, 2)
                     if emb_coords_a is not None else coords_a)
        coords_eb = (np.asarray(emb_coords_b, dtype=np.float64).reshape(-1, 2)
                     if emb_coords_b is not None else coords_b)
        emb_a = np.asarray(emb_a)
        emb_b = np.asarray(emb_b)
        if len(coords_ea) != len(emb_a) or len(coords_eb) != len(emb_b):
            raise ConvergenceError(
                "Embedding matrices and their 2D coordinates must align."
            )
        if emb_a.ndim != 2 or emb_b.ndim != 2 or emb_a.shape[1] != emb_b.shape[1]:
            raise ConvergenceError(
                "The two datasets' embeddings have different dimensions; "
                "use mode='density' to compare them by co-location only."
            )
        # Performance cap: subsample each side for the affinity term only
        # (densities above already used all points). Deterministic so the
        # cached artifact is reproducible.
        rng = np.random.default_rng(0)
        if len(emb_a) > params.affinity_sample_cap:
            keep = rng.choice(len(emb_a), params.affinity_sample_cap, replace=False)
            coords_ea, emb_a = coords_ea[keep], emb_a[keep]
        if len(emb_b) > params.affinity_sample_cap:
            keep = rng.choice(len(emb_b), params.affinity_sample_cap, replace=False)
            coords_eb, emb_b = coords_eb[keep], emb_b[keep]
        emb_a = _normalize_rows(emb_a)
        emb_b = _normalize_rows(emb_b)

        affinity_w = np.zeros_like(d_a)
        candidate = np.minimum(d_a, d_b) > params.density_floor
        rows, cols = np.nonzero(candidate)
        if rows.size and len(emb_a) and len(emb_b):
            centers = _cell_centers(bounds, params.grid, rows, cols)
            tree_a = cKDTree(coords_ea)
            tree_b = cKDTree(coords_eb)
            affinity_w[rows, cols] = _affinity_weights(
                centers, tree_a, tree_b, emb_a, emb_b,
                params.knn_k, params.a_lo, params.a_hi,
            )
        field = np.sqrt(d_a * d_b) * affinity_w

    peak = field.max()
    if peak > 0:
        field = field / peak
    field[field < _FIELD_EPS] = 0.0
    return field, bounds


# =========================================================================
# Region extraction (pure)
# =========================================================================

def _region_candidates(
    field: np.ndarray,
    bounds: Tuple[float, float, float, float],
    region_pctile: float,
    cap: int,
) -> List[Dict[str, Any]]:
    """Connected components above the percentile threshold, peak-score
    descending, capped at `cap`. Each candidate carries a private `_mask`
    (its boolean cell mask) so callers can compute member-point statistics;
    strip it before serializing."""
    field = np.asarray(field, dtype=np.float64)
    grid_h, grid_w = field.shape
    nonzero = field[field > 0]
    if nonzero.size == 0:
        return []
    threshold = np.percentile(nonzero, region_pctile)
    mask = field >= threshold
    labeled, n_components = ndimage.label(mask)
    if n_components == 0:
        return []

    xmin, ymin, xmax, ymax = bounds
    cw = (xmax - xmin) / grid_w
    ch = (ymax - ymin) / grid_h

    regions: List[Dict[str, Any]] = []
    for comp in range(1, n_components + 1):
        component = labeled == comp
        rows, cols = np.nonzero(component)
        scores = field[rows, cols]
        total = scores.sum()
        if total <= 0:
            continue
        cx = float(xmin + ((cols + 0.5) * scores).sum() / total * cw)
        cy = float(ymin + ((rows + 0.5) * scores).sum() / total * ch)
        regions.append({
            "score": float(scores.max()),
            "centroid": [cx, cy],
            "cell_count": int(rows.size),
            "bbox": [
                float(xmin + cols.min() * cw),
                float(ymin + rows.min() * ch),
                float(xmin + (cols.max() + 1) * cw),
                float(ymin + (rows.max() + 1) * ch),
            ],
            "_mask": component,
        })
    regions.sort(key=lambda r: r["score"], reverse=True)
    return regions[:cap]


def extract_regions(
    field: np.ndarray,
    bounds: Tuple[float, float, float, float],
    region_pctile: float = 60.0,
    top_n: int = 8,
) -> List[Dict[str, Any]]:
    """Labeled local maxima of the field (spec §2.3): threshold at the given
    percentile of nonzero values, connected components, top_n by peak score.
    Regions are returned peak-score-descending with 1-based ids. Centroids
    are score-weighted cell centers in raw reducer coordinates."""
    regions = _region_candidates(field, bounds, region_pctile, top_n)
    for i, region in enumerate(regions, start=1):
        region.pop("_mask", None)
        region["id"] = i
    return regions


def _points_in_mask(
    coords: np.ndarray,
    bounds: Tuple[float, float, float, float],
    mask: np.ndarray,
) -> np.ndarray:
    """Boolean member mask: which points fall in the region's grid cells."""
    coords = np.asarray(coords, dtype=np.float64).reshape(-1, 2)
    if len(coords) == 0:
        return np.zeros(0, dtype=bool)
    grid_h, grid_w = mask.shape
    xmin, ymin, xmax, ymax = bounds
    cols = np.clip(
        ((coords[:, 0] - xmin) / (xmax - xmin) * grid_w).astype(int),
        0, grid_w - 1,
    )
    rows = np.clip(
        ((coords[:, 1] - ymin) / (ymax - ymin) * grid_h).astype(int),
        0, grid_h - 1,
    )
    return mask[rows, cols]


def region_side_stats(
    member: np.ndarray,
    raw_values: Optional[np.ndarray],
    dedupe_values: Optional[Sequence[Any]],
    field: Optional[str],
) -> Dict[str, Any]:
    """Per-side region statistics (addendum A2): member count, plus
    `median_{field}` / `total_{field}` over the members' raw field values
    when a weight field is configured. The total deduplicates by
    `dedupe_values` (one contribution — the max — per distinct key, so five
    rows from one customer don't quintuple the value at stake); rows without
    a dedupe key each contribute individually."""
    stats: Dict[str, Any] = {"count": int(np.asarray(member, dtype=bool).sum())}
    if field is None or raw_values is None:
        return stats
    member = np.asarray(member, dtype=bool)
    raw_values = np.asarray(raw_values, dtype=np.float64)
    values = raw_values[member]
    present = ~np.isnan(values)
    if not present.any():
        return stats
    values = values[present]
    stats[f"median_{field}"] = float(np.median(values))
    if dedupe_values is not None:
        keys = [dedupe_values[i] for i in np.nonzero(member)[0]]
        keys = [k for k, keep in zip(keys, present) if keep]
        grouped: Dict[str, float] = {}
        loose_total = 0.0
        for key, value in zip(keys, values):
            key_str = str(key).strip() if key is not None else ""
            if key_str:
                grouped[key_str] = max(grouped.get(key_str, value), value)
            else:
                loose_total += float(value)
        stats[f"total_{field}"] = float(sum(grouped.values()) + loose_total)
    else:
        stats[f"total_{field}"] = float(values.sum())
    return stats


def _rank_score(
    peak_score: float,
    rank_by: str,
    params: ConvergenceParams,
    stats_b: Dict[str, Any],
    weights_a: Optional[np.ndarray],
    member_a: np.ndarray,
) -> float:
    """Region ranking modes (addendum A2). `value` multiplies the peak by
    log10(1 + region total of side B's weight field); `value_trl` further
    multiplies by the mean side-A kernel weight of the region's members
    (discounting regions whose research is all too-early or too-late).
    Degrades gracefully when the needed inputs are unconfigured."""
    if rank_by == "score":
        return peak_score
    total_b = (
        stats_b.get(f"total_{params.weight_b.field}")
        if params.weight_b is not None else None
    )
    rank = peak_score
    if total_b is not None and total_b > 0:
        rank = peak_score * math.log10(1.0 + total_b)
    if rank_by == "value_trl" and weights_a is not None:
        member_a = np.asarray(member_a, dtype=bool)
        if member_a.any():
            rank *= float(np.asarray(weights_a, dtype=np.float64)[member_a].mean())
    return rank


def _item_key(sisters: Optional[int], title: Optional[str]) -> str:
    """Per-document collapse key for sister chunks — same semantics as
    agentic_qa._doc_key (sister-group id is authoritative; title fallback
    for legacy NULL-sister rows)."""
    if sisters is not None:
        return f"s:{int(sisters)}"
    return f"t:{(title or '').strip().lower()}"


def nearest_region_items(
    centroid: Sequence[float],
    coords: np.ndarray,
    object_ids: Sequence[int],
    titles: Sequence[Optional[str]],
    links: Sequence[Optional[str]],
    sisters: Sequence[Optional[int]],
    m: int = _ITEMS_PER_REGION,
) -> List[Dict[str, Any]]:
    """The m nearest points to the region centroid (2D), collapsed to one
    entry per sister group — the chunk nearest the centroid represents its
    document (spec §2.3)."""
    coords = np.asarray(coords, dtype=np.float64).reshape(-1, 2)
    if len(coords) == 0:
        return []
    center = np.asarray(centroid, dtype=np.float64)
    order = np.argsort(((coords - center) ** 2).sum(axis=1))
    items: List[Dict[str, Any]] = []
    seen: set = set()
    for idx in order:
        key = _item_key(sisters[idx], titles[idx])
        if key in seen:
            continue
        seen.add(key)
        items.append({
            "object_id": int(object_ids[idx]),
            "title": titles[idx],
            "link": links[idx],
        })
        if len(items) >= m:
            break
    return items


# =========================================================================
# Payload assembly (pure given a label_fn)
# =========================================================================

# label_fn(mode, name_a, name_b, titles_a, titles_b, stats_a, stats_b)
#   -> (label, synthesis)
LabelFn = Callable[..., Tuple[str, str]]


def build_payload(
    primary_id: int,
    secondary_id: int,
    reducer_id: int,
    params: ConvergenceParams,
    field: np.ndarray,
    bounds: Tuple[float, float, float, float],
    points_a: Dict[str, Any],
    points_b: Dict[str, Any],
    dataset_a_name: str,
    dataset_b_name: str,
    cache_key: str,
    label_fn: Optional[LabelFn] = None,
    warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Assemble the endpoint response (spec §3.1 + addendum A2/A3).
    `points_*` carry the parallel arrays: coords, object_ids, titles, links,
    sisters — plus, when a side is weighted, `weights` (per-point kernel
    weights), `raw_values` (parsed field floats, NaN = missing) and
    `dedupe_values` (region-sum dedupe keys)."""
    warnings = list(warnings or [])

    # Ranking modes need region stats before the top_n cut, so a high-value
    # region that isn't a top-peak region can still surface.
    candidate_cap = (
        params.top_n if params.rank_by == "score"
        else max(params.top_n, _RANK_CANDIDATE_CAP)
    )
    regions = _region_candidates(field, bounds, params.region_pctile, candidate_cap)

    if params.rank_by != "score":
        if params.weight_b is None:
            warnings.append(
                f"rank_by={params.rank_by} needs a side-B weight field to "
                "compute region value totals; regions are ranked by score."
            )
        elif params.rank_by == "value_trl" and params.weight_a is None:
            warnings.append(
                "rank_by=value_trl has no side-A weight field to discount "
                "readiness; ranking by value only."
            )

    field_a = params.weight_a.field if params.weight_a else None
    field_b = params.weight_b.field if params.weight_b else None
    for region in regions:
        member_a = _points_in_mask(points_a["coords"], bounds, region["_mask"])
        member_b = _points_in_mask(points_b["coords"], bounds, region["_mask"])
        region["stats_a"] = region_side_stats(
            member_a, points_a.get("raw_values"),
            points_a.get("dedupe_values"), field_a,
        )
        region["stats_b"] = region_side_stats(
            member_b, points_b.get("raw_values"),
            points_b.get("dedupe_values"), field_b,
        )
        region["rank_score"] = float(_rank_score(
            region["score"], params.rank_by, params,
            region["stats_b"], points_a.get("weights"), member_a,
        ))
        region.pop("_mask")

    if params.rank_by != "score":
        regions.sort(key=lambda r: (r["rank_score"], r["score"]), reverse=True)
    regions = regions[:params.top_n]
    for i, region in enumerate(regions, start=1):
        region["id"] = i

    for region in regions:
        region["items_a"] = nearest_region_items(
            region["centroid"], points_a["coords"], points_a["object_ids"],
            points_a["titles"], points_a["links"], points_a["sisters"],
        )
        region["items_b"] = nearest_region_items(
            region["centroid"], points_b["coords"], points_b["object_ids"],
            points_b["titles"], points_b["links"], points_b["sisters"],
        )
        label, synthesis = _UNLABELED, ""
        if params.include_labels and label_fn is not None:
            try:
                label, synthesis = label_fn(
                    params.mode, dataset_a_name, dataset_b_name,
                    [i["title"] or "" for i in region["items_a"]],
                    [i["title"] or "" for i in region["items_b"]],
                    region["stats_a"], region["stats_b"],
                )
            except Exception as exc:  # LLM failure → fallback, never a 500
                logger.warning(
                    f"[convergence] region label generation failed: {exc}"
                )
                label, synthesis = _UNLABELED, ""
        region["label"] = label
        region["synthesis"] = synthesis

    height, width = field.shape
    return {
        "primary_id": primary_id,
        "secondary_id": secondary_id,
        "reducer_id": reducer_id,
        "mode": params.mode,
        "rank_by": params.rank_by,
        "missing_policy": params.missing_policy,
        "weights": {
            "a": params.weight_a.to_payload() if params.weight_a else None,
            "b": params.weight_b.to_payload() if params.weight_b else None,
        },
        "warnings": warnings,
        "bounds": [round(float(b), 6) for b in bounds],
        "grid": {
            "width": int(width),
            "height": int(height),
            # Row-major, y ascending, 3 dp (spec §3.1).
            "values": [round(float(v), 3) for v in field.flatten()],
        },
        "regions": regions,
        "computed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cache_key": cache_key,
    }


# =========================================================================
# Orchestration: DB fetch, guards, caching, LLM labels
# (shared.* imports deferred so pure tests don't need them)
# =========================================================================

def _is_v2(dataset: Any) -> bool:
    settings = getattr(dataset, "settings", None) or {}
    if isinstance(settings, str):
        try:
            settings = json.loads(settings)
        except (TypeError, ValueError):
            settings = {}
    return settings.get("engine") == "v2"


def _is_v2_id(session: Any, dataset_id: int) -> bool:
    from shared.database.database import Dataset

    row = session.get(Dataset, dataset_id) if session is not None else None
    return row is not None and _is_v2(row)


def embedding_model_of(dataset: Any, session: Any = None) -> Optional[str]:
    """The model a dataset's vectors were produced with: the frozen primary
    space on a v2 dataset (when a session is given), else the settings
    snapshot both engines stamp at creation."""
    settings = getattr(dataset, "settings", None) or {}
    if isinstance(settings, str):
        try:
            settings = json.loads(settings)
        except (TypeError, ValueError):
            settings = {}
    if session is not None and settings.get("engine") == "v2":
        import serving_v2

        space = serving_v2._primary_space(session, dataset.id)
        if space is not None and space.model:
            return space.model
    return settings.get("embedding_model")


def check_embedding_compatibility(
    dataset_a: Any, dataset_b: Any, mode: str, session: Any = None
) -> None:
    """422 guard (spec §2.1): a cross-model pair can only be compared by
    density — the affinity term (and the overlay projection itself) assumes
    one embedding space."""
    if mode == "density":
        return
    model_a = embedding_model_of(dataset_a, session)
    model_b = embedding_model_of(dataset_b, session)
    if model_a != model_b:
        raise ConvergenceError(
            f"Embedding models differ: dataset {dataset_a.id} uses "
            f"{model_a!r} but dataset {dataset_b.id} uses {model_b!r}. "
            "Their embeddings are not comparable — retry with mode=density "
            "for a co-location-only field."
        )


def ensure_overlay_reduced_objects(session: Any, dataset: Any, reducer: Any) -> list:
    """Return `dataset`'s ReducedObject rows for `reducer`, materializing
    them on first use by projecting the dataset's embeddings through the
    reducer — the exact lazy leg `GET /dataset/{id}/data` runs for `addl`
    overlay datasets (factored here so both endpoints share it)."""
    from shared.database import ReducedObjectTable
    from shared.processing import load_from_reducer, process_reduced_objects

    reduced_object_table = ReducedObjectTable()
    reduced_objects = reduced_object_table.get_all_records_by_dataset_and_reducer(
        session, dataset, reducer
    )
    if not reduced_objects:
        object_to_point = load_from_reducer(dataset, reducer)
        process_reduced_objects(session, dataset, reducer, object_to_point)
        reduced_objects = reduced_object_table.get_all_records_by_dataset_and_reducer(
            session, dataset, reducer
        )
    return reduced_objects


def fetch_points(
    session: Any,
    dataset_id: int,
    reducer_id: int,
    with_embeddings: bool,
) -> Dict[str, Any]:
    """Load a dataset's projected points (+ metadata, + optionally the
    high-dim embeddings) for one reducer, via the ReducedObject ↔ Object
    join pattern of `_project_embedding_via_knn`."""
    from shared.database import Object, ReducedObject

    columns = [
        ReducedObject.x, ReducedObject.y,
        Object.id, Object.title, Object.link, Object.sisters,
    ]
    if with_embeddings:
        columns.append(Object.embedding)
    rows = (
        session.query(*columns)
        .join(Object, Object.id == ReducedObject.object_id)
        .filter(ReducedObject.dataset_id == dataset_id)
        .filter(ReducedObject.reducer_id == reducer_id)
        .all()
    )
    coords = np.asarray([[r[0], r[1]] for r in rows], dtype=np.float64).reshape(-1, 2)
    points: Dict[str, Any] = {
        "coords": coords,
        "object_ids": [r[2] for r in rows],
        "titles": [r[3] for r in rows],
        "links": [r[4] for r in rows],
        "sisters": [r[5] for r in rows],
        "emb": None,
        "emb_coords": None,
    }
    if with_embeddings:
        embedded = [(r[0], r[1], r[6]) for r in rows if r[6]]
        if embedded:
            try:
                emb = np.asarray([e for _, _, e in embedded], dtype=np.float32)
            except ValueError:
                raise ConvergenceError(
                    f"Dataset {dataset_id} has embeddings of inconsistent "
                    "dimensions; recompute them or use mode=density."
                )
            points["emb"] = emb
            points["emb_coords"] = np.asarray(
                [[x, y] for x, y, _ in embedded], dtype=np.float64
            )
    return points


def _v2_points(session: Any, dataset: Any, rows: List[dict], with_embeddings: bool) -> Dict[str, Any]:
    """The `fetch_points` dict for a v2 dataset from its placed /data rows
    (its promoted layout as a base, or its placement in the other side's
    layout as an overlay). Items are documents, so `sisters` is None; the
    vectors come from the frozen primary space by wire id."""
    import serving_v2

    coords = np.asarray([[r["x"], r["y"]] for r in rows], dtype=np.float64).reshape(-1, 2)
    wire_ids = [int(r["id"]) for r in rows]
    links: Dict[int, Optional[str]] = {}
    if wire_ids:
        from shared.database.v2.models import Item

        item_ids = [serving_v2.from_wire_id(w) for w in wire_ids]
        for start in range(0, len(item_ids), 2000):
            for item_id, link in (
                session.query(Item.id, Item.link)
                .filter(Item.id.in_(item_ids[start:start + 2000]))
                .all()
            ):
                links[serving_v2.to_wire_id(item_id)] = link
    points: Dict[str, Any] = {
        "coords": coords,
        "object_ids": wire_ids,
        "titles": [r.get("title") for r in rows],
        "links": [links.get(w) for w in wire_ids],
        "sisters": [None] * len(rows),
        "emb": None,
        "emb_coords": None,
    }
    if with_embeddings and wire_ids:
        vectors = serving_v2.item_vectors_by_wire_id(session, dataset.id, wire_ids)
        embedded = [(r, vectors[int(r["id"])]) for r in rows if int(r["id"]) in vectors]
        if embedded:
            try:
                points["emb"] = np.asarray([v for _, v in embedded], dtype=np.float32)
            except ValueError:
                raise ConvergenceError(
                    f"Dataset {dataset.id} has embeddings of inconsistent "
                    "dimensions; recompute them or use mode=density."
                )
            points["emb_coords"] = np.asarray(
                [[r["x"], r["y"]] for r, _ in embedded], dtype=np.float64
            )
    return points


def load_pair_points(
    session: Any, dataset_a: Any, dataset_b: Any, reducer: Any, with_embeddings: bool
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Both sides' points in A's layout, whatever engine each is on:

    - legacy A: B rides A's reducer — a legacy B is materialized as
      ReducedObject rows (the /data addl leg), a v2 B is transformed with
      the reducer model (`serving_v2.legacy_overlay_rows`);
    - v2 A: `reducer` is A's promoted projection; B — v2 or legacy — is
      placed with its model (`serving_v2.overlay_rows`), the same placement
      the comparative overlay draws.
    A placement the serving layer refuses (another embedding space, no
    model) is a ConvergenceError, never a mis-plotted field."""
    import serving_v2

    a_v2, b_v2 = _is_v2(dataset_a), _is_v2(dataset_b)
    try:
        if a_v2:
            rows_a = serving_v2.get_data(session, dataset_a)
            rows_b = serving_v2.overlay_rows(session, dataset_a, dataset_b)
            points_a = _v2_points(session, dataset_a, rows_a, with_embeddings)
            points_b = (
                _v2_points(session, dataset_b, rows_b, with_embeddings)
                if b_v2 else _legacy_rows_points(session, dataset_b, rows_b, with_embeddings)
            )
            return points_a, points_b
        points_a = fetch_points(session, dataset_a.id, reducer.id, with_embeddings)
        if b_v2:
            rows_b = serving_v2.legacy_overlay_rows(session, dataset_a, reducer, dataset_b)
            return points_a, _v2_points(session, dataset_b, rows_b, with_embeddings)
    except serving_v2.OverlaySkipped as exc:
        raise ConvergenceError(
            f"Dataset {dataset_b.id} cannot be placed in dataset {dataset_a.id}'s "
            f"layout: {exc}. Retry with mode=density only if both share an "
            "embedding space."
        )
    ensure_overlay_reduced_objects(session, dataset_b, reducer)
    return points_a, fetch_points(session, dataset_b.id, reducer.id, with_embeddings)


def _legacy_rows_points(session: Any, dataset: Any, rows: List[dict], with_embeddings: bool) -> Dict[str, Any]:
    """`fetch_points` dict for a LEGACY overlay placed in a v2 base's layout
    (rows from `serving_v2.overlay_rows`: object ids + coords)."""
    from shared.database import Object

    object_ids = [int(r["id"]) for r in rows]
    meta: Dict[int, Tuple[Any, Any, Any, Any]] = {}
    for start in range(0, len(object_ids), 2000):
        columns = [Object.id, Object.title, Object.link, Object.sisters]
        if with_embeddings:
            columns.append(Object.embedding)
        for row in session.query(*columns).filter(Object.id.in_(object_ids[start:start + 2000])).all():
            meta[row[0]] = tuple(row[1:]) + ((None,) if not with_embeddings else ())
    coords = np.asarray([[r["x"], r["y"]] for r in rows], dtype=np.float64).reshape(-1, 2)
    points: Dict[str, Any] = {
        "coords": coords,
        "object_ids": object_ids,
        "titles": [meta.get(o, (None, None, None, None))[0] for o in object_ids],
        "links": [meta.get(o, (None, None, None, None))[1] for o in object_ids],
        "sisters": [meta.get(o, (None, None, None, None))[2] for o in object_ids],
        "emb": None,
        "emb_coords": None,
    }
    if with_embeddings:
        embedded = [(r, meta[int(r["id"])][3]) for r in rows if meta.get(int(r["id"]), (0, 0, 0, None))[3]]
        if embedded:
            points["emb"] = np.asarray([e for _, e in embedded], dtype=np.float32)
            points["emb_coords"] = np.asarray([[r["x"], r["y"]] for r, _ in embedded], dtype=np.float64)
    return points


def _v2_metadata_fields(session: Any, dataset_id: int) -> List[dict]:
    import serving_v2
    from shared.database.database import Dataset

    dataset = session.get(Dataset, dataset_id)
    return serving_v2.get_metadata_fields(session, dataset) if dataset is not None else []


def _metadata_table(session: Any, dataset_id: int):
    """Reflect the dataset's dynamic metadata table, or None if it has no
    metadata (same table the metadata endpoint reads)."""
    from sqlalchemy import MetaData, Table
    from sqlalchemy.exc import NoSuchTableError

    try:
        return Table(
            f"metadata-table-{dataset_id}", MetaData(), autoload_with=session.bind
        )
    except NoSuchTableError:
        return None
    except Exception as exc:
        logger.warning(
            f"[convergence] metadata table reflection failed for dataset "
            f"{dataset_id}: {exc}"
        )
        return None


_RESERVED_METADATA_COLUMNS = ("object_id", "dataset_id", "sisters")


def metadata_field_names(session: Any, dataset_id: int) -> List[str]:
    if _is_v2_id(session, dataset_id):
        return [f["name"] for f in _v2_metadata_fields(session, dataset_id)]
    table = _metadata_table(session, dataset_id)
    if table is None:
        return []
    return [
        c.name for c in table.columns if c.name not in _RESERVED_METADATA_COLUMNS
    ]


def fetch_metadata_column(
    session: Any, dataset_id: int, field: str
) -> Dict[int, Any]:
    """object_id → stored value for one metadata column ({} when the table
    or column doesn't exist)."""
    if _is_v2_id(session, dataset_id):
        # v2: item metadata keyed by WIRE id (what the points carry).
        import serving_v2
        from shared.database.v2.models import Item

        out: Dict[int, Any] = {}
        last = 0
        while True:
            rows = (
                session.query(Item.id, Item.item_metadata)
                .filter(Item.dataset_id == dataset_id, Item.lifecycle == "active", Item.id > last)
                .order_by(Item.id)
                .limit(2000)
                .all()
            )
            if not rows:
                return out
            for item_id, meta in rows:
                value = (meta or {}).get(field)
                if value is not None:
                    out[serving_v2.to_wire_id(item_id)] = value
            last = rows[-1][0]
    table = _metadata_table(session, dataset_id)
    if table is None or field not in table.columns:
        return {}
    rows = (
        session.query(table.c["object_id"], table.c[field])
        .filter(table.c[field].isnot(None))
        .all()
    )
    return {row[0]: row[1] for row in rows}


def _is_numeric_value(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def list_numeric_metadata_fields(session: Any, dataset_id: int) -> List[str]:
    """Numeric metadata fields of a dataset, classified exactly like
    `get_metadata_fields_for_dataset` (a field counts as numeric when at
    least one stored value parses as a finite float)."""
    if _is_v2_id(session, dataset_id):
        return [
            f["name"] for f in _v2_metadata_fields(session, dataset_id)
            if f.get("is_numeric")
            and any(_is_numeric_value(v.get("value")) for v in f.get("values") or [])
        ]
    table = _metadata_table(session, dataset_id)
    if table is None:
        return []
    numeric: List[str] = []
    for column in table.columns:
        if column.name in _RESERVED_METADATA_COLUMNS:
            continue
        try:
            rows = (
                session.query(table.c[column.name])
                .filter(table.c[column.name].isnot(None))
                .all()
            )
        except Exception:
            continue
        if any(_is_numeric_value(row[0]) for row in rows):
            numeric.append(column.name)
    return numeric


def resolve_side_weights(
    session: Any,
    dataset: Any,
    points: Dict[str, Any],
    spec: Optional[WeightSpec],
    missing_policy: str,
    side: str,
    warnings: List[str],
) -> None:
    """Attach per-point weights + raw values + dedupe keys to a side's
    `points` dict (addendum A1.3). Validates that the weight field is a
    numeric metadata field of that dataset — 422 (via ConvergenceError) with
    the available numeric fields if not."""
    if spec is None:
        return
    numeric_fields = list_numeric_metadata_fields(session, dataset.id)
    if spec.field not in numeric_fields:
        raise ConvergenceError(
            f"'{spec.field}' is not a numeric metadata field of dataset "
            f"{dataset.id} ({getattr(dataset, 'name', '')!r}). Numeric "
            f"fields: {sorted(numeric_fields)}."
        )
    column = fetch_metadata_column(session, dataset.id, spec.field)
    values = [column.get(oid) for oid in points["object_ids"]]
    weights, raw = compute_point_weights(values, spec, missing_policy)
    if not (~np.isnan(raw)).any():
        warnings.append(
            f"No '{spec.field}' values found on dataset {dataset.id}'s "
            f"points; side {side.upper()} left unweighted."
        )
    points["weights"] = weights
    points["raw_values"] = raw
    if spec.dedupe_field:
        if spec.dedupe_field in metadata_field_names(session, dataset.id):
            dedupe_column = fetch_metadata_column(
                session, dataset.id, spec.dedupe_field
            )
            points["dedupe_values"] = [
                dedupe_column.get(oid) for oid in points["object_ids"]
            ]
        else:
            warnings.append(
                f"Dedupe field '{spec.dedupe_field}' not found on dataset "
                f"{dataset.id}; region totals sum every row."
            )


def expand_preset(
    session: Any,
    dataset_a: Any,
    dataset_b: Any,
    preset: str,
    sides: Tuple[str, ...] = ("a", "b"),
) -> Tuple[Optional[WeightSpec], Optional[WeightSpec], str, List[str]]:
    """Expand a named preset into weight specs (addendum A3). The
    `opportunity` preset weights side B by log10 of its value field and side
    A by a mid-readiness target kernel — DETECTED per dataset, never
    assumed: a side whose flagship field is missing stays unweighted with a
    warning naming the field. Returns (weight_a, weight_b, default_rank_by,
    warnings)."""
    if preset != PRESET_OPPORTUNITY:
        raise ConvergenceError(
            f"Unknown preset {preset!r}; the only preset is "
            f"'{PRESET_OPPORTUNITY}'."
        )
    warnings: List[str] = []
    weight_a: Optional[WeightSpec] = None
    weight_b: Optional[WeightSpec] = None
    if "a" in sides:
        if OPPORTUNITY_READINESS_FIELD in list_numeric_metadata_fields(
            session, dataset_a.id
        ):
            weight_a = WeightSpec(
                field=OPPORTUNITY_READINESS_FIELD,
                transform="linear",
                kernel="target",
                kernel_center=OPPORTUNITY_TARGET_CENTER,
                kernel_width=OPPORTUNITY_TARGET_WIDTH,
            )
        else:
            warnings.append(
                f"Dataset {dataset_a.id} "
                f"({getattr(dataset_a, 'name', '')!r}) has no numeric "
                f"'{OPPORTUNITY_READINESS_FIELD}' field; side A left "
                "unweighted."
            )
    if "b" in sides:
        if OPPORTUNITY_VALUE_FIELD in list_numeric_metadata_fields(
            session, dataset_b.id
        ):
            dedupe = (
                OPPORTUNITY_DEDUPE_FIELD
                if OPPORTUNITY_DEDUPE_FIELD
                in metadata_field_names(session, dataset_b.id)
                else None
            )
            weight_b = WeightSpec(
                field=OPPORTUNITY_VALUE_FIELD,
                transform="log10",
                kernel="none",
                dedupe_field=dedupe,
            )
        else:
            warnings.append(
                f"Dataset {dataset_b.id} "
                f"({getattr(dataset_b, 'name', '')!r}) has no numeric "
                f"'{OPPORTUNITY_VALUE_FIELD}' field; side B left unweighted."
            )
    if weight_a is not None and weight_b is not None:
        rank_by = "value_trl"
    elif weight_b is not None:
        rank_by = "value"
    else:
        rank_by = "score"
    return weight_a, weight_b, rank_by, warnings


def _parse_label_response(raw: str) -> Tuple[str, str]:
    """Best-effort parse of the label LLM's JSON reply."""
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    if not match:
        raise ValueError(f"no JSON object in label response: {raw!r}")
    parsed = json.loads(match.group(0))
    label = str(parsed.get("label") or "").strip()
    synthesis = str(parsed.get("synthesis") or "").strip()
    if not label:
        raise ValueError("label response missing 'label'")
    return label, synthesis


def _stats_prompt_lines(
    side: str, name: str, stats: Optional[Dict[str, Any]]
) -> str:
    """Render a side's region stats for the label prompt (addendum A2), so
    labels can read like '… (~$1.2B/yr at stake, median TRL 4)'."""
    if not stats:
        return ""
    parts = [
        f"{key.replace('_', ' ')} = {value:g}"
        for key, value in stats.items()
        if key != "count" and isinstance(value, (int, float))
    ]
    if not parts:
        return ""
    return (
        f"\nAggregate stats for dataset {side} ({name!r}) members of this "
        f"region: {'; '.join(parts)} (numeric metadata — treat magnitudes "
        "as order-of-magnitude estimates)."
    )


def default_label_fn(
    mode: str,
    dataset_a_name: str,
    dataset_b_name: str,
    titles_a: List[str],
    titles_b: List[str],
    stats_a: Optional[Dict[str, Any]] = None,
    stats_b: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """One chat-provider call naming what converges in a region (spec §2.3).
    Raises on failure — build_payload catches and falls back."""
    from shared.ai_client import get_chat_completion_response, get_chat_model

    if mode == "gap":
        task = (
            "This map region is DENSE in dataset A but has little or no "
            "coverage from dataset B — a white-space / unmet-demand zone. "
            "Name the theme of the A items that B does not address."
        )
    else:
        task = (
            "This map region is where the two datasets converge — their "
            "items co-locate and are semantically aligned. Name what "
            "converges there (e.g. \"Predictive maintenance ⇄ time-series "
            "anomaly detection research\")."
        )
    prompt = (
        "Two datasets are overlaid on one semantic map.\n"
        f"Dataset A: {dataset_a_name!r} — items nearest this region:\n"
        + "\n".join(f"- {t}" for t in titles_a if t)
        + f"\nDataset B: {dataset_b_name!r} — items nearest this region:\n"
        + "\n".join(f"- {t}" for t in titles_b if t)
        + _stats_prompt_lines("A", dataset_a_name, stats_a)
        + _stats_prompt_lines("B", dataset_b_name, stats_b)
        + f"\n\n{task}\n"
        'Respond with ONLY a JSON object: {"label": "<3-8 word region name>", '
        '"synthesis": "<one sentence on what these items have in common and '
        'why the pairing matters — mention the aggregate stats when they '
        'are notable>"}'
    )
    response = get_chat_completion_response(
        model=get_chat_model(),
        messages=[{"role": "user", "content": prompt}],
        max_tokens=200,
        temperature=0.2,
    )
    return _parse_label_response(response)


def convergence_cache_key(
    primary_id: int,
    secondary_id: int,
    reducer_id: int,
    params: ConvergenceParams,
    stamp: Optional[str] = None,
) -> str:
    """`stamp` versions the artifact for sides whose points change without a
    new reducer (a live v2 dataset syncing items): legacy pairs keep the
    historical key."""
    salt = f"_{stamp}" if stamp else ""
    return (
        f"convergence/{primary_id}_{secondary_id}_{reducer_id}{salt}_"
        f"{params.signature()}.json"
    )


def _pair_stamp(session: Any, dataset_a: Any, dataset_b: Any) -> Optional[str]:
    import serving_v2

    parts = []
    for side, dataset in (("a", dataset_a), ("b", dataset_b)):
        if _is_v2(dataset):
            parts.append(f"{side}{serving_v2.content_stamp(session, dataset.id)}")
    return "-".join(parts) or None


def get_or_compute_convergence(
    session: Any,
    dataset_a: Any,
    dataset_b: Any,
    reducer: Any,
    params: ConvergenceParams,
    force: bool = False,
    label_fn: Optional[LabelFn] = None,
    warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Cache-backed convergence computation for a dataset pair sharing
    `reducer`'s space. Guards (mode validity, embedding-model compatibility,
    weight-field validity) raise ConvergenceError. Follows the object-storage
    artifact pattern of reducers/atlases: file_exists → get_file → else
    compute → upload_file. Embeddings and coords are immutable per processed
    dataset version, so the artifact needs no TTL; `force=True` bypasses and
    rewrites it. `warnings` (e.g. from preset expansion) are baked into the
    payload — they're deterministic per (pair, params), so caching them is
    consistent."""
    from shared.storage.operations import file_exists, get_file, upload_file

    params.validate()
    check_embedding_compatibility(dataset_a, dataset_b, params.mode, session)
    cache_key = convergence_cache_key(
        dataset_a.id, dataset_b.id, reducer.id, params,
        stamp=_pair_stamp(session, dataset_a, dataset_b),
    )
    if not force:
        try:
            if file_exists(cache_key):
                cached = get_file(cache_key)
                if cached:
                    return json.loads(cached)
        except Exception as exc:  # cache read failure → recompute
            logger.warning(f"[convergence] cache read failed for {cache_key}: {exc}")

    # B rides A's layout — a legacy reducer or a v2 promoted projection
    # (materialized / placed on first use, the same leg as /data's addl
    # overlays).
    with_embeddings = params.mode == "convergence"
    points_a, points_b = load_pair_points(
        session, dataset_a, dataset_b, reducer, with_embeddings
    )
    if len(points_a["coords"]) == 0:
        raise ConvergenceError(
            f"Dataset {dataset_a.id} has no projected points for reducer "
            f"{reducer.id}; reprocess it first."
        )
    if len(points_b["coords"]) == 0:
        raise ConvergenceError(
            f"Dataset {dataset_b.id} has no projected points for reducer "
            f"{reducer.id}; reprocess it first."
        )

    # Addendum A1: per-side density weights from numeric metadata fields
    # (validates the fields; attaches weights/raw_values/dedupe_values).
    warnings = list(warnings or [])
    resolve_side_weights(
        session, dataset_a, points_a, params.weight_a,
        params.missing_policy, "a", warnings,
    )
    resolve_side_weights(
        session, dataset_b, points_b, params.weight_b,
        params.missing_policy, "b", warnings,
    )

    field, bounds = compute_convergence_field(
        points_a["coords"], points_b["coords"], params,
        emb_a=points_a["emb"], emb_b=points_b["emb"],
        emb_coords_a=points_a["emb_coords"], emb_coords_b=points_b["emb_coords"],
        weights_a=points_a.get("weights"), weights_b=points_b.get("weights"),
    )
    payload = build_payload(
        dataset_a.id, dataset_b.id, reducer.id, params, field, bounds,
        points_a, points_b,
        getattr(dataset_a, "name", f"dataset {dataset_a.id}") or f"dataset {dataset_a.id}",
        getattr(dataset_b, "name", f"dataset {dataset_b.id}") or f"dataset {dataset_b.id}",
        cache_key,
        label_fn=label_fn if params.include_labels else None,
        warnings=warnings,
    )
    try:
        upload_file(json.dumps(payload), cache_key, "application/json")
    except Exception as exc:  # cache write failure → still serve the result
        logger.warning(f"[convergence] cache write failed for {cache_key}: {exc}")
    return payload
