"""Top-down topics for the v2 engine: cluster, then label (ADR-072 §5.1,
D9; parity with the legacy stage in ``processing_server/dataset_processor.py``
and its labeller ``processing_server/utils/topics_topdown.py``).

The ``topics_top_down`` step builds a NEW top_down topic-set generation:

1. **Clustering space.** The dataset's clustering method and knobs apply
   (``clustering_methods`` / ``clustering_method``, the HDBSCAN
   ``hdbscan_min_cluster_size_pct`` / ``hdbscan_min_samples`` /
   ``cluster_selection_method``, ``kmeans_k``), resolved dataset tier →
   AI Settings → defaults exactly as the legacy pipeline resolves them.
   HDBSCAN runs on the promoted 2D layout when that layout is UMAP — the
   islands the viewer sees are what the labels must name, which is what
   the legacy stage did — and on a mid-dimensional PCA of the item vectors
   otherwise (a 2D PCA has no islands to find). ``topdown_cluster_space``
   pins either (``layout`` / ``mid_dim``; default ``auto``). Noise points
   join their nearest cluster so every item is coloured and counted.
2. **Hierarchy.** HDBSCAN clusters are sub-clustered recursively
   (``topdown_hierarchy_depth``, auto = min(4, floor(log10 n));
   ``topdown_min_subcluster_size``) and the whole tree persists as
   ``TopicNode`` rows: the coarsest clusters at the HIGHEST ``level``,
   the finest at level 0, every node carrying its complete membership (a
   parent's is the union of its children's plus the members no sub-cluster
   took). The serving layer colours by the coarsest layer and serves the
   deeper layers as zoom-band labels, as the legacy ``ClusterLabel``
   hierarchy did.
3. **Labels.** Each node's ``topdown_sample_size`` members nearest its
   raw-space centroid go to the LLM as title + body lead; the shared title
   boilerplate ("… | The Daily Show") is stripped first, the dataset's
   description frames the prompt, the labels drawn beside this node (the
   coarsest layer, its ancestors, its siblings — at most
   ``MAX_PROMPT_LABELS`` per prompt) are listed so the model avoids them,
   and a duplicate or word-overlapping answer is re-prompted naming the
   label it collided with (``MAX_RELABEL_ATTEMPTS``). Only an EXACT collision that
   survives all of that takes a ``unique_label`` suffix — the last resort,
   never the first. Anchors are member medians in the promoted layout.

Producer-scoped: retires only prior top_down sets.
"""

import inspect
import logging
import math
import re
from collections import Counter
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text as sa_text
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
from .versions import stamp_topic_params

logger = logging.getLogger(__name__)

MID_DIMS = 30
# Body text shown per sample (the legacy labeller's Object.text[:500]).
LEAD_TEXT_CHARS = 500
DEFAULT_SAMPLE_SIZE = 10
SAMPLE_PER_CLUSTER = DEFAULT_SAMPLE_SIZE  # historical name, kept importable
# Re-prompts after a duplicate / near-duplicate label (legacy constants).
MAX_RELABEL_ATTEMPTS = 2
SIMILARITY_THRESHOLD = 0.5
# Taken labels listed in one prompt. The list used to be every label of the
# build: at ~1,300 nodes it alone passed an 8k-token context, the server
# truncated the prompt, each call took minutes and nearly every answer was
# re-prompted (a 25k-message mailbox labelled 9 clusters an hour).
MAX_PROMPT_LABELS = 60
# HDBSCAN min_cluster_size: pct of n, floored at 5, capped here (legacy).
MAX_MIN_CLUSTER_SIZE = 50
MIN_MIN_CLUSTER_SIZE = 5
MAX_HIERARCHY_DEPTH = 4
MAX_LABEL_IMAGES = 6
MAX_LABEL_WORDS = 4
# A title segment is boilerplate when at least this share of the dataset's
# multi-segment titles carries it ("| The Daily Show").
BOILERPLATE_SHARE = 0.4
BOILERPLATE_MIN_TITLES = 3
# Silhouette search range for ``kmeans_k = auto`` (legacy).
AUTO_K_RANGE = range(2, 11)
# Above this many points k-means uses the mini-batch variant (legacy).
MINIBATCH_THRESHOLD = 10_000
# pg8000 binds one parameter per IN element; stay far below its ceiling.
_IN_BATCH = 5000

_DEFAULTS = {
    "clustering_methods": ["hdbscan"],
    "hdbscan_min_cluster_size_pct": 5,
    "hdbscan_min_samples": 5,
    "cluster_selection_method": "eom",
    "kmeans_k": "auto",
    "topdown_sample_size": DEFAULT_SAMPLE_SIZE,
    "topdown_hierarchy_depth": "auto",
    "topdown_min_subcluster_size": 20,
    "topdown_cluster_space": "auto",
}


# ─────────────────────────────────────────────────────────────────────
# Settings
# ─────────────────────────────────────────────────────────────────────

def _deployment_settings() -> dict:
    """The admin AI Settings tier (``get_pipeline_settings`` snapshot plus
    the one key it does not carry). Empty when no database is reachable
    (unit tests, stubbed settings) so the defaults apply."""
    try:
        from shared.ai_client.settings import get_pipeline_settings, get_system_settings

        snapshot = dict(get_pipeline_settings())
        snapshot.setdefault(
            "topdown_cluster_space", get_system_settings().get("topdown_cluster_space")
        )
        return snapshot
    except Exception as exc:  # no DB / stubbed settings: defaults
        logger.debug(f"top-down settings: AI Settings unavailable ({exc}); using defaults")
        return {}


def _blank(value) -> bool:
    return value is None or value == "" or value == []


def resolve_topdown_settings(dataset_settings: Optional[dict]) -> dict:
    """The clustering and labelling knobs the producer runs with, by the
    legacy precedence: the dataset's own settings, then the admin AI
    Settings, then the built-in defaults. ``kmeans_n_clusters`` (an
    explicit k, as tests and the agent pass it) forces k-means with that k;
    the singular legacy ``clustering_method`` stands in for the list."""
    ds = dataset_settings or {}
    deployment: Optional[dict] = None
    out: dict = {}
    for key, default in _DEFAULTS.items():
        value = ds.get(key)
        if _blank(value) and key == "clustering_methods" and not _blank(ds.get("clustering_method")):
            value = [ds["clustering_method"]]
        if _blank(value):
            if deployment is None:
                deployment = _deployment_settings()
            value = deployment.get(key)
        if _blank(value):
            value = default
        out[key] = value
    if not isinstance(out["clustering_methods"], list):
        out["clustering_methods"] = [out["clustering_methods"]]
    explicit_k = ds.get("kmeans_n_clusters")
    if not _blank(explicit_k):
        try:
            out["kmeans_n_clusters"] = max(1, int(explicit_k))
        except (TypeError, ValueError):
            pass
    try:
        out["topdown_sample_size"] = max(1, int(out["topdown_sample_size"]))
    except (TypeError, ValueError):
        out["topdown_sample_size"] = DEFAULT_SAMPLE_SIZE
    try:
        out["topdown_min_subcluster_size"] = max(2, int(out["topdown_min_subcluster_size"]))
    except (TypeError, ValueError):
        out["topdown_min_subcluster_size"] = _DEFAULTS["topdown_min_subcluster_size"]
    return out


def _clustering_method(settings: dict) -> str:
    """One method for the one top-down set: an explicit k forces k-means;
    HDBSCAN when listed (and importable), else k-means."""
    if settings.get("kmeans_n_clusters"):
        return "kmeans"
    methods = [str(m).lower() for m in settings.get("clustering_methods") or []]
    if "hdbscan" in methods:
        if _hdbscan_available():
            return "hdbscan"
        logger.warning("top-down: hdbscan is not installed; clustering with k-means instead")
    return "kmeans"


def _hdbscan_available() -> bool:
    try:
        import hdbscan  # noqa: F401
    except Exception:
        return False
    return True


def compute_min_cluster_size(n_points: int, pct) -> int:
    """HDBSCAN min_cluster_size: ``pct`` percent of n, floored at 5 and
    capped at 50 — the legacy rule (``utils/clustering.py``)."""
    try:
        pct = float(pct)
    except (TypeError, ValueError):
        pct = _DEFAULTS["hdbscan_min_cluster_size_pct"]
    return max(MIN_MIN_CLUSTER_SIZE, min(int(n_points * pct / 100), MAX_MIN_CLUSTER_SIZE))


def compute_hierarchy_depth(n_items: int) -> int:
    """Levels of sub-clustering from dataset size: min(4, max(1,
    floor(log10 n))) — the legacy rule, so a six-item test corpus gets one
    level and a 7,000-item map gets three."""
    if n_items <= 0:
        return 1
    return min(MAX_HIERARCHY_DEPTH, max(1, int(math.floor(math.log10(n_items)))))


def _max_depth(settings: dict, n_items: int) -> int:
    override = settings.get("topdown_hierarchy_depth", "auto")
    if override not in (None, "", "auto"):
        try:
            return max(1, int(override))
        except (TypeError, ValueError):
            pass
    return compute_hierarchy_depth(n_items)


# ─────────────────────────────────────────────────────────────────────
# Clustering
# ─────────────────────────────────────────────────────────────────────

def _reduce_mid_dim(vectors: List[List[float]], n_components: int = MID_DIMS):
    """PCA to min(n_components, dims, n-1) via numpy SVD (sign-fixed for
    determinism) — the clustering space when the layout is not UMAP."""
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
    """Dependency-free k-means (the fallback when scikit-learn is absent)."""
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


def _auto_k(X) -> int:
    """``kmeans_k = auto``: the k in ``AUTO_K_RANGE`` with the best
    silhouette (legacy); without scikit-learn, √(n/2) capped to the range."""
    n = len(X)
    if n < 3:
        return min(2, n)
    try:
        from sklearn.cluster import KMeans
        from sklearn.metrics import silhouette_score
    except Exception:
        return max(2, min(max(AUTO_K_RANGE), int((n / 2) ** 0.5)))
    best_k, best_score = 2, -1.0
    for k in range(2, min(max(AUTO_K_RANGE), n - 1) + 1):
        labels = KMeans(n_clusters=k, random_state=42, n_init=10).fit_predict(X)
        if len(set(labels.tolist())) < 2:
            continue
        score = silhouette_score(X, labels)
        if score > best_score:
            best_k, best_score = k, score
    logger.info(f"top-down: silhouette selected k={best_k} (score={best_score:.4f})")
    return best_k


def _run_kmeans(X, k: int):
    """k-means labels in [0, k) (mini-batch past MINIBATCH_THRESHOLD,
    as the legacy stage did; the numpy fallback without scikit-learn)."""
    import numpy as np

    k = max(1, min(int(k), len(X)))
    if k == 1:
        return np.zeros(len(X), dtype=int)
    try:
        from sklearn.cluster import KMeans, MiniBatchKMeans

        if len(X) > MINIBATCH_THRESHOLD:
            model = MiniBatchKMeans(n_clusters=k, random_state=42, batch_size=1024, n_init=3)
        else:
            model = KMeans(n_clusters=k, random_state=42, n_init=10)
        return model.fit_predict(X)
    except Exception as exc:
        logger.debug(f"top-down: scikit-learn k-means unavailable ({exc}); numpy fallback")
        labels, _ = _kmeans_labels(X, k)
        return labels


def _run_hdbscan(X, settings: dict):
    """HDBSCAN labels (-1 = noise) with the dataset's knobs, or None when the
    point set is too small for them."""
    import hdbscan

    n = len(X)
    min_cluster_size = compute_min_cluster_size(n, settings.get("hdbscan_min_cluster_size_pct"))
    try:
        min_samples = int(settings.get("hdbscan_min_samples") or _DEFAULTS["hdbscan_min_samples"])
    except (TypeError, ValueError):
        min_samples = _DEFAULTS["hdbscan_min_samples"]
    min_samples = max(2, min(min_samples, n - 1))
    if n < min_samples or n < min_cluster_size:
        return None
    clusterer = hdbscan.HDBSCAN(
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        cluster_selection_method=str(settings.get("cluster_selection_method") or "eom"),
        metric="euclidean",
    )
    return clusterer.fit_predict(X)


def _attach_noise(X, labels):
    """Give every noise point (-1) the label of its nearest cluster centroid
    in the clustering space; returns (labels, noise_count)."""
    import numpy as np

    labels = np.asarray(labels).copy()
    noise = labels == -1
    count = int(noise.sum())
    if count == 0:
        return labels, 0
    ids = sorted(set(labels[~noise].tolist()))
    if not ids:
        return np.zeros(len(labels), dtype=int), count
    centroids = np.asarray([X[labels == c].mean(axis=0) for c in ids], dtype=float)
    for i in np.nonzero(noise)[0]:
        d = ((centroids - X[i]) ** 2).sum(axis=1)
        labels[i] = ids[int(d.argmin())]
    return labels, count


def _groups(labels) -> Dict[int, List[int]]:
    groups: Dict[int, List[int]] = {}
    for i, label in enumerate(labels):
        groups.setdefault(int(label), []).append(i)
    return dict(sorted(groups.items()))


def _cluster_top_level(X, settings: dict, method: str) -> Tuple[Dict[int, List[int]], dict]:
    """The coarsest partition: ``{cluster: [row indices]}`` plus the facts
    about how it was made (for ``topic_set.params``)."""
    import numpy as np

    n = len(X)
    info: dict = {"method": method}
    labels = None
    if method == "hdbscan":
        labels = _run_hdbscan(X, settings)
        if labels is not None:
            clusters = {int(l) for l in labels.tolist() if l != -1}
            info["min_cluster_size"] = compute_min_cluster_size(
                n, settings.get("hdbscan_min_cluster_size_pct")
            )
            if len(clusters) < 2:
                logger.info(
                    f"top-down: HDBSCAN found {len(clusters)} cluster(s) in {n} points; "
                    "falling back to k-means"
                )
                labels = None
                info["hdbscan_fallback"] = "fewer than two clusters"
        else:
            info["hdbscan_fallback"] = "too few points"
        if labels is None:
            method = "kmeans"
            info["method"] = "kmeans"
    if labels is None:
        k = settings.get("kmeans_n_clusters")
        if not k:
            k_setting = str(settings.get("kmeans_k") or "auto")
            k = _auto_k(X) if k_setting == "auto" else int(k_setting)
        k = max(1, min(int(k), n))
        labels = _run_kmeans(X, k)
        info["k"] = int(k)
    labels, noise = _attach_noise(X, np.asarray(labels))
    info["noise_assigned"] = noise
    groups = _groups(labels)
    info["clusters"] = len(groups)
    return groups, info


def _subcluster(X_sub, settings: dict, min_subcluster_size: int) -> Optional[Dict[int, List[int]]]:
    """HDBSCAN within one parent cluster (legacy ``run_hdbscan_subclustering``):
    ``{sub_cluster: [local indices]}`` or None when the parent is too small
    or does not split into at least two sub-clusters. Noise stays with the
    parent (its members are not in any sub-cluster)."""
    n = len(X_sub)
    if n < min_subcluster_size:
        return None
    if n < compute_min_cluster_size(n, settings.get("hdbscan_min_cluster_size_pct")):
        return None
    labels = _run_hdbscan(X_sub, settings)
    if labels is None:
        return None
    groups = {k: v for k, v in _groups(labels).items() if k != -1}
    if len(groups) < 2:
        return None
    return groups


def build_cluster_tree(X, settings: dict, method: str) -> Tuple[List[dict], dict]:
    """Cluster ``X`` and (for HDBSCAN) sub-cluster recursively. Returns the
    tree as a flat list of nodes ``{"key", "depth", "indices", "parent"}``
    (depth 0 = coarsest; ``parent`` is the parent's key) and the params
    dict. Every node's ``indices`` is its complete membership."""
    import numpy as np

    X = np.asarray(X, dtype=float)
    groups, info = _cluster_top_level(X, settings, method)
    nodes: List[dict] = [
        {"key": str(c), "depth": 0, "indices": idx, "parent": None}
        for c, idx in groups.items()
    ]
    max_depth = _max_depth(settings, len(X)) if info["method"] == "hdbscan" else 1
    min_sub = settings.get("topdown_min_subcluster_size") or _DEFAULTS["topdown_min_subcluster_size"]
    frontier = list(nodes)
    depth = 0
    while frontier and depth + 1 < max_depth:
        depth += 1
        next_frontier: List[dict] = []
        for parent in frontier:
            idx = parent["indices"]
            if len(idx) < min_sub:
                continue
            sub = _subcluster(X[idx], settings, min_sub)
            if not sub:
                continue
            for sub_id, local in sub.items():
                node = {
                    "key": f"{parent['key']}_{sub_id}",
                    "depth": depth,
                    "indices": [idx[i] for i in local],
                    "parent": parent["key"],
                }
                nodes.append(node)
                next_frontier.append(node)
        if not next_frontier:
            break
        frontier = next_frontier
    info["levels"] = max(n["depth"] for n in nodes) + 1 if nodes else 0
    info["nodes"] = len(nodes)
    return nodes, info


# ─────────────────────────────────────────────────────────────────────
# Samples: titles, leads, images
# ─────────────────────────────────────────────────────────────────────

_SEGMENT_RE = re.compile(r"\s+(?:\||-|–|—|·|•|::|:)\s+")


def _norm_text(text: Optional[str]) -> str:
    return " ".join((text or "").casefold().split())


def title_boilerplate(titles: Sequence[str], share: float = BOILERPLATE_SHARE) -> List[str]:
    """Title segments (split on `` | ``, `` - ``, `` – ``, `` · ``, `` : ``)
    that at least ``share`` of the multi-segment titles carry — the
    collection's own name tacked onto every row ("| The Daily Show"),
    which otherwise dominates every cluster's sample and every label."""
    counts: Counter = Counter()
    multi = 0
    for title in titles:
        segments = {s.strip().casefold() for s in _SEGMENT_RE.split(title or "") if s.strip()}
        if len(segments) < 2:
            continue
        multi += 1
        counts.update(segments)
    if multi < BOILERPLATE_MIN_TITLES:
        return []
    threshold = max(BOILERPLATE_MIN_TITLES, share * multi)
    return sorted(seg for seg, c in counts.items() if c >= threshold)


def strip_title_boilerplate(title: Optional[str], boilerplate: Sequence[str]) -> str:
    """``title`` without its boilerplate segments; the title itself when
    nothing would remain."""
    if not title or not boilerplate:
        return title or ""
    drop = set(boilerplate)
    parts = [p.strip() for p in _SEGMENT_RE.split(title) if p.strip()]
    kept = [p for p in parts if p.casefold() not in drop]
    if not kept or len(kept) == len(parts):
        return title
    return " · ".join(kept)


def _lead_texts(session: Session, item_ids: List[int], titles: Optional[Dict[int, str]] = None) -> dict:
    """The body lead per item: the first text chunk of its ACTIVE chunk set
    that is not the title itself — the CSV door makes the title column the
    first content part, so chunk 0 of a sheet row IS the title, and a lead
    taken from it repeats what the prompt already shows. The title prefix
    is stripped when the body chunk starts with it."""
    if not item_ids:
        return {}
    titles = titles or {}
    rows = []
    for start in range(0, len(item_ids), _IN_BATCH):
        rows += (
            session.query(ChunkSet.item_id, Chunk.text)
            .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
            .filter(
                ChunkSet.item_id.in_(item_ids[start : start + _IN_BATCH]),
                ChunkSet.status == "active",
                Chunk.modality == "text",
                Chunk.text.isnot(None),
            )
            .order_by(ChunkSet.item_id, ChunkSet.id, Chunk.ordinal)
            .all()
        )
    leads: dict = {}
    first_any: dict = {}
    for item_id, text in rows:
        if not text or not text.strip():
            continue
        clean = " ".join(text.split())
        first_any.setdefault(item_id, clean)
        if item_id in leads:
            continue
        title = _norm_text(titles.get(item_id))
        if title and _norm_text(clean) == title:
            continue  # the title field's own chunk
        if title and _norm_text(clean).startswith(title):
            clean = clean[len(title):].lstrip(" -–—|:·\n\t") or clean
        leads[item_id] = clean[:LEAD_TEXT_CHARS]
    for item_id, clean in first_any.items():
        leads.setdefault(item_id, clean[:LEAD_TEXT_CHARS])
    return leads


def _lead_images(session: Session, item_ids: List[int]) -> dict:
    """The first image chunk's ref of each item's ACTIVE chunk set, by item
    id — what the labeller shows a vision-capable chat model beside the
    titles (ADR-080 §F)."""
    if not item_ids:
        return {}
    rows = []
    for start in range(0, len(item_ids), _IN_BATCH):
        rows += (
            session.query(ChunkSet.item_id, Chunk.media_ref)
            .join(Chunk, Chunk.chunk_set_id == ChunkSet.id)
            .filter(
                ChunkSet.item_id.in_(item_ids[start : start + _IN_BATCH]),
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


def nearest_to_centroid(V, indices: Sequence[int], n: int) -> List[int]:
    """The ``n`` of ``indices`` nearest (cosine) to their own centroid in the
    raw space — the legacy sampler, so the prompt sees the cluster's core,
    not its first rows by id."""
    import numpy as np

    idx = list(indices)
    if len(idx) <= n:
        return idx
    M = np.asarray(V[idx], dtype=float)
    centroid = M.mean(axis=0)
    cn = np.linalg.norm(centroid)
    if cn == 0:
        return idx[:n]
    norms = np.linalg.norm(M, axis=1)
    norms[norms == 0] = 1.0
    sims = (M @ centroid) / (norms * cn)
    order = sorted(range(len(idx)), key=lambda i: (-sims[i], idx[i]))
    return [idx[i] for i in order[:n]]


def _dataset_context(session: Session, dataset_id: int) -> dict:
    """What frames the prompt: the dataset's description (the legacy
    ``item_type``) and name, read from the legacy ``dataset`` row that
    shares this database. Inside a savepoint so a schema without those
    columns (the test stub) costs nothing."""
    try:
        with session.begin_nested():
            row = session.execute(
                sa_text("SELECT description, name FROM dataset WHERE id = :id"),
                {"id": dataset_id},
            ).first()
    except Exception as exc:
        logger.debug(f"top-down: dataset context unavailable ({exc})")
        return {}
    if row is None:
        return {}
    description, name = row[0], row[1]
    return {
        "description": (description or "").strip() or None,
        "name": (name or "").strip() or None,
    }


# ─────────────────────────────────────────────────────────────────────
# LLM labelling
# ─────────────────────────────────────────────────────────────────────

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


_FORMAT_EXAMPLES = (
    "financial scandals, summer recipes, urban planning, family conflict, "
    "ancient pottery, jazz musicians, tax policy, hiking trails"
)


def _label_prompt(samples: List[dict], with_images: bool, context: Optional[dict] = None) -> str:
    """The cluster prompt (the legacy labeller's, ported): what the samples
    are, which labels are taken, what a good label looks like, then one
    ``- title: lead`` line per sample."""
    context = context or {}
    lines = [
        f"- {s['title']}: {s['text'][:LEAD_TEXT_CHARS]}" if s.get("text") else f"- {s['title']}"
        for s in samples
    ]
    item_type = (context.get("item_type") or "document").strip()
    cluster_size = context.get("cluster_size") or len(samples)
    existing = sorted(context.get("existing_labels") or [])
    parts: List[str] = []
    if existing:
        parts.append(
            "Already used labels: " + ", ".join(f'"{l}"' for l in existing) + ". "
            "Your label MUST be completely different — no shared words."
        )
    intro = (
        f"Below are {len(samples)} representative samples from ONE cluster of "
        f"{cluster_size} {item_type}s."
    )
    if context.get("description"):
        intro += (
            f" Every sample belongs to the same collection ({context['description']}), "
            "so do not name the collection or its format — name what distinguishes "
            "THIS cluster from the rest of it: its subject matter."
        )
    if with_images:
        intro += (
            " The pictures below are some of them; base the label on what the "
            "pictures actually show, using the titles and text only as hints."
        )
    parts.append(intro)
    parts.append(
        f"Read the samples carefully and pick a 2-{MAX_LABEL_WORDS} word label that "
        "describes what THESE samples actually have in common — their subject "
        "matter, theme, or shared topic. Stay grounded in the samples; do not "
        "impose a domain that isn't present. If the samples are nonsense or have "
        "no clear shared theme, reply with the label: unclear theme. Lowercase, "
        "punctuation preserved where it is part of a name (\"covid-19\"). "
        'Reply with ONLY JSON: {"label": "<label>"}.'
    )
    parts.append(
        f"Format examples (these illustrate format only — do NOT copy their topic): "
        f"{_FORMAT_EXAMPLES}. Bad: the abstract theme, this cluster is about, **bold text**."
    )
    return "\n".join(parts) + "\n\n" + "\n".join(lines)


def _clean_label(label) -> str:
    """Normalise one LLM answer the way the legacy labeller did: lowercase,
    no quotes / markdown / bullets / trailing sentence, at most
    ``MAX_LABEL_WORDS`` words; '' when nothing usable remains (the caller
    falls back per cluster)."""
    if not isinstance(label, str):
        return ""
    text = label.strip().lower().strip("\"'.,;: ")
    if "|" in text:
        text = text.split("|")[0].strip()
    text = re.sub(r"\*+", "", text).replace("_", " ")
    text = re.sub(r"^(label|topic)\s*:\s*", "", text)
    text = re.sub(r"^[\d\.\-\*\#]+\s*", "", text).strip()
    if ". " in text:
        text = text.split(". ")[0].strip()
    text = re.sub(r"[,;!\?\[\]\{\}]", "", text)
    text = " ".join(text.split())
    if text in ("", "unclear theme", "unlabeled cluster", "cluster"):
        return ""
    words = text.split()
    if len(words) > MAX_LABEL_WORDS:
        text = " ".join(words[:MAX_LABEL_WORDS])
    return text[:80]


def _llm_label_cluster(samples: List[dict], context: Optional[dict] = None) -> str:
    """Seam: label one cluster from member samples. Tests monkeypatch.

    ``context`` carries ``existing_labels`` (to avoid), ``item_type`` /
    ``description`` (the dataset's framing) and ``cluster_size``. A sample
    may carry ``image`` (the item's image chunk ref): when any does and the
    chat model can see images, up to ``MAX_LABEL_IMAGES`` of them go into
    the user turn beside the titles / leads; a text-only model, a failed
    fetch or an unknown provider shape falls back to the text prompt.
    Returns the cleaned label, '' for "unclear theme", and the first
    sample's title when the call itself fails."""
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
                content = build_image_content(pair[0], _label_prompt(samples, True, context), images)
                if content is not None:
                    messages = [{"role": "user", "content": content}]
        if messages is None:
            messages = [{"role": "user", "content": _label_prompt(samples, False, context)}]
        result = _chat_json_messages(messages)
        label = result.get("label") if isinstance(result, dict) else result
        return _clean_label(label)
    except Exception as e:
        logger.warning(f"cluster labeling failed: {e}")
    return samples[0]["title"][:60] if samples else "cluster"


def _accepts_context(fn) -> bool:
    """Whether a (possibly monkeypatched) labeller takes the context arg."""
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    if any(p.kind == p.VAR_POSITIONAL or p.kind == p.VAR_KEYWORD for p in params):
        return True
    positional = [p for p in params if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    return len(positional) >= 2


def _invoke_labeller(samples: List[dict], context: dict) -> str:
    fn = _llm_label_cluster
    if _accepts_context(fn):
        return fn(samples, context)
    return fn(samples)


def _word_set(label: str) -> set:
    return set(re.findall(r"[a-z0-9]+", (label or "").lower()))


def is_similar_label(new_label: str, existing_labels) -> bool:
    """Near-duplicate test (legacy): one label contains the other, or their
    words overlap by Jaccard ≥ ``SIMILARITY_THRESHOLD``."""
    new_words = _word_set(new_label)
    if not new_words:
        return False
    for existing in existing_labels:
        existing_words = _word_set(existing)
        if not existing_words:
            continue
        if new_label in existing or existing in new_label:
            return True
        union = new_words | existing_words
        if union and len(new_words & existing_words) / len(union) >= SIMILARITY_THRESHOLD:
            return True
    return False


def prompt_labels(avoid, samples: List[dict], must: Optional[list] = None,
                  limit: int = MAX_PROMPT_LABELS) -> List[str]:
    """The taken labels one prompt lists: at most ``limit`` of ``avoid``.

    ``must`` (the labels an answer just collided with) always go in; the
    rest are the labels sharing the most words with the samples' titles and
    leads — the ones the model is likeliest to reach for — then
    alphabetical. Sorted, so equal inputs give an identical prompt."""
    must = [l for l in dict.fromkeys(must or []) if l]
    pool = set(avoid or ()) - set(must)
    room = max(limit - len(must), 0)
    if len(pool) > room:
        words = set()
        for s in samples:
            words |= _word_set(f"{s.get('title') or ''} {(s.get('text') or '')[:LEAD_TEXT_CHARS]}")
        ranked = sorted(pool, key=lambda l: (-len(_word_set(l) & words), l))
        pool = set(ranked[:room])
    return sorted(pool | set(must))


def similar_label(new_label: str, existing_labels) -> Optional[str]:
    """The first (alphabetical) label ``new_label`` nearly duplicates, or None."""
    for existing in sorted(existing_labels):
        if is_similar_label(new_label, (existing,)):
            return existing
    return None


def label_cluster(samples: List[dict], context: dict, seen: set, fallback: str,
                  avoid: Optional[set] = None) -> str:
    """One cluster's final label: ask with the taken labels listed, re-ask
    (``MAX_RELABEL_ATTEMPTS``) while the answer duplicates or overlaps one,
    then make an exact collision unique as the last resort. Records the
    label in ``seen``.

    ``seen`` is every label of the build (exact uniqueness is per topic
    set). ``avoid`` is the subset this cluster must not resemble — the
    labels drawn beside it; None = all of ``seen``. The prompt lists at most
    ``MAX_PROMPT_LABELS`` of them (``prompt_labels``), and a re-prompt names
    the label the previous answer collided with, so it is never the same
    request twice."""
    avoid = seen if avoid is None else avoid
    collided: List[str] = []

    def ask() -> str:
        listed = prompt_labels(avoid, samples, must=collided)
        return _clean_label(_invoke_labeller(samples, {**context, "existing_labels": listed}))

    label = ask()
    attempts = 0
    while label and attempts < MAX_RELABEL_ATTEMPTS:
        clash = label if label in seen else similar_label(label, avoid)
        if clash is None:
            break
        attempts += 1
        reason = "duplicate" if label in seen else "near-duplicate"
        logger.info(f"top-down: {reason} label {label!r}; re-prompting ({attempts}/{MAX_RELABEL_ATTEMPTS})")
        collided.append(clash)
        label = ask()
    if label and label in seen:
        logger.warning(f"top-down: label {label!r} still duplicates after re-prompting; disambiguating")
    return unique_label(label, seen, fallback=fallback)


# ─────────────────────────────────────────────────────────────────────
# The build
# ─────────────────────────────────────────────────────────────────────

def _layout_points(session: Session, dataset_id: int, item_ids: List[int]):
    """The promoted item layout and its points for ``item_ids``."""
    from shared.analysis.projection import get_promoted_projection

    projection = get_promoted_projection(session, dataset_id, "item")
    if projection is None:
        return None, {}
    points: dict = {}
    for start in range(0, len(item_ids), _IN_BATCH):
        for uid, x, y in (
            session.query(ProjectionPoint.unit_id, ProjectionPoint.x, ProjectionPoint.y)
            .filter(
                ProjectionPoint.projection_id == projection.id,
                ProjectionPoint.unit_id.in_(item_ids[start : start + _IN_BATCH]),
            )
            .all()
        ):
            points[uid] = (float(x), float(y))
    return projection, points


def _choose_cluster_space(setting: str, projection, points: dict, n_items: int) -> str:
    """``layout`` (the promoted 2D layout) or ``mid_dim`` (PCA of the item
    vectors). Auto picks the layout when it is UMAP — HDBSCAN on the
    rendered islands is what the legacy stage did and what makes the
    labels name what the viewer sees — and mid-dim otherwise. The layout
    needs a point for every item."""
    setting = (setting or "auto").lower()
    has_layout = projection is not None and len(points) == n_items and n_items > 0
    if setting == "layout":
        if has_layout:
            return "layout"
        logger.warning("top-down: layout clustering requested but the layout is incomplete; using mid-dim")
        return "mid_dim"
    if setting == "mid_dim":
        return "mid_dim"
    if has_layout and (projection.method or "").lower() == "umap":
        return "layout"
    return "mid_dim"


def _median_anchor(indices: Sequence[int], item_ids: List[int], points: dict):
    xs = sorted(points[item_ids[i]][0] for i in indices if item_ids[i] in points)
    ys = sorted(points[item_ids[i]][1] for i in indices if item_ids[i] in points)
    if not xs:
        return None, None
    return xs[len(xs) // 2], ys[len(ys) // 2]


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

    import numpy as np

    item_ids = [int(r[0]) for r in rows]
    V = np.asarray([r[1] for r in rows], dtype=float)
    items_by_id = {
        it.id: it
        for start in range(0, len(item_ids), _IN_BATCH)
        for it in session.query(Item).filter(Item.id.in_(item_ids[start : start + _IN_BATCH]))
    }
    items = [items_by_id[i] for i in item_ids]

    settings = resolve_topdown_settings(payload.get("settings") or {})
    method = _clustering_method(settings)
    projection, points = _layout_points(session, dataset_id, item_ids)
    cluster_space = _choose_cluster_space(
        settings.get("topdown_cluster_space"), projection, points, len(item_ids)
    )
    if cluster_space == "layout":
        X = np.asarray([points[i] for i in item_ids], dtype=float)
    else:
        X = _reduce_mid_dim(V)
    tree, info = build_cluster_tree(X, settings, method)
    info.update(
        cluster_space=cluster_space,
        mid_dims=int(X.shape[1]) if cluster_space == "mid_dim" else None,
        sample_size=int(settings["topdown_sample_size"]),
        layout_projection=projection.id if projection is not None else None,
    )
    if info.get("method") == "kmeans":
        # Historical param shape: the k that was used.
        info.setdefault("k", info.get("clusters"))
    logger.info(
        f"dataset {dataset_id}: top-down clustering {info['method']} in {cluster_space} → "
        f"{info['clusters']} clusters, {info['nodes']} nodes over {info['levels']} level(s)"
        + (f", {info['noise_assigned']} noise points attached" if info.get("noise_assigned") else "")
    )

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
        projection_id=payload.get("projection_id") or (projection.id if projection else None),
        # Stamped with the producer version so an audit never has to infer
        # the producer from the shape of ``params`` (shared/analysis/versions).
        params=stamp_topic_params(info),
    )
    session.add(topic_set)
    # Committed up front so a failed build leaves a 'failed' set carrying
    # its error (abandon_topic_set) rather than nothing — the trail the
    # operator needs when a map comes up without labels.
    session.commit()
    try:
        return _build_top_down(
            session, dataset_id, topic_set, prior, items, item_ids, V, tree, info,
            settings, points,
        )
    except Exception as exc:
        abandon_topic_set(session, topic_set.id, exc)
        raise


def _commit_keep_loaded(session: Session) -> None:
    """Seam: commit without expiring the build's loaded rows."""
    from shared.analysis.topics_bottom_up import _commit_keep_loaded as _commit

    _commit(session)


def _labels_beside(key: str, parent_of: dict, children_of: dict, labels_by_key: dict) -> set:
    """The labels a node's own must not resemble: the coarsest layer (the
    legend and the colours), its ancestors, and its siblings — what a viewer
    sees beside it. A cousin three branches away is not in the set, so the
    list stays the size of one neighbourhood however large the tree is."""
    keys = set(children_of.get(None, ())) | set(children_of.get(parent_of.get(key) or None, ()))
    up = parent_of.get(key)
    while up:
        keys.add(up)
        up = parent_of.get(up)
    keys.discard(key)
    return {labels_by_key[k] for k in keys if k in labels_by_key}


def _build_top_down(
    session: Session,
    dataset_id: int,
    topic_set: TopicSet,
    prior,
    items: List[Item],
    item_ids: List[int],
    V,
    tree: List[dict],
    info: dict,
    settings: dict,
    points: dict,
) -> dict:
    sample_size = int(settings["topdown_sample_size"])
    levels = int(info.get("levels") or 1)
    context = _dataset_context(session, dataset_id)
    item_type = context.get("description") or "document"
    titles_all = {it.id: (it.title or it.native_id or "") for it in items}
    boilerplate = title_boilerplate(list(titles_all.values()))
    if boilerplate:
        logger.info(f"dataset {dataset_id}: title boilerplate stripped from prompts: {boilerplate}")

    # Samples for every node, fetched in one pass.
    for node in tree:
        node["sample_idx"] = nearest_to_centroid(V, node["indices"], sample_size)
    sampled_ids = sorted({item_ids[i] for node in tree for i in node["sample_idx"]})
    leads = _lead_texts(session, sampled_ids, titles_all)
    images = _lead_images(session, sampled_ids)

    seen_labels: set = set()
    labels_by_key: Dict[str, str] = {}
    parent_of = {n["key"]: n["parent"] for n in tree}
    children_of: Dict[Optional[str], List[str]] = {}
    for n in tree:
        children_of.setdefault(n["parent"] or None, []).append(n["key"])
    nodes_by_key: Dict[str, TopicNode] = {}
    created = 0
    # Coarsest first: its labels are the "already used" list for the finer
    # levels (the legacy all_prior_labels), and parents must exist before
    # children reference them.
    for node in sorted(tree, key=lambda n: (n["depth"], n["key"])):
        members = node["indices"]
        samples = [
            {
                "title": strip_title_boilerplate(titles_all[item_ids[i]], boilerplate)
                or titles_all[item_ids[i]],
                "text": leads.get(item_ids[i]),
                "image": images.get(item_ids[i]),
            }
            for i in node["sample_idx"]
        ]
        label = label_cluster(
            samples,
            {
                "item_type": item_type,
                "description": context.get("description"),
                "cluster_size": len(members),
            },
            seen_labels,
            fallback=f"cluster {created + 1}",
            avoid=_labels_beside(node["key"], parent_of, children_of, labels_by_key),
        )
        labels_by_key[node["key"]] = label
        parent = nodes_by_key.get(node["parent"]) if node["parent"] else None
        row = TopicNode(
            topic_set_id=topic_set.id,
            canonical_text=label,
            aliases=[],
            parent_id=parent.id if parent is not None else None,
            level=levels - 1 - node["depth"],
            member_count=len(members),
            embedding=[float(v) for v in V[members].mean(axis=0)],
        )
        session.add(row)
        session.flush()
        nodes_by_key[node["key"]] = row
        session.bulk_save_objects(
            [
                TopicMember(topic_id=row.id, unit_id=item_ids[i], weight=1.0, provenance="assign")
                for i in members
            ]
        )
        row.anchor_x, row.anchor_y = _median_anchor(members, item_ids, points)
        dates = [items[i].event_date for i in members if items[i].event_date]
        row.span_start = min(dates) if dates else None
        row.span_end = max(dates) if dates else None
        created += 1
        logger.info(
            f"dataset {dataset_id}: cluster {node['key']} ({len(members)} items, level "
            f"{levels - 1 - node['depth']}) → {label!r}"
        )
        # Commit per node: the next label is a provider call (seconds to
        # minutes on a local model), and a transaction held across the whole
        # tree both risks Postgres' idle-in-transaction timeout and hides the
        # nodes from /progress, which counts them ("Labelling · 312/1494
        # clusters"). The set stays 'building' until the end, so no reader
        # serves it early; a failed build drops its nodes (abandon_topic_set).
        _commit_keep_loaded(session)

    # Rank by raw member count (D22).
    nodes = session.query(TopicNode).filter(TopicNode.topic_set_id == topic_set.id).all()
    for rank, node in enumerate(
        sorted(nodes, key=lambda n: (-n.member_count, n.canonical_text)), start=1
    ):
        node.rank = rank

    topic_set.state = "ready"
    if prior is not None:
        prior.state = "retired"  # producer-scoped: bottom_up/user untouched
    session.commit()
    top_level = sum(1 for n in tree if n["depth"] == 0)
    append_event(
        session, dataset_id, "topics_updated",
        {"set": topic_set.id, "producer": "top_down", "clusters": top_level, "nodes": created},
    )
    return {
        "topic_set": topic_set.id,
        "clusters": top_level,
        "nodes": created,
        "levels": levels,
        "method": info.get("method"),
        "cluster_space": info.get("cluster_space"),
        "k": int(info.get("k") or top_level),
    }


# ─────────────────────────────────────────────────────────────────────
# Streaming assignment
# ─────────────────────────────────────────────────────────────────────

def _set_nodes(session: Session, topic_set_id: int) -> List[TopicNode]:
    return (
        session.query(TopicNode)
        .filter(TopicNode.topic_set_id == topic_set_id)
        .order_by(TopicNode.level.desc(), TopicNode.id)
        .all()
    )


def _raw_centroids(session: Session, nodes: List[TopicNode], space_id: int) -> dict:
    """Raw-space unit centroid per node from (a bounded sample of) its
    current members' vectors; nodes without an embedded member are absent
    (they cannot attract)."""
    import numpy as np

    out: dict = {}
    for node in nodes:
        member_vecs = [
            v
            for (v,) in session.query(ItemEmbedding.vector)
            .join(TopicMember, TopicMember.unit_id == ItemEmbedding.item_id)
            .filter(TopicMember.topic_id == node.id, ItemEmbedding.space_id == space_id)
            .limit(500)
            .all()
        ]
        if member_vecs:
            c = np.asarray(member_vecs, dtype=float).mean(axis=0)
            out[node.id] = c / (np.linalg.norm(c) + 1e-12)
    return out


@step("topics_assign")
def topics_assign(session: Session, payload: dict) -> dict:
    """Streaming assignment for the top-down producer (the ADR-072 "per-batch
    nearest-centroid assignment" follow-up): items that arrived AFTER the
    ready set was built (an append, a live sync, a push batch) join the
    coarsest node whose members they are nearest to — cosine between the
    item's vector and the node's mean member vector in the RAW space — and
    then descend the hierarchy the same way, so they are members at every
    level like the items of the build. Retracted items leave every node.
    Member counts, ranks and date spans recount. A full rebuild
    (``topics_top_down``) still runs on refits."""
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
    nodes = _set_nodes(session, topic_set.id)
    if not nodes:
        return {"skipped": "top-down set has no nodes"}
    node_ids = [n.id for n in nodes]
    top_level = max(n.level for n in nodes)
    top_nodes = [n for n in nodes if n.level == top_level]
    children: Dict[int, List[TopicNode]] = {}
    for n in nodes:
        if n.parent_id is not None:
            children.setdefault(n.parent_id, []).append(n)

    removed = 0
    if retracted_ids:
        for start in range(0, len(retracted_ids), _IN_BATCH):
            removed += (
                session.query(TopicMember)
                .filter(
                    TopicMember.topic_id.in_(node_ids),
                    TopicMember.unit_id.in_(retracted_ids[start : start + _IN_BATCH]),
                )
                .delete(synchronize_session=False)
            )

    assigned = 0
    if item_ids:
        already = set()
        for start in range(0, len(item_ids), _IN_BATCH):
            already |= {
                uid
                for (uid,) in session.query(TopicMember.unit_id).filter(
                    TopicMember.topic_id.in_(node_ids),
                    TopicMember.unit_id.in_(item_ids[start : start + _IN_BATCH]),
                )
            }
        todo = [i for i in item_ids if i not in already]
        rows = []
        for start in range(0, len(todo), _IN_BATCH):
            rows += (
                session.query(Item.id, ItemEmbedding.vector)
                .join(ItemEmbedding, ItemEmbedding.item_id == Item.id)
                .filter(
                    Item.id.in_(todo[start : start + _IN_BATCH]),
                    Item.dataset_id == dataset_id,
                    Item.lifecycle == "active",
                    ItemEmbedding.space_id == space_id,
                )
                .all()
            )
        if rows:
            centroids = _raw_centroids(session, nodes, space_id)

            def _nearest(candidates: List[TopicNode], v):
                options = [(c, centroids[c.id]) for c in candidates if c.id in centroids]
                if not options:
                    return None
                sims = [float(np.dot(vec, v)) for _, vec in options]
                return options[int(np.argmax(sims))][0]

            new_rows = []
            for item_id, vector in rows:
                v = np.asarray(vector, dtype=float)
                v = v / (np.linalg.norm(v) + 1e-12)
                node = _nearest(top_nodes, v)
                if node is None:
                    continue
                while node is not None:
                    new_rows.append(
                        TopicMember(topic_id=node.id, unit_id=item_id, weight=1.0, provenance="assign")
                    )
                    node = _nearest(children.get(node.id, []), v)
                assigned += 1
            if new_rows:
                session.bulk_save_objects(new_rows)
    session.flush()

    # Recount, re-rank and re-span every node (cheap: grouped queries).
    from sqlalchemy import func as _func

    counts = dict(
        session.query(TopicMember.topic_id, _func.count(TopicMember.unit_id))
        .join(Item, Item.id == TopicMember.unit_id)
        .filter(TopicMember.topic_id.in_(node_ids), Item.lifecycle == "active")
        .group_by(TopicMember.topic_id)
        .all()
    )
    spans = {
        tid: (lo, hi)
        for tid, lo, hi in session.query(
            TopicMember.topic_id, _func.min(Item.event_date), _func.max(Item.event_date)
        )
        .join(Item, Item.id == TopicMember.unit_id)
        .filter(TopicMember.topic_id.in_(node_ids), Item.lifecycle == "active")
        .group_by(TopicMember.topic_id)
        .all()
    }
    for node in nodes:
        node.member_count = int(counts.get(node.id, 0))
        node.span_start, node.span_end = spans.get(node.id, (None, None))
    for rank, node in enumerate(
        sorted(nodes, key=lambda n: (-n.member_count, n.canonical_text)), start=1
    ):
        node.rank = rank
    session.commit()
    if assigned or removed:
        append_event(
            session, dataset_id, "topics_updated",
            {"set": topic_set.id, "producer": "top_down", "assigned": assigned, "removed": removed},
        )
    return {"topic_set": topic_set.id, "assigned": assigned, "removed": removed}
