# Latent Manipulation — Implementation Spec

## Overview

Add concept-based embedding manipulation to Latent Lab. A user (or the system, at upload time) defines a **concept** — a direction in embedding space derived from real dataset items. For each concept, the processing pipeline produces a **bundle of amplified projections** at multiple amplification factors `k ∈ {-1, 0, 2, 5}` (configurable), each with its own UMAP reducer, HDBSCAN clustering, and top-down topic labels. The UI exposes a slider in the Projection Transformations panel (only when Topological Map is active) that interpolates between these precomputed snapshots, letting users smoothly watch the map reorganize as the concept is amplified or attenuated.

This enables a new UI paradigm: instead of a single static 2D projection, datasets become **explorable along user-meaningful latent axes**, with the "original" view as a neutral baseline.

The technique is adapted from the `latent-manipulator` prototype (Sentence-BERT + synthetic GPT exemplars + AlignedUMAP) with two substantive changes for production use:

1. **Real-item-centroid direction** instead of synthetic GPT exemplars. Concept direction = mean of the top-K real dataset items most similar to a concept description. Grounds concepts in the actual data.
2. **Procrustes alignment** of each concept's AlignedUMAP bundle to the base reducer's frame. Eliminates visible jumps when activating a concept or switching between concepts at k=0.

All LLM and embedding calls route through the existing `shared/ai_client/get_ai_client()` using the user's homescreen-configured models — no per-feature model selection.

---

## Algorithm

### 1. Concept direction derivation

Given a concept description (name + one-sentence description):

```
d_description  = embed(description_text)
top_k_items    = nearest_k_objects_by_cosine(d_description, dataset_objects, k=30)
d              = normalize(mean([d_description] + [o.embedding for o in top_k_items]))
```

Store `d` (the unit vector), `description_text`, and the list of exemplar `object_id`s in `concept_projection.direction_vector` and `concept_projection.exemplar_spec` for reproducibility.

**Why not contrastive?** v1 intentionally uses centroid-only to mirror latent-manipulator's proven technique and keep LLM costs minimal. A contrastive variant (`mean(high) - mean(low)` via LLM classification) is tracked as a Phase 4 enhancement.

### 2. Amplification

For each `k` in the configured k-set:

```
E_k = E + k · (E · d) · d        # E is the (N, D) matrix of original embeddings
```

No renormalization. `k=0 → E_0 = E` (identical to base embeddings, but passed through AlignedUMAP separately; see §3).

### 3. AlignedUMAP

Fit `umap.AlignedUMAP(metric="cosine", random_state=<seed>)` over the list `[E_k for k in sorted(k_values)]` using identity relations (point `i` in slice `k_a` ↔ point `i` in slice `k_b`). This produces one 2D embedding per slice, all sharing a coordinate frame.

### 4. Procrustes alignment to base reducer

Rigid+scale transform via SVD-based orthogonal Procrustes:

```
base_coords_2d   = [base_reducer reduced_objects for this dataset]
k0_slice_2d      = aligned_coords[index_of_k_equal_0]
R, s, t          = procrustes_solve(k0_slice_2d, base_coords_2d)
aligned_coords'  = [s · (slice_coords @ R) + t for slice_coords in aligned_coords]
```

Apply the same `(R, s, t)` to every slice. Persist `(R, s, t)` on `concept_projection.procrustes_transform` JSON for reproducibility.

### 5. Per-slice clustering and labeling

For each k-slice: run HDBSCAN on the 2D (Procrustes-aligned) coordinates using the dataset's configured HDBSCAN parameters, then run top-down topic labeling on the resulting clusters. Hierarchical sub-clustering is not required for v1 — variants use single-level top-down labels to contain LLM cost. (Hierarchy support is a Phase 4 enhancement.)

### 6. Persistence

Each k-slice gets its own `reducer` row, its own set of `reduced_object` rows, and its own `cluster_label` rows. The `concept_projection_variant` row ties `(concept_projection_id, k, reducer_id)` together.

---

## Settings Schema

### Homescreen / SystemSettings (new fields)

| Key | Type | Default | Notes |
|-----|------|---------|-------|
| `concept_seeding_enabled` | bool | `false` | When true, auto-propose concepts at dataset upload |
| `concept_seeding_count` | int | `3` | How many concepts to auto-seed (cap: 5) |
| `concept_k_values` | float[] | `[-1, 0, 2, 5]` | k values to compute per concept. Must include 0 |
| `concept_exemplar_count` | int | `30` | How many real items to average for direction |

Exposed in the AI Settings Modal under a new "Concept Seeding" section.

### Per-Dataset Snapshot

On first processing, these settings are snapshotted into `dataset.settings` alongside existing pipeline settings. Existing snapshot mechanism in `dataset_processor.py:307–315` handles this without modification once `get_pipeline_settings()` includes the new keys.

Concept-creation for an existing dataset reads from `dataset.settings` (snapshot), not current homescreen settings, ensuring reproducibility.

---

## Strict Model-Match Enforcement

Concept creation is **blocked** if the user's current homescreen `EMBEDDING_MODEL` does not match `dataset.settings.embedding_model`. The check lives in `concepts.py` and raises `ConceptModelMismatchError` with a message like:

```
Cannot create concept for dataset "X".
Dataset was processed with embedding model 'text-embedding-ada-002'
but current homescreen setting is 'nomic-embed-text'.
Switch your homescreen embedding model back, or reprocess the dataset.
```

The API returns 409 Conflict with this message. No silent fallback. This is non-negotiable per user direction — embeddings from different models are not commensurable and silently using the wrong one would produce meaningless concept directions.

---

## Database Schema

### New tables

```sql
CREATE TABLE concept_projection (
    id SERIAL PRIMARY KEY,
    dataset_id INTEGER NOT NULL REFERENCES dataset(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    direction_vector JSON NOT NULL,           -- unit vector, float[]
    exemplar_spec JSON NOT NULL,              -- {mode, description, top_k, object_ids}
    procrustes_transform JSON,                -- {R: float[2][2], s: float, t: float[2]}
    source VARCHAR(32) NOT NULL,              -- "auto_seeded" | "user_defined"
    status VARCHAR(32) NOT NULL,              -- "pending" | "processing" | "ready" | "failed"
    error_message TEXT,
    embedding_model VARCHAR(128) NOT NULL,    -- snapshot of model used at creation
    created_at TIMESTAMP DEFAULT NOW(),
    created_by VARCHAR(255),
    UNIQUE (dataset_id, name)
);
CREATE INDEX idx_concept_projection_dataset ON concept_projection(dataset_id);

CREATE TABLE concept_projection_variant (
    id SERIAL PRIMARY KEY,
    concept_projection_id INTEGER NOT NULL REFERENCES concept_projection(id) ON DELETE CASCADE,
    k FLOAT NOT NULL,
    reducer_id INTEGER NOT NULL REFERENCES reducer(id) ON DELETE CASCADE,
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE (concept_projection_id, k)
);
CREATE INDEX idx_concept_variant_reducer ON concept_projection_variant(reducer_id);
```

### Column additions

```sql
-- reducer table: tag variant reducers with their provenance
ALTER TABLE reducer ADD COLUMN projection_variant_metadata JSON;
-- shape: null for base reducer, or {concept_projection_id: int, k: float}

-- cluster_label table: scope labels to a specific reducer (variant)
ALTER TABLE cluster_label ADD COLUMN reducer_id INTEGER REFERENCES reducer(id) ON DELETE CASCADE;
-- existing rows remain NULL → implicitly scoped to the dataset's primary reducer
```

### Backfill

No data backfill needed at migration time. Existing cluster_label rows with `reducer_id = NULL` continue to resolve as "primary reducer labels" via the read-side query (see §API).

### Migration

Single Alembic file `d1e2f3a4b5c6_add_concept_projection.py`, `Revises: c3d4e5f6a7b8`. Idempotent pattern matching `c3d4e5f6a7b8_add_configurable_pipeline_columns.py` (`_column_exists`, `_table_exists` helpers).

---

## Processing Flow

### Concept projection job

Triggered on-demand (user-defined concept) or auto-queued (auto-seed at upload). Runs as a background job with WebSocket progress updates on the existing channel.

```
CONCEPT_JOB_STEPS = [
    "VALIDATING",               # model-match check, exemplar availability
    "DERIVING_DIRECTION",       # embed description, find top-K items, compute direction
    "AMPLIFYING_EMBEDDINGS",    # compute E_k for each k
    "FITTING_ALIGNED_UMAP",     # AlignedUMAP across all k slices
    "PROCRUSTES_ALIGNING",      # align to base reducer frame
    "PERSISTING_REDUCERS",      # pickle + save each slice's UMAP; create reducer rows
    "CLUSTERING_VARIANTS",      # HDBSCAN per slice
    "LABELING_CLUSTERS",        # top-down LLM labels per cluster per slice
    "FINALIZING",               # mark concept_projection.status = "ready"
]
```

Files to add:
- `processing_server/utils/concepts.py` — direction derivation, model-match check, Procrustes solver
- `processing_server/jobs/concept_projection_job.py` — the orchestrator

Reuses existing:
- `processing_server/utils/clustering.py:run_hdbscan_clustering`
- `processing_server/utils/topics_topdown.py:extract_topics_topdown`
- `processing_server/utils/reducer.py:save_reducer`
- `shared/ai_client/get_ai_client()` (all LLM + embedding calls)

### Auto-seed at dataset upload

New optional pipeline step inserted **after FINALIZING** of base dataset processing (non-blocking — the dataset becomes viewable before concepts are ready):

```
# Executed only if dataset.settings.concept_seeding_enabled
SEEDING_STEPS = [
    "SAMPLING_ITEMS",           # stratified sample ~80 items across existing clusters
    "PROPOSING_CONCEPTS",       # LLM call: propose N orthogonal re-slicing axes
    "QUEUING_CONCEPT_JOBS",     # create concept_projection rows (status=pending), enqueue
]
```

**Concept proposal prompt** (via the user's configured chat model):

```
A user uploaded a dataset. Below are item samples and the discovered topics.
Topics describe the primary "what" axis of the data.

Propose {N} additional latent axes — orthogonal re-slicings a curious user might want
to explore. Examples of such axes:
  - methodology vs. substance
  - tone or register
  - temporal framing
  - abstraction level
  - audience
  - normative vs. descriptive

For each axis, return JSON:
{
  "name": "<2-4 words>",
  "description": "<one sentence, what varying this axis would reveal>"
}

Samples:
{sampled_items}

Existing topics:
{existing_topic_labels}

Return a JSON array of exactly {N} objects.
```

Response is parsed and N `concept_projection` rows are inserted with `source="auto_seeded"`, `status="pending"`, then each is enqueued for the concept projection job above.

---

## API Surface

### New endpoints

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/dataset/{id}/concepts` | List all concepts for a dataset with status |
| `POST` | `/dataset/{id}/concepts` | Create a user-defined concept. Body: `{name, description, k_values?}`. Returns 409 on model mismatch. |
| `DELETE` | `/dataset/{id}/concepts/{concept_id}` | Delete concept + variants + reducers (cascade) |
| `GET` | `/dataset/{id}/concepts/{concept_id}/variants` | List `(k, reducer_id)` pairs for the concept |
| `GET` | `/dataset/{id}/concepts/{concept_id}/progress` | Current job status + step |

### Modified endpoints (additive, backward-compatible)

| Method | Path | Change |
|--------|------|--------|
| `GET` | `/dataset/{id}/data` | Accept optional `?reducer_id=N`. Default = primary reducer (today's behavior). |
| `GET` | `/dataset/{id}/cluster-labels` | Accept optional `?reducer_id=N`. Query resolves: `reducer_id IS NULL OR reducer_id = ?`. Default = primary. |

### Progress / WebSocket

Concept projection jobs emit progress on the existing WebSocket channel with `{type: "concept_progress", concept_id, step, step_index, total_steps, status}`. Client routes this through the existing progress-handler plumbing.

---

## Client Surface

### New Zustand store: `useLatentManipulationStore`

```typescript
interface LatentManipulationState {
  activeConceptId: number | null;
  kValue: number;                                // continuous, interpolated
  availableConcepts: ConceptProjection[];
  variantData: Map<number /*reducer_id*/, {data: Data[], clusterLabels: ClusterLabel[]}>;
  status: 'idle' | 'loading_variants' | 'interpolating';

  setActiveConcept: (conceptId: number | null) => Promise<void>;  // triggers preload of all k-variants
  setKValue: (k: number) => void;                                 // slider change
  refreshConcepts: (datasetId: number) => Promise<void>;
}
```

On `setActiveConcept`: fetch all variants' `data` and `cluster-labels` in parallel (N_variants × 2 requests), populate `variantData`, then allow the slider to interact.

On `setKValue`: pure client-side interpolation (no fetch). Find bracketing snapshots (two reducer_ids with the nearest enclosing k values), compute `t = (k - k_low) / (k_high - k_low)`, linearly interpolate 2D coords point-by-point. Crossfade cluster labels using `1 - t` and `t` opacities.

Interpolation helpers ported from `latent-manipulator/app/static/js/app.js`:
- `findInterpolationParams()` → `client/src/components/Visualization/utils/conceptInterpolation.ts`
- `interpolateCoordinates()` → same file
- Label crossfade → extend `computeSubClusterAssignments`/existing topic-fade patterns

### New component: `LatentManipulation`

Lives at `client/src/components/LatentManipulation/index.tsx`. Rendered inside `ProjectionTransform/index.tsx`, conditional on `displayMode === TOPOLOGICAL_MAP`. Same conditional-visibility pattern as the existing `SemanticAxes` sibling.

Layout:

```
┌────────────────────────────────────────────┐
│ ── Concept Manipulation ─────────────────  │
│                                             │
│  Concept: [Research Methods       ▾]       │
│           └─ Methodology vs. substance     │
│                                             │
│  Amplification: [-1]━━━━●━━━━━━[5]         │
│                  k = 0.0 (neutral)          │
│                                             │
│  [ Reset to 0 ]  [ Deactivate ]             │
│                                             │
│  [ + Define new concept... ]                │
│                                             │
│  ─ Pending ────────────────                 │
│  • "Temporal framing"     ⏳ labeling…     │
└────────────────────────────────────────────┘
```

Dropdown shows ready concepts; pending/failed concepts are listed below with status. "Define new concept" opens a modal (pattern: `AiSettingsModal`) with fields for name + description and a preview of nearest-K items after the user has entered a description.

### Wiring into `Visualization/index.tsx`

Minimal change: when `activeConceptId` is set and `variantData` has the bracketing variants loaded, the data passed to existing scatterplot/topic layers comes from the interpolator instead of the base-reducer fetch. Existing `useMemo` chain auto-invalidates on the new data array. No rewrite of layer logic.

### Homescreen toggle

Add a "Concept Seeding" block to `AiSettingsModal`:

```
┌───────────────────────────────────────────┐
│ ── Concept Seeding ───────────────────    │
│                                            │
│  Auto-seed concepts at upload: [  ]       │
│                                            │
│  Number of concepts:  [ 3 ]               │  ← shown when enabled
│                                            │
└───────────────────────────────────────────┘
```

---

## Configuration Defaults Summary

| Setting | Default | Where |
|---------|---------|-------|
| `concept_seeding_enabled` | `false` | SystemSettings → dataset.settings snapshot |
| `concept_seeding_count` | `3` | SystemSettings → dataset.settings snapshot |
| `concept_k_values` | `[-1, 0, 2, 5]` | SystemSettings → per-concept override allowed |
| `concept_exemplar_count` | `30` | SystemSettings |
| Auto-seeded concepts cap | `5` | hardcoded max |
| Top-down labeling | already default | unchanged |

---

## Test Plan

This section is the acceptance criteria for the feature. Tests should be added as automated where practical and as documented manual golden paths otherwise (no test suite exists for the repo today per CLAUDE.md, so the manual golden paths will be the primary gate).

### Unit tests (new — pytest-based, added alongside the new modules)

**`processing_server/utils/concepts.py`**

1. `derive_direction`: given synthetic embeddings + a concept description whose nearest items form a known centroid, returns the expected unit vector (±epsilon).
2. `derive_direction`: result is unit-norm (‖d‖ ≈ 1).
3. `check_model_match`: raises `ConceptModelMismatchError` when homescreen model ≠ dataset snapshot model.
4. `check_model_match`: returns cleanly on match.
5. `amplify_embeddings`: `amplify(E, d, k=0)` returns E (bit-identical).
6. `amplify_embeddings`: `amplify(E, d, k=1)` projections along `d` double (sanity of formula).
7. `procrustes_align`: synthetic test where target is a known rotation+scale of source — recovered transform matches within ε.
8. `procrustes_align`: applying recovered transform to source yields target ± ε.

**`processing_server/jobs/concept_projection_job.py`**

9. Full job on a tiny synthetic dataset (N=50, D=16): produces the expected number of reducers, reduced_objects, cluster_labels; all rows linked via `concept_projection_variant`; status transitions `pending → processing → ready`.
10. Job on model mismatch: status transitions to `failed` with a captured error message; no reducers created.
11. Job idempotency: re-running a completed job is a no-op (returns early or replaces cleanly — pick one and document).

### Integration tests (new — use existing docker-compose dev stack)

12. **End-to-end user-defined concept on a real tiny dataset** (~200 items, CSV). Flow:
    a. Upload dataset, let it process.
    b. POST `/dataset/{id}/concepts` with a concept description.
    c. Poll progress until ready (< 3 min target).
    d. GET `/dataset/{id}/concepts/{concept_id}/variants` — assert 4 variants (matching default k-set).
    e. GET `/dataset/{id}/data?reducer_id=<k0_variant>` — assert non-empty, correct shape.
    f. GET `/dataset/{id}/cluster-labels?reducer_id=<k2_variant>` — assert non-empty.
13. **Backward compatibility**: existing dataset with no concepts. GET `/dataset/{id}/data` (no `reducer_id`) returns base reducer data identically to pre-feature behavior. GET `/dataset/{id}/cluster-labels` returns legacy labels (those with `reducer_id IS NULL`).
14. **Model mismatch rejection**: Switch homescreen embedding model after dataset upload, POST a concept, assert 409 with clear error.
15. **Auto-seed off**: `concept_seeding_enabled=false`, upload a dataset, assert zero `concept_projection` rows created.
16. **Auto-seed on**: `concept_seeding_enabled=true, concept_seeding_count=2`, upload a dataset, assert exactly 2 `concept_projection` rows with `source="auto_seeded"`, all transitioning to `ready` within reasonable time.
17. **Delete cascade**: DELETE a concept → variants, reducers, reduced_objects, cluster_labels for those variants all cleaned up. Base reducer and its data untouched.

### Visual / manual golden paths (must be manually verified before shipping)

18. **Smooth slider motion**: On a concept with 4 variants, dragging the slider from -1 to 5 shows points moving smoothly. No teleportation between k=0 and k=2 (AlignedUMAP coherence working).
19. **Smooth concept-activation hand-off**: Activating a concept at k=0 shows points in *approximately* the same positions as the base reducer view. Visible drift is small — no jarring teleport (Procrustes alignment working).
20. **Smooth concept-switching at k=0**: With concept A active at k=0, switching to concept B at k=0, points remain in approximately the same positions (all concepts Procrustes-aligned to base).
21. **Label crossfade**: Cluster labels fade smoothly across the slider rather than popping; old and new labels are both briefly visible at intermediate k.
22. **UI gating**: `LatentManipulation` panel is **not** rendered when display mode is anything other than Topological Map. It disappears/reappears correctly when the mode is toggled.
23. **Auto-seed UX**: With seeding on, after dataset upload, concepts appear as "pending" in the panel and progress to "ready" with visual feedback. Base dataset is fully interactive during this.
24. **Concept creation modal**: Typing a description and clicking "preview" shows nearest-K items from the dataset. Submit queues the job. Panel shows it as pending.
25. **Model mismatch UX**: Attempting to create a concept after switching embedding models shows a clear, actionable error in the UI.
26. **Error recovery**: Killing the processing server mid-job leaves a `processing` row; on restart, that row is either resumed or transitioned to `failed` with a clear message (document which).

### Performance sanity

27. On ~1k items: concept job completes in < 90 seconds (AlignedUMAP + 4 k × HDBSCAN + 4 k × ~15 LLM label calls).
28. On ~10k items: concept job completes in < 10 minutes; UI remains responsive during the job.
29. Client-side slider interaction at 10k items stays > 30 fps during drag.

### Regression sanity

30. Dataset upload with `concept_seeding_enabled=false` shows zero measurable latency increase compared to pre-feature timing. (Sample: measure three upload-to-viewable timings before and after, on a fixed dataset.)
31. All existing pipeline settings (from `spec-configurable-pipeline.md`) continue to function; settings snapshot keys are a strict superset of the previous set.

---

## Risks & Open Questions

- **LLM concept quality.** Auto-proposed concepts may be slop on small or specialized datasets. Mitigation: cap at 3, allow users to delete/reject, review on 3–4 real datasets before enabling by default in any deployment profile.
- **Cost.** Auto-seed × N concepts × K slices × C clusters × LLM calls can add up. Mitigation: cap N, keep v1 single-level (no hierarchical sub-clustering per variant), expose per-concept variant count, ensure toggle defaults off.
- **UMAP non-determinism.** Even with Procrustes alignment to base, k=0 is not pixel-identical to the base reducer. Acceptable per user alignment; surfaced to users in hover/tooltip copy if needed.
- **Live folder updates.** Concept variants are frozen at creation. New points arriving via live-folder processing are not projected through concept variants in v1. Mitigation: document the limitation; Phase 4 adds incremental variant updates via `.transform()` on the nearest k-slice.
- **AlignedUMAP pickling.** Each slice's UMAP is pickled independently (not the full AlignedUMAP container). This is sufficient for v1 because variants are read-only post-creation. If Phase 4 incremental updates need cross-slice re-alignment, re-fit the full bundle.
- **Storage.** Four reducers + four reduced_object sets per concept. At 10k items × 4 k × 768-dim reducer pickle ≈ tens of MB per concept. Worth monitoring; clean up failed jobs.

---

## Phased Implementation

### Phase 1 — Backend plumbing (no user-facing UI)
1. Alembic migration: `concept_projection`, `concept_projection_variant`, `reducer.projection_variant_metadata`, `cluster_label.reducer_id`.
2. SQLAlchemy models + helpers (`get_concepts_for_dataset`, `get_variants_for_concept`, `create_concept_projection`, etc.).
3. `processing_server/utils/concepts.py`: direction derivation, model-match check, Procrustes solver, amplification.
4. `processing_server/jobs/concept_projection_job.py`: AlignedUMAP orchestrator + per-variant clustering + labeling.
5. `shared/ai_client/settings.py`: add `concept_seeding_enabled`, `concept_seeding_count`, `concept_k_values`, `concept_exemplar_count` to `get_pipeline_settings()`.
6. App server endpoints: GET/POST/DELETE concepts, GET variants, GET progress. `reducer_id` query param on `/data` and `/cluster-labels`.
7. Unit tests (#1–#11 above).
8. Integration tests #12–#17.

**Phase 1 exit criteria:** can create a concept via curl, observe progress via curl, and fetch variant data via curl. No UI yet.

### Phase 2 — Client UI (user-defined concepts)
1. `useLatentManipulationStore` Zustand store.
2. `LatentManipulation` component in `ProjectionTransform`, gated on Topological Map mode.
3. Concept creation modal.
4. Variant-aware data fetching (wire `?reducer_id=` into existing API hooks).
5. Client-side coord interpolation (`conceptInterpolation.ts`).
6. Label crossfade.
7. Manual golden paths #18–#25.

**Phase 2 exit criteria:** dogfood on 2–3 real datasets with user-defined concepts. Ship behind an internal flag if needed.

### Phase 3 — Auto-seed at upload
1. LLM concept-proposal step in dataset processor (gated on `dataset.settings.concept_seeding_enabled`).
2. Stratified item sampling utility.
3. Job queueing (non-blocking post-FINALIZING).
4. Homescreen toggle UI.
5. Tests #15, #16, manual golden path #23.

**Phase 3 exit criteria:** auto-seeding works end-to-end, quality is acceptable on 3+ real datasets.

### Phase 4 — Polish / enhancements (future, not scoped for initial ship)
- Contrastive direction method as an alternative.
- Hierarchical sub-clustering within variants.
- Per-point trajectory overlays (the "trails" feature from latent-manipulator).
- Incremental variant updates for live-folder datasets.
- Purity / silhouette metric surfaced per variant; warn on pathological amplification.
- Concept export/import across datasets.
