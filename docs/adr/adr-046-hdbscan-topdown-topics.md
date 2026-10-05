# ADR-046: HDBSCAN Clustering & Top-Down Topic Extraction

## Status
Accepted

## Date
2026-03-02

## Context

The existing topic extraction pipeline (ADR-011) is **bottom-up**: per-item LLM calls extract 3 topics each (O(n) calls), topics are deduplicated/merged, embedded separately, then placed via UMAP transform. This approach has three limitations at scale:

1. **Cost**: O(n) LLM calls for topic extraction becomes expensive for large datasets (thousands of items)
2. **Noise**: Per-item extraction produces many near-duplicate or overly specific topics that must be merged heuristically
3. **Placement**: Topics are positioned at their "label embedding" UMAP coordinates rather than at the actual center of the cluster they represent

Additionally, K-means clustering (ADR-011) assumes spherical clusters and requires choosing k upfront, which is a poor fit for datasets with non-convex or variable-density groupings.

A separate but related need exists for image embedding: the parser service runs natively on macOS with MPS acceleration and is the natural home for running nomic-embed-vision, which shares the same 768-dim embedding space as nomic-embed-text.

## Decision

### 1. HDBSCAN as Alternative Clustering Algorithm

Add HDBSCAN (Hierarchical Density-Based Spatial Clustering of Applications with Noise) as an alternative to K-means, selectable via `dataset.settings.clustering_method` or the `CLUSTERING_METHOD` environment variable.

- Implemented in `processing_server/utils/clustering.py`
- Runs on high-dimensional embeddings (not UMAP-reduced coordinates)
- Discovers cluster count automatically — no need to specify k
- Noise points (label `-1`) are objects that don't belong to any cluster
- Writes to the existing `kmeans_cluster` column (frontend reads it generically)
- Parameters configurable per-dataset: `hdbscan_min_cluster_size_pct`, `hdbscan_min_samples`, `cluster_selection_method`

### 2. Top-Down Topic Extraction Pipeline

Add a **top-down** topic extraction mode as an alternative to the existing bottom-up pipeline:

1. Generate embeddings (same as bottom-up)
2. Store objects to DB early (UMAP needs them)
3. Run UMAP dimensionality reduction
4. Run HDBSCAN clustering on high-dimensional embeddings
5. For each cluster, sample N items nearest the centroid and ask the LLM for a single concise topic label (O(k) calls)
6. Store topics with cluster centroid embeddings; place reduced topics at the mean 2D coordinates of cluster members
7. Generate thumbnails and finalize

Key differences from bottom-up:
- Topics depend on clusters (reversed dependency)
- Objects stored to DB before UMAP (UMAP reads from DB)
- Topic 2D positions come from mean of member 2D coords (not UMAP transform of topic embedding)
- Eliminates the topic embedding step entirely

Implemented in `processing_server/utils/topics_topdown.py` with the pipeline branch in `dataset_processor.py`.

### 3. nomic-embed-vision in Parser Service

Add direct image embedding via nomic-embed-vision-v1.5 to the OCR parser service:

- New module `ocr_parser_service/vision_embedder.py` loads the model via transformers with MPS acceleration
- New endpoints `/embed-image` and `/embed-image-batch` in the parser FastAPI app
- Processing server routes images without text content to the parser when `PARSER_VISION_EMBEDS=true`
- Images get 768-dim embeddings in the same vector space as nomic-embed-text, enabling cross-modal clustering

### 3a. Joint-Space Alignment for nomic Text ↔ Vision

The "same vector space" claim only holds when both sides apply the
training-time conventions. Two were missing in the initial integration:

- **Task prefix.** nomic-embed-vision-v1.5 was LiT-trained against text
  embeddings produced by nomic-embed-text-v1.5 on inputs prefixed with
  `"search_query: "`. Sending raw text to Ollama's `nomic-embed-text`
  endpoint placed text vectors in a different region of the 768-dim space
  than the vision encoder, so HDBSCAN / K-means routinely lumped every
  image into a single cluster regardless of content.
- **L2 normalisation.** The parser's `vision_embedder.py` applies
  `torch.nn.functional.normalize(..., p=2, dim=1)` on every image vector,
  but Ollama returns nomic-embed-text outputs unnormalised. The magnitude
  mismatch alone is enough to separate the modalities under cosine
  distance.

Fix (in `processing_server/utils/embeddings.py`, helpers in
`shared/ai_client/embedding_registry.py`):

- `get_text_alignment_prefix(model)` returns `"search_query: "` for any
  nomic-embed-text variant and `None` otherwise. The text branch in
  `create_embedding_requests_file` prepends that prefix before the request
  is queued.
- `is_nomic_text_model(model)` gates a runtime L2-normalisation step in
  `create_object_identifier_to_embedding`; nomic text vectors are
  unit-normalised before being handed to UMAP / clustering, matching the
  vision side.

Both changes are no-ops for non-nomic embedders (OpenAI, Cohere, Gemini,
F2LLM, Qwen3, Octen, CLIP, SigLIP2). CLIP and SigLIP2 carry alignment in
their pretraining and tokenisers — no runtime prefix is needed.

### 4. Incremental Updates

For live folder watching, new objects are assigned to nearest existing cluster centroids via cosine similarity rather than re-running full HDBSCAN. This mirrors the existing incremental UMAP pattern (`_process_reducer_incremental`).

## Configuration

### Environment Variables (defaults)

| Variable | Default | Description |
|----------|---------|-------------|
| `TOPIC_MODE` | `bottom_up` | `bottom_up` or `top_down` |
| `CLUSTERING_METHOD` | `kmeans` | `kmeans` or `hdbscan` |
| `PARSER_VISION_EMBEDS` | `false` | Enable nomic-embed-vision in parser service |

### Dataset-Level Settings (`dataset.settings` JSON, overrides env vars)

| Setting | Default | Description |
|---------|---------|-------------|
| `topic_mode` | `bottom_up` | `bottom_up` or `top_down` |
| `clustering_method` | `kmeans` | `kmeans` or `hdbscan` |
| `hdbscan_min_cluster_size_pct` | `5` | Min cluster size as % of dataset (floor 5) |
| `hdbscan_min_samples` | `5` | HDBSCAN min_samples parameter |
| `cluster_selection_method` | `eom` | `eom` (Excess of Mass) or `leaf` |
| `topdown_sample_size` | `10` | Items sampled per cluster for LLM labeling |

## Consequences

### Positive
- O(k) LLM calls instead of O(n) for topic extraction — significant cost reduction for large datasets
- Topics placed at actual cluster centers — more visually accurate
- HDBSCAN discovers cluster count automatically and handles non-spherical clusters
- Noise point detection identifies true outliers
- nomic-embed-vision enables image-text cross-modal embedding without captioning
- Fully backward compatible — defaults to existing behavior

### Negative
- HDBSCAN is slower than K-means for very large datasets (mitigated by only running once)
- Noise points get no topic assignment (by design — they're outliers)
- Top-down topics are coarser than bottom-up (one label per cluster vs. three per item)
- nomic-embed-vision requires the parser service running natively on macOS with MPS

### Risks
- HDBSCAN parameter sensitivity: `min_cluster_size` significantly affects cluster count
- Small datasets (<100 items) may produce too few clusters for meaningful topic labels
- Vision embedding model download (~500MB) on first use

## Backward Compatibility

| Aspect | Bottom-up (existing) | Top-down (new) |
|--------|---------------------|----------------|
| Topic source | Per-item LLM extraction | Cluster sampling + LLM |
| Topic embedding | Embedded via text model | Cluster centroid (mean of members) |
| Topic 2D position | UMAP transform of topic embedding | Mean of member 2D coords |
| Topic ranking | By association count | By cluster size |
| DB schema | Same Topic + ReducedTopic tables | Same Topic + ReducedTopic tables |
| Frontend rendering | Same data shape | Same data shape |
| Noise points | N/A (K-means assigns all) | label=-1, no topic |

No database migration required. No frontend changes required.

## Related ADRs
- [ADR-008](adr-008-ai-provider-abstraction.md) — AI provider for LLM cluster labeling
- [ADR-010](adr-010-umap-dimensionality-reduction.md) — UMAP dimensionality reduction
- [ADR-011](adr-011-kmeans-clustering.md) — K-means clustering (extended by this ADR)
- [ADR-019](adr-019-ocr-microservice.md) — Parser service (extended with vision embedding)
