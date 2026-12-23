# ADR-041: Caching Strategy

## Status
Accepted

## Date
2026-02-19


> **Status note (December 2026).** This ADR is a point-in-time audit snapshot
> of 2026-02-19 and is kept as written. Since then: the atlas endpoint answers
> `Cache-Control: no-cache` (atlases change on incremental updates; individual
> thumbnails keep `public, max-age=3600`), every JSON response of 1 KB or more
> is gzipped (`app_server/gzip_json.py`), `/metadata` serves a lazy summary and
> `/data` is keyset-paged (see "Map loading pipeline" in `CLAUDE.md`), and the
> parser caches below follow ADR-050. Still absent: Redis or any shared cache,
> ETags, a CDN.

## Context
The application serves visualization data, thumbnails, and search results that benefit from caching. Repeated requests for the same dataset's visualization data, atlas images, or UMAP projections can be expensive without caching.

## Decision
Current caching is ad-hoc across multiple layers:

### Client-side (React Query)
- Global default `staleTime: 60_000` (1 minute) for most queries
- Visualization-specific queries (topic projections, LapJV layouts) use `staleTime: 600_000` (10 minutes)
- `cache: 'no-store'` set in the base `api.ts` fetch wrapper and on some specific requests

### HTTP Response Headers (Backend)
- `Cache-Control: public, max-age=3600` on two endpoints only:
  - `/dataset/{slug}/atlas` — texture atlas images
  - `/dataset/{slug}/thumbnail/{filename}` — individual thumbnails
- All other endpoints: no caching headers

### In-Memory Caches (Processing Server)
- Progress cache: dict caching `/progress/{dataset_id}` responses for 2 seconds
- Parser results cache: OCR parser responses; cleared at the **end of `DOWNLOADING_DATA`** once `data` carries the tokenized text — see ADR-050. Previously held until the dataset finished, contributing to peak memory pressure.
- Parser embeddings cache: pre-computed embeddings (kept through `GENERATING_EMBEDDINGS`, cleared per dataset)
- Tokenizer singleton: loaded once per process lifetime
- Ollama model context lengths: cached after first API lookup

### Cache Busting
- Atlas images use query parameter versioning (`?v=${atlasVersion}`) to invalidate browser cache after live folder updates

### What Is Absent
- No Redis or distributed cache layer
- No ETags or `Last-Modified` / `If-None-Match` headers
- No CDN configuration
- No Next.js Incremental Static Regeneration (ISR)
- No caching on the majority of API endpoints

## Consequences

### Positive
- React Query provides automatic client-side caching with configurable stale times
- Atlas/thumbnail caching reduces image serving load
- In-memory caches avoid repeated computation within processing runs

### Negative
- No distributed cache — each service instance has its own memory cache
- Most API responses are uncached
- No ETags for conditional requests
- No CDN for static assets
- In-memory caches are lost on restart

### Risks
- High traffic on uncached endpoints hits the database directly every time

## Related ADRs
- [ADR-006](adr-006-tanstack-query-server-state.md) — React Query client-side caching
- [ADR-016](adr-016-texture-atlas-lapjv-layout.md) — atlas caching headers
- [ADR-050](adr-050-lazy-file-streaming.md) — parser-results cache lifecycle (cleared at end of `DOWNLOADING_DATA`)
