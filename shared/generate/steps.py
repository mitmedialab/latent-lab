"""Generate job-kind handlers (ADR-073): generate_collect + generate_probe.

Registered via @step like the ingest DAG; executed ONLY by the
generate-worker's claim loop, which passes an explicit kinds list
(GENERATE_KINDS) — processing-server workers never claim these because
nothing they import registers them, and the generate-worker never claims
ingest kinds because it filters claims explicitly (kind placement decides
where work runs; see processing_server/jobs_worker.py).

Import discipline (matches shared/ingest): this module is import-safe —
v2 models / shared.jobs / shared.events never connect at import; the
legacy dataset row is touched only through the caller's session with raw
SQL, and shared.ingest (whose package import registers the DAG step
handlers) is imported lazily inside the handler.

Idempotency: at-least-once execution is safe end-to-end — re-collection
re-delivers items whose content hashes make them no-ops in upsert_batch,
persist_raw_batch appends a retained batch, progress markers are events.
Nothing is persisted before the batch commits (the ADR-070 ordering
rule); the sole post-commit write is last_synced_at bookkeeping.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import time
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy.orm import Session

from shared.database.v2.models import (
    GenerationConversation,
    Source as V2Source,
)
from shared.events import append_event
from shared.jobs import NonRetryableStepError, step

from .collectors import CapReached, build_collector, get_collector_spec
from .plan import deployment_caps
from .service import decrypt_credential

logger = logging.getLogger(__name__)

GENERATE_KINDS = ("generate_collect", "generate_probe")

_PROGRESS_EVERY = 200      # items between generate_progress events
_CANCEL_CHECK_EVERY = 50   # items between cancel_requested re-reads
_CANCEL_CHECK_SECONDS = 5  # …and at most this long between re-reads


# ─────────────────────────────────────────────────────────────────────
# Legacy-row helpers (raw SQL: no legacy-model import, no connect-at-import)
# ─────────────────────────────────────────────────────────────────────

def _dataset_row(session: Session, dataset_id: int):
    return session.execute(
        sa.text("SELECT status, settings FROM dataset WHERE id = :id"),
        {"id": dataset_id},
    ).first()


def _liveness(session: Session, dataset_id: int) -> Optional[str]:
    """None = alive; else the skip reason (mirrors sync_dataset_to_v2's
    _dataset_liveness: a delete mid-collect must not create orphans)."""
    try:
        row = _dataset_row(session, dataset_id)
    except Exception:  # pragma: no cover - fail open like the sync core
        logger.exception("generate: liveness re-check failed; proceeding")
        return None
    if row is None:
        return "dataset deleted"
    if row[0] == "deleting":
        return "dataset deleting"
    return None


def _touch_last_synced(session: Session, dataset_id: int) -> None:
    session.execute(
        sa.text(
            "UPDATE dataset SET last_synced_at = :now "
            "WHERE id = :id AND status != 'deleting'"
        ),
        {"id": dataset_id, "now": datetime.datetime.now(datetime.timezone.utc)},
    )
    session.commit()


# ─────────────────────────────────────────────────────────────────────
# schema_hint → ItemDelivery mapping
# ─────────────────────────────────────────────────────────────────────

def _parse_date(value: Any) -> Optional[datetime.datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime.datetime):
        return value
    text = str(value).strip()
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:  # python-dateutil ships in the worker image
        from dateutil import parser as date_parser

        return date_parser.parse(text)
    except Exception:
        return None


def item_to_delivery(item: Dict[str, Any], schema_hint: Dict[str, Any]):
    """Map one collector-neutral item to an ItemDelivery, or None when the
    item carries no usable text (the parse step hard-fails on empty
    content — deliver nothing instead)."""
    from shared.ingest import ContentPart, ItemDelivery  # lazy

    fields: Dict[str, Any] = item.get("fields") or {}
    hint_parts: Optional[List[str]] = schema_hint.get("parts")

    parts: List[Any] = []
    part_fields = hint_parts if hint_parts else sorted(fields.keys())
    for name in part_fields:
        value = fields.get(name)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            parts.append(ContentPart(field=name, text=text))
    if not parts and hint_parts:
        # The hinted part fields are absent on this item (a plan-level
        # field-name mismatch shouldn't silently produce an empty
        # dataset) — fall back to every text-bearing field.
        for name in sorted(fields.keys()):
            value = fields.get(name)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                parts.append(ContentPart(field=name, text=text))
    if not parts:
        return None

    def _hinted(key: str) -> Optional[str]:
        field_name = schema_hint.get(key)
        if field_name and field_name in fields:
            value = fields.get(field_name)
            return None if value is None else str(value)
        return item.get(key)

    native_id = _hinted("native_id") or item.get("native_id")
    if not native_id:
        # Honest fallback (the CSV door's row: scheme): content identity.
        from shared.ingest import content_hash_text  # lazy

        native_id = "row:" + content_hash_text(
            "\x1e".join(f"{p.field}\x1f{p.text}" for p in parts)
        )

    metadata: Dict[str, Any] = dict(item.get("metadata") or {})
    for name in schema_hint.get("metadata") or []:
        if name in fields and fields[name] is not None:
            metadata[name] = fields[name]
    group_field = schema_hint.get("group")
    if group_field and fields.get(group_field) is not None:
        metadata["group"] = str(fields[group_field])
    if item.get("source_url"):
        metadata.setdefault("source_url", item["source_url"])

    return ItemDelivery(
        native_id=str(native_id),
        parts=parts,
        title=_hinted("title"),
        link=_hinted("link") or item.get("source_url"),
        event_date=_parse_date(_hinted("date") or item.get("date")),
        metadata=metadata or None,
    )


# ─────────────────────────────────────────────────────────────────────
# generate_collect
# ─────────────────────────────────────────────────────────────────────

@step("generate_collect")
def run_collect(session: Session, payload: dict) -> Optional[dict]:
    dataset_id = payload["dataset_id"]
    conversation_id = payload.get("conversation_id")

    # Entry gates (the source_sync pattern): the worker loop already
    # guards at claim time; re-check here because the payload is the
    # contract, not the loop.
    reason = _liveness(session, dataset_id)
    if reason:
        return {"skipped": reason}

    source = (
        session.query(V2Source)
        .filter(V2Source.dataset_id == dataset_id)
        .filter(V2Source.adapter_type == "generate")
        .first()
    )
    if source is None:
        raise RuntimeError(
            f"generate_collect: dataset {dataset_id} has no v2 source row "
            "(adapter_type='generate') — approve endpoint should have made it"
        )

    conv = (
        session.get(GenerationConversation, conversation_id)
        if conversation_id is not None
        else None
    )

    # Execute the APPROVAL-TIME plan stamped into source.config, never
    # the mutable conversation row — a later propose_plan in the chat
    # must not change what an approved build runs (the ADR-073 mutation
    # boundary). The conversation copy is only a legacy fallback.
    plan = (source.config or {}).get("plan") or (
        conv.plan if conv is not None else None
    ) or {}
    if not plan.get("sources"):
        raise RuntimeError(
            f"generate_collect: conversation {conversation_id} carries no "
            "approved plan with sources"
        )

    # A cancel is HONOURED at entry, never consumed: the flag is cleared
    # wherever a run is enqueued (approve, the refresh due-scan,
    # /reprocess), so a flag that is set now was issued against this run
    # — typically while the job waited for a worker — and must stop it
    # before the first fetch, not after the first 50 items.

    # Effective caps: the plan's (already clamped at propose time) AND
    # the deployment's current hard caps — env reductions apply to
    # already-approved plans too (the caps are the live backstop the
    # compose files advertise).
    hard = deployment_caps()
    plan_caps = plan.get("caps") or {}
    caps = {
        key: min(plan_caps.get(key) or hard[key], hard[key])
        for key in ("max_items", "max_bytes", "max_cost_usd")
    }
    schema_hint = plan.get("schema_hint") or {}

    collected: List[Dict[str, Any]] = []
    stats = {"items": 0, "bytes": 0, "cost_usd": 0.0}
    partial_reason: Optional[str] = None
    sources_incomplete = False  # any source errored/skipped/never ran
    per_source: List[Dict[str, Any]] = []
    appended_events: List[Any] = []  # for orphan cleanup on the skip path

    last_cancel_check = {"at": time.monotonic()}

    def _check_cancel() -> bool:
        if conv is None:
            return False
        last_cancel_check["at"] = time.monotonic()
        session.expire(conv, ["cancel_requested"])
        return bool(conv.cancel_requested)

    def _cancel_check_due() -> bool:
        return (
            stats["items"] % _CANCEL_CHECK_EVERY == 0
            or time.monotonic() - last_cancel_check["at"] >= _CANCEL_CHECK_SECONDS
        )

    async def _emit(item: Dict[str, Any]) -> None:
        text_bytes = sum(
            len(str(v).encode("utf-8", "ignore"))
            for v in (item.get("fields") or {}).values()
            if v is not None
        )
        if caps.get("max_items") and stats["items"] + 1 > caps["max_items"]:
            raise CapReached(f"max_items ({caps['max_items']}) reached")
        if caps.get("max_bytes") and stats["bytes"] + text_bytes > caps["max_bytes"]:
            raise CapReached(f"max_bytes ({caps['max_bytes']}) reached")
        collected.append(item)
        stats["items"] += 1
        stats["bytes"] += text_bytes
        # The first item reports immediately so the panel shows real
        # progress for small plans (most are well under _PROGRESS_EVERY).
        if stats["items"] == 1 or stats["items"] % _PROGRESS_EVERY == 0:
            appended_events.append(
                append_event(
                    session,
                    dataset_id,
                    "generate_progress",
                    {
                        "collected": stats["items"],
                        "bytes": stats["bytes"],
                        "cost_usd": round(stats["cost_usd"], 4),
                    },
                )
            )
        if _cancel_check_due() and _check_cancel():
            raise CapReached("cancelled by user")

    async def _run_sources() -> None:
        nonlocal partial_reason, sources_incomplete
        for src in plan["sources"]:
            kind = src.get("collector")
            spec = get_collector_spec(kind)
            if spec is None:
                per_source.append({"collector": kind, "error": "unregistered"})
                sources_incomplete = True
                continue
            cred = None
            if src.get("credential_id") is not None:
                cred = decrypt_credential(
                    session, int(src["credential_id"]),
                    conversation_id=conversation_id,
                )
            try:
                collector = build_collector(kind)
            except ImportError as exc:
                per_source.append({"collector": kind, "error": f"impl missing: {exc}"})
                sources_incomplete = True
                continue
            before = stats["items"]
            try:
                src_stats = await collector.collect(
                    src.get("params") or {}, cred, dict(caps), _emit
                )
            except CapReached as cap:
                partial_reason = cap.reason
                per_source.append(
                    {"collector": kind, "items": stats["items"] - before,
                     "partial": cap.reason}
                )
                break
            except Exception as exc:
                # Per-source isolation: one misconfigured/unavailable
                # collector must not discard everything the others
                # collected nor burn queue retries re-fetching it all.
                logger.exception(
                    f"generate_collect[{dataset_id}]: collector {kind} failed"
                )
                per_source.append(
                    {"collector": kind, "items": stats["items"] - before,
                     "error": str(exc)[:300]}
                )
                sources_incomplete = True
                continue
            cost = float((src_stats or {}).get("cost_usd") or 0.0)
            stats["cost_usd"] += cost
            entry: Dict[str, Any] = {
                "collector": kind, "items": stats["items"] - before,
                "cost_usd": cost,
            }
            diagnostics = _source_diagnostics(src_stats)
            if diagnostics:
                entry["diagnostics"] = diagnostics
            per_source.append(entry)
            if (
                caps.get("max_cost_usd")
                and stats["cost_usd"] > caps["max_cost_usd"]
            ):
                partial_reason = f"max_cost_usd ({caps['max_cost_usd']}) reached"
                break
            if _check_cancel():
                partial_reason = "cancelled by user"
                break

    if _check_cancel():
        partial_reason = "cancelled by user"  # issued before the run started
    else:
        asyncio.run(_run_sources())

    # Collection can run minutes — re-check liveness before the first
    # batch write (the sync_dataset_to_v2 pattern; writes after a delete
    # are permanent orphans since v2 rows carry no FK). Progress events
    # appended during collection are deleted on this path so a completed
    # DELETE doesn't leave orphan event rows behind.
    reason = _liveness(session, dataset_id)
    if reason:
        for event in appended_events:
            try:
                session.delete(event)
            except Exception:  # pragma: no cover
                pass
        session.commit()
        return {"skipped": reason, "collected_then_dropped": stats["items"]}

    deliveries = []
    for item in collected:
        delivery = item_to_delivery(item, schema_hint)
        if delivery is not None:
            deliveries.append(delivery)

    # A first collection that yields NOTHING (every source errored, or the
    # plan's params matched nothing) must fail loudly — parking the job
    # failed flips the dataset to 'error' with the per-source reasons in
    # the job error, where the status endpoint surfaces them. Completing
    # would hand the user an empty "built" map with a success toast. A
    # user cancel is not a failure; a re-collection over an existing
    # corpus keeps the no-wipe semantics below.
    if not deliveries and partial_reason is None:
        from shared.database.v2.models import Item  # lazy

        has_items = (
            session.query(Item.id).filter(Item.dataset_id == dataset_id).first()
            is not None
        )
        if not has_items:
            details = "; ".join(
                _describe_source_outcome(s) for s in per_source
            ) or "no sources ran"
            if stats["items"]:
                headline = (
                    f"{stats['items']} items collected but none carried usable "
                    "text (check schema_hint.parts / the fields each item has)"
                )
            else:
                headline = "no items collected"
            message = (
                f"{headline} — {details}. Check each source's params "
                "(web_fetch needs params.urls pointing at pages the worker can "
                "read — HTML, JSON, XML/RSS or CSV; PDFs and script-rendered "
                "pages yield nothing; open_data needs source + query) and "
                "re-collect via /reprocess, or start a new plan."
            )
            if sources_incomplete:
                # A collector raised — possibly transient (network, rate
                # limit): keep the queue's retry ladder.
                raise RuntimeError(message)
            # Every source ran to completion and matched nothing: retrying
            # the same plan cannot help — park now so the user sees why.
            raise NonRetryableStepError(message)

    # Snapshot semantics — "everything absent from this batch is
    # retracted" — are earned only by a COMPLETE, successful collection:
    # every planned source ran to the end, nothing was truncated by a
    # cap or a cancel, and something was actually delivered. A partial
    # or empty run lands as a plain upsert (snapshot=False) so a
    # transient provider outage, cap breach, or cancel can never wipe a
    # previously built corpus and destroy its embeddings.
    collection_complete = partial_reason is None and not sources_incomplete
    snapshot = collection_complete and len(deliveries) > 0

    # Land through the standard v2 door (the CSV door's exact sequence).
    from shared.ingest import ensure_primary_space, persist_raw_batch, upsert_batch  # lazy
    from shared.ingest.engine import (  # lazy (not re-exported)
        heal_missing_embeddings,
        schedule_batch_followups,
    )

    row = _dataset_row(session, dataset_id)
    dataset_settings = (row[1] if row else None) or {}
    dataset_status = row[0] if row else None
    # A space that has embedded nothing yet may be re-declared from the
    # current settings: a dataset whose first build died on a bad
    # provider/model pair recovers on Re-collect once the settings are
    # fixed (a frozen space is never touched). EmbeddingConfigError from
    # the resolver fails this job with the actionable message.
    space = ensure_primary_space(
        session, dataset_id, dataset_settings, heal_unfrozen=True
    )

    result = upsert_batch(
        session, source, deliveries, space.id, snapshot=snapshot
    )
    # Items whose embed step failed on an earlier run are unchanged now, so
    # the diff alone would leave them without vectors forever; force their
    # DAG again with the parts this collection still holds.
    healed = heal_missing_embeddings(
        session, dataset_id, space.id, deliveries, result
    )
    # Retention: each collect run is a full snapshot, so REPLACE the
    # retained batch instead of appending (appending would both grow
    # object storage without bound on live refreshes and make reingest's
    # union-replay resurrect items later snapshots retracted). Skip
    # entirely when the run changed nothing and a retained batch exists.
    changed = any(
        (result.created, result.modified, result.renamed, result.retracted)
    )
    has_retained = bool((source.config or {}).get("raw_batches"))
    if snapshot and (changed or not has_retained):
        persist_raw_batch(session, source, deliveries, replace=True)
    batch_ordinal = len((source.config or {}).get("raw_batches") or [])
    schedule_batch_followups(
        session,
        dataset_id,
        space.id,
        result,
        batch_label=f"generate-{batch_ordinal or 1}",
        dataset_status=dataset_status,
        dataset_settings=dataset_settings,
    )
    _touch_last_synced(session, dataset_id)

    outcome = {
        "items_collected": stats["items"],
        "items_delivered": len(deliveries),
        "snapshot": snapshot,
        "bytes": stats["bytes"],
        "cost_usd": round(stats["cost_usd"], 4),
        "created": len(result.created),
        "modified": len(result.modified),
        "retracted": len(result.retracted),
        "unchanged": len(result.unchanged),
        "healed": healed,
        "sources": per_source,
    }
    if partial_reason:
        outcome["partial"] = True
        outcome["reason"] = partial_reason
        append_event(
            session, dataset_id, "generate_partial", {"reason": partial_reason}
        )
    skipped_urls = sum(
        sum(((s.get("diagnostics") or {}).get("reasons") or {}).values())
        for s in per_source
    )
    if skipped_urls:
        outcome["skipped_urls"] = skipped_urls
    append_event(
        session,
        dataset_id,
        "generate_complete",
        {
            **{k: outcome[k] for k in ("items_delivered", "created", "modified",
                                       "retracted", "unchanged", "cost_usd")},
            "skipped_urls": skipped_urls,
        },
    )
    return outcome


_DIAGNOSTIC_KEYS = ("urls", "pages", "skipped", "reasons")


def _source_diagnostics(src_stats: Any) -> Dict[str, Any]:
    """The per-URL outcome a collector reports next to ``cost_usd``
    (web_fetch: URLs tried, pages fetched, skipped URLs with reasons) —
    kept on the job outcome and folded into the failure message."""
    if not isinstance(src_stats, dict):
        return {}
    return {
        key: src_stats[key]
        for key in _DIAGNOSTIC_KEYS
        if key in src_stats and src_stats[key] not in (None, [], {})
    }


def _short_url(url: Any, limit: int = 90) -> str:
    text = str(url or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _describe_source_outcome(entry: Dict[str, Any]) -> str:
    """One clause per source for the failure message: what it produced and,
    when its URLs were skipped, why (reason histogram + examples) — so a
    user reading "0 items" knows whether to fix the URLs, the params, or
    the plan."""
    kind = entry.get("collector")
    if entry.get("error"):
        return f"{kind}: {entry['error']}"
    items = entry.get("items")
    text = f"{kind}: {items} items" if items is not None else f"{kind}: no items"
    diag = entry.get("diagnostics") or {}
    reasons = diag.get("reasons") or {}
    if reasons:
        ranked = sorted(reasons.items(), key=lambda kv: (-kv[1], str(kv[0])))
        summary = "; ".join(f"{n}× {reason}" for reason, n in ranked[:6])
        tried = diag.get("urls")
        tried_text = f"{tried} URL(s) tried — " if tried is not None else ""
        text += f" ({tried_text}skipped: {summary})"
        examples = diag.get("skipped") or []
        if examples:
            text += " e.g. " + "; ".join(
                f"{_short_url(e.get('url'))} → {e.get('reason')}"
                for e in examples[:3]
            )
    return text


# ─────────────────────────────────────────────────────────────────────
# generate_probe
# ─────────────────────────────────────────────────────────────────────

@step("generate_probe")
def run_probe(session: Session, payload: dict) -> Optional[dict]:
    kind = payload.get("collector")
    spec = get_collector_spec(kind)
    if spec is None:
        raise RuntimeError(f"generate_probe: unknown collector {kind!r}")
    cred = None
    if payload.get("credential_id") is not None:
        cred = decrypt_credential(
            session,
            int(payload["credential_id"]),
            conversation_id=payload.get("conversation_id"),
        )
    collector = build_collector(kind)
    result = asyncio.run(collector.probe(payload.get("params") or {}, cred))
    return {"collector": kind, "probe": result}
