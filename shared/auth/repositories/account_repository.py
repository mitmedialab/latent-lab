from typing import Optional, List, Dict, Any
import uuid
from sqlalchemy import select, delete
from sqlalchemy.orm import Session as SQLAlchemySession
from sqlalchemy.exc import SQLAlchemyError

from shared.database.models.auth import Account

class AccountRepository:
    """Repository for account operations"""
    
    def __init__(self, session: SQLAlchemySession):
        self.session = session
    
    def create_account(self, user_id: int, provider: str, provider_account_id: str,
                    provider_profile: Optional[Dict[str, Any]] = None) -> Account:
        """Create a new account"""
        try:
            account = Account(
                id=str(uuid.uuid4()),  # Generate a unique UUID for the account id
                user_id=user_id,
                type="oauth",  # Default type for OAuth accounts
                provider=provider,
                provider_account_id=provider_account_id
            )
            
            # Update with optional profile data if provided
            if provider_profile:
                # Map any relevant fields from the provider profile
                # This would depend on what data your provider returns
                pass
                
            self.session.add(account)
            self.session.commit()
            return account
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def get_account(self, provider: str, provider_account_id: str) -> Optional[Account]:
        """Get an account by provider and provider account ID"""
        stmt = select(Account).where(
            Account.provider == provider,
            Account.provider_account_id == provider_account_id
        )
        result = self.session.execute(stmt)
        return result.scalars().first()
    
    def get_accounts_by_user_id(self, user_id: int) -> List[Account]:
        """Get all accounts for a user"""
        stmt = select(Account).where(Account.user_id == user_id)
        result = self.session.execute(stmt)
        return result.scalars().all()
    
    def update_account(self, provider: str, provider_account_id: str, **kwargs) -> Optional[Account]:
        """Update an account"""
        try:
            account = self.get_account(provider, provider_account_id)
            if not account:
                return None
                
            for key, value in kwargs.items():
                if hasattr(account, key):
                    setattr(account, key, value)
                    
            self.session.commit()
            return account
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def delete_account(self, provider: str, provider_account_id: str) -> bool:
        """Delete an account"""
        try:
            account = self.get_account(provider, provider_account_id)
            if not account:
                return False
                
            self.session.delete(account)
            self.session.commit()
            return True
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def delete_accounts_by_user_id(self, user_id: int) -> int:
        """Delete all accounts for a user"""
        try:
            stmt = delete(Account).where(Account.user_id == user_id)
            result = self.session.execute(stmt)
            self.session.commit()
            return result.rowcount
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e 