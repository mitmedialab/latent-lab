"""Seeds Object rows across several clusters in a SQLAlchemy session,
for exercising env.split against something resembling a real
processed dataset without a live Postgres connection. Same ORM
classes, same in-memory-SQLite pattern as
model_quarantine_gate/tests/test_export_collection.py.
"""

from __future__ import annotations


def seed_clustered_objects(
    session,
    dataset_id: int,
    *,
    cluster_sizes: dict[int, int],
    unclustered_count: int = 0,
    cluster_field: str = "kmeans_cluster",
    start_id: int = 1,
) -> list[int]:
    """Creates one Object per unit of ``cluster_sizes`` (cluster_id ->
    object count) plus ``unclustered_count`` objects with a null
    cluster value. Returns the full list of created object ids.
    ``start_id`` lets multiple datasets share one session's Object
    table (a single global primary-key space) without id collisions."""
    from shared.database.database import Object

    next_id = start_id
    created_ids: list[int] = []
    other_cluster_field = "hdbscan_cluster" if cluster_field == "kmeans_cluster" else "kmeans_cluster"

    for cluster_id, count in cluster_sizes.items():
        for _ in range(count):
            kwargs = {
                "id": next_id,
                "title": f"doc-{next_id}.md",
                "text": f"chunk text for object {next_id}",
                "embedding": [0.0, 0.0],
                cluster_field: cluster_id,
                other_cluster_field: cluster_id,
                "dataset_id": dataset_id,
            }
            session.add(Object(**kwargs))
            created_ids.append(next_id)
            next_id += 1

    for _ in range(unclustered_count):
        session.add(
            Object(
                id=next_id,
                title=f"doc-{next_id}.md",
                text=f"chunk text for object {next_id}",
                embedding=[0.0, 0.0],
                dataset_id=dataset_id,
            )
        )
        created_ids.append(next_id)
        next_id += 1

    session.commit()
    return created_ids
