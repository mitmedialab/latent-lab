"""Per-tensor / per-layer weight statistics, read-only.

Never loads a tensor through a framework that could execute arbitrary
code (e.g. torch.load on a pickle) -- this only ever reads safetensors
tensors (a fixed binary layout, no code execution possible) via numpy.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from safetensors import safe_open

# Stat names produced per tensor/layer -- shared constant so cohort.py and
# the tests agree on what a "profile" contains.
SCALAR_STATS = ("mean", "std", "min", "max", "kurtosis", "near_zero_frac")
NUM_SINGULAR_VALUES = 3


def layer_name_from_tensor(tensor_name: str) -> str:
    """Maps a tensor name to its layer bucket, e.g. 'model.layers.0.weight'
    -> 'model.layers.0'. Tensors with no recognized weight/bias suffix are
    their own layer bucket (e.g. a standalone embedding tensor)."""
    parts = tensor_name.rsplit(".", 1)
    if len(parts) == 2 and parts[1] in ("weight", "bias"):
        return parts[0]
    return tensor_name


def tensor_stats(arr: np.ndarray) -> dict[str, float]:
    """Mean/std/min/max/kurtosis/near-zero-fraction, plus top singular
    values for 2D tensors (empty for anything else)."""
    flat = arr.astype(np.float64).ravel()
    std = float(flat.std())
    mean = float(flat.mean())

    if std > 0:
        kurtosis = float(np.mean(((flat - mean) / std) ** 4) - 3.0)
    else:
        kurtosis = 0.0

    near_zero_frac = float(np.mean(np.abs(flat) < 1e-6))

    stats: dict[str, float] = {
        "mean": mean,
        "std": std,
        "min": float(flat.min()),
        "max": float(flat.max()),
        "kurtosis": kurtosis,
        "near_zero_frac": near_zero_frac,
    }

    if arr.ndim == 2:
        # SVD on small matrices is cheap; this is CPU-only by design (no
        # model this size needs a GPU to fingerprint).
        singular_values = np.linalg.svd(arr.astype(np.float64), compute_uv=False)
        for i in range(NUM_SINGULAR_VALUES):
            stats[f"sv_{i}"] = float(singular_values[i]) if i < len(singular_values) else 0.0

    return stats


def checkpoint_profile(path: str) -> dict[str, dict[str, float]]:
    """Builds a {layer_name: {stat_name: value}} profile for a safetensors
    checkpoint. Assumes one tensor per layer bucket (true for this
    project's synthetic fixtures); a real multi-tensor-per-layer model
    would need the stats merged, which is out of scope for this slice."""
    profile: dict[str, dict[str, float]] = {}
    with safe_open(path, framework="numpy") as f:
        for name in f.keys():
            arr = f.get_tensor(name)
            layer = layer_name_from_tensor(name)
            if layer in profile:
                raise ValueError(
                    f"multiple tensors map to layer '{layer}' in {path}; "
                    "checkpoint_profile assumes one tensor per layer"
                )
            profile[layer] = tensor_stats(arr)
    return profile


def profile_to_vector(profile: dict[str, dict[str, float]]) -> tuple[list[str], np.ndarray]:
    """Flattens a profile into a single vector plus the (layer, stat) keys
    it corresponds to, in a stable order -- for cohort distance scoring."""
    keys: list[str] = []
    values: list[float] = []
    for layer in sorted(profile.keys()):
        for stat in sorted(profile[layer].keys()):
            keys.append(f"{layer}::{stat}")
            values.append(profile[layer][stat])
    return keys, np.array(values, dtype=np.float64)
