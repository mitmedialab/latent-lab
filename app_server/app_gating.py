"""Per-deployment ingest-door gating (ADR-074).

A branded deployment exposes only the upload methods its (app, surface)
pair allows — see ``shared.app_registry``. This module turns that allowlist
into a FastAPI *route dependency* so it is enforced at the HTTP boundary::

    @app.post("/upload/sheet", dependencies=[Depends(require_upload_method(UPLOAD_SHEET))])

Why a route dependency rather than a check inside the handler body: some
doors call other doors' handlers as plain Python functions (the social-media
merge endpoint builds a CSV and calls ``upload_sheet()`` directly). A body
check would fire on that internal call and break Algorithmic Mirror's own
ingest on a Mirror deployment, which allows ``mirror`` but not ``sheet``.
Route dependencies only run for real HTTP requests to that route.

Closed doors answer 404 rather than 403: on this deployment the door does
not exist, and 404 reveals nothing about which other doors do.
"""

from __future__ import annotations

from typing import Callable

from fastapi import HTTPException, Request, status

from shared.app_registry import (
    UPLOAD_LIVE_FOLDER,
    UPLOAD_MAIL,
    UPLOAD_LIVE_URL,
    get_active_app,
    get_active_surface,
    is_upload_method_allowed,
)


def require_upload_method(method: str) -> Callable[[], None]:
    """Build a dependency that rejects requests when ``method`` is closed here."""

    def _dependency() -> None:
        if is_upload_method_allowed(method):
            return
        app = get_active_app()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"This deployment ({app.display_name}, {get_active_surface()}) "
                f"does not provide the '{method}' upload method."
            ),
        )

    # Distinct names keep FastAPI's dependency cache and the OpenAPI
    # schema from conflating gates for different methods.
    _dependency.__name__ = f"require_upload_method__{method.replace('-', '_')}"
    return _dependency


def live_source_upload_method(source_type: str) -> str:
    """Which door a live-source ``source_type`` goes through.

    ``/create-live-url-dataset`` serves every registered live-source adapter.
    The ``folder`` adapter (ADR-071) watches a *local* directory, so it is
    the local-folder door (``live-folder``) — the one filescape opens in
    Electron — while git, gdrive and friends are remote live URLs.
    """
    kind = (source_type or "").strip().lower()
    if kind == "apple_mail":
        # ADR-082: the Mac user's own mail store — its own door, open only
        # in the filescape desktop app.
        return UPLOAD_MAIL
    return UPLOAD_LIVE_FOLDER if kind == "folder" else UPLOAD_LIVE_URL


async def require_live_source_method(request: Request) -> None:
    """Route dependency for ``/create-live-url-dataset``: gate per source_type.

    Reads ``source_type`` from the JSON body (FastAPI caches the body, so
    the handler's own parse is unaffected). A missing or unparsable body
    defaults to ``git``, matching the request model's default.
    """
    try:
        payload = await request.json()
    except Exception:
        payload = None
    source_type = (payload or {}).get("source_type") if isinstance(payload, dict) else None
    require_upload_method(live_source_upload_method(str(source_type or "git")))()
