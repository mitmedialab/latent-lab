# ADR-007: Deck.gl + D3.js for Visualization

## Status
Accepted

## Date
2026-02-19

## Context
The core feature of LatentLab is visualizing high-dimensional embedding spaces as interactive 2D/3D scatter plots with tens of thousands of points. Each point may have thumbnails, text previews, and cluster labels. Standard charting libraries (Chart.js, Recharts) cannot handle this scale with acceptable performance. The visualization needs zoom-dependent level-of-detail (show thumbnails at close zoom, dots at far zoom).

## Decision
Use Deck.gl v9 for the primary visualization canvas and D3.js for supplementary primitives:

- **Deck.gl**: GPU-accelerated WebGL rendering via `ScatterplotLayer`, custom `RoundedIconLayer` (texture atlas thumbnails), text preview layers. Layers are created in `useMemo` with careful dependency arrays to prevent stale closures in click/hover handlers.
- **D3.js**: `d3-scale` and `d3-scale-chromatic` for color mapping, `d3-shape` for legend elements. Not used for rendering — only mathematical primitives.
- **rbush-3d**: R-tree spatial index for efficient point lookup on hover/click
- Three click paths: scatterplot dots (`defaultDataLayerProps`), thumbnail icons (`thumbnailLayer`), text previews (`previewsLayer`)
- `previewCutOff` and `searchZoomToLevel` are `useMemo` values dependent on `data.length` for responsive level-of-detail thresholds

## Consequences

### Positive
- Handles 15,000+ points at 60fps via GPU acceleration
- Rich layer composition for multi-modal visualization
- D3 provides battle-tested mathematical primitives
- Spatial indexing enables fast hover/click lookups

### Negative
- WebGL is inherently inaccessible to screen readers
- Complex layer dependency management — stale closure bugs are easy to introduce
- Deck.gl has a steep learning curve
- Any values used in onClick/onHover handlers MUST be in the `useMemo` dependency array

### Risks
- Browser WebGL limits can vary across devices
- Mobile GPU performance may be poor for large datasets

## Related ADRs
- [ADR-016](adr-016-texture-atlas-lapjv-layout.md) — texture atlas for thumbnails
- [ADR-044](adr-044-accessibility-strategy.md) — accessibility limitations of WebGL canvas
