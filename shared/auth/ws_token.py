"""Short-lived control tokens for the processing-server WebSocket.

The processing server's WebSocket (port 8765) accepts control verbs that
mutate datasets (rerunUMAP, updateKMeans, updateClusterList) or expose
internal state (getProcessorStatus). Browsers cannot read the httpOnly
NextAuth cookie, so the app server mints a purpose-scoped token
(`POST /v1/auth/ws-token`) that the client attaches to each control
message and the processing server verifies here.

Signed HS256 with the deployment-wide AUTH_SECRET — the same secret both
servers already receive in every deployment profile (Docker and
Electron). The dedicated audience keeps these tokens from being replayed
as NextAuth session JWTs and vice versa.
"""

import datetime
import os
from typing import Optional

import jwt

WS_CONTROL_AUDIENCE = "latentlab-ws-control"
WS_TOKEN_TTL_SECONDS = 600


def mint_ws_control_token(subject: str, ttl_seconds: int = WS_TOKEN_TTL_SECONDS) -> str:
    """Mint a control token. ``subject`` is a user id (stringified) or a
    ``service:<name>`` identity for server-to-server calls."""
    secret = os.getenv("AUTH_SECRET")
    if not secret:
        raise RuntimeError("AUTH_SECRET is not configured; cannot mint ws token")
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "sub": str(subject),
        "aud": WS_CONTROL_AUDIENCE,
        "iat": now,
        "exp": now + datetime.timedelta(seconds=ttl_seconds),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def verify_ws_control_token(token: str) -> Optional[str]:
    """Return the token's subject, or None for any invalid/expired/
    wrong-audience token. Never raises."""
    secret = os.getenv("AUTH_SECRET")
    if not secret or not token or not isinstance(token, str):
        return None
    try:
        payload = jwt.decode(
            token, secret, algorithms=["HS256"], audience=WS_CONTROL_AUDIENCE
        )
    except jwt.PyJWTError:
        return None
    sub = payload.get("sub")
    return str(sub) if sub else None
