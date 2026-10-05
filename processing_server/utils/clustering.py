"""
Clustering utilities for top-down topic extraction.

Supports HDBSCAN and K-Means clustering on 2D UMAP-reduced coordinates.
Both methods run AFTER the UMAP step, using the 2D visualization coordinates.
"""

import json
import math
import numpy as np
import hdbscan
from sklearn.cluster import KMeans, MiniBatchKMeans
from sklearn.metrics import silhouette_score
from utils.database import (
    get_object_embedding_matrix,
    get_primary_reducer_id,
    get_reduced_object_points,
    update_kmeans_cluster_assignments,
    update_hdbscan_cluster_assignments,
)
from shared.utils.logging import get_logger

logger = get_logger()

# Ceiling on the HDBSCAN min_cluster_size derived from
# hdbscan_min_cluster_size_pct. A pure percentage scales badly: the historical
# default of 5(%) on a 4,000-item dataset demands 200-member clusters, which
# EOM resolves into one or two mega-clusters + noise regardless of real topic
# structure. Cluster granularity that reads well on a map sits in the 5-50
# member range at any dataset size, so the percentage rules below ~1,000 items
# and the cap rules above.
MAX_MIN_CLUSTER_SIZE = 50


def compute_min_cluster_size(n_points, settings=None):
    """min_cluster_size for HDBSCAN: pct of n, floored at 5, capped at 50."""
    settings = settings or {}
    pct = settings.get("hdbscan_min_cluster_size_pct", 5)
    return max(5, min(int(n_points * pct / 100), MAX_MIN_CLUSTER_SIZE))


def _get_2d_points_and_embeddings(dataset_id):
    """Load 2D UMAP coordinates and high-dim embeddings for all objects.

    Returns:
        object_ids: list of int
        points_2d: np.ndarray shape (n, 2)
        embeddings_hd: np.ndarray shape (n, dim) — for centroid computation
    """
    # Scope to the primary reducer: its layout is what the client renders,
    # and it's the frame every downstream 2D artifact (cluster membership,
    # label centroids) must live in. Unscoped reads mix in rows from stale
    # reducers and concept-projection variants.
    id_to_point = get_reduced_object_points(
        dataset_id, reducer_id=get_primary_reducer_id(dataset_id)
    )
    if not id_to_point:
        return [], np.array([]), np.array([])

    # High-dim embeddings for centroid computation, streamed as float32
    # (see get_object_embedding_matrix — lists of Python floats cost ~8x).
    ids, _sisters, matrix = get_object_embedding_matrix(dataset_id)

    # Intersect: only objects that have both 2D points and valid embeddings
    keep = [i for i, oid in enumerate(ids) if oid in id_to_point]
    if not keep:
        return [], np.array([]), np.array([])

    object_ids = [ids[i] for i in keep]
    points_2d = np.array([id_to_point[oid] for oid in object_ids])
    embeddings_hd = matrix if len(keep) == len(ids) else matrix[keep]

    return object_ids, points_2d, embeddings_hd


def run_hdbscan_clustering(dataset_id, settings=None):
    """
    Run HDBSCAN on 2D UMAP-reduced coordinates.

    Args:
        dataset_id: Dataset to cluster
        settings: Dataset.settings dict with HDBSCAN params

    Returns:
        cluster_labels: {object_id: cluster_label} (-1 = noise)
        cluster_info: {
            cluster_id: {
                "centroid_embedding": list[float] (mean of member high-dim embeddings),
                "centroid_2d": [x, y] (mean of 2D positions),
                "member_ids": [object_id, ...],
                "size": int,
            }
        }
    """
    settings = settings or {}

    object_ids, points_2d, embeddings_hd = _get_2d_points_and_embeddings(dataset_id)
    if len(object_ids) == 0:
        logger.warning(f"No objects with 2D points for dataset {dataset_id} — skipping HDBSCAN")
        return {}, {}

    min_cluster_size = compute_min_cluster_size(len(object_ids), settings)
    min_samples = settings.get("hdbscan_min_samples", 5)
    cluster_selection_method = settings.get("cluster_selection_method", "eom")

    # Guard: HDBSCAN needs at least min_samples points
    if len(object_ids) < min_samples:
        logger.warning(
            f"Too few objects ({len(object_ids)}) for HDBSCAN "
            f"(min_samples={min_samples}) — assigning all to noise"
        )
        cluster_labels = {oid: -1 for oid in object_ids}
        return cluster_labels, {}

    logger.info(
        f"Running HDBSCAN on {len(object_ids)} 2D points: "
        f"min_cluster_size={min_cluster_size}, min_samples={min_samples}, "
        f"method={cluster_selection_method}"
    )

    clusterer = hdbscan.HDBSCAN(
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        cluster_selection_method=cluster_selection_method,
        metric="euclidean",
    )
    labels = clusterer.fit_predict(points_2d)

    # Build cluster_labels mapping
    cluster_labels = {oid: int(label) for oid, label in zip(object_ids, labels)}

    # Build cluster_info (skip noise label -1)
    cluster_info = {}
    unique_labels = set(labels)
    unique_labels.discard(-1)

    for label in sorted(unique_labels):
        mask = labels == label
        member_ids = [oid for oid, m in zip(object_ids, mask) if m]
        member_embeddings = embeddings_hd[mask]
        member_points = points_2d[mask]
        centroid_hd = member_embeddings.mean(axis=0)
        centroid_2d = member_points.mean(axis=0)

        cluster_info[int(label)] = {
            "centroid_embedding": centroid_hd.tolist(),
            "centroid_2d": centroid_2d.tolist(),
            "member_ids": member_ids,
            "size": len(member_ids),
        }

    noise_count = int((labels == -1).sum())
    logger.info(
        f"HDBSCAN complete: {len(cluster_info)} clusters found, "
        f"{noise_count} noise points"
    )

    return cluster_labels, cluster_info


def _determine_k_silhouette(points_2d, k_range=range(2, 11)):
    """Determine optimal k for K-Means using silhouette score.

    Tests k values in k_range and returns the one with highest silhouette score.
    """
    if len(points_2d) < 3:
        return 2

    best_k = 2
    best_score = -1

    max_k = min(max(k_range), len(points_2d) - 1)
    actual_range = range(2, max_k + 1)

    for k in actual_range:
        km = KMeans(n_clusters=k, random_state=42, n_init=10)
        labels = km.fit_predict(points_2d)
        if len(set(labels)) < 2:
            continue
        score = silhouette_score(points_2d, labels)
        if score > best_score:
            best_score = score
            best_k = k

    logger.info(f"Silhouette score selected k={best_k} (score={best_score:.4f})")
    return best_k


def run_kmeans_clustering(dataset_id, settings=None):
    """
    Run K-Means on 2D UMAP-reduced coordinates.

    Args:
        dataset_id: Dataset to cluster
        settings: Dataset.settings dict with K-Means params

    Returns:
        cluster_labels: {object_id: cluster_label}
        cluster_info: {cluster_id: {centroid_embedding, centroid_2d, member_ids, size}}
    """
    settings = settings or {}

    object_ids, points_2d, embeddings_hd = _get_2d_points_and_embeddings(dataset_id)
    if len(object_ids) == 0:
        logger.warning(f"No objects with 2D points for dataset {dataset_id} — skipping K-Means")
        return {}, {}

    # Determine k
    k_setting = str(settings.get("kmeans_k", "auto"))
    if k_setting == "auto":
        k = _determine_k_silhouette(points_2d)
    else:
        try:
            k = int(k_setting)
        except ValueError:
            k = 4
    k = max(1, min(k, len(object_ids)))

    # Choose algorithm based on dataset size
    threshold = 10000
    if len(object_ids) > threshold:
        logger.info(f"Using Mini-Batch K-Means for {len(object_ids)} objects with k={k}")
        kmeans = MiniBatchKMeans(n_clusters=k, random_state=42, batch_size=100)
    else:
        logger.info(f"Using K-Means for {len(object_ids)} objects with k={k}")
        kmeans = KMeans(n_clusters=k, random_state=42, n_init=10)

    labels = kmeans.fit_predict(points_2d)

    # Build cluster_labels and cluster_info
    cluster_labels = {oid: int(label) for oid, label in zip(object_ids, labels)}

    cluster_info = {}
    for label in range(k):
        mask = labels == label
        if not mask.any():
            continue
        member_ids = [oid for oid, m in zip(object_ids, mask) if m]
        member_embeddings = embeddings_hd[mask]
        member_points = points_2d[mask]

        cluster_info[int(label)] = {
            "centroid_embedding": member_embeddings.mean(axis=0).tolist(),
            "centroid_2d": member_points.mean(axis=0).tolist(),
            "member_ids": member_ids,
            "size": len(member_ids),
        }

    logger.info(f"K-Means complete: {len(cluster_info)} clusters with k={k}")
    return cluster_labels, cluster_info


def run_all_clustering(dataset_id, settings=None):
    """Run all enabled clustering methods for a dataset.

    Args:
        dataset_id: Dataset to cluster
        settings: Dataset.settings dict

    Returns:
        results: {
            'hdbscan': (cluster_labels, cluster_info) or None,
            'kmeans': (cluster_labels, cluster_info) or None,
        }
    """
    settings = settings or {}
    clustering_methods = settings.get("clustering_methods", ["hdbscan"])

    results = {}

    if "hdbscan" in clustering_methods:
        logger.info("Running HDBSCAN clustering...")
        labels, info = run_hdbscan_clustering(dataset_id, settings)
        update_hdbscan_cluster_assignments(labels)
        results["hdbscan"] = (labels, info)

    if "kmeans" in clustering_methods:
        logger.info("Running K-Means clustering...")
        labels, info = run_kmeans_clustering(dataset_id, settings)
        update_kmeans_cluster_assignments(
            list(labels.keys()),
            [labels[oid] for oid in labels.keys()],
        )
        results["kmeans"] = (labels, info)

    return results


def run_hdbscan_subclustering(points_2d, embeddings_hd, object_ids, settings=None, min_subcluster_size=20):
    """Run HDBSCAN sub-clustering on a subset of points (one parent cluster).

    Args:
        points_2d: np.ndarray shape (n, 2) — 2D coordinates of cluster members
        embeddings_hd: np.ndarray shape (n, dim) — high-dim embeddings
        object_ids: list of int — object IDs corresponding to rows
        settings: dict with HDBSCAN params
        min_subcluster_size: minimum points to attempt sub-clustering

    Returns:
        sub_cluster_info: {sub_cluster_id: {centroid_embedding, centroid_2d, member_ids, size}}
        Empty dict if too few points or only 1 cluster found.
    """
    if len(object_ids) < min_subcluster_size:
        return {}

    settings = settings or {}
    min_cluster_size = compute_min_cluster_size(len(object_ids), settings)
    min_samples = min(settings.get("hdbscan_min_samples", 5), len(object_ids) - 1)
    min_samples = max(2, min_samples)

    if len(object_ids) < min_cluster_size:
        return {}

    clusterer = hdbscan.HDBSCAN(
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        cluster_selection_method=settings.get("cluster_selection_method", "eom"),
        metric="euclidean",
    )
    labels = clusterer.fit_predict(points_2d)

    unique_labels = set(labels)
    unique_labels.discard(-1)
    if len(unique_labels) < 2:
        return {}

    sub_cluster_info = {}
    for label in sorted(unique_labels):
        mask = labels == label
        member_ids = [oid for oid, m in zip(object_ids, mask) if m]
        member_embeddings = embeddings_hd[mask]
        member_points = points_2d[mask]

        sub_cluster_info[int(label)] = {
            "centroid_embedding": member_embeddings.mean(axis=0).tolist(),
            "centroid_2d": member_points.mean(axis=0).tolist(),
            "member_ids": member_ids,
            "size": len(member_ids),
        }

    return sub_cluster_info


def run_hierarchical_hdbscan(dataset_id, top_cluster_info, settings=None):
    """Run recursive HDBSCAN sub-clustering to produce a hierarchy.

    Args:
        dataset_id: Dataset ID
        top_cluster_info: Level-0 cluster_info from run_hdbscan_clustering
        settings: Dataset settings dict

    Returns:
        hierarchy: list of (level, parent_cluster_key, cluster_info_dict)
            Each entry represents one level of the hierarchy.
            level 0 = top_cluster_info (already computed)
            level 1+ = sub-clusters within parent clusters
    """
    settings = settings or {}
    n_items = sum(info["size"] for info in top_cluster_info.values())
    max_depth = compute_hierarchy_depth(n_items)

    depth_override = settings.get("topdown_hierarchy_depth", "auto")
    if depth_override != "auto":
        try:
            max_depth = int(depth_override)
        except (ValueError, TypeError):
            pass

    min_subcluster_size = settings.get("topdown_min_subcluster_size", 20)

    if max_depth <= 1:
        return [(0, None, top_cluster_info)]

    logger.info(f"Running hierarchical HDBSCAN: max_depth={max_depth}, min_subcluster_size={min_subcluster_size}")

    # Load all 2D points and embeddings once
    object_ids_all, points_2d_all, embeddings_hd_all = _get_2d_points_and_embeddings(dataset_id)
    if len(object_ids_all) == 0:
        return [(0, None, top_cluster_info)]

    # Build lookup: object_id → index
    id_to_idx = {oid: i for i, oid in enumerate(object_ids_all)}

    # hierarchy[level] = (level, None, cluster_info_dict)
    hierarchy = [(0, None, top_cluster_info)]

    # Each cluster is keyed by its full lineage path: level-0 clusters keep
    # their integer HDBSCAN label; deeper clusters get "<parent_key>_<sub_cid>"
    # strings ("1_0", "1_0_3", ...). `_parent_key` is EXACTLY the key the
    # parent cluster appears under at its own level, so the labeling stage can
    # resolve saved parent label ids by key at every depth (a `(parent, cid)`
    # tuple/int mix here previously never matched and orphaned levels 2+).
    current_level = top_cluster_info

    for level in range(1, max_depth):
        merged = {}

        for parent_cluster_key, info in current_level.items():
            if info["size"] < min_subcluster_size:
                continue

            # Get indices for this cluster's members
            member_ids = info["member_ids"]
            indices = [id_to_idx[oid] for oid in member_ids if oid in id_to_idx]
            if len(indices) < min_subcluster_size:
                continue

            sub_points = points_2d_all[indices]
            sub_embeddings = embeddings_hd_all[indices]
            sub_oids = [object_ids_all[i] for i in indices]

            sub_info = run_hdbscan_subclustering(
                sub_points, sub_embeddings, sub_oids,
                settings=settings, min_subcluster_size=min_subcluster_size,
            )

            if sub_info:
                for sub_cid, sub_data in sub_info.items():
                    merged_key = f"{parent_cluster_key}_{sub_cid}"
                    merged[merged_key] = {
                        **sub_data,
                        "_parent_key": parent_cluster_key,
                        "_sub_cluster_id": sub_cid,
                    }
                logger.info(
                    f"Level {level}: cluster {parent_cluster_key} ({info['size']} items) "
                    f"→ {len(sub_info)} sub-clusters"
                )

        if not merged:
            logger.info(f"Hierarchy stopped at level {level} — no sub-clusters found")
            break

        hierarchy.append((level, None, merged))
        current_level = merged
        logger.info(f"Level {level}: {len(merged)} total sub-clusters")

    logger.info(f"Hierarchical HDBSCAN complete: {len(hierarchy)} levels")
    return hierarchy


def assign_to_existing_clusters(dataset_id, new_object_ids, existing_cluster_info):
    """Assign new objects to nearest existing cluster centroid (cosine similarity).

    Args:
        dataset_id: Dataset ID
        new_object_ids: List of new object IDs to assign
        existing_cluster_info: {cluster_id: {centroid_embedding, member_ids, size}}

    Returns:
        cluster_labels: {object_id: cluster_label} for new objects only
    """
    from shared.database import get_database, Object

    if not new_object_ids or not existing_cluster_info:
        return {}

    # Load new object embeddings
    with next(get_database()) as session:
        objects = (
            session.query(Object.id, Object.embedding)
            .filter(Object.id.in_(new_object_ids), Object.dataset_id == dataset_id)
            .all()
        )

    # Build centroid matrix
    cluster_ids = sorted(existing_cluster_info.keys())
    centroid_matrix = np.array([
        existing_cluster_info[cid]["centroid_embedding"] for cid in cluster_ids
    ])
    centroid_norms = np.linalg.norm(centroid_matrix, axis=1, keepdims=True)
    centroid_norms[centroid_norms == 0] = 1
    centroid_normed = centroid_matrix / centroid_norms

    cluster_labels = {}

    for obj_id, emb in objects:
        if emb is None:
            cluster_labels[obj_id] = -1
            continue

        emb_arr = np.array(emb if isinstance(emb, list) else json.loads(emb))
        emb_norm = np.linalg.norm(emb_arr)

        if emb_norm == 0:
            cluster_labels[obj_id] = -1
            continue

        emb_normed = emb_arr / emb_norm
        similarities = centroid_normed @ emb_normed
        best_idx = int(np.argmax(similarities))
        cluster_labels[obj_id] = cluster_ids[best_idx]

    assigned = sum(1 for v in cluster_labels.values() if v != -1)
    logger.info(
        f"Assigned {assigned}/{len(cluster_labels)} new objects to existing clusters"
    )

    return cluster_labels


def compute_hierarchy_depth(n_items):
    """Compute hierarchical sub-clustering depth from dataset size.

    depth = min(4, max(1, floor(log10(n))))

    Returns int (1-4).
    """
    if n_items <= 0:
        return 1
    return min(4, max(1, int(math.floor(math.log10(n_items)))))
