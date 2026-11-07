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
    Chunk,
    ChunkSet,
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

from .topic_labels import unique_label
from .topic_sets import abandon_topic_set

logger = logging.getLogger(__name__)

MID_DIMS = 30
SAMPLE_PER_CLUSTER = 8
LEAD_TEXT_CHARS = 200


def _lead_texts(session: Session, item_ids: List[int]) -> dict:
    """The first text chunk of each item's ACTIVE chunk set, by item id —
    the lead text the cluster prompt shows beside the title. Labels built
    from titles alone collapse on repetitive titles ("<episode> · <time>"),
    which is how two clusters came back with the same label."""
    if not item_ids:
        return {}
    rows = (
        session.query(ChunkSet.item_id, Chunk.text)
        .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
        .filter(
            ChunkSet.item_id.in_(item_ids),
            ChunkSet.status == "active",
            Chunk.modality == "text",
            Chunk.text.isnot(None),
        )
        .order_by(ChunkSet.item_id, ChunkSet.id, Chunk.ordinal)
        .all()
    )
    leads: dict = {}
    for item_id, text in rows:
        if item_id not in leads and text and text.strip():
            leads[item_id] = " ".join(text.split())[:LEAD_TEXT_CHARS]
    return leads


def _lead_images(session: Session, item_ids: List[int]) -> dict:
    """The first image chunk's ref of each item's ACTIVE chunk set, by item
    id — what the labeller shows a vision-capable chat model beside the
    titles (ADR-080 §F, the legacy labeller's behaviour on image items)."""
    if not item_ids:
        return {}
    rows = (
        session.query(ChunkSet.item_id, Chunk.media_ref)
        .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
        .filter(
            ChunkSet.item_id.in_(item_ids),
            ChunkSet.status == "active",
            Chunk.modality == "image",
            Chunk.media_ref.isnot(None),
        )
        .order_by(ChunkSet.item_id, ChunkSet.id, Chunk.ordinal)
        .all()
    )
    images: dict = {}
    for item_id, ref in rows:
        if item_id not in images and ref:
            images[item_id] = ref
    return images


MAX_LABEL_IMAGES = 6


def _vision_chat_pair():
    """Seam: the (provider, model) chat pair that can look at images, or
    None. Tests monkeypatch."""
    from shared.ai_client.vision_chat import resolve_vision_chat

    return resolve_vision_chat(None)


def _fetch_media(ref: str):
    """Seam: ``(bytes, mime)`` or ``(None, reason)``. Tests monkeypatch."""
    from shared.ingest.media import fetch_media

    return fetch_media(ref)


def _chat_json_messages(messages: List[dict]):
    """Seam: one JSON-parsed chat call over a message list. Tests monkeypatch."""
    from shared.analysis.topics_bottom_up import _chat_json_messages as _call

    return _call(messages)


def _label_prompt(samples: List[dict], with_images: bool) -> str:
    lines = [
        f"- {s['title']}: {s['text'][:200]}" if s.get("text") else f"- {s['title']}"
        for s in samples
    ]
    intro = "These documents form one cluster."
    if with_images:
        intro = (
            "These items form one cluster; the pictures below are some of "
            "them. Base the label on what the pictures actually show, using "
            "the titles and text only as hints."
        )
    return (
        f"{intro} Give ONE short label "
        "(<=4 words, lowercase, punctuation preserved) capturing their "
        'common theme. Reply with ONLY JSON: {"label": "<label>"}.\n\n'
        + "\n".join(lines)
    )


def _llm_label_cluster(samples: List[dict]) -> str:
    """Seam: label one cluster from member samples. Tests monkeypatch.

    A sample may carry ``image`` (the item's image chunk ref). When any
    does and the chat model can see images, up to ``MAX_LABEL_IMAGES`` of
    them go into the user turn beside the titles / lead text, so an image
    map is labelled by what the pictures show rather than their file
    names; a text-only model, a failed fetch or an unknown provider shape
    falls back to the text prompt."""
    try:
        messages = None
        refs = [s["image"] for s in samples if s.get("image")][:MAX_LABEL_IMAGES]
        if refs:
            pair = _vision_chat_pair()
            if pair is not None:
                from shared.ai_client.vision_chat import build_image_content

                images = []
                for ref in refs:
                    data, mime = _fetch_media(ref)
                    if data is None:
                        logger.warning(f"cluster labeling: could not read image {ref!r}: {mime}")
                    else:
                        images.append((data, mime))
                content = build_image_content(pair[0], _label_prompt(samples, True), images)
                if content is not None:
                    messages = [{"role": "user", "content": content}]
        if messages is None:
            messages = [{"role": "user", "content": _label_prompt(samples, False)}]
        result = _chat_json_messages(messages)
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
    # Committed up front so a failed build leaves a 'failed' set carrying
    # its error (abandon_topic_set) rather than nothing — the trail the
    # operator needs when a map comes up without labels.
    session.commit()
    try:
        return _build_top_down(
            session, dataset_id, topic_set, prior, items, labels, centroids, int(k)
        )
    except Exception as exc:
        abandon_topic_set(session, topic_set.id, exc)
        raise


def _build_top_down(
    session: Session,
    dataset_id: int,
    topic_set: TopicSet,
    prior,
    items,
    labels,
    centroids,
    k: int,
) -> dict:
    from shared.analysis.projection import get_promoted_projection

    projection = get_promoted_projection(session, dataset_id, "item")
    sampled_ids = [
        m.id
        for c in range(k)
        for m in [it for it, l in zip(items, labels) if l == c][:SAMPLE_PER_CLUSTER]
    ]
    leads = _lead_texts(session, sampled_ids)
    images = _lead_images(session, sampled_ids)
    seen_labels: set = set()
    created = 0
    for c in range(k):
        members = [it for it, l in zip(items, labels) if l == c]
        if not members:
            continue
        samples = [
            {"title": m.title or m.native_id, "text": leads.get(m.id), "image": images.get(m.id)}
            for m in members[:SAMPLE_PER_CLUSTER]
        ]
        # Two clusters may come back with the same label (the LLM sees one
        # cluster at a time); uq_topic_canonical would abort the build.
        label = unique_label(
            _llm_label_cluster(samples), seen_labels, fallback=f"cluster {c + 1}"
        )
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


@step("topics_assign")
def topics_assign(session: Session, payload: dict) -> dict:
    """Streaming assignment for the top-down producer (the ADR-072 "per-batch
    nearest-centroid assignment" follow-up): items that arrived AFTER the
    ready set was built (an append, a live sync, a push batch) join the
    leaf whose members they are nearest to — cosine between the item's
    vector and the leaf's mean member vector in the RAW space (the mid-dim
    PCA of the build is not persisted; the raw-space centroid is the same
    decision up to that rotation) — as ``provenance='assign'`` members.
    Retracted items leave their leaf. Member counts, ranks and date spans
    recount. A full rebuild (``topics_top_down``) still runs on refits."""
    import numpy as np

    dataset_id = payload["dataset_id"]
    space_id = payload["space_id"]
    item_ids = [int(i) for i in payload.get("item_ids") or []]
    retracted_ids = [int(i) for i in payload.get("retracted_ids") or []]
    topic_set = (
        session.query(TopicSet)
        .filter(
            TopicSet.dataset_id == dataset_id,
            TopicSet.producer == "top_down",
            TopicSet.state == "ready",
        )
        .order_by(TopicSet.id.desc())
        .first()
    )
    if topic_set is None:
        return {"skipped": "no ready top-down set (the build assigns everything)"}
    leaves = (
        session.query(TopicNode)
        .filter(TopicNode.topic_set_id == topic_set.id, TopicNode.level == 0)
        .order_by(TopicNode.id)
        .all()
    )
    if not leaves:
        return {"skipped": "top-down set has no leaves"}
    leaf_ids = [n.id for n in leaves]

    removed = 0
    if retracted_ids:
        removed = (
            session.query(TopicMember)
            .filter(TopicMember.topic_id.in_(leaf_ids), TopicMember.unit_id.in_(retracted_ids))
            .delete(synchronize_session=False)
        )

    assigned = 0
    if item_ids:
        already = {
            uid
            for (uid,) in session.query(TopicMember.unit_id).filter(
                TopicMember.topic_id.in_(leaf_ids), TopicMember.unit_id.in_(item_ids)
            )
        }
        rows = (
            session.query(Item.id, ItemEmbedding.vector)
            .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
            .filter(
                Item.id.in_([i for i in item_ids if i not in already]),
                Item.dataset_id == dataset_id,
                Item.lifecycle == "active",
                ItemEmbedding.space_id == space_id,
            )
            .all()
        )
        if rows:
            # Raw-space centroid per leaf from (a bounded sample of) its
            # current members' vectors; leaves without any embedded member
            # cannot attract and are skipped.
            centroids = []
            centroid_leaves = []
            for leaf in leaves:
                member_vecs = [
                    v
                    for (v,) in session.query(ItemEmbedding.vector)
                    .join(TopicMember, TopicMember.unit_id == ItemEmbedding.item_id)
                    .filter(
                        TopicMember.topic_id == leaf.id,
                        ItemEmbedding.space_id == space_id,
                    )
                    .limit(500)
                    .all()
                ]
                if member_vecs:
                    centroids.append(np.asarray(member_vecs, dtype=float).mean(axis=0))
                    centroid_leaves.append(leaf)
            if centroids:
                C = np.asarray(centroids, dtype=float)
                C = C / (np.linalg.norm(C, axis=1, keepdims=True) + 1e-12)
                for item_id, vector in rows:
                    v = np.asarray(vector, dtype=float)
                    v = v / (np.linalg.norm(v) + 1e-12)
                    best = int(np.argmax(C @ v))
                    session.add(
                        TopicMember(
                            topic_id=centroid_leaves[best].id,
                            unit_id=item_id,
                            weight=1.0,
                            provenance="assign",
                        )
                    )
                    assigned += 1
    session.flush()

    # Recount, re-rank and re-span every leaf (cheap: one grouped query).
    from sqlalchemy import func as _func

    counts = dict(
        session.query(TopicMember.topic_id, _func.count(TopicMember.unit_id))
        .join(Item, Item.id == TopicMember.unit_id)
        .filter(TopicMember.topic_id.in_(leaf_ids), Item.lifecycle == "active")
        .group_by(TopicMember.topic_id)
        .all()
    )
    spans = {
        tid: (lo, hi)
        for tid, lo, hi in session.query(
            TopicMember.topic_id, _func.min(Item.event_date), _func.max(Item.event_date)
        )
        .join(Item, Item.id == TopicMember.unit_id)
        .filter(TopicMember.topic_id.in_(leaf_ids), Item.lifecycle == "active")
        .group_by(TopicMember.topic_id)
        .all()
    }
    for leaf in leaves:
        leaf.member_count = int(counts.get(leaf.id, 0))
        leaf.span_start, leaf.span_end = spans.get(leaf.id, (None, None))
    for rank, node in enumerate(
        sorted(leaves, key=lambda n: (-n.member_count, n.canonical_text)), start=1
    ):
        node.rank = rank
    session.commit()
    if assigned or removed:
        append_event(
            session, dataset_id, "topics_updated",
            {"set": topic_set.id, "producer": "top_down", "assigned": assigned, "removed": removed},
        )
    return {"topic_set": topic_set.id, "assigned": assigned, "removed": removed}

