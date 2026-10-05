# Database Initialization Scripts

This directory contains scripts for automated database initialization when deploying to Google Cloud SQL.

## Current Approach: Shared PostgreSQL Connector

The setup uses the same `shared/database/connector.py` that your application uses. The Docker container follows the exact same pattern as `Dockerfile.migrate` for consistency in dependency management and shared module loading.

## Deployment Process

The deployment process follows these steps:

1. **db-init container** runs first and:
   - Uses the shared PostgreSQL connector (same as your app)
   - Creates the target database if it doesn't exist
   - Runs any custom initialization SQL (extensions, schemas, etc.)

2. **db-migrations container** runs after initialization and:
   - Uses the same shared connector for consistency
   - Applies all pending database migrations

3. **Application containers** start after migrations are complete
   - All services use the same shared connector

## Files

- `init_database.py` - Python script using the shared PostgreSQL connector
- `custom_init.sql` - Optional custom SQL for extensions and initial setup
- `Dockerfile.db-init` - Docker container for initialization (follows same pattern as Dockerfile.migrate)
- `README.md` - This documentation

## Docker Container Setup

The `Dockerfile.db-init` follows the exact same pattern as `Dockerfile.migrate`:
- Uses `python:3.10-slim-buster` base image
- Installs `uv` package manager
- Copies shared library components in the same structure
- Installs shared package with `uv pip install -e /shared`
- Sets up proper Python path and symbolic links
- Installs only necessary dependencies for database operations

## Environment Variables

The initialization script uses the **exact same environment variables** as your application:

### For Local Development:
- `DB_LOCAL=true`
- `DB_HOST=localhost`
- `DB_USER=your_user`
- `DB_PASSWORD=your_password`
- `DB_NAME=your_db`
- `DB_PORT=5432` (optional)

### For Google Cloud SQL:
- `DB_LOCAL=false`
- `DB_USER=postgres`
- `DB_PASSWORD=your_postgres_password`
- `DB_NAME=latentlab`
- `DB_CONNECTION_NAME=project:region:instance`
- `DB_IP_TYPE=public` (optional: public/private)

### Note: No additional variables needed!
Since we're using your existing connector, you don't need any new environment variables. The initialization script uses the same configuration as your application.

## Usage

### Local Development
For local development, use the regular docker-compose.yaml which creates a local PostgreSQL container.

### GCP Deployment
1. Use the same `.env` file as your application
2. Run: `docker-compose -f docker-compose.cloud.yaml up`

The process will:
- Connect using your shared connector (same method as your app)
- Create the database if it doesn't exist
- Run any custom initialization SQL
- Apply migrations automatically
- Start the application

## Customization

### Adding Extensions or Initial Data
Edit `scripts/custom_init.sql` to add:
- PostgreSQL extensions
- Additional schemas
- Initial lookup tables
- Database configuration

Example content:
```sql
-- Enable commonly used PostgreSQL extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- Create additional schemas
CREATE SCHEMA IF NOT EXISTS analytics;
```

## Benefits of This Approach

- **100% Consistent**: Uses the exact same connector as your application
- **No Duplication**: Reuses existing, tested connection logic
- **Same Configuration**: Uses the same environment variables
- **Same Build Pattern**: Follows identical Docker setup as migrations
- **Automatic**: Handles local vs Cloud SQL automatically
- **Reliable**: Same connection management and error handling
- **Maintainable**: Changes to connector benefit both app and initialization

## How It Works

The initialization script temporarily overrides the `DB_NAME` environment variable to:
1. Connect to the `postgres` database to check if your target database exists
2. Create the target database if needed
3. Connect to the target database to run custom SQL
4. Restore the original `DB_NAME` for migrations and application startup

This approach ensures the connector behaves exactly as it does in your application while allowing database creation operations.

## Security Notes

- Uses the same authentication method as your application
- Supports both password and IAM authentication (handled by shared connector)
- Connection is automatically encrypted and secured by Google Cloud
- Store passwords securely (e.g., in Google Secret Manager) 