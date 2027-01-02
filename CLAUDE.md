# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Latent Lab is a platform for analyzing and visualizing high-dimensional datasets using AI-powered embeddings and clustering. It enables users to upload datasets (CSV, Google Sheets, folders), generate embeddings using OpenAI or local models (Ollama), perform semantic search, and visualize data in interactive 2D/3D embedding spaces with automatic clustering and AI-powered insights.

## Architecture

**Multi-Service Microservices Architecture:**

- **Client (Next.js 14)**: React 18 + TypeScript web application with Material-UI, Deck.gl for 3D visualization, D3.js for 2D charts, Zustand for state management, NextAuth for authentication
- **App Server (FastAPI)**: REST API on port 8000 - handles dataset CRUD, file uploads, Google Sheets integration, thumbnail generation, search, JWT authentication
- **Processing Server (Python WebSocket)**: Port 8765 - 12-step dataset processing pipeline, AI embedding generation, topic extraction, clustering, real-time progress updates
- **Database**: PostgreSQL (local via Docker or GCP Cloud SQL) - stores datasets, metadata, embeddings, clusters
- **Storage**: a bundled S3-compatible store (Versity Gateway, local) or Google Cloud Storage - stores uploaded files, thumbnails, embeddings
- **Ollama (Optional)**: Local LLM server on port 11434 - runs chat and embedding models locally

**Key directories:**
- `/client` - Next.js frontend application
- `/app_server` - FastAPI REST API backend
- `/processing_server` - WebSocket server and data processing pipeline
- `/shared` - Shared libraries (AI client abstraction, storage, database, auth)
- `/sql` - Database migrations (Alembic)
- `/electron-app` - Electron desktop wrapper for macOS

## Development Commands

### Environment Setup

```bash
# Generate environment files
make env dev          # Backend development (local PostgreSQL + object store)
make env dev-cloud    # Backend development (cloud PostgreSQL + GCP Storage)
make env client-dev   # Client development

# Configure .env files with required values:
# - AUTH_SECRET (generate: openssl rand -hex 32)
# - OPENAI_API_KEY (or configure Ollama for local models)
```

### Running the Application

```bash
# Backend (choose one)
make run dev          # Development with local storage
make run dev-cloud    # Development with cloud storage
make run local-prod   # Local production build
make run slim         # Slim images: no Ollama, CPU-only torch, API chat/embeddings
make run prod         # Production behind proxy
make run cloud        # Cloud deployment (GCP)

# Client (separate terminal)
cd client && pnpm install  # First time only
make run client-dev        # Start Next.js dev server on http://localhost:3000

# Stop services
make down dev         # Stop specific environment
make down             # Stop all environments

# View logs
make logs dev         # View development logs
```

### Database Management

```bash
make db reset                              # Drop, recreate, and run all migrations (most common)
make db init                              # Initialize database (create if not exists)
make db migrate                           # Apply pending migrations
make db create-migration name=add_users   # Create new Alembic migration

# Remove datasets
docker-compose exec processing-server python remove_dataset.py <dataset_id1> <dataset_id2>
```

### Client Development

```bash
cd client

# Development
pnpm dev              # Start dev server (or use: make run client-dev from root)
pnpm build            # Production build
pnpm type-check       # TypeScript type checking
pnpm lint             # ESLint with auto-fix
pnpm format           # Prettier formatting

# Access points when running:
# Frontend: http://localhost:3000
# Backend API: http://localhost:8000
# WebSocket: ws://localhost:8765
```

## The v2 engine (ADR-068–072)

The v2 engine is an opt-in ingest, serving and analysis substrate that runs
beside the legacy 12-step pipeline (ADR-068–072; start with
`docs/adr/adr-068-redesign-p1-foundations.md`). It is inert by default — a
dataset uses it only when `settings.engine = "v2"` — and changes no legacy
behavior:

- **v2 schema** in `shared/database/v2/` (own DeclarativeBase, import-safe —
  never connects at import): content plane (`source`, `item`, `item_version`,
  `chunk_set`, `chunk`, `metadata_field`), embedding plane (`embedding_space`,
  `chunk_embedding`, `item_embedding` on pgvector), execution plane (`job`,
  `dataset_event`). `dataset_id` columns are plain integers by design (no FK
  into the legacy table).
- **Job queue** in `shared/jobs/` (SKIP LOCKED claim, content-key dedupe =
  checkpointing, dependency gating, backoff, heartbeat leases). Workers are
  OS processes (`processing_server/jobs_worker.py`), started only when
  `LATENTLAB_JOB_WORKERS > 0`.
  Two indexes keep the queue's hot statements off the whole table
  (migration `a5b6c7d8e9f0`): `ix_job_queue_order` (`priority DESC, id`
  where queued) serves the claim, which otherwise checked dependencies for
  every queued row (~95 ms per claim at 100k queued jobs, 0.1 ms with it);
  `ix_job_key` serves `enqueue`'s dedupe lookup, which the partial unique
  index cannot (it leaves `done` out). `tests/test_job_queue_indexes.py`.
- **Event feed** in `shared/events.py` (per-dataset monotonic seq).
- Postgres images are now `pgvector/pgvector:pg15`; the migration enables the
  `vector` extension. Electron/DMG: pgvector is compiled into the bundled
  PostgreSQL 16 by `electron-app/scripts/download-binaries.sh pgsql`, and
  `setup.js` preflights its presence before migrating; a dev machine using
  Postgres.app/Homebrew instead needs `brew install pgvector`.
- **Ingest engine (Phase 2)** in `shared/ingest/` (ADR-069): universal
  content-hash diff (`upsert_batch` — modified/rename/retract/unchanged legs),
  DAG steps parse→chunk→embed→item_embed, `ensure_primary_space` freezing the
  per-dataset embedding model. Invariant: any path that deletes derived rows
  re-enqueues with `force=True` (content keys certify work only while its
  outputs exist). Multi-field items: `ItemDelivery.parts` + the `fields`
  chunking strategy give every unstructured CSV column its own field-tagged
  chunks and embeddings per row; the embed step reuses vectors by chunk
  content hash (sibling-field edits re-embed only the changed column).
- **Opt-in flag**: `dataset.settings.engine = "v2"` (PipelineSettings field)
  routes `POST /upload/sheet` and `POST /create-live-url-dataset` through the
  v2 engine; the legacy poller, watcher dispatch legs, and boot recovery all
  skip such datasets. Dev compose starts one job worker by default.
- **Deployment default (ADR-078, draft)**: `shared/engine_routing.py` is the
  ONE place that decides a new dataset's engine — request `settings.engine`
  > user / tenant AI Settings `engine` > deployment default
  (`default_engine` in the admin AI Settings → `LATENTLAB_DEFAULT_ENGINE` →
  the built-in `v2`; it was `legacy` until the parity phases below closed
  the viewer gaps, `LATENTLAB_DEFAULT_ENGINE=legacy` restores that byte for
  byte, and existing datasets keep the engine stored on their row) —
  gated by the per-door parity table `DOOR_V2_SUPPORT`: the
  default moves `sheet` (CSV / Google Sheets / SDK), `tenant-push` and
  `generate`; `live-folder` (`/create-live-dataset`), and the `folder` source type of
  the live-URL door (`LIVE_SOURCE_V2_SUPPORT`) — both create the same v2
  folder source since ADR-081 phase 4, see the file lane below;
  `live-url` (git, gdrive) is explicit-only (the v2 sync needs an image
  lane on the space for image files and the parser service for scans and
  legacy Office files, and has no author lane); `folder` (the multipart
  upload) and `mirror` have no v2
  lane, stay on legacy with the reason logged, and answer an explicit `v2`
  with a 422 (a user-tier pin is normalised to `legacy` on the row — it used
  to strand a legacy row stamped v2). `upload_sheet` keys the Mirror door on
  its `notes` marker. Every door logs one `engine=… (decided by the … tier)`
  line. The env var is passed to the app-server services by every compose
  file (compose enumerates environment explicitly, defaulting to `v2`). v2
  needs a job worker: every Docker stack starts one (`LATENTLAB_JOB_WORKERS`
  defaults to 1) and Electron forces one. The ADR holds the door × feature
  parity audit and an "Implementation status" section. Viewer
  parity landed in phases on top of it: the search bar projects the query
  with the promoted layout's model (`serving_v2.project_query`), the home
  tile counts v2 items and reads progress from the job table
  (`serving_v2.get_progress`; `progress_percent` never answers 100 while a
  job is queued or running, because the home screen reads 100 as
  "finished" and reloads the list — `tests/test_v2_progress_percent.py`;
  while a top-down build runs the message counts labelled clusters,
  `Labelling · 312/1494 clusters` (`labelling_progress`: the build commits
  each node and stamps the tree size in `params["nodes"]`), instead of
  the one job's `0/1 topic sets` — `tests/test_v2_labelling_progress.py`),
  `/data` rows + the bounds overview carry
  cluster fields from the dataset's cluster topic set
  (`cluster_assignments`, a per-page join) and `/cluster-labels` serves
  that set's nodes; the chat agent's current-dataset tools read v2 through
  `app_server/qa_v2.py` (`V2Docs`, resolved once per session by
  `agentic_qa._v2_docs` via `session.get`, so the stubbed unit tests stay
  on the legacy path); `/append` is a delta batch through the diff engine
  (CSV-backed v2 only) with `topics_assign` joining later items to the
  nearest top-down cluster; `thumbnails_v2` stores wire-id-keyed tiles and
  atlases through the processing server's thumbnail toolkit (seam
  `_backend()`; `skipped` elsewhere; never a failed job; downloads run in
  a thread pool — `THUMBNAIL_WORKERS`, default 10 — and the outcome is
  one INFO line, a process without the toolkit warning once with the
  import error; it runs AFTER the dataset is complete, so
  `GET /dataset/{slug}/atlas` answers `pending: true` while it is queued
  or running and the map's `useAtlas` hook polls with backoff until the
  atlas lands — `tests/test_thumbnails_v2_job.py`); v2 live items
  are dated from frontmatter or mtime (`ingest_v2._event_date_for`); the
  ADR-075 timeline field resolves against `item.metadata`; the Organized
  Grid assigns v2 items by cluster membership
  (`serving_v2.grid_topic_assignment`); `/manipulate` and `/timeseries`
  score keyset-paged item vectors against words embedded in the frozen
  space; `addl` overlays are placed in either direction — a v2 base
  places v2 or legacy overlays with its projection model
  (`serving_v2.overlay_rows`), a legacy base transforms a v2 overlay's
  item vectors with its reducer model (`serving_v2.legacy_overlay_rows`);
  same space required, mismatch skipped loudly; the Convergence Lens and
  the agent's `find_convergence` run on any engine pairing
  (`convergence.load_pair_points`; the artifact key carries a v2 content
  stamp); concept projections run on v2 through
  `shared/analysis/concepts_v2.py` (item vectors by wire id, description
  embedded in the FROZEN space, variants as `concept_variant` projection
  rows keyed to the legacy `Reducer` id the client sees, labels in
  `cluster_label` with wire member ids, served by `/data?reducer_id=` and
  `/cluster-labels?reducer_id=`); synthetic ideas are embedded in the
  frozen space and placed with the promoted projection. The v2 topic
  producer follows the legacy precedence (dataset > AI Settings >
  `TOPIC_MODE` > top-down; `resolve_topic_modes`), and a refit rebuilds
  EVERY selected producer. **The v2 top-down producer has legacy parity**
  (ADR-072 "D9 revised"): the dataset's clustering knobs
  (`clustering_methods`, `hdbscan_*`, `kmeans_k`, `topdown_*`) resolve
  dataset > AI Settings > defaults (`resolve_topdown_settings`); HDBSCAN
  clusters the promoted layout when it is UMAP, else a mid-dim PCA
  (`topdown_cluster_space`), noise joins its nearest cluster, and the
  recursive sub-clustering persists as `topic_node` levels with the
  COARSEST layer at the highest `level` and complete membership on every
  node — `serving_v2` colours and lists `/topics` by that layer
  (`_label_level`) and serves the finer layers as `/cluster-labels`
  hierarchy levels; labels come from the nearest-centroid sample with
  body leads (never the title chunk), boilerplate-stripped titles
  (`title_boilerplate`), the dataset description, the taken labels, and a
  re-prompt before any `unique_label` suffix. The taken labels a prompt
  lists are bounded: the labels drawn beside the node (coarsest layer,
  ancestors, siblings — `_labels_beside`), at most `MAX_PROMPT_LABELS`
  (60, the ones sharing words with the samples first — `prompt_labels`),
  and a re-prompt names the label the answer collided with. Listing every
  label of the build passed an 8k context at ~1,300 nodes: the local
  model's prompt was truncated, each call took minutes and nearly every
  answer was re-prompted. A new v2 layout is UMAP
  where umap-learn is installed unless `projection_method` pins PCA
  (`resolve_projection_method`); UMAP refits keep their Procrustes
  alignment in `params["align"]`. The Settings panel offers the Labelling
  Method toggle only when both producers have labels
  (`Settings/labellingToggle.ts`). Tests:
  `tests/test_topics_top_down_parity.py`,
  `tests/test_topics_quality_regression.py`,
  `tests/test_default_engine.py`, `tests/test_default_engine_doors.py`,
  `tests/test_v2_viewer_parity.py`, `tests/test_topic_mode_resolution.py`.
- **Media embedding lane (ADR-080)**: the embed step embeds the image
  chunks the doors already store (CSV image column, push image, Generate
  image), keyed on the FROZEN space like text. `shared/ingest/media.py`:
  `fetch_media(ref)` (http(s) with `IMAGE_FETCH_TIMEOUT` 30 s /
  `IMAGE_FETCH_MAX_BYTES` 20 MB, `data:` URLs, `storage://<key>`; local
  paths only with `allow_local`; never raises) and
  `space_capabilities(space, settings)` → lane `paired` (a Nomic text
  space marked for the parser's Nomic vision embedder — ADR-081, see the
  file lane below) | `joint` (registry entry
  with a `vision_provider`: CLIP / SigLIP2 — BOTH text and images go
  through `shared/vision_client`, `steps._embed_texts` included, with the
  Nomic prefix) | `native` (Cohere / Gemini
  `supports_multimodal_embedding()`; the image alone, batch API via
  `asyncio.run`) | `caption` (a vision-capable chat model —
  `shared/ai_client/vision_chat.py`, moved from the legacy labeller —
  describes the image; the caption is embedded as text and kept in
  `chunk.chunk_metadata["caption"]`) | `none` (thumbnails only,
  `media_skipped`). `joint` always wins; `image_embedding_method`
  (dataset → AI Settings → env → `caption`) orders native vs caption with
  fallback either way; `include_images=false` skips. Image vectors reuse by
  content hash (`image:<ref>`), every vector of a step passes the ONE
  `_check_signature` gate, a fetch / caption miss is a per-image soft
  failure (`media_failed`, one WARNING) that leaves a text-bearing item
  placed and an image-only item vector-less for `heal_missing_embeddings`;
  a provider error retries the job. `PipelineSettings.image_item_policy`
  (`blend` = the image weighs one text chunk, `image_only` = the image IS
  the item vector; recorded in `ItemEmbedding.method`; MCP copy, AI
  Settings modal, Dataset Details) through the pure
  `steps.aggregate_item_vector`. `ensure_primary_space` stamps
  `modality_coverage`; the embed step appends `image` to an older space
  on its first image vector. The v2 top-down labeller sends sampled items'
  image refs to a vision-capable chat model (`_lead_images`,
  `MAX_LABEL_IMAGES`). Seams: `steps._embed_images`, `_caption_images`,
  `_fetch_media`, `_space_capabilities`, `_dataset_settings`. Tests:
  `tests/test_media_lane.py`, the media block of
  `tests/test_redesign_p2_ingest.py`,
  `tests/test_v2_viewer_parity.py::test_text_query_ranks_an_image_item_in_v2_search`.
- **File lane (ADR-081, phase 1)**: the filescape desktop app creates
  every landscape through `POST /create-live-url-dataset` with
  `source_type="folder"` and an explicit `settings.engine="v2"`, so it runs
  on v2 (the legacy `/upload/folder` and `/create-live-dataset` doors are
  open in its gating but unused by its UI). `ingest_v2._materialize_delivery`
  — shared by the `folder`, `git` and `gdrive` syncs — reads text files as
  before and PDF / DOCX / PPTX / XLSX through
  `processing_server/utils/document_text.py` (pypdfium2 text layer; stdlib
  ZIP + XML for Office; in-process, never the parser service; never
  raises, a miss carries a reason). Every file delivery carries
  `file_metadata`: `group` = MIME type (legacy parity; mapped by
  `shared.live_sources.v2_source_config`, which the door and
  `_ensure_v2_source` share, the latter healing a source row without a
  field map), `folder`, `top_folder`, `extension`, `size_bytes`, `parser`,
  `pages`. Metadata is NOT in the content hash; instead `upsert_batch`'s
  unchanged leg refreshes metadata / title / link when the delivery's
  differ (`BatchResult.refreshed`; no version bump, no jobs — on every
  door). `/reprocess` on a v2 live dataset sends `full_state: true` in the
  `source_sync` payload (the sync token is withheld, the whole source is
  re-read, hashes keep it a no-op) — how a dataset from an older release
  gains its PDFs and metadata. **Parser lane (phase 2)**: with
  `OCR_PARSING=true`, scanned PDFs (`ExtractedDocument.needs_parser`) and
  `.doc` / `.ppt` / `.xls` are delivered as `raw_ref=file://…` items with
  no parts and the file's SHA-256 as content hash (`_raw_delivery`); the
  per-item `parse` job reads them through the parser service
  (`steps._parse_raw` seam → `utils/document_parse.parse_raw_file`, which
  checks the path against the folder allowlist and `GIT_REPOS_PATH` and
  never raises), committing before the call; the text travels to `chunk`
  in the parse job's `result` (`parse_job_id` in the chunk payload — no
  storage prefix), `item_version.parser_id` records provenance. A parser
  miss is a per-item soft failure (`parse_failed`; `chunk` / `embed` skip;
  the item stays active, vector-less, never a failed job) and the full
  re-read retries it via `heal_missing_embeddings` (file sources only).
  Never call the parser from `source_sync`. **Images and tiles (phase
  3)**: an image file is an image item (`_image_delivery`) whose media
  part carries `ContentPart.content_hash` = the file's SHA-256 (the chunk's
  content hash — an image edited in place is a new version, its old vector
  never reused); `steps._fetch_item_media` opens a `file://` ref ONLY for
  items of a file source (`shared.live_sources.FILE_SOURCE_TYPES`) whose
  path passes `local_source_file` (folder allowlist / `GIT_REPOS_PATH`) —
  any other source's `file://` ref stays refused, and the parse step's raw
  read has the same guard. `_image_policy` delivers image files only when
  `include_images` is on AND the frozen space has an image lane, else they
  are skipped with `SKIP_IMAGE_NO_LANE` (Reprocess once a lane exists).
  **The paired lane** is that lane on the desktop defaults: a Nomic text
  space declared where the parser's Nomic vision embedder runs
  (`media.paired_vision_backend`: `OCR_PARSING` and `PARSER_VISION_EMBEDS`
  both true) is stamped `embedding_space.task_type="search_query"` by
  `ensure_primary_space` (re-stamped on `heal_unfrozen` while `dims == 0`
  — the door may lack the parser env, the worker has it; never once
  vectors exist). `steps._embed_texts` prefixes EVERY text of such a
  space with `search_query: ` (queries, captions, axes included — the two
  encoders share a space only then), `space_capabilities` answers
  `images="paired"`, and `media.embed_images_paired` posts images to the
  parser's `/embed-image-batch` (seam `_post_parser_vision_batch`); a
  failure there is a per-image soft miss in `_embed_image_chunks`, never a
  failed job. A Nomic space WITHOUT the marker (every one frozen before
  this lane) holds unprefixed vectors and never gets the lane.
  `serving_v2.overlay_rows` refuses a v2 overlay whose text task differs
  from the base's. `thumbnails_v2`
  adds `_local_tile_items` (file sources only: image chunks with a
  `file://` ref, PDFs whose `link` is `file://` — i.e. the `folder`
  source) rendered by the toolkit's
  `generate_individual_thumbnail_in_memory`; a stored local tile is
  redrawn only for the batch's `refresh_items`. Still skipped, counted by
  reason in the sync result's `skipped_files` and one INFO line: images
  without a lane, the parser-only formats while `OCR_PARSING` is off,
  files over
  `LATENTLAB_V2_MAX_TEXT_BYTES` / `LATENTLAB_V2_MAX_DOCUMENT_BYTES`; extracted text is clipped at
  `LATENTLAB_V2_MAX_DOCUMENT_CHARS`. The sync commits before reading the
  tree so no transaction idles through a long extraction. Routing: the
  `folder` source has its own row, `engine_routing.LIVE_SOURCE_V2_SUPPORT`
  (`decide_engine(..., source_type=)`). **Phase 4 — the default**: that
  row and the `live-folder` door are `V2_DEFAULT`. `POST
  /create-live-dataset` decides the engine and, on v2, calls
  `create_live_url_dataset` as a plain function with
  `source_type="folder"` (the dataset then has `source_type="folder"`,
  `source_url` = the folder, a `source_sync` every 60 s instead of the
  watchdog watcher); a folder the allowlist refuses
  (`resolve_local_folder`: `LATENTLAB_LOCAL_FOLDER_ROOTS`, falling back to
  `DATASETS_PATH` — a Docker mount path the allowlist does not name, a
  free-navigation pick elsewhere) stays on the legacy watcher with one
  INFO line, never a 403. `LATENTLAB_DEFAULT_ENGINE=legacy` (or a user
  pin) keeps both on legacy. `_start_v2_live_source` is the one v2
  start-up (space, source row, first sync) for both doors. The multipart
  `/upload/folder` door stays legacy (`V2_NONE`): its files are in object
  storage and the file lane reads a server-local tree. `.rtf` is converted
  with striprtf (`_rtf_to_text`), as on legacy. Tests: `tests/test_v2_file_lane.py`, the folder cases in
  `tests/test_redesign_p2_doors.py`, the paired-lane cases in
  `tests/test_media_lane.py`, the local-file cases in
  `tests/test_thumbnails_v2_job.py`, `tests/test_default_engine.py`,
  `tests/test_default_engine_doors.py`.
- **Apple Mail source (ADR-082)**: `source_type="apple_mail"` on
  `POST /create-live-url-dataset` maps the Mac user's own Mail store
  (`~/Library/Mail/V<n>/…/<Mailbox>.mbox/…/Data/…/Messages/<n>.emlx`) as a
  live v2 dataset. **filescape desktop only**: its own upload method
  `mail`, open for (filescape, electron) alone (`app_registry`,
  `app_gating.live_source_upload_method`), macOS only, v2 only
  (`spec.extra["v2_only"]` forces `engine=v2`; explicit `legacy` → 422).
  `processing_server/live_sources/apple_mail_adapter.py` extends the
  folder adapter (manifest diff, token, state dir outside the tree; never
  writes under the store): it walks only `Messages/*.emlx`, skips Trash /
  Junk / Drafts / Outbox mailboxes and `Attachments` / `MailData`, maps
  EVERY message newest first (the first sync admits the `FIRST_TRANCHE`
  25,000 most recently changed; each later sync that finds the dataset
  idle — `ingest_v2._dataset_idle` → `set_backfill_ready` — admits the next
  `BACKFILL_TRANCHE` 10,000 as a plain delta, until the store is on the
  map; what is admitted is everything at or above an mtime cutoff persisted
  in `backfill.json`, never "the newest N", which would retract an old
  message per new one; a pre-backfill dataset starts from the oldest
  message it holds; `mail_max_messages` > 0 is a hard cap with no
  backfill; new mail maps get `auto_promote: true` so the layout and labels
  rebuilt as the map doubles are promoted), and builds each item itself
  through the
  `materialize_delivery(identifier, native_id, note_skip)` hook that
  `ingest_v2._materialize_delivery` now offers any adapter. One message =
  subject + text (quoted originals dropped unless
  `mail_strip_quoted=false`), dated by its `Date` header, linked to the
  `.emlx` file (opens in Mail), with `group` = the mailbox's own name,
  `mailbox` = the nested name, and sender / recipients / subject /
  `thread` / attachments / read / flagged / replied / forwarded as
  metadata. `processing_server/utils/emlx.py` reads the container
  (length line, RFC 822 message, trailing plist) with the stdlib and never
  raises; a `Date` header before 1980 or more than two days ahead (a broken
  clock, spam) falls back to Mail's receive time, and a subject is clipped
  at 300 characters. Content identity is the text, so a message moved to another
  mailbox is a relink — and `upsert_batch`'s rename leg now takes the
  delivery's metadata, so the tag follows the move. **Permission**: macOS
  answers EPERM for `~/Library/Mail` without Full Disk Access, and
  `os.walk` would turn that into an empty store (= retract everything), so
  `apple_mail_store` lists explicitly and the adapter fails the sync with
  `APPLE_MAIL_ACCESS_HELP`; the door answers 403 with the same text before
  creating anything. Desktop side: `electron-app/native/mail-access.js`
  (`mail-access` / `open-full-disk-access-settings` IPC,
  `electronAPI.mailAccess`), and the **Map your Mail** card on
  `brand/filescape/NewLandscape.tsx`, which states whether message text
  stays on the Mac or goes to the configured embedding provider before the
  user confirms. **A mail item opens in Apple Mail, not Finder**: on a
  dataset whose `source_type` is `apple_mail` the selection panel's title
  and an **Open in Mail** button (in place of "Reveal in Finder") call
  `electronAPI.openMailMessage(link)` → `native/mail-open.js`, which
  accepts only `.emlx` paths under `~/Library/Mail`, reads the Message-ID
  from the file's headers at click time (so maps made before this need no
  re-sync) and opens `message://%3C<id>%3E`, falling back to opening the
  `.emlx` file with Mail; a desktop build without the IPC keeps the file
  behaviour (`electron-app/test/mail-open.test.js`,
  `SelectionPanel/__tests__/SelectionPanel.mail.test.tsx`). **A mail map
  has no tiles; it draws a card for each message in view** (filescape +
  `apple_mail` only, `Visualization/utils/mailCards.ts`
  `isMailCardDataset`): a prebuilt 256 px card per message would be
  ~7.5 GB of GPU memory at 25,000 messages, since the client keeps every
  atlas resident. When the density gate opens (`progressiveThumbnailsVisible`),
  `hooks/useMailCards.ts` takes the viewport's points (the
  `MAIL_CARD_SLOTS` = 63 nearest the view centre), asks
  `POST /dataset/{id}/item-cards` (`serving_v2.item_cards`: title, date,
  the text's lead without the subject, sender / attachments / read /
  flagged; ≤ 200 ids, the dataset's own active items) only for messages
  it has not seen, paints them into ONE canvas (448 × 280 slots, at most
  4032 × 1960, sized to the rows in use) and the tile layer's memo returns
  a `mail-card-layer` over it with the tiles' own position, stacking,
  dim / hide and timeline rules; title pills are off while cards are
  drawn. Show Thumbnails cannot apply, so the map ignores the store flag
  on such a dataset and the Settings panel hides the switch and the size
  slider there; file landscapes keep both. `mail: true` on the perf mock
  (`perf/mock-api.mjs`) serves a synthetic mail landscape for a visual
  check. Tests: `Visualization/utils/__tests__/mailCards.test.ts`,
  `Settings/__tests__/Settings.mailCards.test.tsx`, the item-card cases in
  `tests/test_v2_viewer_parity.py`. **A conversation is a trajectory**
  (`shared/analysis/threads.py`, `THREAD_SOURCE_TYPES`): messages are
  grouped by `thread_ref` (the root Message-ID from `References` /
  `In-Reply-To`, new metadata) and, for messages mapped before it existed,
  by subject (a reply / forward prefix joins the previous message with the
  same base subject within `SUBJECT_GAP_DAYS`; a repeated subject with no
  prefix is not a thread). The k-th message is placed by the conversation
  so far — its item vector blended with the thread's (`context_vectors`,
  `THREAD_CONTEXT_WEIGHT` 0.5) and put through the PROMOTED layout's model;
  nothing is embedded again, and the first message keeps its own position.
  No table: two `projection` rows in state `variant`, `thread_index` (x =
  thread id, y = step) and `thread_context` (positions, valid only for
  `params.base_projection_id`). The `thread_trajectories` job is enqueued
  by `ingest_v2._schedule_threads` BEFORE the fetch when the dataset is
  idle and `threads_stamp` differs from the recorded one (so an existing
  map gets threads on its first sync after an update, and ahead of a
  backfill tranche), and after a metadata refresh; it recomputes only the
  threads that changed and NEVER fails (a failed job flips the dataset to
  `error`; it records the stamp with the error instead).
  `serving_v2.thread_assignments` puts `sisters` (thread wire id),
  `thread_step` and the thread position on `/data` rows and the overview,
  with no query for any other dataset; embeddings, clusters and search are
  untouched. The map (`Visualization/utils/threadLines.ts`,
  `isThreadDataset`) draws ONE thread at a time, that of the hovered (else
  the selected) message: `thread-focus-layer`, under the dots in the
  default view, filtered by the timeline (`DataFilterExtension` size 2:
  both ends). Every thread at once was a web over the map. Settings has
  **Show Threads** (`showThreads`, default on) there. The job hangs off
  the sync, and the watcher loop must give a tokenless source a watcher:
  `utils/live_dispatch.decrypt_suppressed` (membership, never
  `failed.get(id) == ciphertext` — `None == None` once skipped every
  source without a token, so Mail, v2 folders and public repositories
  never synced after their first sync; `tests/test_live_dispatch.py`). `settings.mail_threads = false` turns it off per dataset.
  Tests: `tests/test_mail_threads.py`,
  `Visualization/utils/__tests__/threadLines.test.ts`. Tests: `tests/test_apple_mail.py`, the mail cases in
  `tests/test_redesign_p2_doors.py` and `tests/test_default_engine_doors.py`,
  `electron-app/test/mail-access.test.js`,
  `brand/filescape/__tests__/NewLandscape.mail.test.tsx`.
- **Live bridge + serving (ADR-070)**: v2 live git datasets sync via
  `source_sync` jobs (`processing_server/ingest_v2.py`) — all four change
  legs consumed incl. modified; sync token persists AFTER the batch commits
  (at-least-once). Projections in `shared/analysis/projection.py`
  (generational; pca default, umap optional; stable-layout transform).
  `app_server/serving_v2.py` serves the legacy wire shapes from v2 tables
  (wire ids = item.id + 10^12 bridge the shared `/object/{id}` endpoint), so
  the current client renders v2 datasets unchanged; `/v2/dataset/{id}/search`
  does pgvector ANN with the frozen space signature.
- **All five doors + P4 (ADR-071)**: every front door now reaches the v2
  engine behind the flag. Push rides a **provided-vector lane**
  (`ItemDelivery.vector` + "whole" chunk strategy — provider never called;
  dims mismatches quarantine per item) with at-least-once batch replay
  (`fetch_changes_v2`); new push datasets opt in via
  `LATENTLAB_V2_PUSH_DATASETS=1`. GDrive gained token-mismatch → full-state
  recovery and rename retraction. A new `folder` source type watches
  server-local directories read-only (allowlist:
  `LATENTLAB_LOCAL_FOLDER_ROOTS`, falls back to `DATASETS_PATH`; unset =
  disabled). **P4**: CSV uploads retain their translated deliveries in
  object storage so `/reprocess` truly re-ingests + heals lost derived
  rows (`reingest` job); `make migrate-v2 id=<id> [inline=1]` migrates a
  legacy dataset (embeddings verbatim, analysis regenerated, atomic
  `settings.engine` cutover via `migrate_finalize`; live datasets
  full-state resync + hash-rescue relink after cutover; rollback = unset
  the flag; author-chunked datasets refuse until the v2 author lane);
  `purge_v2_dataset` gives both deletion legs v2 parity; the watcher
  bridges the v2 event feed to the legacy `data_updated` WS message.
- **Post-review hardening** (ADR-070 §Post-review): job failures cascade
  through the DAG and flip the dataset to `error` (recoverable via the v2
  `/reprocess` branch — live re-sync with `manual=True` pause override, CSV
  refit + promote); `complete`/`fail` are fenced by worker identity; workers
  claim only registered kinds; sync scheduling reconciles against
  still-active jobs (retry-safe); full-state change sets apply as snapshots;
  adapter-filtered and emptied files retract; empty first change sets
  complete the dataset; `project_fit` is idempotent (advisory lock);
  transforms chunk IN clauses (pg8000 65535-bind cap) and can
  `place_missing`; `LATENTLAB_JOB_WORKERS` defaults to 1 in ALL Docker
  stacks (base + cloud), not just dev.
- **P5 analysis plane (ADR-072)**: unified topic system on migration
  `e3f4a5b6c7d8` — `topic_set`/`topic_node`/`topic_member` +
  `item_topic_extraction` (content-keyed extraction cache). Bottom-up:
  token-budgeted extraction (1–5 soft; punctuation preserved) → H1 alias
  match → H2 embedding blocking (τ=0.80; singletons never initiate) →
  H3 LLM canonicalization (near-synonyms only — "ml" never absorbs "dl")
  → H4 apply (aliases = convergence memory; canonical name re-embedded;
  rank = raw member count). Re-running is a fixpoint no-op. Top-down
  clusters in MID-DIM (never 2D), labels via LLM, `provenance='assign'`
  (LLM membership is canonical — D15). Depth tree persisted as
  `parent_id`/`level` (complete; served whole at
  `/v2/dataset/{id}/topics/tree`). Generational refits Procrustes-align
  to the promoted frame with drift metrics; drift triggers build (never
  promote — `settings.auto_promote` is the per-dataset opt-in); explicit
  promotion at `POST /v2/dataset/{id}/projection/{pid}/promote` applies
  retention (`LATENTLAB_GENERATION_RETENTION[_DAYS]`, default 2/90).
  The drift trigger builds a generation ONCE: it returns while the next
  generation exists `building` / `ready` (it used to force the chained
  topic rebuild again on every sync of a doubled, unpromoted dataset).
  Legacy `/topics` endpoints serve v2 datasets (producer in
  `extraction_method`, `member_count` now on the wire). **A failed topic
  build stays recoverable** (ADR-072 §Post-review): cluster / group labels
  go through `topic_labels.unique_label` before insert (two clusters
  labelled alike used to hit `uq_topic_canonical` and abort the build),
  the top-down prompt shows each sample's lead text beside its title, a
  build that raises parks its set as `failed` with the error in
  `params.error` (`topic_sets.abandon_topic_set`; never a stray
  `building` set), `schedule_missing_topic_sets` enqueues a full build
  for any selected producer without a `ready` set even when a replay
  (`reingest`, re-sync, refit) touched nothing — so `/reprocess` rebuilds
  the topics instead of "completing" a label-less map — and
  `serving_v2.get_progress` says `Complete, but no … topics were built
  (<root failure>)` with a `warnings` list when that still happens.
  Tests: `tests/test_topic_labels.py`, `tests/test_topics_recovery.py`.
  **The bottom-up build never idles inside a transaction.** Postgres
  closes a connection left idle in a transaction for
  `DB_IDLE_IN_TX_TIMEOUT_MS` (10 min) and the next statement dies with
  pg8000's "network error", so `_commit_keep_loaded` (commit without
  expiring the loaded rows) runs before any stretch that computes or
  calls a provider for minutes; extractions commit every
  `EXTRACTION_COMMIT_EVERY` items; H2 blocking is chunked matrix products
  (`blocking_pairs` / `blocking_node_pairs`, same pairs as the all-pairs
  loop, which was hours of pure Python at 10k forms); the depth tree's
  k-means builds an (n, k) distance matrix, never n × k × dims.
  `tests/test_topics_bottom_up_scale.py`.
  **Refreshing the analysis plane.** Every topic set and item layout is
  stamped (`shared/analysis/versions.py`: `params.producer_version` on
  `topic_set`, `params.layout_version` on `projection`; an unstamped row
  is implicitly version 1, the placeholder era), so an existing v2 dataset
  can be brought to the current fidelity WITHOUT re-embedding.
  `shared/analysis/audit.py` (`audit_dataset`, pure `classify` over
  collected facts) says per dataset what the promoted layout and each
  producer's latest ready set were built with and why they are stale —
  `current` / `stale_layout` (PCA promoted while umap-learn is installed
  and `projection_method` is not pinned) / `stale_topics` (placeholder
  `kmeans_mid_dim` or an older / missing `producer_version`) /
  `missing_producer` (a producer `resolve_topic_modes` selects with no
  `ready` set) / `busy` (not `complete`, or jobs queued / running; an
  `error` dataset with no active job is NOT busy, the refresh is its
  recovery) / `blocked` (bottom-up selected, frozen space's
  provider key unconfigured) / `legacy` — with an estimated chat-call
  count (top-down ≈ nodes × 1.5; bottom-up = items without a cached
  extraction + 10). `make audit-analysis [ids=…] [public=1] [json=1]`
  runs it in the processing-server container (where the workers live, so
  the umap-learn answer is the worker's); `make refresh-analysis ids=…|
  public=1|all=1 [producers=top_down,bottom_up] [dry_run=0] [include_live=1]
  [force=1] [inline=1]` (`shared/analysis/refresh.py`) rebuilds each
  stale dataset ONE AT A TIME through the `/reprocess` no-raw-batches
  branch — pin `settings.topic_methods` (through `PipelineSettings`,
  clearing `topic_mode`), status `updating`, `schedule_analysis_rebuild`
  + a `finalize_ingest` depending on it, then poll the job table until
  the dataset drains (`timeout=` seconds per dataset, default 4 h; a
  dataset still building when the wait ends keeps its jobs and is not a
  failure) — dry run by default, resumable (a current dataset
  is skipped unless `force`), never touching `chunk_embedding` /
  `item_embedding`; live sources (git / push / gdrive / folder) are
  skipped unless `include_live=1`. The processing server logs one INFO
  line at boot counting stale v2 datasets and naming `make
  audit-analysis`; nothing is refreshed automatically. Tests:
  `tests/test_analysis_audit.py` (pure), `tests/test_analysis_refresh.py`
  (pgvector Postgres: placeholder → current end to end, embeddings
  byte-identical, second run a no-op).
- **Delete-while-processing**: the homescreen tile's delete button renders
  in every status (busy tiles get a stop-and-delete confirm; 'deleting'
  tiles go unclickable). `DELETE /dataset/{id}` marks 'deleting' first, and
  that mark is honored everywhere: the legacy pipeline aborts at the next
  step boundary (`send_progress_update` re-reads the row and raises
  CancelledError — no status write, no error email), `_set_dataset_status`
  never overwrites 'deleting', and the v2 lane skips at the watcher tick,
  at `source_sync` entry, post-fetch in the sync core
  (`_dataset_liveness`), and at worker claim; a worker that finds the
  dataset row gone purges the residue (`purge_v2_dataset`, which also
  covers the P5 topic tables) instead of completing.
- **Generate (ADR-073)**: agentic dataset collection on the v2 engine —
  `/generate/*` (app server), planning agent in `app_server/generate_chat.py`
  (discovery/proposal tools only; the human-clicked `approve` endpoint is
  the sole mutation path), `generate-worker` container running
  `generate_collect`/`generate_probe` job kinds, collectors in
  `shared/generate/collectors.py`. The chat turn streams SSE with
  keepalives, a per-conversation in-flight guard, a soft deadline (wrap-up)
  and hard timeout, structured `error` events (stable `code`, user-facing
  message, salvaged partial text), and a `sources` list (every page read,
  with outcome) that is persisted on the assistant row and rendered as
  clickable links; failed turns are persisted so transcripts stay paired.
  The shared agent loop's wrap-up call keeps tool definitions attached with
  `tool_choice: none` (a tool-less request over a tool transcript is a 400).
  `web_fetch` collects HTML pages (one item each) and JSON / XML / RSS /
  Atom / CSV responses (one item **per record**, via
  `shared/generate/records.py` — the same code behind the agent's
  `fetch_url` "Collection preview" line, so the agent plans from what the
  build will actually take; `records_path` / `next_path` / `max_pages`
  params, `.pdf` URLs refused at propose time), tries every resolved
  address, and reports per-URL skip reasons into the job outcome and the
  "no items collected" failure message (spec §6.1). Conversations can be
  deleted (`DELETE /generate/conversations/{id}`; the dataset stays).
  Agent replies and plan descriptions are GitHub-flavoured markdown and
  render through `client/src/components/ui/markdown.tsx` (react-markdown +
  remark-gfm + remark-breaks; raw HTML dropped, links open in a new tab,
  images become links). The shared `loading` icon is drawn centred in its
  viewBox — `animate-spin` rotates the `<svg>` about its box centre, so an
  off-centre drawing wobbles everywhere the spinner appears
  (`ui/icons/__tests__/library.test.tsx` pins the geometry).
  `scripts/generate_smoke.py <deployment-url>` drives the door end to end
  against a LIVE deployment (device-code login, plan, approve, build,
  v2 search; exit 3 = the embedding-pair guard refused the build).
  Tests: `tests/test_agent_loop.py`, `tests/test_generate_p0.py`,
  `tests/test_generate_builder.py`, `tests/test_generate_turn_hardening.py`,
  `tests/test_generate_records.py`, `tests/test_generate_web_fetch.py`;
  client `features/upload/generate/__tests__`, `lib/__tests__/sse.test.ts`.
- Tests: `tests/test_redesign_p1.py`, `tests/test_redesign_p2_ingest.py`,
  `tests/test_redesign_review_hardening.py`,
  `tests/test_redesign_p5_topics.py`,
  `tests/test_delete_while_processing.py` (Postgres-backed tests need
  `TEST_DATABASE_URL` pointing at a pgvector Postgres).

## Important Architectural Patterns

### AI Provider Abstraction

The `/shared/ai_client` module provides a unified interface for multiple AI providers:

```python
from shared.ai_client import get_ai_client

# Factory pattern - automatically uses provider from AI_PROVIDER env var
provider = get_ai_client()  # Returns OpenAIClient, AzureOpenAIClient, or OllamaClient

# All providers implement the same interface
response = provider.chat_completion(model="gpt-4o-mini", messages=[...])
embeddings = provider.create_embeddings(model="text-embedding-ada-002", inputs=[...])
```

Supported providers: `openai`, `azure-openai`, `ollama`

### Storage Abstraction

The `/shared/storage` module provides unified storage interface:

```python
from shared.storage import get_storage_client

# Factory pattern - automatically uses storage from OBJECT_STORAGE_TYPE env var
storage = get_storage_client()  # Returns a MinIO-SDK S3 client or a GCS client

# Common interface for both S3 and GCP
storage.upload_file(bucket_name, object_name, file_path)
url = storage.get_presigned_url(bucket_name, object_name)
```

Supported storage: `minio` (any S3-compatible endpoint, spoken through the
MinIO SDK; `s3` is accepted as a synonym), `gcp`. The self-hosted stacks run
**Versity Gateway** (`versity/versitygw`, Apache-2.0) as that endpoint —
service `object-store` in compose, a bundled binary in Electron — after MinIO's
community edition was archived upstream (ADR-076). Objects are plain files
under the data directory (`<bucket>/<key>`). `shared/storage/bootstrap.py`
creates `STORAGE_NAME` and sets anonymous `GetObject` on it; every service
calls it at start-up (waiting `LATENTLAB_OBJECT_STORE_WAIT` seconds for a
store that is still booting), and `python -m shared.storage.bootstrap` runs it
by hand. `generate_public_url` relies on that policy: it hands browsers plain
`http://STORAGE_HOST/<bucket>/<key>` links. The one POSIX-backend rule to keep
in mind: a key cannot be both a file and a prefix (`a/b` and `a/b/c` cannot
coexist — the store answers `ObjectParentIsFile`).

### Live Source Registry (URL-sourced datasets)

The `/shared/live_sources.py` module is an extensible registry that
lets `data_type="live_folder"` datasets sync from sources other than a
local filesystem. See ADR-052 (registry + git adapter) and ADR-053
(push-mode + tenants + iframe SSO).

```python
from shared.live_sources import build_adapter, get_source_spec

# A Dataset row carries source_type ("git", "push", ...) and the
# registry resolves it to a concrete adapter that implements:
#   ensure_ready() / fetch_changes(token) / current_sync_token() /
#   link_for(item_id) / cleanup() / materialize_items(ids) /
#   accepts_push() / ingest_batch(payload)
adapter = build_adapter(dataset)
```

Concrete adapters live in `/processing_server/live_sources/` and
register their spec at module load. Pull-mode adapters (`git`) walk a
working tree under `${GIT_REPOS_PATH}/<dataset_id>/`. Push-mode
adapters (`push`) persist incoming JSONL batches under
`${LIVE_SOURCES_PATH}/<source_type>/<dataset_id>/{pending,processed}/`
— writes happen on the app server, drains happen on the processing
server (shared volume).

When `LiveSourceSpec.provides_embeddings=True`, the pipeline's step 5
short-circuits: items in the change set already carry their embedding
and the dataset is locked to that model + dimensions in
`dataset.settings`. Mismatched batches are rejected with HTTP 409.

The `gdrive` adapter (`google_drive_adapter.py`) is a third pull-mode,
materialises-on-disk source. It mirrors a Drive folder recursively into
the same `${GIT_REPOS_PATH}/<dataset_id>/` working tree, diffing a
persisted `.gdrive_manifest.json` (file id → modifiedTime/md5) against
a fresh listing; `sync_token` is the manifest hash. Auth is **per-user
OAuth**: the upload modal runs a Drive consent popup
(`GET /v1/auth/gdrive/start` → Google → `/v1/auth/gdrive/callback`,
which `postMessage`s the refresh token to the opener), and the refresh
token is submitted as the dataset's `auth_token` (encrypted at rest in
`auth_secret_ciphertext`, same as a git PAT). The adapter mints
short-lived access tokens from it per sync via `google-auth`. Requires
`GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` /
`GOOGLE_OAUTH_REDIRECT_URI`. With `settings.gdrive_export_native=true`,
native Google Docs/Slides export to `.txt` and Sheets to `.csv` (first
tab only); otherwise native files are skipped. `exclude_extensions`
composes with the allowlist exactly as for git.

**Full-state syncs on the legacy engine.** A pull-mode adapter that has
lost its sync point — a fresh `--depth=1` clone after the repos volume was
pruned (a `docker system prune --volumes` during a server rebuild does
that; the operations repository's Rebuild deployment workflow keeps the
named volumes for this reason), or a token the remote no longer has — answers
`fetch_changes` with the ENTIRE tree as `new_files` and `full_state=True`.
The git sync first tries to recover: `GitRepoSync._try_fetch_commit`
fetches the lost `last_synced_sha` by id (shallow, like the clone; GitHub
and GitLab serve any reachable commit) and diffs against it, so the sync
stays a real delta. Only when the commit is unreachable does the
full-state set reach the consumers, and both lanes apply it as a
SNAPSHOT: the v2 engine through the diff engine's content hashes, and the
legacy lane (`tick_live_source` → `utils/source_links.reconcile_full_state`)
by the link the ingest stored — files whose link the dataset holds are
skipped, links it holds that no file produces are deleted (through
`file_deletion`), only genuinely new files are ingested. Legacy `object`
rows carry no content identity (no hash; the blob URL names the ref, not
a commit), so in that fallback a file that changed between the lost
commit and HEAD keeps its previous content until the next delta sync or a
`/reprocess` — it is never duplicated. The existing-file checks
`process_queue` runs (`find_existing_file_identifiers`,
`is_file_in_database(..., dataset=)`) are source-aware too: a live-URL
dataset's objects carry the adapter's `link_for` URL (the GitHub blob URL
for git), not `file://`, and matching on `file://` was what made every
re-delivered file a second copy plus a full re-embed. The same check is
what lets the legacy drain dispatch a URL source's `modified_files` leg
(a git diff `M`) with the new files (`utils/live_dispatch.files_to_ingest`):
`process_queue` finds the existing object by its link and replaces it, so
an edited article reaches the map; a local folder's modified events
(watchdog fires on every save) stay undispatched, as before. Tests:
`tests/test_live_source_full_state_legacy.py`,
`tests/test_git_sync_lost_sha.py`, `tests/test_live_dispatch.py`.

### Author-level chunking for git sources (ADR-058)

A git-sourced dataset can opt in to one-Object-per-author-region
ingest by setting `dataset.settings.code_chunking_method = "author"`
(checkbox on the Live URL upload form, or via
`PATCH /dataset/{id}/settings`). When set:

1. `GitSourceAdapter` clones without `--depth=1` so `git blame` has
   real history. Existing shallow clones get unshallowed lazily.
2. `processing_server/utils/git_chunker.py` runs
   `git blame --porcelain -w -M -C` on each blame-eligible text file
   and groups consecutive same-author lines into regions. Short
   minority runs are absorbed into the surrounding majority author
   (`code_chunking_min_region_lines`, default 5).
3. `get_data_from_folder` emits one cleaned_item per region. Each
   carries `author_name`, `author_email`, `commit_sha`, `commit_date`,
   `chunk_start_line`, `chunk_end_line`, `source_file` as item-level
   fields. These flow through the existing metadata-copy path in
   `create_converted_data` and land as columns in the dataset's
   dynamic `metadata-table-{id}` — no `Object` schema change.
4. The metadata-table endpoint exposes them automatically; the
   color-by dropdown and Metadata Filters panel pick them up with
   zero client changes.
5. The `link_for` adapter method appends `#L<start>-L<end>` to the
   GitHub blob URL so "view source" jumps to the highlighted range.

For backfilling existing datasets without recreating them:

```bash
make backfill-author-chunks id=<dataset_id> [cloud=1]
```

### Owner-controlled pause + extension exclusion (ADR-059)

Two per-dataset knobs orthogonal to source_type, for any live URL
dataset. Both are owner-only and exposed via the upload form, the
settings drawer, the homescreen tile (pause only), `PATCH
/dataset/{id}/source`, and the `latentlab_patch_dataset_source` MCP
tool.

**Pause** (`dataset.sync_paused`, top-level boolean column). When
true:

- `LiveSourceWatcher`'s per-tick loop short-circuits before calling
  `adapter.fetch_changes`.
- The webhook handler still verifies the HMAC signature (so we don't
  become a free signature oracle) but drops the triggered sync.
  Pushes that land during pause are NOT queued — the next tick after
  resume reconciles from `last_synced_sha` to the current HEAD via
  the adapter's regular diff path.
- `POST /dataset/{id}/sync-now` returns 409 with detail "Dataset is
  paused; resume before forcing a sync."
- `POST /dataset/{id}/reprocess` is intentionally NOT gated — it's a
  manual override; pause stops automatic syncs, not explicit ones.

**Extension exclusion** (`dataset.settings.exclude_extensions`, list
of strings). Composes with the deployment-wide `SUPPORTED_EXTENSIONS`
allowlist at `GitSourceAdapter.from_dataset`'s `is_processable`
predicate so excluded files never get walked / cloned / blamed /
embedded. Normalized server-side on write: lowercased, leading-dot
added if missing, whitespace stripped, empties dropped, deduplicated,
sorted. The PATCH form is non-destructive on the read side — adding
an extension only filters future syncs; existing objects of that
extension stay until the next `make backfill-author-chunks`.

### User-selectable timeline field (ADR-075)

The timeline slider defaults to the server-parsed `Object.date`, but
the calendar button in the TOP-LEFT corner of the timeline bar
(`BottomNav`) opens `TimelineFieldModal`, where a viewer maps it to any
eligible metadata column instead. The choice is
`dataset.settings.timeline_field` (string; null/'' = built-in date),
persisted only by the dataset OWNER through the existing
`PATCH /dataset/{id}/settings` (normalized via `PipelineSettings`,
invalid → 422). Non-owners and anonymous viewers of public datasets
read the owner's choice off `dataset.settings` on the SSR dataset
record and can switch for their session only — never written, not
even to localStorage; in `useTimelineStore.setTimelineField(name,
source, datasetId?)` a `'default'` never overrides a `'user'` choice
within a dataset (a new dataset id always applies its own default).

Heuristic, identical in `client/src/utils/timeline.ts` and
`app_server/timeline_field.py`: a numeric field whose values are all
integers in `[1000, 3000)` is a `year` (slider = epoch ms of Jan 1
UTC); any other numeric field is a `number` (the new `'numeric'`
timeline mode: plain number labels, no date picker / unit dropdown,
step 1 for integer columns else span/1000, autoplay step 1 else
span/100); a string field is a `date` when ≥ 80% of its non-empty
values parse (unparseable points fall to the timeline max like undated
ones). Eligible = ≥ 2 mapped values and max > min.
`tests/fixtures/timeline_field_cases.json` pins both sides; its copy
under `client/src/utils/__tests__/fixtures/` must stay byte-identical
(`tests/test_timeline_field.py`). The agent's `get_ui_capabilities`
gains `timeline_field` / `timeline_field_kind`; `timeline_mode`
(`'date'|'id'|'numeric'`) is the unit of `date_range` and of the
`set_timeline_range` / `play_timeline` bounds (`play_timeline` gates on
`autoplay_supported`). Only the persisted field is visible to the
agent.

### Dataset Details and the owner-set default colouring (ADR-079)

The map's Settings panel opens with **Dataset Details**
(`components/Settings/DatasetDetails.tsx`, collapsed by default): a
read-only card of every choice that mapped the dataset — Source (type,
live-URL kind, engine, URL / ref, items, sync), Models (embedding pair or
"Provided by the source", dimensions, chat / vision models), Topics &
clusters (topic mode(s), clustering method(s), the HDBSCAN knobs only
when HDBSCAN ran, k-means k, label sample, concept seeding), Images,
Ingest (author chunking, article dating, excluded extensions, native
Google export, new-file UMAP policy) and Viewing defaults (timeline
field, colouring, layout promotion). The pure builder is
`components/Settings/datasetDetailsRows.ts` (its stem must stay distinct
from the component's: a case-insensitive filesystem cannot tell
`./datasetDetails` from `./DatasetDetails`, so a Mac `next build` resolved
the component's import to itself; `tests/test_case_insensitive_paths.py`
refuses any two tracked names that differ only in case); an unstamped
knob is not
listed and the four headline choices say "Deployment default". The card
layers the owner's live `GET /settings` copy over the record's redacted
`dataset.settings`, so non-owners (whose `GET /settings` is refused)
still see the record. The Mirror look is the `html[data-brand='mirror']`
block in `Settings.module.css`.

**Every map opens coloured by Cluster** (`BUILT_IN_COLOR_BY_FIELD` in
`client/src/utils/colorBy.ts`; Mirror keeps `group` = platform, ADR-074)
unless the owner set `dataset.settings.default_color_by` (`'cluster'`,
`'group'` or a metadata column; null/'' = built-in; same normaliser and
PATCH contract as `timeline_field`, 422 on a bad value, null MERGED).
Owners set it in the panel's **Default Colouring** section (after Color
Palette; hidden from non-owners and in kiosk mode): a pick is PATCHed
(null when it equals the built-in) and applied to the owner's session
at once. `useVisualizationConfigStore` carries `colorBySource`
(`'default' | 'user'`) and `colorByDatasetId`: `setColorByField` marks a
viewer choice, `applyDefaultColorBy(field, type, datasetId)` applies a
dataset default only for a new dataset id or while no viewer choice was
made, and the page resolves the record's setting against the metadata
summary with `resolveDefaultColorBy` (a column default waits for the
field list, then takes `is_numeric` → continuous; a missing column or a
session-only `Cosine:` field falls back to the built-in). The legend's
own dropdown never persists. Tests: `tests/test_default_color_by.py`,
`client/src/utils/__tests__/colorBy.test.ts`,
`stores/__tests__/useVisualizationConfigStore.colorBy.test.ts`,
`components/Settings/__tests__/{datasetDetailsRows,Settings.datasetDetails}.test.ts(x)`.

### Map loading pipeline (progressive streaming)

Opening a dataset page blocks SSR only on the dataset record and
`GET /dataset/slug/{slug}/data/bounds`; every point loads browser-side
through `client/src/hooks/useProgressiveLoading.ts`. The contract, end to
end:

- **Bounds** carry the 3σ-clipped box, `total`, the server-side median
  (`median_x/y`, what the map is framed on), the first 1000 points as
  `overview` `[id, x, y, c]` with `c` indexing `overview_clusters` (distinct
  cluster records, ≤ `OVERVIEW_CLUSTER_CAP`), `stream_key`
  (`topic` = topic-first `stream_order`, backfilled inline up to
  `STREAM_ORDER_INLINE_BACKFILL_MAX` rows else in the background with
  `id` order for this session) and `stream_max` (highest stream_order,
  null while the backfill runs / on v2). The client synthesizes the
  overview as `placeholder: true` points carrying their cluster record, so
  they take the real cluster colour the moment the colour map knows that
  category and the theme-aware `placeholderColor()` otherwise — never the
  old black `[0,0,0]` miss sentinel (a real point with no value for the
  colour field now gets `NO_VALUE_COLOR`). `mergeOverview` replaces
  placeholders **by id**, so an order mismatch can never draw a point
  twice.
- **Pages**: `GET /data?sort=stream&key=<stream_key>&fields=map&limit=N`
  plus either keyset bounds `after=<lo>&until=<hi>` (range mode — the
  page is `stream_order in (lo, hi]`, an O(page) index range scan at any
  depth; used whenever bounds sent `stream_max`) or the legacy
  `offset=` walk (v2 datasets, id order, stale servers). `fields=map`
  returns a column query with just the columns the map renders (no
  `sister_points` / `centroid_point`, no ORM hydration, no
  `jsonable_encoder` pass); every JSON response ≥ 1 KB is gzipped by
  `app_server/gzip_json.py` (JSON-only, single-body; SSE and binaries pass
  through). Both params are optional and additive — the SDK / MCP callers
  that page with `limit`/`offset` are unaffected. On PostgreSQL the
  `fields=map` page is serialised BY THE DATABASE
  (`get_stream_page_map_json`, `json_agg` of the same document the Python
  rows path builds — parity-tested) and `/metadata` likewise
  (`get_metadata_fields_json`: per column a count of float()-shaped
  values, then one `json_agg`; classification identical to
  `get_metadata_fields_for_dataset`, which stays the fallback for other
  dialects and for in-process callers). That is what keeps a 100k-point
  load at ~0.4 s of app-server CPU instead of ~2 s for the stream plus
  seconds for the metadata — all GIL-bound, which is why two viewers used
  to slow each other down. `APP_SERVER_WORKERS` (→ uvicorn's
  `WEB_CONCURRENCY`, default 1; every in-process guard is already
  cross-process safe) lets concurrent loads overlap at ~1–2 GB RSS per
  worker. Only `docker-compose.base.yaml` (the proxy stack) and
  `docker-compose.cloud.yaml` read it, defaulting to 2;
  `docker-compose.prod-local.yaml` and `docker-compose.slim.yaml` start
  uvicorn with an explicit `--workers 3`, which wins over the variable, and
  the dev stack runs a single worker.
- **Metadata is lazy.** `/metadata?fields=summary` returns every field
  WITHOUT values but with `count`, numeric `min`/`max`/`all_integers`,
  `unique_values` and a `sample` of ≤ `SAMPLE_SIZE` (200) values;
  `/metadata?field=<name>` returns that one field with its values; no
  params = the full document (SDK, MCP, agent tools). In EVERY view a
  categorical field's `unique_values` is capped at `MAX_UNIQUE_VALUES`
  (1000, the first N in "C" order) with the true `unique_count` and
  `unique_values_truncated` beside it (`cap_unique_values`; the SQL path
  does `GROUP BY … LIMIT` + `count(DISTINCT)`): a text column of ids or
  titles has as many distinct values as rows, the 109k-row summary was
  3.9 MB gzipped / 17 s to build, and the Metadata Filters panel rendered
  one checkbox per value — 1.7 million DOM nodes and an 18 s style +
  layout pass, which the browser reports as "Page Unresponsive".
  `MetadataCategoricalField` renders at most `CATEGORY_RENDER_LIMIT`
  (200) rows behind a search box and says when the server capped the list.
  `app_server/metadata_summary.py` derives both
  views from a full document (SQLite / v2 / fallback) and the PostgreSQL
  path builds them in SQL. On the client `useMetadataFields(slug)` serves
  the summary immediately and merges in `values` for the fields some
  consumer registered through `useRequireMetadataFields(key, names|'all')`
  (the page registers the colour-by / size-by field, the timeline field,
  `traj_step`/`traj_deviation` in the sisters view, and `'all'` once the
  list view has been opened — sticky, so the CSV export keeps its
  columns). The merged array keeps the document's shape, so every consumer
  reads `metadata` unchanged; `fieldValueCount(f)` (not `values.length`)
  says whether a field has data, `isFieldPending(f)` whether its values
  are still in flight, and the timeline picker classifies a summary-only
  field via `classifySummaryField` (exact for numeric fields, from the
  sample and marked `approx` for string fields) until it is selected.
  The Metadata Filters panel is lazy the same way: it builds every filter
  from the summary (numeric `min`/`max`, categorical `unique_values`,
  `count`; the histogram draws the `sample` until the column is loaded)
  and registers a field under the `filters` key only while a filter on it
  is ENABLED — a filter whose values are still in flight is skipped by
  the object-id calculation rather than hiding every point — or `'all'`
  while the chat agent has `fieldsRequested` (it may filter any field
  with the panel closed; `fieldsLoaded` flips once every field has
  values). `useMetadataFields`' merged array never depends on the
  identity of its `initial` argument: pass a module constant, not an
  inline `[]`, or any effect keyed on the result loops.
  Measured on 100k rows × 8 columns: full document 30 MB raw / 4 MB
  gzipped, summary 0.6 MB / 126 KB (dominated by one column's 50k
  `unique_values`), one field 4.3 MB / 0.5 MB.
- **Scheduling**: `planLoadProfile(total, hints)` picks the page-size cap
  (~`total/25`, within 500–5000) and the number of requests in flight
  (2–4 from `hardwareConcurrency`, backed off for `deviceMemory ≤ 2`,
  2g/3g `effectiveType` and `saveData`). The first page is
  `FIRST_CHUNK_SIZE` (200) for a fast first paint; `nextChunkSize` doubles
  while pages come back under `GROW_BELOW_MS` (1.5 s), holds, or halves
  above `SHRINK_ABOVE_MS` (3 s) — a page's time is mostly round trip on a
  remote deployment (~700 ms for 200 rows to a remote host), and the old
  600 ms band kept a 109k-row load at 200-row pages for 546 round trips.
  Pages are
  fetched concurrently but **applied in stream order** (a completed page
  waits in a map until every earlier page is in), which is what keeps the
  topic-first reveal and the overview pairing identical to a sequential
  stream. Rows are committed to the store with `appendDataPoints` at most
  once per `commitIntervalMs(loaded)` (16 ms → 250 ms as the count grows),
  so `TopNav`'s `Items: loaded / total` bar still advances smoothly and
  reaches 100 %. One `AbortController` per effect run plus a closure
  `aborted` flag keep StrictMode's double mount from double-appending;
  `retry()` restarts from zero after clearing the store; a non-array
  response (proxy HTML) or a failed request surfaces as `error`.
- **Render cost per commit**: everything downstream is incremental over
  the append-only `dataPoints` array
  (`Visualization/utils/incremental.ts`): `useColorMaps` collects
  categories from the appended rows only and returns the *same* map
  objects when no category appeared; `mapClusterFields` /
  `createFormattedData` extend their previous output
  (`useIncrementalArrayMemo`), the scale/centre come from the bounds (no
  per-commit median sort, no view re-framing under the user), and the dot
  layer's `_dataDiff` (`appendedRange`) makes deck.gl regenerate and
  upload attributes for the appended rows only. Anything that is not an
  append — a colour-by change, a reorder, `setDataPoints`, generated ideas —
  rebuilds exactly as before. `client/src/benchmarks/loadingPipeline.bench.test.ts`
  (`LOAD_BENCH=1 pnpm vitest run src/benchmarks`) is the cost model that
  motivated this; `tests/test_data_stream_range_paging.py` (SQLite) and
  `tests/test_data_stream_endpoint.py` (Postgres) pin the server side,
  `hooks/__tests__/useProgressiveLoading.test.ts`,
  `utils/__tests__/{mergeOverview,placeholderColor,incremental}.test.ts`
  the client.
- **Whole-dataset derivations fold ~1/s while streaming**, not per commit:
  the page's `throttledDataPoints` (timeline init, cluster list, the
  Metadata Filters panel) and the map's `throttledData` /
  `throttledFormattedData` (`computeSubClusterAssignments`,
  `baseColorByObjectId`, the contour worker input) come from
  `useThrottledValue(…, isStreaming ? 1000 : 0)`, which passes through
  once the stream ends. Anything new that walks the whole array for a
  result that may lag a second belongs on one of those.
- **The Organized Grid's layout is server work, gated**:
  `useLapJVOnTopics` (`Visualization/hooks/useLapJV.ts`) gets
  `enabled` only for `DisplayModeOptions.ORGANIZED_GRID` with the stream
  complete. `grid-topic-assignment` scores EVERY object embedding of the
  dataset against the topic tree (a multi-GB JSON scan at 100k rows) and
  each per-topic `/lapjv` POST solves an n×n assignment (O(n³)); before
  the gate they ran on every page view in every mode, and the lapjv burst
  re-fired on every data commit (with partial topics throwing and the
  whole batch retried ×3), tying up the app-server workers for every
  other viewer. `fetchLapJVForEachTopic` skips a topic whose members are
  not all loaded. `hooks/__tests__/useLapJV.test.tsx` pins both.
- **Diagnosing a hang mid-load**: while the stream runs the loader logs
  `[load] main thread blocked <ms> at <n> points (…)` for every task
  ≥ 500 ms (`PerformanceObserver` on `longtask`), next to its page /
  commit lines, so a "Page Unresponsive" report can name the commit.
  `client/perf/longtasks.mjs [--points N] [--profile]` (with
  `PERF_PAGE_LATENCY_MS=<ms>` on the mock) reproduces the load in
  headless Chromium and prints the long tasks and a CPU-profile
  attribution; its multi-second tasks in the first seconds are
  SwiftShader's WebGL program linking (no GPU in CI), not app code. A
  DevTools Performance trace (`.json.gz`) is the ground truth: read the
  renderer main thread's `RunTask` durations, the `UpdateLayoutTree`
  `elementCount` and `UpdateCounters` `nodes` (a jump is a DOM blow-up),
  the `ResourceSendRequest`/`ResourceFinish` pairs (page sizes and
  times), and match `ProfileChunk`s to the main thread's `Profile` by
  `id`, not `tid` — the chunks carry the sampler thread's tid.
- `useClusterLabels` is a react-query hook: the page and the map both
  mount it with the same key, so the ~700 KB hierarchy is fetched once
  (it used to be downloaded and parsed twice).
- **Progressive thumbnails are density-gated**
  (`Visualization/utils/thumbnailGate.ts`). The dataset-size cutoffs
  (`thumbnailCutOff` = 5 / 6 / 10 / 18 for < 1k / < 10k / < 100k / more
  points) still reveal tiles, but map coordinates are fitted to the
  window, so at those zooms the viewport covers `window / 2^cutoff` world
  units of a map a few hundred units wide — a 20k-point map had ZERO
  points on screen at its cutoff. Tiles now also show, from
  `min(previewCutOff, 6)` on, whenever at most `THUMBNAIL_DENSITY_CAP`
  (40) points are strictly inside the viewport (hysteresis to 60), counted
  on the same culled set the title layer uses; `thumbnailsShowing` in
  `Visualization/index.tsx` is the one definition the dot, thumbnail,
  placeholder, hovered-tile and title layers read. Show Thumbnails
  (force) is unchanged. The atlas itself comes from
  `Visualization/hooks/useAtlas.ts`, which re-polls `/atlas` while the
  server says `pending` (a v2 dataset still building its tiles). **The
  per-atlas layers stay mounted while hidden** (`utils/thumbnailLayers.ts`,
  `planAtlasLayers`: an atlas with a tile for any point gets its layer with
  the empty array and `visible: false`), because deck.gl frees an
  IconLayer's atlas texture when the layer leaves the layer list and the
  server serves the PNGs `no-cache`: dropping the layers while hidden made
  every zoom-in re-download, decode and upload every atlas, the seconds
  between the title band switching and the tiles appearing. With the layer
  resident the texture loads once, at open. `client/perf/thumbnails.mjs`
  checks that in headless Chromium against a synthetic atlas (exit 1 = the
  regression); `utils/__tests__/thumbnailLayers.test.ts` pins the plan.
  **A tile, its title and its placeholder stack as one unit**
  (`utils/stackOrder.ts`): every point's depth is its rank in
  `formattedData` (`useStackRanks`, extended in place while the stream
  appends) spread over `STACK_Z_SPAN`, clicked items lifted above every
  rank, and the three layers share `stackModelMatrix(zoom)`, which cancels
  the orthographic view's 2^zoom on z so the depth holds at every zoom
  (the view clips at ±1000). Before this, every title drew over every tile,
  so a covered tile's title poked through the tile covering it. Any layer
  drawn AFTER the tiles (topic / hierarchy / axis labels, the sisters'
  pickable point layers) sets `parameters: { depthTest: false }` or it ends
  up behind them; the layers drawn before them are unaffected.
  `utils/__tests__/stackOrder.test.ts` pins the depths and the matrix.
### Map rendering performance at 100k+ points

`client/src/components/Visualization/index.tsx` re-renders on every
pan/zoom frame (viewState is React state) and hands deck.gl a fresh layer
list each time, so the rule is: nothing O(n) may run per render or per
deck.gl update unless its own inputs changed. The pieces that enforce it:

- **Per-point detail layers are viewport-culled** (`utils/viewportCull.ts`).
  The title TextLayer, thumbnail IconLayers and the placeholder layer get
  only the points inside the viewport (+50% margin) while they are
  visible, and a shared empty array (`EMPTY_POINTS`) while hidden; Show
  Thumbnails keeps the full list (it draws a tile map). Feeding them every
  point laid out ~45 glyphs × 120k titles at load, on every colour change
  and — because deck.gl forwards the `getText` trigger nested inside the
  background sub-layer's `getBoundingRect` trigger, where an array is
  compared by identity — on every zoom tick, for an invisible layer. That
  trigger is a primitive string now (`previewTextSignature`); keep it so.
- **The dot layer uses typed-array attributes** (`utils/pointBuffers.ts`,
  `layers/PointsLayer.ts`): positions, fill/line colours, filter values,
  radii and outline widths are built in tight loops, each memoised on its
  own inputs, and passed as `data.attributes`; `PointsLayer` resolves
  `info.object` for picking. The accessor functions stay on the props for
  the organized-grid layers and as the documented colour rules — the
  builders must match them (`__tests__/pointBuffers.test.ts` pins both).
- **updateTriggers elements must be reference-stable** (deck.gl diffs each
  element by identity): no `viewState`, no `hoveredObject`, no inline
  arrays/objects (`collisionTestProps` are module constants); hover
  highlight is deck's `autoHighlight` / the dedicated `hovered-*` overlay
  layers, never a per-point recolour.
- **Stores are read through selectors** here, in the page component
  (`features/visualization.tsx`) and in `useColorMaps`: a whole-store
  `useXStore()` re-rendered the entire page on every `hoveredLegendKey`
  (per hover) and `timelineRange` (per slider tick) write. The dot layer's
  `filterRange` depends on `scatterFilterRange` directly — it used to
  update only because the parent happened to re-render.
- Sisters-view derivations (`buildSisterData` & co.) only run in the
  sisters display mode; the contour extent is memoised separately from the
  throttled timeline window.

Measure before changing any of this: `client/perf/run.mjs` mounts the real
page against a synthetic 120k-point dataset in headless Chromium and prints
main-thread time, React commits and CPU-profile attribution per
interaction (`client/perf/README.md`); `perf/diagnose.mjs` lists which
deck.gl attributes one interaction invalidates.

### Legend search dims the map

Typing in the legend's search box (`client/src/components/Legend`) does
more than filter the rows: every category that survives the search keeps
its colour on the map and every other point grays out, the same treatment
metadata filters and keyword search give their non-matches. The row filter
and the published key set share one set of predicates
(`Legend/legendSearch.ts` — `buildLegendSearchKeys` for the mode the legend
is rendering: discrete, metadata-discrete, or hybrid `datasetId:category`;
null = no search), stored as `legendSearchKeys` on
`useVisualizationSelectionStore` (reference-stable for equal sets, so
deck.gl's update triggers don't churn). The map (`Visualization/index.tsx`,
`isDimmedByLegendSearch`) checks it FIRST in the dot, thumbnail and title
colour getters so the search intersects with every other highlight; a point
already invisible (legend circle toggled off, or outside a selected topic's
members) stays invisible rather than reappearing gray. Continuous colouring
has no rows and never dims. The Legend clears the key set on unmount.
`getLegendKeyForPoint` is the single per-point → legend-row resolver (hover
lift and search share it): hybrid composite keys only while the legend
lists hybrid rows, sub-cluster labels only in the single-dataset list.
Tests: `client/src/components/Legend/__tests__/legendSearch.test.ts` and the
legend-search scenarios in
`client/src/components/Visualization/utils/__tests__/pointBuffers.test.ts`.

### The guide

The "?" button in the home screen's header action cluster (beside the AI
Settings gear, `components/GuideModal/GuideButton.tsx`) and the "?" beside
the About ⓘ in the map's timeline bar (`BottomNav`) open `GuideModal`,
on every brand: two tabs, **Viewing** (what the map is and how to explore
it — zoom/pan, labels at every scale, click a point, the timeline,
colours, search, navigating back) and **Uploading** (how to bring your
own data, step by step, and what the deployment does with it). Every
string is data in `lib/brand/guide.ts`, one entry per brand, so the three
products describe the same engine in their own words (Mirror: videos,
platforms and the three export routes; filescape: a folder on your Mac)
and each Uploading tab says what that deployment actually does with an
upload — since ADR-077 nothing a user uploads is public unless an
administrator publishes it, so the guide never promises otherwise. Tenant
users (ADR-053) get the guide without the Uploading tab
(`showUploading={false}`); `initialTab` opens it on either tab. A brand
may add an **About** tab and set the tab `order`: Mirror folds its About
sheet into the guide (Downloading your data · Exploring your mirror ·
About, from `lib/brand/mirror/about.ts`) and has no separate About button. The look
is `GuideModal.module.css`: the platform block speaks the home screen's /
landing's design language through `--g-*` tokens (mirroring `--home-*`,
light theme overridden once on the backdrop) and each other brand
re-points those tokens under `html[data-brand]` (same pattern as
`InfoModal`). No recording: the guide is text only. Tests:
`components/GuideModal/__tests__/` (platform, Mirror and filescape
builds) and `BottomNav/__tests__/BottomNav.guide.test.tsx`.

### Renaming a dataset

Owners rename from the home screen: the pencil-in-circle button beside
the tile name (`client/src/components/HomeApp/DatasetTileName.tsx`)
swaps it for an inline input with save (Enter / check) and cancel
(Escape / cross). It calls `PATCH /dataset/{id}/name`
(`{"name": "..."}`; owner-only via `require_dataset_owner`; trimmed,
internal whitespace collapsed, non-empty, ≤ 255 chars → else 422). The
slug never changes, so dataset URLs stay valid, and every surface that
shows the name (tile, top nav, page title, comparative panel) reads it
off the dataset record, so no other client state carries a copy — the
home screen just updates its list optimistically and invalidates the
`['datasets']` react-query cache. The tile's owner actions (pause ·
lock · ×) live in a `.tileActions` flex row beside the metadata column
rather than floating over it, so tile text can never run under them.

### Home screen look, and deleting several datasets at once

**On the Mirror build the home screen is its own screen** (ADR-074
addendum, after `mirror-design/mirror-home.html` — design handoff, not in
this repository): `HomeApp` returns
`components/brand/mirror/Home.tsx` when `ACTIVE_BRAND.slug === 'mirror'`
and hands it the same list, polling, progress and handlers (presentation
only). Glass tiles per mirror (a seeded sample-map preview, not the
dataset's points; inline rename; the video count; Open / Delete with the
confirm inside the tile), building and failed states, and a privacy foot
with "Delete all my data" (inline confirm, the same sequential DELETE as the
bulk delete). The single and bulk deletes are split into a confirm step
and `runDeleteDataset` / `runBulkDelete` so Mirror can confirm inline. The
about sheet on Mirror is its
own story in the landing's words (`lib/brand/mirror/about.ts`: what it
is, the five stages, the three exports, privacy, links, the TMDB notice +
disclaimer). The TMDB notice is rendered by
`components/brand/mirror/TmdbAttribution.tsx` (About sheet, guide footnote,
and under Netflix rows in the selection panel): TMDB's terms want their logo
beside the sentence, the logo file is TMDB's and is not in the repository, so
`next.config.js` sets `NEXT_PUBLIC_TMDB_LOGO` only when a deployment has
placed the official SVG at `client/public/brand/mirror/tmdb.svg`
(`docs/third-party-terms.md`). The landing's study results carry counts but
no participant quotations (the quoted participants were 13 to 16). The platform renders byte-identically; filescape keeps the
platform's screen and behaviour in its own material and words (see
"filescape app chrome" under Branded deployments);
`HomeApp/__tests__/HomeApp.brandChrome.test.tsx` pins all three.

The home screen (`client/src/components/HomeApp`, `styles/Home.module.css`)
speaks the platform landing's design language: hairline (1px) borders, 6px
radii, Geist for text and Geist Mono for eyebrows and controls, deep
indigo / violet glows on near-black, warm paper in light mode. The tokens
are CSS variables on `.container` (`--home-*`, mirroring
`brand/platform/tokens.css`, which is scoped to the landing and not loaded
here); the light theme overrides them once, so no rule carries its own
light-mode colours. The header tile is an eyebrow pill (`● <brand> · N
datasets`) with the gear and a 34px logo at the right, the lowercase
wordmark on one line, the bulk-delete row, then the search / sort inputs.
Tiles show the day (full timestamp in the span's tooltip), the point count
and, lowest in the hierarchy, the dataset id (`id 42`, mono, dimmer)
top-left, the owner's circular controls top-right, the name bottom-left in
sentence case; owned tiles carry a violet hairline, busy tiles an amber
one, errored tiles a red one (no filled backgrounds). The login / upload /
about tiles are dashed with a mono eyebrow. Scrollbars on these surfaces
are thin and track-less (`scrollbar-width: thin` + the webkit rules).

**The connected surfaces carry the same language**, each through its own
token block so the light theme is one override:
- **AI Settings modal** (`components/AISettingsModal/*.module.css`, `--m-*`):
  hairline panel, mono section eyebrows, providers as hairline pills (the
  active one accent-rimmed), dark hairline selects / inputs, Save inverted,
  Cancel a hairline pill. The ADR-056 tier banners and their buttons are
  classes now (`tierBanner`, `tierBannerAdmin`, `tierNote`, `tierButton`),
  not inline styles.
- **About sheet** (`components/InfoModal`, `--a-*`): on the PLATFORM build it
  is the expanded story — eyebrow, heading, the hero lead, the About
  paragraphs, "The research", the three investigations, "The engine",
  Publications and Learn more — every string in
  `lib/brand/platform/about.ts`, which draws on `landing.ts` so the landing
  and the sheet never disagree; Mirror and filescape keep their short
  text, each in its own look (the `html[data-brand='mirror']` and
  `html[data-brand='filescape']` blocks; filescape adds a glyph / "About
  filescape" / tagline head and points at New landscape instead of
  "upload"). The
  backdrop, the Close pill and Enter / Space on it all close.
  `InfoModal/__tests__/InfoModal.test.tsx` pins the three.
- **Upload page** (platform branch of `app/upload/UploadPage.tsx`): the
  `<main>` carries `llUpload` and imports `styles/upload-theme.css`, a
  scoped sheet laid OVER the shared Tailwind primitives (ui/tabs, ui/button,
  ui/form, the drop zones, every tab's form) without touching their markup
  or handlers — every rule is `.llUpload` + a role / element / attribute
  selector, so it beats a utility (0,1,0) without `!important`, and the
  attribute selectors key on the utilities the forms use for MEANING
  (`bg-custom-blue-500` = primary → inverted pill; `bg-custom-gray-200` /
  `border-custom-gray-100` / `bg-white` = secondary → hairline pill;
  `border-dashed` = drop zone; `bg-red-900` / `bg-green-900` = notices).
  The page chrome (eyebrow + wordmark title, "← back to datasets") is the
  only markup that changed. Mirror and filescape return their own screens
  before the wrapper and are untouched; the page now also follows the light
  theme (it used to be black regardless).

**Multi-select delete.** Every dataset tile the signed-in viewer OWNS
carries a ring toggle first in its action row (busy tiles included — the
confirm says how many it will stop; a tile already `deleting` has none,
its × stays as the retry; the native checkbox is visually hidden, the ring
is its label). The header's mono row `SELECT ALL · DESELECT ALL ·
● DELETE SELECTED (N)` sits under the wordmark: Select all ticks the owned
tiles currently SHOWN (after the search filter), the selection itself
survives a search change, and the three are disabled when they would do
nothing or while any delete (single or bulk) is in flight; the dot on
Delete lights red once something is selected. The batch is the same
owner-only `DELETE /dataset/{id}` the × issues, run ONE AT A TIME (each is
the server's full cascade) with a `Deleting i of N: "name"...` overlay; a
failure is recorded and the batch moves on, the failed ones stay ticked
and are listed in the error overlay. No server change. The pure half (who
is selectable, button state, confirm text, the sequential runner) is
`client/src/components/HomeApp/bulkSelection.ts`; ticking never navigates
(the label swallows the click). Tests:
`HomeApp/__tests__/bulkSelection.test.ts`,
`HomeApp/__tests__/HomeApp.bulkDelete.test.tsx` (mounted, fetch-mocked,
with the single-× and tile-navigation regressions; its `mount` waits for
the list refetch, because the SSR list renders first and is swapped for
"Loading datasets..." a tick later).

### Tenants & Iframe SSO

`Tenant` (in `shared/database/models/auth.py`) represents a SaaS
partner that integrates via push sources + iframe embedding. Each
tenant holds an HMAC secret (backend ingest auth) and an RS256 JWT
public key (iframe SSO). Each partner user becomes an independent
`User` row pinned to `(tenant_id, tenant_external_id)`.

```bash
# Provision a tenant. Prints HMAC secret + RS256 private key once.
make tenant create name="Acme"
make tenant rotate-keys slug=acme
make tenant list
```

Backend ingest endpoints live under `/tenants/{slug}/sources/{type}/...`
and verify `X-Tenant-Signature-256: sha256=<hex>`. Iframe SSO routes
through `POST /v1/auth/tenant-exchange` (verifies tenant JWT → mints
NextAuth-compatible JWT) → `POST /embed` (sets the authjs cookie,
redirects to `/app`). CSP `frame-ancestors` is per-route; configure
allowed origins via `EMBED_FRAME_ANCESTORS`.

### Algorithmic Mirror upload door

`POST /merge_social_media_files_to_sparse_csv` (app server) is the Mirror
deployment's only ingest path: one file per platform — YouTube
`watch-history.html`/`.json`, TikTok `user_data.json`/`Watch History.txt`,
Netflix `ViewingHistory.csv`/`ViewingActivity.csv`/`.numbers` — parsed by
the `parse_*` functions beside it, merged newest-first (`_sort_and_limit`,
`max_<platform>_upload` caps; TikTok defaults to 2000), written as a
`title,text,date,group,image,link` CSV and handed to `upload_sheet()` as a
plain function call (so the sheet door's own gate never fires — ADR-074).
Contract: 401 anonymous (before any parsing), 400 unsupported extension,
422 parser failure (naming the platform and file) or nothing parseable,
200 `{"status": "success", "slug", "dataset_id", "engine"}` + a `pending` dataset
row with `notes="algorithmic_mirror_dataset"`.
Netflix ships its CSV with a UTF-8 BOM (read as `utf-8-sig`, else the
header is `\ufeffTitle` and every title is empty); Takeout puts the locale
verb in JSON titles (`Watched …`, `Vous avez regardé …`, `… angesehen`,
`… を視聴しました`) — stripped by `_clean_youtube_title` — and marks ads
"From Google Ads" (JSON: `details[].name`; HTML: the entry's caption cell,
read per `outer-cell` group by `_youtube_html_entries`) — dropped on both
paths, as are JSON removed videos with no `titleUrl`. `parse_date` must
stay silent per row (a real export is 10k–100k rows); non-English Takeout
HTML dates (`28 mai 2025`, `3 de junio de 2025`, `28. Mai 2025`,
`2025年7月2日`, `2025. 7. 2. 오후`) go through `_normalize_localized_date`
only after the English shapes fail. `max_<platform>_upload` < 1 is a 422.
Processing side: `parallel_processor` runs
`algorithmic_preprocessing_pipeline` (Enrich: YouTube Data API / TikTok
oEmbed captions / TMDB; Harmonise: one chat call per row) BEFORE
`process_queue`. It reports through the pipeline's own
`send_progress_update` as steps `ENRICHING` / `HARMONIZING` (step 1 of 12
with a `fraction`, so the tile shows "Fetching titles… · 312/2000 TikTok
videos" from the first second instead of a bare `pending` for the hour a
real export takes), and runs every synchronous stage via
`asyncio.to_thread` — it used to block the processing server's event loop,
which also serves `/progress` and the WebSocket (the browser's 1006
reconnect loop during a build). TikTok captions come from oEmbed
(`algorithmic_mirror/tiktok_pipeline.py`: `tiktok.com/oembed?url=
https://www.tiktok.com/video/<id>`, one request per unique ID, 8 at a time,
retries on 429/5xx, a 15-minute budget — `TIKTOK_CONCURRENCY`,
`TIKTOK_REQUEST_TIMEOUT_SEC`, `TIKTOK_ENRICH_BUDGET_SEC`), not a headless
browser per video (TikTok throttled that into hours); @handles are cut
there, the creator name is never kept, and a video with no caption
(deleted / private) is dropped. Every row then goes through
`text_cleanup.clean_text` (hashtags, emoji, @handles, bracket tags,
Netflix season boilerplate, platform words; placeholder rows dropped) and
the harmonisation rewrite produces ONE short English phrase (translated,
private people → generic roles, public figures kept), the style a
text-only platform classifier found least platform-revealing.
Tests: `tests/test_mirror_tiktok_enrichment.py`,
`tests/test_mirror_text_cleanup.py`. `YOUTUBE_API_KEY` / `TMDB_API_TOKEN` unset
is a warning, not a failure (the terms those services and the TikTok
lookup put on an operator are in `docs/third-party-terms.md`).
Harmonisation calls the deployment's
configured chat model (`get_chat_model()` — AI Settings → `CHAT_MODEL`),
never a hard-coded name (it used to send `gpt-4o` to whatever provider was
configured: a 404 per row on an Anthropic deployment); a failed row keeps
its raw text, failures are logged per batch not per row, and when every
row of the first batch fails the rewrite is skipped for the rest with one
loud error naming `CHAT_PROVIDER` / `CHAT_MODEL`. The stage hands its
enriched rows to `process_queue` in memory (`preloaded_rows`) instead of
letting it re-read `converted_data.csv`: on GCS the read right after the
overwrite returned the cached raw export, so every row embedded as "nan".
`upload_csv` stores GCS CSVs with `Cache-Control: no-store`
for the other rewrite-then-read paths (append, reprocess). Tests:
`tests/test_mirror_preprocessing_progress.py`,
`tests/test_storage_upload_csv.py`.
Fixtures (synthetic,
PII-free; real TikTok exports carry phone numbers and IPs) in
`tests/fixtures/mirror_exports/`; suite `tests/test_mirror_upload.py`, run
on its own by `.github/workflows/mirror-upload.yml` (deps missing → fail,
not skip). The client (`useDatasetUpload.handleSocialMediaProceed`) shows a
4xx's string `detail` as the toast (`lib/serverDetail.ts`); a 401 sends the
visitor to sign in. The Mirror upload screen shows the POST's byte progress
(`xhr.upload.onprogress`) and, once accepted, confirms in place instead of
jumping to `/upload-progress`; it promises an email only when `GET /v1/app`
says `email_notifications` (a provider is configured). The ready / failed
mail for a Mirror dataset (`notes` marker) goes out as a plain message
through `sender.send_email` when the SendGrid templates are unset
(`tests/test_mirror_ready_email.py`). Behind nginx, an HTML error page signed
`nginx/1.x` on this POST is nginx's own (body spool to
`client_body_temp_path`, `client_max_body_size`) — see
`nginx/example.mirror.conf`.

### Transferring a dataset between deployments

`scripts/transfer_dataset.py --source-env A.env --target-env B.env
--dataset <id|slug> [--dry-run] [--mode move --confirm-move <id>]` copies
one dataset from one deployment to another without re-embedding, on
either engine. Every owned row is inserted with fresh ids and every
id-bearing field rewritten. Legacy: `dataset`, reducers + association,
`object`, `topic`, the object↔topic association, `reduced_object`,
`reduced_topic`, `centroid_embedding`, `cluster_label`,
`concept_projection` + variants, `metadata-table-{id}`; sister groups
renumbered above the target's highest (`centroid_embedding` keys on
them), `object.image` thumbnail URLs, `object.link` public content URLs,
label parents and `member_object_ids`, concept `exemplar_spec.object_ids`,
`reducer.projection_variant_metadata`. v2: `source`, `embedding_space`,
`item`, `item_version`, `chunk_set`, `chunk`, `metadata_field`,
`chunk_embedding`, `item_embedding` (pgvector columns travel as their text
form), `space_alignment`, `projection` (`aligned_to`, `params.reducer_id`
/ `concept_projection_id`, `model_ref`), `projection_point`, `topic_set`,
`topic_node` (parents), `topic_member`, `item_topic_extraction`, plus the
legacy-shaped `cluster_label` / concept rows v2 writes with WIRE ids
(`item.id + 10^12`); jobs, the event feed and Generate conversations are
history and are not copied. Object storage: `data/{slug}/` and
`thumbnails/{slug}/` under the target slug with per-unit PNGs renamed and
`atlas_metadata.json` re-keyed (merged when the prefix is shared),
`v2/raw/{id}/` and `v2/projections/{id}/{pid}/` under the new ids. The
copy is stamped in `dataset.settings.copied_from`, so a re-run only
finishes the bucket sync and re-verifies. Every reflected JSON column is
set `none_as_null` (`none_as_sql_null`): SQLAlchemy writes a Python `None`
into a reflected JSON column as the JSON literal `null`, which `IS NULL`
does not match, and `get_primary_reducer` filters on exactly that — every
legacy dataset copied before this fix had no primary reducer on the
target, so `/data/bounds` answered `total: 0` and its map drew no points
(repair: `UPDATE reducer SET projection_variant_metadata = NULL WHERE
projection_variant_metadata::text = 'null'`). An identical clone on the target
(same slug, creation time and unit count) is skipped; owners are matched
by email and created from the source's user row when missing; live
sources land paused; non-complete datasets (`--allow-incomplete`) and
differing Alembic heads are refused. A new dataset-owned table must be
added to the script's copy, delete and count lists:
`tests/test_transfer_dataset.py` (SQLite, legacy lane) and
`tests/test_transfer_dataset_v2.py` (pgvector Postgres via
`TEST_DATABASE_URL`, v2 lane) pin the plans to the models and run the
whole thing against directory buckets. The script reads the deployments'
`.env` files directly (Cloud SQL connector, local Postgres or
`DATABASE_URL`; `gcp`, `minio`/`s3` or a `local` directory store),
reflects every table in one pass (per-table autoload over a Cloud SQL
public IP cost minutes) and imports nothing from `shared`, so it also runs
from a checkout with only `sqlalchemy pg8000 cloud-sql-python-connector
google-cloud-storage minio` installed; by default it logs datasets by id
only (`--log-names` adds slugs and emails).

### Session gate on the upload routes

Creating a dataset needs an owner, so every upload endpoint answers 401
"Authentication required to upload datasets" for an anonymous caller. The
Next middleware is what keeps a visitor from reaching the upload screens
only to hit that at the POST, and it does so through two unit-tested pure
modules:

- `client/src/lib/routeGuard.ts` — `requiresAuth(pathname)` over
  `/upload`, `/upload-progress`, `/csv-preview`, `/files-preview`
  (`/app` and `/embed` stay open; the embed POST sets the cookie itself).
  Reserved routes are matched BEFORE the `/[dataset]` slug shape — they
  are all single-segment paths, so an earlier "don't gate dataset routes"
  test swallowed every one of them and the gate never fired.
- `client/src/lib/sessionToken.ts` — `hasValidSession(cookies)`. Do NOT
  use `getToken()` from `next-auth/jwt` here: `lib/auth.ts` overrides
  `jwt.encode`/`decode` to emit a plain HS256 JWS (so PyJWT can verify it
  server-side), while `getToken` decrypts a JWE and defaults to the
  non-`__Secure-` cookie name — it returns null for every request, signed
  in or not. With no `AUTH_SECRET` in the client container the check
  fails CLOSED (every gated route redirects to sign-in, one error is
  logged) and `lib/auth.ts` refuses to load at all outside `next build`,
  so a deployment that forgets the secret fails loudly instead of
  accepting forged cookies.

A gated request redirects to `/app?login=true&next=<path>`; `HomeApp`
opens the login modal on `login=true` and routes to `next` (validated by
`safeNextPath`) once the session lands. Algorithmic Mirror's landing CTA
links straight to `/upload`, so this is that product's whole entry path.

The home screen itself needs no session: `GET /dataset` answers an
anonymous caller with every PUBLIC dataset (200), the same way a public
dataset's map opens without signing in; a session only adds the caller's
own (private) rows. Do not gate the list with a 401: that empties `/app`
for every visitor, because both the server-rendered list
(`app/app/actions.ts`) and the client refetch swallow a non-OK response as
"no datasets".

### Field maps on the sheet door

`POST /upload/sheet` takes `field_map` keyed by the PROCESSOR names
(`title`, `text`, `date`, `group`, `image`, `link` → source column), but
`POST /infer_columns` answers in the column picker's vocabulary
(`embedding`, `color_assignment`, `image_url`, `link_url`, `null` for no
match). The web UI and the MCP client translate; a script that forwards
the inference verbatim used to build a dataset with no tiles and no links
(the identity pass saw the `image` column as already mapped under
`image_url` and never mapped it as the image field — the image URLs ended
up as a metadata column, and the v2 `thumbnails_v2` job skipped with "no
image chunks"). `normalize_field_map` (`app_server/utils/field_utils.py`)
now renames the concept keys, drops null / blank answers, and lets an
explicit canonical mapping win; the identity pass never overwrites a key
that is already mapped (a column merely CALLED `image` cannot clobber
`image: poster`). When a v2 dataset has no image chunk but a metadata
column named like one (`image`, `image_url`, `thumbnail`, …) holds http
URLs, the thumbnail job's skip is a WARNING naming the column and the fix.
Tests: `tests/test_field_map_normalization.py`, the infer-vocabulary cases
in `tests/test_default_engine_doors.py`, `tests/test_thumbnails_v2_job.py`.

### Programmatic API Access (Personal API Keys)

Any signed-in user can mint a personal API key from `/account` and
drive every protected endpoint from a script. ADR-054 + spec
in `docs/spec-api-keys.md`.

```bash
# Header for any protected endpoint:
curl https://your-deploy/api/v1/auth/me \
     -H "Authorization: Bearer lk_live_<32 hex>"
```

The auth resolver tries the API key first (prefix-shortcut on
`lk_`) then falls through to the existing NextAuth JWT path —
endpoint signatures don't change. Server stores SHA-256 hash + a
16-char prefix; the full key is shown once at creation.

Key management itself (`POST/GET/DELETE /v1/auth/api-keys`)
deliberately requires a NextAuth session cookie; API keys cannot
mint or revoke other API keys.

### Agent-friendly Access (MCP + device-code auth)

ADR-055. Layered on top of personal API keys to make the API
drivable by LLM agents from just a deployment URL.

```bash
# OAuth-style device-code bootstrap (no password):
curl -X POST https://your-deploy/api/v1/auth/device/start -d '{}'
# → { device_code, user_code: "ABCD-1234", verification_url, ... }
# User opens verification_url, types user_code, approves.
# Agent polls until status=approved, gets api_key.
```

The `python/` directory ships the `latentlab` PyPI package; its
`latentlab.mcp` submodule is the MCP server exposing typed tools
(`latentlab_login`, `latentlab_upload_csv`,
`latentlab_wait_for_processing`, `latentlab_dataset_url`, etc.)
that MCP-aware hosts (Claude Desktop, Claude Code, Cline) can
mount via `python -m latentlab.mcp`. The first call to any tool
runs the device-code flow if no key is cached at
`~/.config/latentlab/credentials.json`. The top-level `latentlab`
namespace is reserved for a forthcoming sync REST SDK.

`GET /api/` returns a discovery manifest pointing at the OpenAPI
spec, auth scheme, device-code bootstrap, and most-used operations.
`docs/agent-quickstart.md` is an LLM-targeted recipe walking
through "upload a CSV, wait for processing, return the map URL."

### Processing Pipeline (12 Steps)

Located in `/processing_server/dataset_processor.py`. Two modes are supported:

**Bottom-up (default, `TOPIC_MODE=bottom_up`):**

1. INITIALIZING - Validate input and setup
2. DOWNLOADING_DATA - Fetch data from source
3. CREATING_DATE_PARSER - Parse date formats
4. CONVERTING_DATA - Convert to internal format
5. GENERATING_EMBEDDINGS - Generate AI embeddings (batch processing)
6. EXTRACTING_TOPICS - Extract topics using LLM (O(n) per-item calls)
7. PROCESSING_TOPICS - Generate topic embeddings
8. STORING_DATA - Save to database
9. GENERATING_THUMBNAILS - Create image thumbnails
10. CREATING_REDUCER - UMAP dimensionality reduction
11. CLUSTERING - K-means or HDBSCAN clustering
12. FINALIZING - Clean up and notify completion

**Top-down (`TOPIC_MODE=top_down`):**

Steps 1-4 same as above, then:
5. GENERATING_EMBEDDINGS - Generate AI embeddings only (no parallel topic extraction)
6. STORING_DATA - Store objects early (UMAP needs them in DB)
7. CREATING_REDUCER - UMAP dimensionality reduction
8. CLUSTERING - HDBSCAN clustering on high-dim embeddings
9. EXTRACTING_TOPICS - Sample cluster representatives, LLM-label each cluster (O(k) calls)
10. PROCESSING_TOPICS - Store topics at cluster centroid 2D coordinates
11. GENERATING_THUMBNAILS - Create image thumbnails
12. FINALIZING - Clean up and notify completion

Configuration: `TOPIC_MODE`, `CLUSTERING_METHOD` env vars or `dataset.settings` JSON. See `docs/adr/adr-046-hdbscan-topdown-topics.md`.

Progress updates are sent via WebSocket to the client in real-time.

**Step 2 and the OCR parser service.** `get_data_from_folder` sends the
parser (`OCR_PARSING=true`) documents, spreadsheets and — unless
`PARSER_VISION_EMBEDS` embeds them directly — images. Plain-text and code
files (`PARSER_TEXT_TYPES`: `.md`, `.txt`, `.py`, `.json`, `.html`, …) are
read directly by the legacy branch instead: the parser's `TextHandler` is
`read_text()` plus a chunker whose output the pipeline discards (it keeps
`text` and re-chunks with `tokenize_divide_text`), and the cloud stack
serialises parser calls (`PARSER_BATCH_SIZE=1`, one in flight), so a text
corpus of N files used to be N sequential round trips — a 1,783-file
Markdown repo sat in step 2 for days at ~2 min/file while reading it takes
seconds. `PARSER_TEXT_FILES=true` restores the old routing; `PARSER_EMBEDS=
true` still sends text (the embed is parser-side). The routing predicate is
`utils/parser_routing.py` (`parser_skip_reason`). Step 2 also reports
WITHIN the step now: `parse_files_batch(on_progress=…)` calls back per
sub-batch, `utils/step_progress.py`'s `ThrottledProgress` bounds that to one
report per 2 s plus the final one, and `threadsafe_reporter` bridges it from
the `asyncio.to_thread` worker onto the loop, so `/progress` reads
`Preparing data · n/N files parsed` with an advancing `last_updated` (a
folder dataset enters step 2 at fraction 0, i.e. 8 %, and climbs to 17 %).
The batch log lines carry elapsed seconds (`[n/total] <file> — ok (+12.3s)`,
`… files succeeded in 12.4s`) so a slow parser is diagnosable from the
processing-server log alone. Tests: `tests/test_parser_routing.py`,
`tests/test_step_progress.py`.

**Step 9 renders PDF tiles with pypdfium2** (`render_pdf_page` in
`processing_server/utils/thumbnail.py`): PDFium ships inside the wheel, so
it works in the desktop app, which bundles no poppler — every PDF tile
there used to fail with "Unable to get page count. Is poppler installed
and in PATH?", and a folder of PDFs produced no atlas at all.
pdf2image/poppler is the fallback where it is installed (the Docker
images). When supported files produced no tile at all the stats line is
followed by an ERROR naming the dataset, since an empty map in both
thumbnail modes otherwise reads as a viewer bug.
Tests: `tests/test_thumbnail_pdf_render.py`.

### Database Models

Key tables are defined under `/shared/database/` (`*_table.py`; auth models in `models/auth.py`):
- `datasets` - Dataset metadata
- `objects` - Individual data points with embeddings
- `topics` - Extracted topics with embeddings
- `object_topic_associations` - Many-to-many relationships
- `reduced_objects` - UMAP-reduced 2D/3D coordinates
- `reduced_topics` - Reduced topic coordinates
- `reducers` - UMAP reducer configurations
- `users` - User authentication

## Configuration Notes

### Branded deployments (ADR-074)

One codebase deploys as one of three products, fixed at process start:

```bash
LATENTLAB_APP=platform      # platform (Latent Lab) | mirror (Algorithmic Mirror) | filescape
# LATENTLAB_SURFACE is web on Docker (default); the Electron launcher forces electron.
```

`shared/app_registry.py` is the source of truth for the display name, default
theme and — the part that matters — which ingest doors each (app, surface)
exposes:

| app       | web                                                                  | electron                                     |
|-----------|----------------------------------------------------------------------|----------------------------------------------|
| platform  | sheet, folder, live-url, live-folder, generate, tenant-push          | sheet, folder, live-url, live-folder         |
| mirror    | mirror                                                               | mirror                                       |
| filescape | *(none)*                                                             | folder, live-folder, mail                    |

The `mail` door (Apple Mail on this Mac, ADR-082) is filescape's alone, and
only in the desktop app. The social-media door is the Mirror product's alone: Latent Lab never
shows the Algorithmic Mirror tab, on either surface.
`app_server/app_gating.py` enforces that at the HTTP boundary as a
**route dependency** on every ingest endpoint (never a body check: the
social-media merge endpoint calls `upload_sheet()` directly). `GET /v1/app`
publishes the same allowlist; the upload page renders exactly that tab set.
**Brand rule — the wordmark is `filescape`, lower-case f**, everywhere it
appears as a name: app bundle (`filescape.app`), DMG (`filescape.dmg`),
`display_name`/`displayName`, nav and footer wordmarks, labels, the
`Release filescape` workflow. The one exception is running copy where the
word begins a sentence ("Filescape indexes them in place."). `Latent Lab`
and `Algorithmic Mirror` are unaffected.
Filescape exists only as the DMG — on the web surface it opens no doors at
all (the middleware sends every non-landing path back to `/`; set
`FILESCAPE_DMG_URL` to make the download button live). Because that leaves
the app server carrying nothing but the DMG URL, the client also takes
`NEXT_PUBLIC_FILESCAPE_DMG_URL` as a build-time fallback
(`client/src/lib/brand/dmg.ts`; the API value wins when one is served), so
a filescape landing can deploy as the client container alone
(`docker-compose.filescape.yaml` / `make env filescape` + `make run
filescape`; the base file's `client` carries a `depends_on` on the
backend, so it is not the one to use) — no app server, no database, no
credentials on a public host. The filescape landing credits the engine by
name; `NEXT_PUBLIC_LATENTLAB_ENGINE_URL` (build-time, no default) turns
those two mentions into links to a Latent Lab deployment, and they are
plain text when it is unset. The platform's root page is the project's
public research landing (`client/src/components/brand/platform/Landing.tsx`,
design handoff v2): a nav with the Human / Agent switch and a light/dark
toggle (both persisted per browser, `AudienceContext.tsx`; `?as=agent`
forces agent mode), the hero over the latent-landscape canvas
(`ScrollField.tsx`), the For-agents MCP band (`AgentMcpPanel.tsx`, which
derives "this deployment" from `window.location.origin`), three
investigations whose visuals are live engine views drawn on canvas
(`demos/EngineDemos.tsx`, content in `demos/content.ts`; the handoff's
beat timing, no video files), About, the consortium partner strip,
Publications, Join the team with the contact card, Learn more and the
footer. Type is a human / machine split: Geist for the hero statement, nav,
buttons and chips, Geist Mono for captions and code, Cormorant Garamond
(loaded in `app/layout.tsx`) for every other heading and paragraph; no
italics. Theme tokens are scoped to `.llRoot` in `tokens.css`; a module
rule that depends on the theme must be written
`:global(.llRoot[data-ll-theme='light']) .x`. Every string, link and member
logo is data in `client/src/lib/brand/platform/landing.ts`, so a fork edits
one file; the logo PNGs under `brand/platform/assets/` are normalised to a
black mark on white so one filter + blend rule renders them mono in both
themes. Two Chromium quirks the code works around: a `backdrop-filter`
element over a `<canvas>` or inside a transformed frame paints its blur but
not its content unless it has its own compositing layer (`transform:
translateZ(0)` beside every blur), and a blended logo needs
`isolation: isolate` on its cell. Algorithmic Mirror
opens only the social-media door; its landing offers "Explore a sample map"
only when `MIRROR_SAMPLE_DATASET_SLUG` names a public dataset. The client
bakes `NEXT_PUBLIC_LATENTLAB_APP` / `NEXT_PUBLIC_LATENTLAB_SURFACE` at build
time (Dockerfile build args / `build-client.sh`), which drives presentation
only. Each app runs its own database and accounts (the two DMGs through
their own data roots, `electron-app/native/data-root.js`); no schema change is
involved. Brand components live under `client/src/components/brand/<brand>/`
and tokens under `client/src/styles/brands/`. A full-page brand screen must
be its own scroll container: the app shell keeps `body { overflow: hidden }`
(`globals.css`, for the map), so a root at `min-height: 100vh` grows past
the window and is clipped with no way to scroll (the Mirror upload footer
and its "Explore the map" vanished on laptops). Use `height: 100dvh` with
`overflow-y: auto` (every Mirror screen does this; their scrollbars overlay
the page so they never narrow the layout); `brand/*/__tests__` pin it.

**filescape app chrome.** Every screen a filescape desktop user reaches
speaks the brand's material (`styles/brands/filescape.css`: the cool window
ground and gradient wash, the system type stack — never Geist / Geist Mono
— the blue accent, concentric radii, tinted-glass buttons, light only),
not the platform look in light mode. Three patterns, in order of
preference: (1) a shared component whose CSS module is token-driven gets a
`:global(html[data-brand='filescape'])` block that re-points its tokens and
changes only what tokens cannot — the home screen (`Home.module.css`,
`--home-*`), AI Settings (`--m-*`), the About sheet (`--a-*`, plus the
`fsHead` glyph / title / tagline head), the guide (`--g-*`) and the loading
veil / dataset error page (`Loading.module.css`); (2) a screen whose
platform markup cannot be restyled into the brand gets its own component
under `brand/filescape/`, with the SAME requests: `SignIn.tsx` (sign in,
create account, forgot password and the emailed reset link in one card —
rendered by `/login`, `/forgot-password`, `/reset-password`, and by
`LoginModal` as an `overlay` dialog over a light scrim; `allowSignUp` /
`onClose` are off for the map's dataset prompt) and `Progress.tsx`
("Building your landscape", what `/upload-progress` shows after the New
Landscape sheet — no upload, no promised email); (3) the Tailwind utility
pages (`/account` with its API keys, `/device`) mark their `<main>` with
the inert `data-fs-page` attribute and `styles/brands/filescape-pages.css`
restyles them by the utilities they use for meaning, the
`upload-theme.css` approach. Wording: filescape lists **landscapes**, not
datasets, counts **files**, not points, and has nothing to "upload" — the
home screen reads its labels from `HOME_COPY` in `HomeApp/index.tsx` (the
tile is "New landscape", the labels are sentence case; the platform's
strings are verbatim), and the home tiles' seeded glow
(`HomeApp/tileGradient.ts`, pure) uses the brand's moss / teal / ocean
tones instead of the platform's violets. The map chrome: the glass
navigation layer (tool rail, title chip, search pill), the canvas ground
and the deck.gl / MUI tooltips are in `styles/brands/filescape-map.css`
(global, keyed on `data-fs-surface`); every grounded surface — the
inspector (a light card: title in ink, no black media block, the group as
a tinted dot), Nearby, the legend and size key, the timeline bar, the
Settings drawer, the tool drawers, the summary box — carries its own
`:global(html[data-brand='filescape'])` block in its CSS module, and the
tool rail's buttons are frameless glyphs with the pressed tool
accent-filled. Item titles on the map are white pills with ink text and a
cluster-coloured rim (`Visualization/utils/filescapeTitles.ts`, derived
point by point from the platform's accessors behind `IS_FILESCAPE`, so
every dim / hide rule carries over; `utils/__tests__/filescapeTitles.test.ts`).
`PERF_BRAND=filescape PERF_SURFACE=electron` builds the perf harness in
this look for a visual check. The launcher's
splash and setup windows are branded by `electron-app/native/brand.js`.
The map's search is one pill drawn on the search ROW
(`Search.module.css`; the container, taller than the row, has no surface)
with the summary card under it on the same edges, both in the system face
with no italics. Known leftovers, deliberately not reworded: the AI Settings modal and the
map's Settings panel speak the engine's vocabulary (uploads, datasets,
deployment). Tests: `brand/filescape/__tests__/{SignIn,Progress}.test.tsx`,
`LoginModal/__tests__/LoginModal.brand.test.tsx`,
`HomeApp/__tests__/{HomeApp.brandChrome,tileGradient}.test.ts(x)`,
`InfoModal/__tests__/InfoModal.test.tsx`.

**Mirror map chrome.** The map view on a Mirror build is
`mirror-design/mirror-map.html` (design handoff, not in this repository):
the map fills the screen and the engine
chrome is replaced by a HUD of glass widgets
(`components/brand/mirror/MapHud.tsx` + `.module.css`, mounted by
`features/visualization.tsx` on Mirror only): the Gridular wordmark; zoom
− / + / fit and a settings popover (Names Top/All, Color Platform/Mono,
mirror details, the engine's own tool rail — `Toolbar` portals into the
popover's slot through `useMirrorMapStore.toolsHost`, so lasso, box select,
chat, settings, filters, compare, transform, workbench, list and export
stay reachable and their keyboard shortcuts stay live — and "Show engine
panels" to bring back the legend, the classic timeline bar with its
timeline-field picker, the summary map, the search box or the dataset bar,
which stay MOUNTED in `MirrorEngineSlot`, hidden by default); Ask (live
cluster-name matching dims the rest of the map, submit writes a local
summary and hands the question to the engine chat via
`useSearchQAStore.pendingQuestion`, which `Qa` consumes); the left panel
(visible count, cluster count, biggest six with platform split; a picked
cluster's phrase, count, share, split, watched range, busiest day and
nearby clusters; a bottom sheet on phones); platform keys (the legend's
hidden groups, counts within the time range, never all off); the timeline
(play / pause = the store's autoplay, dot histogram, two-thumb range by
month, Free / Week / Month / Year = `windowSize`; `'year'` exists for this
bar only). The map side (`Visualization/index.tsx`, all behind
`IS_MIRROR`): dots at the mock's 1.7px (1.3 under 500px) growing as
zoom^0.4 via `radiusScale`, alpha .85 (mono .5), a picked cluster / Ask
match dims the rest to their own colour at alpha 30 (`dimAlpha` /
`focusIds` in `pointBuffers`), contours as dotted white lines
(`PathStyleExtension`), cluster names as DOM pills
(`brand/mirror/MapLabels.tsx`: Geist Mono caps + mute count, biggest first,
no overlaps, clear of the HUD rects found by `data-mirror-*`), the scale
padded to the HUD's free area, a dot click also picking its cluster, and
the HUD's camera commands applied from `useMirrorMapStore.camera`. The map
publishes its formatted points and `summarize()`d cluster counts
(`lib/brand/mirror/clusters.ts`) to the store, so the HUD and the labels
count exactly what the dots draw. Engine drawers (`ToolbarPanel`), the
selection card and the list view are restyled to sit over the HUD.
Each map panel's Mirror look lives in that panel's CSS module under
`:global(html[data-brand='mirror'])`; `styles/brands/mirror-map.css` keeps
only what has no module (canvas ground, deck.gl and MUI tooltips, focus
rings, scrollbars). Rules: frosted glass (`--am-panel` + `--am-blur`,
`--am-edge`, `--r-m`, `transform: translateZ(0)` over the canvas), Geist
Mono labels, Geist body, Gridular only for the cluster phrase and big
numbers, colour only for the three platforms. Other brand-gated branches:
the TopNav crumb, the search placeholder, the legend's Platform option and
non-affiliation line, the loading veil; the config store opens Mirror on
`colorByField = 'group'`. Tests:
`components/brand/mirror/__tests__/mapChrome.test.tsx` (registry mocked to
Mirror: HUD, labels, chrome) and
`components/brand/__tests__/platformChrome.test.tsx` (the default build).


**Mirror design system (Nothing-style, `mirror-design/` mocks — design
handoff, not in this repository).**
`styles/brands/mirror.css` holds it: pure black, frosted-glass widgets
(`--am-panel` rgba(28,28,28,.6), `--am-blur` blur(18px) saturate(1.2),
`--am-edge` inner 1px), platforms YouTube `#FF3E8E` / TikTok `#6FE09A` /
Netflix `#FFD23F` (`--am-signal` `#E5262E` only for sensitive
inferences), the legacy `--am-*` names re-pointed (`--am-violet` is ink),
the v2 type roles (`--t-*`, `--l-*`, `--k-*`, `--w-text: 545`,
`--w-read: 430`) and radius `--r-l/m/s` (34/22/12px). Fonts: Gridular
(`--am-serif`, headlines and numbers, no italic) is self-hosted at
`public/brand/mirror/fonts/Gridular-Regular.woff2` — Gridular by Mark
Bloom, CoType Foundry, CC BY-ND 4.0: never modify or subset the file, and
keep the credit line at the foot of the landing; Geist / Geist Mono come
from the registry's `fontsHref`. Screens: `brand/mirror/Landing.tsx`
(canvases in `landingCanvas.ts`, sample data in
`lib/brand/mirror/landingData.ts`), `Upload.tsx`, `Home.tsx`, `SignIn.tsx`
(rendered by `/login` and by `LoginModal` on Mirror), `Process.tsx`
(rendered by `/upload-progress`). Every page puts the wordmark header and
the h1 in the same place. The app's global `button:hover` fill out-ranks a
single module class, so Mirror modules set hover background and colour
explicitly.

### Local vs Cloud Deployments

- **Local storage profile** (`make run dev`): Uses Docker PostgreSQL + the object-store container, includes Ollama
- **Cloud storage profile** (`make run dev-cloud`): Uses GCP Cloud SQL + Cloud Storage
- **Production profiles**: `local-prod` (test locally), `prod` (behind proxy), `cloud` (full GCP)

### AI Model Configuration

**OpenAI/Azure (Production):**
```bash
AI_PROVIDER=openai
OPENAI_API_KEY=your-key
# Optional: any OpenAI-compatible server (vLLM, llama.cpp, LiteLLM, internal
# gateway). Include the version suffix the server expects (e.g. /v1).
# OPENAI_BASE_URL=https://your-gateway.example.com/v1
CHAT_MODEL=gpt-4o-mini
EMBEDDING_MODEL=text-embedding-ada-002
```

**Local Models (Development):**
```bash
AI_PROVIDER=ollama
CHAT_MODEL=llama3
EMBEDDING_MODEL=nomic-embed-text
OLLAMA_BASE_URL=http://ollama:11434
OLLAMA_MAX_REQUESTS_PER_MINUTE=10  # Chat rate limit (embeddings get 3x automatically)
```

Ollama is automatically included in Docker setup when using local storage profile. Models are pulled on first startup.

The Ollama client's `embedding()` sends a single string to `/api/embeddings` and a LIST to the batch endpoint `/api/embed` (one call per text when a server lacks it, halving a batch that exceeds the context length; ONE text the model still refuses is embedded by its head, cut to 60% until accepted — Ollama's own truncation does not rescue token-dense text such as URLs or encoded data, and one such message failed its embed job and, through the DAG, a whole mail dataset). The v2 embed step hands every provider a list; `/api/embeddings` answers a list with a 400, which failed every embed job of a locally-embedded v2 dataset. `tests/test_ollama_list_embedding.py`.

**Per-role providers (chat vs embedding):** `AI_PROVIDER` is the single default for *both* chat and embeddings. Chat and embedding are resolved independently via `get_chat_provider()` / `get_embedding_provider()` in `shared/ai_client/settings.py`, with precedence **homescreen AI Settings → `CHAT_PROVIDER`/`EMBEDDING_PROVIDER` env → `AI_PROVIDER`/key-autodetect**. Use the role env vars to run a heterogeneous split — e.g. Anthropic chat + OpenAI embeddings (agentic Q&A needs a tool-capable chat provider, and Anthropic cannot embed):

```bash
CHAT_PROVIDER=anthropic
ANTHROPIC_API_KEY=your-key
CHAT_MODEL=claude-sonnet-4-6
EMBEDDING_PROVIDER=openai
OPENAI_API_KEY=your-key
EMBEDDING_MODEL=text-embedding-ada-002   # must match what the dataset was embedded with
```

`get_ai_client()` is role-agnostic (reads `AI_PROVIDER` only) and ignores these role overrides; chat/embedding code paths use the role clients (`get_chat_client()` / `get_embedding_client()`).

**The embedding pair is one decision.** `resolve_embedding_space(settings)`
in `shared/ai_client/settings.py` is the only place that decides which
`(embedding_provider, embedding_model)` a dataset embeds with, and every
door (CSV, folder, live URL, push, Generate) and both engines go through it
— there is no Generate-specific embedding path. It resolves the pair as a
PAIR over the dataset-level tier (request → user → tenant seed) and the
deployment tier (system settings → `EMBEDDING_PROVIDER` / `EMBEDDING_MODEL`
→ inference → autodetect): a tier that pins only the provider takes the
deployment's model only when that model belongs to the provider, a tier
that pins only the model gets the provider inferred from the model's name,
and the result is checked against the model-name → provider table
(`embedding_pair_problem`). It raises `EmbeddingConfigError` with an
actionable message instead of letting e.g. a user's `embedding_provider=
cohere` meet the deployment's `text-embedding-3-small` in the embed job.
Consequences: v2 doors call `stamp_embedding_pair` BEFORE the dataset row
exists (422 on failure) and record the pair in `dataset.settings`;
`ensure_primary_space` freezes that pair, and re-declares a space that has
embedded nothing yet when a run passes `heal_unfrozen=True` (Generate
re-collect, `reingest`, the live `source_sync`, the `/reprocess` refit);
`heal_missing_embeddings` force-re-enqueues the DAG for active items
without a vector (reingest and every Generate collect), so Re-collect after
fixing the settings actually embeds; the v2 embed step builds its client
with `create_embedding_client(space.provider)` (API key from AI Settings →
env, exactly like the legacy `get_embedding_client`; never the
env-mutating `create_ai_client`); `PATCH /system-settings`,
`PATCH /v1/auth/me/settings`, `PATCH /tenants/{slug}/settings` (all three
delete a key on `""`) and `PATCH /dataset/{id}/settings` refuse an
incompatible pair (422; a frozen space refuses a model change with 409);
`get_pipeline_settings()` snapshots `embedding_provider` alongside
`embedding_model`, so effective settings and legacy datasets carry a whole
pair; the AI Settings modal refuses to save a provider without a model and,
in user mode, offers "Use deployment default" (sends both keys as `null`).
The legacy engine still embeds with the DEPLOYMENT pair regardless of
per-dataset keys: its doors record that pair on the seed (logging when a
user tier pinned something else) and its pre-flight validates it; create
the dataset with `settings.engine="v2"` to honour a per-dataset pair.
Provided-vector push streams set `settings.embedding_provided=true` and
skip the compatibility check (no provider is ever called). Tests:
`tests/test_embedding_pair_resolution.py`, the recovery cases in
`tests/test_generate_builder.py`.

### Topic Extraction & Clustering

```bash
# Default (no config needed)
TOPIC_MODE=bottom_up       # Per-item LLM topic extraction
CLUSTERING_METHOD=kmeans   # K-means clustering

# Top-down alternative
TOPIC_MODE=top_down        # Cluster-first, then LLM-label clusters
CLUSTERING_METHOD=hdbscan  # Density-based clustering (auto k)

# Parser vision embedding (macOS native parser only)
PARSER_VISION_EMBEDS=true  # nomic-embed-vision for direct image embedding
```

Per-dataset overrides via `dataset.settings` JSON: `topic_mode`, `clustering_method`, `hdbscan_min_cluster_size_pct`, `hdbscan_min_samples`, `cluster_selection_method`, `topdown_sample_size`.

Bottom-up and top-down topics share the `topic`/`reduced_topic` tables,
discriminated by `topic.extraction_method` (ADR-066). Both label kinds are
anchored on their member objects' 2D positions (top-down: centroid at
extraction; bottom-up: per-axis median, with the UMAP-transformed label
embedding only as a memberless fallback) — and every full (re)process
purges the previous topic generation first
(`remove_topics_for_full_reprocess`). The client's Labelling Method toggle
filters the label layer by this tag, and the timeline hides a label only
when its `[start, end]` span no longer overlaps the window.

### Google Sheets Integration (Optional)

Requires `GOOGLE_APPLICATION_CREDENTIALS_JSON` with service account JSON minified to single line. Only needed if importing from Google Sheets.

### Transactional Email & Forgot Password (ADR-063)

Self-serve password recovery: "Forgot password?" on the login modal /
`/login` → `/forgot-password` → emailed link to `/reset-password`.
Tokens are stored hashed in `verification_tokens` under a
`password-reset:` identifier namespace (no migration), expire in 1
hour, are single-use, and redeeming revokes DB sessions. The endpoints
never reveal whether an email is registered.

Delivery (`shared/email_tasks/sender.py`, app-server): SendGrid HTTP
API if `SENDGRID_API_KEY` is set, else SMTP if `SMTP_HOST` is set
(`SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_SECURITY`
starttls|ssl|none), else the reset link is printed to the app-server
log (fine for dev/Electron). `EMAIL_FROM` / `EMAIL_FROM_NAME` set the
sender (the built-in default is the placeholder `no-reply@localhost`, so
set `EMAIL_FROM` before sending real mail); links use `PUBLIC_BASE_URL` →
`NEXTAUTH_URL` as the base. The legacy `shared/email_tasks/main.py`
(SendGrid dynamic templates, processing-server only) sends the dataset
ready / failed emails with the same sender and base link, and only when
`SENDGRID_API_KEY` and that email's template id
(`SENDGRID_SUCCESS_TEMPLATE_ID` / `SENDGRID_ERROR_TEMPLATE_ID`) are set —
import `sender`, not the package root, from app-server code.

### CORS

The app server always allows the local and Docker-internal origins
(`localhost:3000`, `127.0.0.1:3000`, `localhost:8000`, `client:3000`,
`0.0.0.0:3000`). A deployment whose browser reaches the API on a different
origin than the page adds its public origin(s) with `CORS_ORIGINS`
(comma-separated); a same-origin reverse proxy (`/api`) needs none.

## Common Workflows

### Adding New API Endpoint

1. Define route in `/app_server/main.py` (FastAPI)
2. Add database operations in `/shared/database/` if needed
3. Update client API calls in `/client/src/lib/api.ts`
4. Add React Query hooks in `/client/src/hooks/` if needed

### Adding New Processing Step

1. Update `PROCESSING_STEPS` constant in `/processing_server/dataset_processor.py`
2. Implement step logic in the main processing function
3. Call `await send_progress_update()` before each step
4. Update client to handle new progress messages if needed

### Database Schema Changes

1. Modify models in `/shared/database/` (`*_table.py`, `models/`)
2. Create migration: `make db create-migration name=description`
3. Review generated migration in `/sql/migrations/versions/`
4. Apply migration: `make db migrate`

### Adding New AI Provider

1. Create new client class in `/shared/ai_client/providers/`
2. Implement `chat_completion()` and `create_embeddings()` methods
3. Register in `/shared/ai_client/factory.py`
4. Update environment templates with new provider config

## Docker Compose Profiles

- `local-storage`: PostgreSQL + object store + Ollama (default for dev)
- `cloud-storage`: Uses GCP Cloud SQL + Cloud Storage (for dev-cloud)

Services are duplicated with `-cloud` suffix for cloud profile (e.g., `app-server` vs `app-server-cloud`).

## File Structure Notes

- Client uses Next.js 14 App Router (routes in `/client/src/app/`)
- Shared Python code mounted as volume in `/shared` (accessible to both servers)
- Database migrations in `/sql/migrations/versions/` (auto-generated, review before applying)
- Electron app in `/electron-app` packages entire stack as macOS `.dmg` (runs natively, no Docker)
- Environment templates in root: `env.dev.template`, `env.gcp.template`, `env.electron.template`, etc.

## Deployment-Specific Files

- `docker-compose.yaml` - Base dev configuration (both profiles)
- `docker-compose.base.yaml` - Shared production services
- `docker-compose.prod-local.yaml` - Local production variant
- `docker-compose.slim.yaml` - Slim overlay on base: no Ollama, API-based chat/embeddings, size-optimized images (for K8s/EKS and other footprint-sensitive deployments; see "Image size" below)
- `docker-compose.prod-proxy.yaml` - Production behind proxy
- `docker-compose.cloud.yaml` - Full cloud deployment (GCP)
- `nginx/example.host.conf` - Reference host proxy for a `prod-proxy` deployment
- `nginx/example.mirror.conf` + `nginx/snippets/latentlab-proxy.conf` -
  The same, tuned for a Mirror deployment. Mirror's whole product is
  a multipart POST of raw platform exports, so it needs
  `client_max_body_size` well above nginx's 1 MB default (a real YouTube
  `watch-history.json` is 50-500 MB; the app server parses it wholly in
  memory, so budget ~1-2 GB of RAM at a 256 MB cap) and a long
  `proxy_read_timeout` on `/ws` (the client has no heartbeat, so the idle
  progress socket dies at nginx's default 60s). Both configs put the shared
  upstream headers in an included snippet rather than at server level:
  `proxy_set_header` is an nginx array directive, inherited only by a
  location that defines NONE of its own, so any location setting a single
  header of its own (`Upgrade`, for one) silently drops every server-level
  header.

### Image size

The app-server and processing-server Dockerfiles (both prod and `.local`)
default to **CPU-only PyTorch wheels** (`--index-url
https://download.pytorch.org/whl/cpu`, ~200MB) instead of the default PyPI
wheels that bundle CUDA/cuDNN (~2.5GB); pass `--build-arg TORCH_VARIANT=cuda`
to restore GPU wheels. The prod Dockerfiles are multi-stage (compilers and
the uv cache stay in the builder stage), the processing-server installs only
the chromium playwright browser (the only engine the code launches), and the
app-server ships no browsers at all (it imports playwright but never launches
one). `docker-compose.slim.yaml` composes these into a deployment without the
Ollama container for API-provider setups: `make run slim`. Expect roughly
1.5–2GB per server image instead of ~7GB.

### Memory limits

processing-server and generate-worker carry `mem_limit` / `memswap_limit`
/ `oom_score_adj: 500` in every compose stack (`PROCESSING_MEM_LIMIT`
12g, `PROCESSING_MEMSWAP_LIMIT` 36g; `GENERATE_WORKER_*` 3g/6g) so a large
ingest spills to host swap or dies in its own cgroup instead of a global
OOM taking the host down (a 109k-row ingest can).
`scripts/host-setup-swap.sh` provisions the swap; boot recovery re-queues
a crashed legacy dataset at most `LATENTLAB_MAX_CRASH_RECOVERIES` (3)
times (Mirror builds are `processing` from enrichment on, so they count; a
build that fails rather than crashes goes to `error`, never back to
`pending`). `LATENTLAB_MAX_CONCURRENT_DATASETS` (default 0 = unlimited)
caps how many pending datasets the poller starts at once. When the main
loop gives up (10 consecutive errors) the server cancels in-flight builds
after 60 s and exits non-zero so Docker restarts it
(`processing_server/process_exit.py`; not under Electron, which never
respawns it) — it used to wait on a wedged build forever with the
container still "Up". Tests:
`tests/test_processing_server_recovery.py`. UMAP/clustering load vectors through
`get_object_embedding_matrix` (streamed float32) — never back into
DataFrames of Python-float lists. Every whole-dataset read of `object` /
`centroid_embedding` pages through `_iter_object_pages` (keyset, 2000
rows): pg8000 has no real server-side cursor, so one `.all()`/`yield_per`
over 100k JSON embeddings is one statement and hits the 10-min
`statement_timeout`. See `docs/deployment-runbook.md` §6.5a.

## Electron App (Native macOS, No Docker)

The Electron app (`/electron-app`) runs all services natively on macOS without Docker. It uses the **exact same application code paths** as Docker deployments — only the process orchestration layer differs.

### Architecture

Instead of Docker Compose, Electron manages native processes:
- **PostgreSQL**: System-installed (Postgres.app or Homebrew), private data dir on port 5433
- **Object store**: bundled Versity Gateway binary, private data dir on port 9000
- **App Server**: uvicorn in a managed Python venv
- **Processing Server**: Python in the same managed venv
- **Client**: Pre-built Next.js standalone server
- **OCR Parser**: Native macOS with MPS/MLX, started in the background and supervised (see "OCR parser start-up" below)

**Key principle**: `OBJECT_STORAGE_TYPE=minio` and `DB_LOCAL=true` are used in both Docker and Electron deployments. No separate storage or database code paths exist.

### Electron and Node versions

`electron-app/package.json` pins `electron` ^45 (Chromium 156, **Node 24**)
and `electron-builder` ^26, the current supported majors. What a bump of
either touches:

- **The client runs on Electron's Node.** `client-manager.js` serves the
  Next.js standalone build with the app's own executable in Node mode, so
  the Node the client sees is whatever the Electron major bundles — not the
  Node 20 of `client/Dockerfile` / `.nvmrc`, which only builds it. Before
  bumping `electron`, print the bundled Node
  (`ELECTRON_RUN_AS_NODE=1 node_modules/.bin/electron -p process.versions.node`),
  check Next 14 (`node >= 18.17`) and `sharp` (`node >= 20.9`) still allow
  it, and run the built client on it
  (`bash scripts/build-client.sh`, then from `client-standalone/`
  `PORT=3012 HOSTNAME=127.0.0.1 ELECTRON_RUN_AS_NODE=1 <electron> server.js`
  and fetch `/app` and a `/_next/static/...` chunk). Electron's
  `docs/breaking-changes.md` is the list to read for the launcher's own API
  surface (`main.js` + `preload.js`: BrowserWindow options, `will-navigate`
  — the URL is read off the event since 45 deprecated the separate
  argument — `setWindowOpenHandler`, the dialog / shell / ipc calls,
  `webUtils.getPathForFile`; the sandboxed preload may `require` only
  `electron` since 45, which is all this one does).
- **The DMG needs macOS 13 (Ventura) or later** since Electron 44 dropped
  macOS 12; the CI runner is `macos-15`.
- **electron-app needs Node 22.12+** (`engines` in its package.json — the
  `electron` package's own floor; the `node --test` glob needs 22 as well).
  The `dmg` and release workflow jobs set up Node 22 for that reason, while
  the client's own CI jobs stay on 20 with the Dockerfile. The `electron`
  package no longer downloads its binary at install time: the first
  `electron .` (or `require('electron')`) fetches it into
  `node_modules/electron/dist`; electron-builder downloads its own copy for
  packaging and never needs that one.
- **Dev-only advisories are pinned away with scoped `overrides`** in
  `electron-app/package.json` (`tar` ^8, `minimatch` ^11, `semver` ^7.8.6
  under `app-builder-lib`, `node-gyp`, `@electron/universal`): the only
  places electron-builder 26 still declared vulnerable ranges. They are
  reached only on the build machine (tar: Linux tarball targets and
  node-gyp's header download — neither on the mac DMG path), so an
  electron-builder bump that raises those ranges itself can drop the
  overrides. `npm audit` is clean with them; keep it so.
- **Checking a bump without a Mac**: `npm test`, `npm audit`, the client
  probe above, and `npx electron-builder --linux dir --publish never` from
  `electron-app/` (with an empty `bin/` and a built `client-standalone/`),
  which exercises the `build` config, the `files` / `extraResources`
  filters and the `afterPack` hook wiring — `scripts/ensure-signed.js`
  answers `skip` off macOS. electron-builder 26 resolves a bare relative
  hook path against the directory it runs in, so run it from `electron-app/`.
  `mac.notarize: true` still means "notarize when the `APPLE_*`
  credentials are in the environment, else warn and skip", and `afterSign`
  is still skipped when nothing was signed (why the seal check is an
  `afterPack` hook).

### Key Files

- `/electron-app/main.js` - Electron main process, orchestrates native services
- `/electron-app/native/` - Service manager modules:
  - `service-manager.js` - Top-level orchestrator (startup/shutdown order)
  - `postgres-manager.js` - PostgreSQL pg_ctl wrapper
  - `object-store-manager.js` - Versity Gateway binary lifecycle (the bucket itself is prepared by `shared/storage/bootstrap.py`)
  - `python-manager.js` - Venv creation, app-server and processing-server spawning
  - `client-manager.js` - Next.js standalone server, run by the app's OWN executable in Node mode (`clientRuntime`: `process.execPath` + `ELECTRON_RUN_AS_NODE=1`; Electron 45 = Node 24 — a new Electron major ships a new Node, so an `electron` bump in `electron-app/package.json` must confirm the Next 14 standalone server and `sharp` (Node ≥ 20.9) still run on it: `ELECTRON_RUN_AS_NODE=1 node_modules/.bin/electron -p process.versions.node`, then `ELECTRON_RUN_AS_NODE=1 node_modules/.bin/electron ../client-standalone/server.js`). It used to prefer a Homebrew Node and fall back to the bare executable — which, without that variable, IS the app: on a Mac with no Node installed every launch opened a second filescape, which opened a third, until the machine gave up. Never spawn `process.execPath` without the variable. `main.js` also holds `app.requestSingleInstanceLock()` (taken after `applyDataRoot`, so each brand has its own; a refused copy leaves through `app.exit`, not `quit`, whose shutdown sweep would stop the first copy's services). Tests: `test/client-runtime.test.js`.
  - `port-registry.js` - Dynamic port allocation (scans upward from preferred defaults if a port is busy)
  - `runtime-urls.js` - The service URLs for the ports that were actually resolved (ADR-074 addendum 2026-11). `next build` inlines `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WEBSOCKET_URL` into the browser bundle AND the server code, so the DMG's client always carries 8000 / 8765 and setting those names at spawn time changes nothing; with a shifted port the window used to call whichever program held the default one. `clientUrlEnv(ports)` (used by `client-manager.js`) passes the resolved URLs as `LATENTLAB_RUNTIME_API_URL` / `LATENTLAB_RUNTIME_WEBSOCKET_URL` (served to the page) and `INTERNAL_API_URL` (the client's server-side fetches); `applyClientCorsOrigin` (used by `python-manager.js`) adds a shifted client origin to `CORS_ORIGINS`. Client half: `client/src/lib/runtimeConfig.ts` — on the electron surface only, the root layout loads `/api/runtime-config` as a blocking script that sets `window.__LATENTLAB_RUNTIME__`, and `constants/index.ts` (`BASE_URL`, `WEBSOCKET_PROCESSING_SERVER_URL`) reads it before the baked value. A web build renders no script, ignores the global and gets an empty script from the route. Tests: `electron-app/test/runtime-urls.test.js`, `client/src/lib/__tests__/runtimeConfig.test.ts`.
  - `orphan-cleanup.js` - Pre-startup + post-shutdown sweep that identifies leftover Latent Lab services from a crashed run (via the inherited `LATENTLAB_INSTANCE=<dataRoot>` tag, with path fingerprint fallback) and kills them. Conservative — third-party processes on the same default ports are left alone. See ADR-024.
  - `setup.js` - First-run setup (venv, DB init, migrations)
  - `paths.js` - Centralized path resolution
  - `brand.js` - What the launcher's own windows show per packaged brand (ADR-074): `presentationFor(brand)` → wordmark, icon, theme; `pageQuery` hands it to `static/splash.html` / `static/setup.html` through `loadFile`'s query string, so a filescape.app never flashes the Latent Lab name or logo while starting. Dev runs (no `brand` in package.json) keep the Latent Lab look.
  - `data-root.js` - Where a packaged build keeps its data (ADR-074 addendum). Electron derives `userData` from the package `name`, and both DMGs are packaged from one package.json (`latentlab-desktop`; electron-builder's `-c.productName` / `-c.appId` rename the bundle, not the data directory), so `applyDataRoot(app, brand)` re-points `userData` for a packaged brand: filescape.app uses `~/Library/Application Support/filescape-desktop`, Latent Lab.app and dev runs stay on `latentlab-desktop`. `main.js` calls it at module load, ahead of every `userData` read (the log directory, `paths.init`) and of `ready`. Everything under the data root follows: logs, `pgdata`, `object-store`, `backend-venv`, `uv-python`, `parser-venv`, `latentlab-runtime/.env`, `.setup-complete`, the Chromium profile (cookies) and the `LATENTLAB_INSTANCE` tag, so each app's orphan cleanup leaves the other's services alone. No data root name may contain another (the cleanup matches by substring). A build that finds the shared folder already set up says once (a dialog, marker `.data-root-notice`) that earlier data is still there; it never moves, copies or deletes it. `~/.ollama` models and the uv / Hugging Face caches stay shared by design. Running both apps AT ONCE: the port registry shifts the second app's services and its client follows them at run time (`runtime-urls.js`, above; the bundle's baked `http://localhost:8000` / `ws://localhost:8765` are only the fallback), but two packaged apps side by side have not been exercised. Tests: `test/data-root.test.js`.
  - `process-utils.js` - Shared process management utilities
  - `parser-readiness.js` - Watches the spawned OCR parser until `/health` answers or it exits, and records the outcome in `<data root>/parser-status.json` for the Python servers
- `/electron-app/test/` - Node `node:test` unit tests (`npm test`). No new deps — uses the built-in runner.

### OCR parser start-up

`main.js` starts the parser AFTER the window's services, fire-and-forget,
through `ocr_parser_service/run_native.sh` with `PARSER_PYTHON` (the
uv-managed interpreter) and `PARSER_VENV_DIR=<data root>/parser-venv`. The
data root is under `~/Library/Application Support/…`: **every path in that
script must be quoted** (an unquoted `$PYTHON` made the parser exit 1 on
every launch of an installed app, while the launcher logged success).
The rules the pieces enforce:

- **A venv is ready only when its imports resolve** (`venv_ready`:
  `bin/python` + `bin/activate` + `find_spec` of `uvicorn`, `fastapi`,
  `docling`). A directory left by an interrupted set-up is rebuilt with
  `python -m venv --clear`, not trusted. The script announces each set-up
  step as a `PARSER_SETUP_PHASE: <text>` line.
- **Spawned is not started.** `native/parser-readiness.js`
  (`superviseParser`) waits for `GET /health` or an early exit (cap
  90 min — a first run installs a ~1.6 GB venv; models, another ~1–1.5 GB,
  download on first use into the Hugging Face cache) and writes
  `parser-status.json`: `starting` (+ `phase`) → `ready` | `failed`
  (+ `detail` with the last output lines); `unavailable` when nothing
  could be spawned; `failed` again if a ready parser later dies. The
  launcher resets it to `starting` before the servers start.
- **The servers read that file** (`OCR_PARSER_STATUS_FILE`, set by
  `buildServiceEnv`; `shared/parser_status.py`, `parser_down_reason()`,
  2 s cache, never raises, None without the env var — so Docker stacks are
  unchanged). `failed` / `unavailable` turn the parser off for
  `utils/document_parse.parser_enabled()` (v2 file lane: scans and
  `.doc/.ppt/.xls` are skipped with a reason instead of failing one by
  one), `shared/ingest/media.paired_vision_backend()` (a NEW space is not
  declared paired; an existing paired space falls to the caption lane) and
  the legacy step-2 parser batch. `starting` is deliberately NOT down:
  work that reaches a parser still installing fails softly per item and
  `/reprocess` heals it, whereas declaring a dataset's space unpaired is
  permanent.

Tests: `electron-app/test/run-native-script.test.js` (the real script with
a stub python, spaces in every path, incomplete and failed set-ups),
`electron-app/test/parser-readiness.test.js`, `tests/test_parser_status.py`.
None of them runs the real install.

### Development

```bash
# Run the Electron app in dev mode (native, no Docker)
make run electron-dev

# Or directly:
cd electron-app && npm start
```

### Building the .dmg

```bash
cd electron-app

# 1. Download the object store (Versity Gateway) and Ollama
./scripts/download-binaries.sh object-store
./scripts/download-binaries.sh ollama

# 2. Build the Next.js client (runs automatically via prebuild:mac)
# ./scripts/build-client.sh

# 3. Build the DMG
npm run build:mac

# Branded DMG (ADR-074): filescape.app — own appId/productName/icon and its own
# data root (~/Library/Application Support/filescape-desktop, native/data-root.js),
# installs beside Latent Lab.app. The prebuild bakes NEXT_PUBLIC_LATENTLAB_APP
# into the client, renders build/icons/filescape.icns from the committed SVGs
# (scripts/build-icons.js, sharp + iconutil), and electron-builder writes
# `brand: "filescape"` into the packaged package.json, which the launcher
# reads to pin LATENTLAB_APP (and LATENTLAB_LOCAL_FOLDER_ROOTS=$HOME so
# "Choose Folder…" may point anywhere under home) and to brand its own
# splash / first-run setup windows (native/brand.js).
npm run build:mac:filescape
```

Every binary the DMG bundles is listed with its license and source location
in `electron-app/THIRD-PARTY-NOTICES.md`, which ships inside the app and is
pinned to `scripts/download-binaries.sh` by
`test/third-party-notices.test.js` — change a pin there and update the notices
in the same commit. `libreadline` is GPL-3.0 and
`libintl` is LGPL-2.1, so publishing a DMG is redistribution of copyleft
software; `NOTICE` at the repository root covers the rest of the tree.

### Signing & notarization

`build:mac` signs with whatever Developer ID Application certificate is
in the build machine's keychain (electron-builder auto-discovery; with no
certificate it skips signing and `scripts/ensure-signed.js` ad-hoc seals
the bundle — see "Never ship a broken seal" below). Notarization is enabled (`mac.notarize: true`)
and runs when Apple credentials are present in the environment;
otherwise electron-builder logs a warning and skips it, so cert-less dev
builds still work.

```bash
# Required for a notarized, Gatekeeper-clean distributable:
export APPLE_ID="you@example.com"                 # Apple Developer account
export APPLE_APP_SPECIFIC_PASSWORD="xxxx-xxxx-xxxx-xxxx"  # appleid.apple.com → App-Specific Passwords
export APPLE_TEAM_ID="XXXXXXXXXX"                 # developer.apple.com → Membership
npm run build:mac

# Verify the result:
codesign -dv --verbose=2 "dist/mac-arm64/Latent Lab.app"   # Authority=Developer ID Application: …
xcrun stapler validate "dist/mac-arm64/Latent Lab.app"     # The validate action worked!
spctl -a -vv "dist/mac-arm64/Latent Lab.app"               # accepted, source=Notarized Developer ID
```

Notarization uploads the app to Apple and waits (typically 1–10 min).
The bundled binaries (PostgreSQL, Versity Gateway, Ollama, uv) are re-signed with
the discovered identity during the build; if Apple rejects a submission,
`xcrun notarytool log <submission-id>` names the offending file.

**Never ship a broken seal.** When electron-builder finds no identity it
skips signing entirely, and the Electron it packaged arrives ad-hoc signed
— renaming the bundle and adding our resources breaks that seal. A bundle
with a broken seal plus the browser's quarantine flag is what Gatekeeper
reports as *"filescape.app" is damaged and can't be opened* (no "Open
Anyway"; Move to Trash is the only button). `scripts/ensure-signed.js`
(electron-builder `afterPack` — `afterSign` is skipped when no signing
occurred) re-signs the bundle ad-hoc whenever the packed bundle fails
`codesign --verify --deep --strict`, so an
unsigned build gets the softer "Apple could not verify…" dialog that
Privacy & Security → Open Anyway clears; a Developer-ID-signed bundle
verifies and is left untouched. Both CI workflows assert
`codesign --verify --deep --strict` on the packaged app, and
`release-filescape.yml` puts only NOTARIZED builds behind the stable
download URL (unnotarized builds go to `releases/` only, unless the repo
variable `FILESCAPE_PUBLISH_UNNOTARIZED=true`), retires the legacy
`Filescape.dmg` spelling on every publishing run, and the landing HEADs
the stable URL before linking it (`publishedDmgUrl`, 60 s revalidate) so
a not-yet-published object renders "Download coming soon", never a 404. Unit test:
`electron-app/test/ensure-signed.test.js`.

### Environment

Uses `env.electron.template`. Key differences from Docker templates:
- `DB_PORT=5433` (private port to avoid conflicts)
- `DB_HOST=localhost` (not `postgres` Docker service name)
- `STORAGE_HOST=localhost:9000` (not the `object-store` Docker service name)
- `OLLAMA_BASE_URL=http://localhost:11434` (not `ollama` Docker service name)
- `CHAT_MODEL` is the template's `llama3`, except in a packaged filescape.app,
  whose `.env` gets `gemma3:4b` (`python-manager.applyBrandChatModel`,
  `BRAND_CHAT_MODELS`): it labels a cluster in about half the time, and a
  mailbox-sized landscape has hundreds of clusters. Applied when the file is
  created and once to an existing file that still carries the untouched
  template line (a marker comment makes it one-time, so a hand-set
  `llama3` sticks); AI Settings still wins over the file.
- `LIVE_SOURCES_PATH`, `GIT_REPOS_PATH`, `TELEMETRY_EVENTS_PATH` default to
  `live-sources/`, `repos/`, `telemetry-events/` under the app's data root
  (`python-manager.applyLocalStatePaths`; a value in `.env` wins). Their
  built-in defaults are Docker volume paths under `/var/lib/latentlab`,
  which failed every folder / Mail sync in the desktop app with `[Errno 13]`.

### Why No Docker?

The packaged desktop app targets end users who may not have Docker installed. Running services natively avoids the Docker Desktop dependency while the OCR parser already runs natively for MPS/MLX acceleration. All other deployment modes (dev, dev-cloud, prod, local-prod, cloud) continue to use Docker.

## Testing and Development

- Python test suite in `/tests` (pytest). Run `pytest` from the repo root:
  `pip install pytest aiohttp requests python-dateutil && pytest`. Live
  integration tests are marked `live` and skip unless the relevant API key
  (e.g. `COHERE_API_KEY`) is exported. See `tests/README.md` for details.
- Use `make run dev` for hot-reloading backend with Docker (volumes mounted)
- Use `make run electron-dev` for native macOS development (no Docker)
- Use `make run client-dev` for Next.js hot-reloading frontend
- Check logs with `make logs dev` or `docker-compose logs -f <service-name>`
- Monitor Ollama: `curl http://localhost:11434/api/health`
- CI (`.github/workflows/`): every Linux job runs on the runner the
  repository variable `CI_RUNNER` names — unset = GitHub's `ubuntu-latest`
  (bills the Media Lab org's shared Actions minutes), `self-hosted` = the
  Lab's NeCSys runners (need Docker: the Postgres / object-store service
  containers, the image builds, the PyPI publish action). The jobs are
  written for a shared persistent machine: service containers and the
  client smoke-run take Docker-assigned host ports (read back from
  `job.services.<name>.ports[...]` / `docker port`), container names and
  the client smoke-run's image tag carry the run id and attempt (the slots
  share one Docker daemon, and a run-independent tag let another run's
  `always()` cleanup remove the image this run had just loaded), images
  are removed in an `always()` step, Python 3.10 comes
  from `astral-sh/setup-uv` + `uv venv --python 3.10 --seed` (setup-python
  has no interpreters for the Lab's Debian runners) into a job-local venv,
  and the "free disk space" `rm -rf` of GitHub's
  preinstalled SDKs is gated on `runner.environment == 'github-hosted'`.
  The Lab's runners are Debian with Docker, git and node but no `curl`,
  `wget` or `gh`: `client/scripts/smoke-surface.sh` probes with Node's
  `fetch` and the Docker smoke-run probes from a `curlimages/curl` sidecar
  on the container's network — keep new host-side HTTP checks to those
  two tools. The deploy workflow ("Rebuild deployment") lives in the
  private operations repository, not here.
  The macOS `dmg` / release jobs run on GitHub's `macos-15` unless the
  repository variable `MAC_RUNNER` names the label of a self-hosted Mac
  (registered with `--no-default-labels --labels mac-builder`, since the
  Linux jobs select the bare `self-hosted` label and would otherwise land
  on it; the RUNNER section of `release-filescape.yml` has the commands).
  Hosted macOS minutes bill at 10× — `DMG_BUILDS=off` stops the Build
  workflow's DMG jobs running on every push.
  `tests.yml` runs the Python suites (plain +
  pgvector-Postgres-backed, one pytest process per file);
  `mirror-upload.yml` runs `tests/test_mirror_upload.py` with
  `LATENTLAB_REQUIRE_MIRROR_TESTS=1`, so a missing dependency fails the job
  instead of skipping the suite; `build-surfaces.yml` — the README **Build**
  badge — production-builds the client for every (brand, surface) pair and
  smoke-tests each standalone server (`client/scripts/smoke-surface.sh`:
  landing carries the brand, filescape/web bounces app paths to `/`, every
  other target opens `/app`), builds the client Docker image per web brand
  and the backend images, runs the electron-app unit tests, and packages
  the DMGs (`build:mac`, `build:mac:filescape`) on a macOS runner. DMG jobs
  run on pushes to the default branch and, on PRs, only when
  `electron-app/**` changed or the PR carries the `build-dmg` label (repo
  variable `DMG_BUILDS=off` disables them); the `changes` job plans the
  matrix — both apps, except that a push skips filescape when the release
  channel below is on, because that workflow builds it. Locally: `pnpm
  build` then
  `scripts/smoke-surface.sh <app> <surface>` from `client/`.
  `release-filescape.yml` is an optional filescape release channel and is
  **opt-in in this repository**: the job is skipped unless the repository
  variable `FILESCAPE_RELEASES` is `on`, which should happen only after a
  release bucket is provisioned and `FILESCAPE_DMG_URL` in
  `env.filescape.template` points at it (the one-time setup is in the
  workflow header). When
  enabled, a push to the default branch whose paths intersect what the DMG
  contains (mirrors the `files` filter in `electron-app/package.json`)
  packages `filescape.app` on `macos-15`, signs + notarizes when the
  `CSC_LINK` / `CSC_KEY_PASSWORD` / `APPLE_*` secrets exist (and asserts the
  result with `codesign`, `stapler validate`, `spctl`), and uploads to the
  public GCS URL it reads from `env.filescape.template`'s
  `FILESCAPE_DMG_URL` — the same value the landing page bakes in, so there
  is one place to change. Beside the stable `filescape.dmg` it writes
  `.sha256`, `latest.json` (version, commit, signing status) and immutable
  `releases/filescape-<v>-<utc>-<sha>.dmg` copies (newest 5 kept), then
  confirms the public URL serves the exact byte count anonymously.
  Credentials: secret `FILESCAPE_RELEASE_GCP_SA_KEY` or Workload Identity
  Federation via the `FILESCAPE_RELEASE_WIF_PROVIDER` +
  `FILESCAPE_RELEASE_GCP_SA` variables; `FILESCAPE_RELEASE_URL` overrides
  the upload target when the public URL is fronted by another host.
