#!/usr/bin/env python
"""
Script to migrate from legacy Logins table to User records in NextAuth's users table.
This is a one-time migration script.
"""

import os
from pathlib import Path
from dotenv import load_dotenv
from shared.utils.logging import get_logger

# Get logger instance
logger = get_logger()

script_dir = Path(__file__).resolve().parent
project_root = script_dir.parent.parent.parent
shared_env = project_root / "shared" / ".env"

if shared_env.exists():
    logger.info(f"Loading .env from {shared_env}")
    load_dotenv(dotenv_path=shared_env, override=True)

from sqlalchemy import text, select
from sqlalchemy.orm import sessionmaker
import bcrypt

from shared.database.connector import connect
from shared.database.database import SessionLocal, Logins
from shared.database.models.auth import User

engine = connect()
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def check_users_table():
    """
    Check if the users table exists
    """
    engine = connect()
    
    with engine.connect() as connection:
        check_table = text("""
            SELECT tablename 
            FROM pg_catalog.pg_tables 
            WHERE tablename = 'users';
        """)
        
        users_table_exists = connection.execute(check_table).fetchone() is not None
        
        if not users_table_exists:
            logger.info("Users table does not exist. Creating it...")
            from shared.database.database import Base
            Base.metadata.tables["users"].create(bind=engine)
            logger.info("Users table created successfully.")
        else:
            logger.info("Users table already exists.")


def hash_password(password):
    """
    Hash password using bcrypt
    """
    # Generate salt
    salt = bcrypt.gensalt()
    # Hash password
    hashed = bcrypt.hashpw(password.encode('utf-8'), salt)
    return hashed.decode('utf-8')

def migrate_logins_to_users():
    """
    Migrate from legacy Logins table to User records
    """
    session = Session()
    
    try:
        # Get all records from Logins table
        logins = session.execute(select(Logins)).all()
        
        logger.info(f"Found {len(logins)} login records to migrate.")
        
        # Map each login to a User
        for login in logins:
            login_record = login[0]  # Unpack the row proxy
            
            # Skip records with null email
            if not login_record.email:
                logger.warning(f"Skipping record with null email")
                continue

            # Skip records with null password
            if not login_record.password:
                logger.warning(f"Skipping record with null password for email: {login_record.email}")
                continue
            
            # Check if user already exists
            existing_user = session.execute(
                select(User).where(User.email == login_record.email)
            ).first()
            
            if existing_user:
                logger.info(f"User {login_record.email} already exists, skipping.")
                continue
            
            # Create new user with username set to None
            new_user = User(
                email=login_record.email,
                hashed_password=hash_password(login_record.password),
                username=None,  # Set username to None
                email_verified=None,  # Not verified
                is_active=True
            )
            
            session.add(new_user)
            logger.info(f"Created user for {login_record.email}")
        
        # Commit the transaction
        session.commit()
        logger.info(f"Migration completed - {len(logins)} users created.")
        
    except Exception as e:
        session.rollback()
        logger.error(f"Error during migration: {e}")
        raise  # Re-raise the exception to see the full stack trace
    finally:
        session.close()

if __name__ == "__main__":
    logger.info("Starting migration from Logins to Users...")
    check_users_table()
    migrate_logins_to_users()
    logger.info("Migration completed successfully!") 
