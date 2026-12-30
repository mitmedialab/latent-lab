# Architecture Decision Records (ADRs)

This document catalogues the key architectural decisions made in Latent Lab. Each ADR captures the context, decision, and rationale behind a significant technical choice. Individual ADRs will be expanded into their own documents as needed.

## Status Legend

| Status | Meaning |
|--------|---------|
| **Accepted** | Decision is in effect and reflected in the codebase |
| **Proposed** | Under consideration, not yet implemented |
| **Superseded** | Replaced by a later decision |
| **Deprecated** | Still in code but planned for removal |

---

## Service Architecture & Communication

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-001](adr-001-microservices-via-docker-compose.md) | Microservices via Docker Compose | Accepted |
| [ADR-002](adr-002-dual-protocol-rest-websocket.md) | Dual Protocol (REST + WebSocket) | Accepted |
| [ADR-003](adr-003-layered-docker-compose-with-profiles.md) | Layered Docker Compose with Profiles | Accepted |

**ADR-001: Microservices via Docker Compose** — Split the system into distinct services (App Server, Processing Server, OCR Parser, Database, Object Storage, Ollama) communicating over a private bridge network. Separates the fast REST API from long-running CPU/GPU-intensive processing.

**ADR-002: Dual Protocol (REST + WebSocket)** — Use FastAPI REST for CRUD operations and a dedicated WebSocket server for real-time push notifications. The 12-step processing pipeline streams progress updates over WebSocket while all request/response operations use REST.

**ADR-003: Layered Docker Compose with Profiles** — Compose production configurations by extending a shared `docker-compose.base.yaml` with environment-specific override files. Dev environments use Docker Compose profiles (`local-storage` / `cloud-storage`) to switch between MinIO and GCP.

---

## Frontend

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-004](adr-004-nextjs-14-app-router.md) | Next.js 14 App Router | Accepted |
| [ADR-005](adr-005-zustand-client-state.md) | Zustand for Client State | Accepted |
| [ADR-006](adr-006-tanstack-query-server-state.md) | TanStack Query for Server State | Accepted |
| [ADR-007](adr-007-deckgl-d3-visualization.md) | Deck.gl + D3.js for Visualization | Accepted |

**ADR-004: Next.js 14 App Router** — Use Next.js 14 with App Router (not Pages Router) and `standalone` output for containerized deployment. Provides React Server Components and built-in streaming.

**ADR-005: Zustand for Client State** — Use Zustand with 19 fine-grained store slices instead of a single global store. Prevents unnecessary re-renders when unrelated state changes, with minimal API overhead compared to Redux.

**ADR-006: TanStack Query for Server State** — Use TanStack Query (React Query v5) for all server state (fetching, caching, mutations). Cleanly separates server state from client UI state managed by Zustand.

**ADR-007: Deck.gl + D3.js for Visualization** — Use Deck.gl v9 for GPU-accelerated WebGL rendering of embedding spaces (tens of thousands of points). D3.js provides mathematical primitives (scales, color interpolation, shapes) for labels and legends.

---

## AI & ML Pipeline

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-008](adr-008-ai-provider-abstraction.md) | AI Provider Abstraction (Factory Pattern) | Accepted |
| [ADR-009](adr-009-jsonl-batch-ai-processing.md) | JSONL-based Batch AI Processing with Rate Limiting | Accepted |
| [ADR-010](adr-010-umap-dimensionality-reduction.md) | UMAP for Dimensionality Reduction | Accepted |
| [ADR-011](adr-011-kmeans-clustering.md) | K-means Clustering with LLM-generated Labels | Accepted |
| [ADR-046](adr-046-hdbscan-topdown-topics.md) | HDBSCAN Clustering & Top-Down Topic Extraction | Accepted |
| [ADR-047](adr-047-cohere-multimodal-embeddings.md) | Cohere embed-v4 for Hosted Multimodal Embeddings | Accepted |
| [ADR-048](adr-048-multi-embedding-model-selection.md) | Multi-Embedding-Model Selection + HuggingFace Provider | Accepted |
| [ADR-049](adr-049-chat-model-selection.md) | Curated Chat-Model Selection (Llama 3.1 8B / Gemma 3 1B / GPT-4o mini / Mistral 7B) | Accepted |
| [ADR-061](adr-061-agentic-tool-use.md) | Agentic Tool Use in the AI Provider Abstraction | Accepted |
| [ADR-065](adr-065-chat-agent-full-interface-actions.md) | Chat Agent Full-Interface Actions + Snapshot Undo | Accepted |
| [ADR-066](adr-066-topic-extraction-method-separation.md) | Separate Bottom-up and Top-down Topic Storage | Accepted |

**ADR-008: AI Provider Abstraction (Factory Pattern)** — Abstract all AI calls behind a `BaseAIProvider` interface with a factory selecting the concrete implementation (OpenAI, Azure OpenAI, Ollama) from an environment variable. Enables switching between cloud and local inference without code changes. Extended by ADR-047 with Cohere and ADR-048 with HuggingFace + a curated multi-model registry.

**ADR-009: JSONL-based Batch AI Processing with Rate Limiting** — Process large embedding and topic extraction jobs by writing requests to JSONL files and replaying them through a token-bucket rate limiter. Supports resumability and prevents API quota errors.

**ADR-010: UMAP for Dimensionality Reduction** — Use UMAP for reducing high-dimensional embeddings to 2D/3D visualization coordinates. Serialized reducer models are stored in object storage for reuse. Preserves both local and global structure better than PCA, faster than t-SNE.

**ADR-011: K-means Clustering with LLM-generated Labels** — Use K-means (and MiniBatchKMeans) for grouping embedded data points. Cluster topics are LLM-generated labels for each cluster centroid. Re-clustering is supported without full reprocessing. Extended by ADR-046 with HDBSCAN alternative.

**ADR-046: HDBSCAN Clustering & Top-Down Topic Extraction** — Add HDBSCAN as an alternative clustering algorithm that discovers cluster count automatically and handles non-spherical groupings. Introduces a top-down topic extraction mode where clusters are labeled with O(k) LLM calls instead of O(n) per-item extraction. Also adds nomic-embed-vision integration in the parser service for direct image embedding in the same 768-dim vector space as text.

**ADR-047: Cohere embed-v4 for Hosted Multimodal Embeddings** — Add Cohere as a first-class embedding provider so the "Vision Model Embed" UI toggle works with a hosted API key (no Ollama, no Vertex AI). Generalises the provider multimodal batch path so any provider reporting `supports_multimodal_embedding()` can use it, and renames the internal request tag from `gemini_multimodal` to `multimodal` (legacy tag still accepted). See also [spec-image-embeddings.md](../spec-image-embeddings.md) for the end-to-end behavioural spec covering all four image-embedding branches.

**ADR-049: Curated Chat-Model Selection** — Make four chat models (Llama 3.1 8B, Gemma 3 1B, GPT-4o mini, Mistral 7B) first-class in AI Settings. Adds a single source of truth (`shared/ai_client/model_catalog.py`), `GET /chat-models/catalog` plus `POST /ollama/pull` for in-UI Ollama pulls, and pre-pulls the curated set on Ollama container startup. Ollama-first for the three open-source models; GPT-4o mini stays on OpenAI/Azure. HuggingFace GGUF is supported via Ollama's `hf.co/<repo>` pull syntax — no new provider needed. See also [chat-models.md](../chat-models.md) for the user-facing how-to.

**ADR-061: Agentic Tool Use in the AI Provider Abstraction** — Add a new, additive `chat_with_tools` method to `BaseAIProvider` (leaving `chat_completion -> str` untouched) that returns a normalized `ToolCallResponse`, plus a provider-agnostic agent loop and DB-backed document tools (`list_documents` / `read_document` / `search_documents`) so dataset Q&A becomes agentic — the model lists, reads, and searches the collection over multiple turns before answering. First implemented for Anthropic via the official SDK with prompt caching; other providers raise `NotImplementedError` until rolled out. Tools are DB-backed (not files + MCP) to preserve object-ID linkage so cited documents highlight on the map. New `POST /dataset/{id}/qa-agent` endpoint added alongside the existing single-shot `/qa-search`. Backs both the chat-only and full interface modes, so comparing them is a clean additive manipulation. See [spec-agentic-qa.md](../spec-agentic-qa.md).

**ADR-065: Chat Agent Full-Interface Actions + Snapshot Undo** — The chat agent can drive the interface, not just answer: validated UI directives (metadata filters, timeline range and playback, colour-by / size-by, semantic axes, panels) each carry a user-facing rationale and are checked server-side against `get_ui_capabilities`. List-valued metadata is matched by containment and a `search_field_values` tool finds stored values. A single-level snapshot undo restores the view before the agent's last batch. Directives never mutate datasets. See [spec-agentic-ui-actions.md](../spec-agentic-ui-actions.md).

**ADR-066: Separate Bottom-up and Top-down Topic Storage** — Adds a `topic.extraction_method` discriminator so per-item (bottom-up) and cluster-label (top-down) topics can share the `topic` / `reduced_topic` tables without capturing each other's rows. Every full reprocess purges the previous topic generation first, both label kinds are anchored on their member objects' 2D positions, and the client's Labelling Method toggle filters by the tag.

---

## Data & Storage

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-012](adr-012-postgresql-json-embeddings.md) | PostgreSQL with JSON Embeddings (no vector DB) | Accepted |
| [ADR-013](adr-013-sqlalchemy-alembic.md) | SQLAlchemy 2.0 ORM + Alembic Migrations | Accepted |
| [ADR-014](adr-014-object-storage-abstraction.md) | Object Storage Abstraction (S3-compatible / GCP) | Accepted |
| [ADR-015](adr-015-flat-text-chunks-sister-index.md) | Flat Text Chunks with Sister Index | Accepted |
| [ADR-076](adr-076-object-store-versity-gateway.md) | Versity Gateway as the Self-hosted Object Store | Accepted |
| [ADR-083](adr-083-private-object-storage.md) | Private Object Storage — Stored Objects Served under the Dataset's Access Rules | Accepted |

**ADR-012: PostgreSQL with JSON Embeddings (no vector DB)** — Store raw embedding vectors as JSON arrays in PostgreSQL rather than using a dedicated vector database. In-memory cosine similarity via sklearn is adequate for target dataset sizes (~15,000 rows per dataset).

**ADR-013: SQLAlchemy 2.0 ORM + Alembic Migrations** — Use SQLAlchemy 2.0 with pg8000 pure-Python driver (no C compilation in Docker) and Alembic for schema migrations. Connection pooling configured with pre-ping and recycling.

**ADR-014: Object Storage Abstraction (S3-compatible / GCP)** — Abstract object storage behind a `StorageConnector` supporting any S3-compatible store through the MinIO SDK (`OBJECT_STORAGE_TYPE=minio`; the bundled server is Versity Gateway since ADR-076) and Google Cloud Storage (production). Switched via environment variable.

**ADR-076: Versity Gateway as the Self-hosted Object Store** — MinIO's community edition was archived upstream and its binaries and images withdrawn, so the Docker stacks and the desktop app run Versity Gateway (Apache-2.0) instead: an S3 server over a plain directory, pinned by version in compose and by version + sha256 in the DMG download script. `shared/storage/bootstrap.py` creates the bucket from every service at start-up, replacing the `mc` helper container (its anonymous-read policy is gone since ADR-083: the bucket is private). Existing MinIO data is copied through S3 with `scripts/migrate-object-store.py`.

**ADR-083: Private Object Storage — Stored Objects Served under the Dataset's Access Rules** — Nothing in the bucket is readable by plain URL any more: the bootstrap creates it private and strips the anonymous-read policy an older release left, a GCS bucket carries no `allUsers` binding, and every object a browser sees — tiles, atlases, and now a folder dataset's uploaded files at `GET /dataset/{slug}/files/{filename}` — comes from the app server under the dataset's access rules (session, API key, or the signed atlas capability). The legacy ingest writes that path as `object.link` (`shared/storage/content_links.py`), migration `c8d9e0f1a2b3` rewrites stored bucket URLs, the exits normalise stragglers, served uploads are inline only for inert types, and the transfer script re-slugs the paths. Presigned URLs were rejected: the store's host is not browser-reachable on Docker, GCS signing needs a private key, and the bucket policy would still be the only thing between a leaked key and the data.

**ADR-015: Flat Text Chunks with Sister Index** — Store long documents as multiple sibling `Object` records sharing a `sisters` field. Chunking preserves semantic granularity for embedding and similarity search while allowing full document reassembly in the UI.

---

## Visualization Pipeline

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-016](adr-016-texture-atlas-lapjv-layout.md) | Texture Atlas Thumbnails + LapJV Layout | Accepted |
| [ADR-062](adr-062-topic-lineage-filtering.md) | Topic-label Lineage Filtering + Selection Enabled by Default | Accepted |
| [ADR-067](adr-067-viewport-tiling.md) | Viewport-Based Tiling for Large-Scale Map Loading | Proposed |
| [ADR-075](adr-075-user-selectable-timeline-field.md) | User-selectable Timeline Field | Accepted |

**ADR-016: Texture Atlas Thumbnails + LapJV Layout** — Pack thumbnails into sprite atlas textures to minimize GPU draw calls. Use the Linear Assignment Problem (Jonker-Volgenant) algorithm for collision-free point label placement in the visualization.

**ADR-062: Topic-label Lineage Filtering + Selection Enabled by Default** — Clicking an HDBSCAN hierarchy topic label now filters the *labels* by hierarchy lineage, not just the points: selecting a parent topic shows only its sub-topics (descendants), selecting a sub-topic shows only its parent topics (ancestors), and sibling/cousin branches are hidden. `computeLineageLabelIds` (in `Visualization/utils/topics.ts`) derives the lineage purely from each `ClusterLabel.member_object_ids` versus the highlighted `selectedObjectIds` set — a label is kept iff `M_L ⊆ M_sel` (self/descendant) or `M_sel ⊆ M_L` (ancestor) — so it stays in sync with the existing points/thumbnails subset and needs no extra state. The per-level hierarchy `TextLayer` filters its `data` accordingly; the filter is gated on `selectedTopics.length` so non-topic selections (e.g. centroid clicks) don't hide labels. Also restores `enableTopicSelection: true` in the config store's `resetToDefaults()` (which runs on unmount against the singleton store and had been flipping selection off by default after the first navigation).

**ADR-067: Viewport-Based Tiling for Large-Scale Map Loading** — Google-Maps/Nomic-Atlas-style tiling (grid partition of embedding space, coarse aggregates at low zoom, per-point detail at high zoom, client fetches only tiles intersecting the viewport) as a future path to scaling past what progressive loading + topic-first ordering can handle. Proposed and deliberately not scheduled — captures the design shape for when dataset sizes actually justify it.

**ADR-075: User-selectable Timeline Field** — The timeline slider is no longer hard-wired to the parsed `Object.date`: `dataset.settings.timeline_field` maps it to any eligible metadata column. The owner's choice persists through `PATCH /dataset/{id}/settings` and is what everyone opens with; any viewer can switch for their own session. One heuristic, identical in TypeScript and Python and pinned by a shared fixture, classifies a field as a year, a date or a plain number — the last adds a `numeric` timeline mode.

---

## Infrastructure & Operations

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-017](adr-017-shared-jwt-authentication.md) | Shared JWT Authentication (NextAuth v5 + FastAPI) | Accepted |
| [ADR-018](adr-018-live-folder-monitoring.md) | Live Folder Monitoring (watchdog + MD5 Reconciliation) | Accepted |
| [ADR-019](adr-019-ocr-microservice.md) | OCR as Separate Microservice (Docling) | Accepted |
| [ADR-020](adr-020-parallel-dataset-processing.md) | Parallel Dataset Processing with Recovery | Accepted |
| [ADR-074](adr-074-branded-deployments.md) | Branded Deployments — One Codebase, Three Products | Accepted |

**ADR-017: Shared JWT Authentication (NextAuth v5 + FastAPI)** — Use NextAuth v5 with Credentials provider and JWT session strategy, sharing a single `AUTH_SECRET` with FastAPI for JWT verification. Avoids database session storage and extra round-trips.

**ADR-018: Live Folder Monitoring (watchdog + MD5 Reconciliation)** — Use Python `watchdog` for real-time filesystem monitoring with MD5 hash-based change detection. A startup reconciliation pass catches changes missed during container downtime.

**ADR-019: OCR as Separate Microservice (Docling)** — Isolate CPU/GPU-intensive OCR and document parsing into an optional microservice using Docling. Supports native macOS MPS acceleration for development and Docker for production. Extended with nomic-embed-vision endpoints for direct image embedding (ADR-046).

**ADR-020: Parallel Dataset Processing with Recovery** — Use asyncio with a `ParallelDatasetProcessor` for concurrent dataset processing jobs. Database-backed state enables recovery of datasets stuck in "processing" status after a server crash.

**ADR-074: Branded Deployments — One Codebase, Three Products** — A deployment is exactly one app — Latent Lab (`platform`), Algorithmic Mirror (`mirror`) or filescape — chosen at process start by `LATENTLAB_APP`, with its own database and accounts; `LATENTLAB_SURFACE` is `web` or `electron`. `shared/app_registry.py` defines which ingest doors each (app, surface) opens, `app_server/app_gating.py` enforces that as a route dependency on every door (closed doors answer 404), and `GET /v1/app` publishes the same allowlist. The client bakes only presentation (`NEXT_PUBLIC_LATENTLAB_APP`). Filescape on the web is a landing page that can deploy as the client container alone.

---

## Tooling & Packaging

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-021](adr-021-template-environment-configuration.md) | Template-based Environment Configuration | Accepted |
| [ADR-022](adr-022-uv-python-dependencies.md) | uv for Python Dependencies | Accepted |
| [ADR-023](adr-023-pnpm-frontend-dependencies.md) | pnpm for Frontend Dependencies | Accepted |
| [ADR-024](adr-024-electron-desktop-packaging.md) | Electron Desktop Packaging | Accepted |

**ADR-021: Template-based Environment Configuration** — One `.env` template per deployment target (`dev`, `dev-cloud`, `gcp`, `proxy`, `client-dev`), generated via `make env <type>`. Prevents accidental use of production credentials in development.

**ADR-022: uv for Python Dependencies** — Use `uv` (not pip/poetry) for Python dependency management with `pyproject.toml` per service. Local path dependency for the `shared` package enables hot-reloading during development.

**ADR-023: pnpm for Frontend Dependencies** — Use pnpm for the Next.js client. Symlinked `node_modules` structure is more disk-efficient and faster than npm for large dependency trees.

**ADR-024: Electron Desktop Packaging** — Package the entire stack as a macOS desktop application using Electron, running services **natively** (no Docker). Per-service managers in `electron-app/native/` orchestrate PostgreSQL, the object store (a bundled Versity Gateway binary since ADR-076; MinIO at the time of writing), Ollama, the Python venv (uv), the Next.js standalone server, and the OCR parser. A dynamic port registry lets users keep other apps on the default ports, and an orphan-cleanup pass at startup and shutdown identifies leftover services from a crashed run via the inherited `LATENTLAB_INSTANCE` tag plus path fingerprints.

---

## Specialized Features

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-025](adr-025-algorithmic-mirror-pipelines.md) | Algorithmic Mirror Ingestion Pipelines | Accepted |
| [ADR-026](adr-026-three-layer-test-strategy.md) | Three-Layer Test Strategy | Accepted |

**ADR-025: Algorithmic Mirror Ingestion Pipelines** — Specialized ingestion pipelines for third-party APIs (Netflix, TikTok, YouTube) isolated in a separate `algorithmic_mirror` module. Keeps the main processing flow clean while supporting specialized research use cases.

**ADR-026: Three-Layer Test Strategy** — Organize tests into Infrastructure (Layer 1), API (Layer 2), and E2E/Playwright (Layer 3). Layered approach allows fast feedback at lower layers without running slow browser tests. *Historical:* that layout and its `make test-infra|api|e2e` targets no longer exist; the suite is the flat `tests/` pytest tree plus the client's vitest and the desktop app's `node:test` suites, run with `make test [unit|database|mirror|client|all]` and in CI (see the status note in the ADR and ADR-038).

---

## Observability & Reliability

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-027](adr-027-logging-strategy.md) | Logging Strategy | Accepted |
| [ADR-028](adr-028-health-checks-readiness.md) | Health Checks & Readiness | Accepted |
| [ADR-029](adr-029-monitoring-metrics.md) | Monitoring & Metrics | Proposed |
| [ADR-030](adr-030-pipeline-checkpointing.md) | Pipeline Checkpointing & Error Recovery | Proposed |

**ADR-027: Logging Strategy (Shared Logger, No Structured Output)** — Custom `LatentLabLogger` in `shared/utils/logging.py` wraps Python's `logging` module with auto-detected service names. Currently human-readable text only. Gaps: inconsistent adoption (some services use `print()` or raw `logging`), no JSON/structured output, no correlation/request IDs, no environment-configurable log level.

**ADR-028: Health Checks & Readiness (Shallow, Partial Coverage)** — App Server and Processing Server expose `/health` returning `{"status":"ok"}` with no downstream dependency checks. Docker healthchecks are defined for PostgreSQL, MinIO, OCR Parser, and Ollama but not for App Server or Processing Server. No liveness vs readiness distinction.

**ADR-029: Monitoring & Metrics (None)** — No Prometheus endpoints, no APM integration (Sentry, Datadog, New Relic), no distributed tracing. Processing metrics (`ProcessingMetrics`) are in-memory only and lost on restart. No dashboards or alerting infrastructure. Needs a decision on observability stack.

**ADR-030: Pipeline Checkpointing & Error Recovery** — Failed datasets restart from step 1 of 12 with no step-level checkpointing. Startup recovery resets stuck datasets to `"pending"`. No circuit breaker for downstream AI providers — if OpenAI is down, all embedding requests fail individually (3 retries each) before the dataset is marked `"error"`. No structured dead-letter mechanism for failed datasets.

---

## API Design & Contracts

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-031](adr-031-api-versioning-response-conventions.md) | API Versioning & Response Conventions | Accepted |
| [ADR-032](adr-032-websocket-message-protocol.md) | WebSocket Message Protocol | Accepted |
| [ADR-033](adr-033-frontend-backend-type-contract.md) | Frontend-Backend Type Contract | Accepted |

**ADR-031: API Versioning & Response Conventions** — Only `/v1/auth/*` routes are versioned; all ~40 other endpoints are unversioned (half-completed migration). No standard response envelope — success shapes vary per endpoint (bare bool, dict, array, raw string). Error responses use FastAPI's default `{"detail": "..."}`. At the time of writing no list or data endpoint paginated; `/data` has since gained `limit` / `offset` and keyset (`after` / `until`) paging and `/metadata` a lazy summary view (see "Map loading pipeline" in `CLAUDE.md`). Only auth routes declare `response_model=` for output validation.

**ADR-032: WebSocket Message Protocol** — Messages are JSON objects routed by `type` field with optional `dataset_id` for scoping. No formal schema, no message versioning, no handshake. Server echoes `"Received: {msg}"` as accidental acknowledgment noise. Client uses pub/sub channel routing with compound keys (`${type}_${dataset_id}`). No shared type registry between what the server sends and what the client expects.

**ADR-033: Frontend-Backend Type Contract** — No shared type definitions between Python backend and TypeScript frontend. Frontend string-matches WebSocket message types against hardcoded literals. `fastapi-adapter.ts` is a second raw-fetch HTTP client that duplicates `api.ts` logic for auth routes. Pydantic request models have inconsistent naming conventions (`summarizeBody` vs `CSVUploadBody`) and untyped fields (`list`, `dict` instead of generics).

---

## Security

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-034](adr-034-security-headers-cors.md) | Security Headers & CORS Policy | Accepted |
| [ADR-035](adr-035-api-rate-limiting.md) | API Rate Limiting | Proposed |
| [ADR-036](adr-036-file-upload-security.md) | File Upload Security | Accepted |
| [ADR-037](adr-037-secrets-container-security.md) | Secrets Management & Container Security | Accepted |
| [ADR-056](adr-056-per-user-settings.md) | Per-user + Per-call AI / Pipeline Settings, with Minimal RBAC | Proposed |
| [ADR-057](adr-057-encryption-at-rest.md) | Encryption at Rest for Secrets in Settings + Tenant Credentials | Proposed |
| [ADR-063](adr-063-forgot-password-recovery.md) | Forgot-password Recovery across Deployments | Accepted |
| [ADR-077](adr-077-admin-only-publishing.md) | Admin-only Publishing of Datasets | Accepted |
| [ADR-083](adr-083-private-object-storage.md) | Private Object Storage — Stored Objects Served under the Dataset's Access Rules | Accepted |

**ADR-034: Security Headers & CORS Policy** — Snapshot of 2026-02-19 (see the status note in the ADR): at the time, zero security headers at any layer (no CSP, HSTS, X-Frame-Options, X-Content-Type-Options) across Next.js, FastAPI, and nginx. Since then `client/src/middleware.ts` sets CSP `frame-ancestors` on every response (ADR-053) and `client/next.config.js` sets `X-Content-Type-Options: nosniff` and `Referrer-Policy` on every route (open-source hardening change). Still true: the App Server's CORS whitelist uses `allow_methods=["*"]` and `allow_headers=["*"]`, and the OCR Parser uses `allow_origins=["*"]`.

**ADR-035: API Rate Limiting (None)** — Snapshot of 2026-02-19: no HTTP-level rate limiting on any endpoint. No `slowapi`, `fastapi-limiter`, or equivalent middleware. High-cost endpoints (QA search, embedding generation, summarization, file uploads) are completely unthrottled. Ollama has provider-level rate limiting for AI calls but this does not protect the HTTP API surface. The open-source hardening change added `app_server/rate_limit.py`, an in-process per-IP limiter on the authentication endpoints and the telemetry sink only (see the status note in the ADR).

**ADR-036: File Upload Security** — Snapshot of 2026-02-19: no maximum file size limits enforced at the API layer. Upload filenames (`file.filename`) are used unsanitized in storage object keys, allowing path traversal in the key namespace. File extension is validated against an allowlist (now `SUPPORTED_EXTENSIONS` in `shared/utils/file_types.py`), but MIME content type is trusted from the client with no magic-bytes inspection. Path traversal for `file://` local file serving is correctly protected via `os.path.abspath` + `startswith`. Since the open-source hardening change the storage key takes only the filename's basename and each file is capped at `LATENTLAB_MAX_UPLOAD_BYTES` (default 200 MB); see the status note in the ADR.

**ADR-037: Secrets Management & Container Security** — Snapshot of 2026-02-19 (see the status note in the ADR): secrets are plaintext in `.env` files with no vault or rotation; secrets at rest in the database have since been encrypted under `LATENTLAB_ENCRYPTION_KEYS` (ADR-057), and the `dataset.api_key` column is deprecated (never read, no longer written). The pre-release history that once contained committed API keys is archived privately and is not part of this repository. Still true: Docker Compose defaults to well-known credentials (`postgres`/`minioadmin`) if `.env` is missing, the Python services (App Server, Processing Server) run as root, no service sets `security_opt` or `cap_drop` (memory limits now exist on the processing server and generate worker). The object-store bucket (Versity Gateway since ADR-076) was anonymous-read by design until ADR-083 made it private.

**ADR-056: Per-user + Per-call AI / Pipeline Settings, with Minimal RBAC** — Replaces the single shared `system_settings` row as the only lever on pipeline behaviour. Introduces two roles (`user`, `admin`) and a layered settings model with two paths: upload-time settings are per-user and can be overridden per call (upload bodies and MCP tools accept `settings`), while query-time settings stay admin-managed deployment policy. The resolved settings are snapshotted into `dataset.settings` at creation.

**ADR-057: Encryption at Rest for Secrets in Settings + Tenant Credentials** — Secret-flagged settings fields and tenant HMAC secrets are encrypted with Fernet under a deploy-level key in `LATENTLAB_ENCRYPTION_KEYS` (comma-separated, newest first, so rotation needs no downtime). Encrypted values carry an `enc::` envelope and plaintext still reads through, so the migration can roll out gradually. Non-dev deployments refuse to boot without the key.

**ADR-063: Forgot-password Recovery across Deployments** — Self-serve password reset: single-use, one-hour tokens stored only as hashes under a `password-reset:` namespace in `verification_tokens` (no migration); endpoints that answer identically for known, unknown and throttled emails; and a delivery chain — SendGrid, then SMTP, then the reset link printed to the app-server log — so every deployment profile has a working path.

**ADR-077: Admin-only Publishing of Datasets** — Only admins may make a dataset public (`PATCH /dataset/{id}/visibility` with `public: true`, on any dataset); owners and admins may make one private. Every create path stores `public` only when an admin asked for it, so uploads are private by default and the homescreen is curated. Ownerless legacy rows are listed for admins only. Predicates live in `shared/auth/roles.py`; no schema change.

---

## CI/CD & Quality

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-038](adr-038-cicd-pipeline.md) | CI/CD Pipeline | Proposed |
| [ADR-039](adr-039-dependency-vulnerability-scanning.md) | Dependency Management & Vulnerability Scanning | Proposed |

**ADR-038: CI/CD Pipeline (None)** — Snapshot of 2026-02-19, when `.github/` held only a PR template and no tests ran anywhere. Superseded in practice: six workflows under `.github/workflows/` now run pytest (plain and pgvector-Postgres-backed), the Algorithmic Mirror suites, the client's type-check / ESLint / vitest, the five brand × surface builds with smoke runs, the Docker image builds, the Electron unit tests, the DMG packaging, the filescape release channel and the PyPI publish (see the status note in the ADR). A Dependabot configuration (`.github/dependabot.yml`) came with the open-source hardening change. Still absent: pre-commit hooks and dependency / image scanning in CI (ADR-039).

**ADR-039: Dependency Management & Vulnerability Scanning (None)** — Snapshot of 2026-02-19: no Dependabot (since added, `.github/dependabot.yml`), Snyk, Trivy, `pip-audit`, `bandit`, or `semgrep` integration. No static analysis in any pipeline. Pinned dependencies include versions with known CVEs (`aiohttp==3.8.4`, `cryptography==41.0.1`, `certifi==2023.5.7`) — still in the lockfiles at the time of the ADR's status note. Dependencies are managed via `uv` (ADR-022) and `pnpm` (ADR-023) with lock files, but no automated audit runs against them.

---

## Data & Performance

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-040](adr-040-database-indexing-query-strategy.md) | Database Indexing & Query Strategy | Accepted |
| [ADR-041](adr-041-caching-strategy.md) | Caching Strategy | Accepted |
| [ADR-042](adr-042-data-backup-export-lifecycle.md) | Data Backup, Export & Storage Lifecycle | Proposed |

**ADR-040: Database Indexing & Query Strategy** — Foreign key indexes exist on all join columns. No composite indexes (e.g., `(dataset_id, kmeans_cluster)`), no index on frequently-queried columns (`object.title`, `dataset.owner_id`, `dataset.status`). No eager loading configured — SQLAlchemy defaults to lazy loading on all relationships, risking N+1 queries. Embedding search is an O(n) full scan via sklearn cosine similarity in Python, not a database-level vector index.

**ADR-041: Caching Strategy (Ad-hoc, No Distributed Cache)** — Client uses React Query with 60s default stale time (10 min for visualization data). Backend sets `Cache-Control: max-age=3600` on atlas/thumbnail endpoints only. Several module-level in-memory caches in the processing server (parser results, tokenizer singleton, progress). Atlas cache busting via query parameter versioning. No Redis, no ETags, no CDN, no HTTP caching headers on other endpoints.

**ADR-042: Data Backup, Export & Storage Lifecycle (None)** — No automated backup system. No data export API endpoint (the map's list view exports loaded rows to CSV in the browser). Dataset deletion via the API removes all database rows (15-step transactional cascade, plus the v2 tables and retained v2 raw batches since ADR-071) but does not delete a legacy dataset's files from object storage, leaving orphaned objects. The CLI `remove_dataset.py` script also only removes database rows.

---

## Privacy & Compliance

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-043](adr-043-data-privacy-retention.md) | Data Privacy & Retention | Proposed |

**ADR-043: Data Privacy & Retention** — Snapshot of 2026-02-19 (see the status note in the ADR). No GDPR right-to-erasure workflow. `UserRepository.delete_user()` existed without an endpoint; `DELETE /v1/auth/me` now exposes it (sessions, OAuth accounts, user row). User deletion does not cascade to owned datasets. OAuth `access_token` and `refresh_token` are stored in plaintext database columns. No data retention TTL or automatic expiry. No audit logging of data access. No PII detection or redaction in uploaded content. No cookie consent or privacy banner infrastructure.

---

## UX Infrastructure

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-044](adr-044-accessibility-strategy.md) | Accessibility Strategy | Accepted |
| [ADR-045](adr-045-theme-system.md) | Theme System | Accepted |

**ADR-044: Accessibility Strategy (Minimal)** — Sparse and inconsistent ARIA coverage. `aria-label` present on Spinner, delete buttons, and MUI Table components. Deck.gl WebGL canvas is inherently inaccessible to screen readers and keyboard-only users. No skip navigation links, no focus-visible styling strategy, no ARIA live regions for real-time WebSocket-driven status updates, no `alt` text enforcement pattern.

**ADR-045: Theme System (CSS Variables, Partial MUI Integration)** — Custom CSS variable system using `data-theme` attribute on `document.documentElement`, toggled via Zustand store persisted to `localStorage`. ~50+ CSS variables defined for light and dark modes in `globals.css`. MUI components use their default styles and do not follow the custom theme toggle. No `prefers-color-scheme` media query integration — always starts in dark mode unless user has a stored preference.

---

## Pipeline Internals

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-050](adr-050-lazy-file-streaming.md) | Lazy File Streaming during DOWNLOADING_DATA | Accepted |
| [ADR-052](adr-052-url-live-folder-sync.md) | URL-based Live Folder Sync (Extensible Source Adapters) | Accepted |
| [ADR-053](adr-053-tenant-push-sources.md) | Tenant Push-Mode Sources + Iframe SSO | Accepted |
| [ADR-054](adr-054-programmatic-api-keys.md) | Programmatic API Access via Personal API Keys | Accepted |
| [ADR-055](adr-055-agent-friendly-access.md) | Agent-friendly Access (MCP server, device-code auth, OpenAPI manifest) | Accepted |
| [ADR-058](adr-058-author-chunking-for-git-sources.md) | Author-level chunking for git sources | Accepted |
| [ADR-059](adr-059-owner-live-source-knobs.md) | Owner-controlled live source knobs (pause + extension exclusion) | Accepted |
| [ADR-060](adr-060-google-drive-live-source.md) | Google Drive folder live source (per-user OAuth) | Accepted |
| [ADR-064](adr-064-frontmatter-dates-and-cluster-detail-knobs.md) | Frontmatter article dating + per-dataset cluster-detail knobs | Accepted |

**ADR-050: Lazy File Streaming during DOWNLOADING_DATA** — `get_data_from_folder` no longer buffers every file's bytes into a single `raw_data` list. Live-folder items carry a filesystem `path`, MinIO/GCS items carry a `cloud_key`, and bytes are read on demand inside `_send_parser_batch`. Peak file-byte memory drops from `O(total dataset size)` to `O(PARSER_BATCH_SIZE × PARSER_MAX_CONCURRENT_BATCHES)` without changing throughput. Adds `MAX_FILE_BYTES_FOR_PROCESSING` (default 256 MB) as a defensive guard against pathological single files, plus `get_file_metadata_only()` on the storage abstraction. Resolves the 39 GB process growth observed on the Electron deployment when processing a code repository.

**ADR-052: URL-based Live Folder Sync (Extensible Source Adapters)** — Adds an orthogonal `source_type` axis to `Dataset` plus a `LiveSourceAdapter` registry in `shared.live_sources`. URL-sourced datasets (today: `git`; designed for future `http_json`, `atom_feed`, `s3_prefix`) flow through one polymorphic `LiveSourceWatcher` whose tick calls `adapter.fetch_changes(token)` and stages the diff onto the existing watcher buffers. The git adapter clones repos into `${GIT_REPOS_PATH}/<dataset_id>/` and diffs SHAs (provider-neutral; works for any HTTPS git remote). Pipeline steps 5–12 are unchanged; only ingestion sourcing differs. Webhook receiver supports any registered adapter via a generic `/webhooks/source/{id}` endpoint with HMAC verification; back-compat shim keeps `/webhooks/git/{id}` working. Strict embedding-model lock recorded in `dataset.settings`.

**ADR-053: Tenant Push-Mode Sources + Iframe SSO** — Builds on ADR-052 to let an external SaaS partner push pre-embedded items into LatentLab and embed the map in an iframe, with one independent LatentLab user per partner user. Adds a `Tenant` table (slug, hmac_secret, jwt_public_key) and `users.tenant_id` / `users.tenant_external_id` so `(tenant, external_id)` pairs uniquely identify partner users. Push adapters (`PushSourceAdapter`) persist incoming JSONL batches under `${LIVE_SOURCES_PATH}/{source_type}/{dataset_id}/{pending,processed}/`; the watcher drains pending into a coalesced change set with field-wise merge so soft-delete batches (`activeCollected: false`) overlay rather than clobber existing data. Iframe SSO is a single token-exchange endpoint: `POST /v1/auth/tenant-exchange` verifies an RS256 tenant JWT against `Tenant.jwt_public_key`, auto-provisions the LatentLab user, and mints a NextAuth-compatible HS256 JWT — no auth rebuild. `POST /embed` form-handler sets the `(__Secure-)authjs.session-token` cookie with `SameSite=None` and redirects into `/app`. CSP `frame-ancestors` per-route via `EMBED_FRAME_ANCESTORS`. Pipeline step 5 short-circuits when items already carry an embedding. `make tenant create` provisions HMAC + RS256 keypair.

**ADR-054: Programmatic API Access via Personal API Keys** — Adds personal API keys (`lk_live_<32 hex>`) so any LatentLab user can drive every protected endpoint from a script — uploads (CSV / folder / Algorithmic Mirror), dataset CRUD, settings toggles, search, reprocessing — without browser cookies. New `api_keys` table stores SHA-256 hash + 16-char prefix; full key shown once at creation. The auth resolver chain becomes "API key Bearer → NextAuth JWT → 401" so existing endpoints become programmatic without signature changes. Three management routes (`POST/GET/DELETE /v1/auth/api-keys`) are deliberately session-cookie only — keys can't manage other keys, preventing lateral-movement and recursive lockouts. v1 defaults: full-account permissions, optional 365-day expiry, no rate limiting, no test-mode keys (all explicitly deferred). UI lives at `/account`. Docs: `docs/spec-api-keys.md`.

**ADR-055: Agent-friendly Access (MCP server, device-code auth, OpenAPI manifest)** — Phase 1.5 of the programmatic-API-access plan: makes the API usable by LLM agents given just a deployment URL. Three additive surfaces. (1) **OAuth-style device-code flow** (`/v1/auth/device/{start,poll,approve,info}` + new `device_codes` table): an agent prints a verification URL + 8-char code; the user opens `/device` in a browser, types the code, clicks Approve; the server mints an API key and returns it on the next poll exactly once. No more "go log in, click these buttons, paste the key back." (2) **`latentlab.mcp`** (the `python/` package on PyPI) — first-class [Model Context Protocol](https://modelcontextprotocol.io/) server that any MCP-aware host (Claude Desktop, Claude Code, Cline, Anthropic Agent SDK) can mount; ships typed tools `latentlab_login`/`list_datasets`/`upload_csv`/`create_live_url_dataset`/`search`/`wait_for_processing`/`dataset_url` so LLMs don't have to stitch together polling and URL construction. (3) **Discovery layer** — `GET /api/` returns a manifest pointing at the auth scheme, device-code bootstrap URLs, OpenAPI spec, and most-used operations; `summary=`/`description=` annotations added to the hot endpoints (datasets list/get, upload sheet/folder, settings, reprocess, search, create-live-url-dataset); new `docs/agent-quickstart.md` written *for* an LLM with imperative recipes for the common workflows.

**ADR-058: Author-level chunking for git sources** — A git-sourced dataset can opt into one-Object-per-author-region ingest via `dataset.settings.code_chunking_method = "author"`. `GitSourceAdapter` clones with full history (no `--depth=1`) so `git blame --porcelain -w -M -C` can attribute lines; `processing_server/utils/git_chunker.py` groups consecutive same-author lines into regions (short minority runs absorbed into the surrounding majority, `code_chunking_min_region_lines`). Each region emits one cleaned_item carrying `author_name`/`author_email`/`commit_sha`/`commit_date`/`chunk_start_line`/`chunk_end_line`/`source_file`, which flow through the existing metadata-copy path into the dynamic `metadata-table-{id}` — no `Object` schema change — so color-by and Metadata Filters pick them up for free. `link_for` appends `#L<s>-L<e>` to the GitHub blob URL. Backfill existing datasets via `make backfill-author-chunks id=<id>`.

**ADR-059: Owner-controlled live source knobs (pause + extension exclusion)** — Two orthogonal owner-only knobs for any live URL dataset. `dataset.sync_paused` (top-level boolean column) short-circuits the watcher tick and webhook deliveries (signature still verified, sync dropped); `sync-now` returns 409 when paused; `reprocess` is intentionally *not* gated. `PipelineSettings.exclude_extensions` (list, in `dataset.settings`, mirrored to the vendored MCP copy) composes with the deployment `SUPPORTED_EXTENSIONS` allowlist at the adapter's `is_processable` predicate so excluded files never get walked/cloned/blamed/embedded; normalized server-side (lowercased, leading-dot, dedup-sorted). PATCH is non-destructive on the read side — adding an extension only filters future syncs. Surfaced on the upload form, settings drawer, homescreen tile (pause only), `PATCH /dataset/{id}/source`, and the `latentlab_patch_dataset_source` MCP tool.

**ADR-060: Google Drive folder live source (per-user OAuth)** — Adds `source_type="gdrive"`, a third pull-mode/materialises-on-disk adapter. It mirrors a Drive folder recursively into `${GIT_REPOS_PATH}/<dataset_id>/`, diffing a persisted `.gdrive_manifest.json` (file id → modifiedTime/md5) against a fresh listing; `sync_token` is the manifest hash, so the existing `LiveSourceWatcher` + `get_data_from_folder` path runs unchanged. Auth is **per-user OAuth**: the upload modal runs a consent popup (`GET /v1/auth/gdrive/start` → Google → `/v1/auth/gdrive/callback`, which `postMessage`s the refresh token to the opener with a signed-`state` CSRF guard), and the refresh token is submitted as the dataset's `auth_token` — encrypted at rest in `auth_secret_ciphertext`, same as a git PAT. The adapter mints short-lived access tokens per sync via `google-auth` and calls Drive's REST API directly (no `google-api-python-client`). `settings.gdrive_export_native` exports native Docs/Slides→`.txt` and Sheets→`.csv` (first tab only); `exclude_extensions` composes with the allowlist as for git. Requires `GOOGLE_OAUTH_CLIENT_ID`/`GOOGLE_OAUTH_CLIENT_SECRET`/`GOOGLE_OAUTH_REDIRECT_URI`; inert (503 on connect) when unset. Poll-only — Drive push channels rejected for v1.

**ADR-064: Frontmatter article dating + per-dataset cluster-detail knobs** — Folder items take their date from YAML frontmatter (configurable keys) instead of the file's modification time, and the HDBSCAN sub-clustering knobs (`topdown_hierarchy_depth`, `topdown_min_subcluster_size`, `cluster_selection_method`) become per-dataset owner settings, so an existing dataset can be re-clustered without recreating it. Dates are written at ingest; Reprocess does not rewrite them.

---

## v2 Engine & Generate

| ADR | Title | Status |
|-----|-------|--------|
| [ADR-068](adr-068-redesign-p1-foundations.md) | Backend Redesign Phase 1 — Foundations (v2 schema, job queue, event feed) | Accepted |
| [ADR-069](adr-069-redesign-p2-ingest-core.md) | Backend Redesign Phase 2 (core) — Universal Diff Ingest Engine | Accepted |
| [ADR-070](adr-070-redesign-p2-live-bridge-p3-serving.md) | Backend Redesign — P2 Live-source Bridge + P3 Serving Core | Accepted |
| [ADR-071](adr-071-redesign-p2-doors-p4-migration.md) | Backend Redesign — Remaining P2 Doors + P4 (retention, migration, delete parity) | Accepted |
| [ADR-072](adr-072-redesign-p5-analysis.md) | Backend Redesign — P5 Analysis Plane (topics, harmonization, generations) | Accepted |
| [ADR-073](adr-073-generate-dataset-collection.md) | Generate — Agentic Dataset Collection on the v2 Engine | Proposed |
| [ADR-078](adr-078-v2-default-engine.md) | A Deployment-level Default Engine, Routed per Door by Parity | Proposed |
| [ADR-080](adr-080-v2-media-embedding-lane.md) | The v2 Media Embedding Lane (images into the frozen space) | Accepted |

The v2 engine runs beside the legacy 12-step pipeline. Since ADR-078 the built-in default engine for NEW datasets is `v2` on the doors at parity (CSV / Google Sheets / SDK, partner push, Generate, local live folders); `LATENTLAB_DEFAULT_ENGINE=legacy` or the admin AI Settings restore the legacy default, `dataset.settings.engine` still pins one dataset, and existing datasets keep the engine stored on their row.

**ADR-068: Backend Redesign Phase 1 — Foundations** — The substrate, inert by default: a v2 schema in `shared/database/v2/` (content, embedding and execution planes, with vectors on pgvector), a Postgres job queue (`SKIP LOCKED` claims, content-key dedupe as checkpointing, dependency gating, heartbeat leases) run by worker processes inside the processing server, and a per-dataset event feed.

**ADR-069: Backend Redesign Phase 2 (core) — Universal Diff Ingest Engine** — Every delivery goes through one content-hash diff (`upsert_batch`: modified / renamed / retracted / unchanged) and a parse → chunk → embed → item-embed job DAG. Each dataset's embedding space is frozen at creation. Multi-field items give every unstructured column its own chunks and vectors, and unchanged content costs nothing to re-deliver.

**ADR-070: Backend Redesign — P2 Live-source Bridge + P3 Serving Core** — Live sources sync through `source_sync` jobs with at-least-once semantics. Projections are generational (PCA by default, UMAP optional, stable-layout transforms). `app_server/serving_v2.py` serves the legacy wire shapes from v2 tables, so the existing client renders v2 datasets unchanged, and search is pgvector ANN in the dataset's frozen space.

**ADR-071: Backend Redesign — Remaining P2 Doors + P4** — Every ingest door reaches the v2 engine: the push door rides a provided-vector lane, Google Drive gains full-state recovery, and a read-only local-folder source is added. CSV uploads retain their deliveries so `/reprocess` truly re-ingests. A legacy dataset migrates with its embeddings verbatim and an atomic engine cutover; deletion has v2 parity; the event feed bridges to the legacy WebSocket message.

**ADR-072: Backend Redesign — P5 Analysis Plane** — A unified topic schema (`topic_set` / `topic_node` / `topic_member`) with a content-keyed extraction cache. Bottom-up extraction is harmonized by alias match, embedding blocking and LLM canonicalization; top-down clusters in mid-dimensional space and labels with an LLM. The depth tree is persisted. Refits are generational, Procrustes-aligned to the promoted frame with drift metrics, and promoted explicitly.

**ADR-073: Generate — Agentic Dataset Collection on the v2 Engine** — "Describe the map you want, and the system goes and gets the data." A planning agent in the app server holds discovery and proposal tools only; the stored plan is executed solely by a human-clicked `approve` endpoint, so scraped text has no path to action. Collection runs as job kinds on the shared queue in a separate `generate-worker` container and lands through the standard v2 door. Offered on hosted stacks with a tool-capable chat provider; structurally absent on Electron. See [spec-generate-collection.md](../spec-generate-collection.md).

**ADR-078: A Deployment-level Default Engine, Routed per Door by Parity** — `shared/engine_routing.py` decides the engine for every NEW dataset: request `settings.engine` > user / tenant AI Settings pin > deployment default (`default_engine` in the homescreen AI Settings → `LATENTLAB_DEFAULT_ENGINE` → the built-in `v2`). The default moves only the doors at ingest parity (CSV / Google Sheets, partner push, Generate, and — since ADR-081 phase 4 — local live folders); live URL sources (git, Google Drive) go to v2 on an explicit ask only (no author lane); the multipart folder upload and the Algorithmic Mirror merge have no v2 lane, so they stay on legacy with the reason logged and refuse an explicit `v2` with a 422 instead of stranding a row. Carries the full door × feature parity audit (every viewer gap it found — search bar, chat agent, cluster colours, thumbnails, concepts, overlays, the Convergence Lens, synthetic ideas, home-tile count — has since been closed in phases A–O) and the list of what the owner must decide. The built-in default is `v2` since phase P; `LATENTLAB_DEFAULT_ENGINE=legacy` or the admin AI Settings keep the 12-step pipeline for new datasets, and existing datasets are unaffected.

**ADR-080: The v2 Media Embedding Lane** — The v2 embed step embeds the image chunks the doors already store, keyed on the dataset's FROZEN space the way text is: a joint-space model (CLIP, SigLIP2) routes both text and images through the vision provider, a native multimodal provider (Cohere, Gemini) embeds the image alone into the text space, and otherwise a vision-capable chat model captions the image and the caption is embedded — `image_embedding_method` orders the last two, `include_images=false` skips them. Image vectors reuse by content hash like text, a failed fetch never fails an item with text, an image-only row gets a point (and heals on reingest when its fetch failed), `image_item_policy` (`blend` | `image_only`) decides the item vector, and the top-down labeller shows sampled images to a vision-capable chat model as the legacy one does. `shared/ingest/media.py` holds the fetcher (timeout, byte cap, `data:` and `storage://` refs) and the capability resolver; `EmbeddingSpace.modality_coverage` is stamped at last.
