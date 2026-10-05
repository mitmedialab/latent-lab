"""Generate HTTP surface (ADR-073): /generate/*.

The mutation boundary lives HERE: the planning agent's tools are
discovery/proposal only, and this router's approve endpoint — an
authenticated, human-clicked POST — is the single path that creates the
dataset and enqueues the build, executing the plan STORED on the
conversation row (never a client echo).

All conversation routes are owner-scoped with existence masking: a
foreign or nonexistent conversation id returns the identical 404.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app_gating import require_upload_method  # ADR-074 per-deployment doors
from shared.app_registry import UPLOAD_GENERATE, is_upload_method_allowed

from shared.database import DatasetTable, get_database
from shared.database.v2.models import GenerationConversation, Source as V2Source
from shared.events import latest_events
from shared.generate import (
    all_collector_specs,
    append_message,
    create_conversation,
    delete_conversation,
    deployment_caps,
    get_conversation_for_owner,
    get_messages,
    list_conversations,
    store_credential,
)
from shared.generate.service import turn_in_flight_db
from shared.jobs import enqueue as enqueue_job
from shared.jobs.status import dataset_job_summary, root_failure
from shared.utils.logging import get_logger

from ..auth.utils import resolve_authenticated_user

logger = get_logger()

router = APIRouter(prefix="/generate", tags=["generate"])

_NOT_FOUND = HTTPException(
    status_code=status.HTTP_404_NOT_FOUND,
    detail="Error: no conversation with that id.",
)


def _require_user(request: Request, session: Session):
    user, _method = resolve_authenticated_user(request, session)
    return user


def _conversation_or_404(
    session: Session, conversation_id: int, user
) -> GenerationConversation:
    conv = get_conversation_for_owner(session, conversation_id, str(user.id))
    if conv is None:
        raise _NOT_FOUND
    return conv


def _wire_message(m) -> Dict[str, Any]:
    """Transcript row → wire shape. Assistant turns also carry the
    consulted-source list, the error marker of a failed turn, and the
    agent's stop reason, so a reopened conversation renders exactly what
    the live stream showed (sources, inline error, truncation notice)."""
    content = m.content or {}
    out: Dict[str, Any] = {"role": m.role, "text": content.get("text") or ""}
    if m.role == "assistant":
        out["sources"] = content.get("sources") or []
        if content.get("error"):
            out["error"] = content["error"]
        if content.get("stop"):
            out["stop"] = content["stop"]
    return out


def _turn_running(session: Session, conversation_id: int) -> bool:
    """A planning turn is in flight for the conversation: claimed in this
    process, or — on any app-server process (multi-worker uvicorn) — an
    unpaired user row younger than the turn's maximum lifetime."""
    from generate_chat import turn_in_flight, turn_max_age_seconds

    if turn_in_flight(conversation_id) is not None:
        return True
    return turn_in_flight_db(session, conversation_id, turn_max_age_seconds())


def _turn_in_flight_409() -> HTTPException:
    from generate_chat import TURN_IN_FLIGHT_MESSAGE

    return HTTPException(
        status_code=409,
        detail={"code": "turn_in_flight", "message": TURN_IN_FLIGHT_MESSAGE},
    )


def _workers_configured() -> bool:
    try:
        return int(os.environ.get("LATENTLAB_GENERATE_WORKERS", "0") or 0) > 0
    except ValueError:
        return False


# ─────────────────────────────────────────────────────────────────────
# Availability (server-driven tab gating — the /live-folders pattern)
# ─────────────────────────────────────────────────────────────────────

@router.get("/availability")
def generate_availability() -> Dict[str, Any]:
    """Unauthenticated capability probe. Electron (and any deploy without
    workers or a tool-capable chat provider) reports available=false and
    the upload tab never renders."""
    reasons: List[str] = []
    # ADR-074: a branded deployment may close this door entirely. Report it
    # here so the client never renders a Generate tab whose POST would 404.
    if not is_upload_method_allowed(UPLOAD_GENERATE):
        reasons.append("generate is not enabled for this deployment (LATENTLAB_APP / LATENTLAB_SURFACE)")
    if not _workers_configured():
        reasons.append("no generate workers configured (LATENTLAB_GENERATE_WORKERS)")
    tool_capable = False
    try:
        from shared.ai_client import get_chat_client

        tool_capable = get_chat_client().supports_tool_use()
    except Exception:
        # Never echo provider-construction internals to anonymous callers.
        logger.exception("generate availability: chat provider unavailable")
        reasons.append("chat provider unavailable")
    if not tool_capable and not any(r.startswith("chat provider") for r in reasons):
        reasons.append("chat provider does not support tool use (Anthropic required)")
    if not all_collector_specs():
        reasons.append("no collectors registered")
    available = not reasons
    return {
        "available": available,
        "reasons": reasons,
        "caps": deployment_caps() if available else None,
    }


# ─────────────────────────────────────────────────────────────────────
# Conversations
# ─────────────────────────────────────────────────────────────────────

class CreateConversationBody(BaseModel):
    title: Optional[str] = None


@router.post(
    "/conversations",
    dependencies=[Depends(require_upload_method(UPLOAD_GENERATE))],
)
def create_generate_conversation(
    body: CreateConversationBody,
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    conv = create_conversation(session, str(user.id), title=body.title)
    return {"conversation_id": conv.id}


@router.get("/conversations")
def list_generate_conversations(
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    return {
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "status": c.status,
                "dataset_id": c.dataset_id,
                "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            }
            for c in list_conversations(session, str(user.id))
        ]
    }


@router.get("/conversations/{conversation_id}")
def get_generate_conversation(
    conversation_id: int,
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    conv = _conversation_or_404(session, conversation_id, user)
    messages = [
        _wire_message(m)
        for m in get_messages(session, conv.id)
        if m.role in ("user", "assistant")
    ]
    return {
        "id": conv.id,
        "title": conv.title,
        "status": conv.status,
        "plan": conv.plan,
        "dataset_id": conv.dataset_id,
        "messages": messages,
        # True while a planning turn is still running for this conversation
        # (its stream may have closed on the hard timeout); the client shows
        # a pending row and re-fetches until the assistant row lands.
        "in_flight": _turn_running(session, conv.id),
    }


@router.delete("/conversations/{conversation_id}")
def delete_generate_conversation(
    conversation_id: int,
    request: Request,
    session: Session = Depends(get_database),
):
    """Remove a conversation from the owner's resume list (transcript and
    credentials go with it; a dataset it built stays on the homescreen).
    Refused while a planning turn is still running for it — that turn
    writes its assistant row when it ends and must not write under a
    deleted row."""
    user = _require_user(request, session)
    conv = _conversation_or_404(session, conversation_id, user)
    if _turn_running(session, conv.id):
        raise _turn_in_flight_409()
    dataset_id = conv.dataset_id
    delete_conversation(session, conv)
    logger.info(
        f"generate[{conversation_id}]: conversation deleted by its owner "
        f"(dataset {dataset_id if dataset_id is not None else 'none'} kept)"
    )
    return {"ok": True, "dataset_id": dataset_id}


# ─────────────────────────────────────────────────────────────────────
# Chat turn (SSE)
# ─────────────────────────────────────────────────────────────────────

class MessageBody(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)


@router.post("/conversations/{conversation_id}/messages")
def post_generate_message(
    conversation_id: int,
    body: MessageBody,
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    conv = _conversation_or_404(session, conversation_id, user)
    if conv.dataset_id is not None and (
        DatasetTable().get_record_by_id(session, conv.dataset_id) is None
    ):
        raise HTTPException(
            status_code=409,
            detail="The dataset built from this conversation was deleted; "
            "start a new conversation to plan another dataset.",
        )
    if conv.status == "approved":
        raise HTTPException(
            status_code=409,
            detail="This conversation's plan is approved and building; "
            "start a new conversation to plan another dataset.",
        )

    # Real 501 up front (the /qa-agent-stream convention) so callers can
    # distinguish a capability gap from a mid-stream failure.
    try:
        from shared.ai_client import get_chat_client

        if not get_chat_client().supports_tool_use():
            raise NotImplementedError
    except NotImplementedError:
        raise HTTPException(
            status_code=501,
            detail="Generate needs a tool-capable chat provider (Anthropic).",
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=501, detail=f"Chat provider unavailable: {exc}")

    from generate_chat import stream_generate_turn

    if _turn_running(session, conv.id):
        raise _turn_in_flight_409()

    # The stream runs the turn on its own thread + session (see
    # generate_chat.stream_generate_turn); only ids and the resolved user
    # cross the boundary, never this request's session.
    return StreamingResponse(
        stream_generate_turn(conv.id, body.message, user),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


# ─────────────────────────────────────────────────────────────────────
# Credentials (values never reach the model; ciphertext at rest)
# ─────────────────────────────────────────────────────────────────────

class CredentialBody(BaseModel):
    provider: str = Field(min_length=1, max_length=255)
    kind: str = Field(pattern="^(api_key|oauth_refresh|basic)$")
    secret: str = Field(min_length=1, max_length=8192)


@router.post("/conversations/{conversation_id}/credentials")
def post_generate_credential(
    conversation_id: int,
    body: CredentialBody,
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    conv = _conversation_or_404(session, conversation_id, user)
    cred = store_credential(
        session, conv.id, str(user.id), body.provider, body.kind, body.secret
    )
    logger.info(
        f"generate[{conv.id}]: credential {cred.id} stored for "
        f"provider {body.provider!r} (value encrypted; not logged)"
    )
    return {"credential_id": cred.id, "provider": cred.provider}


# ─────────────────────────────────────────────────────────────────────
# Approve — THE mutation path
# ─────────────────────────────────────────────────────────────────────

@router.post("/conversations/{conversation_id}/approve")
def approve_generate_plan(
    conversation_id: int,
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    conv = _conversation_or_404(session, conversation_id, user)
    if conv.status == "approved":
        raise HTTPException(status_code=409, detail="Plan already approved.")
    plan = conv.plan
    if not plan or conv.status != "plan_proposed" or not plan.get("sources"):
        raise HTTPException(
            status_code=409,
            detail="No proposed plan to approve — ask the agent to "
            "propose_plan first.",
        )
    if not _workers_configured():
        raise HTTPException(
            status_code=409,
            detail="This deployment has no generate workers configured "
            "(LATENTLAB_GENERATE_WORKERS) — the build would never run.",
        )
    # A running turn may be about to replace the stored plan: never
    # execute a plan the user has not seen settle.
    if _turn_running(session, conv.id):
        raise _turn_in_flight_409()

    # Atomic status flip (guards the double-click race: two concurrent
    # approvals must not create two datasets). Only ONE request wins the
    # conditional UPDATE; the loser 409s. Approving also clears any
    # stale cancel flag — an approved build is a fresh sanction.
    flipped = (
        session.query(GenerationConversation)
        .filter(
            GenerationConversation.id == conv.id,
            GenerationConversation.status == "plan_proposed",
        )
        .update(
            {"status": "approved", "cancel_requested": False},
            synchronize_session=False,
        )
    )
    session.commit()
    if not flipped:
        raise HTTPException(status_code=409, detail="Plan already approved.")
    session.refresh(conv)
    plan = conv.plan  # the stored plan the flip locked in

    from shared.ai_client.settings import (
        EmbeddingConfigError,
        build_dataset_settings_seed,
    )
    from shared.ingest.spaces import stamp_embedding_pair
    from utils.slug_generator import generate_dataset_slug

    # The SAME seed every upload door builds (tenant → user → request
    # tiers over the deployment default) — Generate has no separate
    # embedding path. The provider/model pair is decided and recorded
    # here, before the dataset row exists, by the resolver every door and
    # both engines share; an incompatible pair (a user's AI Settings
    # pinning one provider while the model belongs to another) is a 422
    # the person can act on, never a build that dies in the embed job.
    settings_seed = build_dataset_settings_seed(user, None) or {}
    settings_seed["engine"] = "v2"
    try:
        stamp_embedding_pair(settings_seed, origin="your AI Settings")
    except EmbeddingConfigError as exc:
        # Undo the atomic status flip: nothing was built, so the plan is
        # still approvable once the settings are fixed.
        session.query(GenerationConversation).filter(
            GenerationConversation.id == conv.id,
            GenerationConversation.status == "approved",
            GenerationConversation.dataset_id.is_(None),
        ).update({"status": "plan_proposed"}, synchronize_session=False)
        session.commit()
        raise HTTPException(
            status_code=422,
            detail=f"Cannot build: {exc}",
        )

    refresh = plan.get("refresh") or {}
    live = refresh.get("mode") == "live"

    dataset = DatasetTable().create_record(
        session,
        name=plan["title"],
        slug=generate_dataset_slug(),
        description=plan.get("description")
        or f"Generated collection: {plan['title']}",
        owner_id=str(user.id),
        owner_email=user.email,
        public=False,
        data_type="csv",
        notes="generated (ADR-073)",
        settings=settings_seed,
        status="processing",
        sync_interval_seconds=(
            int(refresh.get("interval_seconds")) if live else None
        ),
    )
    session.commit()
    session.refresh(dataset)

    try:
        from shared.ingest import ensure_primary_space

        ensure_primary_space(session, dataset.id, settings_seed)
        source = V2Source(
            dataset_id=dataset.id,
            adapter_type="generate",
            config={
                "plan": plan,
                "conversation_id": conv.id,
                "field_map": {"group": "group"},
            },
        )
        session.add(source)
        conv.dataset_id = dataset.id  # status already flipped atomically
        session.commit()

        job = enqueue_job(
            session,
            "generate_collect",
            dataset_id=dataset.id,
            payload={"dataset_id": dataset.id, "conversation_id": conv.id},
            key_inputs={"dataset_id": dataset.id, "kind": "generate_collect"},
            force=True,
        )
    except Exception:
        # Ghost prevention (the v2-door convention): the dataset row is
        # committed — never leave it stuck on 'processing' with nothing
        # to advance it. The conversation's atomic flip is also reverted
        # so the user can fix and re-approve instead of being locked out.
        session.rollback()
        try:
            dataset.status = "error"
            # The conversation may already point at this dataset (the
            # link commits before the enqueue): unlink it either way, or
            # the row stays 'approved' with no job to ever advance it.
            session.query(GenerationConversation).filter(
                GenerationConversation.id == conv.id,
                GenerationConversation.status == "approved",
                sa.or_(
                    GenerationConversation.dataset_id.is_(None),
                    GenerationConversation.dataset_id == dataset.id,
                ),
            ).update(
                {"status": "plan_proposed", "dataset_id": None},
                synchronize_session=False,
            )
            session.commit()
        except Exception:
            logger.exception(
                f"generate[{conv.id}]: could not mark dataset "
                f"{dataset.id} as error after failed approve setup"
            )
        raise

    append_message(
        session,
        conv.id,
        "tool",
        {"text": f"Plan approved; building dataset {dataset.id} ({dataset.slug})."},
    )
    logger.info(
        f"generate[{conv.id}]: approved → dataset {dataset.id} "
        f"({dataset.slug}), job {job.id} (workers must be running: "
        f"LATENTLAB_GENERATE_WORKERS > 0)"
    )
    return {"dataset_id": dataset.id, "slug": dataset.slug, "job_id": job.id}


# ─────────────────────────────────────────────────────────────────────
# Status + cancel
# ─────────────────────────────────────────────────────────────────────

@router.get("/conversations/{conversation_id}/status")
def generate_status(
    conversation_id: int,
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    conv = _conversation_or_404(session, conversation_id, user)

    dataset_status = None
    dataset_slug = None
    jobs = None
    events: List[Dict[str, Any]] = []
    collected = None
    partial = None
    skipped_urls: Optional[int] = None
    failure: Dict[str, Any] = {}
    conversation_status = conv.status

    if conv.dataset_id is not None:
        dataset = DatasetTable().get_record_by_id(session, conv.dataset_id)
        if dataset is None:
            conversation_status = "dataset_deleted"
        else:
            dataset_status = dataset.status
            dataset_slug = dataset.slug
            if dataset.status in ("processing", "updating"):
                conversation_status = "building"
            elif dataset.status == "complete":
                conversation_status = "built"
            elif dataset.status in ("error", "failed"):
                conversation_status = "build_failed"
            jobs = dataset_job_summary(session, conv.dataset_id)
            if dataset.status in ("error", "failed") or (jobs or {}).get("failed"):
                # Wide enough for the builder's per-source diagnostics
                # (which URLs were skipped and why) — that text is what
                # the user needs to fix the plan.
                failure = root_failure(session, conv.dataset_id, error_chars=1500)
            for event in latest_events(session, conv.dataset_id, limit=10):
                events.append(
                    {"type": event.type, "payload": event.payload, "seq": event.seq}
                )
            # collected/partial come from targeted queries, not the shared
            # 10-event tail (later pipeline events would push them out).
            from shared.database.v2.models import DatasetEvent

            latest_gen = (
                session.query(DatasetEvent)
                .filter(
                    DatasetEvent.dataset_id == conv.dataset_id,
                    DatasetEvent.type.in_(
                        ("generate_progress", "generate_complete")
                    ),
                )
                .order_by(DatasetEvent.seq.desc())
                .first()
            )
            if latest_gen is not None:
                payload = latest_gen.payload or {}
                collected = payload.get(
                    "collected", payload.get("items_delivered")
                )
                if latest_gen.type == "generate_complete":
                    skipped_urls = payload.get("skipped_urls") or None
            latest_partial = (
                session.query(DatasetEvent)
                .filter(
                    DatasetEvent.dataset_id == conv.dataset_id,
                    DatasetEvent.type == "generate_partial",
                )
                .order_by(DatasetEvent.seq.desc())
                .first()
            )
            if latest_partial is not None and (
                latest_gen is None or latest_partial.seq >= latest_gen.seq - 1
            ):
                partial = {
                    "reason": (latest_partial.payload or {}).get("reason")
                }

    return {
        "conversation_status": conversation_status,
        "dataset_id": conv.dataset_id,
        "dataset_status": dataset_status,
        "dataset_slug": dataset_slug,
        "jobs": jobs,
        "recent_events": events,
        "collected": collected,
        "partial": partial,
        # Plan URLs the last collection could not read (PDFs, blocked or
        # empty pages) — the build still completed without them.
        "skipped_urls": skipped_urls,
        # The first non-cascade job failure — what actually broke.
        "root_failure": failure or None,
    }


@router.post("/conversations/{conversation_id}/cancel")
def cancel_generate_build(
    conversation_id: int,
    request: Request,
    session: Session = Depends(get_database),
):
    user = _require_user(request, session)
    conv = _conversation_or_404(session, conversation_id, user)
    if conv.status != "approved":
        raise HTTPException(
            status_code=409, detail="No build to cancel on this conversation."
        )
    conv.cancel_requested = True
    session.commit()
    return {"ok": True}
