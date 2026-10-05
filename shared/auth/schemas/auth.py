from pydantic import BaseModel, EmailStr, Field
from typing import Optional, Dict, Any
from datetime import datetime


class Token(BaseModel):
    """Schema for authentication token response"""
    access_token: str
    token_type: str
    expires: str


class TokenData(BaseModel):
    """Schema for token payload data"""
    user_id: Optional[int] = None


class LoginCredentials(BaseModel):
    """Schema for login credentials"""
    email: EmailStr
    password: str


class SessionCreate(BaseModel):
    """Schema for creating a session"""
    user_id: int
    session_token: str
    expires: datetime


class AccountCreate(BaseModel):
    """Schema for creating an OAuth account"""
    user_id: int
    provider: str
    provider_account_id: str
    type: str = "oauth"
    refresh_token: Optional[str] = None
    access_token: Optional[str] = None
    expires_at: Optional[int] = None
    token_type: Optional[str] = None
    scope: Optional[str] = None
    id_token: Optional[str] = None
    session_state: Optional[str] = None


class VerificationTokenCreate(BaseModel):
    """Schema for creating a verification token"""
    identifier: str
    token: str
    expires: datetime


class PasswordChange(BaseModel):
    """Schema for changing password"""
    current_password: str
    new_password: str = Field(..., min_length=8)
    
    
class PasswordReset(BaseModel):
    """Schema for resetting password"""
    token: str
    email: EmailStr
    new_password: str = Field(..., min_length=8) 