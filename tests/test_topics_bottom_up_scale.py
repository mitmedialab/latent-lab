"""The bottom-up producer at thousands of items (pure; no database).

A 2,000-item build died three times with pg8000's "network error": the H2
blocking loop was pure Python over full vectors, ran for more than the
10-minute idle-in-transaction limit, and Postgres closed the connection
under it. These tests pin the replacement to the loop it replaced, the
commit points that keep a long build's work, and the depth tree's memory.
"""

import os
import random
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from shared.analysis import topics_bottom_up as bu  # noqa: E402
from shared.analysis import topics_tree  # noqa: E402


def _reference_pairs(reps, vectors, initiates):
    """The original all-pairs loop, verbatim in its conditions."""
    out = []
    for i in range(len(reps)):
        for j in range(i + 1, len(reps)):
            near = bu._cosine(vectors[i], vectors[j]) >= bu.TAU_BLOCK or bu._lexical_near(reps[i], reps[j])
            if near and (initiates[i] or initiates[j]):
                out.append((i, j))
    return out


def _reference_node_pairs(reps, vectors, node_texts, node_vectors):
    return [
        (i, b)
        for i in range(len(reps))
        for b in range(len(node_texts))
        if bu._cosine(vectors[i], node_vectors[b]) >= bu.TAU_BLOCK or bu._lexical_near(reps[i], node_texts[b])
    ]


def _corpus(n, seed):
    rng = random.Random(seed)
    words = ["machine", "learning", "deep", "trade", "tariffs", "policy", "health", "care", "art", "smart", "elections"]
    reps = []
    for _ in range(n):
        reps.append(" ".join(rng.sample(words, rng.randint(1, 3))) + rng.choice(["", "s", "!"]))
    base = [[rng.gauss(0, 1) for _ in range(12)] for _ in range(6)]
    vectors = []
    for _ in range(n):
        centre = rng.choice(base)
        vectors.append([c + rng.gauss(0, 0.35) for c in centre])
    vectors[0] = [0.0] * 12  # a zero vector has cosine 0 with everything
    initiates = [rng.random() < 0.4 for _ in range(n)]
    return reps, vectors, initiates


def test_blocking_pairs_match_the_all_pairs_loop(monkeypatch):
    monkeypatch.setattr(bu, "BLOCK_ROWS", 7)  # several chunks, a ragged last one
    for seed in (1, 2, 3):
        reps, vectors, initiates = _corpus(60, seed)
        expected = _reference_pairs(reps, vectors, initiates)
        assert expected, "the corpus must produce pairs"
        assert bu.blocking_pairs(reps, vectors, initiates) == expected


def test_two_singletons_never_pair_but_a_singleton_joins_an_initiator():
    reps = ["trade policy", "trade policies", "trade policy news"]
    vectors = [[1.0, 0.0], [1.0, 0.0], [1.0, 0.0]]
    assert bu.blocking_pairs(reps, vectors, [False, False, False]) == []
    assert bu.blocking_pairs(reps, vectors, [True, False, False]) == [(0, 1), (0, 2)]
    assert bu.blocking_pairs(reps, vectors, [False, False, True]) == [(0, 2), (1, 2)]


def test_blocking_against_existing_canonicals_matches_the_loop(monkeypatch):
    monkeypatch.setattr(bu, "BLOCK_ROWS", 5)
    reps, vectors, _ = _corpus(40, 7)
    node_texts, node_vectors, _ = _corpus(15, 8)
    expected = _reference_node_pairs(reps, vectors, node_texts, node_vectors)
    assert expected
    assert bu.blocking_node_pairs(reps, vectors, node_texts, node_vectors) == expected
    assert bu.blocking_node_pairs(reps, vectors, [], []) == []
    assert bu.blocking_pairs(reps[:1], vectors[:1], [True]) == []


def test_blocking_ten_thousand_forms_is_seconds_not_hours():
    import time

    rng = np.random.RandomState(0)
    n = 3000
    vectors = rng.normal(size=(n, 64))
    reps = [f"topic {i} {'x' * (i % 5)}" for i in range(n)]
    started = time.monotonic()
    bu.blocking_pairs(reps, vectors, [i % 10 == 0 for i in range(n)])
    assert time.monotonic() - started < 60


class _Session:
    """Counts commits; records whether rows would have been expired."""

    def __init__(self):
        self.expire_on_commit = True
        self.commits = []
        self.added = []

    def query(self, *_a, **_k):
        return self

    def filter(self, *_a, **_k):
        return []

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.commits.append(self.expire_on_commit)


class _Item:
    def __init__(self, i):
        self.id = i
        self.title = f"item {i}"
        self.content_hash = f"h{i}"


def test_extractions_are_committed_in_batches_without_expiring_rows(monkeypatch):
    monkeypatch.setattr(bu, "EXTRACTION_COMMIT_EVERY", 10)
    monkeypatch.setattr(bu, "_item_representation", lambda session, item: "body")
    monkeypatch.setattr(bu, "_llm_extract_topics", lambda title, content: ["a topic"])
    session = _Session()
    out = bu.ensure_extractions(session, [_Item(i) for i in range(35)])
    assert len(out) == 35 and len(session.added) == 35
    # three mid-run commits that keep the loaded rows, then the closing one
    assert session.commits == [False, False, False, True]
    assert session.expire_on_commit is True


def test_commit_keep_loaded_restores_the_session_setting_when_commit_raises():
    class Boom(_Session):
        def commit(self):
            raise RuntimeError("down")

    session = Boom()
    try:
        bu._commit_keep_loaded(session)
    except RuntimeError:
        pass
    assert session.expire_on_commit is True


def test_tree_kmeans_assigns_like_the_broadcast_distance_without_its_memory():
    rng = np.random.RandomState(3)
    centres = rng.normal(size=(5, 16)) * 6
    X = np.vstack([c + rng.normal(size=(40, 16)) for c in centres])
    labels = topics_tree._kmeans(X.tolist(), 5)
    assert len(labels) == 200
    # every point sits with its nearest centroid of the final assignment
    cents = np.vstack([X[labels == c].mean(axis=0) for c in sorted(set(labels.tolist()))])
    nearest = ((X[:, None, :] - cents[None, :, :]) ** 2).sum(axis=2).argmin(axis=1)
    assert (np.asarray(sorted(set(labels.tolist())))[nearest] == labels).all()
    # 4,000 x 500 x 256: the broadcast form would allocate 4 GB here
    big = rng.normal(size=(4000, 256))
    assert len(topics_tree._kmeans(big, 500, iterations=2)) == 4000
