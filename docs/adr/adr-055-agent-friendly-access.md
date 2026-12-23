# ADR-055: Agent-friendly access (MCP server, device-code auth, OpenAPI manifest)

**Status:** Accepted
**Date:** 2026-05-03
**Builds on:** ADR-053 (tenants + iframe SSO), ADR-054 (personal API keys)
**Phase:** 1.5 of the programmatic-API-access plan

## Context

ADR-054 made every protected endpoint reachable via a personal
API key. That unblocks scripts and CI integrations, but it doesn't
yet make LatentLab usable by an LLM agent (Claude Desktop, Claude
Code, Cline, the API SDK with managed agents, …) given just a
deployment URL.

The blockers, walking through "Claude, upload this CSV to
`latentlab.example.com`":

1. **Auth bootstrap.** `/account` requires a browser session.
   The agent has to tell the user "go log in, click these buttons,
   paste the key back." Five manual steps every time.
2. **Discoverability.** No `.well-known/` manifest, no `/api`
   index, no published OpenAPI URL convention. Agent has to guess
   paths.
3. **Spec quality.** FastAPI auto-generates `/openapi.json` but
   most endpoints have no `summary=` / `description=` /
   `examples=` annotations, so a spec-reading agent sees parameter
   names without semantics.
4. **Tool ergonomics.** Even with a good spec, an LLM has to
   stitch together "upload, then poll dataset.status until
   complete, then return /app/dataset/{slug}". Each agent
   re-implements this from scratch.

## Decision

Three additive surfaces; each useful on its own:

### 1. Device-code auth flow (the auth-bootstrap unlock)

OAuth-style device authorization, like ``gh auth login``:

```
agent → POST /v1/auth/device/start
      ← { device_code, user_code: "ABCD-1234",
          verification_url: "https://.../device",
          expires_in: 900, interval: 5 }
agent prints: "Open https://.../device and enter ABCD-1234"

user opens URL in browser → enters user_code → clicks "Approve"
                          → server mints an API key for that user
                          → server stashes plaintext on the device
                            row so the next poll can return it once

agent polls every {interval}s:
agent → POST /v1/auth/device/poll  body: { device_code }
      ← { status: "pending" }                       (not yet)
      ← { status: "approved", api_key: "lk_live_…" } (one-shot)
      ← { status: "expired" | "denied" }
```

After the agent receives the key on a successful poll, the server
clears the stored plaintext and marks the device-code row consumed.
The agent persists the API key locally and uses it as a normal
``Authorization: Bearer lk_live_…`` from then on.

One-time setup, then ergonomic forever. **No more "five-step paste
dance."**

### 2. MCP server (`latentlab.mcp`, in the `python/` package)

A first-class [Model Context Protocol](https://modelcontextprotocol.io/)
server bundled with the repo. Any MCP-aware agent installs it once
and gets typed tools for the most common operations:

| Tool | What it does |
|---|---|
| `latentlab_login` | Runs the device-code flow, persists the API key. |
| `latentlab_list_datasets` | Lists the user's datasets. |
| `latentlab_get_dataset` | Gets one by id or slug, including status. |
| `latentlab_upload_csv` | Uploads a CSV from a local path or string. |
| `latentlab_create_live_url_dataset` | Creates a git-source dataset. |
| `latentlab_search` | Semantic search across a dataset. |
| `latentlab_wait_for_processing` | Polls until status=complete; convenience wrapper. |
| `latentlab_dataset_url` | Returns the human-facing URL for a dataset slug. |

Tools bundle multi-step operations the LLM would otherwise have
to orchestrate. Distributed as a small Python package; runs as a
stdio server (the standard transport Claude Desktop / Claude Code
expect) and configurable via `LATENTLAB_API_URL` env var.

### 3. Discovery: `/api` index + OpenAPI quality + agent quickstart

Three lightweight additions a non-MCP agent can use to bootstrap
itself just from the deployment URL:

- **`GET /api`** returns a small JSON catalog: name, version,
  OpenAPI URL, auth scheme, device-code bootstrap URL, doc links,
  most-used operation summaries.
- **`GET /api/openapi.json`** (already exists by default in
  FastAPI) gets a quality pass: `summary=`, `description=`, and
  `responses=` annotations on the endpoints an agent is most likely
  to call (datasets CRUD, upload-csv, search, dataset/{id}/settings,
  the new device-code routes).
- **`docs/agent-quickstart.md`** — written *for* an LLM, not a
  human. Imperative recipes ("you are an agent, the user wants X,
  call these endpoints in this order, here's how to interpret each
  response").

## Schema

One new table for the device-code flow. Migration `f7b8c9d0e1f2`,
idempotent.

```sql
device_codes (
    id            integer primary key,
    device_code   varchar(64) unique not null,    -- opaque secret given to agent
    user_code     varchar(16) unique not null,    -- short human code, ABCD-1234
    status        varchar(16) not null,            -- pending / approved / denied / expired / consumed
    user_id       integer null references users(id) on delete set null,
                                                   -- set on approve
    api_key_id    integer null references api_keys(id) on delete set null,
                                                   -- set on approve, references the minted key
    api_key_plain varchar(64) null,                -- plaintext key, ONLY between approve and next poll
    created_at    timestamp not null default now(),
    expires_at    timestamp not null,
    approved_at   timestamp null,
    consumed_at   timestamp null,                  -- set when /poll returns the key
    last_polled_at timestamp null
);
create index ix_device_codes_user_code on device_codes (user_code);
create index ix_device_codes_status on device_codes (status, expires_at);
```

The `api_key_plain` column is the only deviation from "hash only at
rest" in the API key story. It lives on disk for at most ~15 minutes
and is wiped the first time the agent polls successfully. A
periodic sweep deletes expired/consumed rows. The trade-off
(short-lived plaintext storage in exchange for a usable bootstrap)
is worth it.

## Endpoints

```
POST /v1/auth/device/start
   public, no auth.
   body: { client_name?: string }     — optional human label
   200:  { device_code, user_code, verification_url, expires_in, interval }

POST /v1/auth/device/poll
   public, no auth.
   body: { device_code }
   200:  { status: "pending" | "approved" | "denied" | "expired", api_key?: "..." }

POST /v1/auth/device/approve
   session-cookie auth (the user must be logged in via the browser).
   body: { user_code, api_key_name?: string, expires_in_days?: int }
   200:  { device_code_id, api_key_id }

GET  /v1/auth/device/info
   session-cookie auth. Used by the /device page to look up what
   "Approve LatentLab CLI access?" actually means.
   query: ?user_code=ABCD-1234
   200:  { client_name, requested_at, expires_at }

GET  /api
   public, no auth. Lightweight discovery manifest.
   200:  { name, version, openapi_url, docs_url, auth: {...},
           operations: { upload_csv: {...}, ... } }
```

## Frontend

A new `/device` page (Next.js) where the user lands after the agent
prints the verification URL:

- Shows a code-entry form (or auto-fills from `?user_code=…`).
- On submit, fetches `GET /v1/auth/device/info` to display the client
  name and a "Approve LatentLab CLI access for *<your email>*"
  panel.
- Big "Approve" button → `POST /v1/auth/device/approve` →
  success page with "you can close this tab."

Same session-cookie auth as the rest of the app; if the user isn't
signed in we redirect them to `/login?next=/device?user_code=…`.

## Python package layout

The MCP server ships as a submodule of the `latentlab` PyPI package,
matching the Anthropic / OpenAI single-distribution-with-submodules
pattern. The top-level namespace is reserved for a forthcoming sync
REST SDK (`from latentlab import Client`); v0.2.0 only exposes the
MCP submodule.

```
python/
  pyproject.toml                  # latentlab package
  README.md                       # install/usage
  src/latentlab/
    __init__.py                   # exposes __version__; SDK lands here
    mcp/
      __init__.py
      __main__.py                 # `python -m latentlab.mcp` entry
      server.py                   # MCP stdio server bootstrap + tool registry
      client.py                   # thin REST client used by tools
      storage.py                  # local key persistence (~/.config/latentlab/credentials.json)
      settings_schema.py          # per-call pipeline-settings overrides (ADR-056)
```

Distributed via the `mcp` Python SDK (already MIT-licensed and
maintained by Anthropic). Users install with `pip install latentlab`
and configure their MCP-aware agent:

```jsonc
// ~/.claude/mcp.json (Claude Code) or Claude Desktop equivalent
{
  "mcpServers": {
    "latentlab": {
      "command": "python",
      "args": ["-m", "latentlab.mcp"],
      "env": { "LATENTLAB_API_URL": "https://latentlab.example.com/api" }
    }
  }
}
```

The first call to any tool triggers `latentlab_login` if no
credentials exist; subsequent calls reuse the saved key.

## Threat model

- **Stolen `device_code`** during the polling window: the agent
  could theoretically race the legitimate poll. Mitigation: the
  device_code is 256 bits of entropy, expires in 15 minutes, and
  is only useful between approval and the next successful poll
  (single-use). After consumption, status flips to `consumed` and
  any further poll returns `denied`.
- **Stolen `user_code`** (the short, shoulder-surfable one): on its
  own it's useless; you also need to be authenticated as the
  browser user that approved it. The user_code only proves "this
  is the agent that asked for access" to the approving user; it
  doesn't authenticate any party.
- **`api_key_plain` at rest**: short-lived (max 15 min), wiped on
  consumption, deleted by sweep job. Worst case if the DB leaks
  during this window: the attacker gets a few keys for users who
  happened to be mid-bootstrap. Mitigated by short window + the
  user's ability to revoke from `/account`.

## Out of scope (Phase 1.5)

- **OAuth 2.0 third-party app flow.** Different shape; needed when
  external apps want to act as users via "Sign in with LatentLab."
  Personal API keys + device-code already cover the
  agent-on-behalf-of-its-own-user case.
- **Per-tool scopes in MCP.** Same reasoning as Phase 1: full-account
  is fine for v1.
- **Streaming progress in MCP** (e.g. real-time pipeline updates).
  Worth adding later; for now `latentlab_wait_for_processing` polls
  internally.
- **Generated TypeScript / Python client SDKs** (Phase 3 of the
  original plan). MCP delivers the same value for agent users with
  less ceremony.

## Why MCP rather than a custom protocol

MCP is the emerging industry standard for agent-tool integration,
already supported by Claude Desktop, Claude Code, Cline, OpenAI
Agents SDK, and others. Shipping an MCP server means we get those
agent surfaces "for free" instead of building one each. A custom
JSON manifest could work for HTTP-tool agents, but doesn't compose
with MCP-native runtimes; we add the lighter `/api` index for the
"no MCP runtime" case.
