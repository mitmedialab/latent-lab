# ADR-025: Algorithmic Mirror Ingestion Pipelines

## Status
Accepted

## Date
2026-02-19

## Context
The Algorithmic Mirror brand (ADR-074) builds a map from a person's own data exports from social media platforms (Netflix viewing history, TikTok interactions, YouTube watch history). These platforms provide data in proprietary formats that require specialized parsing and enrichment (e.g., looking up Netflix titles via TMDB API, fetching YouTube video metadata).

## Decision
Implement specialized ingestion pipelines in `processing_server/algorithmic_mirror/`:

- `netflix_pipeline.py` — parses Netflix viewing history exports, enriches with TMDB API metadata (requires `TMDB_API_TOKEN`)
- `tiktok_pipeline.py` — parses TikTok data exports
- `youtube_pipeline.py` — parses YouTube history, enriches with YouTube Data API (requires `YOUTUBE_API_KEY`)
- Pipelines triggered via `algorithmic_preprocessing_pipeline` imported in `parallel_processor.py`
- Optional email notifications via SendGrid (`SENDGRID_API_KEY`) on completion
- Isolated in a separate module to avoid polluting the main processing flow

## Consequences

### Positive
- Clean separation from the generic processing pipeline
- Specialized enrichment per platform (metadata, thumbnails, descriptions)
- Optional — API keys not required for core functionality
- Backs the Algorithmic Mirror brand's single ingest door (ADR-074)

### Negative
- Tightly coupled to platform export formats (fragile if formats change)
- Requires external API keys for enrichment
- Additional maintenance burden for platform-specific code

### Risks
- Platform export format changes can silently break pipelines
- API rate limits on TMDB/YouTube may throttle enrichment

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — processing server service
- [ADR-008](adr-008-ai-provider-abstraction.md) — AI provider for text enrichment
