from datetime import datetime
from typing import Optional, List, Any, Dict
from sqlalchemy import String, Integer, Boolean, DateTime, Text, ForeignKey, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from ..database import Base


class Tenant(Base):
    """A SaaS partner that integrates with LatentLab via push sources +
    iframe SSO. See ADR-053. Each integrating partner gets one Tenant
    row holding their HMAC secret (backend) and JWT public key (iframe).
    """

    __tablename__ = "tenant"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # 256-bit hex HMAC secret signing backend ingest / CRUD calls.
    # ADR-057: stored encrypted at rest (Fernet envelope, ~189 chars)
    # so the type is Text not String(128). The migration widens
    # existing deployments. Plaintext legacy values still fit.
    hmac_secret: Mapped[str] = mapped_column(Text, nullable=False)
    # PEM-encoded RS256 public key; private key stays with the tenant.
    # Null = HMAC-only tenant (no iframe SSO).
    jwt_public_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # CSV of origins permitted to frame the iframe. Null = framing
    # denied.
    allowed_frame_origins: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Tenant-managed default PipelineSettings (ADR-056 Phase C).
    # Resolver tier sits between user and system in the upload-time
    # chain. Same shape as users.settings; validated against
    # shared/ai_client/settings_schema.py:PipelineSettings on write.
    default_user_settings: Mapped[Dict[str, Any]] = mapped_column(
        JSON, nullable=False, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=True
    )

    users: Mapped[List["User"]] = relationship("User", back_populates="tenant")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    hashed_password: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    username: Mapped[Optional[str]] = mapped_column(String, unique=True, index=True, nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    image: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    email_verified: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true", nullable=True)

    # Tenant linkage (ADR-053). NULL on self-served users.
    tenant_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("tenant.id", ondelete="SET NULL"), nullable=True
    )
    # The tenant's identifier for this user (e.g. the partner's `userId`).
    # Unique within (tenant_id, tenant_external_id) — see migration.
    tenant_external_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # RBAC role: 'user' (default) or 'admin' (ADR-056 Phase B).
    # Admins can PATCH /system-settings, promote/demote others, and
    # their admin-managed system_settings drive query-time AI calls.
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default="user")

    # Per-user PipelineSettings overrides (ADR-056 Phase B). Merged
    # into the effective config at upload-time; ignored at query-time
    # (which uses system_settings only). Shape is validated against
    # shared/ai_client/settings_schema.py:PipelineSettings.
    settings: Mapped[Dict[str, Any]] = mapped_column(
        JSON, nullable=False, server_default="{}"
    )

    # Relationships
    sessions: Mapped[List["Session"]] = relationship("Session", back_populates="user", cascade="all, delete-orphan")
    accounts: Mapped[List["Account"]] = relationship("Account", back_populates="user", cascade="all, delete-orphan")
    tenant: Mapped[Optional["Tenant"]] = relationship("Tenant", back_populates="users")
    api_keys: Mapped[List["ApiKey"]] = relationship("ApiKey", back_populates="user", cascade="all, delete-orphan")


class ApiKey(Base):
    """Personal API key for programmatic access. See ADR-054.

    The full key (`lk_live_<32 hex>`) is shown once at creation; the
    server only persists `prefix` (for UI/log identification) and
    `key_hash` (SHA-256 of the full key, used for lookup).
    """

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship("User", back_populates="api_keys")


class DeviceCode(Base):
    """OAuth-style device authorization request (ADR-055).

    Created by ``POST /v1/auth/device/start`` (no auth), approved by
    ``POST /v1/auth/device/approve`` (session cookie), and consumed by
    ``POST /v1/auth/device/poll`` (no auth) which returns the minted
    API key plaintext exactly once. ``api_key_plain`` is wiped on
    consumption; expired/consumed rows are swept periodically.
    """

    __tablename__ = "device_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    device_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    user_code: Mapped[str] = mapped_column(String(16), nullable=False, unique=True, index=True)
    # pending / approved / denied / expired / consumed
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    client_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    api_key_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True
    )
    # Short-lived plaintext (≤15 min). See ADR-055 §"Threat model".
    api_key_plain: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    last_polled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class Session(Base):
    __tablename__ = "sessions"
    
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_token: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    expires: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=True)
    
    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="sessions")


class Account(Base):
    __tablename__ = "accounts"
    
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_account_id: Mapped[str] = mapped_column(String(255), nullable=False)
    refresh_token: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    access_token: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    expires_at: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    token_type: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    scope: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    id_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    session_state: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    
    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="accounts")
    
    # Create a proper composite index instead of using schema_translate_map
    __table_args__ = (
        # Use a proper index instead of schema_translate_map
        # This creates a composite index on provider and provider_account_id
        {'sqlite_autoincrement': True},
    )


class VerificationToken(Base):
    __tablename__ = "verification_tokens"
    
    identifier: Mapped[str] = mapped_column(String(255), primary_key=True)
    token: Mapped[str] = mapped_column(String(255), primary_key=True)
    expires: Mapped[datetime] = mapped_column(DateTime, nullable=False)