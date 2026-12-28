<p align="center">
  <a href="https://latentlab.media.mit.edu"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/brand/latent-lab-dark.png"><img src="docs/img/brand/latent-lab-light.png" alt="Latent Lab" width="128" height="128"></picture></a>
</p>

<h1 align="center">Latent Lab</h1>

<p align="center">
  Try the public hosted version at <a href="https://latentlab.media.mit.edu"><strong>latentlab.media.mit.edu</strong></a>
</p>

<p align="center"><sub>Also built on Latent Lab and shipped from this repository:</sub></p>

<p align="center">
  <a href="https://filescape.media.mit.edu"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/brand/filescape-dark.svg"><img src="docs/img/brand/filescape-light.svg" alt="filescape" width="72" height="72"></picture></a>
  &nbsp;&nbsp;&nbsp;
  <a href="https://mirror.media.mit.edu"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/brand/mirror-dark.svg"><img src="docs/img/brand/mirror-light.svg" alt="Algorithmic Mirror" width="72" height="72"></picture></a>
</p>

<p align="center">
  <a href="https://filescape.media.mit.edu"><strong>filescape</strong> · filescape.media.mit.edu</a>
  &nbsp;&nbsp;|&nbsp;&nbsp;
  <a href="https://mirror.media.mit.edu"><strong>Algorithmic Mirror</strong> · mirror.media.mit.edu</a>
</p>

Two further products are built on top of Latent Lab and ship from this same repository ([ADR-074](docs/adr/adr-074-branded-deployments.md)): **filescape**, a native macOS app that indexes and maps the folders on your own machine, and **Algorithmic Mirror**, which turns your YouTube, TikTok and Netflix watch history into an explorable map of your own taste. Each is the same engine behind a different front door, selected at build time with `LATENTLAB_APP`.

[![Build](https://github.com/mitmedialab/latent-lab/actions/workflows/build-surfaces.yml/badge.svg?branch=main)](https://github.com/mitmedialab/latent-lab/actions/workflows/build-surfaces.yml?query=branch%3Amain)
[![Tests](https://github.com/mitmedialab/latent-lab/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/mitmedialab/latent-lab/actions/workflows/tests.yml?query=branch%3Amain)

**Build** is green when every deployable surface builds and behaves on the default branch: the client for each brand and surface (Latent Lab / Algorithmic Mirror / filescape on the web, Latent Lab / filescape on Electron), the Docker images every stack deploys, and the macOS DMGs. **Tests** is the Python suite. See [`.github/workflows/build-surfaces.yml`](.github/workflows/build-surfaces.yml). An optional workflow (`release-filescape.yml`, off by default) can publish notarized filescape DMGs to a GCS bucket; see its header.

Latent Lab is a powerful platform for analyzing and visualizing high-dimensional datasets using AI-powered embeddings and clustering.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/architecture-dark.png">
  <img alt="Latent Lab system architecture — surfaces (each entry point labeled with its credential), core runtime, and state & models" src="docs/img/architecture-light.png">
</picture>

Reading the diagram: solid lines are REST/HTTP, dashed is the bidirectional WebSocket (`:8765` — progress events down, re-cluster/UMAP commands up), dotted is the internal control HTTP API (`:8766`), and hollow pipes are shared disk volumes. Numbered badges trace the hero flow from upload to explorable map. Cerulean-accented groups are the v2 engine plane (ADR-068..072) — since ADR-078 the default for new datasets on the doors at parity (CSV / Google Sheets / SDK, partner push, Generate, local live folders), with the legacy 12-step pipeline beside it (`LATENTLAB_DEFAULT_ENGINE=legacy` or a dataset's `settings.engine` select it).

**Interactive version:** open [`docs/architecture-diagram.html`](docs/architecture-diagram.html) in any browser — hovering a service isolates its connections (GitHub strips scripts from READMEs, so it can't run inline here). A print-ready vector PDF is at [`docs/architecture-figure.pdf`](docs/architecture-figure.pdf). Figures are re-rendered with `make render-arch`.

### Two embodiments, six run modes

Docker Compose and the Electron desktop app run the exact same application code — only the orchestration layer swaps. GCS and Cloud SQL are the shipped cloud-compose defaults, not requirements: object storage speaks S3 to any compatible bucket (AWS, R2, the bundled Versity Gateway, …) or GCS natively, and the database engine connects to any hosted PostgreSQL via host/port. The v2 job workers are OS processes spawned *inside* the processing server — never a compose service.

| Service | dev | dev-cloud | local-prod | prod (proxy) | cloud | Electron .dmg |
|---|---|---|---|---|---|---|
| **PostgreSQL** | **container** :5432 | managed PG | **container** | **container** | managed PG | **native** :5433 · bundled-first |
| **Object storage** | Versity Gateway :9000 | cloud bucket | Versity Gateway | Versity Gateway | cloud bucket | **native** Versity Gateway · bundled |
| **Ollama** | container :11434 | **container — still in** | container | container | — external URL only | native · if provider=ollama |
| **App server** | container :8000 | container | container | container | container | uvicorn · managed venv |
| **Processing server** | container :8765/:8766 | container | container | container | container | python · same venv |
| **v2 job workers** | **1** · spawned | **1** | **1** | **1** | **1** | — off unless env set |
| **Client** | **host** pnpm dev :3000 | **host** pnpm dev | container | container | container | Next standalone · native |
| **File parser** | opt · docker-parser / native | opt | opt | opt | local-parser / Cloud Run GPU | native run_native.sh :8085 |
| **Proxy** | — | — | — | **external host nginx** | external LB | — |

## Quick Start

### Prerequisites
- Docker and Docker Compose
- OpenAI API key

### 1. Choose Your Deployment

Latent Lab supports 4 deployment scenarios:

| Deployment | Use Case |
|------------|----------|
| **Development** | Local development with hot-reloading |
| **Local Production** | Test production builds locally |
| **Proxy Deployment** | Production behind NGINX/proxy |
| **Cloud Deployment** | Cloud with GCP services |

### 2. Generate Environment File

```bash
# Backend environment (choose one based on your deployment needs)
make env dev         # For backend development
make env local-prod  # For local production 
make env prod        # For production behind proxy
make env cloud       # For cloud deployment (GCP)

# Client environment (for frontend development)
make env client-dev  # For client development
```

### 3. Configure Environment

Edit the generated `.env` file:

```bash
# Example
AUTH_SECRET=your-super-secure-random-string
OPENAI_API_KEY=your-openai-api-key
```

**Generate a secure AUTH_SECRET:**
```bash
# Generate a secure random string for AUTH_SECRET
openssl rand -hex 32
```

> **Important:** Use the same `AUTH_SECRET` in both backend (`.env`) and client (`client/.env`) files for authentication to work properly (only in dev mode).

Make sure to review your `.env` file and set other required variables.

### 4. Start Application

```bash
# Backend services (choose matching deployment type)
make run dev         # Backend development
make run local-prod  # Local production
make run prod        # Proxy deployment
make run cloud       # Cloud deployment

# Client development server (separate terminal)
make run client-dev  # Frontend development server

# OCR Parser (optional, separate terminal - native macOS with MPS/MLX acceleration)
make run-parser      # Start OCR parser natively
make stop-parser     # Stop native OCR parser
```

> **Note:** The OCR parser runs natively on macOS (not in Docker) to leverage MPS/MLX acceleration. It provides file parsing with vision model support. See `ocr_parser_service/README.md` for setup details.

### 5. Access Application

**Development:**
- **Frontend**: http://localhost:3000 (client dev server)
- **Backend API**: http://localhost:8000 (Docker containers)
- **WebSocket**: ws://localhost:8765

**Production:**
- **Proxy/Cloud**: https://your-domain.com

## Database Management

Latent Lab includes a unified database management system for easy development workflows:

### Database Commands

```bash
# Reset database (most common for development)
make db reset                              # Drop, recreate, and run migrations

# Individual operations
make db init                              # Initialize database (create if not exists)
make db migrate                           # Apply migrations only
make db create-migration name=add_users   # Create new migration

# Complete development workflow
make env dev                              # Generate backend .env
make run dev                              # Start backend services
make db reset                             # Fresh database with all migrations

# In separate terminal for frontend
make env client-dev                       # Generate client .env
make run client-dev                       # Start client dev server
```

### Environment Management

```bash
# Start backend environment
make run dev                              # Backend development
make run prod                             # Backend production

# Start client development
make run client-dev                       # Client development server

# Stop environment  
make down dev                             # Stop specific backend environment
make down                                # Stop all backend environments

# OCR Parser (native macOS, separate terminal)
make run-parser                          # Start parser with MPS acceleration
make stop-parser                         # Stop native parser

# View logs
make logs dev                            # View backend development logs
make logs prod                           # View backend production logs

# Generate environment files
make env dev                             # Generate backend .env for development
make env prod                            # Generate backend .env for production
make env client-dev                      # Generate client .env for development
```

## Client Development

Latent Lab includes a modern Next.js frontend that can be developed independently from the backend services.

### Prerequisites
- Node.js 20+ (see `.nvmrc`)
- pnpm package manager

### Client Development Workflow

```bash
# 1. Setup backend services first
make env dev                              # Generate backend environment
make run dev                              # Start backend services (Docker)
make db reset                             # Fresh database

# 2. Setup client development (separate terminal)
make env client-dev                       # Generate client environment
cd client && pnpm install                # Install dependencies (first time)
make run client-dev                       # Start client dev server

# Access points:
# - Frontend: http://localhost:3000
# - Backend API: http://localhost:8000  
# - WebSocket: ws://localhost:8765
```

### Client Environment Variables

The client environment (`.env` in `client/` directory) includes:

```bash
# Authentication
AUTH_SECRET=your-super-secure-random-string
NEXTAUTH_URL="http://localhost:3000"

# API endpoints
NEXT_PUBLIC_API_URL="http://localhost:8000"
NEXT_PUBLIC_WEBSOCKET_URL='ws://localhost:8765'

# Upload limits
NEXT_PUBLIC_MAX_UPLOAD_ROWS=15000
NEXT_PUBLIC_MIN_UPLOAD_ROWS=75
```

**Generate a secure AUTH_SECRET:**
```bash
# Generate a secure random string for AUTH_SECRET
openssl rand -hex 32

# Or use this alternative method
node -e "console.log(require('crypto').randomBytes(32).toString('hex'))"
```

> **Note:** The `AUTH_SECRET` must be the same in both backend (`.env`) and client (`client/.env`) files for authentication to work properly.

## Deployment Scenarios

### Development (`make env dev` + `make run dev`)
- **Purpose**: Local development with hot-reloading
- **Infrastructure**: Local PostgreSQL + object-store (Versity Gateway) containers
- **Client**: Run separately
- **Features**: Live code reloading, development tools

### Local Production (`make env local-prod` + `make run local-prod`)
- **Purpose**: Test production builds locally
- **Infrastructure**: PostgreSQL + object-store (Versity Gateway) containers
- **Client**: Production build with direct localhost access
- **Access**: Direct URLs (localhost:3000, localhost:8000, etc.)

### Proxy Deployment (`make env prod` + `make run prod`)
- **Purpose**: Production deployment behind external proxy
- **Infrastructure**: PostgreSQL + object-store (Versity Gateway) containers
- **Client**: Production build with relative URLs
- **Setup**: Requires external NGINX/Apache configuration
- **Access**: Public domain through proxy

### Cloud Deployment: GCP (`make env cloud` + `make run cloud`)
- **Purpose**: Cloud deployment with managed services
- **Infrastructure**: GCP Cloud SQL + Cloud Storage
- **Client**: Production build with smart URL fallbacks
- **Requirements**: GCP service account with proper permissions
- **Access**: Public domain through load balancer

## Environment Variables

### Required (All Deployments)
```bash
AUTH_SECRET=your-super-secure-random-string    # JWT secret
OPENAI_API_KEY=your-openai-api-key            # OpenAI API access
```

### Database Configuration
```bash
# Local and proxy deployments (dev, local, proxy)
DB_LOCAL=true
DB_HOST=postgres
DB_USER=postgres
DB_PASSWORD=postgres
DB_NAME=latentlab

# Cloud deployment (GCP)
DB_LOCAL=false
DB_CONNECTION_NAME=your-gcp-project:region:instance
DB_USER=postgres
DB_PASSWORD=your-secure-password
DB_NAME=your-database
```

### Storage Configuration
```bash
# Local and proxy deployments (the bundled S3-compatible store, Versity Gateway;
# OBJECT_STORAGE_TYPE=minio names the client code path — the MinIO SDK)
OBJECT_STORAGE_TYPE=minio
STORAGE_NAME=latent-lab-dataset-bucket
STORAGE_HOST=object-store:9000
STORAGE_USER=minioadmin
STORAGE_PASSWORD=minioadmin

# Cloud deployment (GCP)
OBJECT_STORAGE_TYPE=gcp
STORAGE_NAME=your-gcp-bucket-name
GOOGLE_APPLICATION_CREDENTIALS_JSON={"type":"service_account",...}
```

### Model Configuration

Latent Lab supports both cloud-based AI services (OpenAI/Azure OpenAI) and local models (Ollama, etc.).

#### Option 1: OpenAI/Azure OpenAI (Recommended for Production)
```bash
# Standard OpenAI
AI_PROVIDER=openai
OPENAI_API_KEY=your-openai-api-key
CHAT_MODEL=gpt-4o-mini
EMBEDDING_MODEL=text-embedding-ada-002

# Image generation (optional) - for AI-generated images in datasets
OPENAI_IMAGE_MODEL=dall-e-3

# Azure OpenAI
AI_PROVIDER=azure-openai
AZURE_OPENAI_API_KEY=your-azure-openai-key
AZURE_OPENAI_BASE_URL=https://your-resource.openai.azure.com/
AZURE_OPENAI_API_VERSION=2024-12-01-preview

# Image generation (optional) - for AI-generated images in datasets
AZURE_OPENAI_IMAGE_MODEL=dall-e-3
```

#### Option 2: Local Models (Ollama)
For development, cost savings, or privacy requirements, you can run models locally using the integrated Ollama service:

```bash
# Enable local model execution
AI_PROVIDER=ollama
CHAT_MODEL=llama3
EMBEDDING_MODEL=nomic-embed-text

# Rate limiting for hardware optimization (optional)
OLLAMA_MAX_REQUESTS_PER_MINUTE=10    # Base rate for chat, embeddings get 3x this rate automatically


```

**No External Installation Required:**
- Ollama is automatically included in Latent Lab's Docker setup
- Models are automatically downloaded when the container starts
- No manual installation or configuration needed

**How It Works:**
1. **Configure your models** in `.env` (as shown above)
2. **Start Latent Lab** with local storage profile:
   ```bash
   make run dev                    # Automatically includes Ollama
   # or
   docker-compose --profile local-storage up --build
   ```
3. **Models are automatically pulled** on first startup based on your configuration
4. **Switch models anytime** by updating `.env` and restarting

**Supported Local Models:**
- **Chat Models**: `llama3`, `llama3.1`, `llama3.2`, `gemma2:2b`, `gemma2:9b`, `gemma2:27b`, `mistral`, `codellama`, `deepseek-coder`, `qwen2`
- **Embedding Models**: `nomic-embed-text`, `all-minilm`, `mxbai-embed-large`, `snowflake-arctic-embed`, `bge-large`

**Model Configuration Examples:**
```bash
# Lightweight setup (good for development)
CHAT_MODEL=llama3.2
EMBEDDING_MODEL=all-minilm
OLLAMA_MAX_REQUESTS_PER_MINUTE=10     # Chat: 10/min, Embeddings: 30/min automatically

# High-performance setup (requires more resources)
CHAT_MODEL=gemma2:27b
EMBEDDING_MODEL=bge-large
OLLAMA_MAX_REQUESTS_PER_MINUTE=8      # Chat: 8/min, Embeddings: 24/min automatically

# Cloud GPU setup (fast inference)
CHAT_MODEL=llama3
EMBEDDING_MODEL=nomic-embed-text
OLLAMA_MAX_REQUESTS_PER_MINUTE=120    # Chat: 120/min, Embeddings: 360/min automatically

# Code-focused setup
CHAT_MODEL=codellama
EMBEDDING_MODEL=nomic-embed-text
OLLAMA_MAX_REQUESTS_PER_MINUTE=10     # Chat: 10/min, Embeddings: 30/min automatically
```

**Performance Considerations:**
- **Small models (2B-7B)**: 4-8GB RAM required
- **Medium models (8B-13B)**: 8-16GB RAM required  
- **Large models (27B+)**: 16-32GB RAM required
- Models are cached in Docker volumes for fast restarts
- First startup takes longer due to model downloads
- GPU acceleration available with Docker GPU support

**Rate Limiting Configuration:**
- `OLLAMA_MAX_REQUESTS_PER_MINUTE=10` (default) - Safe for local hardware like M2 Max
- For cloud Ollama with GPUs, increase to `60`, `120`, or higher for better throughput
- **Automatic optimization**: Embeddings get 3x higher rate limit than chat (embeddings are much faster)
- Local CPU inference: ~10-15 chat requests/minute, ~30-45 embedding requests/minute on M2 Max
- Cloud GPU inference: Can handle 100+ requests/minute depending on hardware

**Monitoring Local Models:**
```bash
# Check if Ollama is running
curl http://localhost:11434/api/health

# List available models
curl http://localhost:11434/api/tags

# View Ollama logs
docker-compose logs -f ollama

# Monitor resource usage
docker stats latentlab_ollama
```

#### Vision/Image Embedding (Optional)
For processing image datasets with semantic embeddings, you can enable vision models:

```bash
# Enable image embedding with Ollama
VISION_PROVIDER=ollama
VISION_EMBEDDING_MODEL=nomic-embed-vision

# Alternative vision models
VISION_EMBEDDING_MODEL=nomic-ai/nomic-embed-text-v1.5   # Also supports images
```

**Vision Model Configuration:**
- **nomic-embed-vision**: Dedicated vision embedding model optimized for images
- **nomic-ai/nomic-embed-text-v1.5**: Multimodal model that handles both text and images
- Models are automatically downloaded when vision features are first used
- Vision embeddings work alongside standard text embeddings for mixed datasets

**How Vision Embeddings Work:**
1. **Configure vision model** in your `.env` file
2. **Upload image datasets** - images are automatically detected
3. **Vision embeddings** are generated for image files during processing
4. **Visualize results** with both text and image data points in the same embedding space

**Supported Image Formats:**
- PNG, JPEG, GIF, WebP
- Images are automatically resized and optimized for embedding generation
- Works with mixed datasets containing both text and image files

#### Topic Extraction & Clustering Mode

Latent Lab supports two topic extraction strategies:

**Bottom-Up (Default):** Per-item LLM calls extract 3 topics each. Topics are deduplicated, embedded, and placed via UMAP transform. This is the traditional approach — works well for smaller datasets.

**Top-Down:** Cluster embeddings first with HDBSCAN, then LLM-label each cluster. Produces O(k) LLM calls instead of O(n), significantly reducing cost and latency for large datasets. Topics are placed at actual cluster centroids in 2D space.

```bash
# Default (bottom-up with K-means) — no configuration needed
TOPIC_MODE=bottom_up
CLUSTERING_METHOD=kmeans

# Top-down with HDBSCAN clustering
TOPIC_MODE=top_down
CLUSTERING_METHOD=hdbscan
```

These can also be set per-dataset via `dataset.settings` JSON (overrides environment defaults). HDBSCAN can be used independently with the bottom-up topic pipeline by setting only `CLUSTERING_METHOD=hdbscan`.

**HDBSCAN Parameters** (optional, set in `dataset.settings`):

| Setting | Default | Description |
|---------|---------|-------------|
| `hdbscan_min_cluster_size_pct` | `5` | Min cluster size as % of dataset (min 5 absolute) |
| `hdbscan_min_samples` | `5` | HDBSCAN min_samples parameter |
| `cluster_selection_method` | `eom` | Cluster selection: `eom` (Excess of Mass) or `leaf` |
| `topdown_sample_size` | `10` | Items sampled per cluster for LLM labeling |

#### Parser Vision Embedding (Optional)

When using the parser service natively on macOS, you can enable direct image embedding via nomic-embed-vision. This generates 768-dim embeddings in the same vector space as nomic-embed-text, allowing images to cluster near semantically similar text without captioning.

```bash
# Enable parser-based vision embedding (requires parser running natively with MPS)
PARSER_VISION_EMBEDS=true
```

This is independent of the Ollama-based `VISION_PROVIDER` setting. When enabled, images without text content are routed to the parser's `/embed-image` endpoint instead of Ollama.

### Local File Watcher (Only available for local development or local production)
```bash
DATASETS_PATH=./datasets
```

### Google Sheets Integration (Optional)
```bash
# Optional: Enable Google Sheets as a data source
# If not configured, Google Sheets functionality will be disabled
GOOGLE_APPLICATION_CREDENTIALS_JSON={"type":"service_account","project_id":"your-project",...}
```

**To enable Google Sheets integration:**
1. Create a Google Cloud service account in [Google Cloud Console](https://console.cloud.google.com/)
2. Enable the **Google Sheets API** for your project
3. Download the service account JSON file
4. Convert the JSON file to a single-line string:
   ```bash
   # Minify JSON and copy to clipboard
   cat path/to/your/service-account.json | jq -c . | pbcopy
   ```
5. Paste the result into `GOOGLE_APPLICATION_CREDENTIALS_JSON` in your `.env` file
6. Ensure your Google Sheets are **publicly accessible** or shared with the service account email

> **Note:** Google Sheets functionality is completely optional. If credentials are not configured, users will receive a clear error message when attempting to import from Google Sheets.

### Google Drive Folders — Live URL Source (Optional)

A "Live URL" dataset can follow a **Google Drive folder**: Latent Lab
mirrors the folder (recursively) and re-syncs as files are added,
edited, or removed. Unlike Google Sheets (which uses a shared service
account), Drive folders use **per-user OAuth** — each user connects
their own Google account from the upload modal, granting read-only
access to their own folders. See [ADR-060](docs/adr/adr-060-google-drive-live-source.md).

```bash
# Optional: enable the "Google Drive folder" live URL source type.
# If unset, the source type is inert (the Connect button returns 503).
GOOGLE_OAUTH_CLIENT_ID=
GOOGLE_OAUTH_CLIENT_SECRET=
GOOGLE_OAUTH_REDIRECT_URI=https://your-deploy/api/v1/auth/gdrive/callback
```

**To enable Google Drive folders:**
1. In [Google Cloud Console](https://console.cloud.google.com/), open
   (or create) a project and **enable the Google Drive API**
   (APIs & Services → Library).
2. **APIs & Services → Credentials → Create Credentials → OAuth client
   ID → Application type: Web application.**
3. Under **Authorized redirect URIs**, add your callback URL exactly,
   e.g. `https://your-deploy/api/v1/auth/gdrive/callback`
   (local dev: `http://localhost:8000/api/v1/auth/gdrive/callback`).
   This is **not** a new service — it's the existing app server's
   `/v1/auth/gdrive/callback` endpoint behind your `/api` proxy.
4. Copy the generated **Client ID** and **Client secret** into
   `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET`, and set
   `GOOGLE_OAUTH_REDIRECT_URI` to the same URL. Restart the app and
   processing servers.
5. If the project's **OAuth consent screen** is in "Testing" mode, add
   each user's Google account under **Test users** (or publish the
   consent screen).

**Usage:** Upload → Live URL Dataset → pick **Google Drive folder** →
**Connect Google Drive** (consent popup) → paste the folder's share
URL. Optionally check **Export Google Docs / Sheets / Slides** to
ingest native Google files (Docs/Slides → text, Sheets → CSV, first
tab only); otherwise only regular files (PDF, images, `.txt`, …) are
ingested. The Drive refresh token is encrypted at rest, never returned
by the API, and never logged.

> **Note:** This is independent of `GOOGLE_APPLICATION_CREDENTIALS_JSON`
> (the Sheets service account). The two integrations can be enabled
> separately.

## Cloud Deployment Setup (GCP)

### Requirements
1. **Create GCP service account** with permissions:
   - Cloud SQL Client (required for database access)
   - Storage Object Admin (required for file storage)
   - Google Sheets API (optional, only if you plan to use Google Sheets datasets)

2. **Download service account JSON** and convert to single-line string:
   ```bash
   # Minify JSON and copy to clipboard
   cat path/to/your/service-account.json | jq -c . | pbcopy
   ```

3. **Create Cloud SQL instance** and note connection details

4. **Create Cloud Storage bucket** for dataset storage

5. **Configure environment**:
   ```bash
   make env cloud
   # Edit .env with your GCP details
   # Paste the minified JSON string into GOOGLE_APPLICATION_CREDENTIALS_JSON
   make run cloud
   ```

> **Important:** For GCP cloud deployment, `GOOGLE_APPLICATION_CREDENTIALS_JSON` is **required** (not optional) as it's needed for accessing Cloud SQL and Cloud Storage. The Google Sheets API permission is optional and only needed if you plan to import data from Google Sheets.

## Troubleshooting

### Common Issues

**Port conflicts or containers won't start:**
```bash
make down                # Stop all environments
docker system prune -f   # Clean up Docker resources
make run dev             # Try starting again
```

**Database issues:**
```bash
make db reset            # Reset database completely
```

**Environment switching:**
```bash
make down               # Stop current environment
make env prod           # Generate new .env
make run prod           # Start new environment
```

**Client development issues:**
```bash
cd client && pnpm install    # Install/update dependencies
make env client-dev          # Regenerate client .env
make run client-dev          # Restart client dev server
```

**Local model issues:**
```bash
# Check Ollama service status
curl http://localhost:11434/api/health

# Restart Ollama container
docker-compose restart ollama

# Force rebuild Ollama with new models
docker-compose down
docker-compose --profile local-storage up --build ollama

# Check available models
curl http://localhost:11434/api/tags

# View detailed Ollama logs
docker-compose logs -f ollama

# Reset Ollama models (if needed)
# (volume names are prefixed with the Compose project name — the checkout
# directory by default; `docker volume ls | grep ollama` shows yours)
docker volume rm latent-lab_ollama_models latent-lab_ollama_cache
docker-compose --profile local-storage up --build ollama

# Check if vision models are properly configured
curl http://localhost:11434/api/tags | grep -i vision
```

### Removing Datasets

To remove datasets from the database, use the `remove_dataset.py` script:

```bash
# Replace -f flag with your deployment compose file, or omit for development
docker-compose -f <compose-file> exec processing-server python remove_dataset.py <dataset_id1> <dataset_id2> ...

# Examples:
docker-compose exec processing-server python remove_dataset.py 123 456          # Development
docker-compose -f docker-compose.prod-local.yaml exec processing-server python remove_dataset.py 123 456   # Local production
docker-compose -f docker-compose.prod-proxy.yaml exec processing-server python remove_dataset.py 123 456   # Proxy deployment  
docker-compose -f docker-compose.cloud.yaml exec processing-server python remove_dataset.py 123 456          # Cloud deployment
```

**Notes:**
- Dataset IDs must be valid integers
- This operation is irreversible - make sure you have backups if needed

## Available Commands Reference

### Environment Commands
- `make env <type>` - Generate .env file (dev|local-prod|prod|cloud|client-dev)
- `make run <env>` - Start environment (dev|local-prod|prod|cloud|client-dev)
- `make down [env]` - Stop backend environment (or all if no env specified)
- `make logs <env>` - View backend logs for environment

### Database Commands
- `make db create-migration name=<name>` - Create migration
- `make db migrate` - Apply migrations
- `make db init` - Initialize database
- `make db reset` - Reset database and run migrations

### Client Development Commands
- `make env client-dev` - Generate client environment file
- `make run client-dev` - Start client development server (pnpm dev)

### Testing Commands
- `make test` - Python tests that need no database (`pytest -m "not live"`)
- `make test database` - Database-backed suites, one process per file (needs a pgvector Postgres)
- `make test mirror` - Algorithmic Mirror upload suites
- `make test client` - Client type-check, ESLint and vitest
- `make test all` - All of the above

See [CONTRIBUTING.md](CONTRIBUTING.md) for the dependencies each one needs.

## Additional Documentation

- [Architecture Diagram](docs/architecture-diagram.html) - Interactive system overview (rendered figures at the [top of this README](#architecture); print PDF at [`docs/architecture-figure.pdf`](docs/architecture-figure.pdf))
- [Data sources & third-party terms](docs/third-party-terms.md) - What the Algorithmic Mirror enrichment and the Generate collectors call, and what those providers' terms ask of an operator
- [Third-party notices (desktop app)](electron-app/THIRD-PARTY-NOTICES.md) and [`NOTICE`](NOTICE) - Bundled and vendored software, with licenses and source locations

## Contributing

Contributions are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers setup, the
checks to run before opening a pull request, and the workflows that are easy to
miss: the per-brand client builds, the database-backed test suites and the
Algorithmic Mirror suites. Please report security problems privately, as
described in [SECURITY.md](SECURITY.md).

## Credits

Latent Lab is the work of many people. See [CONTRIBUTORS.md](CONTRIBUTORS.md).

## License

Latent Lab is released under the [MIT License](LICENSE). That license covers
Latent Lab's own code; the third-party software it depends on, vendors or
bundles stays under its own licenses, listed in
[Third-Party Components](#third-party-components) below and in [`NOTICE`](NOTICE).

## Third-Party Components

Everything below was cross-referenced against the source tree rather than read off
the manifests: each package was checked for real imports or invocation (including
indirect use via CLI entry points, runtime drivers, framework-required extras,
plugin registration and type-only consumption), and ambiguous cases were resolved
against the `uv.lock` / `pnpm-lock.yaml` reverse-dependency graphs. Licenses and
repository links come from PyPI/npm registry metadata and upstream `LICENSE` files,
normalized to SPDX identifiers.

Components are split into three tiers:

- **Used** — imported or invoked by Latent Lab code (the first three tables).
- **Declared but unused** — pinned in a manifest, reachable by no deployment or
  surface (the fourth table). Safe removal candidates.
- **Transitive pins** — 132 further packages pinned only to freeze a direct
  dependency's own tree (`aiosignal` under `aiohttp`, `annotated-types` under
  `pydantic`, and so on). They are not independent component choices and are not
  listed individually; see the lockfiles for the full closure.

The vendored docling tree also carries optional-import branches for backends that
are never installed here (`easyocr`, `tesserocr`, `vllm`, `whisper`, `gliner`,
`modelscope`, `qwen_vl_utils`, `mlx_whisper`, `docling_surya`); they are inert and
excluded below.

### Infrastructure and runtime

Services, binaries and vendored source that ship or run as part of a deployment.

| Component | Used for | License |
|---|---|---|
| [PostgreSQL](https://github.com/postgres/postgres) | Primary datastore for datasets, objects, topics, reducers and auth | PostgreSQL |
| [pgvector](https://github.com/pgvector/pgvector) | `vector` column type and ANN indexes for the v2 embedding plane | PostgreSQL |
| [Versity Gateway](https://github.com/versity/versitygw) | S3-compatible object store for uploads, thumbnails and embeddings (local, prod and Electron); objects are plain files on disk | Apache-2.0 |
| [Ollama](https://github.com/ollama/ollama) | Local chat, embedding and vision model server on port 11434 | MIT |
| [Docker / Moby](https://github.com/moby/moby) | Container runtime for all six Compose deployment modes | Apache-2.0 |
| [Python](https://github.com/python/cpython) | Runtime for the app server, processing server and OCR parser | PSF-2.0 |
| [Node.js](https://github.com/nodejs/node) | Runtime for the Next.js client and its standalone server | MIT |
| [Electron](https://github.com/electron/electron) | Desktop shell orchestrating the native macOS service stack | MIT |
| [uv](https://github.com/astral-sh/uv) | Python dependency installer at image build; provisions managed Python in Electron | MIT OR Apache-2.0 |
| [pnpm](https://github.com/pnpm/pnpm) | Package manager for the web client | MIT |
| [docling](https://github.com/docling-project/docling) | PDF/DOCX/PPTX layout parsing, table structure and chunking — **vendored** as a modified copy at `ocr_parser_service/custom_docling/` (upstream between v2.63.0 and v2.64.0, 163 files; see [`NOTICE`](NOTICE)) | MIT |
| [Chromium](https://github.com/chromium/chromium) | Downloaded into the processing-server and generate-worker images by `playwright install chromium`; no code path launches it since the TikTok lookup moved to TikTok's oEmbed endpoint (removal candidate) | BSD-3-Clause |
| [FFmpeg](https://github.com/FFmpeg/FFmpeg) | Playwright's own minimal build, downloaded beside Chromium by the same `playwright install chromium` step; nothing invokes it | **LGPL-2.1-or-later** |
| [libvips](https://github.com/libvips/libvips) | Image processing library that the client's `sharp` dependency ships prebuilt (`@img/sharp-libvips-*`) for `next/image` thumbnail optimisation, in the client image and the desktop app's bundled client | **LGPL-3.0-or-later** (the prebuilt bundle) |
| [Poppler](https://gitlab.freedesktop.org/poppler/poppler) | PDF rasterization for dataset thumbnails; invoked out-of-process by `pdf2image` | **GPL-2.0-or-later** |
| [Git](https://github.com/git/git) | `clone` / `blame` / `rev-parse` driving live-URL git datasets and author-level chunking | **GPL-2.0** |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) | OCR engine the vendored docling's automatic selection (`custom_docling/docling/models/auto_ocr_model.py`) uses for scanned pages on Linux; a core dependency of the vendored docling (`ocrmac` takes its place on macOS) | Apache-2.0 |
| [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) | Installed in the parser image (`tesseract-ocr`, `tesseract-ocr-eng`) but not selected by docling's automatic OCR path, which picks RapidOCR there | Apache-2.0 |
| [NGINX](https://github.com/nginx/nginx) | Reverse proxy for the proxy deployment (`nginx/example.host.conf`) | BSD-2-Clause |
| [Geist / Geist Mono](https://github.com/vercel/geist-font) | Client UI typefaces on every brand, loaded from the Google Fonts CDN (the default stylesheet link in `client/src/app/layout.tsx`; Algorithmic Mirror's own link in `client/src/lib/brand/registry.ts`) | OFL-1.1 |
| [Cormorant Garamond](https://github.com/CatharsisFonts/Cormorant) | Headings and body copy of the platform's public landing (`--ll-serif` in `brand/platform/tokens.css`), loaded from the Google Fonts CDN | OFL-1.1 |
| [Instrument Serif](https://github.com/Instrument/instrument-serif) | Requested by the default Google Fonts stylesheet link in `client/src/app/layout.tsx`, but no stylesheet references it any more (removal candidate) | OFL-1.1 |
| Gridular (Mark Bloom, [CoType Foundry](https://www.cotypefoundry.com/)) | Headline and numeral typeface of the Algorithmic Mirror brand, bundled unmodified at `client/public/brand/mirror/fonts/Gridular-Regular.woff2`; the ND term is why the file is never modified or subset and the credit stays at the foot of the Mirror landing | **CC-BY-ND-4.0** |

### Backend packages (Python)

| Component | Used for | License |
|---|---|---|
| [accelerate](https://github.com/huggingface/accelerate) | Lets docling load HF picture-description VLM weights via device_map | Apache-2.0 |
| [aiofiles](https://github.com/Tinche/aiofiles) | Async reads of local image files during multimodal embedding | Apache-2.0 |
| [aiohttp](https://github.com/aio-libs/aiohttp) | Async HTTP client for every AI provider's chat/embedding REST calls | Apache-2.0 AND MIT |
| [alembic](https://github.com/sqlalchemy/alembic) | Runs the 27 SQL migrations that build the Latent Lab schema | MIT |
| [anthropic](https://github.com/anthropics/anthropic-sdk-python) | Official SDK for the Claude tool-use loop in agentic dataset Q&A | MIT |
| [bcrypt](https://github.com/pyca/bcrypt) | Hashes and verifies Latent Lab account passwords | Apache-2.0 |
| [beautifulsoup4](https://code.launchpad.net/beautifulsoup) | Parses uploaded HTML into text for ingestion and docling's HTML/XML backends | MIT |
| [bs4](https://pypi.org/project/bs4/) | BeautifulSoup HTML scraping of YouTube Takeout watch-history uploads | MIT |
| [chardet](https://github.com/chardet/chardet) | Detects encoding of non-UTF-8 CSV/text blobs pulled from storage | 0BSD |
| [cloud-sql-python-connector](https://github.com/GoogleCloudPlatform/cloud-sql-python-connector) | IAM-authenticated Cloud SQL socket for pg8000 in GCP deployments | Apache-2.0 |
| [cryptography](https://github.com/pyca/cryptography) | Fernet encryption-at-rest for dataset secrets; RSA keys for tenant SSO | Apache-2.0 OR BSD-3-Clause |
| [docling-core](https://github.com/docling-project/docling-core) | Docling document datamodel and HybridChunker tokenizer for parsed files | MIT |
| [docling-ibm-models](https://github.com/docling-project/docling-ibm-models) | Layout predictor and TableFormer models behind PDF table/structure extraction | MIT |
| [docling-parse](https://github.com/docling-project/docling-parse) | Default V4 backend extracting PDF text and cell geometry | MIT |
| [einops](https://github.com/arogozhnikov/einops) | Tensor reshaping the nomic-embed-vision remote model code imports at load | MIT |
| [email-validator](https://github.com/JoshData/python-email-validator) | Validates EmailStr fields in signup, login and password-reset schemas | Unlicense |
| [fastapi](https://github.com/fastapi/fastapi) | REST framework for the app server, processing-server HTTP API and OCR parser | MIT |
| [filetype](https://github.com/h2non/filetype.py) | Magic-byte MIME sniffing in the vendored docling document loader | MIT |
| [google-api-core](https://github.com/googleapis/google-cloud-python) | Retry policy wrapping GCS blob uploads in the shared storage client | Apache-2.0 |
| [google-auth](https://github.com/googleapis/google-cloud-python) | Service-account and Drive OAuth credentials for GCS, Cloud SQL and Drive sync | Apache-2.0 |
| [google-cloud-storage](https://github.com/googleapis/google-cloud-python) | GCS bucket uploads/downloads for the cloud storage backend | Apache-2.0 |
| [google-genai](https://github.com/googleapis/python-genai) | Gemini chat/embedding provider in the AI client abstraction | Apache-2.0 |
| [gspread](https://github.com/burnash/gspread) | Reads Google Sheets for sheet-sourced dataset uploads | MIT |
| [hdbscan](https://github.com/scikit-learn-contrib/hdbscan) | Density clustering for top-down topic mode and sub-clustering | BSD-3-Clause |
| [httpx](https://github.com/encode/httpx) | HTTP client for OCR parser calls, Azure OpenAI, and the MCP SDK | BSD-3-Clause |
| [huggingface-hub](https://github.com/huggingface/huggingface_hub) | Downloads HF model weights and tokenizers for parsers and embedders | Apache-2.0 |
| [lap](https://github.com/gatagat/lap) | Jonker-Volgenant assignment behind the /lapjv grid-snap layout endpoint | BSD-2-Clause |
| [lxml](https://github.com/lxml/lxml) | XML parsing in vendored docling's DOCX/JATS/METS document backends | BSD-3-Clause |
| [mcp](https://github.com/modelcontextprotocol/python-sdk) | Anthropic MCP SDK serving latentlab's stdio agent tool server | MIT |
| [minio](https://github.com/minio/minio-py) | S3 client for the self-hosted object store holding uploads, thumbnails, embeddings | Apache-2.0 |
| [mlx](https://github.com/ml-explore/mlx) | Apple-silicon GPU array backend for the native macOS parser's VLM captioning | MIT |
| [mlx-vlm](https://github.com/Blaizzy/mlx-vlm) | Local Apple-Silicon vision-language captioning of images and PDF pages | MIT |
| [numbers-parser](https://github.com/masaccio/numbers-parser) | Reads uploaded Apple Numbers (.numbers) exports, e.g. Netflix viewing history | MIT |
| [numpy](https://github.com/numpy/numpy) | Core array math for embeddings, projections, clustering and topic geometry | BSD-3-Clause |
| [ocrmac](https://github.com/straussmaximilian/ocrmac) | macOS Vision OCR backend the vendored docling parser selects on Apple hardware | MIT |
| [openai](https://github.com/openai/openai-python) | Official SDK behind the OpenAI and Azure OpenAI chat, embedding, and image providers | Apache-2.0 |
| [openpyxl](https://foss.heptapod.net/openpyxl/openpyxl) | Reads .xlsx uploads into text for the OCR parser | MIT |
| [pandas](https://github.com/pandas-dev/pandas) | DataFrames for CSV/Sheets ingest, date parsing and UMAP reducer IO | BSD-3-Clause |
| [pdf2image](https://github.com/Belval/pdf2image) | Rasterizes a PDF page to an image for dataset thumbnails | MIT |
| [pg8000](https://codeberg.org/tlocke/pg8000) | Pure-Python Postgres DBAPI driver behind every SQLAlchemy engine | BSD-3-Clause |
| [pillow](https://github.com/python-pillow/Pillow) | Image decode/resize for thumbnails, sprite atlases and OCR handlers | MIT-CMU |
| [pillow-heif](https://github.com/bigcat88/pillow_heif) | Registers the HEIC/HEIF opener so iPhone photos parse | BSD-3-Clause |
| [playwright](https://github.com/Microsoft/playwright-python) | Imported by the app server (`playwright.async_api`) but never invoked, and the `install chromium` step that puts Chromium and ffmpeg into the processing-server and generate-worker images; the TikTok pipeline uses oEmbed now, so this is a removal candidate | Apache-2.0 |
| [pydantic](https://github.com/pydantic/pydantic) | Request/response and settings models for FastAPI routes, auth schemas, and MCP tool args | MIT |
| [pydantic-settings](https://github.com/pydantic/pydantic-settings) | Env-var-backed settings/accelerator config objects for the vendored Docling parser | MIT |
| [pyjwt](https://github.com/jpadilla/pyjwt) | Mints/verifies NextAuth-compatible JWTs, WS tokens, and tenant RS256 SSO assertions | MIT |
| [pymupdf](https://github.com/pymupdf/pymupdf) | OCR parser service only: text-extraction fallback for PDFs whose fonts PDFium cannot decode, and the scanned-PDF preflight before OCR | **AGPL-3.0-only** OR Artifex Commercial |
| [pynndescent](https://github.com/lmcinnes/pynndescent) | Approximate nearest-neighbour graphs behind umap-learn's reduction (declared in both servers) | BSD-2-Clause |
| [pypandoc](https://github.com/JessicaTegner/pypandoc) | Converts RTF documents to plain text for thumbnail/preview snippets | MIT |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) | PDFium page rendering/text extraction backend for the vendored Docling PDF parser, and the processing server's own PDF text fallback | Apache-2.0 OR BSD-3-Clause |
| [pytest](https://github.com/pytest-dev/pytest) | Runs the `tests/` suite in CI and locally; installed ad hoc, not declared in any manifest | MIT |
| [python-dateutil](https://github.com/dateutil/dateutil) | Fuzzy parsing of CSV/frontmatter date columns for the timeline axis | Apache-2.0 |
| [python-docx](https://github.com/python-openxml/python-docx) | Reads uploaded .docx/.doc files through docling's MS Word backend | MIT |
| [python-dotenv](https://github.com/theskumar/python-dotenv) | Loads .env config into both servers and every maintenance CLI script | BSD-3-Clause |
| [python-multipart](https://github.com/Kludex/python-multipart) | Starlette's form parser behind the CSV/folder upload and parser file endpoints | Apache-2.0 |
| [python-pptx](https://github.com/scanny/python-pptx) | Reads uploaded .pptx/.ppt decks through docling's PowerPoint backend | MIT |
| [pyyaml](https://github.com/yaml/pyyaml) | Parses the docker-compose files in the entrypoint-drift test; also feeds transformers/HF-hub configs | MIT |
| [requests](https://github.com/psf/requests) | Synchronous HTTP to Ollama/Anthropic/Cohere/HF, Google Drive, SendGrid and thumbnail fetches | Apache-2.0 |
| [safetensors](https://github.com/huggingface/safetensors) | Deserializes the .safetensors weight files for the CLIP / SigLIP2 vision-embedding models that transformers (and timm) load for image embeddings and thumbnails | Apache-2.0 |
| [scikit-learn](https://github.com/scikit-learn/scikit-learn) | Cosine-similarity search, K-means clustering, silhouette scoring, TF-IDF topic terms | BSD-3-Clause |
| [scipy](https://github.com/scipy/scipy) | Convergence Lens density grid and KD-tree peak-region extraction | BSD-3-Clause |
| [scramp](https://codeberg.org/tlocke/scramp) | Performs the SCRAM-SHA-256 client handshake pg8000 runs on every PostgreSQL connection the app-server and processing-server open | MIT No Attribution License (MIT-0) |
| [sendgrid](https://github.com/sendgrid/sendgrid-python) | Legacy dynamic-template success/error emails after dataset processing finishes | MIT |
| [setuptools](https://github.com/pypa/setuptools) | Build backend for the python SDK and shared/ editable-install shim | MIT |
| [simplejson](https://github.com/simplejson/simplejson) | Becomes the JSON codec every `requests` call in the processing server encodes/decodes through — AI provider responses, Google Drive sync, algorithmic-mirror pipelines | MIT OR AFL-2.1 |
| [six](https://github.com/benjaminp/six) | Py2/3 compatibility shims that python-dateutil executes on every date parse in the pipeline's date-parser step (and that azure-core, isodate, langdetect and unstructured-client import too) | MIT |
| [sniffio](https://github.com/python-trio/sniffio) | Lets the OpenAI/Anthropic clients and anyio detect which async library is running, on every async chat/embedding call the servers make | Apache-2.0 |
| [sqlalchemy](https://github.com/sqlalchemy/sqlalchemy) | Core/ORM for every Postgres table, legacy schema and v2 pgvector plane | MIT |
| [starkbank-ecdsa](https://github.com/starkbank/ecdsa-python) | Imported into the processing server as part of `import sendgrid` (the SendGrid event-webhook signature verifier) on the pipeline's success/error notification email path | MIT |
| [starlette](https://github.com/Kludex/starlette) | ASGI foundation under FastAPI; RedirectResponse for external object links | BSD-3-Clause |
| [striprtf](https://github.com/joshy/striprtf) | Extracts plain text from uploaded RTF files during ingest | BSD-3-Clause |
| [tabulate](https://github.com/astanin/python-tabulate) | Renders every table as a GitHub-flavoured markdown grid when the OCR parser exports a parsed PDF/DOCX via docling's `save_as_markdown` | MIT |
| [tiktoken](https://github.com/openai/tiktoken) | Counts OpenAI tokens for rate-limit budgeting and embedding chunk sizing | MIT |
| [torch](https://github.com/pytorch/pytorch) | Tensor runtime for CLIP/SigLIP2 and nomic-embed-vision image embedding | BSD-3-Clause |
| [tqdm](https://github.com/tqdm/tqdm) | Progress bars for pipeline loops: embedding, topics, dates, dataset removal | MPL-2.0 AND MIT |
| [transformers](https://github.com/huggingface/transformers) | Loads HF CLIP/SigLIP2/nomic-vision models and AutoTokenizer for Ollama chunking | Apache 2.0 License |
| [umap-learn](https://github.com/lmcinnes/umap) | UMAP reduction producing the 2D/3D embedding map coordinates | BSD-3-Clause |
| [urllib3](https://github.com/urllib3/urllib3) | Pooled retrying HTTP transport injected into the S3 storage client | MIT |
| [uvicorn](https://github.com/Kludex/uvicorn) | ASGI server running app-server, processing-server HTTP API, and OCR parser | BSD-3-Clause |
| [watchdog](https://github.com/gorakhargosh/watchdog) | Filesystem observer powering live_folder dataset auto-sync watchers | Apache-2.0 |
| [websockets](https://github.com/python-websockets/websockets) | Processing server's port-8765 progress socket; app server connects as client | BSD-3-Clause |

### Web client packages (npm)

| Component | Used for | License |
|---|---|---|
| [@deck.gl/core](https://github.com/visgl/deck.gl) | OrthographicView, LinearInterpolator and view-state types for the 2D/3D embedding map | MIT |
| [@deck.gl/extensions](https://github.com/visgl/deck.gl) | GPU DataFilterExtension for timeline filtering, CollisionFilterExtension to declutter topic labels | MIT |
| [@deck.gl/layers](https://github.com/visgl/deck.gl) | Scatterplot/Text/Icon/Polygon/Path layers drawing points, labels and cluster hulls | MIT |
| [@deck.gl/react](https://github.com/visgl/deck.gl) | DeckGL React component and DeckGLRef used by lasso/bounding-box selection tools | MIT |
| [@emotion/react](https://github.com/emotion-js/emotion) | Styling engine MUI components render through; never imported by our code | MIT |
| [@emotion/styled](https://github.com/emotion-js/emotion) | styled() backend MUI's styled-engine uses for Tooltip/Table components | MIT |
| [@mui/icons-material](https://github.com/mui/material-ui) | Material icon components on the platform's public landing (`brand/platform/Landing.tsx`, `AgentMcpPanel.tsx`) | MIT |
| [@mui/material](https://github.com/mui/material-ui) | Tooltips across the toolbar/settings and the Table+Checkbox of the ListView | MIT |
| [@radix-ui/react-slider](https://github.com/radix-ui/primitives) | Primitive behind the app's shared slider control (timeline/threshold inputs) | MIT |
| [@radix-ui/react-tabs](https://github.com/radix-ui/primitives) | Primitive behind the shared tabs component used in side panels | MIT |
| [@radix-ui/react-toast](https://github.com/radix-ui/primitives) | Toast primitives powering the app-wide ToastContext notification system | MIT |
| [@tanstack/react-query](https://github.com/TanStack/query) | Server-state caching for dataset, topic, LapJV and convergence API queries | MIT |
| [@tanstack/react-query-devtools](https://github.com/TanStack/query) | React Query inspector panel mounted in the root app layout | MIT |
| [@tanstack/react-table](https://github.com/TanStack/table) | Headless table model for the CSV and file-upload preview/edit grids | MIT |
| [@tanstack/react-virtual](https://github.com/TanStack/virtual) | Row virtualization keeping large CSV/file preview tables scrollable | MIT |
| [@testing-library/jest-dom](https://github.com/testing-library/jest-dom) | DOM matchers (toBeInTheDocument etc.) loaded into the Vitest setup file | MIT |
| [@testing-library/react](https://github.com/testing-library/react-testing-library) | Renders React components in the Vitest suite for TopNav/toast/hook tests | MIT |
| [@types/d3](https://github.com/DefinitelyTyped/DefinitelyTyped) | TypeScript definitions tsc needs for the untyped d3 bundle imports | MIT |
| [@types/d3-shape](https://github.com/DefinitelyTyped/DefinitelyTyped) | Types the d3-shape line/curve generator used for the map's smoothed path overlays | MIT |
| [@types/geojson](https://github.com/DefinitelyTyped/DefinitelyTyped) | Types the GeoJSON contour + topic-bucket features fed to deck.gl's GeoJsonLayer | MIT |
| [@types/node](https://github.com/DefinitelyTyped/DefinitelyTyped) | Node globals typing (NodeJS.Timeout timers, process.env) for the Next.js client build | MIT |
| [@types/react](https://github.com/DefinitelyTyped/DefinitelyTyped) | JSX/hook typings for every .tsx component in the Latent Lab UI | MIT |
| [@types/react-dom](https://github.com/DefinitelyTyped/DefinitelyTyped) | Type declarations for the react-dom renderer backing the Next.js client | MIT |
| [@typescript-eslint/eslint-plugin](https://github.com/typescript-eslint/typescript-eslint) | Registers the @typescript-eslint rule set for `pnpm lint` on the client TS sources | MIT |
| [@typescript-eslint/parser](https://github.com/typescript-eslint/typescript-eslint) | Type-aware ESLint parser for the client's TS/TSX lint pass | MIT |
| [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react) | Enables JSX/Fast-Refresh transform for the Vitest component test suite | MIT |
| [autoprefixer](https://github.com/postcss/autoprefixer) | Adds vendor prefixes to the Tailwind/PostCSS output for the client stylesheet | MIT |
| [class-variance-authority](https://github.com/joe-bell/cva) | Declares the shared Button's variant/size Tailwind class matrix | Apache-2.0 |
| [classnames](https://github.com/JedWatson/classnames) | Conditional Tailwind class composition across upload, preview-table and UI primitives | MIT |
| [d3](https://github.com/d3/d3) | Density-contour generation and convex hulls for the embedding map's cluster shapes | ISC |
| [d3-color](https://github.com/d3/d3-color) | RGB/HSL conversion for deriving per-point and lightness-shifted cluster colors | ISC |
| [d3-scale-chromatic](https://github.com/d3/d3-scale-chromatic) | Rainbow interpolator that assigns topic/cluster colors on the embedding map | ISC |
| [d3-shape](https://github.com/d3/d3-shape) | Basis-spline line generator for the smoothed path overlay drawn on the map | ISC |
| [date-fns](https://github.com/date-fns/date-fns) | Date-stamps auto-generated dataset slug names | MIT |
| [electron](https://github.com/electron/electron) | Desktop shell that orchestrates the native macOS service stack | MIT |
| [electron-builder](https://github.com/electron-userland/electron-builder) | Packages, signs and notarizes the Latent Lab.app .dmg | MIT |
| [eslint](https://github.com/eslint/eslint) | Lints the Next.js client sources via pnpm lint | MIT |
| [eslint-config-next](https://github.com/vercel/next.js) | Supplies the jsx-a11y/import plugins and TS import resolver the lint config names | MIT |
| [eslint-plugin-react](https://github.com/jsx-eslint/eslint-plugin-react) | React lint rules for the client's JSX components | MIT |
| [eslint-plugin-react-hooks](https://github.com/facebook/react) | Enforces Rules of Hooks across the client's many custom hooks | MIT |
| [jose](https://github.com/panva/jose) | Signs/verifies the HS256 session JWT the FastAPI backend also validates | MIT |
| [jsdom](https://github.com/jsdom/jsdom) | DOM environment for the client's Vitest component and store tests | MIT |
| [luxon](https://github.com/moment/luxon) | Parses/typed-detects date columns for CSV preview and range filters | MIT |
| [next](https://github.com/vercel/next.js) | App Router framework serving the whole Latent Lab web client | MIT |
| [next-auth](https://github.com/nextauthjs/next-auth) | Session auth, login/signOut and route middleware against the FastAPI adapter | ISC |
| [papaparse](https://github.com/mholt/PapaParse) | Browser-side CSV parse/unparse for upload preview and column typing | MIT |
| [patch-package](https://github.com/ds300/patch-package) | Applies the @deck.gl/core patch that unblocks the client TypeScript build | MIT |
| [postcss](https://github.com/postcss/postcss) | CSS transform engine running the client's Tailwind/nesting plugin chain | MIT |
| [postcss-import](https://github.com/postcss/postcss-import) | Inlines the @import "tailwindcss/*" statements in the client stylesheets | MIT |
| [postcss-nesting](https://github.com/csstools/postcss-plugins) | Nested-CSS syntax support in the client's PostCSS build chain | MIT-0 |
| [prettier](https://github.com/prettier/prettier) | Formats the client TS/TSX sources and backs the ESLint prettier rule | MIT |
| [rbush-3d](https://github.com/Eronana/rbush-3d) | 3D R-tree index behind the DepthTree label-collision helper | MIT |
| [react](https://github.com/react/react) | UI component library the entire embedding-map frontend is built on | MIT |
| [react-datepicker](https://github.com/Hacker0x01/react-datepicker) | Date pickers for the timeline range slider's start/end endpoints | MIT |
| [react-dom](https://github.com/react/react) | DOM renderer that actually mounts the React client in the browser | MIT |
| [react-dropzone](https://github.com/react-dropzone/react-dropzone) | Drag-and-drop file targets for CSV and folder dataset uploads | MIT |
| [react-icons](https://github.com/react-icons/react-icons) | Icon glyphs across the toolbar, legend, search, filters and nav UI | MIT |
| [react-markdown](https://github.com/remarkjs/react-markdown) | Renders the Generate planning agent's markdown replies and plan descriptions (raw HTML dropped) | MIT |
| [react-use](https://github.com/streamich/react-use) | useDebounce hook that throttles viewport/interaction updates in the map | Unlicense |
| [remark-breaks](https://github.com/remarkjs/remark-breaks) | react-markdown plugin keeping single newlines as line breaks in chat replies | MIT |
| [remark-gfm](https://github.com/remarkjs/remark-gfm) | react-markdown plugin for GitHub-flavoured tables, task lists and autolinks in agent replies | MIT |
| [sharp](https://github.com/lovell/sharp) | Native image resizing behind next/image optimization of dataset thumbnails | Apache-2.0 |
| [tailwindcss](https://github.com/tailwindlabs/tailwindcss) | Utility CSS layer plus the app's custom color/font design tokens | MIT |
| [typescript](https://github.com/microsoft/TypeScript) | Type-checks and compiles the client's TS/TSX sources | Apache-2.0 |
| [vitest](https://github.com/vitest-dev/vitest) | Unit-test runner for client hooks, stores and visualization utils | MIT |
| [zustand](https://github.com/pmndrs/zustand) | Global client state stores for dataset, selection, filters and search/QA | MIT |
### Declared but unused

Present in a manifest, reached by no deployment or surface. Nothing imports them,
no CLI or Dockerfile invokes them, and no live dependency requires them.

| Component | What it would do | License | Declared in |
|---|---|---|---|
| [@radix-ui/react-dialog](https://github.com/radix-ui/primitives) | Would provide the accessible modal primitive; app uses a hand-rolled modal instead | MIT | client |
| [@tanstack/eslint-plugin-query](https://github.com/TanStack/query) | Would lint React Query hook usage; not registered in the ESLint config | MIT | client (dev) |
| [@types/classnames](https://github.com/DefinitelyTyped/DefinitelyTyped) | Would type classnames, which already ships its own declarations | MIT | client |
| [@types/date-fns](https://github.com/DefinitelyTyped/DefinitelyTyped) | Would type date-fns, which has shipped its own declarations since v2 | MIT | client |
| [eslint-config-prettier](https://github.com/prettier/eslint-config-prettier) | Would disable ESLint rules that conflict with Prettier formatting | MIT | client (dev) |
| [eslint-plugin-next](https://www.npmjs.com/package/eslint-plugin-next) | Would add Next.js-specific lint rules (real rules ship as @next/eslint-plugin-next) | MIT | client (dev) |
| [eslint-plugin-prettier](https://github.com/prettier/eslint-plugin-prettier) | Would surface Prettier formatting deviations as ESLint errors | MIT | client (dev) |
| [flubber](https://github.com/veltman/flubber) | Would interpolate between SVG shapes for morphing animations; nothing in the client imports it | MIT | client |
| [postinstall-postinstall](https://github.com/ds300/postinstall-postinstall) | Would keep patch-package's postinstall hook firing under Yarn installs | MIT | client |
| [range-slider-input](https://github.com/n3r4zzurr0/range-slider-input) | Would supply the dual-handle range slider for the timeline / metadata range filters | MIT | client |
| [react-loading-icons](https://github.com/dkress59/react-loading-icons) | Would render animated SVG spinners for processing/loading states | MIT | client |
| [rsuite](https://github.com/rsuite/rsuite) | Would provide a prebuilt React component/table suite for panels and tables | MIT | client |
| [svg-loaders](https://github.com/SamHerbert/SVG-Loaders) | Would supply the animated SVG loader graphics (puff/oval/rings) for busy states | MIT | client |
| [ts-loader](https://github.com/TypeStrong/ts-loader) | Would compile TypeScript inside the standalone webpack bundle build | MIT | client (dev) |
| [webpack](https://github.com/webpack/webpack) | Would bundle the client through the standalone `webpack-build` script | MIT | client (dev) |
| [webpack-cli](https://github.com/webpack/webpack-cli) | Would provide the `webpack` command line for that standalone bundle build | MIT | client (dev) |
| [asyncio](https://github.com/python/asyncio) | Python-3.4-era PyPI backport of the event loop; the stdlib module shadows it | PSF-2.0 | processing_server |
| [azure-storage-blob](https://github.com/Azure/azure-sdk-for-python) | Would provide an Azure Blob object-storage backend for datasets/thumbnails | MIT | processing_server |
| [gdown](https://github.com/wkentaro/gdown) | Would download model weights or files from Google Drive share links | MIT | processing_server |
| [google-api-python-client](https://github.com/googleapis/google-api-python-client) | Would provide the discovery-based Google Drive/Sheets API client | Apache-2.0 | app_server |
| [google-cloud-vision](https://github.com/googleapis/google-cloud-python) | Would run Google Cloud OCR / image annotation on uploaded images | Apache-2.0 | processing_server |
| [itsdangerous](https://github.com/pallets/itsdangerous) | Would sign/verify Starlette session cookies or tokenized URLs | BSD-3-Clause | processing_server |
| [markdown](https://github.com/Python-Markdown/markdown) | Would render Markdown to HTML; nothing in the repo does that | BSD-3-Clause | processing_server |
| [nomic](https://github.com/nomic-ai/nomic) | Would be the Nomic Atlas API/dataset client; nothing here calls it — the project only names nomic-embed-* models served via Ollama/HuggingFace | Apache-2.0 | app_server, processing_server |
| [pathlib](https://pypi.org/project/pathlib/) | PyPI backport of the stdlib pathlib module (Python 2 era) | MIT | processing_server |
| [pinecone-client](https://github.com/pinecone-io/pinecone-python-client) | Would be the client for a hosted Pinecone vector index | Other/Proprietary | processing_server |
| [pydot](https://github.com/pydot/pydot) | Would render Graphviz DOT graphs (workflow/graph visualisation) | MIT | processing_server |
| [python-jose](https://github.com/mpdavis/python-jose) | Would sign/verify the shared NextAuth JWTs; the backend uses PyJWT for that instead | MIT | app_server |
| [rdflib](https://github.com/RDFLib/rdflib) | Would provide RDF graph parsing/serialization; nothing in the tree builds or reads RDF | BSD-3-Clause | processing_server |
| [selenium](https://github.com/SeleniumHQ/selenium) | Would drive a browser for scraping; nothing in the tree imports it | Apache-2.0 | processing_server |
| [tenacity](https://github.com/jd/tenacity) | Would supply retry/backoff decorators for flaky API calls; unused | Apache-2.0 | app_server, processing_server |
| [termcolor](https://github.com/termcolor/termcolor) | Would colorize processing-pipeline console output; nothing calls it | MIT | processing_server |
| [unstructured](https://github.com/Unstructured-IO/unstructured) | Would partition PDFs/DOCX/HTML into elements; superseded by the docling parser | Apache-2.0 | processing_server |
| [unstructured-inference](https://github.com/Unstructured-IO/unstructured-inference) | Would run local layout-detection models for unstructured's PDF partitioning | Apache-2.0 | processing_server |
| [unstructured-pytesseract](https://github.com/madmaze/pytesseract) | Would OCR scanned pages via Tesseract for the unstructured PDF path | Apache-2.0 | processing_server |
| [xlrd](https://github.com/python-excel/xlrd) | Would read legacy .xls workbooks; .xls is delegated to the OCR parser instead | BSD-3-Clause | processing_server |

**Removed in the open-source hardening change:** the umbrella `deck.gl` bundle
and `@deck.gl/aggregation-layers` (the other scoped `@deck.gl/*` packages
stay), `d3-array` and `d3-scale` with their `@types/*` (never imported),
`@vercel/analytics`, the browser-side `openai` SDK, `jsonwebtoken` with
`@types/jsonwebtoken`, `@next/font` and `axios` (with the semantic Graph page
that was its only caller) from the client manifest, and `psycopg2-binary`
(LGPL-3.0) from both server manifests — every database connection goes through
`pg8000`.

**The `unstructured` stack is the largest single block of dead weight.** All three
roots (`unstructured`, `unstructured-inference`, `unstructured-pytesseract`) are
unused — document parsing goes through the vendored docling parser instead — and a
further 37 pinned packages exist only to satisfy them: `layoutparser`, `effdet`,
`timm`, `onnx`, `onnxruntime`, `opencv-python`, `pycocotools`, `matplotlib`,
`nltk`, `pdfplumber`, `pikepdf`, `omegaconf`, `antlr4-python3-runtime` and
`unstructured-client` among them. Dropping the three roots would remove roughly
40 packages from the processing-server image.

### Licensing notes

Licenses reflect the **pinned** version of each package, which is not always the
same as the current release. Most of the tree is MIT, Apache-2.0 or BSD-3-Clause;
the exceptions worth tracking:

- **The bundled object store is [Versity Gateway](https://github.com/versity/versitygw)
  (Apache-2.0)** — a container image in the dev, local-prod, prod and slim
  modes and a binary inside the macOS `.dmg`. It replaced MinIO, whose
  community edition was archived upstream and whose binaries and images are no
  longer published; see ADR-076 and the migration notes in
  `docs/deployment-runbook.md`.
- **[PyMuPDF](https://github.com/pymupdf/PyMuPDF) is AGPL-3.0 or an Artifex
  commercial license** — it is a dependency of the optional OCR parser service
  only, where it covers two cases PDFium does not (see "Licensing: PyMuPDF" in
  [`ocr_parser_service/README.md`](ocr_parser_service/README.md)). The app
  server, processing server and generate worker do not depend on it: the
  processing server's own PDF text fallback uses `pypdfium2`
  (BSD-3-Clause/Apache-2.0).
- **[`chardet`](https://github.com/chardet/chardet) is pinned at `7.6.0`, which
  is 0BSD.** Releases up to 6.x were LGPL-2.1-or-later; do not pin below 7.
- **Poppler and Git are GPL**, but are invoked as separate processes rather than
  linked, which is the usual boundary for that distinction.
- **`psycopg2-binary` (LGPL-3.0) is removed** from both server manifests in the
  open-source hardening change — the code uses `pg8000` (BSD-3-Clause) for every
  database connection.
- **Two LGPL binaries ride along with dependencies:** the prebuilt libvips the
  client's `sharp` installs (`@img/sharp-libvips-*`, LGPL-3.0-or-later, in the
  client image and the desktop app's bundled client) and the ffmpeg build
  `playwright install chromium` downloads into the processing-server and
  generate-worker images (LGPL-2.1-or-later). Both are used, if at all, as
  separate binaries; neither is listed in `electron-app/THIRD-PARTY-NOTICES.md`
  yet.
- **GPU builds pull NVIDIA software under NVIDIA's EULA**, not an open-source
  license: `ocr_parser_service/Dockerfile.gpu` starts from the `nvidia/cuda`
  cuDNN runtime image and installs CUDA PyTorch wheels, and
  `--build-arg TORCH_VARIANT=cuda` on the server Dockerfiles installs PyTorch
  wheels that bundle CUDA / cuDNN. The default (CPU-only) images contain none
  of it.
- The macOS `.dmg` bundles Homebrew-sourced PostgreSQL support libraries,
  including **`libreadline` (GPL-3.0)** and **`libintl` (LGPL-2.1)**. Every
  component a desktop build bundles, with the source locations those licenses
  require, is listed in
  [`electron-app/THIRD-PARTY-NOTICES.md`](electron-app/THIRD-PARTY-NOTICES.md),
  which also ships inside the app.
- Model weights pulled at runtime are **not** covered by the licenses above:
  Llama 3/3.1 and Gemma ship under Meta's and Google's own non-OSI terms with
  acceptable-use and redistribution conditions; `nomic-ai/nomic-embed-vision-v1.5`
  — the OCR parser's default `VISION_EMBED_MODEL`, used when
  `PARSER_VISION_EMBEDS=true` — is **CC-BY-NC-4.0 (non-commercial)**; and the
  tokenizer fallbacks for Ollama chat models (`processing_server/utils/tokenizer.py`,
  `shared/ai_client/providers/ollama_provider.py`) map `llama*` / `gemma*` to
  gated `meta-llama/*` and `google/gemma-*` Hugging Face repositories, which
  download only with an accepted licence and a Hugging Face token (otherwise the
  code falls back to tiktoken). These download on first use only when
  `AI_PROVIDER=ollama` or a local vision provider is selected. See
  [`docs/third-party-terms.md`](docs/third-party-terms.md).

[`NOTICE`](NOTICE) records the vendored code and the copyleft software a
deployment installs or bundles. The third-party APIs and data sources that the
Algorithmic Mirror enrichment and the Generate collectors call — TMDB, the
YouTube Data API, TikTok, Brave / Exa / Tavily, Wikipedia, arXiv, Hacker News —
and what their terms ask of an operator are in
[`docs/third-party-terms.md`](docs/third-party-terms.md).
