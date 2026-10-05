# ADR-010: UMAP for Dimensionality Reduction

## Status
Accepted

## Date
2026-02-19

## Context
LatentLab generates high-dimensional embeddings (1536 dimensions for OpenAI, variable for Ollama) that need to be visualized in 2D/3D scatter plots. Dimensionality reduction must preserve both local neighborhood structure (nearby points stay nearby) and global structure (clusters remain distinguishable). The system also needs to project new queries into the existing reduced space for semantic search visualization.

## Decision
Use UMAP (Uniform Manifold Approximation and Projection) via `umap-learn==0.5.3`:

- `processing_server/utils/reducer.py` calls `umap.UMAP(random_state=42)` for deterministic results
- `reducer_model.fit_transform(df_flattened)` produces 2D coordinates stored in `reduced_objects` table
- The fitted reducer model is serialized with pickle and stored in object storage (MinIO/GCP) for reuse
- New queries can be projected into the existing space via `reducer.transform([query_embedding])` without refitting
- Reduced coordinates stored in separate `reduced_object` and `reduced_topic` tables with a `reducer_id` foreign key

## Consequences

### Positive
- Better local + global structure preservation than PCA
- Faster than t-SNE at scale
- Fitted model can project new points without refitting the entire dataset
- Deterministic results with fixed random seed

### Negative
- Slower than PCA (still adequate for ~15K points)
- Pickle serialization ties the model to specific library versions
- UMAP hyperparameters affect visual quality and require tuning for different data distributions

### Risks
- Large datasets may require parameter tuning (n_neighbors, min_dist)
- Pickle compatibility may break across umap-learn version upgrades

## Related ADRs
- [ADR-011](adr-011-kmeans-clustering.md) — clustering on reduced coordinates
- [ADR-012](adr-012-postgresql-json-embeddings.md) — reduced coordinates stored in PostgreSQL
