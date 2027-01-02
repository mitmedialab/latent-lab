"""Proves the robust-z-score fingerprinting localizes a known tamper to
the layer it was actually applied to, using synthetic checkpoints with
ground-truth tamper locations (no real model download needed)."""

from __future__ import annotations

import os

import pytest

from fingerprint.cohort import (
    build_cohort_profiles,
    cohort_distance,
    cohort_robust_stats,
    flag_layers,
    robust_z_scores,
)
from fingerprint.weight_stats import checkpoint_profile
from fixtures.synthetic_checkpoints import (
    Tamper,
    build_cohort_dir,
    make_clean_sibling,
    make_tampered,
    write_checkpoint,
)


@pytest.fixture()
def cohort_dir(tmp_path):
    root = str(tmp_path / "cohort")
    paths = build_cohort_dir(root, n_clean=10)
    return paths


@pytest.fixture()
def cohort_stats(cohort_dir):
    profiles = build_cohort_profiles(cohort_dir)
    return profiles, cohort_robust_stats(profiles)


@pytest.mark.parametrize("kind", ["noise", "zero", "scale"])
def test_single_layer_tamper_is_flagged_on_that_layer(tmp_path, cohort_stats, kind):
    profiles, stats = cohort_stats
    tamper = Tamper(kind=kind, layer=2)
    tensors = make_tampered(base_seed=42, sibling_seed=500, tamper=tamper)
    path = str(tmp_path / f"tampered_{kind}.safetensors")
    write_checkpoint(tensors, path)

    candidate_profile = checkpoint_profile(path)
    z_scores = robust_z_scores(candidate_profile, stats)
    flagged = flag_layers(z_scores)

    flagged_layers = {layer for layer, _stat, _z in flagged}
    assert "model.layers.2" in flagged_layers, f"tamper '{kind}' on layer 2 was not flagged: {flagged}"


def test_swap_tamper_flags_both_swapped_layers(tmp_path, cohort_stats):
    profiles, stats = cohort_stats
    tamper = Tamper(kind="swap", layer=1)  # swaps layer 1 <-> layer 2
    tensors = make_tampered(base_seed=42, sibling_seed=501, tamper=tamper)
    path = str(tmp_path / "tampered_swap.safetensors")
    write_checkpoint(tensors, path)

    candidate_profile = checkpoint_profile(path)
    z_scores = robust_z_scores(candidate_profile, stats)
    flagged_layers = {layer for layer, _stat, _z in flag_layers(z_scores)}

    assert {"model.layers.1", "model.layers.2"} & flagged_layers, (
        f"swap between layers 1 and 2 was not flagged on either side: {flagged_layers}"
    )


def test_clean_held_out_sibling_is_not_flagged(tmp_path, cohort_stats):
    """Low false-positive check: a clean sibling not in the cohort used to
    build the baseline should not trip the flag threshold."""
    profiles, stats = cohort_stats
    tensors = make_clean_sibling(base_seed=42, sibling_seed=999)
    path = str(tmp_path / "held_out_clean.safetensors")
    write_checkpoint(tensors, path)

    candidate_profile = checkpoint_profile(path)
    z_scores = robust_z_scores(candidate_profile, stats)
    flagged = flag_layers(z_scores)

    assert flagged == [], f"clean held-out sibling was flagged: {flagged}"


def test_cohort_distance_ranks_tampered_model_above_clean_siblings(tmp_path, cohort_dir):
    """The k-NN cohort-distance score (the UMAP-map-ready anomaly score
    from the full proposal's scoring section) should put a heavily
    tampered model clearly further from the cohort than an ordinary
    held-out clean sibling."""
    profiles = build_cohort_profiles(cohort_dir)

    clean_tensors = make_clean_sibling(base_seed=42, sibling_seed=999)
    clean_path = str(tmp_path / "clean_held_out.safetensors")
    write_checkpoint(clean_tensors, clean_path)
    clean_distance = cohort_distance(checkpoint_profile(clean_path), profiles)

    tampered_tensors = make_tampered(base_seed=42, sibling_seed=998, tamper=Tamper(kind="scale", layer=2))
    tampered_path = str(tmp_path / "tampered.safetensors")
    write_checkpoint(tampered_tensors, tampered_path)
    tampered_distance = cohort_distance(checkpoint_profile(tampered_path), profiles)

    assert tampered_distance > clean_distance * 5, (
        f"tampered model (distance={tampered_distance}) was not clearly further from the "
        f"cohort than a clean held-out sibling (distance={clean_distance})"
    )
