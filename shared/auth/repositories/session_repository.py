from typing import Optional, List
from datetime import datetime
import uuid
from sqlalchemy import select, delete
from sqlalchemy.orm import Session as SQLAlchemySession
from sqlalchemy.exc import SQLAlchemyError

from shared.database.models.auth import Session

class SessionRepository:
    """Repository for session operations"""
    
    def __init__(self, session: SQLAlchemySession):
        self.session = session
    
    def create_session(self, user_id: int, session_token: str, expires: datetime) -> Session:
        """Create a new session"""
        try:
            session = Session(
                id=str(uuid.uuid4()),  # Generate a unique UUID for the session id
                user_id=user_id,
                session_token=session_token,
                expires=expires
            )
            self.session.add(session)
            self.session.commit()
            return session
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def get_session_by_token(self, session_token: str) -> Optional[Session]:
        """Get a session by token"""
        stmt = select(Session).where(Session.session_token == session_token)
        result = self.session.execute(stmt)
        return result.scalars().first()
    
    def get_sessions_by_user_id(self, user_id: int) -> List[Session]:
        """Get all sessions for a user"""
        stmt = select(Session).where(Session.user_id == user_id)
        result = self.session.execute(stmt)
        return result.scalars().all()
    
    def update_session(self, session_id: str, **kwargs) -> Optional[Session]:
        """Update a session"""
        try:
            stmt = select(Session).where(Session.id == session_id)
            result = self.session.execute(stmt)
            session = result.scalars().first()
            
            if not session:
                return None
                
            for key, value in kwargs.items():
                if hasattr(session, key):
                    setattr(session, key, value)
                    
            self.session.commit()
            return session
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def delete_session(self, session_token: str) -> bool:
        """Delete a session by token"""
        try:
            stmt = select(Session).where(Session.session_token == session_token)
            result = self.session.execute(stmt)
            session = result.scalars().first()
            
            if not session:
                return False
                
            self.session.delete(session)
            self.session.commit()
            return True
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def delete_sessions_by_user_id(self, user_id: int) -> int:
        """Delete all sessions for a user"""
        try:
            stmt = delete(Session).where(Session.user_id == user_id)
            result = self.session.execute(stmt)
            self.session.commit()
            return result.rowcount
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e
    
    def delete_expired_sessions(self) -> int:
        """Delete expired sessions"""
        try:
            stmt = delete(Session).where(Session.expires < datetime.utcnow())
            result = self.session.execute(stmt)
            self.session.commit()
            return result.rowcount
        except SQLAlchemyError as e:
            self.session.rollback()
            raise e 