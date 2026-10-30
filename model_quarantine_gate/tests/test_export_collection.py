"""Proves export_collection.py reads the real Object/ReducedObject ORM
schema correctly, against an in-memory SQLite fixture (same pattern as
tests/test_bounds_overview.py in the main suite) -- no live Postgres or
dev stack required."""

from __future__ import annotations

import json

import pytest


@pytest.fixture()
def session():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed(session, dataset_id: int = 1):
    from shared.database.database import Object, ReducedObject

    session.add_all(
        [
            Object(
                id=1,
                title="a",
                text="chunk one",
                embedding=[0.1, 0.2, 0.3],
                kmeans_cluster=0,
                hdbscan_cluster=0,
                cluster_topic="topic-a",
                dataset_id=dataset_id,
            ),
            Object(
                id=2,
                title="b",
                text="chunk two",
                embedding=[0.4, 0.5, 0.6],
                kmeans_cluster=1,
                hdbscan_cluster=1,
                cluster_topic="topic-b",
                dataset_id=dataset_id,
            ),
            # No ReducedObject yet -- UMAP hasn't run for this one.
            Object(
                id=3,
                title="c",
                text="chunk three",
                embedding=[0.7, 0.8, 0.9],
                kmeans_cluster=None,
                hdbscan_cluster=None,
                dataset_id=dataset_id,
            ),
        ]
    )
    session.add_all(
        [
            ReducedObject(x=1.0, y=2.0, title="a", object_id=1, dataset_id=dataset_id, reducer_id=1),
            ReducedObject(x=3.0, y=4.0, title="b", object_id=2, dataset_id=dataset_id, reducer_id=1),
        ]
    )
    session.commit()


def test_iter_collection_rows_joins_embeddings_and_coords(session):
    from data_export.export_collection import iter_collection_rows

    _seed(session)
    rows = list(iter_collection_rows(session, dataset_id=1))

    assert len(rows) == 3
    assert rows[0] == {
        "object_id": 1,
        "text": "chunk one",
        "embedding": [0.1, 0.2, 0.3],
        "kmeans_cluster": 0,
        "hdbscan_cluster": 0,
        "cluster_topic": "topic-a",
        "x": 1.0,
        "y": 2.0,
    }
    # Object 3 has no ReducedObject row yet -- x/y must be None, not a
    # dropped row (the join is a LEFT join, not an inner join).
    assert rows[2]["object_id"] == 3
    assert rows[2]["x"] is None
    assert rows[2]["y"] is None


def test_iter_collection_rows_scopes_to_dataset_id(session):
    from data_export.export_collection import iter_collection_rows
    from shared.database.database import Object

    _seed(session, dataset_id=1)
    session.add(
        Object(
            id=4,
            title="other-dataset",
            text="should not appear",
            embedding=[0.0],
            dataset_id=2,
        )
    )
    session.commit()

    rows = list(iter_collection_rows(session, dataset_id=1))
    assert {r["object_id"] for r in rows} == {1, 2, 3}


def test_export_collection_to_jsonl_writes_one_json_line_per_row(session, tmp_path):
    from data_export.export_collection import export_collection_to_jsonl

    _seed(session)
    out_path = str(tmp_path / "collection.jsonl")

    count = export_collection_to_jsonl(session, dataset_id=1, out_path=out_path)

    assert count == 3
    with open(out_path) as fh:
        lines = [json.loads(line) for line in fh]
    assert len(lines) == 3
    assert {line["object_id"] for line in lines} == {1, 2, 3}
