# ADR-016: Texture Atlas Thumbnails + LapJV Layout

## Status
Accepted

## Date
2026-02-19

## Context
The visualization displays thumbnail previews for data points when zoomed in. Rendering thousands of individual thumbnail images as separate GPU textures would be extremely expensive (one draw call per texture). Additionally, thumbnail positions need to avoid overlap in the 2D/3D space for readability.

## Decision
Two-part approach:

### Texture Atlas
Pack all thumbnails into sprite atlas textures using `processing_server/utils/thumbnail.py`:
- `get_atlas_key()` computes atlas grid coordinates for each thumbnail
- `calculate_atlas_size()` determines optimal atlas dimensions
- Atlas images stored in object storage and served with `Cache-Control: max-age=3600`
- Custom Deck.gl `RoundedIconLayer` renders thumbnails from atlas coordinates

### LapJV Layout
Use the Linear Assignment Problem (Jonker-Volgenant) algorithm for optimal thumbnail placement:
- `app_server/pyproject.toml` depends on `lap==0.5.12`
- Server computes optimal position assignments via `/dataset/{datasetId}/lapjv` endpoint
- Client fetches assignments via `useLapJV.ts` hook (10-minute stale time)
- Minimizes total displacement between data point positions and grid cell assignments

## Consequences

### Positive
- Texture atlas reduces GPU draw calls from thousands to one per atlas
- LapJV produces mathematically optimal, overlap-free layouts
- Cache-friendly — atlas only changes when thumbnails change
- Client-side caching of LapJV results (10-minute stale time)

### Negative
- Atlas must be regenerated when thumbnails change (e.g., live folder updates)
- LapJV is O(n^3) for n points — expensive for very large datasets
- Atlas size grows with dataset size

### Risks
- Very large datasets may exceed GPU texture size limits
- Atlas regeneration during live folder updates causes brief visual inconsistency

## Related ADRs
- [ADR-007](adr-007-deckgl-d3-visualization.md) — Deck.gl rendering
- [ADR-041](adr-041-caching-strategy.md) — atlas caching headers
