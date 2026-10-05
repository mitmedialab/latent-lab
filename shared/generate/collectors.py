"""Collector registry for the Generate feature (ADR-073).

Mirrors the shared/live_sources.py pattern: specs register at module load
so BOTH servers can enumerate capabilities (the planning agent's
``list_collectors`` tool, plan validation), while the concrete collector
implementations live in the generate-worker image and are lazy-imported
via ``spec.impl`` only there — the app server never imports them.

A collector is a pluggable REAL-data source. It implements:

    async def probe(params, credential) -> dict
        Cheap dry-run: {"estimated_items", "estimated_cost_usd", "sample"}.

    async def collect(params, credential, caps, emit) -> dict
        Stream normalized item dicts to ``await emit(item)`` until
        exhausted or ``emit`` raises CapReached. Each item is the
        collector-neutral row: {"native_id", "title", "fields": {...},
        "date", "link", "metadata", "source_url"}. Returns stats
        ({"cost_usd": float, ...}).

Import-safe by contract: this module never opens a DB connection and
never imports worker-only dependencies.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class CapReached(Exception):
    """Raised through ``emit`` when a build cap (items/bytes/cost) is hit.

    Collectors should let it propagate; the builder lands everything
    collected so far and records an explicit partial outcome.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class CollectorSpec:
    kind: str
    label: str
    description: str
    # "module:ClassName", importable inside the generate-worker (its /app
    # is the generate_worker directory — same convention as live-source
    # adapter impls resolving inside the processing server).
    impl: str
    free: bool = True                      # usable with no user credential
    credential_schema: Optional[dict] = None  # JSON-Schema for request_credential
    respects_robots: bool = True
    cost_model: Optional[str] = None       # human-readable unit cost, for estimates
    probe_in_worker: bool = False          # True ⇒ probe runs as a generate_probe job
    # False while the worker-side implementation is a stub: plan validation
    # refuses the collector (an approved plan would only fail at build
    # time) and list_collectors says so, so the agent never promises it.
    available: bool = True
    extra: Dict[str, Any] = field(default_factory=dict)


_REGISTRY: Dict[str, CollectorSpec] = {}


def register_collector(spec: CollectorSpec) -> None:
    _REGISTRY[spec.kind] = spec


def get_collector_spec(kind: str) -> Optional[CollectorSpec]:
    return _REGISTRY.get(kind)


def all_collector_specs() -> List[CollectorSpec]:
    return sorted(_REGISTRY.values(), key=lambda s: s.kind)


def build_collector(kind: str):
    """Instantiate a collector implementation (generate-worker only).

    Resolves ``spec.impl`` via importlib. Raises KeyError for an
    unregistered kind and ImportError where the implementation module is
    not shipped (e.g. calling this in the app server).
    """
    spec = _REGISTRY.get(kind)
    if spec is None:
        raise KeyError(f"No collector registered for kind {kind!r}")
    module_name, _, class_name = spec.impl.partition(":")
    module = importlib.import_module(module_name)
    cls = getattr(module, class_name)
    return cls(spec)


# ─────────────────────────────────────────────────────────────────────
# v1 palette (ADR-073 §3). Free collectors work with no user action;
# data_provider requires a user-supplied credential captured in-chat.
# ─────────────────────────────────────────────────────────────────────

register_collector(
    CollectorSpec(
        kind="web_search",
        label="Web search",
        description=(
            "Search-API discovery and collection of public web pages. "
            "Provider via LATENTLAB_SEARCH_PROVIDER (tavily|exa|brave) + "
            "LATENTLAB_SEARCH_API_KEY; without a key the agent falls back "
            "to open_data + web_fetch."
        ),
        impl="collectors.web_search:WebSearchCollector",
        free=True,
        cost_model="free tier; provider-metered beyond it",
    )
)

register_collector(
    CollectorSpec(
        kind="web_fetch",
        label="Web fetch",
        description=(
            "Direct HTTP fetch + text extraction of public pages, "
            "robots.txt-aware, SSRF-guarded. Self-hosted; no credential."
        ),
        impl="collectors.web_fetch:WebFetchCollector",
        free=True,
        cost_model="free (self-hosted bandwidth)",
    )
)

register_collector(
    CollectorSpec(
        kind="open_data",
        label="Open data APIs",
        description=(
            "Clean, ToS-friendly public APIs: Wikipedia, arXiv, Hacker "
            "News (Algolia). No credential."
        ),
        impl="collectors.open_data:OpenDataCollector",
        free=True,
        cost_model="free (public APIs)",
    )
)

register_collector(
    CollectorSpec(
        kind="data_provider",
        label="Licensed data provider",
        description=(
            "Managed collection APIs (e.g. Apify actors) for ToS-bound "
            "targets such as marketplaces and social platforms. Requires "
            "a user-supplied API token captured in-chat (P3)."
        ),
        impl="collectors.data_provider:DataProviderCollector",
        free=False,
        credential_schema={
            "type": "object",
            "required": ["api_key"],
            "properties": {"api_key": {"type": "string"}},
        },
        respects_robots=False,  # the provider's licensing governs access
        cost_model="provider-metered (per-result); estimate via probe",
        probe_in_worker=True,
        available=False,  # P3: generate_worker/collectors/data_provider.py is a stub
    )
)
