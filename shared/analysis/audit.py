"""Audit of the v2 analysis plane: what each dataset's layout and topic
sets were built with, and why they are stale (ADR-072 follow-up).

The embeddings of a v2 dataset are frozen in its primary space and never
rebuilt; everything above them — the promoted item layout and the topic
sets — is derived and can be regenerated from the stored vectors
(``shared.ingest.engine.schedule_analysis_rebuild``). This module answers,
per dataset, whether that regeneration is worth running:

- ``current``        — layout and every selected producer's set carry the
                       current stamps (``shared/analysis/versions.py``).
- ``stale_layout``   — the promoted layout is not what a new fit would be
                       (PCA promoted while umap-learn is installed and the
                       dataset does not pin PCA), or there is none.
- ``stale_topics``   — a selected producer's latest ready set was built by
                       the placeholder producer (``kmeans_mid_dim``) or
                       carries no / an older ``producer_version``.
- ``missing_producer`` — a producer the current resolver selects has no
                       ``ready`` set although the dataset has items.
- ``busy``           — the dataset is not ``complete`` or has active jobs.
- ``blocked``        — bottom-up is selected and the frozen space's provider
                       has no API key configured right now (bottom-up embeds
                       topic names in that space; top-down calls no
                       embedding provider).
- ``legacy``         — not a v2 dataset; listed and otherwise skipped.

Two halves: ``collect_facts`` reads the rows (v2 tables through the ORM,
the legacy ``dataset`` row through plain SQL so the module stays
import-safe), ``classify`` is pure over those facts — the unit tests feed
it hand-built facts. ``main`` is the CLI behind ``make audit-analysis``.
"""

import argparse
import dataclasses
import json
import logging
import math
import re
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from .versions import (
    LAYOUT_VERSION,
    TOPIC_PRODUCER_VERSION,
    layout_version as read_layout_version,
    topic_producer_version,
)

logger = logging.getLogger(__name__)

#: v2 source adapters that keep syncing on their own schedule. A refresh
#: of such a dataset can race a sync (``refresh.py`` skips them unless
#: asked); ``upload`` and ``generate`` sources are static once built.
LIVE_ADAPTERS = frozenset({"git", "push", "gdrive", "folder"})

#: The placeholder top-down producer's ``params.method``.
PLACEHOLDER_METHOD = "kmeans_mid_dim"

#: The labeller's last-resort collision suffix (``topic_labels.unique_label``).
SUFFIX_RE = re.compile(r" \(\d+\)$")

#: Estimation knobs (rough, for an operator deciding whether to run).
TOP_DOWN_CALLS_PER_NODE = 1.5
BOTTOM_UP_CONSTANT_CALLS = 10
MAX_TOP_LEVEL_CLUSTERS = 50
SUBCLUSTERS_PER_LEVEL = 2.5

#: Providers whose embedding calls need a key; others (Ollama, the test
#: provider) are reachable without one.
KEYED_PROVIDERS = frozenset(
    {"openai", "azure-openai", "anthropic", "gemini", "cohere", "huggingface"}
)
KEYLESS_PROVIDERS = frozenset({"ollama", "test", "provided"})

CLASSIFICATIONS = (
    "legacy",
    "busy",
    "blocked",
    "stale_topics",
    "missing_producer",
    "stale_layout",
    "current",
)
STALE_FLAGS = ("stale_layout", "stale_topics", "missing_producer")


# ─────────────────────────────────────────────────────────────────────
# Facts (what the rows say)
# ─────────────────────────────────────────────────────────────────────


@dataclasses.dataclass
class DatasetRow:
    """The legacy ``dataset`` row, read through plain SQL (no ORM import)."""

    id: int
    name: Optional[str] = None
    slug: Optional[str] = None
    status: Optional[str] = None
    data_type: Optional[str] = None
    source_type: Optional[str] = None
    public: bool = False
    settings: dict = dataclasses.field(default_factory=dict)

    @property
    def engine(self) -> str:
        return "v2" if (self.settings or {}).get("engine") == "v2" else "legacy"

    @classmethod
    def from_mapping(cls, row) -> "DatasetRow":
        settings = row.get("settings")
        if isinstance(settings, str):
            try:
                settings = json.loads(settings)
            except ValueError:
                settings = {}
        return cls(
            id=int(row["id"]),
            name=row.get("name"),
            slug=row.get("slug"),
            status=row.get("status"),
            data_type=row.get("data_type"),
            source_type=row.get("source_type"),
            public=bool(row.get("public")),
            settings=settings if isinstance(settings, dict) else {},
        )

    @classmethod
    def from_record(cls, dataset) -> "DatasetRow":
        """From a legacy ORM ``Dataset`` (or any object with its fields)."""
        return cls(
            id=int(dataset.id),
            name=getattr(dataset, "name", None),
            slug=getattr(dataset, "slug", None),
            status=getattr(dataset, "status", None),
            data_type=getattr(dataset, "data_type", None),
            source_type=getattr(dataset, "source_type", None),
            public=bool(getattr(dataset, "public", False)),
            settings=dict(getattr(dataset, "settings", None) or {}),
        )


@dataclasses.dataclass
class SpaceFacts:
    id: int
    provider: str
    model: str
    dims: int
    #: True / False when known; None when this process cannot tell.
    provider_configured: Optional[bool] = None

    @property
    def frozen(self) -> bool:
        return bool(self.dims)


@dataclasses.dataclass
class LayoutFacts:
    id: int
    generation: int
    method: str
    state: str
    params: dict = dataclasses.field(default_factory=dict)

    @property
    def version(self) -> int:
        return read_layout_version(self.params)

    @property
    def fitted_units(self) -> Optional[int]:
        return (self.params or {}).get("fitted_units")


@dataclasses.dataclass
class TopicSetFacts:
    id: int
    producer: str
    state: str
    generation: int
    params: dict = dataclasses.field(default_factory=dict)
    node_count: int = 0
    levels: int = 0
    suffixed_labels: int = 0

    @property
    def version(self) -> int:
        return topic_producer_version(self.params)

    @property
    def method(self) -> Optional[str]:
        return (self.params or {}).get("method")

    @property
    def placeholder(self) -> bool:
        return self.method == PLACEHOLDER_METHOD

    def summary(self) -> dict:
        p = self.params or {}
        out = {
            k: p.get(k)
            for k in ("method", "k", "clusters", "levels", "nodes", "cluster_space", "producer_version")
            if p.get(k) is not None
        }
        if p.get("error"):
            out["error"] = str(p["error"])[:120]
        return out


@dataclasses.dataclass
class AuditFacts:
    dataset: DatasetRow
    item_count: int = 0
    space: Optional[SpaceFacts] = None
    layout: Optional[LayoutFacts] = None
    topic_sets: List[TopicSetFacts] = dataclasses.field(default_factory=list)
    active_jobs: int = 0
    #: Active items whose cached extraction is missing or hash-stale.
    extraction_misses: int = 0
    adapter_type: Optional[str] = None
    umap_available: bool = False
    #: What ``resolve_projection_method`` answers for this dataset here.
    projection_method: str = "pca"
    #: The producers a refresh would build (``resolve_topic_modes`` or an
    #: explicit request).
    selected_producers: Tuple[str, ...] = ("top_down",)


# ─────────────────────────────────────────────────────────────────────
# The audit (pure over the facts)
# ─────────────────────────────────────────────────────────────────────


@dataclasses.dataclass
class AnalysisAudit:
    dataset_id: int
    name: Optional[str]
    slug: Optional[str]
    engine: str
    status: Optional[str]
    public: bool
    data_type: Optional[str]
    adapter_type: Optional[str]
    live: bool
    item_count: int
    space: Optional[SpaceFacts]
    layout: Optional[LayoutFacts]
    topic_sets: List[TopicSetFacts]
    selected_producers: Tuple[str, ...]
    row_topic_mode: Optional[str]
    row_topic_methods: Optional[list]
    active_jobs: int
    umap_available: bool
    projection_method: str
    classification: str
    flags: List[str]
    reasons: List[str]
    estimated_chat_calls: Dict[str, int]

    @property
    def needs_refresh(self) -> bool:
        return (
            self.engine == "v2"
            and any(f in STALE_FLAGS for f in self.flags)
            and "busy" not in self.flags
            and "blocked" not in self.flags
        )

    def latest_ready(self, producer: str) -> Optional[TopicSetFacts]:
        return latest_ready_set(self.topic_sets, producer)

    def to_dict(self) -> dict:
        return {
            "dataset_id": self.dataset_id,
            "name": self.name,
            "slug": self.slug,
            "engine": self.engine,
            "status": self.status,
            "public": self.public,
            "data_type": self.data_type,
            "adapter_type": self.adapter_type,
            "live": self.live,
            "item_count": self.item_count,
            "space": (
                {
                    "id": self.space.id,
                    "provider": self.space.provider,
                    "model": self.space.model,
                    "dims": self.space.dims,
                    "frozen": self.space.frozen,
                    "provider_configured": self.space.provider_configured,
                }
                if self.space
                else None
            ),
            "layout": (
                {
                    "id": self.layout.id,
                    "generation": self.layout.generation,
                    "method": self.layout.method,
                    "state": self.layout.state,
                    "layout_version": self.layout.version,
                    "fitted_units": self.layout.fitted_units,
                    "umap_available": self.umap_available,
                    "new_fit_method": self.projection_method,
                }
                if self.layout
                else None
            ),
            "topic_sets": [
                {
                    "id": ts.id,
                    "producer": ts.producer,
                    "state": ts.state,
                    "generation": ts.generation,
                    "producer_version": ts.version,
                    "params": ts.summary(),
                    "node_count": ts.node_count,
                    "levels": ts.levels,
                    "suffixed_labels": ts.suffixed_labels,
                }
                for ts in self.topic_sets
            ],
            "selected_producers": list(self.selected_producers),
            "row_topic_mode": self.row_topic_mode,
            "row_topic_methods": self.row_topic_methods,
            "active_jobs": self.active_jobs,
            "classification": self.classification,
            "flags": list(self.flags),
            "reasons": list(self.reasons),
            "needs_refresh": self.needs_refresh,
            "estimated_chat_calls": dict(self.estimated_chat_calls),
        }


def latest_ready_set(
    topic_sets: Iterable[TopicSetFacts], producer: str
) -> Optional[TopicSetFacts]:
    ready = [ts for ts in topic_sets if ts.producer == producer and ts.state == "ready"]
    if not ready:
        return None
    return max(ready, key=lambda ts: (ts.generation, ts.id))


def estimate_top_down_nodes(item_count: int, settings: Optional[dict] = None) -> int:
    """A rough node count for a top-down build: top-level clusters
    (√(n/2), 2–50, or an explicit ``kmeans_k``) times the legacy hierarchy
    rule (one sub-level per decade, ~2.5 children each)."""
    from .topics_top_down import compute_hierarchy_depth

    n = max(0, int(item_count or 0))
    if n < 2:
        return 0
    settings = settings or {}
    k = settings.get("kmeans_n_clusters") or settings.get("kmeans_k")
    try:
        top = int(k) if k not in (None, "", "auto") else 0
    except (TypeError, ValueError):
        top = 0
    if top <= 0:
        top = max(2, min(MAX_TOP_LEVEL_CLUSTERS, int(round(math.sqrt(n / 2)))))
    depth = compute_hierarchy_depth(n)
    nodes = 0.0
    layer = float(top)
    for _ in range(depth):
        nodes += layer
        layer *= SUBCLUSTERS_PER_LEVEL
    return int(round(min(nodes, n)))


def estimate_chat_calls(facts: AuditFacts) -> Dict[str, int]:
    """Top-down ≈ expected nodes × 1.5 (one label call per node plus the
    re-prompts); bottom-up = items whose cached extraction is missing or
    stale, plus a small constant for canonicalisation groups."""
    out: Dict[str, int] = {}
    if "top_down" in facts.selected_producers:
        current = latest_ready_set(facts.topic_sets, "top_down")
        nodes = None
        if current is not None and not current.placeholder:
            nodes = (current.params or {}).get("nodes") or current.node_count or None
        if not nodes:
            nodes = estimate_top_down_nodes(facts.item_count, facts.dataset.settings)
        out["top_down"] = int(math.ceil(nodes * TOP_DOWN_CALLS_PER_NODE)) if nodes else 0
    if "bottom_up" in facts.selected_producers:
        out["bottom_up"] = int(facts.extraction_misses) + (
            BOTTOM_UP_CONSTANT_CALLS if facts.item_count else 0
        )
    out["total"] = sum(v for k, v in out.items() if k != "total")
    return out


def classify(facts: AuditFacts) -> AnalysisAudit:
    """The staleness classification over collected facts. Pure."""
    ds = facts.dataset
    settings = ds.settings or {}
    flags: List[str] = []
    reasons: List[str] = []
    adapter = facts.adapter_type
    live = adapter in LIVE_ADAPTERS or ds.data_type == "live_folder"

    base = dict(
        dataset_id=ds.id,
        name=ds.name,
        slug=ds.slug,
        engine=ds.engine,
        status=ds.status,
        public=ds.public,
        data_type=ds.data_type,
        adapter_type=adapter,
        live=live,
        item_count=facts.item_count,
        space=facts.space,
        layout=facts.layout,
        topic_sets=list(facts.topic_sets),
        selected_producers=tuple(facts.selected_producers),
        row_topic_mode=settings.get("topic_mode"),
        row_topic_methods=settings.get("topic_methods"),
        active_jobs=facts.active_jobs,
        umap_available=facts.umap_available,
        projection_method=facts.projection_method,
    )

    if ds.engine != "v2":
        return AnalysisAudit(
            **base,
            classification="legacy",
            flags=["legacy"],
            reasons=["legacy engine dataset; the audit covers v2 datasets only"],
            estimated_chat_calls={"total": 0},
        )

    if (ds.status or "") == "error":
        # A failed build is not in flight: with no active jobs the dataset
        # is refreshable (the rebuild is what recovers it), so it is judged
        # like a complete one. Jobs still queued / running make it busy below.
        reasons.append("status is 'error' (a build failed; a refresh rebuilds what is missing)")
    elif (ds.status or "") != "complete":
        flags.append("busy")
        reasons.append(f"status is {ds.status!r}, not 'complete'")
    if facts.active_jobs:
        if "busy" not in flags:
            flags.append("busy")
        reasons.append(f"{facts.active_jobs} queued/running job(s)")

    if facts.space is None:
        reasons.append("no primary embedding space (nothing to rebuild from)")
    elif not facts.space.frozen:
        reasons.append(
            f"embedding space {facts.space.provider}/{facts.space.model} is not frozen "
            "(dims 0: nothing embedded yet)"
        )

    # Layout
    if facts.layout is None:
        if facts.item_count:
            flags.append("stale_layout")
            reasons.append("no promoted item layout")
    else:
        lay = facts.layout
        if lay.method != facts.projection_method:
            flags.append("stale_layout")
            why = (
                "umap-learn is installed and the dataset does not pin pca"
                if facts.projection_method == "umap"
                else f"the dataset / deployment now resolves to {facts.projection_method}"
            )
            reasons.append(
                f"promoted layout generation {lay.generation} is {lay.method}; "
                f"a new fit would be {facts.projection_method} ({why})"
            )
        elif lay.version < LAYOUT_VERSION:
            reasons.append(
                f"promoted layout generation {lay.generation} ({lay.method}) carries no "
                f"layout_version stamp (fitted before the stamps); its method is current"
            )

    # Topic sets, per selected producer
    for producer in facts.selected_producers:
        current = latest_ready_set(facts.topic_sets, producer)
        if current is None:
            if facts.item_count >= 2:
                flags.append("missing_producer")
                failed = [ts for ts in facts.topic_sets if ts.producer == producer and ts.state == "failed"]
                tail = ""
                if failed:
                    err = (failed[-1].params or {}).get("error")
                    tail = f" (last build failed: {str(err)[:100]})" if err else " (last build failed)"
                reasons.append(f"{producer}: selected but no ready topic set{tail}")
            continue
        label = f"{producer}: set {current.id} (generation {current.generation})"
        if current.placeholder:
            flags.append("stale_topics")
            reasons.append(
                f"{label} was built by the placeholder producer ({PLACEHOLDER_METHOD}, "
                f"k={current.params.get('k')}, no hierarchy)"
            )
        elif current.version < TOPIC_PRODUCER_VERSION:
            flags.append("stale_topics")
            stamp = (
                "carries no producer_version stamp (built before the stamps)"
                if "producer_version" not in (current.params or {})
                else f"is stamped producer_version {current.version} (current {TOPIC_PRODUCER_VERSION})"
            )
            reasons.append(f"{label} {stamp}")
        if current.suffixed_labels:
            reasons.append(
                f"{label}: {current.suffixed_labels} of {current.node_count} labels end in a "
                f"' (n)' collision suffix"
            )

    # Producers with a ready set that the resolver no longer selects.
    for producer in sorted({ts.producer for ts in facts.topic_sets}):
        if producer in facts.selected_producers or producer == "user":
            continue
        if latest_ready_set(facts.topic_sets, producer) is not None:
            reasons.append(
                f"{producer}: has a ready set but the current resolver does not select it "
                f"(row topic_mode={settings.get('topic_mode')!r}, "
                f"topic_methods={settings.get('topic_methods')!r})"
            )

    # Blocked: bottom-up embeds topic names in the frozen space.
    if "bottom_up" in facts.selected_producers and facts.space is not None:
        if facts.space.provider_configured is False:
            flags.append("blocked")
            reasons.append(
                f"bottom_up selected but the frozen space's provider "
                f"{facts.space.provider!r} has no API key configured here"
            )
        elif facts.space.provider_configured is None:
            reasons.append(
                f"could not tell whether provider {facts.space.provider!r} has a key "
                "configured (bottom_up needs one)"
            )

    classification = next((c for c in CLASSIFICATIONS if c in flags), "current")
    return AnalysisAudit(
        **base,
        classification=classification,
        flags=flags,
        reasons=reasons,
        estimated_chat_calls=estimate_chat_calls(facts),
    )


# ─────────────────────────────────────────────────────────────────────
# Collecting the facts
# ─────────────────────────────────────────────────────────────────────


def default_provider_configured(provider: Optional[str]) -> Optional[bool]:
    """Whether THIS process could call ``provider`` for embeddings right
    now (AI Settings key → env var). None when it cannot tell."""
    if not provider:
        return None
    if provider in KEYLESS_PROVIDERS:
        return True
    if provider not in KEYED_PROVIDERS:
        return None
    try:
        from shared.ai_client.settings import get_api_key_for_provider

        return bool(get_api_key_for_provider(provider))
    except Exception as exc:  # no legacy DB / settings table here
        logger.debug(f"provider key check for {provider!r} unavailable: {exc}")
        return None


def collect_facts(
    session,
    dataset,
    *,
    producers: Optional[Sequence[str]] = None,
    umap: Optional[bool] = None,
    provider_configured: Optional[Callable[[str], Optional[bool]]] = None,
) -> AuditFacts:
    """Read everything ``classify`` needs for one dataset.

    ``dataset``: a ``DatasetRow`` or a legacy ``Dataset`` record.
    ``producers``: evaluate against these instead of the resolver's answer
    (the refresh driver passes the producers it was asked to build).
    ``umap``: umap-learn availability (default: this process's answer —
    run the audit where the workers run).
    """
    from sqlalchemy import func, or_

    from shared.database.v2.models import (
        EmbeddingSpace,
        Item,
        ItemTopicExtraction,
        Job,
        Source,
        TopicNode,
        TopicSet,
    )
    from shared.ingest.engine import resolve_topic_modes

    from .projection import get_promoted_projection, resolve_projection_method, umap_available

    row = dataset if isinstance(dataset, DatasetRow) else DatasetRow.from_record(dataset)
    settings = row.settings or {}
    has_umap = umap_available() if umap is None else bool(umap)
    facts = AuditFacts(
        dataset=row,
        umap_available=has_umap,
        projection_method=resolve_projection_method(settings, available=has_umap),
        selected_producers=tuple(producers) if producers else tuple(resolve_topic_modes(settings)),
    )
    if row.engine != "v2":
        return facts

    facts.item_count = int(
        session.query(func.count(Item.id))
        .filter(Item.dataset_id == row.id, Item.lifecycle == "active")
        .scalar()
        or 0
    )
    source = (
        session.query(Source.adapter_type)
        .filter(Source.dataset_id == row.id)
        .order_by(Source.id)
        .first()
    )
    facts.adapter_type = source[0] if source else None

    space = (
        session.query(EmbeddingSpace)
        .filter(EmbeddingSpace.dataset_id == row.id, EmbeddingSpace.is_primary.is_(True))
        .order_by(EmbeddingSpace.id)
        .first()
    )
    if space is not None:
        check = provider_configured or default_provider_configured
        facts.space = SpaceFacts(
            id=space.id,
            provider=space.provider,
            model=space.model,
            dims=int(space.dims or 0),
            provider_configured=check(space.provider),
        )

    promoted = get_promoted_projection(session, row.id, "item")
    if promoted is not None:
        facts.layout = LayoutFacts(
            id=promoted.id,
            generation=int(promoted.generation or 0),
            method=promoted.method,
            state=promoted.state,
            params=dict(promoted.params or {}),
        )

    sets = (
        session.query(TopicSet)
        .filter(TopicSet.dataset_id == row.id)
        .order_by(TopicSet.id)
        .all()
    )
    for ts in sets:
        tsf = TopicSetFacts(
            id=ts.id,
            producer=ts.producer,
            state=ts.state,
            generation=int(ts.generation or 0),
            params=dict(ts.params or {}),
        )
        if ts.state in ("ready", "building", "failed"):
            node_count, levels = (
                session.query(func.count(TopicNode.id), func.count(func.distinct(TopicNode.level)))
                .filter(TopicNode.topic_set_id == ts.id)
                .one()
            )
            tsf.node_count = int(node_count or 0)
            tsf.levels = int(levels or 0)
            if tsf.node_count:
                tsf.suffixed_labels = int(
                    session.query(func.count(TopicNode.id))
                    .filter(
                        TopicNode.topic_set_id == ts.id,
                        TopicNode.canonical_text.op("~")(SUFFIX_RE.pattern),
                    )
                    .scalar()
                    or 0
                )
        facts.topic_sets.append(tsf)

    facts.active_jobs = int(
        session.query(func.count(Job.id))
        .filter(Job.dataset_id == row.id, Job.state.in_(("queued", "running")))
        .scalar()
        or 0
    )
    facts.extraction_misses = int(
        session.query(func.count(Item.id))
        .outerjoin(ItemTopicExtraction, ItemTopicExtraction.item_id == Item.id)
        .filter(
            Item.dataset_id == row.id,
            Item.lifecycle == "active",
            or_(
                ItemTopicExtraction.item_id.is_(None),
                ItemTopicExtraction.content_hash != Item.content_hash,
            ),
        )
        .scalar()
        or 0
    )
    return facts


def audit_dataset(session, dataset, **kwargs) -> AnalysisAudit:
    """``classify(collect_facts(...))`` for one dataset."""
    return classify(collect_facts(session, dataset, **kwargs))


# ─────────────────────────────────────────────────────────────────────
# Dataset selection (legacy table through plain SQL)
# ─────────────────────────────────────────────────────────────────────

DATASET_COLUMNS = "id, name, slug, status, data_type, source_type, public, settings"


def list_datasets(
    session,
    ids: Optional[Sequence[int]] = None,
    public_only: bool = False,
    v2_only: bool = False,
) -> List[DatasetRow]:
    """The legacy ``dataset`` rows an audit covers, oldest id first."""
    from sqlalchemy import bindparam, text

    sql = f"SELECT {DATASET_COLUMNS} FROM dataset"
    clauses = []
    params: dict = {}
    stmt_binds = []
    if ids:
        clauses.append("id IN :ids")
        params["ids"] = [int(i) for i in ids]
        stmt_binds.append(bindparam("ids", expanding=True))
    if public_only:
        clauses.append("public = TRUE")
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id"
    stmt = text(sql)
    if stmt_binds:
        stmt = stmt.bindparams(*stmt_binds)
    rows = [DatasetRow.from_mapping(r) for r in session.execute(stmt, params).mappings()]
    if v2_only:
        rows = [r for r in rows if r.engine == "v2"]
    return rows


def audit_datasets(
    session,
    ids: Optional[Sequence[int]] = None,
    public_only: bool = False,
    producers: Optional[Sequence[str]] = None,
    umap: Optional[bool] = None,
) -> List[AnalysisAudit]:
    return [
        audit_dataset(session, row, producers=producers, umap=umap)
        for row in list_datasets(session, ids=ids, public_only=public_only)
    ]


# ─────────────────────────────────────────────────────────────────────
# Boot-time hint
# ─────────────────────────────────────────────────────────────────────


def stale_summary(audits: Iterable[AnalysisAudit]) -> dict:
    v2 = [a for a in audits if a.engine == "v2"]
    stale = [a for a in v2 if a.needs_refresh]
    by_class: Dict[str, int] = {}
    for a in v2:
        by_class[a.classification] = by_class.get(a.classification, 0) + 1
    return {
        "v2_total": len(v2),
        "stale": len(stale),
        "stale_ids": [a.dataset_id for a in stale],
        "by_classification": by_class,
    }


def stale_hint_message(summary: dict) -> Optional[str]:
    """The one INFO line a service logs at boot; None when nothing is stale."""
    if not summary.get("stale"):
        return None
    ids = summary.get("stale_ids") or []
    shown = ", ".join(str(i) for i in ids[:10]) + (", …" if len(ids) > 10 else "")
    return (
        f"analysis plane: {summary['stale']} of {summary['v2_total']} v2 dataset(s) carry a "
        f"layout or topic sets built before the current producers (ids {shown}) — "
        f"run `make audit-analysis` to see why and `make refresh-analysis` to rebuild "
        f"them from the stored embeddings (nothing is refreshed automatically)"
    )


def log_stale_analysis_hint(log=None, session_factory=None) -> Optional[dict]:
    """Audit every v2 dataset and log ``stale_hint_message`` once. Never
    raises: a boot must not fail on a reporting line. ``session_factory``
    defaults to the legacy ``get_database`` (seam for tests)."""
    log = log or logger
    try:
        if session_factory is None:
            from shared.database.database import get_database

            def session_factory():
                return next(get_database())

        with session_factory() as session:
            rows = list_datasets(session, v2_only=True)
            audits = [audit_dataset(session, row) for row in rows]
        summary = stale_summary(audits)
        message = stale_hint_message(summary)
        if message:
            log.info(message)
        else:
            log.info(
                f"analysis plane: {summary['v2_total']} v2 dataset(s), none with stale analysis"
            )
        return summary
    except Exception as exc:
        log.debug(f"analysis plane audit skipped at boot: {exc}")
        return None


# ─────────────────────────────────────────────────────────────────────
# Rendering + CLI
# ─────────────────────────────────────────────────────────────────────


def _trunc(text: Optional[str], width: int) -> str:
    text = str(text or "")
    return text if len(text) <= width else text[: width - 1] + "…"


def _layout_cell(a: AnalysisAudit) -> str:
    if a.engine != "v2":
        return "-"
    if a.layout is None:
        return "none"
    return f"{a.layout.method} g{a.layout.generation} v{a.layout.version}"


def _topics_cell(a: AnalysisAudit) -> str:
    if a.engine != "v2":
        return "-"
    parts = []
    producers = list(a.selected_producers) + sorted(
        {ts.producer for ts in a.topic_sets} - set(a.selected_producers)
    )
    for producer in producers:
        short = {"top_down": "td", "bottom_up": "bu", "user": "user"}.get(producer, producer)
        current = a.latest_ready(producer)
        if current is None:
            parts.append(f"{short}:none")
            continue
        method = current.method or "?"
        parts.append(f"{short}:{method} g{current.generation} v{current.version} n{current.node_count}")
    return " ".join(parts) or "none"


def _space_cell(a: AnalysisAudit) -> str:
    if a.space is None:
        return "-" if a.engine != "v2" else "none"
    key = {True: "key✓", False: "key✗", None: "key?"}[a.space.provider_configured]
    return f"{a.space.provider}/{_trunc(a.space.model, 22)} {key}"


def format_table(audits: Sequence[AnalysisAudit], reasons: bool = True) -> str:
    headers = ["id", "name", "engine", "status", "items", "space", "layout", "topics", "class", "calls"]
    rows = []
    for a in audits:
        rows.append(
            [
                str(a.dataset_id),
                _trunc(a.name, 28),
                a.engine,
                str(a.status or ""),
                str(a.item_count) if a.engine == "v2" else "-",
                _space_cell(a),
                _layout_cell(a),
                _topics_cell(a),
                a.classification,
                str(a.estimated_chat_calls.get("total", 0)) if a.engine == "v2" else "-",
            ]
        )
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    fmt = "  ".join("{:<" + str(w) + "}" for w in widths)
    lines = [fmt.format(*headers), fmt.format(*["-" * w for w in widths])]
    for a, row in zip(audits, rows):
        lines.append(fmt.format(*row))
        if reasons and a.engine == "v2":
            for reason in a.reasons:
                lines.append(f"    - {reason}")
    summary = stale_summary(audits)
    lines.append("")
    lines.append(
        f"{len(audits)} dataset(s), {summary['v2_total']} on v2, {summary['stale']} need a refresh"
        + (f" (ids {', '.join(str(i) for i in summary['stale_ids'])})" if summary["stale"] else "")
    )
    return "\n".join(lines)


def parse_producers(value: Optional[str]) -> Optional[List[str]]:
    from shared.ingest.engine import TOPIC_MODES

    if not value:
        return None
    chosen = [p.strip() for p in str(value).replace(" ", ",").split(",") if p.strip()]
    bad = [p for p in chosen if p not in TOPIC_MODES]
    if bad:
        raise argparse.ArgumentTypeError(
            f"unknown producer(s) {bad}; choose from {', '.join(TOPIC_MODES)}"
        )
    return [p for p in TOPIC_MODES if p in chosen]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audit_analysis",
        description=(
            "Report what each v2 dataset's layout and topic sets were built with and "
            "why they are stale. Read-only."
        ),
    )
    parser.add_argument("ids", nargs="*", type=int, help="dataset ids (default: every dataset)")
    parser.add_argument("--public", action="store_true", help="public datasets only")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--producers",
        type=parse_producers,
        default=None,
        help="evaluate against these producers instead of the resolver's (top_down,bottom_up)",
    )
    parser.add_argument("--no-reasons", action="store_true", help="table only")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass
    # Producer modules register their job steps on import; the audit only
    # needs their resolvers, but importing the package keeps the answer
    # about umap-learn identical to a worker's.
    import shared.analysis  # noqa: F401
    from shared.database.database import get_database

    with next(get_database()) as session:
        audits = audit_datasets(
            session, ids=args.ids or None, public_only=args.public, producers=args.producers
        )
    if args.json:
        print(json.dumps({"datasets": [a.to_dict() for a in audits], "summary": stale_summary(audits)}, indent=2, default=str))
    else:
        print(format_table(audits, reasons=not args.no_reasons))
    return 0


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.exit(main(sys.argv[1:]))
