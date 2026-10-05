#!/usr/bin/env python
"""
Script to add owner_id and owner_email columns to existing dataset table and
make email and password columns nullable during migration to NextAuth.
This is a one-time migration script.
"""

import os
import sqlalchemy
from sqlalchemy import text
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

from shared.database.connector import connect

def add_owner_columns():
    """
    Add owner_id and owner_email columns to the dataset table if they don't exist.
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
        
        logger.info("Table modification completed!")

def make_legacy_fields_nullable():
    """
    Make the email and password fields nullable since they're being replaced by owner_id and owner_email.
    """
    engine = connect()
    
    with engine.connect() as connection:
        # Check current nullability of columns
        check_columns = text("""
            SELECT column_name, is_nullable 
            FROM information_schema.columns 
            WHERE table_name = 'dataset' AND column_name IN ('email', 'password');
        """)
        
        column_info = connection.execute(check_columns).fetchall()
        columns_to_modify = []
        
        for col_name, is_nullable in column_info:
            if is_nullable.upper() == 'NO':  # Column is NOT NULL
                columns_to_modify.append(col_name)
        
        if columns_to_modify:
            logger.info(f"Making the following columns nullable: {', '.join(columns_to_modify)}")
            
            for column in columns_to_modify:
                alter_sql = text(f"""
                    ALTER TABLE dataset ALTER COLUMN {column} DROP NOT NULL;
                """)
                connection.execute(alter_sql)
                logger.info(f"Made {column} column nullable.")
        else:
            logger.info("All legacy authentication columns are already nullable.")
        
        # Commit the transaction
        connection.commit()

def populate_owner_fields():
    """
    Populate the owner_id and owner_email fields based on existing email field.
    This assumes each dataset has an email field that corresponds to a user.
    """
    engine = connect()
    
    with engine.connect() as connection:
        # First, check if we have any datasets without owner_id or owner_email
        check_empty = text("""
            SELECT COUNT(*) 
            FROM dataset 
            WHERE owner_id IS NULL OR owner_email IS NULL;
        """)
        
        empty_count = connection.execute(check_empty).scalar()
        
        if empty_count > 0:
            logger.info(f"Found {empty_count} datasets with empty owner fields.")
            
            # Update owner_email to match email
            update_email = text("""
                UPDATE dataset 
                SET owner_email = email 
                WHERE owner_email IS NULL AND email IS NOT NULL;
            """)
            connection.execute(update_email)
            
            # For owner_id, we need to determine if there are corresponding users
            # If we use NextAuth with a users table
            try:
                # Check if users table exists
                check_users_table = text("""
                    SELECT tablename 
                    FROM pg_catalog.pg_tables 
                    WHERE tablename = 'users';
                """)
                
                users_table_exists = connection.execute(check_users_table).fetchone() is not None
                
                if users_table_exists:
                    # Update owner_id based on matching email in users table
                    update_id = text("""
                        UPDATE dataset d
                        SET owner_id = u.id::text
                        FROM users u
                        WHERE d.email = u.email AND d.owner_id IS NULL;
                    """)
                    connection.execute(update_id)
                    logger.info("Updated owner_id from users table.")
                else:
                    # If no users table, create a placeholder ID
                    update_placeholder = text("""
                        UPDATE dataset
                        SET owner_id = 'legacy_' || id::text
                        WHERE owner_id IS NULL;
                    """)
                    connection.execute(update_placeholder)
                    logger.info("Created placeholder owner_ids.")
            except Exception as e:
                logger.error(f"Error updating owner_id: {e}")
                # Fallback to creating placeholder IDs
                update_placeholder = text("""
                    UPDATE dataset
                    SET owner_id = 'legacy_' || id::text
                    WHERE owner_id IS NULL;
                """)
                connection.execute(update_placeholder)
                logger.info("Created placeholder owner_ids.")
            
            # Commit the transaction
            connection.commit()
            logger.info("Data migration completed!")
        else:
            logger.info("All datasets already have owner fields populated.")

if __name__ == "__main__":
    logger.info("Starting database migration...")
    add_owner_columns()
    make_legacy_fields_nullable()
    populate_owner_fields()
    logger.info("Migration completed successfully!") 