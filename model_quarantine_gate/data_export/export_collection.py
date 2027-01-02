"""Exports one Latent Lab dataset's chunks, embeddings and cluster
labels to JSONL -- the input Weeks 2+ need to build RL tasks from a
collection. Read-only against the existing schema in
shared.database.database; no new tables, no write path.

The query function takes a SQLAlchemy ``Session`` rather than importing
and using ``shared.database.database.SessionLocal`` itself, so tests can
pass an in-memory SQLite session (see tests/test_export_collection.py)
instead of requiring a live Postgres connection.
"""

from __future__ import annotations

import json
from typing import Any, Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session


def iter_collection_rows(session: Session, dataset_id: int) -> Iterator[dict[str, Any]]:
    """Yields one dict per Object in ``dataset_id``, left-joined with its
    ReducedObject (2D coords may be absent if UMAP hasn't run yet)."""
    from shared.database.database import Object, ReducedObject

    stmt = (
        select(Object, ReducedObject)
        .outerjoin(ReducedObject, ReducedObject.object_id == Object.id)
        .where(Object.dataset_id == dataset_id)
        .order_by(Object.id)
    )

    for obj, reduced in session.execute(stmt):
        yield {
            "object_id": obj.id,
            "text": obj.text,
            "embedding": obj.embedding,
            "kmeans_cluster": obj.kmeans_cluster,
            "hdbscan_cluster": obj.hdbscan_cluster,
            "cluster_topic": obj.cluster_topic,
            "x": reduced.x if reduced is not None else None,
            "y": reduced.y if reduced is not None else None,
        }


def export_collection_to_jsonl(session: Session, dataset_id: int, out_path: str) -> int:
    """Writes the dataset's rows to ``out_path`` as JSONL; returns the
    row count written."""
    count = 0
    with open(out_path, "w") as fh:
        for row in iter_collection_rows(session, dataset_id):
            fh.write(json.dumps(row) + "\n")
            count += 1
    return count


def main() -> None:  # pragma: no cover - thin CLI wrapper, exercised manually
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset_id", type=int)
    parser.add_argument("out_path")
    args = parser.parse_args()

    # Imported lazily: shared.database.database opens a real engine
    # connection path at import time (see connector.py), which requires
    # DB_* env vars to be configured for a real deployment -- it has no
    # place being imported just to run this module's tests.
    from shared.database.database import SessionLocal

    session = SessionLocal()
    try:
        count = export_collection_to_jsonl(session, args.dataset_id, args.out_path)
        print(f"wrote {count} rows to {args.out_path}")
    finally:
        session.close()


if __name__ == "__main__":  # pragma: no cover
    main()
