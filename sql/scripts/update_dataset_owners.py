#!/usr/bin/env python
"""
Script to update Dataset records with owner_id and owner_email from
current email/password fields by looking up user records by email.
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

from sqlalchemy import text, select, or_
from sqlalchemy.orm import sessionmaker
from shared.database.connector import connect
from shared.database.database import SessionLocal, Dataset
from shared.database.models.auth import User

engine = connect()
Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def ensure_owner_fields_exist():
    """
    Make sure owner_id and owner_email columns exist in the dataset table
    """
    # Connect to the database
    engine = connect()
    
    with engine.connect() as connection:
        # Check if columns already exist
        check_owner_id = text("""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'dataset' AND column_name = 'owner_id';
        """)
        
        check_owner_email = text("""
            SELECT column_name 
            FROM information_schema.columns 
            WHERE table_name = 'dataset' AND column_name = 'owner_email';
        """)
        
        owner_id_exists = connection.execute(check_owner_id).fetchone() is not None
        owner_email_exists = connection.execute(check_owner_email).fetchone() is not None
        
        # Add columns if they don't exist
        if not owner_id_exists:
            logger.info("Adding owner_id column to dataset table...")
            add_owner_id = text("""
                ALTER TABLE dataset ADD COLUMN owner_id VARCHAR(255);
            """)
            connection.execute(add_owner_id)
            logger.info("owner_id column added successfully.")
        else:
            logger.info("owner_id column already exists.")
        
        if not owner_email_exists:
            logger.info("Adding owner_email column to dataset table...")
            add_owner_email = text("""
                ALTER TABLE dataset ADD COLUMN owner_email VARCHAR(255);
            """)
            connection.execute(add_owner_email)
            logger.info("owner_email column added successfully.")
        else:
            logger.info("owner_email column already exists.")
        
        # Commit the transaction
        connection.commit()

def update_dataset_owners():
    """
    Update Dataset owner_id and owner_email from email/password fields
    by looking up Users by email
    """
    session = Session()
    
    try:
        # Get all datasets without owner_id or owner_email
        datasets = session.execute(
            select(Dataset).where(
                or_(
                    Dataset.owner_id == None,
                    Dataset.owner_email == None
                )
            )
        ).all()
        
        logger.info(f"Found {len(datasets)} datasets to update.")
        
        # Update each dataset
        for dataset_row in datasets:
            dataset = dataset_row[0]  # Unpack the row proxy
            
            # First set owner_email to the current email field
            if not dataset.owner_email and dataset.email:
                dataset.owner_email = dataset.email
                logger.info(f"Set owner_email for dataset {dataset.id} to {dataset.email}")
            
            # Then lookup the user by email to get the id
            if not dataset.owner_id and dataset.email:
                user = session.execute(
                    select(User).where(User.email == dataset.email)
                ).first()
                
                if user:
                    user_record = user[0]  # Unpack the row proxy
                    dataset.owner_id = str(user_record.id)
                    logger.info(f"Set owner_id for dataset {dataset.id} to {user_record.id}")
                else:
                    # If user not found, skip
                    logger.warning(f"User not found for dataset {dataset.id}")
                    continue
        
        # Commit the transaction
        session.commit()
        logger.info(f"Update completed - {len(datasets)} datasets updated.")
        
    except Exception as e:
        session.rollback()
        logger.error(f"Error during update: {e}")
    finally:
        session.close()

if __name__ == "__main__":
    logger.info("Starting dataset owner update...")
    ensure_owner_fields_exist()
    update_dataset_owners()
    logger.info("Update completed successfully!") 