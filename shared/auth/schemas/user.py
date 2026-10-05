from pydantic import BaseModel, EmailStr, Field, validator
from typing import Optional
from datetime import datetime


class UserBase(BaseModel):
    """Base user schema with common fields"""
    email: EmailStr
    username: Optional[str] = None
    full_name: Optional[str] = None


class UserCreate(UserBase):
    """Schema for creating a new user"""
    password: str = Field(..., min_length=8)
    
    # @validator('password')
    def password_strength(cls, v):
        """Validate password strength"""
        if len(v) < 8:
            raise ValueError('Password must be at least 8 characters long')
        if not any(char.isdigit() for char in v):
            raise ValueError('Password must contain at least one digit')
        if not any(char.isupper() for char in v):
            raise ValueError('Password must contain at least one uppercase letter')
        return v


class UserUpdate(BaseModel):
    """Schema for updating a user"""
    username: Optional[str] = None
    full_name: Optional[str] = None
    image: Optional[str] = None
    is_active: Optional[bool] = None


class UserResponse(UserBase):
    """Schema for user response"""
    id: int
    image: Optional[str] = None
    email_verified: Optional[datetime] = None
    created_at: datetime
    is_active: bool
    # RBAC role from ADR-056 Phase B. Lets the UI detect admin status
    # for showing the deployment-defaults toggle. Always present
    # post-migration; defaults to "user" for any legacy serialization
    # that pre-dates the column.
    role: str = "user"
    # Tenant linkage (ADR-053). `tenant_id` and `tenant_external_id`
    # come straight off the User row. `tenant_slug` is populated by
    # endpoints that load `user.tenant`; clients use it to detect
    # iframe-SSO sessions and render tenant-aware UI.
    tenant_id: Optional[int] = None
    tenant_external_id: Optional[str] = None
    tenant_slug: Optional[str] = None

    class Config:
        """Pydantic config"""
        from_attributes = True