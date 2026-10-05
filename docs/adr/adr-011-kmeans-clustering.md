# ADR-011: K-means Clustering with LLM-generated Labels

## Status
Accepted (extended by [ADR-046](adr-046-hdbscan-topdown-topics.md))

## Date
2026-02-19

## Context
After dimensionality reduction, users need automatic grouping of semantically similar data points with human-readable labels. Clusters should be visually distinguishable in the scatter plot and provide meaningful topic summaries. Users should be able to re-cluster with different k values without reprocessing embeddings.

## Decision
Two-phase clustering approach:

1. **Clustering**: Use scikit-learn's `KMeans` or `MiniBatchKMeans` (batch_size=100 for efficiency) on the reduced 2D coordinates. Default k is auto-determined but user-adjustable.
2. **Label generation**: For each cluster centroid, sample representative data points and use the configured LLM (via ADR-008 provider) to generate a concise topic label.

- Re-clustering is triggered via WebSocket message `updateKMeans` with a new `k` value — runs clustering and label generation without re-running embeddings or UMAP
- `updateClusterList` allows manual cluster assignment edits
- Cluster assignments stored in the `objects` table (`kmeans_cluster` column) and topics in the `topics` table

## Consequences

### Positive
- Fast re-clustering without reprocessing the full pipeline
- Human-readable labels via LLM provide meaningful topic summaries
- MiniBatchKMeans handles large datasets efficiently
- Interactive exploration of cluster granularity

### Negative
- K-means assumes spherical clusters — may not capture non-convex groupings
- User must choose k (or accept auto-determined value)
- LLM label quality varies with model and sample selection

### Risks
- Re-clustering requires a WebSocket round-trip, not a REST call
- Very small clusters may produce poor LLM labels due to insufficient representative samples

## Related ADRs
- [ADR-008](adr-008-ai-provider-abstraction.md) — AI provider for label generation
- [ADR-010](adr-010-umap-dimensionality-reduction.md) — UMAP coordinates as clustering input
- [ADR-046](adr-046-hdbscan-topdown-topics.md) — HDBSCAN alternative with top-down topic extraction
