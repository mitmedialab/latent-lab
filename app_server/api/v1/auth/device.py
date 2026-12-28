"""Device-code authorization for agents (ADR-055).

OAuth-style flow that lets a CLI/agent obtain a personal API key
without the user pasting tokens around. Three public endpoints + one
session-cookie endpoint:

  POST /v1/auth/device/start       (no auth)  — agent kicks off
  POST /v1/auth/device/poll        (no auth)  — agent polls for key
  GET  /v1/auth/device/info        (cookie)   — /device page reads
  POST /v1/auth/device/approve     (cookie)   — /device page submits

The flow is symmetric with `gh auth login` and most other OAuth
device-authorization implementations.

The minted API key plaintext is briefly stored on the device_code
row (between approval and the next successful poll); see ADR-055
§"Threat model".
"""

from __future__ import annotations

import datetime as _dt
import os
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from shared.auth.api_key import mint_key
from shared.database import ApiKey, DeviceCode, User, get_database
from shared.utils.logging import get_logger

from .utils import verify_next_auth_jwt

# See router.py: top-level when the server runs, package form in the
# file-location test loaders.
try:
    from rate_limit import rate_limited
except ModuleNotFoundError:  # pragma: no cover - test loaders only
    from app_server.rate_limit import rate_limited

logger = get_logger()
router = APIRouter(prefix="/auth/device", tags=["device-auth"])

# Defaults
DEVICE_CODE_TTL_SECONDS = 15 * 60          # 15 min user-facing window
POLL_INTERVAL_SECONDS = 5                  # what we tell the agent to wait
DEFAULT_KEY_NAME = "Device-authorized client"
DEFAULT_KEY_EXPIRY_DAYS = 365
# A device-code row is dead a day after it expired (consumed, denied or never
# approved alike): /start sweeps those so the table cannot grow without bound
# under an anonymous flood.
STALE_DEVICE_CODE_AGE = _dt.timedelta(days=1)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _generate_device_code() -> str:
    return secrets.token_urlsafe(48)         # ~64 chars, 256+ bits entropy


def _generate_user_code() -> str:
    """Short human-friendly code, e.g. ``ABCD-1234``.

    Uses unambiguous alphanum (no 0/O/1/I) so users typing it from a
    terminal don't get tripped up.
    """
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _now() -> _dt.datetime:
    return _dt.datetime.utcnow()


def _verification_url(request: Request) -> str:
    """Public URL the user opens in their browser to approve a device.

    Honours ``PUBLIC_BASE_URL`` (set in compose for proxied deploys) so
    agents don't get back the in-container bind URL when nginx is in
    front. Falls back to ``request.base_url`` for direct-to-API dev.
    """
    env = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
    if env:
        base = env
    else:
        base = str(request.base_url).rstrip("/")
    # Strip /api if it's the FastAPI prefix — the /device page lives
    # on the Next.js client at the root.
    if base.endswith("/api"):
        base = base[:-4]
    return f"{base}/device"


def _resolve_session_user(request: Request, session: Session) -> User:
    """Like `_session_user` in api_keys.py — but local so device.py
    is self-contained."""
    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer lk_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="API keys cannot approve device codes — sign in via browser.",
        )
    payload = verify_next_auth_jwt(request)
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload: missing user ID",
        )
    user = session.query(User).filter(User.id == int(sub)).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    return user


def _sweep_stale_device_codes(session: Session) -> int:
    """Delete device-code rows whose expiry is more than a day in the past.
    Cheap (one indexed DELETE) and best-effort: a failure is logged, never
    surfaced to the caller."""
    cutoff = _now() - STALE_DEVICE_CODE_AGE
    try:
        deleted = (
            session.query(DeviceCode)
            .filter(DeviceCode.expires_at < cutoff)
            .delete(synchronize_session=False)
        )
        session.commit()
    except Exception as e:  # noqa: BLE001 - housekeeping must not fail /start
        session.rollback()
        logger.warning(f"device_code: stale-row sweep failed: {e}")
        return 0
    if deleted:
        logger.info(f"device_code: swept {deleted} stale row(s)")
    return int(deleted or 0)


def _refresh_status_if_expired(row: DeviceCode, session: Session) -> None:
    """If a row is still ``pending`` past its expiry, flip it to
    ``expired`` so subsequent polls return a sensible status."""
    if row.status == "pending" and row.expires_at < _now():
        row.status = "expired"
        session.commit()


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class StartRequest(BaseModel):
    client_name: Optional[str] = Field(
        default=None, max_length=255,
        description="Optional human label shown on the approval page (e.g. 'Claude Desktop').",
    )


class StartResponse(BaseModel):
    device_code: str
    user_code: str
    verification_url: str
    expires_in: int             # seconds
    interval: int               # seconds between polls


class PollRequest(BaseModel):
    device_code: str = Field(..., min_length=8, max_length=128)


class PollResponse(BaseModel):
    status: str                                 # pending / approved / denied / expired
    api_key: Optional[str] = None               # only present when status="approved"
    api_key_prefix: Optional[str] = None        # safe to log
    expires_at: Optional[_dt.datetime] = None   # of the API key (not the device code)


class InfoResponse(BaseModel):
    user_code: str
    client_name: Optional[str]
    requested_at: _dt.datetime
    expires_at: _dt.datetime
    status: str


class ApproveRequest(BaseModel):
    user_code: str = Field(..., min_length=4, max_length=16)
    api_key_name: Optional[str] = Field(default=None, max_length=255)
    expires_in_days: Optional[int] = Field(default=None, ge=1, le=3650)


class ApproveResponse(BaseModel):
    device_code_id: int
    api_key_id: int


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/start",
    response_model=StartResponse,
    # Anonymous row creation: 20 an hour per address is generous for a
    # person setting up agents and a brake on a flood.
    dependencies=[Depends(rate_limited("auth-device-start", 20, 60 * 60))],
)
def start_device_flow(
    body: StartRequest,
    request: Request,
    session: Session = Depends(get_database),
):
    """Initiate device authorization. Returns the codes the agent shows
    to the user, plus polling parameters."""
    _sweep_stale_device_codes(session)
    now = _now()
    expires_at = now + _dt.timedelta(seconds=DEVICE_CODE_TTL_SECONDS)

    # Loop a few times to handle the (vanishingly unlikely) collision on
    # user_code — the unique-index will raise if we hit one.
    for _ in range(5):
        row = DeviceCode(
            device_code=_generate_device_code(),
            user_code=_generate_user_code(),
            status="pending",
            client_name=(body.client_name or "").strip() or None,
            expires_at=expires_at,
        )
        try:
            session.add(row)
            session.commit()
            break
        except Exception:
            session.rollback()
            continue
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not allocate device code — please retry.",
        )

    logger.info(
        f"device_code: started id={row.id} user_code={row.user_code} "
        f"client={body.client_name!r}"
    )
    return StartResponse(
        device_code=row.device_code,
        user_code=row.user_code,
        verification_url=_verification_url(request),
        expires_in=DEVICE_CODE_TTL_SECONDS,
        interval=POLL_INTERVAL_SECONDS,
    )


@router.post("/poll", response_model=PollResponse)
def poll_device_flow(
    body: PollRequest,
    session: Session = Depends(get_database),
):
    """Agent polls here every ``interval`` seconds. Returns ``pending``
    until the user approves, then returns the API key plaintext exactly
    once. Subsequent polls return ``denied`` (consumed)."""
    row = (
        session.query(DeviceCode)
        .filter(DeviceCode.device_code == body.device_code)
        .first()
    )
    if row is None:
        # Don't reveal whether the device_code ever existed — return the
        # same shape pending-but-unknown clients see.
        return PollResponse(status="denied")

    _refresh_status_if_expired(row, session)
    row.last_polled_at = _now()
    session.commit()

    if row.status == "pending":
        return PollResponse(status="pending")
    if row.status in ("denied", "expired"):
        return PollResponse(status=row.status)
    if row.status == "consumed":
        # Already returned the key once; further polls 'denied' to make
        # replay obvious.
        return PollResponse(status="denied")

    # status == "approved" — first successful poll. Return the key,
    # then wipe the plaintext + flip status to "consumed" atomically.
    if not row.api_key_plain or not row.api_key_id:
        # Shouldn't happen if /approve set both, but be defensive.
        logger.error(
            f"device_code id={row.id} approved but missing plaintext/api_key_id"
        )
        return PollResponse(status="denied")

    api_key_plain = row.api_key_plain
    api_key = (
        session.query(ApiKey).filter(ApiKey.id == row.api_key_id).first()
    )
    if api_key is None:
        logger.error(f"device_code id={row.id} references missing api_key_id={row.api_key_id}")
        return PollResponse(status="denied")

    row.api_key_plain = None
    row.status = "consumed"
    row.consumed_at = _now()
    session.commit()
    logger.info(
        f"device_code: consumed id={row.id} api_key_id={api_key.id} "
        f"prefix={api_key.prefix}"
    )

    return PollResponse(
        status="approved",
        api_key=api_key_plain,
        api_key_prefix=api_key.prefix,
        expires_at=api_key.expires_at,
    )


@router.get("/info", response_model=InfoResponse)
def device_info(
    user_code: str,
    request: Request,
    session: Session = Depends(get_database),
):
    """Look up a device-code request by its short ``user_code``. Used
    by the /device page to show 'Approve <client_name>?'."""
    # Session-only — the /device page is browser-rendered.
    _resolve_session_user(request, session)

    row = (
        session.query(DeviceCode)
        .filter(DeviceCode.user_code == user_code.upper().strip())
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Unknown user_code")
    _refresh_status_if_expired(row, session)
    return InfoResponse(
        user_code=row.user_code,
        client_name=row.client_name,
        requested_at=row.created_at,
        expires_at=row.expires_at,
        status=row.status,
    )


@router.post("/approve", response_model=ApproveResponse)
def approve_device_flow(
    body: ApproveRequest,
    request: Request,
    session: Session = Depends(get_database),
):
    """User-facing approval. Mints an API key for the signed-in user
    and stashes its plaintext on the device-code row so the agent's
    next poll can return it.

    Requires NextAuth session (cookie) — API keys cannot approve
    device codes (lateral-movement containment, like /api-keys).
    """
    user = _resolve_session_user(request, session)

    row = (
        session.query(DeviceCode)
        .filter(DeviceCode.user_code == body.user_code.upper().strip())
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Unknown user_code")
    _refresh_status_if_expired(row, session)
    if row.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Device code is {row.status} — request a new one.",
        )

    minted = mint_key()
    if body.expires_in_days is None:
        api_key_expires = _now() + _dt.timedelta(days=DEFAULT_KEY_EXPIRY_DAYS)
    else:
        api_key_expires = _now() + _dt.timedelta(days=body.expires_in_days)

    label = (body.api_key_name or row.client_name or DEFAULT_KEY_NAME)[:255]
    api_key_row = ApiKey(
        user_id=user.id,
        prefix=minted.prefix,
        key_hash=minted.key_hash,
        name=label,
        expires_at=api_key_expires,
    )
    session.add(api_key_row)
    session.flush()    # populate api_key_row.id

    row.user_id = user.id
    row.api_key_id = api_key_row.id
    row.api_key_plain = minted.full_key
    row.status = "approved"
    row.approved_at = _now()
    session.commit()

    logger.info(
        f"device_code: approved id={row.id} user={user.id} "
        f"api_key_id={api_key_row.id}"
    )
    return ApproveResponse(
        device_code_id=row.id, api_key_id=api_key_row.id
    )
