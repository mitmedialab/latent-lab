"""Per-user Google Drive OAuth for live-URL datasets.

Two endpoints power a popup-based authorization-code flow whose only
job is to obtain a long-lived **refresh token** for read-only Drive
access, which the upload modal then submits as the dataset's
`auth_token` (stored encrypted at rest, exactly like a git PAT):

  GET /v1/auth/gdrive/start     (cookie)  — opens Google consent
  GET /v1/auth/gdrive/callback  (public)  — exchanges code, postMessages
                                            the refresh token to the opener

The `state` is a short-lived HS256 JWT (signed with AUTH_SECRET) binding
the flow to the signed-in user, so the callback can't be driven by a
third party. We never persist anything here — the refresh token reaches
the modal via same-origin postMessage and is stored only when the user
actually creates the dataset.

Requires GOOGLE_OAUTH_CLIENT_ID / GOOGLE_OAUTH_CLIENT_SECRET /
GOOGLE_OAUTH_REDIRECT_URI on the app server.
"""

from __future__ import annotations

import datetime as _dt
import html
import json
import os
import secrets
from urllib.parse import urlencode, urlparse

import jwt
import requests
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from shared.utils.logging import get_logger

from .utils import verify_next_auth_jwt

logger = get_logger()
router = APIRouter(prefix="/auth/gdrive", tags=["gdrive-auth"])

_GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
_DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
_STATE_TTL_SECONDS = 10 * 60


def _oauth_env() -> tuple[str, str, str]:
    cid = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
    secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
    redirect = os.environ.get("GOOGLE_OAUTH_REDIRECT_URI", "").strip()
    if not (cid and secret and redirect):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Google Drive sign-in is not configured on this "
                "deployment (missing GOOGLE_OAUTH_CLIENT_ID / "
                "GOOGLE_OAUTH_CLIENT_SECRET / GOOGLE_OAUTH_REDIRECT_URI)."
            ),
        )
    return cid, secret, redirect


def _auth_secret() -> str:
    secret = os.environ.get("AUTH_SECRET")
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server authentication configuration error",
        )
    return secret


def _client_origin() -> str:
    """Origin allowed to receive the postMessage (the Next.js client).

    Derived from PUBLIC_BASE_URL (falling back to NEXTAUTH_URL, which is
    the client's public URL by definition) with any trailing ``/api``
    stripped and reduced to scheme://host[:port], so it matches
    `window.location.origin` of the page that opened the popup. Empty when
    neither variable is set — the caller then refuses to relay the token
    rather than broadcast it to any opener (``postMessage(..., "*")``).
    """
    for var in ("PUBLIC_BASE_URL", "NEXTAUTH_URL"):
        base = os.environ.get(var, "").strip().rstrip("/")
        if base.endswith("/api"):
            base = base[:-4]
        if not base:
            continue
        parsed = urlparse(base)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return ""


@router.get("/start")
def gdrive_start(request: Request):
    """Redirect the popup to Google's consent screen.

    Requires a signed-in session (cookie). Encodes the user id into a
    signed, short-lived `state` so the callback can verify the flow.
    """
    payload = verify_next_auth_jwt(request)
    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload: missing user ID",
        )

    client_id, _secret, redirect_uri = _oauth_env()
    now = _dt.datetime.utcnow()
    state = jwt.encode(
        {
            "sub": str(sub),
            "nonce": secrets.token_urlsafe(16),
            "iat": now,
            "exp": now + _dt.timedelta(seconds=_STATE_TTL_SECONDS),
            "purpose": "gdrive_oauth",
        },
        _auth_secret(),
        algorithm="HS256",
    )
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": _DRIVE_SCOPE,
        "access_type": "offline",       # ask for a refresh token
        "prompt": "consent",            # force refresh token even on re-auth
        "include_granted_scopes": "true",
        "state": state,
    }
    return RedirectResponse(url=f"{_GOOGLE_AUTH_URI}?{urlencode(params)}")


def _post_message_page(message: dict) -> HTMLResponse:
    """Tiny page that hands `message` to the opener and closes itself.

    The message may carry a Drive refresh token, so it is posted to the
    client's origin only — never to ``"*"``. Without a configured origin
    the flow cannot complete safely, and says so."""
    origin = _client_origin()
    if not origin:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Google Drive sign-in cannot complete: PUBLIC_BASE_URL is not "
                "set on the app server, so the client origin allowed to "
                "receive the Drive token is unknown. Set PUBLIC_BASE_URL to "
                "the public URL of this deployment and retry."
            ),
        )
    target = json.dumps(origin)
    payload = json.dumps(message)
    body = f"""<!doctype html><html><head><meta charset="utf-8">
<title>Google Drive</title></head><body>
<p>You can close this window.</p>
<script>
(function() {{
  var msg = {payload};
  try {{ if (window.opener) window.opener.postMessage(msg, {target}); }}
  catch (e) {{}}
  window.close();
}})();
</script></body></html>"""
    return HTMLResponse(content=body)


@router.get("/callback")
def gdrive_callback(request: Request):
    """Exchange the authorization code for tokens and relay the refresh
    token to the opener via postMessage."""
    err = request.query_params.get("error")
    if err:
        return _post_message_page(
            {"type": "gdrive-oauth", "ok": False, "error": html.escape(err)}
        )

    code = request.query_params.get("code")
    state = request.query_params.get("state")
    if not code or not state:
        return _post_message_page(
            {"type": "gdrive-oauth", "ok": False, "error": "missing code/state"}
        )

    try:
        claims = jwt.decode(
            state, _auth_secret(), algorithms=["HS256"],
            options={"require": ["exp", "sub"]},
        )
    except jwt.InvalidTokenError:
        claims = None
    # Any other HS256 token signed with AUTH_SECRET (a session JWT, a WS
    # control token) must not pass as a Drive-flow state.
    if not claims or claims.get("purpose") != "gdrive_oauth":
        return _post_message_page(
            {"type": "gdrive-oauth", "ok": False, "error": "invalid state"}
        )

    client_id, client_secret, redirect_uri = _oauth_env()
    try:
        resp = requests.post(
            _GOOGLE_TOKEN_URI,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=30,
        )
        resp.raise_for_status()
        tokens = resp.json()
    except Exception as e:
        logger.error(f"gdrive oauth token exchange failed: {type(e).__name__}")
        return _post_message_page(
            {"type": "gdrive-oauth", "ok": False, "error": "token exchange failed"}
        )

    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        # No refresh token usually means the user previously granted
        # access and Google withheld a new one. prompt=consent should
        # prevent this, but surface a clear message if it happens.
        from shared.app_registry import get_active_app  # ADR-074 branding

        return _post_message_page({
            "type": "gdrive-oauth",
            "ok": False,
            "error": (
                "Google did not return a refresh token. Remove "
                f"{get_active_app().display_name} from your Google account's "
                "third-party access and retry."
            ),
        })

    email = None
    id_token = tokens.get("id_token")
    if id_token:
        try:
            claims = jwt.decode(id_token, options={"verify_signature": False})
            email = claims.get("email")
        except Exception:
            email = None

    return _post_message_page({
        "type": "gdrive-oauth",
        "ok": True,
        "refresh_token": refresh_token,
        "email": email,
    })
