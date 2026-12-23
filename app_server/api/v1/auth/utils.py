import os
import jwt
from fastapi import HTTPException, status, Request
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from shared.auth.api_key import (
    looks_like_api_key,
    parse_bearer,
    verify_api_key,
)
from shared.database import User
from shared.utils.logging import get_logger

# Get logger instance
logger = get_logger()

# Check if AUTH_SECRET is set
if not os.getenv("AUTH_SECRET"):
    import warnings
    warnings.warn(
        "AUTH_SECRET environment variable is not set. "
        "This is required for JWT authentication. "
        "The same secret must be used in both backend and frontend."
    )

def verify_next_auth_jwt(request: Request) -> Dict[str, Any]:
    """
    Verify the Auth.js JWT from the request cookies or authorization header.
    
    Auth.js stores the session in cookies with various names depending on the environment:
    - 'authjs.session-token' (in regular browsers)
    - '__Secure-authjs.session-token' (in secure contexts)
    """
    # Try to get the token from various possible cookie names
    token = request.cookies.get("authjs.session-token")
    if not token:
        token = request.cookies.get("__Secure-authjs.session-token")
    
    # If not in cookies, try the authorization header (for API requests)
    if not token and "authorization" in request.headers:
        auth = request.headers["authorization"]
        if auth.startswith("Bearer "):
            token = auth.removeprefix("Bearer ")

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated"
        )
    
    try:
        auth_secret = os.getenv("AUTH_SECRET")
        
        if not auth_secret:
            logger.error("AUTH_SECRET environment variable is not set!")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Server authentication configuration error"
            )
        
        # Standard PyJWT decode for HS256 tokens
        payload = jwt.decode(
            token,
            key=auth_secret,
            algorithms=["HS256"],
        )
        
        logger.debug(f"JWT verified successfully for user: {payload.get('sub')}")
        return payload
    except jwt.ExpiredSignatureError:
        logger.error("JWT token has expired")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session has expired"
        )
    except jwt.InvalidTokenError as e:
        logger.error(f'Invalid JWT token: {e}')
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token"
        )
    except Exception as e:
        logger.error(f'JWT verification error: {e}')
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication verification failed"
        )


# ---------------------------------------------------------------------------
# Combined auth resolver — NextAuth JWT or personal API key (ADR-054).
# ---------------------------------------------------------------------------


def _bearer_from_request(request: Request) -> Optional[str]:
    """Extract the Bearer token from the Authorization header, if any."""
    auth = request.headers.get("authorization") or request.headers.get("Authorization")
    return parse_bearer(auth)


def resolve_authenticated_user(
    request: Request,
    session: Session,
) -> Tuple[User, str]:
    """Resolve the requester to a User and return (user, auth_method).

    Auth precedence (per ADR-054):
      1. ``Authorization: Bearer lk_…``  → personal API key
      2. ``authjs.session-token`` cookie or non-``lk_`` Bearer JWT
         → NextAuth session

    Raises HTTP 401 on any failure. The caller — ``get_current_user``
    in app_server/main.py and api/v1/auth/router.py — wraps this and
    converts 401 into ``return None`` for endpoints that allow
    optional auth.

    The returned ``auth_method`` is one of ``"api_key"`` or
    ``"nextauth_jwt"`` so callers can differentiate logging / audit.
    """
    bearer = _bearer_from_request(request)

    # API-key path: short-circuit before touching the JWT decoder.
    if bearer and looks_like_api_key(bearer):
        resolution = verify_api_key(bearer, session)
        if resolution is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid, revoked, or expired API key",
            )
        return resolution.user, "api_key"

    # NextAuth-JWT path: cookie or non-``lk_`` Bearer (handled inside
    # verify_next_auth_jwt). The caller is responsible for resolving
    # the payload's ``sub`` to a User row — same code path the legacy
    # ``get_current_user`` already uses (kept centralised so the
    # auto-create-from-JWT behaviour stays unchanged).
    payload = verify_next_auth_jwt(request)
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload: missing user ID",
        )
    user = session.query(User).filter(User.id == int(user_id)).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found for valid token",
        )
    return user, "nextauth_jwt"


# ---------------------------------------------------------------------------
# Internal-caller gate for the user-directory routes (NextAuth adapter).
# ---------------------------------------------------------------------------

from fastapi import Depends  # noqa: E402

from shared.auth.internal_token import (  # noqa: E402
    HEADER_NAME as INTERNAL_HEADER_NAME,
    verify_internal_token,
)
from shared.auth.roles import is_admin  # noqa: E402
from shared.database import get_database  # noqa: E402


def require_internal_caller(
    request: Request,
    session: Session = Depends(get_database),
) -> None:
    """Route dependency for routes that exist for THIS deployment's own
    Next.js server (the NextAuth adapter's user lookups, the OAuth callback,
    the verification-token request), not for browsers or API clients.

    Accepts either a valid ``X-Latentlab-Internal`` header — the HMAC the
    adapter derives from the shared ``AUTH_SECRET``
    (``shared.auth.internal_token``) — or an authenticated admin, so an
    operator can still exercise the routes by hand. Anything else is 401
    (no credentials / bad token) or 403 (signed in, not an admin).
    """
    presented = request.headers.get(INTERNAL_HEADER_NAME)
    if presented is not None:
        if verify_internal_token(presented):
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid internal service token",
        )
    try:
        user, _method = resolve_authenticated_user(request, session)
    except HTTPException:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Internal service token or admin session required",
        )
    if not is_admin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required for this endpoint.",
        )
