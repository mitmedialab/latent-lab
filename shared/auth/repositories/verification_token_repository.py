from typing import Optional
from datetime import datetime
from sqlalchemy import select, delete
from sqlalchemy.orm import Session as SQLAlchemySession
from sqlalchemy.exc import SQLAlchemyError

from shared.database.models.auth import VerificationToken

class VerificationTokenRepository:
    """Repository for verification token operations"""
    
    def __init__(self, session: SQLAlchemySession):
        self.session = session
    
    def create_verification_token(self, identifier: str, token: str, 
                               expires: datetime) -> VerificationToken:
        """Create a new verification token"""
        try:
            verification_token = VerificationToken(
                identifier=identifier,
                token=token,
                expires=expires
            )
            self.session.add(verification_token)
            self.session.commit()
            return verification_token
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def get_verification_token(self, identifier: str, token: str) -> Optional[VerificationToken]:
        """Get a verification token"""
        stmt = select(VerificationToken).where(
            VerificationToken.identifier == identifier,
            VerificationToken.token == token
        )
        result = self.session.execute(stmt)
        return result.scalars().first()
    
    def delete_verification_token(self, identifier: str, token: str) -> bool:
        """Delete a verification token"""
        try:
            stmt = select(VerificationToken).where(
                VerificationToken.identifier == identifier,
                VerificationToken.token == token
            )
            result = self.session.execute(stmt)
            token_obj = result.scalars().first()
            
            if not token_obj:
                return False
                
            self.session.delete(token_obj)
            self.session.commit()
            return True
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def delete_tokens_for_identifier(self, identifier: str) -> int:
        """Delete every token stored under an identifier.

        Used to enforce a single active password-reset token per email
        and to burn all outstanding tokens once one is redeemed.
        """
        try:
            stmt = delete(VerificationToken).where(
                VerificationToken.identifier == identifier
            )
            result = self.session.execute(stmt)
            self.session.commit()
            return result.rowcount
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e

    def delete_expired_tokens(self) -> int:
        """Delete expired verification tokens"""
        try:
            stmt = delete(VerificationToken).where(
                VerificationToken.expires < datetime.utcnow()
            )
            result = self.session.execute(stmt)
            self.session.commit()
            return result.rowcount
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e 