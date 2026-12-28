"""Who may call the processing server's control routes.

``/sync-now/{dataset_id}`` and ``/stop-watching/{dataset_id}`` mutate the
server's state (a forced source sync; cancelling a build and dropping a
watcher before deletion). They exist for the app server, which calls them
over the internal network, so they require the service-to-service token of
``shared.auth.internal_token`` — an HMAC under the deployment's
``AUTH_SECRET``, sent in the ``X-Latentlab-Internal`` header — whenever the
processing server has that secret. Without ``AUTH_SECRET`` there is nothing
to verify against: the routes stay open and the server says so once at
start-up (``log_control_route_policy``). ``/health`` and ``/progress`` are
read-only and stay open.
"""

from __future__ import annotations

import os
from typing import Optional

from fastapi import Header, HTTPException

from shared.auth.internal_token import HEADER_NAME, verify_internal_token

__all__ = ["control_routes_locked", "log_control_route_policy", "require_internal_token"]


def control_routes_locked() -> bool:
    """True when ``AUTH_SECRET`` is set, i.e. the control routes demand the
    internal token."""
    return bool((os.environ.get("AUTH_SECRET") or "").strip())


async def require_internal_token(
    token: Optional[str] = Header(default=None, alias=HEADER_NAME),
) -> None:
    """FastAPI dependency: 401 unless the request carries a valid
    ``X-Latentlab-Internal`` token — or ``AUTH_SECRET`` is unset, in which
    case the route is open (nothing could be verified)."""
    if not control_routes_locked():
        return
    if not verify_internal_token(token):
        raise HTTPException(status_code=401, detail=f"{HEADER_NAME} header missing or invalid")


def log_control_route_policy(logger) -> None:
    """One line at start-up saying whether the control routes are locked."""
    if control_routes_locked():
        logger.info(
            f"Control routes (/sync-now, /stop-watching) require the {HEADER_NAME} "
            "token derived from AUTH_SECRET"
        )
    else:
        logger.warning(
            "AUTH_SECRET is not set on the processing server: the control routes "
            "/sync-now and /stop-watching accept any caller that can reach this "
            f"port. Set AUTH_SECRET (the same value as the app server's) so they "
            f"require the {HEADER_NAME} token."
        )
