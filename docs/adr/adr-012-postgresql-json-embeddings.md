# ADR-012: PostgreSQL with JSON Embeddings (no vector DB)

## Status
Accepted

## Date
2026-02-19

## Context
Each data point has a high-dimensional embedding vector (1536 floats for OpenAI text-embedding-ada-002). These vectors are used for semantic search (cosine similarity) and as input to UMAP. A dedicated vector database (pgvector, Pinecone, Weaviate) would provide native similarity search but adds operational complexity.

## Decision
Store embedding vectors as JSON arrays in PostgreSQL's native JSON column type:

- `Object.embedding: Mapped[List[float]] = mapped_column(JSON)` in the SQLAlchemy model
- Semantic search loads all embeddings for a dataset into memory and computes cosine similarity via `sklearn.metrics.pairwise.cosine_similarity` — O(n) full scan
- QA search retrieves top 10 most similar objects for answer generation
- Target dataset sizes are up to ~15,000 rows per dataset

## Consequences

### Positive
- No additional infrastructure (no vector DB to operate)
- JSON is natively supported by PostgreSQL
- Simple to query, debug, and backup
- Adequate performance for target dataset scale (~15K rows)

### Negative
- O(n) search doesn't scale beyond ~15K rows per dataset
- All embeddings loaded into memory per search query
- No approximate nearest neighbor (ANN) indexing
- JSON storage is less space-efficient than binary formats

### Risks
- If dataset sizes grow significantly, migration to pgvector or a dedicated vector DB will be necessary
- Memory usage spikes during search on large datasets (1536 floats * 15K rows = ~92MB per search)

## Related ADRs
- [ADR-013](adr-013-sqlalchemy-alembic.md) — SQLAlchemy ORM for database access
- [ADR-040](adr-040-database-indexing-query-strategy.md) — indexing strategy gaps
