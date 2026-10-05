-- custom_init.sql
-- Optional custom SQL commands to run during database initialization
-- This file is executed after database creation, on the target database.
-- Each statement runs independently under autocommit. A failing statement
-- is logged as an error but does NOT fail db-init (this file is optional
-- convenience setup — e.g. managed Postgres may refuse CREATE EXTENSION
-- by privilege, and that must not block the deployment from booting).

-- Enable commonly used PostgreSQL extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- Example: Create additional schemas if needed
-- CREATE SCHEMA IF NOT EXISTS analytics;
-- CREATE SCHEMA IF NOT EXISTS audit;

-- Example: Set database-level configuration
-- ALTER DATABASE latentlab SET timezone TO 'UTC';

-- Example: Create initial lookup tables or reference data
-- CREATE TABLE IF NOT EXISTS app_config (
--     key VARCHAR(255) PRIMARY KEY,
--     value TEXT,
--     created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
-- );
-- INSERT INTO app_config (key, value) VALUES ('version', '1.0.0') ON CONFLICT DO NOTHING;

-- Add any other custom database initialization SQL here 