# ADR-067: Viewport-Based Tiling for Large-Scale Map Loading

## Status
Proposed

## Date
2026-07-21

## Context

Mentor feedback after reviewing the progressive-load-performance work
(streaming, already shipped, and topic-first stream ordering, see
`docs/superpowers/specs/2026-07-21-topic-first-stream-ordering-design.md`)
raised a second, harder question: those two changes make the map's *shape*
appear quickly for datasets in the tens-of-thousands-of-points range this app
currently targets. Neither addresses what happens at much larger scale.
A motivating example: Nomic Atlas (https://atlas.nomic.ai/map/twitter) loads
1M+ points near-instantly using a Google-Maps-style tiling scheme — partition
the 2D plane into a grid, precompute coarse aggregate representations at
low zoom and fine per-point detail at high zoom, and have the client fetch
only the tiles intersecting its current viewport.

This is a materially different question from progressive loading. Streaming
+ topic-first ordering answer "how do we show *all n* points as fast and
shape-faithfully as possible." Tiling answers "how do we avoid ever needing
all n points on the client at once" — the only approach of the three
discussed that removes the O(n) floor on client memory and payload size
entirely, at the cost of a much bigger, independent subsystem.

## Decision (Proposed — not scheduled)

The owner's own assessment, which this ADR agrees with: topic-first ordering is
the better near-term step (small, composable with shipped work, no new
subsystem). Tiling is a larger, independent bet worth designing properly
later — specifically if/when real dataset sizes outgrow what streaming +
topic-first ordering can handle. This ADR exists to capture the shape of
that design now, while the context is fresh, so a future brainstorming pass
doesn't start from zero.

### Sketch of a tiling architecture, if pursued

1. **Tile addressing.** Unlike geographic tiles, embedding-space coordinates
   aren't stable across reprocesses — a UMAP reducer's coordinate range can
   shift whenever the reducer is regenerated. Tile keys would need to be
   `(reducer_id, zoom, tile_x, tile_y)`, not just `(zoom, x, y)`, so a
   reprocess naturally invalidates old tiles by changing `reducer_id` rather
   than needing an explicit cache-bust.
2. **Precomputation.** A new pipeline step, or a lazy-on-first-read step
   mirroring `ensure_stream_order`'s pattern, partitions each reducer's
   `(x, y)` extent into a grid at several zoom levels and assigns each
   `ReducedObject` to a tile per level. Coarse levels would store aggregates
   (count, centroid, maybe a density value for contour seeding) rather than
   every point; the finest level stores real per-point ids for on-demand
   detail fetch.
3. **Storage.** Likely a new `reduced_object_tile` table (`reducer_id`,
   `zoom`, `tile_x`, `tile_y`, aggregate columns, indexed on the composite
   key) rather than object storage — tile payloads here are small structured
   rows, not binary blobs like thumbnails.
4. **Serving.** A new endpoint, e.g.
   `GET /dataset/slug/{slug}/tiles?zoom=&bbox=`, returning the tiles
   intersecting a viewport bbox at a zoom level — the direct analog of a map
   tile server's `/z/x/y` endpoint, adapted to a bbox query since embedding
   space doesn't tile in the neat power-of-two fashion web-mercator does.
5. **Client.** The single flat deck.gl `ScatterplotLayer` fed by the Zustand
   `dataPoints` array would need to become viewport-reactive: refetch tiles
   on debounced pan/zoom changes, merge/evict tiles outside the current view.
   This is the biggest client-side lift — most of today's client (contour
   computation, cluster list, metadata filters, search) assumes it can see
   the *entire* dataset in memory at once; tiling breaks that assumption for
   the map view specifically, while those other views would presumably keep
   requesting full data (or a full-data aggregate) separately.
6. **Live sources.** Push/pull live sources (git, gdrive, tenant push)
   mutate datasets after initial processing. Tile invalidation on incremental
   updates is unsolved here — the `reducer_id`-keyed cache-bust in point 1
   only covers full reprocesses, not incremental adds between reprocesses.
   This alone could be a significant sub-problem on its own.

## Consequences

### Positive (if built)
- The only approach discussed that actually removes the O(n) floor on client
  memory/payload — the stated goal for scaling toward Nomic-Atlas-sized
  datasets.
- Composes naturally with topic-first ordering: coarse-zoom tile aggregates
  could themselves be selected via the same cluster-centroid logic, so even
  a zoomed-out coarse tile shows topic-representative points rather than an
  arbitrary subset.

### Negative / Risks
- Materially larger scope than anything shipped so far in the
  progressive-load line of work: new schema, new pipeline or lazy-backfill
  step, new endpoint, and a restructured client data-fetching model.
- Breaks the "everything reads from one in-memory `dataPoints` array"
  assumption that today's contour/cluster/timeline/search/metadata-filter
  panels all rely on — each would need an explicit decision about whether it
  works off tiles, a separate full-data fetch, or a server-side aggregate.
- Incremental live-source updates need a tile-invalidation story that
  doesn't exist yet; the pattern used for `stream_order` (lazy, idempotent,
  no pipeline changes) does not directly transfer, because tiles are
  spatially indexed rather than simply orderable.
- Not obviously justified at current dataset sizes. This app's typical
  datasets (tens of thousands of points) are comfortably handled by
  streaming + topic-first ordering; the Nomic Atlas comparison point (1M+)
  is roughly one to two orders of magnitude beyond what's been observed
  here.

## Recommendation

Don't build now. Revisit as its own dedicated brainstorming → spec → plan
cycle if/when real dataset sizes approach the point where progressive
loading's per-chunk JSON payload or deck.gl's per-point client-side memory
becomes the bottleneck again — likely somewhere in the low hundreds of
thousands of points, though that threshold should be measured when it
becomes relevant, not assumed now.

## Related ADRs
- [ADR-011](adr-011-kmeans-clustering.md),
  [ADR-046](adr-046-hdbscan-topdown-topics.md) — clustering, whose centroids
  this design would reuse for coarse-tile aggregation.
- `docs/superpowers/specs/2026-07-06-progressive-load-performance-design.md`,
  `docs/superpowers/specs/2026-07-21-topic-first-stream-ordering-design.md`
  — the shipped/in-flight work this proposal deliberately does not
  supersede.
