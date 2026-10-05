# ADR-040: Database Indexing & Query Strategy

## Status
Accepted

## Date
2026-02-19

## Context
Database query performance directly impacts API response times and processing pipeline throughput. The application queries the database frequently for dataset listing, object retrieval by dataset, topic lookups, and embedding search.

## Decision
Current indexing and query patterns:

### Indexes Defined
From the initial Alembic migration (`342c1d668df0`):

| Table | Indexed Column(s) |
|-------|--------------------|
| `users` | `email` (unique), `username` (unique) |
| `sessions` | `session_token` (unique) |
| `object` | `dataset_id` |
| `topic` | `dataset_id` |
| `reduced_object` | `dataset_id`, `object_id`, `reducer_id` |
| `reduced_topic` | `dataset_id`, `topic_id`, `reducer_id` |
| `reducer_association_table` | `dataset_id`, `reducer_id` |
| `topic_association_table` | `object_id`, `topic_id` |
| `centroid_embedding` | `dataset_id`, `sister_group_id` (unique) |

### Query Patterns
- All relationships use SQLAlchemy default lazy loading — N+1 query risk on relationship traversal
- Bulk inserts use `chunk_size=1000` to batch DB commits
- Connection pooling: `pool_size=20, max_overflow=40, pool_recycle=180, pool_pre_ping=True`

### Missing Indexes
- No composite indexes (e.g., `(dataset_id, kmeans_cluster)` for cluster queries)
- No index on `object.title` (used by thumbnail lookup)
- No index on `dataset.owner_id` (used in authorization checks)
- No index on `dataset.status` (used in listing queries)
- No partial indexes
- No GIN/GiST indexes for JSON columns

### Missing Query Optimizations
- No `selectinload`, `joinedload`, or explicit `lazy=` on any relationship
- Embedding search is O(n) full scan in Python — no pgvector or database-level vector index

## Consequences

### Positive
- Foreign key indexes exist on all join columns
- Connection pooling prevents exhaustion
- Chunked bulk inserts prevent memory pressure

### Negative
- Missing indexes on commonly-queried columns
- N+1 query risk on all relationship traversals
- O(n) embedding search scales poorly
- No eager loading configured

### Risks
- Performance degrades as dataset sizes and user counts grow
- N+1 queries may cause unexpected latency spikes

## Related ADRs
- [ADR-012](adr-012-postgresql-json-embeddings.md) — JSON embedding storage
- [ADR-013](adr-013-sqlalchemy-alembic.md) — SQLAlchemy ORM configuration
