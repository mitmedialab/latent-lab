"""Persisted depth tree over canonical topics (Phase 5, spec §7.5, D24).

Replaces the request-time 8×8 kNN hack (which silently discarded every
topic beyond 64): after harmonization, leaf topics cluster bottom-up
level by level — k-means over canonical-topic embeddings (deterministic
seed), each internal node LLM-labeled from its children via the same
canonicalization seam — until one level has at most BRANCHING nodes.
``parent_id``/``level`` persist the whole structure; the server sends the
complete tree (≤ thousands of nodes) and the CLIENT maps zoom bands to
levels (zoom policy is a frontend-spec decision — D24 puts it on the
next-steps list; the backend obligation, persisting a complete stable
tree, is discharged here).
"""

import logging
from typing import List

from sqlalchemy.orm import Session

from shared.database.v2.models import EmbeddingSpace, TopicNode, TopicSet

from .topic_labels import unique_label

logger = logging.getLogger(__name__)

BRANCHING = 8


def _llm_label_group(child_names: List[str]) -> str:
    """Seam: label an internal node from its children. Tests monkeypatch.
    Production reuses the canonicalization machinery's chat path."""
    from shared.analysis.topics_bottom_up import _chat_json

    prompt = (
        "Give ONE short umbrella label (<=4 words, lowercase, punctuation "
        "preserved) that best covers ALL of these topics. Reply with ONLY "
        'JSON: {"label": "<label>"}.\n\nTopics:\n'
        + "\n".join(f"- {n}" for n in child_names)
    )
    try:
        result = _chat_json(prompt)
        label = result.get("label") if isinstance(result, dict) else None
        if isinstance(label, str) and label.strip():
            return " ".join(label.strip().lower().split())[:80]
    except Exception as e:
        logger.warning(f"tree labeling failed: {e}")
    return child_names[0]


def _kmeans(vectors, k: int, iterations: int = 25):
    """Deterministic k-means (numpy, fixed seed) — small-N tree building
    doesn't need a library dependency."""
    import numpy as np

    X = np.asarray(vectors, dtype=float)
    rng = np.random.RandomState(42)
    centroids = X[rng.choice(len(X), size=k, replace=False)]
    labels = np.zeros(len(X), dtype=int)
    x_sq = (X ** 2).sum(axis=1)
    for _ in range(iterations):
        # |x - c|^2 = |x|^2 - 2 x.c + |c|^2 as an (n, k) matrix. The
        # broadcast difference it replaces allocated n * k * dims floats:
        # 6,000 leaves in 750 clusters of 1,536 dims is 55 GB.
        dists = x_sq[:, None] - 2.0 * (X @ centroids.T) + (centroids ** 2).sum(axis=1)[None, :]
        new_labels = dists.argmin(axis=1)
        if (new_labels == labels).all():
            break
        labels = new_labels
        for c in range(k):
            members = X[labels == c]
            if len(members):
                centroids[c] = members.mean(axis=0)
    return labels


def build_depth_tree(
    session: Session, topic_set: TopicSet, space: EmbeddingSpace
) -> int:
    """Build internal levels above the set's leaves. Returns the number of
    internal nodes created. Complete: every leaf has an ancestor path;
    nothing is discarded."""
    current = (
        session.query(TopicNode)
        .filter(TopicNode.topic_set_id == topic_set.id, TopicNode.level == 0)
        .all()
    )
    current = [n for n in current if n.embedding]
    # Every label already in the set (leaves included): a parent that
    # repeats a leaf's name — or another parent's — would violate
    # uq_topic_canonical and abort the build.
    seen_labels = {
        text
        for (text,) in session.query(TopicNode.canonical_text).filter(
            TopicNode.topic_set_id == topic_set.id
        )
    }
    created = 0
    level = 0
    while len(current) > BRANCHING:
        level += 1
        k = max(2, -(-len(current) // BRANCHING))  # ceil-div
        labels = _kmeans([n.embedding for n in current], k)
        next_level: List[TopicNode] = []
        for c in range(k):
            children = [n for n, l in zip(current, labels) if l == c]
            if not children:
                continue
            if len(children) == 1:
                # Singleton cluster: hoist the child, no synthetic parent.
                next_level.append(children[0])
                continue
            names = [ch.canonical_text for ch in children]
            label = unique_label(
                _llm_label_group(names), seen_labels, fallback=f"group {level}.{c + 1}"
            )
            import numpy as np

            centroid = np.mean(
                [ch.embedding for ch in children], axis=0
            ).tolist()
            parent = TopicNode(
                topic_set_id=topic_set.id,
                canonical_text=label,
                aliases=[],
                level=level,
                embedding=centroid,
                member_count=sum(ch.member_count for ch in children),
            )
            session.add(parent)
            session.flush()
            for ch in children:
                ch.parent_id = parent.id
            next_level.append(parent)
            created += 1
        if len(next_level) >= len(current):
            break  # no progress (degenerate embeddings) — stop cleanly
        current = next_level
    session.commit()
    return created
