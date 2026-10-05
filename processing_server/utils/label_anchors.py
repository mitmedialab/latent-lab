"""Anchor topic labels to the layout the client actually renders.

Top-down cluster labels are drawn at ``ClusterLabel.centroid_x/y``. Those
coordinates must come from the PRIMARY reducer's reduced_object rows — the
same rows the map displays — or the labels drift off their clusters (the
dataset can also hold rows from stale reducers and concept-projection
variants, which live in entirely different coordinate frames).

Pure stdlib on purpose: importable by the lightweight CI test env.
"""

from statistics import median


def compute_label_anchor(member_ids, id_to_point, fallback_2d=None):
    """Position a cluster label at the median of its members' 2D positions.

    Median rather than mean: HDBSCAN clusters are often non-convex
    (crescents, elongated blobs), where the mean can land in empty space
    off the cluster mass; the per-axis median stays on it and shrugs off
    outlier members.

    Args:
        member_ids: object ids belonging to the cluster (may be None/empty).
        id_to_point: {object_id: [x, y]} in the displayed reducer's frame.
        fallback_2d: optional [x, y] used when no member resolves a point.

    Returns:
        (x, y) anchor, or (None, None) if nothing resolves and no fallback.
    """
    points = [
        id_to_point[oid]
        for oid in (member_ids or [])
        if oid in id_to_point
    ]
    if not points:
        if fallback_2d:
            return fallback_2d[0], fallback_2d[1]
        return None, None
    return (
        median(p[0] for p in points),
        median(p[1] for p in points),
    )
