# ADR-074: Branded deployments — one codebase, three products

**Status:** Accepted
**Date:** 2026-09-01
**Builds on:** ADR-045 (theme system), ADR-052/053 (live sources, tenant
push), ADR-056 (settings tiers), ADR-068–072 (v2 engine), ADR-073 (Generate)

## Context

Latent Lab is becoming a small family of products built from one engine
(embeddings, projection, clustering, the deck.gl map):

- **Latent Lab** — the platform flagship, deployed on the web.
- **Algorithmic Mirror** — a semantic map of a person's YouTube, TikTok and
  Netflix history, built from their own data exports. Its own deployment.
- **filescape** — a "living map" of a user's local files. It ships **only**
  as the macOS DMG; on the web, filescape is a landing page with a
  download button and nothing else.

The three have incompatible privacy postures. Filescape's promise is that
files stay on the user's Mac. Mirror handles sensitive inferred-identity
data. Sharing one database or one account space between them would break
two of the three brand promises.

A first pass at this resolved brand per request from the `Host` header,
threaded a slug through cookies and headers, and added an `app_slug`
column plus a migration. That design assumed one built image could switch
brand at run time. It cannot: `next.config.js` has no `env` block and
builds `standalone`, so `NEXT_PUBLIC_*` is inlined at `next build`. It also
did not matter — `client/Dockerfile` already takes `NEXT_PUBLIC_API_URL` as
a build ARG, so **the client is already built per deployment**.

## Decision

**One codebase, three build targets.** A deployment *is* exactly one app,
chosen at process start, with its own database, storage and accounts. No
shared SSO; the platform links to its siblings with outbound tiles.

### 1. `LATENTLAB_APP` and `LATENTLAB_SURFACE`

`shared/app_registry.py` is the single source of truth. An immutable
`AppSpec` per app carries the display name, tagline, default theme and —
the load-bearing part — the **upload methods allowed per surface**.

- `LATENTLAB_APP` ∈ `platform | mirror | filescape` (default `platform`;
  an unknown value falls back to the platform rather than crashing).
- `LATENTLAB_SURFACE` ∈ `web | electron`. Docker deployments are `web` by
  default. The Electron launcher **forces** `electron` in the env it builds
  for the Python services (`python-manager.js: applyElectronSurface`), so
  a `.env` cannot turn a DMG into a web surface or vice versa.
- The launcher's own windows — the splash and the first-run setup page,
  plain HTML shown before any service is up — take the packaged brand the
  same way (`native/brand.js`, passed through `loadFile`'s query string):
  wordmark, icon and palette per brand, so a `filescape.app` never opens
  on the Latent Lab name or logo. A dev run without a packaged brand keeps
  the Latent Lab look.

The surface exists because the same app opens different doors on each:

| app       | web                                                   | electron                                   |
|-----------|-------------------------------------------------------|--------------------------------------------|
| platform  | sheet, folder, live-url, live-folder, generate, tenant-push | sheet, folder, live-url, live-folder         |
| mirror    | mirror                                                | mirror                                     |
| filescape | *(none)*                                              | folder, live-folder                        |

Method tokens deliberately equal the client upload-tab `value` strings.
Electron closes `generate` (no generate-worker in the native stack,
ADR-073) and `tenant-push` (single-user; partner push is a hosted B2B
surface, ADR-053).

### 2. Gating is enforced at the HTTP boundary, as route dependencies

`app_server/app_gating.py` turns the allowlist into a FastAPI route
dependency, attached in the route decorator of every ingest door:
`/upload/sheet`, `/upload/folder`, `/upload/folder_path`,
`/create-live-dataset`, `/create-live-url-dataset`,
`/merge_social_media_files_to_sparse_csv`, `/dataset/{id}/append` (the
sheet door's sibling), the tenant push ingest, and the Generate
conversation door. Closed doors answer **404**: on this deployment the
door does not exist, and 404 reveals nothing about which others do.

It is a route dependency and never a body check for a concrete reason: the
social-media merge endpoint builds a CSV and calls `upload_sheet()` as a
plain Python function. A body check would fire on that internal call and
break Algorithmic Mirror's own ingest on a Mirror deployment, which allows
`mirror` but not `sheet`. Route dependencies only run for real HTTP
requests to that route.

Capability probes agree with the gates: Generate's `/availability` reports
`available=false` on a deployment where the door is closed, so the client
never renders a tab whose upload would 404.

### 3. The client renders the server's allowlist, and bakes only identity

`GET /v1/app` (public) publishes the active app's name, tagline, default
theme, surface and the same `allowed_upload_methods` the gates enforce. The
upload page's server component fetches it and the tab list is filtered to
exactly that set. If the fetch fails the page degrades to today's full tab
set — the server still gates every door regardless of what the UI shows.

`NEXT_PUBLIC_LATENTLAB_APP` (build ARG in `client/Dockerfile`, exported by
`electron-app/scripts/build-client.sh` from `LATENTLAB_APP`) drives only
**presentation**: `client/src/lib/brand/registry.ts` resolves it once into
`ACTIVE_BRAND` (name, tagline, default theme), the root layout stamps
`data-brand` on `<html>` and seeds the pre-paint theme script from the
brand default, and `useBrand()` exposes it to components. Nothing
security-relevant reads the client flag.

The platform's default theme is **dark**, the pre-brand default, so an
existing platform deployment is visually unchanged by this ADR.

### 4. No schema change

Each deployment owns its database, so no row needs to know which app wrote
it. The earlier `app_slug` column and migration are dropped; provenance can
be added later as a `dataset.settings` key if a real need appears.

### 5. Ground truth and no dead ends

The design handoffs are aesthetic references, not feature specs. Branded
surfaces surface only functionality that exists in the engine today.
Mockup elements with no backing are dropped, not scaffolded. One narrow
exception, granted by the product owner: ingest *platforms* shown in a
mockup that have no parser may render as inert "coming soon" tiles.

### 6. The DMG link survives a client-only deployment

`FILESCAPE_DMG_URL` is deploy-time config published by `GET /v1/app`, so a
release can be pointed at without rebuilding the image. That remains the
value that wins.

But the surface table gives filescape-on-web no doors at all, which makes
the app server dead weight there: it exists only to carry that one string,
and it cannot start without a migrated database (`shared/database/database.py`
builds the engine at import; `docker-compose.cloud.yaml` gates it on
`db-migrate`). Running Cloud SQL and a service-account key on a public
marketing box to serve a URL is a poor trade.

So the client accepts `NEXT_PUBLIC_FILESCAPE_DMG_URL` as a build-time
fallback (`client/src/lib/brand/dmg.ts`), and `docker-compose.filescape.yaml`
(`make run filescape`) is that one-container stack — defined standalone
rather than extending the base `client`, whose `depends_on` would pull the
whole backend up with it. A filescape landing deployment then runs the
client alone: no app server, no database, no credentials. `page.tsx`
already caught the failed `/v1/app` fetch and degraded to `null`; the
fallback fills that gap, and the inert "coming soon" still renders when
neither carrier has a URL.

What that URL points at is kept current by
`.github/workflows/release-filescape.yml`: a push to the default branch
(when the release channel is enabled) that changes anything the DMG
contains packages `filescape.app`, signs and notarizes it
when the Apple credentials are present, and uploads it to the
`FILESCAPE_DMG_URL` it reads from `env.filescape.template` — the template
is the single source of truth for both the landing page and the publisher.
The publisher targets a public GCS bucket, with a checksum, a `latest.json`
and immutable per-build copies beside it.
The stable object behind the button only ever receives a notarized build:
an unsigned bundle whose seal packaging has broken reads as "damaged" to
Gatekeeper, so unnotarized builds are archived under `releases/` and never
linked (repo variable `FILESCAPE_PUBLISH_UNNOTARIZED=true` overrides), and
`electron-app/scripts/ensure-signed.js` ad-hoc re-seals any bundle
electron-builder left unsigned so even a test build opens via Open Anyway.
Because the stable object may not exist yet, the landing confirms it does
(a cached `HEAD`) before rendering the link; otherwise the button stays
"coming soon".

## Consequences

- **Simpler than host resolution:** no middleware brand sniffing, no
  per-request slug, no cookie/FOUC machinery, no migration.
- **Clean privacy boundaries:** separate databases and accounts per app;
  unified migrations keep the schema identical across deployments.
- **Filescape-on-web is safe by construction:** the surface table gives it
  no doors, independent of any client route being hidden. A middleware
  guard for app routes on that surface is a UX layer on top, not the
  guarantee.
- **A filescape landing needs no secrets:** with the DMG URL baked, the
  web deployment is one container behind nginx — nothing to rotate, and
  no database to migrate.
- **Trade-off — no shared identity:** a person with accounts on two apps
  signs in twice. Accepted, given the privacy split.
- **Trade-off — one image per brand:** the client is already built per
  deployment, so this adds no new deployment burden.
- **Non-goals:** cross-app dataset sharing, a single multi-brand
  deployment, new ingest paths for Mirror beyond the existing social-media
  exports.

## Addendum (2026-10): the Mirror map view carries the brand

The first Mirror pass branded the landing and the upload screens and
mapped the handoff's tokens onto the app's `--color-*` variables, which
left the map view a recoloured Latent Lab: the platform's bordered icon
rail, grey heading blocks, bold Helvetica titles, "Items: N", a Rainbow
cluster palette by default, Helvetica labels with a black stroke. The
handoff's map screen is held to the same engineering constraint as
before — the engine is ground truth, nothing new is promised — but its
*chrome* is now the brand's:

- **Where the rules live.** Each map panel's Mirror look is in that
  panel's own CSS module under `:global(html[data-brand='mirror'])`.
  CSS-module class names are hashed, so a global brand sheet can only
  reach a panel through data-* hooks it happens to carry; a block colocated
  with the panel cannot drift. `styles/brands/mirror-map.css` keeps only
  the global surface: the canvas ground, deck.gl's picking tooltip (inline
  styled by deck, hence the one `!important`), MUI tooltips, focus rings,
  scrollbars, the date picker.
- **The vocabulary.** Glass panels (`rgba(17,13,40,.72)` + blur 10px,
  fog-1 hairline, 9px radius, no shadows); mono eyebrows (JetBrains Mono
  9–11px, uppercase, tracked) for every label and readout; Instrument Sans
  for body; Instrument Serif only for the cluster phrase; glows only on
  status dots and the time handle; accents never filling a surface (the
  pressed tool sits on `bg-warm` with a fog rim, the viewer's chat bubble
  is outlined, citation chips are outlined).
- **Brand-gated React branches**, every one `ACTIVE_BRAND.slug ===
  'mirror'` with platform and filescape byte-identical: the top-nav crumb
  (`Algorithmic Mirror / <name>`, the server's "Algorithmic Mirror: " name
  prefix dropped for display) over a mono `N videos · mar 2019 → sep 2026`
  readout; the search placeholder copy; the legend's "Platform" option name,
  `dot colour = platform` caption, neutral platform markers and glowing
  swatches; the
  loading veil's serif wordmark (one italic violet word) and tagline; the
  cluster inspector keyed on whichever field colours the dots and placed
  under the summary panel, like the point panel.
- **The canvas.** Cluster labels on Mirror are lowercase, Instrument Sans
  500, stroked in the deep indigo rather than black. deck.gl rasterises its
  glyph atlas on a 2D canvas, so a layer built before the web font arrives
  keeps the fallback face for good: `useFontReady` watches
  `document.fonts.load` and the layers switch family once, which rebuilds
  the atlas. Density contours are the handoff's ink hairlines (opacity
  0.14 + i·0.022), the same code path filescape's terrain uses with its own
  ink.
- **One default.** The social-media merge writes each row's platform into
  `group`, so the legend's existing "Group" colouring is the handoff's
  "dot colour = platform". The config store opens a Mirror build on
  `colorByField = 'group'` (and resets to it); every other deployment
  keeps "cluster". Nothing else about colouring changed.

Not done, on purpose: the handoff's per-platform time histogram, the
generated cluster paragraph, subgroups, "zoom into this cluster",
"why are these grouped together?", share, and the mobile bottom sheet —
none has an engine behind it.

## Addendum (2026-10): the Mirror home screen and about sheet

The home screen (`/app`) kept the platform's tile grid and its look, so a
visitor arriving from the Mirror landing landed on a Latent Lab screen
with a different name on it. The landing is the brand's source of truth,
and the home screen now wears it — a restyle, not a redesign: the grid,
the tiles and every control are the engine's own.

- **Where the rules live.** One block at the end of
  `styles/Home.module.css` under `:global(html[data-brand='mirror'])`
  re-points the `--home-*` tokens every rule reads onto the landing's
  `--am-*` set (Instrument Sans / JetBrains Mono / Instrument Serif, the
  fog hairlines, the violet accent, the glass panel) and overrides only
  what the token swap cannot express: 10px radii, a bare mono eyebrow
  (the landing has no pill), the wordmark as the landing headline
  (`Algorithmic <em>Mirror</em>`, serif, italic violet word), pill-shaped
  search and sort, the landing's dashed-hairline action tiles. The brand
  is dark only, so there is no light block.
- **Brand-gated React branches** in `HomeApp` (`ACTIVE_BRAND.slug ===
  'mirror'`, platform and filescape byte-identical): the landing's
  `Atmosphere` (aurora, grain, vignette) pinned behind the grid at a
  negative z-index with the container's own ground cleared; the serif
  wordmark; the upload tile's eyebrow names the product's doors
  (`youtube · tiktok · netflix`, from a per-brand table) and carries the
  landing's call to action, "Upload your data →"; the landing's base band
  (`reads exports from` + the neutral platform glyphs + the
  non-affiliation line) fixed at the foot, with the grid padded so no tile
  hides under it; completed tiles glow in the landing's aurora palette
  (violet / cyan over deep indigo, translucent so the backdrop shows
  through).
- **The about sheet** (`InfoModal`) on Mirror tells the product's story
  in the landing's and upload screen's own words — every string is data
  in `lib/brand/mirror/about.ts`: the eyebrow, the headline with its
  italic word, the lede, what it is (MIT Media Lab × Oxford Internet
  Institute, built on Latent Lab), the five processing stages, the three
  exports with where to request them and how long they take, the privacy
  line (a map is private to the account; only an administrator can
  publish one, ADR-077), links to the engine, the group and the partner,
  and the notices the data sources require (the TMDB attribution from
  `docs/third-party-terms.md`, the platform non-affiliation line). The
  generic "This is <brand>, a project of…" paragraph stays for filescape.
- Tests: `HomeApp/__tests__/HomeApp.brandChrome.test.tsx` (the registry
  mocked with a switchable brand: Mirror chrome present, platform chrome
  unchanged) and the Mirror case in `InfoModal/__tests__/InfoModal.test.tsx`.

## Addendum (2026-11): each DMG has its own data root

The decision says a deployment has "its own database, storage and accounts".
For the two DMGs that was not true. Electron derives `userData` from the
package `name`, and both are packaged from one `package.json`
(`latentlab-desktop`); `build:mac:filescape`'s `-c.productName` / `-c.appId`
rename the bundle, not the data directory. An installed filescape.app
therefore opened `~/Library/Application Support/latentlab-desktop`: the same
PostgreSQL cluster, object store, accounts, `.env`, venvs and browser profile
as Latent Lab.app, and its home screen listed Latent Lab's datasets. Both
apps also carried the same `LATENTLAB_INSTANCE` tag, so launching one swept
the other's running services as orphans.

**Decision.** A packaged brand keeps its data in a directory of its own, a
sibling of the default one (`electron-app/native/data-root.js`):

| build | data root |
|---|---|
| Latent Lab.app, dev runs | `~/Library/Application Support/latentlab-desktop` (unchanged) |
| filescape.app | `~/Library/Application Support/filescape-desktop` |

`main.js` re-points `userData` at module load, before the log directory,
`paths.init` or `ready` read it. Everything derived from the data root
follows it (logs, `pgdata`, `object-store`, `backend-venv`, `uv-python`,
`parser-venv`, the runtime `.env`, the set-up marker, the Chromium profile,
the instance tag). The name follows `latentlab-desktop` rather than the bare
wordmark, which is a likelier name for some other program's folder; no data
root name may contain another, because orphan cleanup matches by substring.

**Existing installs are not migrated.** The shared folder cannot be
attributed: Latent Lab.app may own it, may be running on it, and the rows in
it may be either app's. So a filescape build that finds the shared folder
already set up leaves it byte for byte as it is, says so once in a dialog,
and runs first-run set-up in its own root: a new managed Python and backend
venv (about 2 GB on disk, most of it the venv), a new empty database, a new
account. Earlier data stays reachable from Latent Lab.app. Copying the
PostgreSQL directory was rejected (unsafe under a running server, and it
would duplicate the other app's datasets into filescape); so was sharing the
backend venv between the roots (each app installs the dependencies of its
own bundled source and rebuilds on a version change, so two apps at
different versions would rewrite each other's environment, possibly while
the other is running). What is shared is what was already machine-wide and
content-addressed: Ollama's models in `~/.ollama`, and the uv and Hugging
Face caches, so set-up downloads little that is already on the machine.

**Both apps open at once.** Separate roots remove the shared database and
the mutual orphan sweep, and the port registry gives the second app shifted
ports. The remaining blocker was the client bundle, which has the default
API and WebSocket URLs baked in at build time, so the second app's window
talked to the first app's servers; the next addendum makes the desktop
client take those URLs at run time. Two packaged apps side by side have not
been exercised yet.

## Addendum (2026-11): the desktop client takes its service URLs at run time

The launcher's port registry moves a service to the next free port when its
preferred one is taken, but the packaged client did not follow: `next build`
inlines `NEXT_PUBLIC_API_URL` and `NEXT_PUBLIC_WEBSOCKET_URL` into the
browser bundle and into the server code, so every DMG carried
`localhost:8000` / `localhost:8765`, and exporting those names when the
standalone server is spawned had no effect. A desktop app whose app server
started on 8001 opened a window that called whatever held 8000: another
desktop app, or a development stack.

**Decision.** On the electron surface only, the URLs travel at run time:

- `electron-app/native/runtime-urls.js` turns the resolved ports into
  `LATENTLAB_RUNTIME_API_URL`, `LATENTLAB_RUNTIME_WEBSOCKET_URL` and
  `INTERNAL_API_URL` for the Next server (names without the `NEXT_PUBLIC_`
  prefix are read when the server runs), and adds a shifted client origin to
  the app server's `CORS_ORIGINS`.
- The client's root layout loads `/api/runtime-config` as a blocking script
  in `<head>`. The route (`force-dynamic`, `no-store`) answers
  `window.__LATENTLAB_RUNTIME__ = {apiUrl, websocketUrl}`; because the script
  blocks, the global exists before any bundle evaluates.
- `client/src/constants/index.ts` resolves `BASE_URL` and
  `WEBSOCKET_PROCESSING_SERVER_URL` through `lib/runtimeConfig.ts`: the
  run-time value first, the baked value as the fallback. Those two constants
  are the only place the client reads either URL. Server-side rendering uses
  `INTERNAL_API_URL`, as it already did in Docker.

The Next server serves the values, rather than the Electron preload exposing
them, because the desktop client is also opened in an ordinary browser (the
device-code approval page), where no preload runs.

**Web and Docker builds are unchanged.** The script tag is rendered only
when the baked surface is `electron`, the constants ignore the global on any
other surface, and the route answers an empty script there.

**What this does and does not settle.** With separate data roots per app, a
second desktop app now talks to its own servers on its shifted ports, which
was the last known blocker to running Latent Lab.app and filescape.app
together. The unit tests on both sides and a production build of the client
started with shifted variables cover the URL path; two packaged apps running
side by side have not been exercised, and session cookies are scoped to
`localhost` regardless of port, so two apps open at once share a cookie jar
in an ordinary browser (each app's own window keeps its own).

