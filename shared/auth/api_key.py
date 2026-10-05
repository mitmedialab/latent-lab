"""Personal API key minting + verification (ADR-054).

A key is a string with shape ``lk_live_<32 hex chars>``:

  ``lk_``      — product prefix; lets logs/proxies recognise our keys
  ``live_``    — environment marker (only `live_` today; reserved for
                 future ``test_`` per ADR-054 §"Out of scope")
  ``<32 hex>`` — 128 bits of entropy from ``secrets.token_hex(16)``

The full key is shown to the user **once** at creation. The server
only persists:

  ``prefix``    first 16 chars (e.g. ``lk_live_a1b2c3d4``) — visible
                in UI/logs to identify a key without exposing it
  ``key_hash``  SHA-256(full_key) hex — lookup index

Verification: hash the bearer token, look up by ``key_hash``, check
``revoked_at`` and ``expires_at``, return the User. Constant-time
comparison happens implicitly via the hash equality lookup.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime
from typing import NamedTuple, Optional

from sqlalchemy.orm import Session

from shared.database import ApiKey, User


KEY_PREFIX = "lk_live_"
KEY_HEX_LENGTH = 32  # token_hex(16) → 32 hex chars (128 bits)
PREFIX_VISIBLE_CHARS = 16  # length stored in api_keys.prefix column


class MintedKey(NamedTuple):
    """The result of minting a fresh API key."""

    full_key: str       # ``lk_live_<32 hex>`` — show to user ONCE
    prefix: str         # first 16 chars — store + show in UI/logs
    key_hash: str       # sha256(full_key) hex — store for lookup


def mint_key() -> MintedKey:
    """Generate a fresh API key. Caller persists prefix + key_hash."""
    body = secrets.token_hex(KEY_HEX_LENGTH // 2)  # 16 bytes → 32 hex chars
    full_key = f"{KEY_PREFIX}{body}"
    return MintedKey(
        full_key=full_key,
        prefix=full_key[:PREFIX_VISIBLE_CHARS],
        key_hash=hash_key(full_key),
    )


def hash_key(full_key: str) -> str:
    """SHA-256 hex of the full key."""
    return hashlib.sha256(full_key.encode("utf-8")).hexdigest()


def looks_like_api_key(token: str) -> bool:
    """Cheap check that lets the auth chain branch before DB lookup."""
    return isinstance(token, str) and token.startswith("lk_")


def parse_bearer(authorization_header: Optional[str]) -> Optional[str]:
    """Pull the bearer value out of ``Authorization: Bearer …``."""
    if not authorization_header:
        return None
    if not authorization_header.lower().startswith("bearer "):
        return None
    return authorization_header[len("bearer "):].strip() or None


class ApiKeyResolution(NamedTuple):
    user: User
    api_key: ApiKey


def verify_api_key(token: str, session: Session) -> Optional[ApiKeyResolution]:
    """Look up an API key by its hash; verify not revoked / expired.

    Returns the (User, ApiKey) pair on success, or None on any
    failure (unknown, revoked, expired, dangling user). The caller
    is responsible for raising 401 — this function never raises.

    The ``api_keys.last_used_at`` timestamp is updated as a side
    effect (write-coalesced: at most once per minute per key).
    """
    if not looks_like_api_key(token):
        return None

    key_hash = hash_key(token)
    row = (
        session.query(ApiKey)
        .filter(ApiKey.key_hash == key_hash)
        .first()
    )
    if row is None:
        return None
    if row.revoked_at is not None:
        return None
    if row.expires_at is not None and row.expires_at < datetime.utcnow():
        return None

    user = session.query(User).filter(User.id == row.user_id).first()
    if user is None or user.is_active is False:
        return None

    _touch_last_used(row, session)
    return ApiKeyResolution(user=user, api_key=row)


# Internal: best-effort timestamp update. Avoids hammering the DB on
# every authenticated request — at most one UPDATE per minute per key.
_LAST_USED_DEBOUNCE_SECONDS = 60


def _touch_last_used(row: ApiKey, session: Session) -> None:
    now = datetime.utcnow()
    if (
        row.last_used_at is not None
        and (now - row.last_used_at).total_seconds() < _LAST_USED_DEBOUNCE_SECONDS
    ):
        return
    try:
        row.last_used_at = now
        session.commit()
    except Exception:
        # Last-used tracking is non-critical; never let it break a request.
        session.rollback()
