"""serving_v2.neighbor_items — item→neighbours over the frozen primary space
(ADR-074, the filescape inspector's "Nearby" list).

Reuses the Postgres-backed corpus from test_v2_system_access (skipped without
TEST_DATABASE_URL pointing at a pgvector Postgres). The corpus is a 3-d
space with `whale` [1,0,0], `near` [0.9,0.1,0], `far` [0,1,0] and a
retracted item sitting exactly on `whale`'s vector.
"""

import os

import pytest

pytest.importorskip("pgvector")

# Importing the fixtures into this module's namespace registers them here.
from tests.test_v2_system_access import (  # noqa: E402,F401
    DATASET_ID,
    OTHER_DATASET_ID,
    S,
    corpus,
    engine,
)

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="TEST_DATABASE_URL not set (needs pgvector Postgres)",
)


def test_neighbors_exclude_self_and_retracted_and_rank_by_cosine(S, corpus):
    import serving_v2

    with S() as session:
        rows = serving_v2.neighbor_items(session, DATASET_ID, corpus["whale"], k=10)
    ids = [r["item_id"] for r in rows]
    assert corpus["whale"] not in ids  # the probe itself
    assert corpus["retracted"] not in ids  # identical vector, but retracted
    assert ids == [corpus["near"], corpus["far"]]
    scores = [r["score"] for r in rows]
    assert scores == sorted(scores, reverse=True)
    assert rows[0]["wire_id"] == serving_v2.to_wire_id(corpus["near"])
    assert rows[0]["title"] == "Whale watching"


def test_neighbors_respect_k(S, corpus):
    import serving_v2

    with S() as session:
        rows = serving_v2.neighbor_items(session, DATASET_ID, corpus["whale"], k=1)
    assert [r["item_id"] for r in rows] == [corpus["near"]]


def test_neighbors_not_ready_when_item_has_no_vector(S, corpus):
    import serving_v2

    with S() as session:
        with pytest.raises(serving_v2.V2SearchNotReady):
            serving_v2.neighbor_items(session, DATASET_ID, 999_999_999, k=3)


def test_neighbors_not_ready_without_a_primary_space(S, corpus):
    import serving_v2

    with S() as session:
        with pytest.raises(serving_v2.V2SearchNotReady):
            serving_v2.neighbor_items(session, OTHER_DATASET_ID, corpus["whale"], k=3)
