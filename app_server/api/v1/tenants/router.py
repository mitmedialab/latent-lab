"""Tenant-facing routes for ADR-053.

Two surfaces:

1. ``POST /v1/auth/tenant-exchange`` — accepts an RS256 JWT signed by
   a tenant, returns a NextAuth-compatible HS256 JWT. The frontend
   ``/embed`` page calls this to bootstrap an iframe session.

2. ``POST/DELETE/GET /tenants/{slug}/sources/{type}/...`` — backend
   ingest + CRUD for push-mode sources, HMAC-authenticated against
   ``Tenant.hmac_secret``.

The four push endpoints are wired here so the surface is in one
place; pull-mode adapters (git) keep using their existing routes.
"""

from __future__ import annotations

import datetime
import hmac
import hashlib
import json
import os
from typing import Any, Optional

import jwt
import requests
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app_gating import require_upload_method  # ADR-074 per-deployment doors
from shared.app_registry import UPLOAD_TENANT_PUSH

from shared.database import get_database
from shared.database.models.auth import Tenant, User
from shared.live_sources import (
    get_source_spec,
    ingest_push_batch,
    push_source_path,
    soft_delete_push_items,
)
from shared.utils.logging import get_logger

logger = get_logger()

# Two routers so the tenant-exchange path lives under /v1/auth/* (next
# to the other auth endpoints) while the source push endpoints live at
# the top of the API.
auth_router = APIRouter(prefix="/v1/auth", tags=["tenant-auth"])
sources_router = APIRouter(prefix="/tenants", tags=["tenant-sources"])


# ---------------------------------------------------------------------------
# HMAC signature verification (backend-to-backend ingest)
# ---------------------------------------------------------------------------


def _resolve_tenant(slug: str, session: Session) -> Tenant:
    tenant = session.query(Tenant).filter(Tenant.slug == slug).first()
    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown tenant {slug!r}",
        )
    return tenant


async def verify_tenant_hmac(
    slug: str,
    request: Request,
    session: Session = Depends(get_database),
) -> Tenant:
    """FastAPI dependency: verifies ``X-Tenant-Signature-256`` on the
    raw body and returns the resolved Tenant row.

    Adapters that need stricter checks (per-source nonce reuse, time
    skew enforcement) can wrap this; the base verification is
    HMAC-SHA256 over body bytes.
    """
    tenant = _resolve_tenant(slug, session)
    sig = request.headers.get("X-Tenant-Signature-256", "")
    if not sig.startswith("sha256="):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-Tenant-Signature-256",
        )
    body = await request.body()
    # ADR-057: tenant.hmac_secret may be encrypted at rest; decrypt
    # before computing the expected signature. Plaintext legacy rows
    # pass through unchanged via crypto.decrypt's envelope check.
    from shared.auth.crypto import decrypt
    secret_plain = decrypt(tenant.hmac_secret or "")
    expected = (
        "sha256="
        + hmac.new(
            secret_plain.encode("utf-8"),
            body,
            hashlib.sha256,
        ).hexdigest()
    )
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bad signature",
        )
    return tenant


# ---------------------------------------------------------------------------
# Tenant -> NextAuth JWT exchange (iframe SSO bootstrap)
# ---------------------------------------------------------------------------


class TenantExchangeRequest(BaseModel):
    tenant_slug: str
    tenant_jwt: str


class TenantExchangeResponse(BaseModel):
    jwt: str
    user_id: int
    email: str


def _synth_email(tenant_slug: str, tenant_external_id: str) -> str:
    """RFC-5233 sub-addressed synthetic email for auto-provisioned users."""
    safe_ext = tenant_external_id.replace("@", "-").replace(" ", "_")
    return f"{tenant_slug}+{safe_ext}@tenants.latentlab"


def _provision_tenant_user(
    tenant: Tenant,
    tenant_external_id: str,
    session: Session,
    *,
    email_hint: Optional[str] = None,
    name_hint: Optional[str] = None,
) -> User:
    """Look up or create a User pinned to (tenant, tenant_external_id)."""
    existing = (
        session.query(User)
        .filter(
            User.tenant_id == tenant.id,
            User.tenant_external_id == tenant_external_id,
        )
        .first()
    )
    if existing:
        return existing

    email = email_hint or _synth_email(tenant.slug, tenant_external_id)
    user = User(
        email=email,
        full_name=name_hint or f"{tenant.name} user {tenant_external_id}",
        tenant_id=tenant.id,
        tenant_external_id=tenant_external_id,
        is_active=True,
    )
    session.add(user)
    session.flush()
    logger.info(
        f"tenant[{tenant.slug}]: provisioned user id={user.id} "
        f"external={tenant_external_id!r}"
    )
    return user


@auth_router.post("/tenant-exchange", response_model=TenantExchangeResponse)
def tenant_exchange(
    body: TenantExchangeRequest,
    session: Session = Depends(get_database),
):
    """Verify a tenant-signed RS256 JWT and mint a NextAuth-compatible JWT."""
    tenant = _resolve_tenant(body.tenant_slug, session)
    if not tenant.jwt_public_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tenant {tenant.slug!r} has no JWT public key configured",
        )

    try:
        payload = jwt.decode(
            body.tenant_jwt,
            tenant.jwt_public_key,
            algorithms=["RS256"],
            audience="latentlab",
            issuer=tenant.slug,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Tenant JWT expired"
        )
    except jwt.InvalidTokenError as e:
        logger.warning(f"tenant[{tenant.slug}]: invalid tenant JWT: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid tenant JWT: {e}",
        )

    tenant_external_id = str(payload["sub"])
    user = _provision_tenant_user(
        tenant,
        tenant_external_id,
        session,
        email_hint=payload.get("email"),
        name_hint=payload.get("name"),
    )
    session.commit()

    # Mint a NextAuth-compatible HS256 JWT (same algorithm + secret as
    # /api/auth/[...nextauth]/route.ts produces). This is the cookie
    # the frontend will set, after which all existing protected routes
    # and `verify_next_auth_jwt` see this user as logged-in.
    auth_secret = os.environ.get("AUTH_SECRET")
    if not auth_secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server misconfigured: AUTH_SECRET missing",
        )
    now = datetime.datetime.utcnow()
    nextauth_payload = {
        "sub": str(user.id),
        "id": str(user.id),
        "email": user.email,
        "name": user.full_name,
        "username": user.username,
        "is_active": user.is_active,
        # Tenant claims so the client can detect an iframe-SSO session
        # without an extra round-trip. `verify_next_auth_jwt` preserves
        # unknown claims, and the UI reads them via `/v1/auth/me` once
        # the cookie is set. ADR-053.
        "tenant_id": tenant.id,
        "tenant_slug": tenant.slug,
        "tenant_external_id": tenant_external_id,
        "iat": int(now.timestamp()),
        "exp": int((now + datetime.timedelta(days=30)).timestamp()),
    }
    next_jwt = jwt.encode(nextauth_payload, auth_secret, algorithm="HS256")

    return TenantExchangeResponse(jwt=next_jwt, user_id=user.id, email=user.email)


# ---------------------------------------------------------------------------
# Push-source endpoints
# ---------------------------------------------------------------------------


def _ensure_dataset_for_user(
    tenant: Tenant,
    source_type: str,
    user: User,
    session: Session,
    *,
    embedding_model: Optional[str] = None,
    embedding_dimensions: Optional[int] = None,
):
    """Auto-provision the per-user dataset for a push source if missing.

    Returns the Dataset row. Locks `embedding_model` /
    `embedding_dimensions` on first creation (subsequent ingests must
    match).
    """
    from shared.database import DatasetTable
    from utils.slug_generator import generate_dataset_slug

    table = DatasetTable()
    # We key the dataset by (owner_id, source_type) — one push-source
    # dataset per user. If a user later wants more, they create them
    # explicitly via the existing dataset CRUD.
    from shared.database import Dataset
    existing = (
        session.query(Dataset)
        .filter(
            Dataset.owner_id == str(user.id),
            Dataset.source_type == source_type,
        )
        .first()
    )
    if existing:
        return existing

    settings: dict[str, Any] = {}
    if embedding_model:
        settings["embedding_model"] = embedding_model
    if embedding_dimensions:
        settings["embedding_dimensions"] = embedding_dimensions

    # Backend-redesign routing for NEW push datasets: the legacy
    # `LATENTLAB_V2_PUSH_DATASETS=1` opt-in (ADR-071) still forces v2, and
    # otherwise the deployment default decides (ADR-078: `default_engine`
    # in AI Settings → `LATENTLAB_DEFAULT_ENGINE` → legacy) — the push
    # lane is at ingest parity (provided vectors, metadata, group), so it
    # follows the default like the CSV door. v2 here means content-hash
    # diffed items, the provided-vector lane and the job-queue DAG.
    from shared.engine_routing import UPLOAD_TENANT_PUSH as _PUSH_DOOR, decide_engine

    forced_v2 = os.environ.get("LATENTLAB_V2_PUSH_DATASETS", "").lower() in (
        "1", "true", "yes",
    )
    decision = decide_engine(_PUSH_DOOR)
    v2_engine = forced_v2 or decision.is_v2
    spec = get_source_spec(source_type)
    if v2_engine:
        settings["engine"] = "v2"
        # Decide + record the embedding pair up front through the resolver
        # every door uses, so the first source_sync cannot be the place it
        # fails. A stream that ships its own vectors (provides_embeddings)
        # never calls a provider: its declared model is a label for the
        # vectors, so the pair is recorded without compatibility checks.
        from shared.ai_client.settings import EmbeddingConfigError
        from shared.ingest.spaces import stamp_embedding_pair

        if spec is not None and getattr(spec, "provides_embeddings", False):
            settings["embedding_provided"] = True
        try:
            stamp_embedding_pair(settings, origin=f"tenant {tenant.slug}'s push stream")
        except EmbeddingConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    sync_interval = spec.default_sync_interval_seconds if spec else 60

    ds = table.create_record(
        session,
        name=f"{tenant.name} — {user.tenant_external_id}",
        slug=generate_dataset_slug(),
        description=f"Live {source_type} stream for {tenant.name} user "
                    f"{user.tenant_external_id}",
        owner_id=str(user.id),
        owner_email=user.email,
        public=False,
        data_type="live_folder",
        source_type=source_type,
        source_url=user.tenant_external_id,
        source_ref=None,
        sync_interval_seconds=sync_interval,
        auth_secret_ciphertext=None,
        webhook_secret=None,
        settings=settings or None,
    )
    session.flush()
    ds.folder_path = push_source_path(source_type, ds.id)
    if v2_engine:
        # v2 push datasets are born COMPLETE (empty map): the watcher only
        # ticks complete datasets, and each pushed batch syncs through a
        # source_sync job. 'pending' would strand them — the legacy poller
        # skips v2 datasets by design.
        ds.status = "complete"
    session.commit()
    session.refresh(ds)
    if v2_engine:
        from shared.database.v2.models import Source as V2Source
        from shared.ingest import ensure_primary_space

        ensure_primary_space(session, ds.id, ds.settings or {})
        session.add(
            V2Source(
                dataset_id=ds.id,
                adapter_type=source_type,
                config={
                    "source_type": source_type,
                    "field_map": {"group": "group"},
                },
            )
        )
        session.commit()
    logger.info(
        f"tenant[{tenant.slug}]: auto-provisioned dataset {ds.id} "
        f"for user {user.id} (source_type={source_type}, "
        f"engine={'v2' if v2_engine else 'legacy'})"
    )
    return ds


def _signal_processing_server(dataset_id: int) -> bool:
    """Best-effort poke at the processing server to drain pending soon."""
    proc_url = os.environ.get(
        "PROCESSING_SERVER_URL", "http://processing-server:8766"
    )
    try:
        resp = requests.post(f"{proc_url}/sync-now/{dataset_id}", timeout=5)
        return resp.status_code == 200
    except Exception as e:
        logger.warning(f"tenant ingest: failed to notify processor: {e}")
        return False


class IngestRequest(BaseModel):
    tenant_external_user_id: str
    batch_id: Optional[str] = None
    items: list[dict]


@sources_router.post(
    "/{slug}/sources/{source_type}/ingest",
    # Partner push is a hosted door: closed on Mirror, filescape and Electron.
    dependencies=[Depends(require_upload_method(UPLOAD_TENANT_PUSH))],
)
async def push_ingest(
    slug: str,
    source_type: str,
    request: Request,
    tenant: Tenant = Depends(verify_tenant_hmac),
    session: Session = Depends(get_database),
):
    """Persist a pushed batch, auto-provisioning user + dataset on first sight.

    Strict embedding-model lock: if the dataset's
    `settings.embedding_model` is set, every item's `embeddingModel`
    must match. First batch establishes the lock from the items'
    declared model.
    """
    spec = get_source_spec(source_type)
    if spec is None or not spec.accepts_push:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Source type {source_type!r} does not accept push",
        )

    raw = await request.body()
    try:
        body = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Body must be JSON")
    try:
        parsed = IngestRequest(**body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid payload: {e}")

    if not parsed.items:
        raise HTTPException(status_code=400, detail="items must be non-empty")

    user = _provision_tenant_user(
        tenant, parsed.tenant_external_user_id, session
    )

    # Determine embedding model/dims. If the spec advertises
    # provides_embeddings, every item should carry an embedding; we
    # take the model + dimensions from the first item, then enforce.
    embedding_model = None
    embedding_dimensions = None
    if spec.provides_embeddings:
        first = parsed.items[0]
        embedding_model = first.get("embeddingModel")
        emb = first.get("embedding")
        if isinstance(emb, list):
            embedding_dimensions = len(emb)

    dataset = _ensure_dataset_for_user(
        tenant,
        source_type,
        user,
        session,
        embedding_model=embedding_model,
        embedding_dimensions=embedding_dimensions,
    )

    # Strict lock: reject batches whose model/dims diverge from the
    # dataset's recorded values.
    locked_settings = dataset.settings or {}
    locked_model = locked_settings.get("embedding_model")
    locked_dims = locked_settings.get("embedding_dimensions")
    if spec.provides_embeddings and (locked_model or locked_dims):
        for item in parsed.items:
            m = item.get("embeddingModel")
            if locked_model and m and m != locked_model:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Embedding model mismatch: dataset locked to "
                        f"{locked_model!r}, batch declared {m!r}"
                    ),
                )
            emb = item.get("embedding")
            if locked_dims and isinstance(emb, list) and len(emb) != locked_dims:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Embedding dimension mismatch: dataset locked to "
                        f"{locked_dims}, batch item has {len(emb)}"
                    ),
                )

    try:
        batch_id = ingest_push_batch(
            source_type,
            dataset.id,
            {"batch_id": parsed.batch_id, "items": parsed.items},
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    _signal_processing_server(dataset.id)
    return {
        "status": "queued",
        "dataset_id": dataset.id,
        "batch_id": batch_id,
    }


@sources_router.delete("/{slug}/sources/{source_type}/users/{tenant_external_user_id}")
def push_drop_user(
    slug: str,
    source_type: str,
    tenant_external_user_id: str,
    tenant: Tenant = Depends(verify_tenant_hmac),
    session: Session = Depends(get_database),
):
    """Delete the user's push-source dataset entirely.

    The User row is preserved (they may still have other datasets); only
    the source-typed dataset for this user is dropped.
    """
    from shared.database import Dataset, DatasetTable

    user = (
        session.query(User)
        .filter(
            User.tenant_id == tenant.id,
            User.tenant_external_id == tenant_external_user_id,
        )
        .first()
    )
    if not user:
        raise HTTPException(status_code=404, detail="No such tenant user")

    ds = (
        session.query(Dataset)
        .filter(
            Dataset.owner_id == str(user.id),
            Dataset.source_type == source_type,
        )
        .first()
    )
    if not ds:
        return {"status": "noop", "user_id": user.id}

    # Reuse the existing dataset deletion machinery so all relations clean up.
    DatasetTable().delete_dataset(session, ds)
    session.commit()
    return {"status": "deleted", "user_id": user.id, "dataset_id": ds.id}


class DropItemsRequest(BaseModel):
    ids: list[str]


@sources_router.delete("/{slug}/sources/{source_type}/users/{tenant_external_user_id}/items")
async def push_drop_items(
    slug: str,
    source_type: str,
    tenant_external_user_id: str,
    request: Request,
    tenant: Tenant = Depends(verify_tenant_hmac),
    session: Session = Depends(get_database),
):
    """Soft-delete specific items from a user's map.

    Implementation: enqueue a synthetic batch where each row has
    ``activeCollected: false`` — the watcher's next tick translates
    that into deletions through the standard pipeline.
    """
    from shared.database import Dataset

    raw = await request.body()
    try:
        body = json.loads(raw or b"{}")
        parsed = DropItemsRequest(**body)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid payload: {e}")
    if not parsed.ids:
        raise HTTPException(status_code=400, detail="ids must be non-empty")

    user = (
        session.query(User)
        .filter(
            User.tenant_id == tenant.id,
            User.tenant_external_id == tenant_external_user_id,
        )
        .first()
    )
    if not user:
        raise HTTPException(status_code=404, detail="No such tenant user")
    ds = (
        session.query(Dataset)
        .filter(
            Dataset.owner_id == str(user.id),
            Dataset.source_type == source_type,
        )
        .first()
    )
    if not ds:
        raise HTTPException(status_code=404, detail="No dataset for tenant user")

    batch_id = soft_delete_push_items(source_type, ds.id, parsed.ids)
    _signal_processing_server(ds.id)
    return {"status": "queued", "dataset_id": ds.id, "batch_id": batch_id, "count": len(parsed.ids)}


@sources_router.get("/{slug}/sources/{source_type}/users/{tenant_external_user_id}/status")
def push_status(
    slug: str,
    source_type: str,
    tenant_external_user_id: str,
    tenant: Tenant = Depends(verify_tenant_hmac),
    session: Session = Depends(get_database),
):
    """Inspect a tenant user's dataset state without diving into Datasets API."""
    from shared.database import Dataset, Object

    user = (
        session.query(User)
        .filter(
            User.tenant_id == tenant.id,
            User.tenant_external_id == tenant_external_user_id,
        )
        .first()
    )
    if not user:
        raise HTTPException(status_code=404, detail="No such tenant user")
    ds = (
        session.query(Dataset)
        .filter(
            Dataset.owner_id == str(user.id),
            Dataset.source_type == source_type,
        )
        .first()
    )
    if not ds:
        return {"status": "absent", "user_id": user.id}

    pending_dir = os.path.join(push_source_path(source_type, ds.id), "pending")
    pending_count = 0
    if os.path.isdir(pending_dir):
        try:
            pending_count = sum(
                1 for f in os.listdir(pending_dir) if f.endswith(".jsonl")
            )
        except OSError:
            pending_count = -1

    item_count = (
        session.query(Object).filter(Object.dataset_id == ds.id).count()
    )

    return {
        "status": ds.status,
        "dataset_id": ds.id,
        "user_id": user.id,
        "last_synced_at": ds.last_synced_at.isoformat() if ds.last_synced_at else None,
        "last_synced_token": ds.last_synced_sha,
        "item_count": item_count,
        "pending_batches": pending_count,
        "embedding_model": (ds.settings or {}).get("embedding_model"),
        "embedding_dimensions": (ds.settings or {}).get("embedding_dimensions"),
    }


# ---------------------------------------------------------------------------
# Tenant settings (ADR-056 Phase C)
# ---------------------------------------------------------------------------
#
# Tenant admins publish a default ``PipelineSettings`` template that
# applies to every user owned by that tenant. The template sits
# between user and system in the upload-time resolver chain:
#
#     request > user > tenant > system > env
#
# User settings always win over the tenant template (the user can
# override any default via PATCH /v1/auth/me/settings). Tenant
# settings are NOT consulted at query-time — that stays admin-
# managed deployment policy.
#
# Auth is HMAC, same pattern as the ingest endpoints. Tenant
# admins hold their HMAC secret; LatentLab never trusts an
# unauthenticated PATCH here.


@sources_router.get(
    "/{slug}/settings",
    summary="Return the tenant's default PipelineSettings template",
)
async def get_tenant_settings_endpoint(
    tenant: Tenant = Depends(verify_tenant_hmac),
):
    """Returns the current ``default_user_settings`` template.
    Secret-flagged fields (provider API keys) are masked to
    ``"..." + last4`` — same redaction format as
    ``/v1/auth/me/settings``. ADR-057: decrypt-then-mask so the
    last4 reflects the plaintext, not the ciphertext."""
    from shared.ai_client.settings_schema import secret_keys
    from shared.auth.crypto import decrypt_secret_fields

    raw = decrypt_secret_fields(dict(getattr(tenant, "default_user_settings", None) or {}))
    out: dict = {}
    secret_field_names = secret_keys()
    for k, v in raw.items():
        if k in secret_field_names and isinstance(v, str) and v:
            out[k] = "****" if len(v) <= 4 else "..." + v[-4:]
        else:
            out[k] = v
    return {"settings": out}


@sources_router.patch(
    "/{slug}/settings",
    summary="Update the tenant's default PipelineSettings template",
)
async def patch_tenant_settings_endpoint(
    request: Request,
    tenant: Tenant = Depends(verify_tenant_hmac),
    session: Session = Depends(get_database),
):
    """Validates the body against ``PipelineSettings`` (so the same
    allowlist / type rules that apply to per-user settings apply
    here). Setting a key to ``null`` removes it from the template.

    Body is read raw because ``verify_tenant_hmac`` already consumed
    it for signature verification — re-parsing as JSON here is the
    canonical pattern used by the ingest routes too.
    """
    from shared.ai_client.settings_schema import PipelineSettings

    body_bytes = await request.body()
    if not body_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Empty body",
        )
    try:
        import json
        payload = json.loads(body_bytes)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Body must be JSON",
        )
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Body must be a JSON object",
        )

    # extra='forbid' on PipelineSettings rejects unknown keys with
    # field-level paths; out-of-bounds + wrong types also fail here.
    try:
        model = PipelineSettings.model_validate(payload)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(e),
        )

    explicit = model.model_dump(exclude_unset=True)
    # ADR-057: stored dict may hold encrypted secrets; decrypt for
    # the merge so we operate on consistent plaintext values, then
    # encrypt before writing.
    from shared.auth.crypto import decrypt_secret_fields, encrypt_secret_fields
    current = decrypt_secret_fields(dict(tenant.default_user_settings or {}))
    for k, v in explicit.items():
        if v is None or v == "":
            # null deletes; so does a blanked string (a stored '' used to
            # pin "no model" on top of the deployment default).
            current.pop(k, None)
        else:
            current[k] = v

    # The embedding provider and model are a PAIR: a template that pins a
    # provider must resolve, with the deployment tier beneath it, to a
    # model that provider can run — otherwise every v2 dataset this
    # tenant's users create fails in the embed step. Same resolver as
    # every upload door and the per-user / system PATCHes.
    if "embedding_provider" in explicit or "embedding_model" in explicit:
        from shared.ai_client.settings import (
            EmbeddingConfigError,
            resolve_embedding_space,
        )

        try:
            resolve_embedding_space(
                current, origin=f"tenant {tenant.slug}'s default settings"
            )
        except EmbeddingConfigError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            )

    tenant.default_user_settings = encrypt_secret_fields(current)
    session.commit()
    return {"status": "ok", "key_count": len(current)}

