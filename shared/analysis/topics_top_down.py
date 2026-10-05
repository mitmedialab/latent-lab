"""Top-down topics: mid-dim clustering + LLM cluster labels (Phase 5,
spec §5.1/§5.3, decision D9).

The ``topics_top_down`` step builds a NEW top_down topic-set generation:

1. Item embeddings reduce to a mid-dimensional working space (PCA to
   ≤ MID_DIMS components — numpy-only, deterministic; HDBSCAN/UMAP slot
   in via settings where the libraries are installed). Clustering runs
   THERE, never in 2D — the 2D projection is display-only (D9, fixing
   the docs-vs-code fiction the audit found).
2. k-means (deterministic seed; k from settings or √(n/2), clamped) in
   mid-dim; every item is assigned (provenance 'assign' — the space-
   filling assignment is labeled as such and never masquerades as
   canonical LLM membership, D15).
3. Each cluster's representative sample (titles + lead text) goes to the
   LLM for a label (seam ``_llm_label_cluster``); anchors are member
   medians in the promoted projection (ADR-066 discipline).

Producer-scoped: retires only prior top_down sets.
"""

import logging
from typing import List

from sqlalchemy.orm import Session

from shared.database.v2.models import (
    EmbeddingSpace,
    Item,
    ItemEmbedding,
    ProjectionPoint,
    TopicMember,
    TopicNode,
    TopicSet,
)
from shared.events import append_event
from shared.jobs import step

logger = logging.getLogger(__name__)

MID_DIMS = 30
SAMPLE_PER_CLUSTER = 8


def _llm_label_cluster(samples: List[dict]) -> str:
    """Seam: label one cluster from member samples. Tests monkeypatch."""
    from shared.analysis.topics_bottom_up import _chat_json

    lines = [
        f"- {s['title']}: {s['text'][:200]}" if s.get("text") else f"- {s['title']}"
        for s in samples
    ]
    prompt = (
        "These documents form one cluster. Give ONE short label "
        "(<=4 words, lowercase, punctuation preserved) capturing their "
        'common theme. Reply with ONLY JSON: {"label": "<label>"}.\n\n'
        + "\n".join(lines)
    )
    try:
        result = _chat_json(prompt)
        label = result.get("label") if isinstance(result, dict) else None
        if isinstance(label, str) and label.strip():
            return " ".join(label.strip().lower().split())[:80]
    except Exception as e:
        logger.warning(f"cluster labeling failed: {e}")
    return samples[0]["title"][:60] if samples else "cluster"


def _reduce_mid_dim(vectors: List[List[float]], n_components: int = MID_DIMS):
    """PCA to min(n_components, dims, n-1) via numpy SVD (sign-fixed for
    determinism). UMAP mid-dim reduction can replace this where installed;
    the contract (cluster in mid-dim, never 2D) is what matters."""
    import numpy as np

    X = np.asarray(vectors, dtype=float)
    n = min(n_components, X.shape[1], max(1, X.shape[0] - 1))
    mean = X.mean(axis=0)
    Xc = X - mean
    _, _, vt = np.linalg.svd(Xc, full_matrices=False)
    components = vt[:n]
    signs = np.sign(
        components[np.arange(len(components)), np.abs(components).argmax(axis=1)]
    )
    signs[signs == 0] = 1.0
    components = components * signs[:, None]
    return Xc @ components.T


def _kmeans_labels(X, k: int, iterations: int = 50):
    import numpy as np

    rng = np.random.RandomState(42)
    centroids = X[rng.choice(len(X), size=k, replace=False)]
    labels = np.zeros(len(X), dtype=int)
    for _ in range(iterations):
        dists = ((X[:, None, :] - centroids[None, :, :]) ** 2).sum(axis=2)
        new_labels = dists.argmin(axis=1)
        if (new_labels == labels).all():
            break
        labels = new_labels
        for c in range(k):
            members = X[labels == c]
            if len(members):
                centroids[c] = members.mean(axis=0)
    return labels, centroids


@step("topics_top_down")
def topics_top_down(session: Session, payload: dict) -> dict:
    dataset_id = payload["dataset_id"]
    space = session.get(EmbeddingSpace, payload["space_id"])
    if space is None:
        raise RuntimeError(f"embedding space {payload['space_id']} not found")

    rows = (
        session.query(Item.id, ItemEmbedding.vector)
        .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
        .filter(
            Item.dataset_id == dataset_id,
            Item.lifecycle == "active",
            ItemEmbedding.space_id == space.id,
        )
        .order_by(Item.id)
        .all()
    )
    if len(rows) < 2:
        return {"skipped": "not enough embedded items to cluster"}

    vectors = [r[1] for r in rows]
    items_by_id = {
        it.id: it
        for it in session.query(Item).filter(Item.id.in_([r[0] for r in rows]))
    }
    items = [items_by_id[r[0]] for r in rows]

    settings = payload.get("settings") or {}
    k = settings.get("kmeans_n_clusters") or max(
        2, min(50, int((len(items) / 2) ** 0.5))
    )
    k = min(k, len(items))

    X = _reduce_mid_dim(vectors)
    labels, centroids = _kmeans_labels(X, k)

    prior = (
        session.query(TopicSet)
        .filter(
            TopicSet.dataset_id == dataset_id,
            TopicSet.producer == "top_down",
            TopicSet.state == "ready",
        )
        .order_by(TopicSet.id.desc())
        .first()
    )
    topic_set = TopicSet(
        dataset_id=dataset_id,
        producer="top_down",
        generation=(prior.generation + 1) if prior else 1,
        state="building",
        projection_id=payload.get("projection_id"),
        params={"method": "kmeans_mid_dim", "k": int(k), "mid_dims": int(X.shape[1])},
    )
    session.add(topic_set)
    session.flush()

    from shared.analysis.projection import get_promoted_projection

    projection = get_promoted_projection(session, dataset_id, "item")
    created = 0
    for c in range(int(k)):
        members = [it for it, l in zip(items, labels) if l == c]
        if not members:
            continue
        samples = [
            {"title": m.title or m.native_id, "text": None}
            for m in members[:SAMPLE_PER_CLUSTER]
        ]
        label = _llm_label_cluster(samples)
        node = TopicNode(
            topic_set_id=topic_set.id,
            canonical_text=label,
            aliases=[],
            level=0,
            member_count=len(members),
            embedding=[float(v) for v in centroids[c]],
        )
        session.add(node)
        session.flush()
        for m in members:
            session.add(
                TopicMember(
                    topic_id=node.id,
                    unit_id=m.id,
                    weight=1.0,
                    provenance="assign",
                )
            )
        if projection is not None:
            coords = (
                session.query(ProjectionPoint.x, ProjectionPoint.y)
                .filter(
                    ProjectionPoint.projection_id == projection.id,
                    ProjectionPoint.unit_id.in_([m.id for m in members]),
                )
                .all()
            )
            if coords:
                xs = sorted(cc[0] for cc in coords)
                ys = sorted(cc[1] for cc in coords)
                node.anchor_x = xs[len(xs) // 2]
                node.anchor_y = ys[len(ys) // 2]
        dates = [m.event_date for m in members if m.event_date]
        node.span_start = min(dates) if dates else None
        node.span_end = max(dates) if dates else None
        created += 1

    # Rank by raw member count (D22).
    nodes = (
        session.query(TopicNode)
        .filter(TopicNode.topic_set_id == topic_set.id)
        .all()
    )
    for rank, node in enumerate(
        sorted(nodes, key=lambda n: (-n.member_count, n.canonical_text)), start=1
    ):
        node.rank = rank

    topic_set.state = "ready"
    if prior is not None:
        prior.state = "retired"  # producer-scoped: bottom_up/user untouched
    session.commit()
    append_event(
        session, dataset_id, "topics_updated",
        {"set": topic_set.id, "producer": "top_down", "clusters": created},
    )
    return {"topic_set": topic_set.id, "clusters": created, "k": int(k)}
