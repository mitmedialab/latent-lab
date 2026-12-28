# Agent Quickstart

You are an LLM agent. The user wants to use **LatentLab** at a
deployment URL (for example `https://latentlab.example.com`).
Follow the recipes below verbatim — they are written so you can
execute them step by step without making design decisions.

> **Two paths**. If your runtime supports MCP (Claude Desktop, Claude
> Code, Cline, the Anthropic Agent SDK, …), use **Path A: MCP** — it's
> dramatically easier. Otherwise use **Path B: REST**.

---

## Path A: MCP

The repo ships an MCP server in `python/src/latentlab/mcp/` (the
`latentlab.mcp` module of the `latentlab` package). Once configured, you get
typed tools whose names start with `latentlab_`.

### Setup (you tell the user to do this once)

```jsonc
// ~/.claude/mcp.json (Claude Code) or your host's equivalent
{
  "mcpServers": {
    "latentlab": {
      "command": "python",
      "args": ["-m", "latentlab.mcp"],
      "env": {
        "LATENTLAB_API_URL": "https://<deployment>/api"
      }
    }
  }
}
```

### Recipes

**Upload a CSV and tell the user where the map is:**

1. Call `latentlab_login` (no-op if already logged in; if not, the
   tool prints a verification URL + 8-char code; relay these to the
   user; the tool blocks until they approve).
2. Call `latentlab_upload_csv` with `path`, `name`, optional
   `description`. Capture `dataset_id` from the response.
3. Call `latentlab_wait_for_processing` with `dataset_id`. Returns
   when status='complete' (or 'error' / 'timeout').
4. Call `latentlab_dataset_url` with `dataset_id`. Tell the user:
   *"Your map is at <url>"*.

**Search inside a user's map:**

1. `latentlab_login`
2. `latentlab_list_datasets` → pick the right `dataset_id` (or ask
   the user if multiple match).
3. `latentlab_search` with `dataset_id`, `query`, optional `k`.

**Mirror a GitHub repo as a live folder:**

1. `latentlab_login`
2. `latentlab_create_live_url_dataset` with `name`, `source_url`
   (https://github.com/...), `source_ref` (branch),
   `source_type='git'`. For a private repository pass the user's own
   access token as `auth_token`; it is stored encrypted on the dataset,
   and the deployment reads no server-wide `GITHUB_TOKEN`.
3. `latentlab_wait_for_processing` for the initial clone.
4. `latentlab_dataset_url` for the human URL.

---

## Path B: REST (no MCP runtime)

Direct HTTP. Authenticate every call with
`Authorization: Bearer lk_live_…`.

### Step 0 — discover

```
GET https://<deployment>/api/
```

Returns a manifest with the auth scheme, device-code bootstrap
endpoints, OpenAPI URL, and a catalogue of common operations. **Read
this once at the start of the session** so you don't hardcode paths.

### Step 1 — get a key (device-code flow)

```
POST https://<deployment>/api/v1/auth/device/start
content-type: application/json
{ "client_name": "<your agent's display name>" }

→ 200 { "device_code": "...", "user_code": "ABCD-1234",
        "verification_url": "https://<deployment>/device",
        "expires_in": 900, "interval": 5 }
```

Tell the user **literally**:

> *"Please open `<verification_url>` in your browser, sign in if
> prompted, and enter the code `ABCD-1234`."*

Then poll every `interval` seconds:

```
POST https://<deployment>/api/v1/auth/device/poll
{ "device_code": "..." }

→ { "status": "pending" }                      ← keep polling
→ { "status": "approved", "api_key": "lk_live_..." }   ← save it!
→ { "status": "expired" | "denied" }           ← start over
```

When you get `approved`, **the `api_key` is shown once**. Persist it
in the user's secret store; reuse it for all future calls. If you
get `expired`/`denied`, restart at `/device/start`.

### Step 2 — call any endpoint

Send `Authorization: Bearer <api_key>`. The full route catalogue is
at `GET /api/openapi.json`. The most-used ones:

| What | Method | Path |
|---|---|---|
| Who am I | GET | `/api/v1/auth/me` |
| List datasets | GET | `/api/dataset` |
| Get one dataset (poll status) | GET | `/api/dataset/{id}` |
| Upload CSV | POST | `/api/upload/sheet` (multipart: `file`, `name`) |
| Upload folder of files | POST | `/api/upload/folder` (multipart) |
| Live URL dataset (git) | POST | `/api/create-live-url-dataset` |
| Update settings | PATCH | `/api/dataset/{id}/settings` |
| Reprocess | POST | `/api/dataset/{id}/reprocess` |
| Search | GET | `/api/dataset/{id}/search?query=…` (places the query in the map; `/api/v2/dataset/{id}/search?query=…&k=…` returns the nearest items on a v2 dataset) |

### Step 3 — wait for processing

After uploading, **poll** `GET /api/dataset/{id}` every 5 seconds
and read the `status` field:

| status | meaning | what to do |
|---|---|---|
| `pending` | queued | wait |
| `processing` / `updating` | actively running | wait |
| `complete` | ready to query | proceed |
| `error` | something failed | tell the user; suggest reprocess |

Don't search before status is `complete` — embeddings may not be in
place.

### Step 4 — give the user a viewable URL

The dataset row contains a `slug`. The human-facing map is at:

```
https://<deployment>/app/dataset/<slug>
```

Always include this URL in your final message so the user can open
their map.

---

## Conventions you should follow

- **Don't ask the user for credentials.** Use the device-code flow;
  let them log in via browser.
- **Never paste an API key into chat output.** It's a secret. The
  user typed/saved it once during the device flow; reference it by
  name (e.g. "your saved LatentLab key") in messages.
- **Always poll status before querying.** Trying to search a still-
  processing dataset returns partial / empty results.
- **Always end with a viewable URL.** Users want to see their map,
  not a JSON blob.
- **Mention rate limits and key expiry only if you hit them.** Keys
  default to 365-day expiry; if a call returns 401 with "expired",
  re-run the device-code flow.

---

## Reference

- ADR-054 — personal API keys (storage, hashing, lifecycle)
- ADR-055 — agent-friendly access (this doc, MCP server, device flow)
- `docs/spec-api-keys.md` — human-facing API key guide with curl /
  Python / Node examples
