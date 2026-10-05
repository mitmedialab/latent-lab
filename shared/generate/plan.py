"""Plan validation for the Generate feature (ADR-073).

The Plan is the server-stored contract between the planning agent and
the builder: ``propose_plan`` validates + stores it on the conversation
row, the human approves it in the UI, and the approve endpoint executes
the STORED plan — never a client echo. Validation is therefore
server-side and normative: caps are clamped to the deployment maxima
here AND re-enforced in the builder (the model's numbers are advisory).

Import-safe: no DB, no worker deps.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Iterable, List, Optional

from .collectors import get_collector_spec

# Deployment caps (hard backstops; per-plan caps clamp to these).
_DEF_MAX_ITEMS = 20_000
_DEF_MAX_BYTES = 524_288_000  # 500 MiB
_DEF_MAX_COST_USD = 10.0

_REFRESH_MODES = ("one_shot", "live")
_OPEN_DATA_SOURCES = ("wikipedia", "arxiv", "hackernews")
_MAX_FETCH_PAGES = 100  # mirrors generate_worker/collectors/web_fetch.py
_MIN_LIVE_INTERVAL_SECONDS = 30  # matches PATCH /dataset/{id}/source's floor


class PlanValidationError(ValueError):
    """Raised with a human-readable reason list; surfaced verbatim to the
    agent as the propose_plan tool result so it can fix and re-propose."""

    def __init__(self, problems: List[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def deployment_caps() -> Dict[str, Any]:
    """The env-configured hard caps (read per call — test-friendly)."""

    def _int(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, "") or default)
        except ValueError:
            return default

    def _float(name: str, default: float) -> float:
        try:
            return float(os.environ.get(name, "") or default)
        except ValueError:
            return default

    return {
        "max_items": _int("LATENTLAB_GENERATE_MAX_ITEMS", _DEF_MAX_ITEMS),
        "max_bytes": _int("LATENTLAB_GENERATE_MAX_BYTES", _DEF_MAX_BYTES),
        "max_cost_usd": _float("LATENTLAB_GENERATE_MAX_COST_USD", _DEF_MAX_COST_USD),
    }


def validate_plan(
    plan: Any,
    *,
    supplied_credential_ids: Optional[Iterable[int]] = None,
) -> Dict[str, Any]:
    """Validate + normalize a proposed plan. Returns the normalized dict
    or raises PlanValidationError listing every problem found."""

    problems: List[str] = []
    if not isinstance(plan, dict):
        raise PlanValidationError(["plan must be a JSON object"])

    title = plan.get("title")
    if not isinstance(title, str) or not title.strip():
        problems.append("plan.title must be a non-empty string")

    cred_ids = {int(c) for c in (supplied_credential_ids or [])}

    sources = plan.get("sources")
    norm_sources: List[Dict[str, Any]] = []
    if not isinstance(sources, list) or not sources:
        problems.append("plan.sources must be a non-empty list")
    else:
        for i, src in enumerate(sources):
            if not isinstance(src, dict):
                problems.append(f"sources[{i}] must be an object")
                continue
            kind = src.get("collector")
            spec = get_collector_spec(kind) if isinstance(kind, str) else None
            if spec is None:
                problems.append(
                    f"sources[{i}].collector {kind!r} is not a registered collector"
                )
                continue
            if not spec.available:
                problems.append(
                    f"sources[{i}].collector {kind!r} is not available on this "
                    "deployment yet — choose another collector"
                )
                continue
            cred_id = src.get("credential_id")
            if cred_id is not None:
                try:
                    cred_id = int(cred_id)
                except (TypeError, ValueError):
                    problems.append(
                        f"sources[{i}].credential_id must be an integer id"
                    )
                    cred_id = None
            # Ownership is validated for EVERY source that names a
            # credential — free collectors included — so a plan can never
            # smuggle another conversation's credential id to the worker.
            if cred_id is not None and cred_id not in cred_ids:
                problems.append(
                    f"sources[{i}].credential_id {cred_id} does not "
                    "reference a credential supplied on this conversation"
                )
            if not spec.free and cred_id is None:
                problems.append(
                    f"sources[{i}] ({kind}) requires a credential — "
                    "capture one via request_credential first"
                )
            params = src.get("params")
            if params is not None and not isinstance(params, dict):
                problems.append(f"sources[{i}].params must be an object")
                params = {}
            else:
                params = _validate_params(i, kind, dict(params or {}), problems)
            norm_sources.append(
                {
                    "collector": kind,
                    "provider": src.get("provider"),
                    "params": params,
                    "credential_id": cred_id,
                    "estimated_items": _nonneg_int(src.get("estimated_items")),
                    "estimated_cost_usd": _nonneg_float(src.get("estimated_cost_usd")),
                }
            )

    schema_hint = plan.get("schema_hint") or {}
    if not isinstance(schema_hint, dict):
        problems.append("plan.schema_hint must be an object")
        schema_hint = {}
    else:
        parts = schema_hint.get("parts")
        if parts is not None and (
            not isinstance(parts, list)
            or not all(isinstance(p, str) and p for p in parts)
        ):
            problems.append("schema_hint.parts must be a list of field names")
        for key in ("title", "date", "link", "native_id", "group"):
            val = schema_hint.get(key)
            if val is not None and not isinstance(val, str):
                problems.append(f"schema_hint.{key} must be a string field name")
        meta = schema_hint.get("metadata")
        if meta is not None and (
            not isinstance(meta, list)
            or not all(isinstance(m, str) and m for m in meta)
        ):
            problems.append("schema_hint.metadata must be a list of field names")

    refresh = plan.get("refresh") or {"mode": "one_shot"}
    if not isinstance(refresh, dict) or refresh.get("mode") not in _REFRESH_MODES:
        problems.append("plan.refresh.mode must be 'one_shot' or 'live'")
        refresh = {"mode": "one_shot"}
    elif refresh.get("mode") == "live":
        interval = refresh.get("interval_seconds")
        if not isinstance(interval, int) or interval < _MIN_LIVE_INTERVAL_SECONDS:
            problems.append(
                "plan.refresh.interval_seconds must be an integer >= "
                f"{_MIN_LIVE_INTERVAL_SECONDS} for live mode"
            )

    # Clamp requested caps to the deployment maxima — never widen.
    hard = deployment_caps()
    requested = plan.get("caps") or {}
    if not isinstance(requested, dict):
        problems.append("plan.caps must be an object")
        requested = {}
    caps = {
        "max_items": min(
            _nonneg_int(requested.get("max_items")) or hard["max_items"],
            hard["max_items"],
        ),
        "max_bytes": min(
            _nonneg_int(requested.get("max_bytes")) or hard["max_bytes"],
            hard["max_bytes"],
        ),
        "max_cost_usd": min(
            _nonneg_float(requested.get("max_cost_usd")) or hard["max_cost_usd"],
            hard["max_cost_usd"],
        ),
    }

    provenance = plan.get("provenance") or {}
    if not isinstance(provenance, dict):
        problems.append("plan.provenance must be an object")
        provenance = {}

    if problems:
        raise PlanValidationError(problems)

    return {
        "title": title.strip(),
        "description": (plan.get("description") or "").strip(),
        "sources": norm_sources,
        "schema_hint": schema_hint,
        "refresh": refresh,
        "caps": caps,
        "provenance": provenance,
    }


def _validate_params(
    i: int, kind: str, params: Dict[str, Any], problems: List[str]
) -> Dict[str, Any]:
    """Per-collector params contract — the same keys the worker collectors
    read (generate_worker/collectors/*). A plan that validates must be
    executable; a missing url list or query used to surface only as a
    failed build."""
    if kind == "web_fetch":
        urls = params.get("urls")
        single = params.get("url")
        if urls is None and isinstance(single, str) and single.strip():
            urls = [single]
        if not isinstance(urls, list) or not urls:
            problems.append(
                f"sources[{i}].params.urls must be a non-empty list of http(s) "
                "URLs to fetch (the pages you verified with fetch_url)"
            )
        else:
            clean = []
            for u in urls:
                if not isinstance(u, str) or not u.strip().lower().startswith(("http://", "https://")):
                    problems.append(f"sources[{i}].params.urls contains a non-http URL: {u!r}")
                    continue
                if _looks_like_pdf(u):
                    # The worker cannot read PDFs; a plan of PDF links
                    # would fail deterministically at build time.
                    problems.append(
                        f"sources[{i}].params.urls: {u.strip()!r} is a PDF — "
                        "web_fetch cannot read PDFs; use an HTML, JSON, XML/RSS "
                        "or CSV URL for the same data"
                    )
                    continue
                if u.strip() not in clean:
                    clean.append(u.strip())
            params["urls"] = clean
            params.pop("url", None)
        for key in ("records_path", "next_path"):
            value = params.get(key)
            if value is None:
                continue
            if not isinstance(value, str) or not value.strip():
                problems.append(
                    f"sources[{i}].params.{key} must be a non-empty string "
                    "(a dotted JSON path such as data.results, or an XML tag)"
                )
                params.pop(key, None)
            else:
                params[key] = value.strip()
        max_pages = params.get("max_pages")
        if max_pages is not None:
            try:
                n = int(max_pages)
            except (TypeError, ValueError):
                n = 0
            if n < 1:
                problems.append(
                    f"sources[{i}].params.max_pages must be an integer >= 1 "
                    f"(next-page hops to follow per URL; at most {_MAX_FETCH_PAGES})"
                )
                params.pop("max_pages", None)
            else:
                params["max_pages"] = min(n, _MAX_FETCH_PAGES)
    elif kind == "open_data":
        source = str(params.get("source") or "").strip().lower()
        if source not in _OPEN_DATA_SOURCES:
            problems.append(
                f"sources[{i}].params.source must be one of "
                f"{', '.join(_OPEN_DATA_SOURCES)}"
            )
        else:
            params["source"] = source
        if not str(params.get("query") or "").strip():
            problems.append(f"sources[{i}].params.query is required for open_data")
    elif kind == "web_search":
        if not str(params.get("query") or "").strip():
            problems.append(f"sources[{i}].params.query is required for web_search")
    return params


def _looks_like_pdf(url: str) -> bool:
    try:
        from urllib.parse import urlsplit

        return urlsplit(url.strip()).path.lower().endswith(".pdf")
    except ValueError:
        return False


def _nonneg_int(value: Any) -> Optional[int]:
    try:
        n = int(value)
        return n if n >= 0 else None
    except (TypeError, ValueError):
        return None


def _nonneg_float(value: Any) -> Optional[float]:
    try:
        f = float(value)
        return f if f >= 0 else None
    except (TypeError, ValueError):
        return None
