# Contributing to Latent Lab

Thanks for helping. This page covers how to get a working checkout, what to
run before you open a pull request, and the handful of workflows you cannot
work out from the code alone.

Security problems go through [SECURITY.md](SECURITY.md), not the issue tracker.

## Getting set up

You need Docker with Compose, Node 20 (`.nvmrc`), pnpm 9 and Python 3.10+.

```bash
make env dev           # .env from env.dev.template
# edit .env: set AUTH_SECRET (openssl rand -hex 32) and one provider key
make run dev           # backend: Postgres, object store, Ollama, app + processing servers

make env client-dev    # client/.env — use the SAME AUTH_SECRET
(cd client && pnpm install)
make run client-dev    # http://localhost:3000
```

The first `make run dev` is slow and disk-hungry: the processing-server image
carries PyTorch, and the Ollama container pulls models when it starts. Give
Docker several gigabytes of free space.

`README.md` has the other deployment modes; `CLAUDE.md` is the map of the
codebase — architecture, each subsystem's contract, and where its tests live.
Read the section for the area you are changing before you change it. If a
stack you run is reachable from anywhere but your own machine, go through the
"Hardening checklist" in `docs/deployment-runbook.md` first (admin bootstrap,
self-registration, upload caps, the processing server's control API).

Two things about `make run dev` that surprise people:

- It also builds the **`generate-worker`** container (agentic dataset
  collection, ADR-073). Compose starts one worker by default
  (`LATENTLAB_GENERATE_WORKERS`; `0` turns it off), but the feature stays
  inert until the chat provider can call tools — today only Anthropic. Set
  `ANTHROPIC_API_KEY` and a `claude-*` `CHAT_MODEL`; the provider is inferred
  from the model name. (`CHAT_PROVIDER=anthropic` with the template's
  `CHAT_MODEL=gpt-4o-mini` reports available and then fails every turn.) With
  any other chat provider the Generate upload tab does not render; that is the
  availability probe (`GET /generate/availability`) working, not a bug.
- Uploads need a **consistent embedding pair**. With an OpenAI key keep the
  template's `EMBEDDING_MODEL`; with Ollama set it to an Ollama embedding
  model such as `nomic-embed-text`. A provider/model mismatch answers 422 and
  names the problem. Anthropic cannot embed, so never set
  `AI_PROVIDER=anthropic` — use `CHAT_PROVIDER=anthropic` and leave the
  embedding side alone.

## Before you open a pull request

### Client

```bash
cd client
pnpm type-check
pnpm exec eslint 'src/**/*.{js,jsx,ts,tsx}'   # `pnpm lint` is the same with --fix
pnpm test                                      # vitest
```

`make test client` runs all three.

### Backend

```bash
pip install pytest aiohttp requests python-dateutil
pip install openai cohere tiktoken anthropic google-genai huggingface_hub
pip install numpy scipy scikit-learn hdbscan pandas sqlalchemy pgvector pg8000 \
    python-dotenv pyjwt cryptography beautifulsoup4 minio google-api-core google-cloud-storage
pytest -m "not live"        # or: make test
```

That is the dependency set CI's `pytest` job installs, and a plain
`pytest -m "not live"` is green with it. Tests marked `live` call real provider
APIs and are skipped unless the matching key is exported.

### Desktop app

```bash
cd electron-app             # Node 22.12+ (what the `electron` package declares; the test glob needs 22 too)
npm ci
npm test
npm start                   # dev run; the first one downloads the Electron binary (~100 MB)
```

## Workflows you cannot discover from the code

### 1. One codebase, three brands — build the one you touched

The client is built per (app, surface). A bare `pnpm build` only builds
`platform/web`, so a change to shared chrome can pass locally and still break
Algorithmic Mirror or filescape. CI builds and smoke-tests five pairs:

| app | surfaces |
|---|---|
| `platform` (Latent Lab) | `web`, `electron` |
| `mirror` (Algorithmic Mirror) | `web` |
| `filescape` | `web`, `electron` |

```bash
cd client
NEXT_PUBLIC_LATENTLAB_APP=mirror NEXT_PUBLIC_LATENTLAB_SURFACE=web pnpm build
bash scripts/smoke-surface.sh mirror web
```

The smoke script boots the standalone server and checks what a compile
cannot: the landing carries that brand, filescape on the web bounces every
app path back to `/`, and every other target opens `/app`. Run it for each
pair your change can reach. Brand rules — including that the wordmark is
`filescape`, lower-case f — are in `CLAUDE.md` under "Branded deployments".

### 2. The database-backed suites skip silently

About twenty test files gate themselves on `TEST_DATABASE_URL`. Without it
they **skip**, so a plain `pytest` run says nothing about the v2 engine, the
Generate builder or the streaming endpoints. They need a pgvector Postgres
and must run **one pytest process per file**: each module drops and recreates
a shared schema, and a single process lets them tear down each other's
tables mid-run.

```bash
docker run -d --name latentlab-test-pg -e POSTGRES_PASSWORD=postgres \
    -p 55432:5432 pgvector/pgvector:pg15

pip install fastapi python-multipart email-validator bcrypt gspread \
    'cloud-sql-python-connector[pg8000]' alembic      # on top of the set above

make test database
# which is:
#   for f in $(grep -l TEST_DATABASE_URL tests/*.py | grep -v conftest.py | sort); do
#     DB_LOCAL=true AUTH_SECRET=local-test-secret TEST_DATABASE_URL=... pytest "$f" -m "not live"
#   done
```

`TEST_DATABASE_URL` defaults to that container; override it on the `make`
command line to use another database. Never point it at one you care about.

With those extra packages installed, a single `pytest -m "not live"` over the
whole directory runs more of the app-server tests in one process and two of
them then fail on import order
(`test_ingest_memory.py::test_clustering_intersects_points_with_embeddings`,
`test_security_p0.py::test_legacy_poller_skips_v2_datasets`). Both pass on
their own and in CI's two environments. Keep the two environments separate,
or run those files individually.

### 3. The Algorithmic Mirror suites must not skip

`tests/test_mirror_upload.py` is the only test of the Mirror brand's single
ingest door, and it skips if `fastapi` is missing. CI runs it with
`LATENTLAB_REQUIRE_MIRROR_TESTS=1`, which turns a missing dependency into a
failure. Do the same locally when you touch the door, its parsers
(`app_server/main.py`) or the Mirror preprocessing:

```bash
make test mirror
# LATENTLAB_REQUIRE_MIRROR_TESTS=1 DB_LOCAL=true AUTH_SECRET=local-test-secret \
#   pytest tests/test_mirror_upload.py tests/test_mirror_preprocessing_progress.py
```

The fixtures in `tests/fixtures/mirror_exports/` are invented, in the
platforms' export shapes. Real exports carry viewing history, phone numbers
and device ids: never commit one, and never trim one down into a fixture.

### 4. Map performance has a harness

Before changing the map's loading or rendering path, measure it.
`client/perf/` mounts the real page against a synthetic 120k-point dataset in
headless Chromium and reports main-thread time, React commits and a CPU
profile per interaction. It needs Playwright, which is deliberately not a
declared dependency — `client/perf/README.md` says how to supply it. The
loading pipeline's cost model is an opt-in benchmark:

```bash
cd client
node perf/run.mjs --label before
LOAD_BENCH=1 pnpm vitest run src/benchmarks
```

## Pull requests

- Branch from `main` and open the pull request against `main`.
- Keep a pull request to one concern, and say in the description what you
  changed, why, and how you tested it.
- Add or update tests with the behaviour you change. When you fix a bug, add
  the test that would have caught it.
- If you change behaviour that `CLAUDE.md`, `README.md`, a spec in `docs/` or
  an env template describes, update it in the same pull request. New
  environment variables go in the env templates **and** in the compose files
  that have to pass them to a container.
- Architecture-level decisions get an ADR in `docs/adr/` and a row in its
  index.
- CI has to be green: `Tests` (`pytest` and `pytest-db`), `Mirror upload`, and
  `Build` (client checks, the five surface builds, the Docker images and the
  Electron unit tests). The macOS DMG jobs run on pushes to `main`, and on a
  pull request only when it touches `electron-app/` or the `Build` workflow
  itself, or carries the `build-dmg` label.
- Never commit secrets, `.env` files, real user data, or exports from a live
  deployment. Test data is invented.

## Licensing of contributions

Latent Lab is MIT-licensed, and contributions are accepted under the same
license. Before adding a dependency, check its license: copyleft dependencies
(GPL, AGPL, LGPL) need a discussion first, and any new dependency belongs in
the "Third-Party Components" table in `README.md`. If you change what the
desktop app bundles, update `electron-app/THIRD-PARTY-NOTICES.md` — a test
fails if you do not.
