from typing import Optional, Tuple, Dict, Any
from datetime import datetime, timedelta
import hashlib
import secrets
import jwt
import os

# Namespace for password-reset entries in the verification_tokens
# table, so they can never collide with (or satisfy) email-verification
# lookups, which use the bare email as identifier.
PASSWORD_RESET_IDENTIFIER_PREFIX = "password-reset:"
PASSWORD_RESET_TOKEN_TTL_MINUTES = 60

from shared.auth.repositories.user_repository import UserRepository
from shared.auth.repositories.session_repository import SessionRepository
from shared.auth.repositories.account_repository import AccountRepository
from shared.auth.repositories.verification_token_repository import VerificationTokenRepository
from shared.auth.services.password_service import PasswordService
from shared.database.models.auth import User, Session


class AuthService:
    """Service for authentication operations"""
    
    def __init__(
        self,
        user_repository: UserRepository,
        session_repository: SessionRepository,
        account_repository: AccountRepository,
        verification_token_repository: VerificationTokenRepository,
        password_service: PasswordService
    ):
        self.user_repository = user_repository
        self.session_repository = session_repository
        self.account_repository = account_repository
        self.verification_token_repository = verification_token_repository
        self.password_service = password_service
    
    def register_user(self, email: str, password: str, 
                     username: Optional[str] = None, 
                     full_name: Optional[str] = None) -> User:
        """Register a new user with credentials"""
        hashed_password = self.password_service.hash_password(password)
        return self.user_repository.create_user(
            email=email,
            hashed_password=hashed_password,
            username=username,
            full_name=full_name
        )
    
    def login_with_credentials(self, email: str, password: str) -> Tuple[Optional[User], Optional[Session]]:
        """Login a user with email and password"""
        user = self.user_repository.get_user_by_email(email)

        if not user or not user.hashed_password:
            return None, None

        if not self.password_service.verify_password(password, user.hashed_password):
            return None, None

        # ADR-056 Phase B: retro-promote if BOOTSTRAP_ADMIN_EMAIL matches
        # and this user wasn't admin yet. Idempotent no-op otherwise.
        user = self.user_repository.promote_if_bootstrap_admin(user)

        # Create session
        session = self.create_session(user.id)
        return user, session
    
    def create_session(self, user_id: int, expires_in_days: int = 30) -> Session:
        """Create a new session for a user"""
        # Generate a secure random token
        session_token = secrets.token_urlsafe(32)
        
        # Calculate expiration time
        expires = datetime.utcnow() + timedelta(days=expires_in_days)
        
        # Create the session
        return self.session_repository.create_session(user_id, session_token, expires)
    
    def validate_session(self, session_token: str) -> Optional[User]:
        """Validate a session token and return the associated user"""
        session = self.session_repository.get_session_by_token(session_token)
        if not session or session.expires < datetime.utcnow():
            return None
            
        return self.user_repository.get_user_by_id(session.user_id)
    
    def create_verification_token(self, email: str) -> str:
        """Create a verification token for email verification"""
        # Generate a 6-digit verification code
        token = ''.join([str(secrets.randbelow(10)) for _ in range(6)])
        
        # Set expiration to 24 hours from now
        expires = datetime.utcnow() + timedelta(hours=24)
        
        # Store the token
        self.verification_token_repository.create_verification_token(email, token, expires)
        
        return token
    
    def verify_email(self, email: str, token: str) -> bool:
        """Verify a user's email with the provided token"""
        # Check if the token exists and is valid
        token_obj = self.verification_token_repository.get_verification_token(email, token)
        if not token_obj or token_obj.expires < datetime.utcnow():
            return False
            
        # Find the user and mark their email as verified
        user = self.user_repository.get_user_by_email(email)
        if not user:
            return False
            
        # Update the user and delete the used token
        self.user_repository.set_email_verified(user.id, datetime.utcnow())
        self.verification_token_repository.delete_verification_token(email, token)
        
        return True
    
    @staticmethod
    def _password_reset_identifier(email: str) -> str:
        # Exact email, not casefolded: the same string round-trips
        # through the emailed link, and exact matching prevents a token
        # minted for one case-variant address from being redeemed
        # against another user's account.
        return f"{PASSWORD_RESET_IDENTIFIER_PREFIX}{email.strip()}"

    @staticmethod
    def _hash_reset_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create_password_reset_token(self, email: str) -> str:
        """Create a password-reset token for an email and return it.

        The raw token only ever leaves the server inside the reset
        email; the database stores its SHA-256 hash, so a leaked DB
        row (or backup) cannot be redeemed. Creating a new token
        invalidates any previous one — a single active token per email.
        """
        identifier = self._password_reset_identifier(email)
        self.verification_token_repository.delete_tokens_for_identifier(identifier)

        token = secrets.token_urlsafe(32)
        expires = datetime.utcnow() + timedelta(
            minutes=PASSWORD_RESET_TOKEN_TTL_MINUTES
        )
        self.verification_token_repository.create_verification_token(
            identifier, self._hash_reset_token(token), expires
        )
        return token

    def verify_password_reset_token(self, email: str, token: str) -> bool:
        """Check that a reset token matches this email and is unexpired."""
        token_obj = self.verification_token_repository.get_verification_token(
            self._password_reset_identifier(email),
            self._hash_reset_token(token),
        )
        return bool(token_obj) and token_obj.expires >= datetime.utcnow()

    def reset_password_with_token(
        self, email: str, token: str, new_password: str
    ) -> bool:
        """Redeem a reset token: set the new password, burn the token,
        and revoke the user's DB-backed sessions. Returns False on any
        invalid/expired token or unknown user, without distinguishing."""
        if not self.verify_password_reset_token(email, token):
            return False

        user = self.user_repository.get_user_by_email(email)
        if not user:
            return False

        hashed_password = self.password_service.hash_password(new_password)
        self.user_repository.update_user(user.id, hashed_password=hashed_password)

        # Single-use: burn every outstanding reset token for this email.
        self.verification_token_repository.delete_tokens_for_identifier(
            self._password_reset_identifier(email)
        )
        # Revoke DB-backed sessions. NextAuth JWT sessions can't be
        # revoked server-side; they age out on their own.
        self.session_repository.delete_sessions_by_user_id(user.id)
        return True

    def create_oauth_user(self, email: str, provider: str, provider_account_id: str,
                        provider_profile: Optional[Dict[str, Any]] = None, 
                        username: Optional[str] = None,
                        full_name: Optional[str] = None) -> Tuple[User, bool]:
        """Register or login a user with OAuth credentials"""
        # Check if account exists
        account = self.account_repository.get_account(provider, provider_account_id)
        
        if account:
            # User exists, return the user
            user = self.user_repository.get_user_by_id(account.user_id)
            # ADR-056 Phase B: retro-promote on OAuth re-login too.
            user = self.user_repository.promote_if_bootstrap_admin(user)
            return user, False  # User not created

        # Check if user exists with the email
        user = self.user_repository.get_user_by_email(email)
        created = False
        
        if not user:
            # Create the user
            user = self.user_repository.create_user(
                email=email,
                username=username,
                full_name=full_name,
                email_verified=True,
                email_verified_at=datetime.utcnow()
            )
            created = True
            
        # Create the account link
        self.account_repository.create_account(
            user_id=user.id,
            provider=provider,
            provider_account_id=provider_account_id,
            provider_profile=provider_profile
        )
        
        return user, created
    
    def logout(self, session_token: str) -> bool:
        """Logout a user by invalidating their session"""
        return self.session_repository.delete_session(session_token)
    
    def change_password(self, user_id: int, current_password: str, new_password: str) -> bool:
        """Change a user's password"""
        user = self.user_repository.get_user_by_id(user_id)
        if not user or not user.hashed_password:
            return False
            
        # Verify current password
        if not self.password_service.verify_password(current_password, user.hashed_password):
            return False
            
        # Hash and set new password
        hashed_password = self.password_service.hash_password(new_password)
        self.user_repository.update_user(user_id, hashed_password=hashed_password)
        
        return True
    
    def create_jwt_token(self, user_id: int, expires_in_days: int = 30) -> str:
        """
        Create a JWT token for a user.
        This uses the same secret as NextAuth.js.
        """
        user = self.user_repository.get_user_by_id(user_id)
        if not user:
            raise ValueError("User not found")
            
        # Calculate expiration time
        iat = datetime.utcnow()
        expires = iat + timedelta(days=expires_in_days)
        
        # Create token payload
        payload = {
            "sub": str(user.id),  # User ID as subject
            "email": user.email,
            "name": user.full_name or user.username,
            "iat": iat,
            "exp": expires,
        }
        
        # Encode the token
        token = jwt.encode(
            payload,
            os.getenv("AUTH_SECRET"),
            algorithm="HS256"
        )
        
        return token
        
    def verify_jwt_token(self, token: str) -> Optional[Dict[str, Any]]:
        """
        Verify a JWT token and return the payload.
        This is used for API authentication.
        """
        try:
            payload = jwt.decode(
                token,
                os.getenv("AUTH_SECRET"),
                algorithms=["HS256"]
            )
            return payload
        except jwt.PyJWTError:
            return None 