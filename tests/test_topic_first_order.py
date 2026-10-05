"""Unit tests for shared.database.dataset_table._topic_first_order — the
pure round-robin-by-cluster-centroid permutation used by
DatasetTable.ensure_stream_order. No DB: rows are plain tuples
(id, x, y, kmeans_cluster, hdbscan_cluster).
"""

from shared.database.dataset_table import _topic_first_order


def test_is_complete_permutation_of_input_ids():
    rows = [
        (1, 0.0, 0.0, 0, None),
        (2, 1.0, 1.0, 0, None),
        (3, 10.0, 10.0, 1, None),
        (4, 11.0, 11.0, 1, None),
        (5, 20.0, 20.0, 2, None),
    ]
    order = _topic_first_order(rows)
    assert sorted(order) == [1, 2, 3, 4, 5]
    assert len(order) == 5


def test_first_k_positions_cover_every_cluster_once():
    rows = [
        (1, 0.0, 0.0, 0, None),
        (2, 1.0, 1.0, 0, None),
        (3, 2.0, 2.0, 0, None),
        (4, 10.0, 10.0, 1, None),
        (5, 11.0, 11.0, 1, None),
        (6, 20.0, 20.0, 2, None),
    ]
    order = _topic_first_order(rows)
    id_to_cluster = {1: 0, 2: 0, 3: 0, 4: 1, 5: 1, 6: 2}
    first_three_clusters = {id_to_cluster[i] for i in order[:3]}
    assert first_three_clusters == {0, 1, 2}


def test_nearer_to_centroid_ranks_earlier_within_cluster():
    # Cluster 0's centroid is (5, 0) (mean of 0, 3, 12). Distances to it:
    # point 2 is nearest (|3-5|=2), point 1 is next (|0-5|=5), point 3 is
    # farthest (|12-5|=7) — three points with distinct pairwise distances,
    # so a tie can't mask a broken or reversed sort the way two points
    # symmetric about their own centroid would.
    rows = [
        (1, 0.0, 0.0, 0, None),
        (2, 3.0, 0.0, 0, None),
        (3, 12.0, 0.0, 0, None),
        (10, 100.0, 100.0, 1, None),  # second cluster so round-robin applies
    ]
    order = _topic_first_order(rows)
    assert order.index(2) < order.index(1) < order.index(3)


def test_noise_label_treated_as_ordinary_cluster():
    rows = [
        (1, 0.0, 0.0, 0, None),
        (2, 1.0, 1.0, 0, None),
        (3, 50.0, 50.0, -1, None),  # HDBSCAN noise
        (4, 51.0, 51.0, -1, None),
    ]
    order = _topic_first_order(rows)
    id_to_cluster = {1: 0, 2: 0, 3: -1, 4: -1}
    assert {id_to_cluster[i] for i in order[:2]} == {0, -1}


def test_no_cluster_info_still_yields_complete_permutation():
    rows = [
        (1, 0.0, 0.0, None, None),
        (2, 1.0, 1.0, None, None),
        (3, 2.0, 2.0, None, None),
    ]
    order = _topic_first_order(rows)
    assert sorted(order) == [1, 2, 3]


def test_no_cluster_info_shuffles_rather_than_sorts_by_centroid(monkeypatch):
    """Regression guard: the 2026-07-06 design doc explicitly rejected
    center-out (nearest-to-centroid) ordering as the wrong shape for
    perceived structure — 'a blob growing from the middle communicates the
    dataset's silhouette last, not first.' When no clustering info exists at
    all, the single implicit bucket must fall back to a random shuffle, not
    silently resurrect that rejected sort-by-centroid-distance behavior."""
    import shared.database.dataset_table as dataset_table_module

    # Stub shuffle to a no-op so bucket contents keep insertion order. If
    # the code instead sorted by distance to the overall centroid, the
    # result for these positions would differ from insertion order.
    monkeypatch.setattr(dataset_table_module.random, "shuffle", lambda seq: None)

    rows = [
        (1, 0.0, 0.0, None, None),
        (2, 10.0, 10.0, None, None),
        (3, 5.0, 5.0, None, None),
    ]
    order = _topic_first_order(rows)
    # Insertion order preserved (shuffle path), NOT centroid-sorted (which
    # would put id 3 — nearest the (5,5) centroid — first: [3, 1, 2]).
    assert order == [1, 2, 3]


def test_single_distinct_cluster_label_shuffles_rather_than_sorts_by_centroid(
    monkeypatch,
):
    """Regression guard: a dataset where every row shares one *populated*
    cluster label (all HDBSCAN noise -1, or k-means with k=1) still
    collapses to a single bucket. That must fall back to shuffle like the
    no-cluster-info case — not centroid-sort, which previously happened
    because the old `has_clusters` flag only checked whether any row had a
    non-null cluster value, not whether there was more than one distinct
    bucket."""
    import shared.database.dataset_table as dataset_table_module

    monkeypatch.setattr(dataset_table_module.random, "shuffle", lambda seq: None)

    rows = [
        (1, 0.0, 0.0, None, -1),
        (2, 10.0, 10.0, None, -1),
        (3, 5.0, 5.0, None, -1),
    ]
    order = _topic_first_order(rows)
    # Insertion order preserved (shuffle path), NOT centroid-sorted (which
    # would put id 3 — nearest the (5,5) centroid — first: [3, 1, 2]).
    assert order == [1, 2, 3]


def test_hdbscan_takes_priority_over_kmeans_when_both_populated():
    # Same kmeans_cluster for every row (would merge them into one bucket if
    # used), but distinct hdbscan_cluster values that should drive grouping.
    rows = [
        (1, 0.0, 0.0, 0, 0),
        (2, 1.0, 1.0, 0, 0),
        (3, 50.0, 50.0, 0, 1),
        (4, 51.0, 51.0, 0, 1),
    ]
    order = _topic_first_order(rows)
    id_to_hdbscan = {1: 0, 2: 0, 3: 1, 4: 1}
    assert {id_to_hdbscan[i] for i in order[:2]} == {0, 1}


def test_empty_input_returns_empty_list():
    assert _topic_first_order([]) == []
