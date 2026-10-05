# Configurable Pipeline Settings — Implementation Spec

## Overview

Make image handling, clustering, and topic labeling fully configurable via the AI Settings Modal on the home screen. Settings are system-level defaults that get snapshotted per-dataset at first processing, ensuring consistency for watched folder incremental updates.

---

## Settings Schema

### 1. Include Images (`include_images: boolean`)

| Option | Behavior |
|--------|----------|
| **No** | Images skipped entirely. No VLM. `[IMAGE]` blocks from PDFs discarded. Standalone image files in folders skipped. |
| **Yes** (default for folders) | Images extracted and processed. Enables settings 2 + 2b. |

**Default:** `true` for folder uploads, `false` for CSV/Sheets.

### 2. Image Embedding Method (`image_embedding_method: "caption" | "vision"`)

Only visible when `include_images = true`.

| Option | Behavior |
|--------|----------|
| **Caption + Text Embed** (default) | VLM describes image → caption embedded with text model. Same embedding space guaranteed. |
| **Vision Model Embed** | Direct vision embedding. Paired: nomic-text → nomic-vision. **Blocked** when embedding provider = OpenAI (no vision pair exists). |

Additional fields:
- `vlm_model: string` — User picks captioning VLM (e.g., `llama3.2-vision`, `gpt-4o`). Dropdown populated from Ollama `/api/tags` (filter vision-capable) + OpenAI vision models.
- VLMs run via **MLX on the parser server** (native macOS process, not Docker). This is required because Docker containers cannot access MLX/Metal GPU.

### 2b. Context-Enriched Captions (`context_enriched_captions: boolean`)

Only visible when `image_embedding_method = "caption"`.

| Option | Behavior |
|--------|----------|
| **On** (default) | Caption enriched with source document context before embedding. |
| **Off** | Raw VLM caption used as-is for embedding. |

**How it works:**
1. VLM generates raw caption → stored in `objects.text` as today
2. LLM enrichment call with structured prompt:
   - Input: raw caption, source document title, nearby text chunks (from sister items sharing same `sister_index`)
   - Output: context-aware description
3. Enriched caption stored in new column `objects.enriched_caption`
4. **Enriched caption is what gets embedded** (when enabled)
5. Raw caption preserved for display/debugging

**Structured prompt template:**
```
You are describing an image extracted from a document for semantic search indexing.

Document title: {title}
Document context (surrounding text): {nearby_text_chunks[:1000]}

Raw image description: {raw_caption}

Write a concise description (1-3 sentences) of this image that incorporates the document context.
Focus on what the image represents in the context of the document's subject matter.
Do not speculate beyond what the raw description and context provide.
```

**Cost:** O(image_count) LLM calls. Short prompt + short response. Minimal cost relative to benefit.

### 3. Clustering Methods (`clustering_methods: string[]`)

Multi-select checkboxes. At least one must be selected.

| Option | Default | Sub-clustering |
|--------|---------|----------------|
| **HDBSCAN** | Checked | Hierarchical (multiple levels based on dataset size) |
| **K-Means** | Unchecked | Single level only |

**Both run on 2D visualization UMAP output.** No separate clustering UMAP.

**K-Means k selection:** Auto-determined via silhouette score (default), with user override field (`kmeans_k: "auto" | int`).

**HDBSCAN parameters** (collapsed "Advanced" section):
- `hdbscan_min_cluster_size_pct`: 5 (default)
- `hdbscan_min_samples`: 5 (default)
- `cluster_selection_method`: "eom" (default)

### 4. Topic Labeling Methods (`topic_methods: string[]`)

Multi-select checkboxes.

| Option | Default | Behavior |
|--------|---------|----------|
| **Top-Down** | Checked | Cluster → sample → LLM label. Hierarchical for HDBSCAN, single-level for K-Means. Runs per selected clustering method. |
| **Bottom-Up** | Unchecked | Per-item LLM → aggregate → topic tree. Fully independent of clusters. |

**Warning when both selected:** "Running both methods increases processing time. For most use cases, Top-Down alone is recommended."

---

## Hierarchical Top-Down (HDBSCAN Only)

### Depth Calculation

```
depth = min(4, max(1, floor(log10(n))))
```

| Dataset Size | Depth | Levels |
|-------------|-------|--------|
| < 100 | 1 | Top-level clusters only |
| 100–999 | 2 | Top + sub-clusters |
| 1,000–9,999 | 3 | Top + sub + sub-sub |
| 10,000+ | 4 (cap) | Four levels max |

Configurable override: `topdown_hierarchy_depth: "auto" | int`

### Sub-Clustering Rules

- Only clusters with > `topdown_min_subcluster_size` items (default: 20) get sub-clustered
- Sub-clustering always uses HDBSCAN (not K-Means)
- K-Means is single-level only — no hierarchical decomposition
- Each level generates independent labels via LLM sampling

### Frontend Display

- Zoom-linked: zoomed out → top-level labels, zoomed in → sub-level labels
- Same pattern as existing bottom-up topic labels at different zoom thresholds
- Zoom thresholds computed from hierarchy depth and data density

---

## Settings Persistence

### System Settings (defaults)

Stored in `system_settings.settings` JSON. Set via AI Settings Modal.

### Per-Dataset Snapshot

At **first processing**, all active settings are snapshotted into `dataset.settings`:

```json
{
  "include_images": true,
  "image_embedding_method": "caption",
  "vlm_model": "llama3.2-vision",
  "context_enriched_captions": true,
  "clustering_methods": ["hdbscan"],
  "clustering_input": "umap_reduced",
  "topic_methods": ["top_down"],
  "kmeans_k": "auto",
  "hdbscan_min_cluster_size_pct": 5,
  "hdbscan_min_samples": 5,
  "cluster_selection_method": "eom",
  "topdown_sample_size": 10,
  "topdown_hierarchy_depth": "auto",
  "topdown_min_subcluster_size": 20,
  "rerun_umap_on_new_files": false
}
```

**Incremental updates (watched folders):** Always read from `dataset.settings`, not system settings. Ensures consistency.

**Changing settings for existing dataset:** Show "Reprocess" button. User explicitly triggers reprocessing with new settings.

### Settings Hierarchy (read order)

1. `dataset.settings` (highest priority — set at first processing or user override)
2. `system_settings.settings` (system defaults from AI Settings Modal)
3. Environment variables (fallback for Docker/cloud deployments)

---

## Database Schema Changes

### Migration 1: Separate Clustering Columns

```sql
-- objects table
ALTER TABLE objects ADD COLUMN hdbscan_cluster INTEGER;
-- kmeans_cluster already exists

-- reduced_objects table
ALTER TABLE reduced_objects ADD COLUMN hdbscan_cluster INTEGER;
ALTER TABLE reduced_objects ADD COLUMN hdbscan_cluster_topic VARCHAR;
ALTER TABLE reduced_objects ADD COLUMN kmeans_cluster_topic VARCHAR;
```

Migrate existing data:
- Read `dataset.settings.clustering_method` (or env var) for each dataset
- If was "hdbscan": copy `kmeans_cluster` → `hdbscan_cluster`, `cluster_topic` → `hdbscan_cluster_topic`
- If was "kmeans": copy `cluster_topic` → `kmeans_cluster_topic`
- Keep `cluster_topic` and `kmeans_cluster` columns for backward compatibility during transition

### Migration 2: Enriched Caption Column

```sql
ALTER TABLE objects ADD COLUMN enriched_caption TEXT;
```

### Migration 3: Cluster Labels Table (Hierarchical)

```sql
CREATE TABLE cluster_labels (
    id SERIAL PRIMARY KEY,
    dataset_id INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    clustering_method VARCHAR(20) NOT NULL,  -- 'hdbscan' | 'kmeans'
    hierarchy_level INTEGER NOT NULL DEFAULT 0,  -- 0=top, 1=sub, 2=sub-sub
    cluster_id INTEGER NOT NULL,
    parent_label_id INTEGER REFERENCES cluster_labels(id) ON DELETE CASCADE,
    label VARCHAR(255) NOT NULL,
    member_count INTEGER,
    centroid_x FLOAT,
    centroid_y FLOAT,
    centroid_embedding JSON,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_cluster_labels_lookup
    ON cluster_labels(dataset_id, clustering_method, hierarchy_level);
```

### Migration 4: Update Dataset Settings Column

No schema change needed — `dataset.settings` is already a JSON column. Just standardize the keys above.

---

## Unified Processing Pipeline

```
 1. INITIALIZING
    └── Snapshot system settings → dataset.settings (if first run)

 2. DOWNLOADING_DATA

 3. CREATING_DATE_PARSER

 4. CONVERTING_DATA
    ├── if include_images=false → skip [IMAGE] blocks + image files
    ├── if image_method=caption → VLM captions images (MLX on parser server)
    │   └── if context_enriched=true → LLM enriches captions with doc context
    │       └── enriched caption stored in objects.enriched_caption
    └── if image_method=vision → mark items for vision embedding

 5. GENERATING_EMBEDDINGS
    ├── text items → text embedding model
    ├── caption images (enriched=true) → text embedding model on enriched_caption
    ├── caption images (enriched=false) → text embedding model on raw caption
    └── vision images → vision embedding model (parser /embed-image-batch)

 6. STORING_DATA (objects to DB)

 7. CREATING_REDUCER (UMAP 2D, metric=cosine)

 8. CLUSTERING (on 2D UMAP output)
    ├── if "hdbscan" in clustering_methods:
    │   ├── run HDBSCAN → write objects.hdbscan_cluster
    │   └── hierarchical sub-clustering (depth from dataset size)
    │       └── each level stored in cluster_labels table
    └── if "kmeans" in clustering_methods:
        ├── determine k via silhouette score (or user override)
        └── run K-Means → write objects.kmeans_cluster

 9. TOPIC_LABELING
    ├── if "top_down" in topic_methods:
    │   ├── for each clustering method:
    │   │   └── for each hierarchy level:
    │   │       └── sample cluster representatives → LLM label → cluster_labels table
    │   └── write cluster topic to reduced_objects (hdbscan_cluster_topic / kmeans_cluster_topic)
    └── if "bottom_up" in topic_methods:
        ├── per-item LLM topic extraction O(n)
        └── aggregate → embed → store in topics table (independent of clusters)

10. GENERATING_THUMBNAILS

11. FINALIZING
```

---

## Frontend Changes

### AI Settings Modal (Home Screen)

```
┌─────────────────────────────────────────────────┐
│  AI Settings                                     │
├─────────────────────────────────────────────────┤
│                                                   │
│  Chat Provider:    [Local] [OpenAI] [Anthropic]  │
│  Chat Model:       [llama3.2 ▾]                  │
│                                                   │
│  Embedding Provider: [Local] [OpenAI]            │
│  Embedding Model:    [nomic-embed-text ▾]        │
│                                                   │
│  ── Images ──────────────────────────────────    │
│  Include Images:     [Yes] [No]                  │
│                                                   │
│  Image Embedding:    (●) Caption + Text Embed    │
│                      ( ) Vision Model Embed      │
│                                                   │
│  VLM Model:          [llama3.2-vision ▾]         │
│  Context-Enriched Captions: [✓]                  │
│                                                   │
│  ── Clustering ──────────────────────────────    │
│  Methods:  [✓] HDBSCAN    [  ] K-Means          │
│  K-Means k: [auto ▾]                            │
│                                                   │
│  ── Topic Labeling ──────────────────────────    │
│  Methods:  [✓] Top-Down   [  ] Bottom-Up        │
│  ⚠ Both methods increases processing time        │
│                                                   │
│  ▸ Advanced                                      │
│    HDBSCAN min cluster %: [5]                    │
│    Hierarchy depth: [auto]                       │
│    Min sub-cluster size: [20]                    │
│                                                   │
└─────────────────────────────────────────────────┘
```

Conditional visibility:
- Image Embedding, VLM Model, Context-Enriched → only when Include Images = Yes
- VLM Model, Context-Enriched → only when method = Caption
- Vision Model Embed → disabled/greyed with tooltip when embedding provider = OpenAI
- K-Means k → only when K-Means checked
- Warning → only when both topic methods checked

### Settings Panel (Gear Icon, Visualization View)

```
┌──────────────────────────────────┐
│  Display Settings                 │
├──────────────────────────────────┤
│                                    │
│  Color by:                         │
│    (●) Group                       │
│    ( ) HDBSCAN Clusters            │   ← only if computed
│    ( ) K-Means Clusters            │   ← only if computed
│                                    │
│  Show Bottom-Up Topics: [  ]       │   ← only if computed
│  Show Thumbnails: [✓]             │
│  Auto Summarization: [✓]          │
│                                    │
│  ── Live Folder ─────────────     │
│  Full UMAP retrain: [  ]          │
│  [Rerun UMAP]  [Reprocess]        │
│                                    │
└──────────────────────────────────┘
```

- "HDBSCAN Clusters" / "K-Means Clusters" only appear if that method was run for this dataset
- When a clustering view is active, labels come from `cluster_labels` table (zoom-linked hierarchy for HDBSCAN)
- "Show Bottom-Up Topics" is an independent overlay toggle
- "Reprocess" button triggers full reprocessing with current settings (new)

### Visualization Component

- `useClusteringMethod: "group" | "hdbscan" | "kmeans"` replaces current `useClustering`/`useClusterTopic` booleans
- Color mapping reads from the appropriate column (`hdbscan_cluster` or `kmeans_cluster` or `group`)
- Label rendering reads from `cluster_labels` table, filtered by `hierarchy_level` based on current zoom
- Bottom-up topics render as independent overlay (existing TopicsLayer behavior)

---

## API Changes

### System Settings

```
GET  /system-settings  → add new fields to response
PATCH /system-settings → accept new fields
```

### Dataset Settings

```
GET   /dataset/{id}/settings → returns snapshotted settings
PATCH /dataset/{id}/settings → update per-dataset overrides
POST  /dataset/{id}/reprocess → trigger reprocessing with current settings (new)
```

### Cluster Labels

```
GET /dataset/{id}/cluster-labels?method=hdbscan&level=0
    → returns labels for given method and hierarchy level
GET /dataset/{id}/cluster-labels?method=hdbscan
    → returns all levels (for zoom-linked display)
```

### Reduced Objects

Existing `GET /dataset/{id}/reduced-objects` response updated to include:
```json
{
  "hdbscan_cluster": 3,
  "kmeans_cluster": 1,
  "hdbscan_cluster_topic": "word embeddings",
  "kmeans_cluster_topic": "neural language models"
}
```

---

## Deployment Considerations

### Electron App (Primary Focus)

- All models run locally. Ollama for embeddings/chat, MLX for VLMs on parser server.
- VLM dropdown populated from locally available models.
- Vision embed only available with nomic models.
- Settings stored in local PostgreSQL.

### Docker Dev

- Same as Electron but services in containers.
- Parser server runs natively (not Docker) for MLX access.
- Ollama container has its own model set.
- Settings via DB or env vars.

### Cloud

- OpenAI/Azure available for embeddings and chat.
- Vision embed blocked for OpenAI (no pair model).
- Caption method works with any provider (VLM = gpt-4o for captioning, embed with ada-002).
- No MLX — VLM captioning uses API-based vision models (gpt-4o, etc.).

---

## Implementation Phases

### Phase 1: DB Schema + Settings Foundation (Backend)
1. Alembic migration: `hdbscan_cluster` on objects + reduced_objects
2. Alembic migration: `hdbscan_cluster_topic`, `kmeans_cluster_topic` on reduced_objects
3. Alembic migration: `enriched_caption` on objects
4. Alembic migration: `cluster_labels` table
5. Update `shared/database/models.py` with new columns/table
6. Data migration: move existing `cluster_topic` → appropriate new column
7. Update system settings schema (add new fields with defaults)
8. Implement settings snapshot logic in `dataset_processor.py`
9. Update `database.py` utility functions for new columns

### Phase 2: Clustering Separation (Backend)
1. Fix HDBSCAN to run on 2D UMAP output (not high-dim)
2. Update `clustering.py` to run both methods when configured
3. Implement silhouette score for K-Means k selection
4. Write to separate columns (`hdbscan_cluster` vs `kmeans_cluster`)
5. Update UMAP rerun flow to re-cluster with both methods
6. Update reduced_objects API response with new columns

### Phase 3: Hierarchical Top-Down (Backend)
1. Implement recursive HDBSCAN sub-clustering
2. Implement depth calculation from dataset size
3. Store labels in `cluster_labels` table per hierarchy level
4. Update top-down topic extraction for multi-level
5. Create cluster-labels API endpoint
6. Wire into unified pipeline

### Phase 4: Image Settings (Backend)
1. Add `include_images` gate in `data.py`
2. Ensure caption path works (VLM caption → text embed)
3. Implement context-enrichment LLM step
4. Store enriched caption in `objects.enriched_caption`
5. Route embedding to enriched caption when enabled
6. Keep vision embedding path as alternative
7. Block OpenAI + vision embed combination
8. Add VLM model selection plumbing

### Phase 5: Frontend — AI Settings Modal
1. Add all new controls with conditional visibility
2. Add validation (OpenAI + vision blocked, both-methods warning)
3. Wire to `PATCH /system-settings`
4. Test all toggle combinations

### Phase 6: Frontend — Visualization Settings + Display
1. Update settings panel with dynamic clustering view options
2. Update color mapping for `hdbscan_cluster` / `kmeans_cluster`
3. Implement zoom-linked hierarchy label rendering
4. Add bottom-up topics overlay toggle
5. Update Zustand store (`useClusteringMethod` replaces booleans)
6. Add "Reprocess" button to settings panel

### Phase 7: Integration + Polish
1. End-to-end testing: all setting combinations
2. Watched folder incremental updates with snapshotted settings
3. Electron app testing (MLX VLM, local models)
4. Backward compatibility for existing datasets
5. Settings migration for datasets processed before this change
