# SQL Infrastructure

This directory contains all SQL-related infrastructure for the LatentLab application, including database initialization, migrations, and Docker configurations.

## Directory Structure

```
sql/
├── scripts/                    # Database initialization scripts
│   ├── init_database.py       # Creates database if it doesn't exist
│   ├── custom_init.sql        # Custom SQL for extensions and setup
│   └── README.md              # Detailed documentation for initialization
├── Dockerfile.db-init         # Docker container for database initialization
├── Dockerfile.migrate         # Docker container for database migrations
└── README.md                  # This file
```

## Components

### Database Initialization (`scripts/`)
- **Purpose**: Creates the target database if it doesn't exist and runs initial setup
- **Uses**: Shared PostgreSQL connector for consistency with the application
- **Runs**: Before migrations during deployment

### Database Migrations (`Dockerfile.migrate`)
- **Purpose**: Applies Alembic migrations to update database schema
- **Location**: Uses migration files from `app_server/migrations/`
- **Runs**: After database initialization, before application startup

## Deployment Flow

```
db-init (sql/Dockerfile.db-init) → db-migrations (sql/Dockerfile.migrate) → application containers
```

The SQL infrastructure will:
1. Initialize the database if needed
2. Apply all pending migrations
3. Allow application containers to start

## Configuration

All SQL components use the same environment variables as the main application:
- `DB_LOCAL` - Whether to use local PostgreSQL
- `DB_USER` - Database user
- `DB_PASSWORD` - Database password
- `DB_NAME` - Database name
- `DB_CONNECTION_NAME` - Cloud SQL connection name (for GCP)
- `DB_IP_TYPE` - Connection type (public/private)
