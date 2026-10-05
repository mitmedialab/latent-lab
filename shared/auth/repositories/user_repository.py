from typing import Optional
from datetime import datetime
from sqlalchemy import select, and_
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from shared.auth.roles import (
    ROLE_ADMIN,
    ROLE_USER,
    matches_bootstrap_admin_email,
)
from shared.database.models.auth import User, Account

class UserRepository:
    """Repository for user operations"""

    def __init__(self, session: Session):
        self.session = session

    def create_user(self, email: str, hashed_password: Optional[str] = None,
                    username: Optional[str] = None, full_name: Optional[str] = None,
                    image: Optional[str] = None) -> User:
        """Create a new user.

        Auto-promote to admin if ``BOOTSTRAP_ADMIN_EMAIL`` matches.
        ADR-056 Phase B — never auto-promote tenant users (this code
        path is for self-served signups; tenant users are created via
        a separate path that sets ``tenant_id``)."""
        try:
            role = ROLE_ADMIN if matches_bootstrap_admin_email(email) else ROLE_USER
            user = User(
                email=email,
                hashed_password=hashed_password,
                username=username,
                full_name=full_name,
                image=image,
                role=role,
            )
            self.session.add(user)
            self.session.commit()
            return user
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e

    def promote_if_bootstrap_admin(self, user: User) -> User:
        """Idempotent retro-promotion: if ``BOOTSTRAP_ADMIN_EMAIL``
        matches this user's email and the user isn't already an
        admin, flip them to admin.

        Called from sign-in paths so an operator can add
        ``BOOTSTRAP_ADMIN_EMAIL`` to .env after a user has already
        registered and have it take effect on next login — without
        needing the Makefile.

        No-op for tenant users (admin role is for deployment
        operators, not SaaS end-users)."""
        if user.tenant_id is not None:
            return user
        if user.role == ROLE_ADMIN:
            return user
        if not matches_bootstrap_admin_email(user.email):
            return user
        user.role = ROLE_ADMIN
        try:
            self.session.commit()
        except SQLAlchemyError:
            self.session.rollback()
            raise
        return user
    
    def get_user_by_id(self, user_id: int) -> Optional[User]:
        """Get a user by ID"""
        stmt = select(User).where(User.id == user_id)
        result = self.session.execute(stmt)
        return result.scalars().first()
    
    def get_user_by_email(self, email: str) -> Optional[User]:
        """Get a user by email address"""
        stmt = select(User).where(User.email == email)
        result = self.session.execute(stmt)
        return result.scalars().first()
    
    def get_user_by_username(self, username: str) -> Optional[User]:
        """Get a user by username"""
        stmt = select(User).where(User.username == username)
        result = self.session.execute(stmt)
        return result.scalars().first()
    
    def get_user_by_account(self, provider: str, provider_account_id: str) -> Optional[User]:
        """Get a user by their OAuth account details"""
        stmt = select(User).join(Account).where(
            and_(
                Account.provider == provider,
                Account.provider_account_id == provider_account_id
            )
        )
        result = self.session.execute(stmt)
        return result.scalars().first()
    
    def update_user(self, user_id: int, **kwargs) -> Optional[User]:
        """Update a user's details"""
        try:
            user = self.get_user_by_id(user_id)
            if not user:
                return None
                
            for key, value in kwargs.items():
                if hasattr(user, key):
                    setattr(user, key, value)
                    
            self.session.commit()
            return user
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def delete_user(self, user_id: int) -> bool:
        """Delete a user"""
        try:
            user = self.get_user_by_id(user_id)
            if not user:
                return False
                
            self.session.delete(user)
            self.session.commit()
            return True
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def set_email_verified(self, user_id: int, verified_at: datetime) -> Optional[User]:
        """Set a user's email as verified"""
        try:
            result = self.update_user(user_id, email_verified=True, email_verified_at=verified_at)
            return result
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e 