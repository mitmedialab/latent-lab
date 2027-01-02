# LatentLab Deployment & Operations Runbook

A cold-start guide for standing up, rebuilding, and recovering any LatentLab
deployment. It assumes only a fresh clone of this repository and covers every
supported deployment path, the build/packaging pipelines, the external
accounts an operator needs, and error recovery.

This document contains **no credentials**. Operators maintain their own
secrets (API keys, database passwords, service-account JSON) outside the
repository.

Companion documents: [README.md](../README.md) (quick start and env var
reference), [CLAUDE.md](../CLAUDE.md) (dense architectural notes), and the
ADRs under [docs/adr/](adr/) referenced throughout.

---

## 1. Architecture snapshot

LatentLab is a multi-service system. Every deployment path runs the same
application code; only orchestration differs (Docker Compose vs. native
Electron processes).

| Service | Role | Default port(s) |
|---|---|---|
| client | Next.js 14 frontend | 3000 |
| app-server | FastAPI REST API, uploads, auth | 8000 |
| processing-server | WebSocket pipeline + live-source watcher | 8765 (WS), 8766 (HTTP control — published on `127.0.0.1` only, and only in `dev` and `slim`) |
| postgres | `pgvector/pgvector:pg15` | 5432 (5433 in Electron) |
| object-store | Versity Gateway, S3-compatible object storage (local profiles); `minio` is kept as a hostname alias | 9000 |
| ollama | Local LLM server (local profiles) | 11434 |
| ocr-parser | Document/OCR parsing service | 8085 |

Two data planes coexist: the legacy pipeline (12-step processor in
`processing_server/dataset_processor.py`) and the v2 engine
(`shared/database/v2/`, job queue in `shared/jobs/`, opt-in per dataset via
`dataset.settings.engine = "v2"`). v2 datasets are processed by **job
workers** — OS processes started only when `LATENTLAB_JOB_WORKERS > 0`
(every Docker stack defaults it to 1). See ADR-068 through ADR-072.

---

## 2. Choosing a deployment path

| You want | Use | Section |
|---|---|---|
| Hack on the backend locally with hot reload | `dev` (+ `client-dev`) | 3.1, 3.2 |
| Local dev against cloud Postgres/GCS | `dev-cloud` | 3.3 |
| Test the full production build on one machine | `local-prod` | 3.4 |
| Production on a server behind your own NGINX + TLS | `prod` (proxy) | 3.5 |
| Small images, no Ollama, API-based models (Kubernetes-friendly) | `slim` | 3.6 |
| Full cloud deployment on GCP (Cloud SQL + GCS) | `cloud` | 3.7 |
| Native macOS desktop app, no Docker | `electron-dev` / DMG | 3.8, 4.1 |

General prerequisites for all Docker paths: Docker + Docker Compose v2,
`make`, and `openssl` (to generate secrets). The client needs Node 20 +
`pnpm` when run outside Docker.

---

## 3. Deployment paths

Every path follows the same shape: **prepare `.env` → run → verify**.
`make env <mode>` backs up any existing `.env` to `.env.backup` before
copying the template.

<details>
<summary><strong>3.1 dev — backend development (local Postgres + object store + Ollama)</strong></summary>

**Prerequisites:** Docker, `make`.

**Environment:**

```bash
make env dev                 # copies env.dev.template -> .env
# Edit .env:
#   AUTH_SECRET  = openssl rand -hex 32
#   OPENAI_API_KEY (or configure Ollama-only: AI_PROVIDER=ollama)
```

**Run:**

```bash
make run dev                 # docker compose --profile local-storage up --build -d
```

Starts: `postgres`, `object-store`, `db-init`
(runs migrations; must exit 0), `app-server`, `processing-server`, and
`ollama` (always started in dev, both profiles). Source directories are
bind-mounted, so Python code hot-reloads.

**There is no client container in dev** — run the frontend separately
(section 3.2).

The OCR parser is *not* started by default. On macOS run it natively for
MPS/MLX acceleration:

```bash
make run-parser              # native parser on :8085 (first run creates .venv)
make stop-parser
```

or start the containerized one with `--profile docker-parser`.

**Verify:**

```bash
curl -s localhost:8000/health          # {"status":"ok","db":"ok"}
curl -s localhost:8766/health          # processing-server control API
curl -s localhost:11434/api/tags       # ollama
docker compose --profile local-storage ps
```

**Stop / logs:** `make down dev` · `make logs dev`

**Gotchas:** the object store's root keys default to `minioadmin`/`minioadmin`
(`STORAGE_USER` / `STORAGE_PASSWORD`) and the servers make every object in the
bucket anonymously readable — fine for local dev; change the keys on anything
reachable from outside. The data volume is `object_store_data`; objects are
plain files under `/data/<bucket>/<key>`, so `docker cp` or a volume backup is
a complete copy.

</details>

<details>
<summary><strong>3.2 client-dev — Next.js frontend (runs alongside any backend)</strong></summary>

**Prerequisites:** Node 20, `pnpm` (repo pins `pnpm@9.14.2`).

**Environment:**

```bash
make env client-dev          # copies env.client-dev.template -> client/.env
```

`client/.env` must contain **the same `AUTH_SECRET` as the backend
`.env`** — NextAuth JWTs are minted by the client and verified by the
app-server. Check with `grep '^AUTH_SECRET=' .env client/.env`: the two
values must match, and neither may still be the template placeholder. The
processing server needs the same value too (section 6.9).

**Run:**

```bash
cd client && pnpm install    # first time only
make run client-dev          # from repo root; Next.js dev server on :3000
```

**Verify:** open http://localhost:3000 and sign in.

</details>

<details>
<summary><strong>3.3 dev-cloud — local containers against cloud Postgres + GCS</strong></summary>

**Prerequisites:** Docker; a GCP project with a Cloud SQL (Postgres)
instance and a GCS bucket; a service account with **Cloud SQL Client** and
**Storage Object Admin** roles (plus Sheets API access if importing
Google Sheets).

**Environment:**

```bash
make env dev-cloud           # copies env.dev-cloud.template -> .env
# Required beyond dev:
#   DB_CONNECTION_NAME=project:region:instance
#   DB_USER / DB_PASSWORD / DB_NAME
#   DB_IP_TYPE=public|private
#   OBJECT_STORAGE_TYPE=gcp
#   STORAGE_NAME=<gcs-bucket-name>
#   GOOGLE_APPLICATION_CREDENTIALS_JSON=<sa json minified to one line: jq -c . sa.json>
```

**Run / verify / stop:**

```bash
make run dev-cloud
curl -s localhost:8000/health
make down dev-cloud
```

Starts `db-init-cloud`, `app-server-cloud`, `processing-server-cloud`
(+ `ollama`). No local Postgres or object store. The client still runs
separately (3.2).

</details>

<details>
<summary><strong>3.4 local-prod — production build, local storage, one machine</strong></summary>

**Prerequisites:** Docker, `make`.

**Environment:**

```bash
make env local-prod          # copies env.local.template -> .env
# Set AUTH_SECRET and an AI provider key as in dev.
```

**Run:**

```bash
make run local-prod          # base + prod-local compose; build --no-cache, then up -d
```

Uses the production Dockerfiles (`app_server/Dockerfile`,
`processing_server/Dockerfile`, `client/Dockerfile` — multi-stage,
CPU-only torch). Includes a **client container** on :3000. The
app-server runs `uvicorn --workers 3`. Port 8766 is not published.

Every `make run local-prod` rebuilds with `--no-cache` — expect a long
build.

**Verify:**

```bash
curl -s localhost:8000/health && curl -s -o /dev/null -w '%{http_code}\n' localhost:3000
```

There is also a clean-room validation script for this exact path:
`./test-setup.sh` (tears down volumes, regenerates `.env`, boots, asserts
that `db-init` succeeded and that the app server bootstrapped the bucket
(`shared/storage/bootstrap.py`), tears down again).

**Stop / logs:** `make down local-prod` · `make logs local-prod`

</details>

<details>
<summary><strong>3.5 prod — production behind a host-level reverse proxy (TLS)</strong></summary>

This is the path for an on-prem server that terminates TLS in its own
NGINX. **The proxy is not containerized** — compose publishes the client
(3000), app server (8000), WebSocket (8765) and object store (9000) ports
for a host NGINX to reach, and PostgreSQL on `127.0.0.1:5432` only.

**Prerequisites:** Docker; NGINX on the host; a DNS name pointing at the
host; certbot/Let's Encrypt (or your own certificates).

**Environment:**

```bash
make env prod                # copies env.proxy.template -> .env
```

Key points from `env.proxy.template`:

- Leave `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_WEBSOCKET_URL` **unset** for
  a same-origin proxy — the client falls back to relative `/api` and
  `/ws`. These are **baked into the client bundle at build time** (compose
  build args); changing them later requires rebuilding the client image.
- `NEXTAUTH_URL` must be the public `https://` origin.
- SSR calls use `INTERNAL_API_URL` (default `http://app-server:8000`).

**Proxy config:** start from
[`nginx/example.host.conf`](../nginx/example.host.conf) →
`/etc/nginx/sites-available/<yourdomain>`. It routes:

| Location | Upstream | Note |
|---|---|---|
| `/ws` | `localhost:8765` | WebSocket upgrade headers |
| `/api/auth/` | `localhost:3000` | NextAuth stays with the client |
| `/api/` | `localhost:8000` | with `rewrite ^/api/(.*)$ /$1 break` (prefix stripped) |
| `/` | `localhost:3000` | |

Run certbot for the domain, then enable the `ssl_certificate` /
`ssl_dhparam` lines the example leaves commented.

**Run:**

```bash
make run prod                # base + prod-proxy compose; build --no-cache, then up -d
sudo nginx -t && sudo systemctl reload nginx
```

**Verify:**

```bash
curl -s https://<yourdomain>/api/health      # proxied to app-server /health
curl -s -o /dev/null -w '%{http_code}\n' https://<yourdomain>/
```

**Stop / logs:** `make down prod` · `make logs prod`

**Ongoing:** certificate renewal (`certbot renew` is usually on a systemd
timer — verify with `systemctl list-timers | grep certbot`).

</details>

<details>
<summary><strong>3.6 slim — small images, no Ollama, API-based models (Kubernetes-friendly)</strong></summary>

Overlay on the base stack for footprint-sensitive deployments: no Ollama
container, CPU-only torch, multi-stage prod images (~1.5–2 GB per server
image instead of ~7 GB). The header comment of
[`docker-compose.slim.yaml`](../docker-compose.slim.yaml) is the
authoritative mini-runbook.

**Environment:** there is **no `make env slim`** — start from
`env.local.template` (or your existing `.env`) and ensure:

```bash
AUTH_SECRET=<openssl rand -hex 32>
AI_PROVIDER=openai                   # or azure-openai / anthropic split
OPENAI_API_KEY=...                   # or AZURE_OPENAI_* / ANTHROPIC_API_KEY
CHAT_MODEL=gpt-4o-mini
EMBEDDING_MODEL=text-embedding-ada-002
```

**Run:**

```bash
make run slim                # base + slim compose (plain build, no --no-cache)
```

**Caveats:**

- `VISION_PROVIDER=ollama` is the base default, so image-heavy datasets
  need either `--profile local-models` (re-adds Ollama) or an API vision
  provider (Cohere / Gemini).
- GPU torch is restorable with `--build-arg TORCH_VARIANT=cuda`.

**Kubernetes:** build these images, `docker tag` + `docker push` to your
registry, and carry the environment blocks from
`docker-compose.base.yaml` into your manifests. There is no bundled
Helm chart / manifest set — the compose environment blocks are the
contract.

**Stop / logs:** `make down slim` · `make logs slim`

</details>

<details>
<summary><strong>3.7 cloud — full GCP deployment (Cloud SQL + GCS)</strong></summary>

**Prerequisites:** a GCP project with a Cloud SQL Postgres instance
(pgvector-capable), a GCS bucket, and a service account with **Cloud SQL
Client** + **Storage Object Admin** (+ Sheets API if needed); Docker on
the deployment host.

**Environment:**

```bash
make env cloud               # copies env.gcp.template -> .env
```

Required values:

```bash
AUTH_SECRET=<openssl rand -hex 32>
LATENTLAB_ENCRYPTION_KEYS=<Fernet key>       # HARD REQUIREMENT — see below
DB_CONNECTION_NAME=project:region:instance
DB_USER / DB_PASSWORD / DB_NAME
DB_IP_TYPE=public                             # or private
GOOGLE_APPLICATION_CREDENTIALS_JSON=<one-line sa json>
STORAGE_NAME=<gcs-bucket>
NEXTAUTH_URL=https://<public-domain>          # and PUBLIC_BASE_URL for emailed links
# AI provider: env.gcp.template defaults to AI_PROVIDER=gemini
```

Generate the Fernet key:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

`LATENTLAB_ENCRYPTION_KEYS` encrypts stored dataset auth tokens (git
PATs, Drive refresh tokens — ADR-057). **The servers refuse to boot
without it when `DB_LOCAL != true`.** Back it up alongside your database
backups — losing it makes those ciphertexts unrecoverable.

**Run:**

```bash
make run cloud
```

Starts `db-init` → `db-migrate` → `app-server` (:8000),
`processing-server` (:8765), `client` (:3000). No Postgres/object store/Ollama
containers. The in-cluster `ocr-parser` is **conditional**: `make run
cloud` reads `OCR_PARSING` and `OCR_PARSER_URL` (env or `.env`) and only
adds `--profile local-parser` when parsing is on *and* the URL points at
the in-cluster `ocr-parser` host. `make down cloud` always includes the
profile so the container is cleaned up either way.

First parser boot downloads models — its healthcheck allows 300 s.

**Optional GPU parser on Cloud Run** (offloads OCR to an L4 GPU service):

```bash
./scripts/deploy-cloudrun-parser.sh enable-apis   # once: run, cloudbuild, artifactregistry
./scripts/deploy-cloudrun-parser.sh               # build (Cloud Build) + deploy + IAM grant
# then cut over:
#   OCR_PARSER_URL=<cloud run url>   OCR_PARSER_AUTH=oidc
#   docker compose -f docker-compose.cloud.yaml stop ocr-parser
#   docker compose -f docker-compose.cloud.yaml up -d processing-server
```

Requires `gcloud auth login`, the target project selected, and NVIDIA L4
quota in the region. Defaults (project, region, service, invoker SA) are
env-overridable at the top of the script. Cost control:
`--min-instances=0` (default) or delete the service; revert by dropping
the two env lines and `up -d ocr-parser processing-server`.

**Verify:**

```bash
curl -s https://<domain>/api/health        # or localhost:8000/health on the host
make logs cloud
```

**Stop:** `make down cloud`

</details>

<details>
<summary><strong>3.8 electron-dev — native macOS, no Docker</strong></summary>

**Prerequisites:** macOS; system PostgreSQL (Postgres.app or
`brew install postgresql@16`) **plus pgvector** (`brew install pgvector`);
Node 20.

**Run:**

```bash
cd electron-app && npm install     # first time only
make run electron-dev              # = cd electron-app && npm start
```

First launch runs `native/setup.js`: creates a managed Python venv,
initializes a private Postgres data dir on **port 5433**, runs
migrations, and drops a `.setup-complete` marker.
`env.electron.template` is materialized automatically (localhost hosts,
`AUTH_SECRET` auto-generated).

Crash recovery is built in: `native/orphan-cleanup.js` sweeps leftover
LatentLab processes from a crashed run (tagged
`LATENTLAB_INSTANCE=<dataRoot>`) at startup and shutdown, and
`native/port-registry.js` shifts ports upward when defaults are busy.

**Verify:** the app window opens; `curl -s localhost:8000/health` from a
terminal.

</details>

---

## 4. Build & packaging

<details>
<summary><strong>4.1 macOS desktop app (DMG)</strong></summary>

Only the **Apple Silicon (arm64)** DMG is a supported build — the
PostgreSQL bottle digests in the download script are pinned to arm64.
electron-builder targets the host architecture; there is no
cross-compilation.

```bash
cd electron-app
npm install

# For a notarized, Gatekeeper-clean distributable (skippable for dev builds):
export APPLE_ID="you@example.com"                          # Apple Developer account
export APPLE_APP_SPECIFIC_PASSWORD="xxxx-xxxx-xxxx-xxxx"   # appleid.apple.com -> App-Specific Passwords
export APPLE_TEAM_ID="XXXXXXXXXX"                          # developer.apple.com -> Membership

npm run build:mac
```

`build:mac` triggers `prebuild:mac` automatically, which downloads
**four** binary sets into `electron-app/bin/` and builds the client:

```bash
./scripts/download-binaries.sh object-store  # Versity Gateway, pinned via VGW_VERSION + sha256
./scripts/download-binaries.sh ollama    # pinned via OLLAMA_VERSION (default v0.18.2)
./scripts/download-binaries.sh uv        # pinned via UV_VERSION (default 0.7.12)
./scripts/download-binaries.sh pgsql     # PostgreSQL 16 from sha256-pinned Homebrew bottles
./scripts/build-client.sh                # Next.js standalone -> ../client-standalone
```

The `pgsql` step also makes the bundle relocatable (ADR-083,
`electron-app/native/pg-relocation.js`): the programs' compiled-in share, lib
and bin directories are rewritten to a synthetic prefix that PostgreSQL
resolves relative to the running binary, so the server reads its timezone
data, extension control files and `vector.dylib` from inside the bundle and
nothing is created under `/tmp` (an earlier build depended on symlinks there,
which any local user could plant first). The script then starts the signed
bundle once in a scratch directory to prove it — `initdb`, `pg_config()`
answering with directories inside the bundle, `CREATE EXTENSION vector` — and
fails the build otherwise; `PGSQL_BUNDLE_SELFTEST=0` skips that start (not the
patch). A bundle left by an older checkout is refused by the app itself
(`native/postgres-manager.js`) with the same `download-binaries.sh pgsql`
advice.

Everything those scripts put in the bundle is listed, with its license and
source location, in `electron-app/THIRD-PARTY-NOTICES.md`. The file ships
inside the app (`Contents/Resources/app/THIRD-PARTY-NOTICES.md`), and
`electron-app/test/third-party-notices.test.js` fails if a pin in
`download-binaries.sh` changes without it. readline
(GPL-3.0) and gettext's `libintl` (LGPL-2.1) are among them: distributing a
DMG makes you the distributor of those components.

Signing: electron-builder auto-discovers a *Developer ID Application*
certificate from the keychain (none → ad-hoc signature). Notarization
runs when the three `APPLE_*` vars are set; otherwise it logs a warning
and skips. Bundled binaries are re-signed with the discovered identity.

**Verify the result:**

```bash
codesign -dv --verbose=2 "dist/mac-arm64/Latent Lab.app"   # Authority=Developer ID Application: ...
xcrun stapler validate   "dist/mac-arm64/Latent Lab.app"   # The validate action worked!
spctl -a -vv             "dist/mac-arm64/Latent Lab.app"   # accepted, source=Notarized Developer ID
# On a notarization rejection:
xcrun notarytool log <submission-id>                    # names the offending file
```

Output: `electron-app/dist/` (DMG) and
`electron-app/dist/mac-arm64/Latent Lab.app`. Everything (`bin/`,
`dist/`, `client-standalone/`) is gitignored — a fresh clone regenerates
it all. Design rationale: ADR-024.

</details>

<details>
<summary><strong>4.2 Client production build</strong></summary>

The client builds with `output: 'standalone'`. Two consumers:

- **Docker** (`client/Dockerfile`, 3-stage): all `NEXT_PUBLIC_*` values
  are **build args inlined at build time** — `NEXT_PUBLIC_API_URL`,
  `NEXT_PUBLIC_WEBSOCKET_URL`, `NEXT_PUBLIC_MAX/MIN_UPLOAD_ROWS`,
  `NEXT_PUBLIC_MAX/MIN_UPLOAD_FILES`, `NEXT_PUBLIC_OCR_PARSING`. Setting
  them only at runtime does nothing; changing them means
  `docker compose ... build client`. If `NEXT_PUBLIC_OCR_PARSING` is
  omitted the client silently restricts folder uploads to `.pdf`/`.txt`.
- **Electron** (`electron-app/scripts/build-client.sh`): bakes fixed
  localhost URLs and copies `.next/standalone` to `client-standalone/`
  at the repo root.

</details>

<details>
<summary><strong>4.3 Server Docker images</strong></summary>

- Production Dockerfiles (`app_server/Dockerfile`,
  `processing_server/Dockerfile`) are multi-stage and default to
  **CPU-only PyTorch** (`TORCH_VARIANT=cpu`, ~200 MB torch). Restore GPU
  wheels with `docker build --build-arg TORCH_VARIANT=cuda ...`.
- The processing-server installs **only the chromium** Playwright engine
  at the fixed path `/ms-playwright`; the app-server deliberately ships
  no browsers.
- `.local` Dockerfile variants are single-stage and used by the `dev`
  compose paths.
- No CI publishes Docker images anywhere — all image builds are local
  `make`/compose builds. The only automated image push is the manual GPU
  parser Cloud Build (section 3.7).

</details>

<details>
<summary><strong>4.4 Python package (`latentlab` on PyPI)</strong></summary>

Full procedure: [docs/releasing-latentlab.md](releasing-latentlab.md).
Summary:

1. Bump `version` in `python/pyproject.toml` (single source of truth) and
   land it on `main`.
2. Tag and push — the tag must equal the version, the workflow hard-fails
   on mismatch:

   ```bash
   git tag v$(python -c "import tomllib,pathlib; print(tomllib.loads(pathlib.Path('python/pyproject.toml').read_text())['project']['version'])")
   git push origin --tags
   ```

3. `.github/workflows/publish-latentlab.yml` builds and publishes via
   **PyPI Trusted Publishing** (OIDC) — no API token secret. It depends
   on the GitHub environment `pypi` and the Trusted Publisher binding on
   the PyPI project settings.
4. Smoke test: `pip install --upgrade latentlab && python -c "import latentlab; print(latentlab.__version__)"`.

</details>

---

## 5. Accounts & credentials an operator must maintain

No values here — this is the checklist of *what must exist* per
deployment, and the env vars each account feeds.

| Account / secret | Needed for | Env vars | Notes |
|---|---|---|---|
| `AUTH_SECRET` | **all paths** | `AUTH_SECRET` (backend `.env` **and** `client/.env`) | `openssl rand -hex 32`; must be identical on the app server, the processing server and the client (section 6.9) |
| `LATENTLAB_ENCRYPTION_KEYS` | cloud / any `DB_LOCAL != true` | `LATENTLAB_ENCRYPTION_KEYS` | Fernet key; servers refuse to boot without it; comma-separated `new,old` during rotation; **back it up with DB backups** |
| AI chat provider | all (pick one) | `OPENAI_API_KEY` / `AZURE_OPENAI_API_KEY`+`AZURE_OPENAI_BASE_URL` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / Ollama (no account) | Per-role split supported: `CHAT_PROVIDER` / `EMBEDDING_PROVIDER` (Anthropic cannot embed) |
| Embedding provider | all | `EMBEDDING_MODEL` + the matching key (`OPENAI_API_KEY`, `COHERE_API_KEY`, `GEMINI_API_KEY`, `HUGGINGFACE_API_TOKEN`…) | The embedding model is frozen per dataset — changing providers strands existing datasets' search |
| Vision provider (image datasets) | slim / API-only stacks | `VISION_PROVIDER` + key (Cohere / Gemini) | Base default is `ollama`, absent in slim |
| GCP service account | dev-cloud / cloud | `GOOGLE_APPLICATION_CREDENTIALS_JSON` | Roles: Cloud SQL Client, Storage Object Admin, (optional) Sheets API |
| Cloud SQL instance | dev-cloud / cloud | `DB_CONNECTION_NAME`, `DB_USER/PASSWORD/NAME`, `DB_IP_TYPE` | Postgres 15 + pgvector |
| GCS bucket | dev-cloud / cloud | `STORAGE_NAME`, `OBJECT_STORAGE_TYPE=gcp` | |
| Object-store root keys (Versity Gateway) | local-storage paths | `STORAGE_USER`, `STORAGE_PASSWORD` | Templates default to `minioadmin`/`minioadmin`; objects in the bucket are anonymously readable — **change the keys for any exposed deployment** |
| Google Drive OAuth client | Drive live sources | `GOOGLE_OAUTH_CLIENT_ID/SECRET/REDIRECT_URI` | Web-application OAuth client, Drive API enabled; unset → Drive sources return 503, rest of app unaffected |
| Transactional email | password reset | `SENDGRID_API_KEY` **or** `SMTP_HOST/PORT/USER/PASSWORD/SECURITY`, `EMAIL_FROM` | Neither set → reset links are printed to the app-server log (fine for dev) |
| TLS certificates | prod (proxy) | — (host NGINX) | certbot / Let's Encrypt renewal on the host |
| Apple Developer Program | DMG notarization | `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD`, `APPLE_TEAM_ID` + Developer ID cert in keychain | Paid membership; renews annually |
| PyPI project `latentlab` | package releases | none (Trusted Publishing) | PyPI account w/ 2FA owning the project + GitHub `pypi` environment |
| Tenant keys (SaaS partners) | push sources / iframe SSO | — (stored in DB) | `make tenant create name="X"` prints the HMAC secret + RS256 private key **once**; `make tenant rotate-keys slug=x` invalidates all outstanding tenant JWTs |
| Optional data APIs | specific features | `TMDB_API_TOKEN`, `YOUTUBE_API_KEY`, `HUGGINGFACE_ENDPOINT_URL`… | Only if those features are used |

---

## 6. Error recovery & operations

### 6.1 First triage

```bash
curl -s localhost:8000/health        # app-server: {"status":"ok","db":"ok"}; 503 = DB unreachable
curl -s localhost:8766/health        # processing-server (dev/slim only; unpublished elsewhere)
curl -s localhost:11434/api/tags     # ollama (local profiles)
docker ps --format '{{.Names}}\t{{.Status}}'
make logs <mode>                     # dev | dev-cloud | prod | local-prod | slim | cloud
docker compose logs -f <service>     # per-service; names are fixed: latentlab_postgres,
                                     # latentlab_object_store, latentlab_app_server,
                                     # latentlab_processing_server, latentlab_client,
                                     # latentlab_ollama, latentlab_ocr_parser
```

Useful processing-server control endpoints (port 8766):
`GET /progress/{dataset_id}`, `POST /sync-now/{dataset_id}`,
`POST /stop-watching/{dataset_id}`. The two POSTs require the
`X-Latentlab-Internal` header derived from `AUTH_SECRET` (section 6.9); the
app server sends it for you, so prefer `POST /dataset/{id}/sync-now` on the
app server over calling the processing server directly.

### 6.2 Restart / rebuild a deployment

Safe sequence (preserves data volumes):

```bash
git pull
make down <mode>
make run <mode>        # prod/local-prod/cloud rebuild with --no-cache anyway
```

Full clean rebuild — **destructive, last resort**:

```bash
make down <mode>
docker stop $(docker ps -aq) && docker rm $(docker ps -aq)
docker system prune -a --volumes -f     # !! deletes ALL images AND named volumes
make run <mode>
```

> **Warning:** `docker system prune -a --volumes -f` deletes named
> volumes. On local-storage paths that is **the entire database and
> object store**. Even on `cloud` (where Postgres/GCS live in GCP) it
> wipes `git_repos_data` (live-source work trees — re-cloned on next
> sync), `live_sources_data` (**pending push batches awaiting replay —
> not recoverable**), `telemetry_events_data` (telemetry records), and
> `parser_models` / `reducers_data` (re-downloaded/rebuilt, slowly).
> Prefer the safe sequence; prune only when images/volumes are actually
> suspected corrupt, and back up first.

### 6.3 Database

```bash
make db reset                              # drop, recreate, migrate (destructive)
make db init                               # create DB if missing
make db migrate                            # apply pending migrations
make db create-migration name=<desc>       # new Alembic revision
make db migrate cloud=1                    # any of the above against Cloud SQL
```

> **Caveat:** without `cloud=1` the `db` targets run through the **dev**
> compose file (`docker-compose.yaml`), even if your stack was started
> from `docker-compose.base.yaml` (local-prod / prod / slim). For those,
> either exec into the running stack's containers or pass the right
> compose files manually.

### 6.3a Object store: moving data from a MinIO volume (release 1 → 2)

Releases before the public one ran MinIO. Its community edition was archived
upstream in 2026 and its binaries and container images were withdrawn, so the
stacks now run **Versity Gateway** (`object-store` service, volume
`object_store_data`), which stores every object as a plain file. MinIO's
on-disk format is not readable by anything else, so existing objects have to
be copied through the S3 API while a MinIO process can still be started:

1. **Start the old MinIO once more.** On a host whose Docker cache still has
   the image: `docker run -d --name old-minio -p 9900:9000 -v
   <project>_minio_data:/data -e MINIO_ROOT_USER=<user> -e
   MINIO_ROOT_PASSWORD=<password> minio/minio server /data` (`docker volume ls`
   shows the exact volume name). On a Mac, the `minio` Homebrew bottle still
   installs, and the desktop app's old bundle carried `bin/minio`.
2. **Start the new stack** (`make run <mode>`) so `object-store` is up and the
   servers have created the bucket.
3. **Copy every object:**
   ```bash
   pip install minio
   read -rs OLD_STORAGE_PASSWORD     # typed, so it stays out of the shell history
   python scripts/migrate-object-store.py \
       --source localhost:9900 --source-key <user> --source-secret "$OLD_STORAGE_PASSWORD" \
       --target localhost:9000 --target-key "$STORAGE_USER" --target-secret "$STORAGE_PASSWORD" \
       --bucket "$STORAGE_NAME"
   ```
   The script takes its credentials as command-line arguments only, so pass
   them from variables (exported from the stack's `.env`, or read as above)
   rather than typing the values into the command, and run it on a host you
   control — arguments are visible to other users of the machine while the
   copy runs. The script streams each object (content type preserved), skips objects the
   target already holds with the same size, and prints a count. Re-running it
   is safe.
4. Stop and remove the old container (`docker rm -f old-minio`); delete the
   `minio_data` volume once the copy is verified.

Desktop (Electron) installs keep their data under `<data root>/minio-data`;
the new launcher writes to `<data root>/object-store` and never touches the
old directory. Point step 1 at that directory with the old `bin/minio` and run
step 3 against `localhost:9000` while the app is running.

### 6.4 Dataset-level recovery

```bash
# Delete datasets (irreversible; two passes with retry):
docker compose [-f <compose files>] exec processing-server \
    python remove_dataset.py <id> [<id> ...]

# Reprocess (also THE recovery path for v2 datasets stuck in status='error'):
curl -X POST <base>/dataset/<id>/reprocess -H "Authorization: Bearer <key-or-jwt>"
# - legacy datasets flip to 'pending' and rerun the pipeline
# - v2 datasets re-enqueue through the job queue with force=True
# - live v2 datasets run a manual sync that overrides an owner pause
# - returns 409 if the dataset is already processing

# Git author-chunk backfill:
make backfill-author-chunks id=<id> [min_lines=N] [cloud=1]

# Migrate a legacy dataset to the v2 engine (rollback = unset the flag):
make migrate-v2 id=<id> [inline=1] [cloud=1]
```

### 6.4a Refreshing the v2 analysis plane (layouts + topic labels)

A v2 dataset's embeddings are frozen; its layout and topic sets are
derived and can be rebuilt from the stored vectors (ADR-072 "Implementation
status"). Do this after deploying a release that improved a producer —
the first v2 datasets were built by the placeholder top-down producer on
PCA layouts and show it as numbered duplicate labels ("… (2)", "… (3)")
and no sub-cluster hierarchy. The order matters: **deploy first** (the
rebuild runs in the job workers of the running processing-server, so the
new producers must already be in the image), then audit, dry-run, refresh,
spot-check.

```bash
# 1. Audit: what every v2 dataset's layout / topic sets were built with and
#    why they are stale (read-only; runs in the processing-server container).
make audit-analysis [cloud=1]                       # every dataset
make audit-analysis ids="455 456 461" json=1        # a few, machine-readable
make audit-analysis producers=top_down,bottom_up    # judge against these producers

# 2. Dry run (the default): the audit plus what WOULD be enqueued.
make refresh-analysis ids="455 456 461" producers=top_down,bottom_up [cloud=1]

# 3. Refresh: one dataset at a time — status 'updating' (the map keeps
#    serving the old generation), a new promoted layout generation (UMAP
#    where umap-learn is installed unless projection_method pins pca), a
#    fresh set per producer, finalize restores 'complete'. The command waits
#    for each dataset's jobs to drain before starting the next; it is
#    resumable (a current dataset is skipped) and never touches embeddings.
make refresh-analysis ids="455 456 461" producers=top_down,bottom_up dry_run=0
make refresh-analysis public=1 dry_run=0            # every public v2 dataset
make refresh-analysis all=1 include_live=1 dry_run=0  # live sources too (see below)
#    force=1 rebuilds datasets that are already current; inline=1 runs the
#    queue in the exec'd process (no workers needed, e.g. Electron);
#    timeout=SECONDS bounds the wait per dataset (default 3600).

# 4. Spot-check: the audit again (everything 'current'), then open a map —
#    labels distinct, a hierarchy under the cluster labels, Settings →
#    Dataset Details shows the new topic mode(s).
make audit-analysis ids="455 456 461"
```

Notes:
- `producers=…` pins `settings.topic_methods` on each refreshed row (a
  conflicting single `topic_mode` is cleared). Without it the resolver's
  answer is used (row `topic_methods` / `topic_mode` > AI Settings >
  `TOPIC_MODE` > top-down) — a row stamped `topic_mode: top_down` never
  builds bottom-up on its own.
- Bottom-up embeds topic names in the dataset's FROZEN space, so that
  provider's key must be configured; the audit says `blocked` otherwise
  (top-down calls no embedding provider). First-run bottom-up is one chat
  call per item (cached by content hash afterwards); the audit's `calls`
  column is the rough budget.
- `busy` (not `complete`, or jobs active) datasets are skipped; so are
  live sources (git / push / gdrive / folder) unless `include_live=1` —
  their watcher keeps syncing, and a batch landing mid-rebuild is placed
  by the next sync's transform rather than by the refit.
- A failed rebuild leaves the dataset in `error` with its topic set parked
  `failed`; `POST /dataset/{id}/reprocess` (or the refresh again) recovers
  it. The previous generation is retired, never deleted, until retention.
- At boot the processing server logs one INFO line counting stale v2
  datasets and naming `make audit-analysis`. Nothing is refreshed
  automatically.

### 6.5 Stuck states and their causes

| Symptom | Cause | Fix |
|---|---|---|
| v2 dataset sits in `processing` forever | `LATENTLAB_JOB_WORKERS=0` (code default is 0; **all compose stacks set 1**) | Set `LATENTLAB_JOB_WORKERS>=1`, restart processing-server |
| Dataset stuck in `processing`/`updating` after a crash | interrupted run | Restart processing-server — boot recovery resets legacy datasets to `pending` (live folders to `complete`); after repeated crashes it parks the dataset in `error` to break restart loops → use `/reprocess` |
| Dataset in `error` (v2) | a job failed; failures cascade through the DAG | `POST /dataset/{id}/reprocess` |
| Live dataset never syncs | `sync_paused=true` (owner pause), or watcher backoff after persistent decrypt failures (rotated key → unreadable stored token) | Resume via the dataset settings / `PATCH /dataset/{id}/source`; re-enter the credential if the encryption key changed |
| Processing-server won't boot on cloud | `LATENTLAB_ENCRYPTION_KEYS` missing | Set it (section 3.7); this is a deliberate boot gate (ADR-057) |
| Ollama model corruption / weird generations | corrupted model volume | `docker volume rm latent-lab_ollama_models latent-lab_ollama_cache` (the prefix is the Compose project name — the checkout directory by default) and rebuild — models re-pull on startup |
| Port conflicts on startup | leftover containers | `make down` (all modes) then `docker system prune -f` (no `-a --volumes`!) |

### 6.5a Memory limits and large ingests (host OOM)

A runaway ingest must only be able to kill itself, never the host. A
109k-row top-down ingest can peak at ~15 GB RSS; on a 16 GB host with no
container limit that is a **global** OOM, which starves systemd/sshd and
takes the host off the network, after which restart + boot recovery resume
the job into the same OOM.

- **Container caps** (every stack): processing-server `mem_limit`
  `${PROCESSING_MEM_LIMIT:-12g}`, `memswap_limit`
  `${PROCESSING_MEMSWAP_LIMIT:-36g}` (RAM + swap combined);
  generate-worker `3g` / `6g` (`GENERATE_WORKER_MEM_LIMIT` /
  `GENERATE_WORKER_MEMSWAP_LIMIT`). Both get `oom_score_adj: 500`, so a
  global OOM (if one still happens) picks them before system daemons. Set
  the env values in the stack's `.env` to fit the box: RAM limit ≈ host RAM
  minus ~4 GB for postgres/app-server/client/object-store; `memswap_limit` below
  RAM limit + host swap, leaving some swap for the rest of the stack.
  Verify with `docker compose <files> config | grep -E 'mem_limit|memswap'`
  and `docker stats --no-stream`.
- **Host swap**: the caps only spill to swap if the host has swap —
  `sudo scripts/host-setup-swap.sh 32G` (persistent via fstab,
  `vm.swappiness=10`; see the script header for the Azure resource-disk
  caveat). Check with `swapon --show`.
- **Restart loops**: a job killed inside its cgroup restarts the container
  (`restart: always`); boot recovery re-queues the dataset at most
  `LATENTLAB_MAX_CRASH_RECOVERIES` times (default 3; 0 = never auto-resume)
  before parking it in `error`. Watch for it with
  `docker inspect -f '{{.State.OOMKilled}} {{.RestartCount}}' latentlab_processing_server`.
  Algorithmic Mirror builds count too: they are `processing` from the
  start of enrichment, not only once the 12-step pipeline begins. A build
  that fails (rather than crashes) goes straight to `error`; `/reprocess`
  re-queues it.
- **Backlogs**: the pending poller starts every `pending` dataset at once
  unless `LATENTLAB_MAX_CONCURRENT_DATASETS` caps it (default 0 = no
  limit). On a small host (under ~8 GB) set it to 1–2; the rest stay
  `pending`, oldest first.
- **Dead main loop**: after 10 consecutive main-loop errors (for example
  a database connector that stops serving this process while fresh
  processes connect fine) the processing server gives in-flight builds
  60 s, cancels the rest and exits non-zero, so `restart: always` brings it
  back with fresh connections. Before, it waited on a wedged build forever:
  container "Up", `/health` 503, nothing picked up. Under Electron, which
  does not respawn it, shutdown is unchanged.
- **Pipeline footprint**: the legacy pipeline loads embeddings as one
  streamed float32 matrix for UMAP and clustering
  (`get_object_embedding_matrix`) and frees the step-5 embedding dict once
  objects are stored, which is ~4 bytes/dim instead of ~32 bytes/dim held
  several times over.
- **Statement timeout** (`DB_STATEMENT_TIMEOUT_MS`, 10 min): Postgres counts
  the time the client spends draining a result, and pg8000 has no true
  server-side cursor, so any single SELECT over a whole large dataset can
  be cancelled (`57014 canceling statement due to statement timeout` —
  seen in `populate_centroid_embeddings` at 109k rows).
  Whole-dataset reads in the legacy pipeline go through
  `_iter_object_pages` (keyset pages of `LATENTLAB_OBJECT_PAGE_SIZE`,
  default 2000). Don't "fix" a 57014 by raising the timeout; page the read.

### 6.6 Encryption key rotation (ADR-057)

```bash
# 1. Generate a NEW Fernet key.
# 2. Set LATENTLAB_ENCRYPTION_KEYS="new,old" on app-server, processing-server AND db-init.
# 3. Restart the stack; verify a read (e.g. GET /v1/auth/me/settings).
make encryption rotate [cloud=1] [dry=1]     # idempotent, re-runnable
# 4. Drop the old key (LATENTLAB_ENCRYPTION_KEYS="new") and restart.
```

### 6.7 Tenants and users

```bash
make tenant create name="Partner" [slug=partner] [cloud=1]   # prints keys ONCE
make tenant rotate-keys slug=partner [cloud=1]               # invalidates all tenant JWTs
make tenant list [cloud=1]
make user promote|demote email="a@b.com" [cloud=1]
```

`BOOTSTRAP_ADMIN_EMAIL=<email>` in the environment auto-promotes that
account to admin on registration or next sign-in — the fastest way to get an
admin on a fresh deployment. Register that account **before** the deployment
is reachable by anyone else: whoever first claims the address becomes the
administrator (section 6.9).

### 6.8 Verification harnesses

```bash
make test [unit|database|mirror|client|all]   # pytest (plain / pgvector-backed), Mirror suites, client checks
./test-setup.sh                   # clean-room local-prod boot validation
./scripts/test-deployments.sh     # sequential smoke of dev/local-prod/prod-proxy/cloud
python docs/smoke/url_live_folder_smoke.py --api-url ... --api-key "$LATENTLAB_API_KEY"   # live E2E
```

### 6.9 Hardening checklist (before exposing a deployment)

Each item is an environment variable in the stack's `.env` unless noted;
`SECURITY.md` carries the same list in brief.

- **Register the administrator first.** `BOOTSTRAP_ADMIN_EMAIL=<email>`
  promotes whoever registers (or next signs in) with that address, so create
  that account before anyone else can reach the deployment. Afterwards
  `make user promote|demote email=…` manages roles; only admins can publish
  datasets (ADR-077).
- **Close self-registration** when the deployment is not meant for the
  public: `LATENTLAB_ALLOW_REGISTRATION=false` (default `true`).
  `POST /v1/auth/register` then answers 403 and the sign-in screens hide
  "create account" (`allow_registration` on `GET /v1/app`); existing accounts
  keep signing in, and new ones are provisioned by an admin (`make user …`)
  or arrive through tenant SSO (ADR-053).
- **Cap folder uploads** with `LATENTLAB_MAX_UPLOAD_BYTES`, the per-file
  byte cap on `POST /upload/folder` (default 200 MB; an oversized file is
  refused with 413 before anything is stored). `MAX_FILE_BYTES_FOR_PROCESSING`
  (ADR-050) is a separate, processing-side guard that skips oversized files
  once they are stored.
- **Keep the processing server's control API private.**
  `PROCESSING_SERVER_HTTP_HOST` is the bind address of the control API on
  port 8766 (`/progress`, `/sync-now`, `/stop-watching`): `0.0.0.0` in the
  Docker stacks, where the app server reaches it over the compose network,
  and `127.0.0.1` in the desktop app. Only `dev` and `slim` publish 8766 on
  the host, and only on `127.0.0.1`; do not widen that.
- **`/sync-now/{id}` and `/stop-watching/{id}` are authenticated** with the
  `X-Latentlab-Internal` header, an HMAC derived from `AUTH_SECRET`
  (`shared/auth/internal_token.py`). The app server sends it automatically,
  which is why `AUTH_SECRET` must be set to the same value on the app server,
  the processing server **and** the client (`client/.env`): with a mismatch,
  manual syncs and the stop-before-delete call are refused. Rotating
  `AUTH_SECRET` rotates the token.
- **`LATENTLAB_ENV=production`** makes the encryption-key check refuse to
  start even when `DB_LOCAL=true` (a Postgres container counts as "local"), so
  a self-hosted production stack cannot silently run on the development key
  that is public in this repository. The `local-prod`, `prod` and `slim`
  stacks set it (`docker-compose.base.yaml`); generate
  `LATENTLAB_ENCRYPTION_KEYS` (section 3.7) before starting them.
- **Rate limits** on `/v1/auth/login`, `/token`, `/register`, `/device/start`,
  `/password/reset-request` and `POST /telemetry-events` are per client IP
  (first `X-Forwarded-For` hop behind a proxy, so set
  `proxy_set_header X-Forwarded-For $remote_addr` in nginx rather than
  `$proxy_add_x_forwarded_for` if clients could spoof it) and per app-server
  process. `LATENTLAB_RATE_LIMITS=off` disables them for load tests.
- **Outbound fetch guards.** Image URLs from datasets are fetched through
  `shared/safe_http.py`, which refuses private, loopback, link-local and
  cloud-metadata addresses and caps the body (`THUMBNAIL_FETCH_TIMEOUT`,
  default 30 s; `THUMBNAIL_FETCH_MAX_BYTES`, default 50 MiB;
  `IMAGE_FETCH_TIMEOUT` / `IMAGE_FETCH_MAX_BYTES` for the v2 media lane).
  Google Drive files above `GDRIVE_MAX_FILE_BYTES` (default 256 MiB) are
  skipped. `file://` links and local paths are honoured only for folder,
  git, Drive and Mail sources and only inside that dataset's own tree.
- **Google Drive OAuth needs `PUBLIC_BASE_URL`** (or `NEXTAUTH_URL`) on the
  app server: the consent popup's result is posted only to that origin, and
  the callback answers 503 instead of broadcasting the refresh token when
  it cannot be derived.
- **`scripts/transfer_dataset.py`** no longer copies a missing owner's
  password hash or admin role to the target deployment unless
  `--copy-password` is passed explicitly.
- **Change the object-store keys** (`STORAGE_USER` / `STORAGE_PASSWORD`) from
  the `minioadmin` defaults and set `DB_PASSWORD`. Every object in the bucket
  is anonymously readable by design — browsers fetch thumbnails by URL
  (`shared/storage/bootstrap.py`) — so nothing access-controlled belongs in
  it. Every stack that publishes PostgreSQL (`dev`, `local-prod`, `prod`,
  `slim`) binds it to `127.0.0.1`, as `dev` does Ollama's 11434; the object
  store's 9000 is the one backend port published on every interface.
- **What the application does on its own:** the client sets a CSP
  `frame-ancestors` header on every response (`EMBED_FRAME_ANCESTORS` for
  iframe SSO, ADR-053) plus `X-Content-Type-Options: nosniff` and a
  `Referrer-Policy`, and `app_server/rate_limit.py` throttles registration,
  login, password-reset requests, device-code start and the telemetry sink
  per client IP (429 + `Retry-After`; `LATENTLAB_RATE_LIMITS=off` disables it
  for load tests). Nothing else is rate-limited at the HTTP layer (ADR-035);
  for a public deployment add `limit_req` zones for the upload and chat
  endpoints in the host proxy.

---

## 7. Gotchas index

1. `make run dev` starts **no client container** — run `make run
   client-dev` separately, with the same `AUTH_SECRET` in both `.env`s.
2. `NEXT_PUBLIC_*` client vars are **build-time**; changing them requires
   rebuilding the client image.
3. `make db ...` without `cloud=1` targets the **dev** compose stack, not
   base/prod/slim.
4. `make run prod|local-prod|cloud` always rebuild with `--no-cache` —
   long cold starts are normal. `slim` does not.
5. Port **8766** (processing control API) is only published in `dev` and
   `slim`, and there only on `127.0.0.1`.
6. The object store's root keys default to `minioadmin`/`minioadmin` and the
   bucket's objects are anonymously readable — change the keys on any
   exposed deployment.
7. `make run cloud` silently skips the in-cluster parser when
   `OCR_PARSING=false` or `OCR_PARSER_URL` points off-cluster.
8. `LATENTLAB_JOB_WORKERS=0` strands v2 datasets in `processing`.
9. `docker system prune -a --volumes -f` deletes data volumes — see the
   warning in section 6.2 before using it.
10. Only the **arm64** DMG build is supported; the pgsql bottle digests
    are pinned to Apple Silicon.
11. `AUTH_SECRET` must be identical on the app server, the processing
    server **and** the client: it also derives the internal token the app
    server presents to the processing server's `/sync-now` and
    `/stop-watching` (section 6.9).
