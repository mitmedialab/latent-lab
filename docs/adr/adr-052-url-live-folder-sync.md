# ADR-052: URL-based live folder sync (extensible source adapters)

**Status:** Accepted
**Date:** 2026-04-26

## Context

Live folder datasets (`data_type="live_folder"`) currently work only
against local filesystem paths reachable from the host running the
processing server. For Electron desktop deploys this is the user's home
directory; for Docker deploys it is a bind-mounted host folder. There
is no way for a hosted deployment (`make run cloud`) to follow a folder
that lives somewhere on the internet — e.g. a git repository or a JSON
endpoint — and keep its embedding map in sync as upstream content
changes.

The MVP need is to follow a git repository on a hosted deployment, but
the same shape of problem will recur for other URL-shaped sources
(JSON APIs that return a list of items, Atom/RSS feeds, S3 prefixes,
…). The design must accommodate those without another schema change.

## Decision

Add an orthogonal **`source_type`** axis to `Dataset` and a
`LiveSourceAdapter` registry. `data_type` keeps describing the shape
of the data ("live_folder" continues to be a folder-of-files
abstraction); `source_type` describes where the items come from. A
URL-sourced dataset is `data_type="live_folder"` (so the existing
ingestion pipeline applies unchanged) plus `source_type="<adapter
key>"`.

The processing server dispatches every URL-sourced dataset through a
single registry-driven path:

```
Dataset(source_type="git")
  └─ shared.live_sources.build_adapter(dataset)
       └─ live_sources.git_adapter.GitSourceAdapter
              implements LiveSourceAdapter
                  ensure_ready(), fetch_changes(token),
                  current_sync_token(), link_for(item_id), cleanup()
```

The `MultiWatcher` holds a single generic `LiveSourceWatcher` per
URL-sourced dataset; each tick calls `adapter.fetch_changes(token)`
and stages the returned `LiveSourceChangeSet` onto the watcher's
buffers, which the existing change-handling code then drains.

Future adapters (HTTP JSON endpoint, Atom feed, S3 prefix, …)
implement the same five-method interface and register themselves with
`shared.live_sources.register_source(LiveSourceSpec(...))`. No core
code changes; no schema changes; no pipeline changes.

## The adapter interface (`shared.live_sources`)

```python
class LiveSourceAdapter(Protocol):
    source_type: str           # registry key
    dataset_id: int

    async def ensure_ready(self) -> str:
        # Idempotent local setup. Returns the on-disk root the
        # ingestion code reads from, so the existing live-folder
        # pipeline Just Works (Dataset.folder_path is set to this).

    async def fetch_changes(self, last_sync_token) -> LiveSourceChangeSet:
        # Diff against last_sync_token. None ⇒ initial sync.

    async def current_sync_token(self) -> Optional[str]:
        # Cheap "where are we now?" query — used after initial
        # ingestion to seed the watcher so it doesn't re-emit every
        # item on the next tick.

    def link_for(self, item_id: str) -> Optional[str]:
        # Build the public-facing `link` URL stored on Object rows.
        # None ⇒ caller falls back to `file://<item_id>`.

    def cleanup(self) -> None:
        # Drop any local state for this dataset.
```

`LiveSourceChangeSet` is the `{new, modified, deleted, renamed,
sync_token}` shape that already matches what `watchdog` produces for
local live folders, so steps 5–12 of the processing pipeline run
unchanged.

A `LiveSourceSpec` captures *static* metadata (label, description,
default sync interval, whether webhooks are supported, whether the
adapter materialises files on disk). Both servers read the registry
to populate UI pickers and to compute defaults at dataset creation.

## Built-in adapters

| `source_type` | Implementation | On disk? | Webhooks | Notes |
|---|---|---|---|---|
| `git` | `processing_server/live_sources/git_adapter.py` | yes | yes | Clones the repo, diffs SHAs |

Future (registered the same way): `http_json`, `atom_feed`,
`s3_prefix`. Each ships in its own module so optional dependencies
load only when used.

## Schema changes (migration `d4e5f6a7b8c9_add_dataset_source_fields.py`)

Adds to `dataset` (all nullable, idempotent):

| column | type | notes |
|---|---|---|
| `source_type` | `varchar(32)` | Registry key — `null` ⇒ legacy local-folder. |
| `source_url` | `text` | Adapter-defined: repo URL, JSON endpoint, etc. |
| `source_ref` | `varchar(255)` | Adapter-defined: branch/tag, query param, etc. |
| `last_synced_sha` | `varchar(64)` | Opaque sync token returned by the adapter. |
| `last_synced_at` | `timestamp` | Wall clock of last successful sync. |
| `sync_interval_seconds` | `integer` | Per-dataset poll cadence. |
| `auth_secret_name` | `varchar(128)` | Name of an env var holding a token. Never the token. |
| `webhook_secret` | `varchar(128)` | HMAC secret for webhook verification. Null when adapter doesn't support webhooks. |

(`last_synced_sha` is named for the git case because that's what the
column originally held, but the value is now adapter-defined: a SHA
for git, a content hash for http_json, a timestamp for an Atom feed,
…)

## Why git CLI for the git adapter

- Diffs between two SHAs are O(1) syscalls locally; the GitHub
  compare API pages at 300 files and consumes rate limit per dataset.
- File contents are read from the working tree for free; no per-file
  API fetch.
- Provider-neutral: same code works for GitLab, Bitbucket, self-
  hosted, or any HTTPS git URL.

The `.git/**` directory is never indexed; it lives on disk only so
the working tree functions as a git repo.

## Why `last_synced_sha` is opaque

Different adapters need different "where are we" markers:

- **git**: a commit SHA.
- **http_json**: a SHA-256 of the canonicalised response body, or an
  HTTP `ETag` / `Last-Modified` value.
- **atom_feed**: the latest entry's `<updated>` timestamp.
- **s3_prefix**: a hash of the (key, etag) listing.

Any of those fits in a `varchar(64)`. The watcher passes the value to
the adapter verbatim; nothing else interprets it.

## Webhooks

`POST /webhooks/source/{dataset_id}` on the app server handles all
URL sources:

1. Verifies HMAC-SHA256 against the dataset's `webhook_secret`,
   accepting either GitHub's `X-Hub-Signature-256` header or a
   generic `X-Source-Signature-256` so non-GitHub adapters can wire
   their own senders.
2. Applies adapter-specific event filtering (the git path ignores
   ping events and pushes to other branches; other adapters can
   loosen).
3. POSTs to the processing server's `/sync-now/{id}` endpoint, which
   sets `LiveSourceWatcher.sync_due = True`. The next main-loop tick
   (~2s) runs the adapter's fetch.

A back-compat shim keeps the old `/webhooks/git/{id}` URL working so
users with existing GitHub webhook configurations don't have to
rewire after the rename.

`spec.supports_webhooks=False` adapters get a `null` webhook_secret
and the create response omits the webhook URL.

## File filtering (git adapter)

Default-ignored patterns:
```
.git/, node_modules/, dist/, build/, .next/, __pycache__/, .venv/,
venv/, .cache/, coverage/, *.lock, *.lockb, *.log, .DS_Store
```
Plus a per-file size cap of **1 MB** (configurable via dataset
`settings.max_file_bytes`).

`SUPPORTED_EXTENSIONS` widened so a code repo actually indexes:
`.tsx`, `.jsx`, `.toml`, `.mdx`, `.scss`, `.ini`, `.cfg`, `.env`,
`.jsonl` added (`.py`, `.ts`, `.md`, `.json`, `.yaml`, `.go`, `.rs`,
… were already supported).

## Auth

Tokens never live in the database. Two resolution paths:

1. `auth_secret_name` set ⇒ read `os.environ[auth_secret_name]` at
   sync time. Recommended for shared cloud deploys.
2. `auth_secret_name` unset ⇒ the adapter's default. The git adapter
   falls back to `os.environ["GITHUB_TOKEN"]`.

Tokens are injected into the clone URL at sync time and never logged
or persisted.

## Pipeline interaction

No change. `process_queue(..., new_files=...)` is already idempotent
against a list of new file references and supports incremental UMAP
(via `dataset.settings.rerun_umap_on_new_files`). The only delta is
that the working-tree path used by `get_data_from_folder` may now
live under `${GIT_REPOS_PATH:-/var/lib/latentlab/repos}/<dataset_id>/`
instead of a user-mounted folder.

## Storage layout

```
${GIT_REPOS_PATH:-/var/lib/latentlab/repos}/
  <dataset_id>/
    .git/        # git metadata (excluded from indexing)
    <repo files...>
```

Working trees are **ephemeral** — on pod restart the directory may be
empty; the adapter re-runs `ensure_ready()` lazily. No persistent
volume is required for the MVP.

## What this ADR is not doing

- GitHub App installation flow — out of scope; PAT or env-var token
  only.
- Multi-branch tracking from one dataset — pick one ref per dataset.
- Submodule recursion — `git clone --depth=1` without
  `--recurse-submodules`.
- Auto-PR / push-back — strictly read-only.
- LFS objects — skipped (read as small pointer files, ignored by
  1 MB cap even if oversized).
- Implementing http_json / atom_feed / s3_prefix today. Their
  hooks exist; their adapter classes do not yet.

## Test case

A private GitHub repository on its default branch, sync
interval 300 s, webhook configured against the cloud deploy's public
URL, the repository's access token supplied as the dataset's `auth_token`
(stored encrypted at rest; no server-level `GITHUB_TOKEN` is read). Code files (`.py`, `.ts`,
`.tsx`, `.md`) indexed; `node_modules`, `.next`, `dist` excluded.
