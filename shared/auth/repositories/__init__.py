from sqlalchemy.ext.asyncio import AsyncSession

from .user_repository import UserRepository
from .session_repository import SessionRepository
from .account_repository import AccountRepository
from .verification_token_repository import VerificationTokenRepository


def get_user_repository(session: AsyncSession) -> UserRepository:
    """Get a UserRepository instance"""
    return UserRepository(session)


def get_session_repository(session: AsyncSession) -> SessionRepository:
    """Get a SessionRepository instance"""
    return SessionRepository(session)


def get_account_repository(session: AsyncSession) -> AccountRepository:
    """Get an AccountRepository instance"""
    return AccountRepository(session)


def get_verification_token_repository(session: AsyncSession) -> VerificationTokenRepository:
    """Get a VerificationTokenRepository instance"""
    return VerificationTokenRepository(session) 