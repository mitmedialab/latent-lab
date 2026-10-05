# ADR-060: Google Drive folder live source (per-user OAuth)

**Status:** Accepted
**Date:** 2026-05-23
**Builds on:** ADR-052 (URL live folder sync), ADR-057 (encryption at
rest), ADR-058 (author chunking — full-history fetch precedent),
ADR-059 (owner live-source knobs — `exclude_extensions`)

## Context

Live URL datasets (ADR-052) so far cover `git` (pull) and `push`
(push). The next-most-requested source is a **Google Drive folder**:
point LatentLab at a Drive folder and have its files become a map that
tracks the folder as documents are added, edited, and removed.

Drive differs from git in two ways that drive the design:

1. **Auth is OAuth, not a token paste.** A Drive folder is private to
   a Google account. Unlike a GitHub PAT (which a user can mint and
   paste), Drive access requires an OAuth consent flow. The
   deployment already has a Google *service account* for Sheets, but a
   service account can only see folders explicitly shared with its
   email — a poor fit for "open your own Drive folder." The product
   decision (recorded in the scoping Q&A) is **per-user OAuth**,
   surfaced as a conditional control on the existing upload modal.
2. **Native Google files have no bytes.** Google Docs/Sheets/Slides
   aren't downloadable as-is; they must be *exported* to a concrete
   format. Regular uploaded files (PDF, images, `.txt`, …) download
   directly.

The good news: Drive fits the existing **pull-mode, materialises-on-
disk** adapter shape exactly (same as git). If the adapter downloads
the folder into the per-dataset working tree, the entire downstream
pipeline — `LiveSourceWatcher`, `get_data_from_folder`'s tree walk,
steps 5–12 — runs unchanged.

## Decision

A new `source_type="gdrive"` adapter
(`processing_server/live_sources/google_drive_adapter.py`) plus a thin
OAuth flow on the app server. No new microservice, no DB column, no
pipeline change.

### Auth: per-user OAuth, refresh token as `auth_token`

Standalone authorization-code flow whose only job is to obtain a
long-lived **refresh token** for `drive.readonly`:

- `GET /v1/auth/gdrive/start` (session-cookie auth) builds the Google
  consent URL with `access_type=offline&prompt=consent` and a signed,
  short-lived `state` (HS256 over `AUTH_SECRET`, carries the user
  `sub` + nonce) and 302-redirects the popup to Google.
- `GET /v1/auth/gdrive/callback` (public; `state` is the CSRF guard)
  exchanges the code for tokens at Google's token endpoint and serves
  a tiny HTML page that `postMessage`s `{refresh_token, email}` to
  `window.opener` (target origin = the client origin derived from
  `PUBLIC_BASE_URL`, never `*` when that's set) and closes itself.

The modal captures the refresh token in memory and submits it as the
dataset's `auth_token` on `POST /create-live-url-dataset`. It is
encrypted at rest in `auth_secret_ciphertext` (ADR-057) — the **same
field and code path** a git PAT uses. The adapter mints short-lived
access tokens from the refresh token on each sync via `google-auth`
(already a processing-server dependency); Drive's REST API is called
directly with `requests` to avoid adding `google-api-python-client`.

This deliberately reuses ADR-052's token plumbing rather than adding a
`gdrive_refresh_token` column. Trade-off accepted: the refresh token
transits the browser once via same-origin `postMessage`, identical in
exposure to how a PAT is collected today. The secure-but-heavier
alternative — a server-side `state → token` cache so the token never
reaches the browser — is noted as a future hardening, not v1.

**Config:** `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`,
`GOOGLE_OAUTH_REDIRECT_URI` (set to
`<PUBLIC_BASE_URL>/v1/auth/gdrive/callback`). When unset, the OAuth
endpoints return `503` and the source type is unusable but harmless —
it doesn't break the rest of the live-source catalog.

### Sync: poll, list-and-diff against a persisted manifest

`GDriveSourceAdapter` mirrors `GitSourceAdapter`:

- `ensure_ready()` creates the work tree under
  `${GIT_REPOS_PATH}/<dataset_id>/` (reused — Drive files live beside
  where a git clone would) and, on first setup (no manifest), does a
  full download. Analogous to `clone`.
- `fetch_changes()` lists the folder recursively, diffs a persisted
  `.gdrive_manifest.json` (`file_id → {path, version, name}`, where
  `version` is `md5Checksum` when present else `modifiedTime`) against
  the fresh listing, downloads new/modified files, removes deleted
  ones from disk, and emits added / modified / deleted **absolute
  paths** — exactly the change-set shape the watcher already drains.
- `current_sync_token()` / `sync_token` is a SHA-256 over the sorted
  `id:version` pairs. The `last_sync_token` parameter is advisory; the
  real diff is manifest-vs-listing, so a missing/torn manifest
  degrades safely to "treat everything as new."
- Files are stored at `<work_tree>/<file_id>/<filename>` so the path
  is stable across renames and deletes resolve cleanly.
- `link_for(path)` maps the local path back to the Drive file id via
  the manifest and returns `https://drive.google.com/file/d/<id>/view`.

Polling only (the chosen sync trigger). Drive *push notifications*
(watch channels) were considered and rejected for v1: channels expire
(~1 week), need renewal scheduling and a public callback, and add
operational weight disproportionate to the latency win.

### Native file export

`settings.gdrive_export_native` (new `PipelineSettings` field, mirrored
to the vendored MCP schema for the parity test; default off):

| Drive type | Export MIME | Extension |
|---|---|---|
| Google Doc | `text/plain` | `.txt` |
| Google Slides | `text/plain` | `.txt` |
| Google Sheet | `text/csv` | `.csv` (first tab only) |

Other native types (Forms, Drawings, Sites) have no sensible text
export and are skipped. When the flag is off, all native files are
skipped; regular files (PDF, images, `.txt`, …) always ingest.
`exclude_extensions` (ADR-059) composes with the deployment allowlist
identically to git — the same `is_processable` predicate is applied to
each resolved filename, so excluded files never download.

## Surfaces

| Surface | Change |
|---|---|
| `shared/live_sources.py` | Register `gdrive` spec; `extract_drive_folder_id()` + `gdrive_file_view_url()` helpers |
| `processing_server/live_sources/google_drive_adapter.py` | New adapter (the engine) |
| `app_server/api/v1/auth/gdrive.py` | `start` + `callback` OAuth endpoints |
| `app_server/api/v1/router.py` | Mount the gdrive router under `/v1/auth/gdrive` |
| `LiveUrlUpload.tsx` | "Connect Google Drive" button + popup/`postMessage` listener, folder-URL field, "Export Google Docs/Sheets/Slides" checkbox; Create gated on connection |
| `PipelineSettings` (+ vendored MCP copy) | `gdrive_export_native: Optional[bool]` |
| `POST /create-live-url-dataset` | Unchanged — `auth_token` + `settings` already cover it |

## Non-goals (so they don't sneak in)

- **Drive push channels.** Poll-only for v1; see above.
- **Service-account auth.** Rejected for the primary flow (can't see a
  user's own folders without sharing). The OAuth client could be made
  pluggable later if a service-account mode is wanted.
- **Multi-tab Sheets export.** Drive's CSV export is first-tab-only.
  Multi-tab → multiple objects is a follow-up if needed.
- **Shared-drive nuance / per-file ACLs.** We list with
  `supportsAllDrives=true` but don't model Drive permissions beyond
  "the connecting user can read it."
- **Incremental Drive `changes` API.** Folder-scoped diffing via the
  changes feed is awkward (it's drive-wide); list-and-diff against the
  manifest is simpler and correct for folder-scoped sync.
- **New DB column for the refresh token.** Reuses
  `auth_secret_ciphertext`.

## Routing note

The callback URL `<host>/api/v1/auth/gdrive/callback` resolves through
the existing nginx `location /api/` block (trailing-slash `proxy_pass`
strips `/api/` → `/v1/auth/gdrive/callback` on the app server). It does
**not** collide with the NextAuth `location /api/auth/` block, which
only matches `/api/auth/*` (our path is `/api/v1/auth/*`). No proxy
change required.

## Tests

`tests/test_gdrive_url_helpers.py` (folder-id parsing, view-link,
registry spec) and `tests/test_gdrive_adapter.py` (manifest diff:
new/modified/deleted/redownload; native-export MIME mapping;
`is_processable` composition; `link_for`; `ensure_ready` lifecycle) —
all with Drive network calls mocked, no google-auth/requests/network.

## Rollout

- Additive: no migration, no pipeline change, existing datasets
  unaffected.
- Operator sets the three `GOOGLE_OAUTH_*` env vars and registers an
  OAuth 2.0 Web client in Google Cloud Console (enable Drive API,
  redirect URI = `<host>/api/v1/auth/gdrive/callback`). Until then the
  source type is inert (503 on connect).
- `PUBLIC_BASE_URL` should be set so the callback's `postMessage`
  targets the exact client origin rather than `*`.
