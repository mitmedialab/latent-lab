# ADR-056: Per-user + per-call AI / pipeline settings, with minimal RBAC

**Status:** Proposed
**Date:** 2026-05-12
**Builds on:** ADR-053 (tenants), ADR-054 (personal API keys), ADR-055 (agent access)

## Context

Settings that drive the pipeline — AI provider, embedding/chat
models, provider API keys, clustering method, topic mode, image
handling — live in a singleton `system_settings` table (one row,
`id=1`). Three consequences:

1. **One row affects everyone.** If user A flips
   `embedding_model=gpt-4o-mini` on a shared deployment, user B's
   next upload uses it too. Each provider API key in the table is
   visible to whoever has access to that table — i.e. anyone with
   a NextAuth session via `PATCH /system-settings`. This is the
   wrong scoping in any multi-tenant install and the *very* wrong
   scoping for tenant-owned SaaS users (ADR-053).
2. **No per-call override.** An agent can't say "upload this CSV
   with `clustering=hdbscan`" — none of the upload bodies
   (`CSVUploadBody`, `upload_folder`, `create_live_url_dataset`)
   accept a `settings` field, and neither do the corresponding
   MCP tools.
3. **No RBAC.** Every signed-in user can `PATCH /system-settings`,
   which today is the only way to influence pipeline behavior.
   There is no "admin" tier and no notion of deployment-level
   policy distinct from personal preference.

The pipeline already reads from `dataset.settings`
(`processing_server/dataset_processor.py:482`), and on dataset
creation the processor snapshots `system_settings` into
`dataset.settings` (`dataset_processor.py:346-352`). That snapshot
is the right insertion point for per-user and per-call
overrides — we just have to feed it a better source.

## Decision

Introduce minimal RBAC (`user` + `admin` roles) plus a layered
settings resolution model with two distinct paths: one for
upload-time (per-user, can be overridden per-call), one for
query-time (admin-managed deployment policy).

### Roles

Two roles, one column:

- **`user`** (default) — can manage their own `users.settings`,
  can upload, can query their own and public datasets.
- **`admin`** — everything `user` can do, plus `PATCH /system-
  settings`, promote/demote other users, view aggregate
  diagnostics.
  Since ADR-077 also the only role that may publish a dataset
  (and may unpublish anyone's).

Stored as `users.role TEXT NOT NULL DEFAULT 'user'`. No separate
role table; the value space is closed for now. Constants:
`Role.USER`, `Role.ADMIN`.

**Bootstrap.** First-deploy admin is set via
`BOOTSTRAP_ADMIN_EMAIL` env var. When a user with that email
signs in (or is created via the auth flow), they're promoted to
admin automatically. Subsequent admin changes go through a CLI
target (`make user promote email=...` / `make user demote
email=...`) for visibility and audit-friendliness — no
"first signup wins the planet" risk.

### Settings resolution: two scopes, one resolver

**Upload-time resolution** (when a dataset is created):

```
request body / MCP arg                  (per-call, highest)
        ↓ overlays
dataset.settings                        (frozen snapshot from below)
        ↑ snapshotted from
user.settings                           (per-user defaults; new)
        ↑ falls through to
tenant.default_user_settings            (per-tenant defaults; Phase C)
        ↑ falls through to
system.settings                         (admin-managed deployment defaults)
        ↑ falls through to
env vars                                (deploy-level config; existing)
```

**Query-time resolution** (qa-search, summarization, any LLM
call triggered by a query rather than a write):

```
system.settings   (admin-managed; the only tier)
        ↑ falls through to
env vars
```

Query-time deliberately ignores `user.settings` and the dataset
snapshot — admin policy alone drives the cost-bearing AI calls
that any signed-in user can trigger. Two consequences worth
naming:

- **Predictable billing.** Whoever owns the deployment's
  `system_settings.openai_api_key` (or equivalent) pays for every
  `qa-search`. Without this, a viewer querying a public dataset
  would either fail (no key) or silently bill the dataset owner
  (surprise). Either is worse than "admin chose to host this".
- **No per-user A/B at query time.** Acceptable trade-off; the
  upload-time tier is where users want their own knobs (model
  selection, custom keys). Query-time is policy.

If a deployment wants no query-time LLM access at all (e.g. a
private cluster with no OpenAI billing), the admin simply leaves
`system.settings` without a chat key, and `qa-search` returns
a clear "query-time AI not configured" error.

### What lives where

**Per-user (overridable in `user.settings`, used at upload-time only):**
- AI provider names (`chat_provider`, `embedding_provider`,
  `vision_provider`)
- Model names (`chat_model`, `embedding_model`,
  `vision_embedding_model`, `vlm_model`)
- Provider API keys (`openai_api_key`, `azure_openai_api_key`,
  `anthropic_api_key`, `gemini_api_key`, `cohere_api_key`,
  `huggingface_api_token`)
- Pipeline behavior (`topic_mode`, `clustering_method`,
  `hdbscan_min_cluster_size_pct`, `topdown_sample_size`,
  `include_images`, `image_embedding_method`)

**Admin-only (only writable to `system.settings`, used at
upload-time as the bottom tier *and* at query-time as the only
tier):**

Same keys as above. Admins can set any of them as deployment
defaults. Users can override their personal upload-time copy of
any of them; the admin's value still applies to all query-time
calls.

**Global-only (stay in `system_settings`, ignored if present in
`user.settings` or request body):**
- `OCR_PARSING`, `GIT_REPOS_PATH`, `LIVE_SOURCES_PATH`,
  `PROCESSING_SERVER_URL`, `PUBLIC_BASE_URL`,
  `EMBED_FRAME_ANCESTORS`. These are deploy-config, not
  user-preference.

The allowlist + scope categorization lives in
`shared/ai_client/settings_schema.py` as one reviewable file.
The schema is expressed as a **typed Pydantic model** so it
drives validation at every entry point — upload bodies, the
per-user `PATCH` endpoint, and the MCP tool input schemas —
without any of them maintaining their own copy:

```python
# shared/ai_client/settings_schema.py
from typing import Literal, Optional
from pydantic import BaseModel, Field

class PipelineSettings(BaseModel):
    """Typed sub-schema for per-user / per-call pipeline settings.

    All fields optional — omitted keys fall through to the next
    tier in the resolution chain. Unknown keys are rejected
    (extra='forbid'), so a typo on the wire fails loud rather than
    silently no-op'ing.

    Secret fields (API keys) are accepted on write but redacted to
    prefix-only on read by the `/v1/auth/me/settings` GET handler.
    """
    model_config = {"extra": "forbid"}

    # Providers
    chat_provider: Optional[Literal["openai", "azure-openai", "anthropic",
                                     "gemini", "cohere", "ollama"]] = None
    embedding_provider: Optional[Literal["openai", "azure-openai", "gemini",
                                          "cohere", "ollama", "huggingface"]] = None
    vision_provider: Optional[Literal["openai", "ollama"]] = None

    # Models
    chat_model: Optional[str] = None
    embedding_model: Optional[str] = None
    vision_embedding_model: Optional[str] = None
    vlm_model: Optional[str] = None

    # Provider API keys (secret=True; redacted on GET)
    openai_api_key: Optional[str] = Field(default=None, json_schema_extra={"secret": True})
    azure_openai_api_key: Optional[str] = Field(default=None, json_schema_extra={"secret": True})
    anthropic_api_key: Optional[str] = Field(default=None, json_schema_extra={"secret": True})
    gemini_api_key: Optional[str] = Field(default=None, json_schema_extra={"secret": True})
    cohere_api_key: Optional[str] = Field(default=None, json_schema_extra={"secret": True})
    huggingface_api_token: Optional[str] = Field(default=None, json_schema_extra={"secret": True})

    # Pipeline behavior
    topic_mode: Optional[Literal["bottom_up", "top_down"]] = None
    clustering_method: Optional[Literal["kmeans", "hdbscan"]] = None
    hdbscan_min_cluster_size_pct: Optional[float] = Field(default=None, ge=0.001, le=0.5)
    hdbscan_min_samples: Optional[int] = Field(default=None, ge=1, le=1000)
    topdown_sample_size: Optional[int] = Field(default=None, ge=1, le=100)
    include_images: Optional[bool] = None
    image_embedding_method: Optional[Literal["caption", "vision"]] = None
```

The Pydantic model is the canonical schema. Three consumers
generate their wire format from it without duplication:

- **`CSVUploadBody.settings`** (and the equivalents on
  `upload_folder` / `CreateLiveUrlDatasetRequest`) declares
  `settings: Optional[PipelineSettings] = None`. FastAPI's
  OpenAPI generator picks up the nested schema automatically;
  no extra annotation work.
- **`/v1/auth/me/settings` PATCH** validates the request body
  against the same model.
- **MCP tool `inputSchema.properties.settings`** is populated by
  calling `PipelineSettings.model_json_schema()` at tool-list
  time. The LLM sees the typed shape with enums and bounds, gets
  proper autocomplete, and surfaces validation errors with
  field-level paths.

Adding a new setting key is one diff: add the field to the
Pydantic model. All three consumers update automatically. Adding
a setting to the **global-only** list is a separate one-line
addition to a `GLOBAL_ONLY_KEYS` set in the same file — those
keys aren't on `PipelineSettings` at all (they're not user-
overridable by design) and live as a flat dict under
`system_settings`.

### Tenant tier (Phase C, deferred)

When a tenant is set (ADR-053), users created via
`/v1/auth/tenant-exchange` inherit a tenant-managed default
template. The tenant tier sits **between** user and system in
the upload-time chain. Tenant defaults can be overridden by the
user (always — via GUI, API, or MCP), so a tenant admin sets a
recommended baseline and users opt out individually if they
disagree.

Tenant defaults do not affect query-time settings — query-time
is admin-only (deployment level), not tenant-scoped.

### Frozen-at-snapshot semantics (unchanged)

Once a dataset starts processing, its `settings` are immutable
for the duration of that run. If user A uploads and then changes
their `embedding_model`, the in-flight processing keeps the
snapshot. Predictable; no mid-run drift. Same applies to
`system_settings`: an admin rotating the chat-model mid-run
doesn't reshape an active embedding job.

## Consequences

**Pros**
- Multi-tenancy: tenant-owned users each have their own keys,
  models, and pipeline preferences. No one user's
  preference leaks across tenants.
- Per-call agility: an agent can A/B-test models per-dataset
  without touching anyone else's defaults.
- Predictable query-time billing: the admin who hosts the
  deployment also pays for every query-driven LLM call. No
  surprise bills routed at dataset owners.
- Predictability across the board: snapshot semantics for
  uploads, fixed-policy at query-time, no mid-run drift.

**Cons / risks**
- **Provider API keys stored as plaintext** in `users.settings`
  and `system_settings.settings` (same level as today). Same
  trust model: server-side access only, never returned in API
  responses (prefix-only on GET, like personal API keys in
  ADR-054). Encryption at rest is Phase D, separate ADR.
- **Two scopes to keep straight.** Upload-time and query-time
  resolve from different tiers — the per-user setting that you
  see in your UI does NOT change `qa-search` behavior on your
  own datasets. The settings page surfaces this explicitly:
  "Your settings affect new uploads. Query-time AI uses
  deployment defaults set by an admin."
- **First-admin bootstrap dependency on fresh installs.** A new
  deployment (no existing users at migration time) with no
  `BOOTSTRAP_ADMIN_EMAIL` set produces a system where nobody
  can `PATCH /system-settings`. We surface a clear startup
  warning and document the env var prominently. Existing
  deployments are unaffected — the migration auto-promotes
  every pre-migration LatentLab-native user to admin, so the
  ability to write system settings is preserved at deploy
  time and only narrows when an admin explicitly demotes.
- **Schema drift between scopes.** The settings allowlist is
  enforced at validation time; an out-of-band change to one
  scope without updating the other is the failure mode. Mitigated
  by centralizing in `settings_schema.py`.
- **More moving parts to debug.** A misconfigured key now lives
  in one of three places (request / user / system). The
  settings-inspection endpoint surfaces the merged effective
  config so the resolver isn't a black box.

## Phased plan

Each phase ships independently. Phase A is wire-compatible with
both old and new servers; Phase B requires the migration but is
backwards-compatible for users with `settings={}` (falls through
to system as before).

### Phase A — per-call override (≈1.5 days, no DB migration)

Smallest agent-UX win. Lets an agent say "upload this CSV with
these settings" against the deployment as it stands today.

- `shared/ai_client/settings_schema.py` (new): defines
  `PipelineSettings` Pydantic model with explicit typed fields,
  enums for closed value spaces (provider names, modes,
  methods), and bounds (HDBSCAN params, sample sizes). Also
  defines a `GLOBAL_ONLY_KEYS` set for the deploy-config keys
  that stay in `system_settings` and aren't exposed on
  `PipelineSettings` at all.
- `app_server/main.py`: add `settings: Optional[PipelineSettings] = None`
  to `CSVUploadBody` and `CreateLiveUrlDatasetRequest`. For
  `upload_folder` (multipart form), accept the settings as a
  JSON string form field and parse to `PipelineSettings` server-
  side. FastAPI surfaces field-level validation errors
  automatically.
- `processing_server/dataset_processor.py:346-352`: after the
  system-settings snapshot, overlay request-body settings
  (`{**snapshot, **request_settings.model_dump(exclude_none=True)}`).
- MCP: in `server.py`, populate each upload tool's
  `inputSchema.properties.settings` by calling
  `PipelineSettings.model_json_schema()` at tool-list time. The
  LLM sees the typed shape with enums + bounds for autocomplete
  and inline validation. In `client.py`, validate the incoming
  `settings` dict against `PipelineSettings` before POSTing so
  errors surface as MCP tool errors with clear messages, not as
  opaque 422s from FastAPI.
- Tests:
  - `test_pipeline_settings_schema.py` — accepts known keys,
    rejects unknown (`extra=forbid`), rejects out-of-bounds
    values, rejects wrong types. Single Pydantic model, single
    test file — coverage transfers to every consumer.
  - `test_dataset_settings_overlay.py` — `request.settings`
    overlays system-settings snapshot; omitted fields fall
    through; explicit `null` doesn't overwrite (uses
    `exclude_none=True`).
  - `test_mcp_upload_settings.py` — the MCP tool's
    `inputSchema.properties.settings` matches
    `PipelineSettings.model_json_schema()` byte-for-byte.
    Prevents the MCP tool schema drifting away from the
    canonical model.
- Risk: low; purely additive on the wire. Adding a new setting
  key in the future is a one-line diff to `PipelineSettings`.

### Phase B — per-user settings + minimal RBAC (≈5-6 days)

The real multi-tenancy fix, with the auth model upgrade needed
to make it safe.

**B.1 — RBAC plumbing**

- Alembic migration:
  - `users.role TEXT NOT NULL DEFAULT 'user'`.
  - `users.settings JSON NOT NULL DEFAULT '{}'`.
  - **One-time backfill:** promote every existing user with
    `tenant_id IS NULL` to `'admin'`. Tenant users (SaaS
    partner accounts created via ADR-053's
    `/v1/auth/tenant-exchange`) stay as `'user'` — they're
    end-users of a SaaS install, not deployment operators.
  - Loose-start, tighten-later: post-migration, the deployment
    has admin-everyone semantics for any LatentLab-native
    user — same effective behavior as today's "any signed-in
    user can `PATCH /system-settings`." Admins are then
    *opt-out* via `make user demote email=...` for any
    deployments that want to tighten the policy.
  - **New users created after migration default to `'user'`.**
    The promotion only applies to pre-migration accounts. So
    a fresh install (no existing users at migration time)
    requires either `BOOTSTRAP_ADMIN_EMAIL` to be set or
    the first user to be promoted via the CLI before any
    admin operations can happen.
  - Idempotent across re-runs.
- `shared/auth/roles.py`: enum + dependency helper
  `require_admin(user: User = Depends(get_current_user))` for
  FastAPI route guards.
- `BOOTSTRAP_ADMIN_EMAIL` env var. Auth flow checks this on
  user creation / first sign-in and auto-promotes.
- Makefile: `make user promote email=...`,
  `make user demote email=...`, `make user list`. Same
  `cloud=1` flag pattern as `make tenant`.
- `PATCH /system-settings` gains `Depends(require_admin)`.
  Currently any-signed-in user; will 403 for non-admins after
  this lands. Communicate in release notes.

**B.2 — User-settings endpoints + resolver**

- `shared/ai_client/settings.py`:
  - Keep `get_system_settings()` (the cache-fix-target, still
    needed for the bottom tier).
  - Add `get_user_settings(user)` — 30s TTL cache keyed by user id.
  - Add `get_effective_settings_for_upload(user)`: returns
    `{**env_defaults, **system, **user}` with allowlist
    filtering (drops `global_only` keys from the user tier).
  - Add `get_query_time_settings()`: returns
    `{**env_defaults, **system}`. No user tier.
- New endpoints in `app_server/api/v1/auth/`:
  - `GET /v1/auth/me/settings` — returns merged effective
    upload-time config with secret-flagged values redacted to
    prefix only (mirroring ADR-054's API-key prefix display).
  - `PATCH /v1/auth/me/settings` — validates + persists.
    Setting a value to `null` deletes it from the user tier.
- `dataset_processor.py:346-352`: replace the
  `get_pipeline_settings()` call with
  `get_effective_settings_for_upload(dataset.owner)`, then
  overlay request settings (Phase A).
- Query-time call sites (`qa-search`, summarization, anything
  that emits an LLM call outside dataset processing) switch
  from `get_system_settings()` to `get_query_time_settings()` —
  same call mostly, but the name documents the intent and
  future-proofs the helper signature.

**B.3 — UI repoint**

- `client/src/components/AISettingsModal/index.tsx`: repoint
  from `/system-settings` to `/v1/auth/me/settings`.
- Render a banner: *"Your settings apply to new uploads.
  Query-time AI (search, summarization) uses deployment
  defaults set by an admin."*
- Render an "Inherited from system defaults" indicator for
  every key the user has not personally set.
- Admin-only section: if `current_user.role == "admin"`,
  show a secondary panel that targets `/system-settings`
  for managing the deployment-default + query-time tier.
  Non-admins don't see this panel.

**B.4 — Tests**

- `test_user_role_migration.py` — column added, default `'user'`,
  pre-migration non-tenant users promoted to admin,
  pre-migration tenant users (tenant_id IS NOT NULL) stay
  as user, post-migration new users default to user.
- `test_user_settings_endpoints.py` — auth (cookie or API key),
  secret redaction, validation, `null`-deletes-key semantics.
- `test_effective_settings_resolver.py` — upload-time precedence
  chain, query-time tier isolation, allowlist filtering of
  global-only keys at every tier.
- `test_user_settings_isolation.py` — user A's PATCH doesn't
  affect user B's resolution.
- `test_system_settings_admin_only.py` — non-admin PATCH returns
  403; admin PATCH succeeds.
- `test_qa_search_uses_admin_settings.py` — user A's `qa-search`
  on a public dataset uses the admin's API key, not user A's,
  not the dataset owner's snapshot.

Risk: medium. Touches DB schema, auth model, two settings
resolution paths, UI. Migration is reversible (default values
for both new columns). The migration's auto-promote-all
backfill means existing deployments retain today's any-user-
can-`PATCH-/system-settings` behavior post-deploy — no broken
flows on day one. Tightening is opt-out via
`make user demote`, which surfaces in release notes as the
recommended hardening step.

### Phase C — tenant tier (deferred, ≈3 days)

Build on Phase B once the per-user pattern is proven.

- `tenants.default_user_settings JSON DEFAULT '{}'`.
- Tenant admins can set this via a new
  `PATCH /tenants/{slug}/settings` endpoint (requires the
  tenant's signing secret, same as other tenant endpoints).
- Resolver inserts tenant tier between user and system in
  upload-time chain (`user > tenant > system`). User always
  wins; tenant is a default-template, not a policy override.
- Query-time still admin-only — tenant tier is upload-time
  only, by design.
- New users created via `/v1/auth/tenant-exchange` (ADR-053)
  start with `users.settings = {}` (so they inherit the live
  tenant defaults at runtime, not a frozen snapshot at
  creation).

### Phase D — encryption at rest (deferred, ≈2 days)

Encrypt secret-flagged keys in `users.settings`,
`tenants.default_user_settings`, and `system_settings.settings`
with a deploy-level Fernet key. Also retrofits
`tenants.signing_secret` and `tenants.jwt_private_key`.
Separate ADR; involves a key-rotation story.

## Resolved open questions

1. **~~Admin role.~~** Two roles, `user` + `admin`, stored on the
   user row. Admins manage `system_settings`. Bootstrap via
   `BOOTSTRAP_ADMIN_EMAIL` + Makefile CLI for ongoing changes.
   *(Folded into Phase B.)*
2. **~~Tenant precedence.~~** User always wins. Tenant defaults
   sit between user and system in the upload-time chain. Tenant
   doesn't apply to query-time. *(Captured in Phase C.)*
3. **~~Query-time scope.~~** Uses `system_settings` only
   (admin-managed deployment policy). User-tier and dataset
   snapshot are ignored at query-time. Documented in the
   AISettingsModal banner so users know which tier affects
   what. *(Folded into Phase B.)*

## Still open / explicit non-goals

- **No fine-grained RBAC beyond admin/user.** No team roles, no
  dataset ACLs, no read-only admins. A future ADR can expand
  this if needed; for now two roles is enough to solve the
  query-time + system-settings problem.
- **No per-user API key encryption.** Same trust as today's
  `system_settings`. Phase D, separate ADR.
- **No multi-admin precedence puzzle.** Multiple admins share
  one `system_settings` row; whoever writes last wins.
  Editorial: "human problem, not a software problem."
- **No automatic admin nomination for users created after
  migration.** Pre-migration users are auto-promoted (loose
  start). Post-migration, promoting new users to admin is an
  explicit operator action via the Makefile or
  `BOOTSTRAP_ADMIN_EMAIL`. A fresh install with no env var
  and no users yet yells loudly at startup rather than
  silently anointing whoever signs up first.

## References

- `shared/database/database.py:335-343` —
  current `SystemSettings` schema
- `shared/database/models/auth.py` —
  `User` model (gains `role` and `settings` in Phase B)
- `shared/ai_client/settings.py` — global
  settings reader; gains user-aware variant in Phase B
- `processing_server/dataset_processor.py:346-352` —
  snapshot insertion point
- `app_server/main.py:4148-4209` —
  `PATCH /system-settings` (gains `require_admin` in Phase B)
- `app_server/main.py:2569-2607` —
  `POST /dataset/{id}/qa-search`, the primary query-time AI
  call site to retarget at `get_query_time_settings()`

