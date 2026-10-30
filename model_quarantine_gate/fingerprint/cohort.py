"""Peer-cohort comparison: robust z-scores per layer, and a k-NN cohort
distance score, over the weight-statistics profiles from weight_stats.py.

Robust (median/MAD) rather than mean/std because the cohort is small and
one tampered or unusual peer should not drag the "normal" estimate
toward itself.
"""

from __future__ import annotations

import numpy as np

from .weight_stats import checkpoint_profile, profile_to_vector

# 1.4826 scales MAD to be a consistent estimator of std under normality.
_MAD_SCALE = 1.4826
# A z-score threshold of ~3.5 is the common robust-outlier rule of thumb
# (Iglewicz & Hoaglin). Flagging is intentionally sensitive for this gate --
# a false positive costs a re-check; a false negative lets a tampered model
# through.
DEFAULT_Z_THRESHOLD = 3.5


def build_cohort_profiles(paths: list[str]) -> dict[str, dict[str, dict[str, float]]]:
    return {path: checkpoint_profile(path) for path in paths}


def cohort_robust_stats(
    cohort_profiles: dict[str, dict[str, dict[str, float]]],
) -> dict[str, dict[str, tuple[float, float, float]]]:
    """For each (layer, stat), returns (median, mad, std) across the
    cohort. ``std`` is carried alongside the median/MAD purely as a
    fallback scale -- see robust_z_scores -- not as the primary estimator."""
    layers: set[str] = set()
    for profile in cohort_profiles.values():
        layers.update(profile.keys())

    result: dict[str, dict[str, tuple[float, float, float]]] = {}
    for layer in layers:
        stat_names: set[str] = set()
        for profile in cohort_profiles.values():
            if layer in profile:
                stat_names.update(profile[layer].keys())

        result[layer] = {}
        for stat in stat_names:
            values = np.array(
                [profile[layer][stat] for profile in cohort_profiles.values() if layer in profile],
                dtype=np.float64,
            )
            median = float(np.median(values))
            mad = float(np.median(np.abs(values - median)))
            std = float(values.std())
            result[layer][stat] = (median, mad, std)
    return result


def robust_z_scores(
    profile: dict[str, dict[str, float]],
    cohort_stats: dict[str, dict[str, tuple[float, float, float]]],
) -> dict[str, dict[str, float]]:
    """z = (value - median) / scale, per (layer, stat) present in both the
    candidate profile and the cohort baseline. scale is MAD * 1.4826
    normally. Some stats (e.g. near_zero_frac) are usually identical
    across an entire clean cohort (MAD == 0) but still have real, small,
    non-anomalous spread -- e.g. one weight landing near zero by chance
    in a cohort member. Falling back to the cohort's plain std in that
    case (and only treating the stat as truly degenerate, any deviation
    maximally anomalous, when std is *also* exactly 0) avoids manufacturing
    an infinite z-score out of that ordinary noise."""
    z_scores: dict[str, dict[str, float]] = {}
    for layer, stats in profile.items():
        if layer not in cohort_stats:
            continue
        z_scores[layer] = {}
        for stat, value in stats.items():
            if stat not in cohort_stats[layer]:
                continue
            median, mad, std = cohort_stats[layer][stat]
            scale = mad * _MAD_SCALE
            if scale == 0:
                scale = std
            if scale == 0:
                z_scores[layer][stat] = 0.0 if value == median else float("inf")
            else:
                z_scores[layer][stat] = (value - median) / scale
    return z_scores


def flag_layers(
    z_scores: dict[str, dict[str, float]], threshold: float = DEFAULT_Z_THRESHOLD
) -> list[tuple[str, str, float]]:
    """Returns (layer, stat, z) triples where |z| exceeds the threshold,
    sorted by |z| descending."""
    flagged = [
        (layer, stat, z)
        for layer, stats in z_scores.items()
        for stat, z in stats.items()
        if abs(z) > threshold
    ]
    flagged.sort(key=lambda t: abs(t[2]), reverse=True)
    return flagged


def cohort_distance(
    candidate_profile: dict[str, dict[str, float]],
    cohort_profiles: dict[str, dict[str, dict[str, float]]],
    k: int = 3,
) -> float:
    """Mean Euclidean distance to the k nearest cohort members, over
    z-score-normalized profile vectors (so no single raw-magnitude stat
    dominates). Doubles as the simple k-NN anomaly score from the full
    proposal's scoring section; Isolation Forest is left for a later
    week if the cohort grows large enough to need it."""
    cohort_stats = cohort_robust_stats(cohort_profiles)

    def normalized_vector(profile: dict[str, dict[str, float]]) -> np.ndarray:
        z = robust_z_scores(profile, cohort_stats)
        _, vec = profile_to_vector(z)
        return np.nan_to_num(vec, nan=0.0, posinf=1e6, neginf=-1e6)

    candidate_vec = normalized_vector(candidate_profile)
    peer_vecs = [normalized_vector(p) for p in cohort_profiles.values()]

    distances = sorted(float(np.linalg.norm(candidate_vec - v)) for v in peer_vecs)
    k = min(k, len(distances))
    return float(np.mean(distances[:k])) if k > 0 else 0.0
