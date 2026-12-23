# Latent Lab client

The Next.js 14 (App Router) web client: React 18 + TypeScript, Material-UI,
deck.gl for the map, Zustand for client state, TanStack Query for server state
and NextAuth for sessions. It talks to the app server (REST, `:8000`) and the
processing server (WebSocket, `:8765`). One codebase serves the three brands
(Latent Lab, Algorithmic Mirror, filescape) and the web and Electron surfaces,
chosen at build time — see "Branded deployments" in the root `CLAUDE.md`.

## Prerequisites

Node 20 (`.nvmrc` at the repository root) and pnpm 9 (`pnpm@9.14.2` is pinned
in `package.json`), plus a backend to talk to: `make run dev` from the
repository root starts one (that stack has no client container — the client
always runs separately in development).

## Environment

```bash
make env client-dev        # from the repository root: env.client-dev.template -> client/.env
```

`client/.env` is the file `pnpm dev` and `pnpm build` read. It carries:

| Variable | Purpose |
|---|---|
| `AUTH_SECRET` | Must be **identical** to the backend `.env` — the client mints the NextAuth JWT the app server verifies |
| `NEXTAUTH_URL` | `http://localhost:3000` in development |
| `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WEBSOCKET_URL` | App server and processing server; leave unset behind a same-origin proxy (the client falls back to relative `/api` and `/ws`) |
| `NEXT_PUBLIC_LATENTLAB_APP` | `platform` \| `mirror` \| `filescape` — must match the backend's `LATENTLAB_APP` |
| `NEXT_PUBLIC_LATENTLAB_SURFACE` | `web` (default) \| `electron` |
| `NEXT_PUBLIC_MAX_UPLOAD_ROWS`, `NEXT_PUBLIC_MIN_UPLOAD_ROWS`, `NEXT_PUBLIC_MIN_UPLOAD_FILES` | Upload limits shown and enforced in the UI |
| `NEXT_PUBLIC_OCR_PARSING` | Must match the backend's `OCR_PARSING`; when false the folder upload accepts only `.pdf` / `.txt` |

Every `NEXT_PUBLIC_*` value is inlined at build time; changing one means
rebuilding (`pnpm build`, or the client Docker image).

## Commands

```bash
pnpm install
pnpm dev              # http://localhost:3000 (or: make run client-dev from the repository root)
pnpm build            # production build (output: 'standalone')
pnpm type-check       # tsc
pnpm lint             # ESLint with --fix (CI runs the same rules without --fix)
pnpm format           # Prettier
pnpm test             # vitest
```

`make test client` from the repository root runs type-check, ESLint and vitest
together. To build and check another brand or surface:

```bash
NEXT_PUBLIC_LATENTLAB_APP=mirror NEXT_PUBLIC_LATENTLAB_SURFACE=web pnpm build
bash scripts/smoke-surface.sh mirror web      # boots the standalone server and checks the brand
```

## Where things are

- `src/app/` — routes (App Router); `src/middleware.ts` — the session gate for the upload routes and the CSP `frame-ancestors` header
- `src/components/` — UI; the map is `components/Visualization/`
- `src/components/brand/<brand>/` and `src/styles/brands/` — per-brand screens and design tokens
- `src/lib/api.ts` — API calls; `src/hooks/` — TanStack Query and loading hooks; `src/stores/` — Zustand stores
- `perf/` — the map performance harness (`perf/README.md`)

The root `CLAUDE.md` documents the map's loading and rendering contracts in
detail; read the relevant section before changing them.
