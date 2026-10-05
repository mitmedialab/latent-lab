# ADR-013: SQLAlchemy 2.0 ORM + Alembic Migrations

## Status
Accepted

## Date
2026-02-19

## Context
The application needs a robust ORM for database access across two Python services (App Server and Processing Server) with schema migration support. The ORM should work in both sync and async contexts and support Docker environments without requiring C library compilation.

## Decision
Use SQLAlchemy 2.0 with pg8000 driver and Alembic for migrations:

- `shared/database/database.py` defines models using `DeclarativeBase` and `mapped_column`: `Dataset`, `Object`, `Topic`, `ReducedObject`, `ReducedTopic`, `Reducer`, `User`, `Session`, `Account`
- `shared/database/connector.py` creates engines with `postgresql+pg8000://` — pg8000 is pure Python (no psycopg2 C compilation in Docker)
- Connection pooling: `pool_size=20, max_overflow=40, pool_recycle=180, pool_pre_ping=True`
- Singleton connector with threading `Lock` prevents multiple engine instances
- `sql/migrations/versions/` contains Alembic migration files, managed via `make db migrate` and `make db create-migration`
- Both local TCP and Google Cloud SQL Connector supported, switching via `DB_LOCAL` env var

## Consequences

### Positive
- Type-safe ORM with modern SQLAlchemy 2.0 API
- Pure Python driver works in any Docker environment without C compilation
- Alembic tracks schema changes with version control
- Connection pooling with pre-ping prevents stale connection errors
- Cloud SQL support built-in

### Negative
- pg8000 is slower than psycopg2 for bulk operations
- SQLAlchemy ORM adds overhead for simple queries
- Default lazy loading on all relationships risks N+1 query patterns

### Risks
- No eager loading configured — N+1 queries likely occur undetected in current code

## Related ADRs
- [ADR-012](adr-012-postgresql-json-embeddings.md) — JSON embedding storage
- [ADR-014](adr-014-object-storage-abstraction.md) — storage abstraction pattern
- [ADR-040](adr-040-database-indexing-query-strategy.md) — indexing gaps
