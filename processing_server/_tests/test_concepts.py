"""Unit tests for processing_server/utils/concepts.py.

Covers spec test-plan items 1–8 (algorithmic primitives only — no DB, no
network, no AI client). Run with::

    pytest processing_server/_tests/test_concepts.py -v
"""

from __future__ import annotations

import numpy as np
import pytest

from utils.concepts import (
    ConceptModelMismatchError,
    amplify_embeddings,
    apply_procrustes,
    check_model_match,
    derive_direction,
    deserialize_procrustes,
    procrustes_align,
    serialize_procrustes,
)


# ──────────────────────────────────────────────────────────────────────────
#  derive_direction
# ──────────────────────────────────────────────────────────────────────────


def test_derive_direction_returns_expected_centroid():
    """#1: with synthetic embeddings + a description vector whose nearest
    items form a known centroid, the returned direction matches the expected
    unit vector within epsilon."""
    rng = np.random.default_rng(42)

    description = np.array([1.0, 0.0, 0.0])  # points along x-axis

    # 5 "concept" exemplars near +x, 5 distractors near -x
    on_axis = np.array([
        [10.0, 0.1, 0.0],
        [9.5, -0.1, 0.05],
        [10.2, 0.0, -0.05],
        [9.8, 0.05, 0.0],
        [10.1, 0.0, 0.1],
    ])
    off_axis = np.array([
        [-10.0, 0.0, 0.0],
        [-9.5, 0.1, -0.05],
        [-10.2, 0.0, 0.0],
        [0.0, 10.0, 0.0],
        [0.0, -10.0, 0.0],
    ])
    embeddings = np.vstack([on_axis, off_axis])
    object_ids = list(range(10))

    direction, exemplar_ids = derive_direction(
        description, embeddings, object_ids, exemplar_count=5
    )

    # The 5 nearest-by-cosine to +x are the on-axis embeddings (ids 0..4)
    assert sorted(exemplar_ids) == [0, 1, 2, 3, 4]

    # Direction should point along +x
    expected = np.array([1.0, 0.0, 0.0])
    assert direction[0] > 0.99
    assert np.allclose(direction[1:], 0.0, atol=0.05)


def test_derive_direction_is_unit_norm():
    """#2: ‖direction‖ ≈ 1."""
    rng = np.random.default_rng(0)
    description = rng.standard_normal(16)
    embeddings = rng.standard_normal((50, 16))
    object_ids = list(range(50))

    direction, _ = derive_direction(description, embeddings, object_ids, exemplar_count=10)

    assert np.isclose(np.linalg.norm(direction), 1.0, atol=1e-9)


def test_derive_direction_caps_exemplar_count_at_n():
    """If exemplar_count > N, all objects are used; no error."""
    rng = np.random.default_rng(1)
    description = rng.standard_normal(8)
    embeddings = rng.standard_normal((4, 8))
    object_ids = [10, 20, 30, 40]

    direction, exemplar_ids = derive_direction(
        description, embeddings, object_ids, exemplar_count=999
    )
    assert len(exemplar_ids) == 4
    assert sorted(exemplar_ids) == [10, 20, 30, 40]
    assert np.isclose(np.linalg.norm(direction), 1.0)


def test_derive_direction_rejects_dim_mismatch():
    description = np.ones(5)
    embeddings = np.ones((3, 7))
    with pytest.raises(ValueError, match="dim mismatch"):
        derive_direction(description, embeddings, [1, 2, 3])


def test_derive_direction_rejects_zero_norm_description():
    description = np.zeros(4)
    embeddings = np.ones((3, 4))
    with pytest.raises(ValueError, match="near-zero norm"):
        derive_direction(description, embeddings, [1, 2, 3])


# ──────────────────────────────────────────────────────────────────────────
#  check_model_match
# ──────────────────────────────────────────────────────────────────────────


def test_check_model_match_raises_on_mismatch():
    """#3."""
    settings = {"embedding_model": "text-embedding-ada-002"}
    with pytest.raises(ConceptModelMismatchError) as exc:
        check_model_match(settings, "nomic-embed-text", dataset_name="my_dataset")
    msg = str(exc.value)
    assert "text-embedding-ada-002" in msg
    assert "nomic-embed-text" in msg
    assert "my_dataset" in msg


def test_check_model_match_returns_clean_on_match():
    """#4."""
    settings = {"embedding_model": "nomic-embed-text"}
    # Should not raise
    check_model_match(settings, "nomic-embed-text")


def test_check_model_match_lenient_on_legacy_dataset():
    """Datasets without the snapshot key (pre-feature) are accepted leniently."""
    check_model_match({}, "any-model")
    check_model_match(None, "any-model")
    check_model_match({"other_key": "x"}, "any-model")


# ──────────────────────────────────────────────────────────────────────────
#  amplify_embeddings
# ──────────────────────────────────────────────────────────────────────────


def test_amplify_k_zero_returns_input_bitidentical():
    """#5: k=0 yields E unchanged."""
    rng = np.random.default_rng(7)
    E = rng.standard_normal((20, 16))
    d = rng.standard_normal(16)
    d = d / np.linalg.norm(d)

    out = amplify_embeddings(E, d, k=0.0)
    assert out is not E  # must be a copy
    assert np.array_equal(out, E)


def test_amplify_k_one_doubles_projection_along_direction():
    """#6: at k=1, projection of E_k onto d̂ is 2× the projection of E onto d̂."""
    rng = np.random.default_rng(8)
    E = rng.standard_normal((30, 16))
    d = rng.standard_normal(16)
    d = d / np.linalg.norm(d)

    E_k = amplify_embeddings(E, d, k=1.0)

    proj_orig = E @ d
    proj_amp = E_k @ d
    assert np.allclose(proj_amp, 2.0 * proj_orig, atol=1e-9)

    # Component orthogonal to d̂ should be unchanged
    E_perp = E - np.outer(E @ d, d)
    Ek_perp = E_k - np.outer(E_k @ d, d)
    assert np.allclose(Ek_perp, E_perp, atol=1e-9)


def test_amplify_k_negative_one_removes_component():
    """k=-1 zeroes out the projection along d̂."""
    rng = np.random.default_rng(9)
    E = rng.standard_normal((30, 8))
    d = rng.standard_normal(8)
    d = d / np.linalg.norm(d)

    E_neg = amplify_embeddings(E, d, k=-1.0)
    proj = E_neg @ d
    assert np.allclose(proj, 0.0, atol=1e-9)


def test_amplify_rejects_dim_mismatch():
    E = np.ones((4, 8))
    d = np.ones(5)
    with pytest.raises(ValueError, match="dim mismatch"):
        amplify_embeddings(E, d, k=1.0)


# ──────────────────────────────────────────────────────────────────────────
#  procrustes_align / apply_procrustes
# ──────────────────────────────────────────────────────────────────────────


def _random_rotation_2d(rng: np.random.Generator) -> np.ndarray:
    theta = rng.uniform(-np.pi, np.pi)
    c, s = np.cos(theta), np.sin(theta)
    return np.array([[c, -s], [s, c]])


def test_procrustes_recovers_known_rotation_scale_translation():
    """#7: when target is a known rotation+scale+translation of source,
    procrustes_align recovers the transform within epsilon."""
    rng = np.random.default_rng(123)
    source = rng.standard_normal((50, 2))
    R0 = _random_rotation_2d(rng)
    s0 = 1.7
    t0 = np.array([3.5, -2.1])
    target = s0 * (source @ R0) + t0

    R, s, t = procrustes_align(source, target)

    # Recovered transform should reproduce target
    reconstructed = apply_procrustes(source, R, s, t)
    assert np.allclose(reconstructed, target, atol=1e-9)
    # Scale should match
    assert np.isclose(s, s0, atol=1e-9)


def test_procrustes_identity_when_target_equals_source():
    """When target = source, recovered transform is identity."""
    rng = np.random.default_rng(55)
    source = rng.standard_normal((30, 2))

    R, s, t = procrustes_align(source, source)

    assert np.isclose(s, 1.0, atol=1e-9)
    assert np.allclose(R, np.eye(2), atol=1e-9)
    assert np.allclose(t, 0.0, atol=1e-9)


def test_procrustes_apply_yields_target_within_epsilon():
    """#8: applying the recovered transform to source matches target."""
    rng = np.random.default_rng(456)
    source = rng.standard_normal((100, 2))
    # Rotation + reflection (det = -1) + scale + translation
    R0 = np.array([[0.6, 0.8], [0.8, -0.6]])  # orthogonal, det = -1
    s0 = 2.4
    t0 = np.array([-1.0, 5.0])
    target = s0 * (source @ R0) + t0

    R, s, t = procrustes_align(source, target)
    out = apply_procrustes(source, R, s, t)
    assert np.allclose(out, target, atol=1e-8)


def test_procrustes_rejects_shape_mismatch():
    a = np.zeros((10, 2))
    b = np.zeros((10, 3))
    with pytest.raises(ValueError, match="shape mismatch"):
        procrustes_align(a, b)


def test_procrustes_rejects_too_few_points():
    a = np.array([[0.0, 0.0]])
    with pytest.raises(ValueError, match="at least 2 points"):
        procrustes_align(a, a)


# ──────────────────────────────────────────────────────────────────────────
#  Serialization round-trip
# ──────────────────────────────────────────────────────────────────────────


def test_procrustes_serialize_roundtrip():
    rng = np.random.default_rng(11)
    source = rng.standard_normal((20, 2))
    R0 = _random_rotation_2d(rng)
    target = 1.3 * (source @ R0) + np.array([0.5, -0.2])

    R, s, t = procrustes_align(source, target)
    serialized = serialize_procrustes(R, s, t)
    # Must be JSON-friendly types
    import json
    json.dumps(serialized)  # should not raise

    R2, s2, t2 = deserialize_procrustes(serialized)
    assert np.allclose(R2, R)
    assert s2 == s
    assert np.allclose(t2, t)
