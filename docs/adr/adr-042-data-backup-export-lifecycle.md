# ADR-042: Data Backup, Export & Storage Lifecycle

## Status
Proposed

## Date
2026-02-19

## Context
Users invest significant time uploading and processing datasets. Data loss from database corruption, accidental deletion, or infrastructure failure would be unrecoverable without backups. Users also need the ability to export their processed data. Storage costs grow if orphaned objects accumulate.

## Decision
**This decision is pending.** Current state:

### Backup
- No automated backup system for PostgreSQL or object storage
- The only "backup" is `make env` copying `.env` to `.env.backup` before overwriting
- No point-in-time recovery configuration for PostgreSQL
- No object storage versioning enabled on MinIO buckets

### Export
- No data export API endpoint exists in the codebase
- A CSV export feature was developed on branch `origin/vp/export-csv` but was never merged
- No bulk download capability for uploaded files

### Storage Lifecycle
- `DELETE /dataset/{id}` performs comprehensive 15-step transactional deletion of all database rows
- **Storage objects are NOT deleted** — uploaded files, thumbnails, atlases, and serialized models remain orphaned in MinIO/GCP
- CLI script `remove_dataset.py` also only removes database rows
- No garbage collection process for orphaned storage objects
- No storage usage tracking or quotas

### Recommended Approach
1. Add storage cleanup to the dataset deletion endpoint
2. Implement a garbage collection job for orphaned objects
3. Configure PostgreSQL WAL archiving or pg_dump cron for backups
4. Enable MinIO bucket versioning
5. Merge and complete the CSV export feature
6. Add a bulk file download endpoint

## Consequences

### Positive
- Database deletion is thorough and transactional (current state)
- CLI tool available for manual database cleanup

### Negative
- No backups — data loss is unrecoverable
- No export capability for users
- Orphaned storage objects accumulate over time
- No garbage collection
- No storage quotas

### Risks
- Database corruption or accidental deletion causes permanent data loss
- Storage costs grow indefinitely from orphaned objects

## Related ADRs
- [ADR-014](adr-014-object-storage-abstraction.md) — storage abstraction
- [ADR-013](adr-013-sqlalchemy-alembic.md) — database layer
