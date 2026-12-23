from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status, Response, Request
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from pydantic import BaseModel, EmailStr, Field
from typing import Optional
from urllib.parse import quote
from threading import Lock
import os
import jwt
import time
import datetime

from shared.database import get_database
from shared.auth.schemas.user import UserCreate, UserResponse, UserUpdate
from shared.auth.schemas.auth import LoginCredentials
from shared.auth.services.auth_service import AuthService
from shared.auth.services.password_service import PasswordService
from shared.auth.repositories import (
    UserRepository,
    AccountRepository,
    SessionRepository,
    VerificationTokenRepository
)
from shared.email_tasks.sender import email_configured, send_password_reset_email
from shared.auth.registration import registration_enabled
from shared.utils.logging import get_logger
from .utils import require_internal_caller, verify_next_auth_jwt

# app_server/ is on sys.path when the server runs (main.py imports its
# siblings as top-level modules); the stub-based unit tests load this file
# as ``app_server.api.v1.auth.router`` instead, where the package form
# resolves.
try:
    from rate_limit import rate_limited
except ModuleNotFoundError:  # pragma: no cover - test loaders only
    from app_server.rate_limit import rate_limited

logger = get_logger()

router = APIRouter(prefix="/auth", tags=["auth"])

def get_auth_service(session: Session = Depends(get_database)):
    user_repo = UserRepository(session)
    account_repo = AccountRepository(session)
    session_repo = SessionRepository(session)
    verification_token_repo = VerificationTokenRepository(session)
    password_service = PasswordService()
    
    return AuthService(
        user_repository=user_repo,
        account_repository=account_repo,
        session_repository=session_repo,
        verification_token_repository=verification_token_repo,
        password_service=password_service
    )

@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    # Account creation is the one anonymous write that costs a bcrypt hash
    # and a row per call; 5 an hour per address is plenty for a person.
    dependencies=[Depends(rate_limited("auth-register", 5, 60 * 60))],
)
def register_user(
    user_create: UserCreate,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Register a new user with email and password
    """
    if not registration_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Self-service registration is disabled on this deployment.",
        )

    # Check if a user with this email already exists
    existing_email = auth_service.user_repository.get_user_by_email(user_create.email)
    if existing_email:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists"
        )
    
    # Check if username is provided and if it already exists
    if user_create.username:
        existing_username = auth_service.user_repository.get_user_by_username(user_create.username)
        if existing_username:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Username already taken"
            )
    
    try:
        user = auth_service.register_user(
            email=user_create.email,
            password=user_create.password,
            username=user_create.username,
            full_name=user_create.full_name
        )
        return user
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(e)
        )

@router.post(
    "/login",
    response_model=UserResponse,
    # Credential guessing: 10 attempts a minute per address.
    dependencies=[Depends(rate_limited("auth-login", 10, 60))],
)
def login(
    credentials: LoginCredentials,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Login a user with email and password
    
    This endpoint authenticates the user and returns their data.
    NextAuth.js will create a JWT on the client side.
    """
    # Authenticate the user
    user, _ = auth_service.login_with_credentials(
        email=credentials.email,
        password=credentials.password
    )
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )
    
    # No need to create session - NextAuth handles JWT session
    return user

@router.post("/logout", status_code=status.HTTP_200_OK)
def logout():
    """
    Logout endpoint for NextAuth integration
    
    With JWT-based auth, the logout is handled entirely on the client side
    by NextAuth removing the token. This endpoint exists for API completeness.
    """
    return {"message": "Logged out successfully"}

# Email verification request schema
class EmailVerificationRequest(BaseModel):
    email: EmailStr

# Token verification request schema
class TokenVerificationRequest(BaseModel):
    email: EmailStr
    token: str

@router.post(
    "/verification/request",
    status_code=status.HTTP_200_OK,
    # Returns the token itself: only the NextAuth adapter (which sends it by
    # email) may call it, never a browser or an API client.
    dependencies=[Depends(require_internal_caller)],
)
def request_verification(
    req: EmailVerificationRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Request an email verification token
    """
    token = auth_service.create_verification_token(req.email)
    
    # In a real-world scenario, you would send this token via email
    # For testing purposes, we return it directly
    # TODO: Implement email sending functionality
    
    return {
        "message": "Verification token sent successfully",
        "token": token  # Remove this in production
    }

@router.post("/verification/verify", status_code=status.HTTP_200_OK)
def verify_email_token(
    req: TokenVerificationRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Verify an email with a token
    """
    result = auth_service.verify_email(req.email, req.token)
    
    if not result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token"
        )
    
    return {"message": "Email verified successfully"}

class PasswordResetRequest(BaseModel):
    email: EmailStr

class PasswordResetComplete(BaseModel):
    email: EmailStr
    token: str
    new_password: str = Field(..., min_length=8)

# Same wording for every outcome (sent, unknown email, throttled) so the
# endpoint can't be used to probe which addresses are registered.
RESET_REQUEST_GENERIC_MESSAGE = (
    "If your email is registered, you will receive a password reset link shortly."
)

# Process-local throttle: at most N reset emails per address per window.
# Multi-replica deployments get N per replica — still a sane ceiling for
# this low-volume endpoint, without dragging in shared state.
_RESET_RATE_LIMIT_MAX = 3
_RESET_RATE_LIMIT_WINDOW_SECONDS = 15 * 60
_reset_request_log: dict = {}
_reset_request_lock = Lock()

def _reset_request_allowed(email: str) -> bool:
    now = time.time()
    cutoff = now - _RESET_RATE_LIMIT_WINDOW_SECONDS
    key = email.strip().lower()
    with _reset_request_lock:
        stamps = [t for t in _reset_request_log.get(key, ()) if t > cutoff]
        if len(stamps) >= _RESET_RATE_LIMIT_MAX:
            _reset_request_log[key] = stamps
            return False
        stamps.append(now)
        _reset_request_log[key] = stamps
        if len(_reset_request_log) > 10_000:
            stale = [k for k, v in _reset_request_log.items() if all(t <= cutoff for t in v)]
            for k in stale:
                del _reset_request_log[k]
    return True

def _client_base_url() -> str:
    """Public URL of the Next.js client, for links inside emails.

    ``PUBLIC_BASE_URL`` is the operator-facing knob for proxied deploys
    (same variable the device-code flow uses); ``NEXTAUTH_URL`` is the
    natural fallback since it already has to be the client's public URL.
    """
    for var in ("PUBLIC_BASE_URL", "NEXTAUTH_URL"):
        value = os.environ.get(var, "").strip().rstrip("/")
        if value:
            return value
    return "http://localhost:3000"

def _deliver_password_reset_email(to_email: str, reset_url: str) -> None:
    """Background task: send the reset email, or log the link when no
    email provider is configured (local dev / Electron single-user
    deployments complete the flow from the server logs)."""
    if send_password_reset_email(to_email, reset_url):
        logger.info(f"Password reset email sent to {to_email}")
    elif not email_configured():
        logger.warning(
            "No email provider configured (set SENDGRID_API_KEY or SMTP_HOST "
            f"to enable email). Password reset link for {to_email}: {reset_url}"
        )
    else:
        logger.error(f"Failed to send password reset email to {to_email}")

@router.post(
    "/password/reset-request",
    status_code=status.HTTP_200_OK,
    # Per-address ceiling on top of the per-email throttle below, so one
    # client cannot walk an address list.
    dependencies=[Depends(rate_limited("auth-password-reset-request", 10, 60 * 60))],
)
def request_password_reset(
    req: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Request a password reset link by email.

    Always answers with the same generic message — it never discloses
    whether the address is registered, and the token itself only
    travels inside the email.
    """
    if not _reset_request_allowed(req.email):
        logger.info(f"Password reset request throttled for {req.email}")
        return {"message": RESET_REQUEST_GENERIC_MESSAGE}

    user = auth_service.user_repository.get_user_by_email(req.email)
    if user:
        token = auth_service.create_password_reset_token(req.email)
        reset_url = (
            f"{_client_base_url()}/reset-password"
            f"?token={quote(token)}&email={quote(req.email)}"
        )
        # Email delivery is deferred to after the response so send
        # latency (and provider reachability) can't be timed. Token
        # creation still runs inline, so this narrows — not fully
        # closes — the timing side-channel; the generic response body
        # is the primary enumeration defense.
        background_tasks.add_task(_deliver_password_reset_email, req.email, reset_url)

    return {"message": RESET_REQUEST_GENERIC_MESSAGE}

@router.post("/password/reset", status_code=status.HTTP_200_OK)
def reset_password(
    req: PasswordResetComplete,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Set a new password using the token from the reset email.

    Tokens are single-use, expire after 1 hour, and redeeming one
    revokes the user's database-backed sessions.
    """
    # bcrypt hashes at most 72 bytes and raises on anything longer, so
    # reject over-long passwords here with a clear message rather than
    # letting the hash call surface as a 500. Byte length, not char
    # length — multibyte input can exceed 72 bytes well under 72 chars.
    if len(req.new_password.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at most 72 bytes long."
        )

    if not auth_service.reset_password_with_token(
        req.email, req.token, req.new_password
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset token"
        )

    logger.info(f"Password reset completed for {req.email}")
    return {"message": "Password reset successfully"}

class OAuthUserData(BaseModel):
    """OAuth user data for account creation or login"""
    email: EmailStr
    provider: str
    provider_account_id: str
    provider_profile: dict = {}
    username: Optional[str] = None
    full_name: Optional[str] = None

@router.post(
    "/oauth/callback",
    response_model=UserResponse,
    # Creates / signs in a user from unverified profile data: the NextAuth
    # adapter is its only legitimate caller.
    dependencies=[Depends(require_internal_caller)],
)
def oauth_callback(
    oauth_data: OAuthUserData,
    response: Response,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Handle OAuth authentication callback
    This endpoint is called by the frontend after receiving OAuth data from the provider
    """
    try:
        user, created = auth_service.create_oauth_user(
            email=oauth_data.email,
            provider=oauth_data.provider,
            provider_account_id=oauth_data.provider_account_id,
            provider_profile=oauth_data.provider_profile,
            username=oauth_data.username,
            full_name=oauth_data.full_name
        )
        
        # Create a session for the user
        session = auth_service.create_session(user.id)
        
        # Set the session token as a cookie
        response.set_cookie(
            key="session_token",
            value=session.session_token,
            httponly=True,
            max_age=60 * 60 * 24 * 30,  # 30 days
            path="/",
            secure=True,
            samesite="lax"
        )
        
        return user
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )

class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str

# Auth dependency for routes mounted under /v1/auth/* — accepts
# personal API keys (ADR-054) or NextAuth JWT.
def get_current_user(
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """Get the current authenticated user from either an ``Authorization:
    Bearer lk_…`` API key or the NextAuth JWT (cookie / non-``lk_``
    Bearer). Raises 401 on failure."""
    from shared.auth.api_key import looks_like_api_key, parse_bearer, verify_api_key

    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    bearer = parse_bearer(auth_header) if auth_header else None
    if bearer and looks_like_api_key(bearer):
        resolution = verify_api_key(bearer, auth_service.user_repository.session)
        if resolution is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid, revoked, or expired API key",
            )
        return resolution.user

    # NextAuth JWT path
    payload = verify_next_auth_jwt(request)
    user_id_raw = payload.get("sub")
    if not user_id_raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload: missing user ID"
        )

    # JWT `sub` is a string per spec, but users.id is INTEGER. pg8000
    # otherwise emits `WHERE id = $1::VARCHAR` which postgres rejects
    # with "operator does not exist: integer = character varying".
    try:
        user_id = int(user_id_raw)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload: malformed user ID"
        )

    user = auth_service.user_repository.get_user_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found"
        )

    return user

@router.post("/password/change", status_code=status.HTTP_200_OK)
def change_password(
    req: PasswordChangeRequest,
    current_user: UserResponse = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Change password for authenticated user
    
    This endpoint works with NextAuth JWT authentication.
    """
    result = auth_service.change_password(
        user_id=current_user.id,
        current_password=req.current_password,
        new_password=req.new_password
    )
    
    if not result:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect"
        )
    
    return {"message": "Password changed successfully"}

@router.get("/me", response_model=UserResponse)
def get_user_profile(
    current_user = Depends(get_current_user),
):
    """
    Get the current user's profile

    This endpoint works with NextAuth JWT authentication.

    Adds `tenant_slug` for tenant-provisioned users (ADR-053). The
    UI uses it to detect iframe-SSO sessions and to render a tenant
    badge on /account.
    """
    response = UserResponse.model_validate(current_user)
    tenant = getattr(current_user, "tenant", None)
    if tenant is not None:
        response.tenant_slug = tenant.slug
    return response

@router.patch("/me", response_model=UserResponse)
def update_user_profile(
    user_update: UserUpdate,
    current_user: UserResponse = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Update the current user's profile
    
    This endpoint works with NextAuth JWT authentication.
    """
    try:
        # Convert to dict and exclude unset values
        update_data = user_update.dict(exclude_unset=True)
        
        # If username is being updated, check if it's already taken
        if "username" in update_data and update_data["username"]:
            existing = auth_service.user_repository.get_user_by_username(update_data["username"])
            if existing and existing.id != current_user.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Username already taken"
                )
        
        updated_user = auth_service.user_repository.update_user(
            current_user.id,
            **update_data
        )
        return updated_user
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )

@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    current_user: UserResponse = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Delete the current user's account.
    This is a permanent operation and cannot be undone.
    
    This endpoint works with NextAuth JWT authentication.
    """
    try:
        # Delete user's sessions
        auth_service.session_repository.delete_sessions_by_user_id(current_user.id)
        
        # Delete user's accounts (OAuth accounts)
        auth_service.account_repository.delete_accounts_by_user_id(current_user.id)
        
        # Delete the user
        auth_service.user_repository.delete_user(current_user.id)
        
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except Exception as e:
        logger.error(f"Failed to delete user {current_user.id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete user"
        )

@router.get(
    "/users/by-email/{email}",
    response_model=UserResponse,
    # User directory: the NextAuth adapter's server-side lookups only.
    dependencies=[Depends(require_internal_caller)],
)
def get_user_by_email(
    email: str,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Get a user by their email address
    This endpoint is used by the NextAuth.js adapter
    """
    user = auth_service.user_repository.get_user_by_email(email)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    return user

@router.get(
    "/users/{user_id}",
    response_model=UserResponse,
    dependencies=[Depends(require_internal_caller)],
)
def get_user_by_id(
    user_id: int,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Get a user by their ID
    This endpoint is used by the NextAuth.js adapter
    """
    user = auth_service.user_repository.get_user_by_id(user_id)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    return user

@router.get("/session/info")
def get_session_info(
    request: Request,
    current_user: UserResponse = Depends(get_current_user)
):
    """
    Get information about the current JWT session
    
    Returns information about the current user and session expiration.
    This is used by NextAuth.js adapter.
    """
    # Get expiration from NextAuth token
    try:
        payload = verify_next_auth_jwt(request)
        expires_at = datetime.datetime.fromtimestamp(payload.get("exp", 0))
        
        return {
            "user_id": current_user.id,
            "expires_at": expires_at.isoformat()
        }
    except Exception as e:
        logger.debug(f"session/info: invalid JWT session: {e}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid JWT session"
        )

@router.post(
    "/token",
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limited("auth-login", 10, 60))],
)
def get_auth_token(
    credentials: LoginCredentials,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Get a JWT token for API clients
    
    This endpoint is used by API clients that need a token
    rather than cookie-based authentication.
    """
    # Authenticate the user
    user, _ = auth_service.login_with_credentials(
        email=credentials.email,
        password=credentials.password
    )
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials"
        )
    
    # Create a JWT token with the same structure as NextAuth
    token = auth_service.create_jwt_token(user.id)
    
    # Get the expiration time (30 days from now)
    expiration = datetime.datetime.utcnow() + datetime.timedelta(days=30)
    
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires": expiration.isoformat(),
        "user": {
            "id": user.id,
            "email": user.email,
            "name": user.full_name or user.username,
        }
    } 