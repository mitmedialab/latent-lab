"""Personal API key management endpoints (ADR-054).

Routes mounted under ``/v1/auth/api-keys``:

  POST   /v1/auth/api-keys           — create (returns full key once)
  GET    /v1/auth/api-keys           — list (no full keys)
  DELETE /v1/auth/api-keys/{id}      — revoke

These management endpoints **deliberately require a NextAuth session
cookie** — you cannot create or revoke keys using an API key. That
prevents an attacker who steals one key from minting more, and avoids
recursive lockouts where revoking the wrong key kills your script's
ability to revoke other keys. (See ADR-054 §"Endpoints".)
"""

from __future__ import annotations

import datetime as _dt
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from shared.auth.api_key import mint_key
from shared.database import ApiKey, User, get_database
from shared.utils.logging import get_logger

from .utils import verify_next_auth_jwt

logger = get_logger()
router = APIRouter(prefix="/auth/api-keys", tags=["api-keys"])


# Default key lifetime when the caller doesn't specify, per ADR-054.
DEFAULT_EXPIRY_DAYS = 365


# ---------------------------------------------------------------------------
# Auth dependency: NextAuth session ONLY (API keys can't manage api-keys)
# ---------------------------------------------------------------------------


def _session_user(
    request: Request,
    session: Session = Depends(get_database),
) -> User:
    """Resolve the requester via NextAuth session only — *not* via API key.

    This is the deliberate access boundary for the api-key management
    endpoints; see ADR-054. Raises 401 on missing/invalid JWT, 403 if
    the caller authenticated via API key (i.e. the Authorization
    header carries an ``lk_…`` Bearer).
    """
    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer lk_"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "API keys cannot be managed via API key auth — sign in to "
                "your account from a browser to manage keys."
            ),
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
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return user


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class CreateApiKeyRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    # None ⇒ never expires; otherwise 1..3650 days. Default applied
    # below if caller omits the field entirely.
    expires_in_days: Optional[int] = Field(
        default=None, ge=1, le=3650
    )


class CreateApiKeyResponse(BaseModel):
    id: int
    name: str
    prefix: str
    key: str                          # full token, returned ONCE
    expires_at: Optional[_dt.datetime]
    created_at: _dt.datetime


class ApiKeyListItem(BaseModel):
    id: int
    name: str
    prefix: str
    last_used_at: Optional[_dt.datetime]
    expires_at: Optional[_dt.datetime]
    revoked_at: Optional[_dt.datetime]
    created_at: _dt.datetime


class RevokeApiKeyResponse(BaseModel):
    id: int
    revoked_at: _dt.datetime


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("", response_model=CreateApiKeyResponse, status_code=status.HTTP_201_CREATED)
def create_api_key(
    body: CreateApiKeyRequest,
    user: User = Depends(_session_user),
    session: Session = Depends(get_database),
):
    """Mint a fresh API key for the authenticated user.

    The full key is returned ONCE in this response and never recoverable
    afterwards. The server only persists ``prefix`` (visible in UI/logs)
    and ``key_hash`` (SHA-256 for lookup).
    """
    minted = mint_key()

    if body.expires_in_days is None:
        expires_at = _dt.datetime.utcnow() + _dt.timedelta(days=DEFAULT_EXPIRY_DAYS)
    elif body.expires_in_days <= 0:
        # Pydantic enforces ge=1, but be defensive.
        expires_at = _dt.datetime.utcnow() + _dt.timedelta(days=DEFAULT_EXPIRY_DAYS)
    else:
        expires_at = _dt.datetime.utcnow() + _dt.timedelta(days=body.expires_in_days)

    row = ApiKey(
        user_id=user.id,
        prefix=minted.prefix,
        key_hash=minted.key_hash,
        name=body.name.strip(),
        expires_at=expires_at,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    logger.info(
        f"api_key created: user={user.id} id={row.id} prefix={row.prefix}"
    )

    return CreateApiKeyResponse(
        id=row.id,
        name=row.name,
        prefix=row.prefix,
        key=minted.full_key,
        expires_at=row.expires_at,
        created_at=row.created_at,
    )


@router.get("", response_model=List[ApiKeyListItem])
def list_api_keys(
    user: User = Depends(_session_user),
    session: Session = Depends(get_database),
):
    """List the authenticated user's API keys (without the secret)."""
    rows = (
        session.query(ApiKey)
        .filter(ApiKey.user_id == user.id)
        .order_by(ApiKey.created_at.desc())
        .all()
    )
    return [
        ApiKeyListItem(
            id=r.id,
            name=r.name,
            prefix=r.prefix,
            last_used_at=r.last_used_at,
            expires_at=r.expires_at,
            revoked_at=r.revoked_at,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.delete("/{key_id}", response_model=RevokeApiKeyResponse)
def revoke_api_key(
    key_id: int,
    user: User = Depends(_session_user),
    session: Session = Depends(get_database),
):
    """Soft-delete an API key. Subsequent auth attempts will 401."""
    row = (
        session.query(ApiKey)
        .filter(ApiKey.id == key_id, ApiKey.user_id == user.id)
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="API key not found",
        )
    if row.revoked_at is None:
        row.revoked_at = _dt.datetime.utcnow()
        session.commit()
        logger.info(f"api_key revoked: user={user.id} id={row.id}")
    return RevokeApiKeyResponse(id=row.id, revoked_at=row.revoked_at)
