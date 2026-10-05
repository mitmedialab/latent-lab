#!/usr/bin/env python3
"""
Database Manager for LatentLab

This unified database management tool handles:
- Database initialization
- Schema migrations
- Database reset
- Manual migrations

Usage:
    python manage_db.py init          # Initialize database (create if not exists)
    python manage_db.py migrate       # Run schema migrations
    python manage_db.py reset         # Drop and recreate database
    python manage_db.py reset-migrate # Reset database and run migrations
"""

import os
import sys
import logging
import time
import subprocess
import argparse
from typing import Optional
import sqlalchemy
from sqlalchemy import text

# Import the shared connector
from shared.database.connector import PostgreSQLConnector

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class DatabaseManager:
    """Unified database management for LatentLab."""

    def __init__(self):
        self.connector = PostgreSQLConnector()
        self.db_name = os.environ.get('DB_NAME')

    @staticmethod
    def _execute_autocommit(engine, statement: str, params=None) -> None:
        """Run one transaction-forbidden statement (CREATE/DROP DATABASE)
        on a raw driver connection with pg8000's native autocommit.

        Version-proof against the SQLAlchemy pooled-engine pitfalls this
        script has hit: the pool's pre-ping opens a transaction on the raw
        connection before any isolation option can apply, so we roll that
        back and switch the DRIVER to autocommit for the statement."""
        raw = engine.raw_connection()
        try:
            dbapi = getattr(raw, "dbapi_connection", None) or raw.connection
            raw.rollback()  # end the pre-ping's (or any prior) transaction
            dbapi.autocommit = True
            try:
                cur = dbapi.cursor()
                try:
                    if params is not None:
                        cur.execute(statement, params)
                    else:
                        cur.execute(statement)
                finally:
                    cur.close()
            finally:
                dbapi.autocommit = False
        finally:
            raw.close()
        
    def wait_for_database_server(self, max_retries: int = 30, retry_delay: int = 2) -> bool:
        """Wait for database server to be available."""
        logger.info("Waiting for database server to be available...")
        
        # Temporarily override DB_NAME to connect to postgres database
        original_db_name = os.environ.get('DB_NAME')
        os.environ['DB_NAME'] = 'postgres'
        
        for attempt in range(max_retries):
            try:
                engine = self.connector.connect()
                with engine.connect() as conn:
                    conn.execute(text("SELECT 1"))
                logger.info("Database server is available!")
                
                # Restore original DB_NAME
                if original_db_name:
                    os.environ['DB_NAME'] = original_db_name
                return True
                
            except Exception as e:
                # repr, not str: several failure classes here (socket
                # timeouts, some google-auth errors) stringify to ''.
                logger.warning(f"Database server not ready (attempt {attempt + 1}/{max_retries}): {e!r}")
                if attempt < max_retries - 1:
                    time.sleep(retry_delay)
        
        # Restore original DB_NAME even if failed
        if original_db_name:
            os.environ['DB_NAME'] = original_db_name
        
        logger.error("Database server failed to become available after maximum retries")
        return False
    
    def database_exists(self) -> bool:
        """Check if the target database exists."""
        try:
            # Temporarily override DB_NAME to connect to postgres database
            original_db_name = os.environ.get('DB_NAME')
            os.environ['DB_NAME'] = 'postgres'
            
            engine = self.connector.connect()
            with engine.connect() as conn:
                result = conn.execute(
                    text("SELECT 1 FROM pg_database WHERE datname = :db_name"),
                    {"db_name": self.db_name}
                )
                exists = result.fetchone() is not None
            
            # Restore original DB_NAME
            if original_db_name:
                os.environ['DB_NAME'] = original_db_name
            
            return exists
            
        except Exception as e:
            # Restore original DB_NAME even if failed
            if original_db_name:
                os.environ['DB_NAME'] = original_db_name
            logger.error(f"Error checking if database exists: {e!r}", exc_info=True)
            return False
    
    def create_database(self) -> bool:
        """Create the target database if it doesn't exist."""
        try:
            if self.database_exists():
                logger.info(f"Database '{self.db_name}' already exists")
                return True
                
            logger.info(f"Creating database '{self.db_name}'...")
            
            # Temporarily override DB_NAME to connect to postgres database
            original_db_name = os.environ.get('DB_NAME')
            os.environ['DB_NAME'] = 'postgres'
            
            engine = self.connector.connect()

            # CREATE DATABASE cannot run inside a transaction block, and
            # under SQLAlchemy 2.x NO isolation-option route through this
            # pooled engine is safe: pool_pre_ping's SELECT 1 opens a
            # transaction on the raw pg8000 connection BEFORE the
            # AUTOCOMMIT option applies, so the statement still lands
            # inside a transaction (Postgres error 25001 — this broke
            # db-init on the first image rebuild that resolved SQLAlchemy
            # 2.x from the unpinned install). Go beneath the pool: roll
            # back any ping transaction, then use pg8000's native
            # autocommit for the one statement.
            try:
                self._execute_autocommit(
                    engine, f'CREATE DATABASE "{self.db_name}"'
                )
            except Exception as e:
                # 42P04 = duplicate_database. Reaching here means the
                # exists-check above errored (it swallows exceptions and
                # reports False) or another init raced us — either way the
                # database is there, which is all init needs.
                if "42P04" in str(e) or "already exists" in str(e):
                    logger.info(
                        f"Database '{self.db_name}' already exists "
                        f"(exists-check failed or creation raced: {e!r})"
                    )
                else:
                    raise
            
            # Restore original DB_NAME
            if original_db_name:
                os.environ['DB_NAME'] = original_db_name
            
            logger.info(f"Database '{self.db_name}' created successfully")
            return True
            
        except Exception as e:
            # Restore original DB_NAME even if failed
            if original_db_name:
                os.environ['DB_NAME'] = original_db_name
            logger.error(f"Error creating database: {e!r}", exc_info=True)
            return False
    
    def drop_database(self) -> bool:
        """Drop the target database if it exists."""
        try:
            if not self.database_exists():
                logger.info(f"Database '{self.db_name}' doesn't exist, nothing to drop")
                return True
                
            logger.info(f"Dropping database '{self.db_name}'...")
            
            # Temporarily override DB_NAME to connect to postgres database
            original_db_name = os.environ.get('DB_NAME')
            os.environ['DB_NAME'] = 'postgres'
            
            engine = self.connector.connect()

            # DROP DATABASE cannot run inside a transaction — same
            # raw-autocommit requirement as create_database above.
            # Terminate active connections to the database first.
            self._execute_autocommit(
                engine,
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (self.db_name,),
            )
            self._execute_autocommit(
                engine, f'DROP DATABASE IF EXISTS "{self.db_name}"'
            )
            
            # Restore original DB_NAME
            if original_db_name:
                os.environ['DB_NAME'] = original_db_name
            
            logger.info(f"Database '{self.db_name}' dropped successfully")
            return True
            
        except Exception as e:
            # Restore original DB_NAME even if failed
            if original_db_name:
                os.environ['DB_NAME'] = original_db_name
            logger.error(f"Error dropping database: {e!r}", exc_info=True)
            return False
    
    def _sql_root(self) -> str:
        """Return the sql/ directory (where alembic.ini lives).

        Works in both Docker (cwd=/app, alembic.ini at /app/sql/) and
        native Electron (cwd already set to sql/ by python-manager).
        """
        # Prefer the directory containing this script's parent (sql/)
        script_dir = os.path.dirname(os.path.abspath(__file__))
        sql_dir = os.path.dirname(script_dir)  # sql/scripts -> sql/
        if os.path.isfile(os.path.join(sql_dir, 'alembic.ini')):
            return sql_dir
        # Fallback: Docker layout where cwd is /app and alembic.ini is at /app/sql/
        docker_sql = os.path.join('/app', 'sql')
        if os.path.isfile(os.path.join(docker_sql, 'alembic.ini')):
            return docker_sql
        # Last resort: current working directory
        return os.getcwd()

    def run_custom_sql(self) -> bool:
        """Run custom SQL from custom_init.sql if it exists.

        Two hard-won corrections over the original implementation:

        - It must run on a DEDICATED engine for the TARGET database.
          ``self.connector`` caches the first engine it builds, and that
          engine was built while wait_for_database_server had DB_NAME
          overridden to 'postgres' — so the old code silently ran the
          custom SQL against the admin database, never the target.
        - Statements run one-by-one under driver-level autocommit.
          SQLAlchemy 2.x silently ignores the removed
          ``execution_options(autocommit=True)`` option the old code
          relied on, so every statement was rolled back on close and
          the file was a no-op on any 2.x image.

        Failures are NON-FATAL by design: the file is an optional hook
        (its stock content enables convenience extensions no code path
        depends on, and managed Postgres — e.g. Cloud SQL — may refuse
        CREATE EXTENSION by privilege). Refusing to boot the whole
        deployment over it is a real outage mode; instead every failed
        statement is logged loudly and init continues.
        """
        custom_sql_path = os.path.join(self._sql_root(), "scripts", "custom_init.sql")

        if not os.path.exists(custom_sql_path):
            logger.info(f"No custom SQL file found at {custom_sql_path}, skipping...")
            return True

        target_connector = PostgreSQLConnector()
        try:
            with open(custom_sql_path, 'r') as f:
                sql_content = f.read()

            if not sql_content.strip():
                logger.info("Custom SQL file is empty, skipping...")
                return True

            logger.info(f"Running custom SQL from {custom_sql_path}...")

            # Fresh engine → reads DB_NAME from the (restored) environment,
            # so this genuinely targets the database init just ensured.
            engine = target_connector.connect()

            # Drop full-line comments BEFORE splitting on ';' — a semicolon
            # inside a comment would otherwise shear a real statement into
            # two invalid fragments.
            sql_body = "\n".join(
                line for line in sql_content.splitlines()
                if not line.lstrip().startswith("--")
            )
            statements = [stmt.strip() for stmt in sql_body.split(';') if stmt.strip()]
            failed = 0
            for statement in statements:
                logger.debug(f"Executing: {statement[:100]}...")
                try:
                    self._execute_autocommit(engine, statement)
                except Exception as e:
                    failed += 1
                    logger.error(
                        f"Custom SQL statement failed (non-fatal): "
                        f"{statement[:120]!r}: {e!r}"
                    )

            if failed:
                logger.warning(
                    f"Custom SQL finished with {failed}/{len(statements)} failed "
                    "statement(s) — continuing (custom_init.sql is optional); "
                    "review the errors above if this deployment depends on them"
                )
            else:
                logger.info("Custom SQL executed successfully")
            return True

        except Exception as e:
            logger.error(f"Error running custom SQL (non-fatal): {e!r}", exc_info=True)
            return True
        finally:
            if target_connector.engine is not None:
                # Dispose only the extra engine; PostgreSQLConnector.close()
                # would tear down the process-wide Cloud SQL connector that
                # self.connector still needs.
                target_connector.engine.dispose()
    
    def run_migrations(self) -> bool:
        """Run database migrations using alembic."""
        try:
            logger.info("Running database migrations...")
            
            # Run alembic upgrade head via the current interpreter so that
            # the venv's alembic is used even when it is not on the system PATH
            # (e.g. native Electron deployment).
            cmd = [sys.executable, "-m", "alembic", "upgrade", "head"]
            logger.info(f"Executing: {' '.join(cmd)}")
            
            result = subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=self._sql_root())
            
            if result.stdout:
                logger.info(f"Migration output:\n{result.stdout}")
            
            logger.info("Database migrations completed successfully")
            return True
            
        except subprocess.CalledProcessError as e:
            logger.error(f"Migration failed with error code {e.returncode}")
            if e.stdout:
                logger.error(f"Migration stdout:\n{e.stdout}")
            if e.stderr:  
                logger.error(f"Migration stderr:\n{e.stderr}")
            return False
        except Exception as e:
            logger.error(f"Error running migrations: {e!r}", exc_info=True)
            return False
    
    def close(self):
        """Clean up database connections."""
        try:
            self.connector.close()
        except Exception as e:
            logger.warning(f"Error closing database connector: {e}")
    
    # Public operations
    
    def init(self) -> bool:
        """Initialize database (create if not exists)."""
        logger.info("Starting database initialization...")
        
        if not self.db_name:
            logger.error("Missing required environment variable: DB_NAME")
            return False
        
        logger.info(f"Target database: {self.db_name}")
        
        try:
            # Wait for database server to be available
            if not self.wait_for_database_server():
                return False
            
            # Create database if it doesn't exist
            if not self.create_database():
                return False
            
            # Run custom SQL if exists
            if not self.run_custom_sql():
                return False
            
            logger.info("Database initialization completed successfully!")
            return True
            
        finally:
            self.close()
    
    def migrate(self) -> bool:
        """Run database migrations."""
        logger.info("Starting database migrations...")
        
        if not self.db_name:
            logger.error("Missing required environment variable: DB_NAME")
            return False
        
        try:
            # Wait for database server to be available
            if not self.wait_for_database_server():
                return False
            
            # Ensure database exists
            if not self.database_exists():
                logger.error(f"Database '{self.db_name}' does not exist. Run 'init' first.")
                return False
            
            # Run migrations
            if not self.run_migrations():
                return False
            
            logger.info("Database migrations completed successfully!")
            return True
            
        finally:
            self.close()
    
    def reset(self) -> bool:
        """Reset database (drop and recreate)."""
        logger.info("Starting database reset...")
        
        if not self.db_name:
            logger.error("Missing required environment variable: DB_NAME")
            return False
        
        logger.info(f"Target database: {self.db_name}")
        
        try:
            # Wait for database server to be available
            if not self.wait_for_database_server():
                return False
            
            # Drop existing database
            if not self.drop_database():
                return False
            
            # Create database
            if not self.create_database():
                return False
            
            # Run custom SQL if exists
            if not self.run_custom_sql():
                return False
            
            logger.info("Database reset completed successfully!")
            return True
            
        finally:
            self.close()
    
    def reset_migrate(self) -> bool:
        """Reset database and run migrations."""
        logger.info("Starting database reset with migrations...")
        
        if not self.db_name:
            logger.error("Missing required environment variable: DB_NAME")
            return False
        
        logger.info(f"Target database: {self.db_name}")
        
        try:
            # Wait for database server to be available
            if not self.wait_for_database_server():
                return False
            
            # Drop existing database
            if not self.drop_database():
                return False
            
            # Create database
            if not self.create_database():
                return False
            
            # Run custom SQL if exists
            if not self.run_custom_sql():
                return False
            
            # Run migrations
            if not self.run_migrations():
                return False
            
            logger.info("Database reset with migrations completed successfully!")
            return True
            
        finally:
            self.close()


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description='LatentLab Database Manager',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    python manage_db.py init          # Initialize database
    python manage_db.py migrate       # Run migrations
    python manage_db.py reset         # Reset database
    python manage_db.py reset-migrate # Reset and migrate
        """
    )
    
    parser.add_argument(
        'operation', 
        choices=['init', 'migrate', 'reset', 'reset-migrate'],
        help='Operation to perform'
    )
    
    args = parser.parse_args()
    
    # Validate required environment variables
    db_name = os.environ.get('DB_NAME')
    if not db_name:
        logger.error("Missing required environment variable: DB_NAME")
        sys.exit(1)
    
    logger.info(f"DB_LOCAL={os.environ.get('DB_LOCAL')} DB_HOST={os.environ.get('DB_HOST')} DB_PORT={os.environ.get('DB_PORT')}")

    db_manager = DatabaseManager()

    # Execute the requested operation
    operations = {
        'init': db_manager.init,
        'migrate': db_manager.migrate,
        'reset': db_manager.reset,
        'reset-migrate': db_manager.reset_migrate
    }
    
    success = operations[args.operation]()
    
    if success:
        logger.info(f"Database {args.operation} completed successfully")
        sys.exit(0)
    else:
        logger.error(f"Database {args.operation} failed")
        sys.exit(1)


if __name__ == "__main__":
    main() 