# Programmatic API Access (Personal API Keys)

Implements ADR-054. Lets a LatentLab user drive **every** existing
protected endpoint from a script — create datasets, upload CSV /
folder / Algorithmic Mirror content, toggle settings, run searches,
manage live folders, kick off reprocessing — without touching a
browser.

> Host used in the examples: `https://latentlab.example.com`.
> Substitute your own host. **Note** FastAPI lives behind nginx at the
> `/api/` prefix: `https://<host>/api/v1/...` reaches the FastAPI route
> `/v1/...`.

---

## 1. Get a key

1. Sign in at `https://latentlab.example.com/login`.
2. Visit `/account` → **API keys** → **New key**.
3. Pick a name (e.g. `production scripts`) and an expiry (default
   365 days; uncheck "never expires" only if you need it).
4. The full key — `lk_live_<32 hex chars>` — is shown **once**. Copy
   it into your secret manager. After you close the banner, only the
   prefix (`lk_live_a1b2c3d4`) is visible.

If you lose a key, revoke it from the same page and mint a new one.

---

## 2. Authenticate every request

Send `Authorization: Bearer <key>`:

```bash
curl https://latentlab.example.com/api/v1/auth/me \
  -H "Authorization: Bearer lk_live_$YOUR_KEY"
```

Response:

```json
{ "id": 17, "email": "you@example.com", "username": null, ... }
```

A 401 means: bad key, revoked key, or expired key. Generate a new
one (or check expiry) and try again.

---

## 3. What endpoints are accessible?

**Every** protected route on the FastAPI app server. The auth
dependency that recognised a NextAuth session cookie now also
recognises a Bearer API key — endpoints don't care which.

A non-exhaustive map of common operations:

| Capability | Method | Path |
|---|---|---|
| Account info | `GET` | `/v1/auth/me` |
| Update profile | `PATCH` | `/v1/auth/me` |
| List datasets | `GET` | `/datasets` |
| Get dataset | `GET` | `/datasets/{id}` |
| Upload CSV | `POST` | `/upload-csv` (multipart) |
| Upload folder | `POST` | `/upload-files` (multipart) |
| Live URL dataset (git source) | `POST` | `/create-live-url-dataset` |
| Toggle dataset settings | `PATCH` | `/dataset/{id}/settings` |
| Reprocess dataset | `POST` | `/dataset/{id}/reprocess` |
| Search | `POST` | `/search` |
| Algorithmic mirror upload | `POST` | (existing social-media endpoints) |
| Delete dataset | `DELETE` | `/datasets/{id}` |
| Manage YOUR keys | `POST/GET/DELETE` | `/v1/auth/api-keys[…]` (cookie-only — see §6) |

The OpenAPI document at `/api/openapi.json` is the source of truth
once Phase 3 of the API-access plan ships.

---

## 4. Examples

### Python — upload a CSV

```python
import os, requests

BASE = "https://latentlab.example.com/api"
KEY = os.environ["LATENTLAB_API_KEY"]
HEADERS = {"Authorization": f"Bearer {KEY}"}

with open("posts.csv", "rb") as f:
    r = requests.post(
        f"{BASE}/upload-csv",
        headers=HEADERS,
        files={"file": ("posts.csv", f, "text/csv")},
        data={"name": "April posts", "description": "Reddit Q1"},
        timeout=300,
    )
r.raise_for_status()
print(r.json())   # { "dataset_id": 42, ... }
```

### Node — list datasets

```ts
const KEY = process.env.LATENTLAB_API_KEY!;
const BASE = "https://latentlab.example.com/api";
const r = await fetch(`${BASE}/datasets`, {
    headers: { Authorization: `Bearer ${KEY}` },
});
const datasets = await r.json();
```

### curl — toggle clustering method

```bash
curl -X PATCH "$BASE/dataset/42/settings" \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  -d '{"clustering_method":"hdbscan","topic_mode":"top_down"}'
```

### Python — create a live URL dataset (git source)

```python
r = requests.post(
    f"{BASE}/create-live-url-dataset",
    headers={**HEADERS, "Content-Type": "application/json"},
    json={
        "name": "latent-lab main branch",
        "source_type": "git",
        "source_url": "https://github.com/mitmedialab/latent-lab.git",
        "source_ref": "main",
        "auth_token": "ghp_…",  # encrypted at rest server-side
        "sync_interval_seconds": 300,
        "public": False,
    },
    timeout=30,
)
r.raise_for_status()
```

---

## 5. Defaults and behaviour

| Setting | Default | Notes |
|---|---|---|
| Permissions | full account | One key = full access. Fine-grained scopes are deferred to Phase 1.5; ADR-054 §"Out of scope". |
| Expiry | 365 days | Configurable at create time; uncheck for "never expires". |
| Rate limit | none (shared deploy capacity) | Add when needed; not in v1. |
| Storage | hashed (SHA-256) | Server stores prefix + hash, not the full key. |
| Audit | `last_used_at` (write-coalesced) | Updated at most once per minute per key. |

---

## 6. Security boundary on key management

The three management endpoints under `/v1/auth/api-keys` —
`POST`, `GET`, `DELETE` — **require a NextAuth session cookie**.
You cannot use one API key to mint or revoke another. Two reasons:

1. **Lateral-movement containment.** A stolen key shouldn't be able
   to grow itself into more keys.
2. **Recursive lockout protection.** Revoking the wrong key
   shouldn't kill a script's ability to revoke other keys.

Trying to call these endpoints with an API key returns
`403 Forbidden`. Use a browser, sign in, and visit `/account`.

Everything *else* (datasets, uploads, search, settings, etc.) is
fair game from an API key.

---

## 7. Operational notes

- **Rotating a key**: revoke the old one in `/account`; the next
  request using it 401s. Issue a new one and update your secret
  manager.
- **Expiry**: keys past `expires_at` 401 silently. The list view
  shows `expired` status so you can mint a replacement before they
  go stale.
- **Reading the prefix in logs**: nginx + FastAPI both see the full
  key. We log only the prefix when the key is identified, so an
  ops grep for `lk_live_a1b2c3d4` finds activity for one specific
  key without exposing the secret.
- **Compromise response**: revoke immediately; the soft-delete
  takes effect on the next auth attempt (no caching).

---

## 8. Future phases (deferred)

- **Phase 2 — Tenant-acts-as-user.** Lets a tenant
  drive these same endpoints on behalf of one of their users using
  their existing HMAC signature plus an `X-Tenant-Acts-As` header.
  No personal key needed.
- **Phase 3 — OpenAPI spec + generated clients.** Publishes
  `/api/openapi.json` and ships generated Python + TypeScript
  client packages.
- **Fine-grained scopes**, **rate limiting**, **test-mode keys**,
  **OAuth 2.0** — all explicitly out of scope for Phase 1.
  See ADR-054 §"Out of scope" for rationale and the order they'd
  land if/when needed.
