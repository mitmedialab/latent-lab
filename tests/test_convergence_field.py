"""Pure-function tests for the Convergence Lens field (spec §6.1).

Covers: overlapping aligned blobs score high at the overlap; disjoint blobs
are ~0 everywhere; 2D-co-located but high-dim-orthogonal blobs score high in
density mode but ~0 in convergence mode (the key affinity-term correctness
test); gap mode highlights A-only mass; dataset-size imbalance does not wash
the smaller dataset out; the affinity sample cap keeps working.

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
    """convergence.py imports shared.utils.logging at module scope. Use the
    real module when the environment can import it; otherwise install a
    minimal stub (only for missing names — never clobbering real modules),
    mirroring test_format_citations.py's _ensure pattern."""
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
    compute_bounds,
    compute_convergence_field,
)


def _blob(n: int, cx: float, cy: float, std: float = 1.0, seed: int = 7):
    rng = np.random.default_rng(seed)
    return rng.normal((cx, cy), std, size=(n, 2))


def _embeddings(n: int, axis: int, dims: int = 8, seed: int = 11):
    """Unit vectors clustered around basis vector `axis` (tiny noise keeps
    cosines within ~0.99 of 1 inside the group)."""
    rng = np.random.default_rng(seed)
    emb = rng.normal(0, 0.02, size=(n, dims))
    emb[:, axis] += 1.0
    return emb


def _cell_center(bounds, grid, row, col):
    xmin, ymin, xmax, ymax = bounds
    return (
        xmin + (col + 0.5) * (xmax - xmin) / grid,
        ymin + (row + 0.5) * (ymax - ymin) / grid,
    )


def _peak_cell(field):
    return np.unravel_index(np.argmax(field), field.shape)


GRID = 64


def _params(mode: str, **kw) -> ConvergenceParams:
    return ConvergenceParams(mode=mode, grid=GRID, **kw)


# ---------------------------------------------------------------------------
# Overlap / disjoint
# ---------------------------------------------------------------------------

def test_overlapping_aligned_blobs_peak_at_overlap():
    coords_a = _blob(800, 0, 0, seed=1)
    coords_b = _blob(700, 0, 0, seed=2)
    emb_a = _embeddings(800, axis=0, seed=3)
    emb_b = _embeddings(700, axis=0, seed=4)
    field, bounds = compute_convergence_field(
        coords_a, coords_b, _params("convergence"), emb_a=emb_a, emb_b=emb_b
    )
    assert field.shape == (GRID, GRID)
    assert field.max() == pytest.approx(1.0)
    row, col = _peak_cell(field)
    x, y = _cell_center(bounds, GRID, row, col)
    # The peak sits on the shared blob center (cells are ~0.2 wide here).
    assert abs(x) < 1.0 and abs(y) < 1.0
    # Far corner is empty.
    assert field[0, 0] == 0.0


def test_disjoint_blobs_are_zero_everywhere():
    coords_a = _blob(500, 0, 0, std=0.5, seed=1)
    coords_b = _blob(500, 50, 50, std=0.5, seed=2)
    emb_a = _embeddings(500, axis=0)
    emb_b = _embeddings(500, axis=0)
    for mode in ("convergence", "density"):
        field, _ = compute_convergence_field(
            coords_a, coords_b, _params(mode), emb_a=emb_a, emb_b=emb_b
        )
        assert field.max() == 0.0, f"mode={mode} should be ~0 everywhere"


# ---------------------------------------------------------------------------
# The anti-artifact affinity term
# ---------------------------------------------------------------------------

def test_2d_close_but_orthogonal_embeddings_kill_convergence_not_density():
    """UMAP can co-locate unrelated clusters; the affinity term must tell
    them apart. Same 2D blob, orthogonal embedding directions → density mode
    sees a hotspot, convergence mode sees nothing."""
    coords_a = _blob(600, 0, 0, seed=5)
    coords_b = _blob(600, 0, 0, seed=6)
    emb_a = _embeddings(600, axis=0)  # ⟂ to axis=1 → cosine ≈ 0
    emb_b = _embeddings(600, axis=1)

    density_field, _ = compute_convergence_field(
        coords_a, coords_b, _params("density")
    )
    assert density_field.max() == pytest.approx(1.0)

    convergence_field, _ = compute_convergence_field(
        coords_a, coords_b, _params("convergence"), emb_a=emb_a, emb_b=emb_b
    )
    # cosine ≈ 0 < a_lo=0.5 → affinity weight clips to 0 → empty field.
    assert convergence_field.max() == 0.0


def test_affinity_rescale_window_admits_aligned_pairs():
    """Aligned embeddings (cosine ≈ 1 > a_hi) get full weight — the same
    geometry as the orthogonal test, so the field must light up."""
    coords_a = _blob(600, 0, 0, seed=5)
    coords_b = _blob(600, 0, 0, seed=6)
    emb_a = _embeddings(600, axis=2)
    emb_b = _embeddings(600, axis=2)
    field, _ = compute_convergence_field(
        coords_a, coords_b, _params("convergence"), emb_a=emb_a, emb_b=emb_b
    )
    assert field.max() == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Gap mode
# ---------------------------------------------------------------------------

def test_gap_mode_highlights_a_only_mass():
    # A covers two regions; B only covers one of them.
    coords_a = np.concatenate([_blob(400, 0, 0, seed=1), _blob(400, 10, 10, seed=2)])
    coords_b = _blob(400, 10, 10, seed=3)
    field, bounds = compute_convergence_field(coords_a, coords_b, _params("gap"))
    row, col = _peak_cell(field)
    x, y = _cell_center(bounds, GRID, row, col)
    # Peak on the A-only blob at (0,0)…
    assert abs(x) < 1.5 and abs(y) < 1.5
    # …and the B-covered blob is strongly suppressed relative to it.
    xmin, ymin, xmax, ymax = bounds
    col_b = int((10 - xmin) / (xmax - xmin) * GRID)
    row_b = int((10 - ymin) / (ymax - ymin) * GRID)
    assert field[row_b, col_b] < 0.35


def test_gap_mode_needs_no_embeddings():
    coords_a = _blob(300, 0, 0)
    coords_b = _blob(300, 5, 5)
    field, _ = compute_convergence_field(coords_a, coords_b, _params("gap"))
    assert field.max() == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Size imbalance + sampling cap
# ---------------------------------------------------------------------------

def test_size_imbalance_invariance():
    """A 20k-row dataset overlaid with a 400-row dataset (same blob centers)
    must produce nearly the same field as a balanced pair — per-dataset
    density normalization is what guarantees it."""
    centers = [(0, 0), (8, 8)]
    def make(n_per_blob, seed):
        return np.concatenate(
            [_blob(n_per_blob, cx, cy, seed=seed + i) for i, (cx, cy) in enumerate(centers)]
        )

    big_a, small_b = make(10_000, 1), make(200, 20)
    even_a, even_b = make(1_000, 40), make(1_000, 60)

    field_imbalanced, _ = compute_convergence_field(big_a, small_b, _params("density"))
    field_even, _ = compute_convergence_field(even_a, even_b, _params("density"))

    corr = np.corrcoef(field_imbalanced.flatten(), field_even.flatten())[0, 1]
    assert corr > 0.95


def test_affinity_sample_cap_still_finds_overlap():
    coords_a = _blob(500, 0, 0, seed=1)
    coords_b = _blob(500, 0, 0, seed=2)
    emb_a = _embeddings(500, axis=0)
    emb_b = _embeddings(500, axis=0)
    field, _ = compute_convergence_field(
        coords_a, coords_b,
        _params("convergence", affinity_sample_cap=100),
        emb_a=emb_a, emb_b=emb_b,
    )
    assert field.max() == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Bounds + guards
# ---------------------------------------------------------------------------

def test_bounds_are_padded_union():
    bounds = compute_bounds(np.array([[0.0, 0.0]]), np.array([[10.0, 20.0]]))
    xmin, ymin, xmax, ymax = bounds
    assert xmin == pytest.approx(-0.5) and xmax == pytest.approx(10.5)
    assert ymin == pytest.approx(-1.0) and ymax == pytest.approx(21.0)


def test_degenerate_bounds_get_widened():
    pts = np.array([[3.0, 4.0], [3.0, 4.0]])
    xmin, ymin, xmax, ymax = compute_bounds(pts, pts)
    assert xmax > xmin and ymax > ymin


def test_invalid_mode_rejected():
    with pytest.raises(ConvergenceError):
        compute_convergence_field(
            _blob(10, 0, 0), _blob(10, 0, 0), ConvergenceParams(mode="nope")
        )


def test_convergence_mode_requires_embeddings():
    with pytest.raises(ConvergenceError):
        compute_convergence_field(
            _blob(10, 0, 0), _blob(10, 0, 0), _params("convergence")
        )


def test_mismatched_embedding_dims_rejected():
    with pytest.raises(ConvergenceError):
        compute_convergence_field(
            _blob(10, 0, 0), _blob(10, 0, 0), _params("convergence"),
            emb_a=_embeddings(10, axis=0, dims=8),
            emb_b=_embeddings(10, axis=0, dims=16),
        )


def test_empty_dataset_rejected():
    with pytest.raises(ConvergenceError):
        compute_convergence_field(
            np.zeros((0, 2)), _blob(10, 0, 0), _params("density")
        )


def test_params_signature_is_stable_and_param_sensitive():
    p1 = ConvergenceParams()
    p2 = ConvergenceParams()
    p3 = ConvergenceParams(mode="gap")
    assert p1.signature() == p2.signature()
    assert p1.signature() != p3.signature()
    assert len(p1.signature()) == 10
