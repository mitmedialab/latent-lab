"""Cluster-based train/test split over a dataset's real Object rows --
whole clusters go to one side or the other, never split across both,
so held-out test questions come from regions of the map the model
never trained on (the proposal's explicit requirement). Imports
shared.database.database lazily, inside the function, exactly like
model_quarantine_gate/data_export/export_collection.py -- so importing
this module never requires DB_* env vars or a live engine, and tests
can pass an in-memory SQLite Session instead.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session


@dataclass
class ClusterSplit:
    train_object_ids: list[int]
    test_object_ids: list[int]
    test_clusters: list[int]


def split_objects_by_cluster(
    session: Session,
    dataset_id: int,
    *,
    cluster_field: str = "kmeans_cluster",
    test_fraction: float = 0.2,
    seed: int = 42,
) -> ClusterSplit:
    """Objects with a null cluster value always go to train -- there's
    no safe way to hold out "no cluster". Clusters are shuffled
    (seeded, for reproducibility) and assigned to the test set, whole,
    until test_fraction of the *clustered* objects is reached."""
    from shared.database.database import Object

    column = getattr(Object, cluster_field)
    stmt = select(Object.id, column).where(Object.dataset_id == dataset_id)
    rows = session.execute(stmt).all()

    by_cluster: dict[int, list[int]] = {}
    unclustered: list[int] = []
    for object_id, cluster_value in rows:
        if cluster_value is None:
            unclustered.append(object_id)
        else:
            by_cluster.setdefault(cluster_value, []).append(object_id)

    total_clustered = sum(len(ids) for ids in by_cluster.values())
    target_test_count = round(total_clustered * test_fraction)

    cluster_ids = sorted(by_cluster.keys())
    rng_order = _deterministic_shuffle(cluster_ids, seed)

    test_object_ids: list[int] = []
    test_clusters: list[int] = []
    for cluster_id in rng_order:
        if len(test_object_ids) >= target_test_count:
            break
        test_object_ids.extend(by_cluster[cluster_id])
        test_clusters.append(cluster_id)

    test_set = set(test_object_ids)
    train_object_ids = [
        object_id
        for cluster_id in cluster_ids
        if cluster_id not in test_clusters
        for object_id in by_cluster[cluster_id]
    ] + unclustered

    return ClusterSplit(
        train_object_ids=train_object_ids,
        test_object_ids=test_object_ids,
        test_clusters=test_clusters,
    )


def _deterministic_shuffle(items: list[int], seed: int) -> list[int]:
    import random

    shuffled = list(items)
    random.Random(seed).shuffle(shuffled)
    return shuffled
