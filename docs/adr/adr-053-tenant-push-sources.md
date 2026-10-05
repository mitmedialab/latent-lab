# ADR-053: Tenant push-mode sources with provided embeddings and iframe SSO

**Status:** Accepted
**Date:** 2026-04-30
**Supersedes:** none
**Builds on:** ADR-050 (URL-based live folder sync — extensible source adapters)

## Context

ADR-050 introduced `LiveSourceAdapter` — a registry of pull-mode source
types (today: `git`) that materialise files into a working tree and let
the existing live-folder pipeline reflect upstream changes. That model
fits sources that LatentLab can poll on its own.

A second class of integration is now in scope: an external
application — a SaaS partner — that runs its own user database and wants to:

1. **Push** batches of pre-embedded items into LatentLab on a
   recurring cadence (e.g. hourly), one batch per partner user.
2. Have **one independent LatentLab user account per partner user**, so
   each partner user only sees their own map.
3. Embed LatentLab as an iframe in the partner's web app, with the user
   already authenticated (no separate LatentLab login).

The push semantics, the multi-tenant identity model, and the iframe
SSO requirement are not specific to one partner — any SaaS partner
that wants to drive LatentLab as an embedding/visualisation surface
on top of their own user base will need the same shapes.

## Decision

Three additive concepts, each layered on top of work that already
exists; none of them require touching the local-folder, git-source,
or processing pipeline code paths in any structural way.

### 1. `Tenant` is a first-class entity

A `Tenant` row holds the cryptographic material for an integrating
SaaS partner. It owns:

| field | purpose |
|---|---|
| `slug` | URL-safe identifier (`acme`) used in routes and JWT `iss` |
| `hmac_secret` | symmetric secret for backend-to-backend HMAC on push endpoints |
| `jwt_public_key` | RS256 PEM-encoded public key; the partner holds the private key |
| `name` | human-readable label |

`User` rows gain `tenant_id` (FK) and `tenant_external_id`. Together
those uniquely identify "which partner user is this LatentLab user."
Both are nullable: existing self-served users have `tenant_id IS
NULL`. A unique index on `(tenant_id, tenant_external_id)` prevents
duplicate provisioning.

### 2. Push-mode source adapters

`LiveSourceAdapter` (declared in `shared/live_sources.py`) grows three
optional methods, all with sensible defaults so the existing git
adapter is untouched:

```python
async def materialize_items(self, item_ids: list[str]) -> list[LiveSourceItem]
def accepts_push(self) -> bool                          # default: False
async def ingest_batch(self, payload: dict) -> str      # raises if !accepts_push
```

`LiveSourceItem` is the canonical shape any adapter resolves to:

```python
@dataclass
class LiveSourceItem:
    id: str                          # stable identity (dedupKey for push sources, abs path for git)
    title: str
    text: str
    link: Optional[str]
    image: Optional[str]
    embedding: Optional[list[float]] # None ⇒ pipeline embeds in step 5
    metadata: dict                   # date, group, source-specific
    deleted: bool = False            # ⇒ deletion in the change set
```

`LiveSourceSpec` adds two flags so the registry advertises adapter
capabilities:

| flag | meaning |
|---|---|
| `provides_embeddings` | every emitted item already has `.embedding` set; pipeline step 5 short-circuits |
| `is_multi_tenant` | dataset must belong to a Tenant; UI hides this source type from non-tenant users |

### 3. Iframe SSO via tenant token exchange

LatentLab already runs NextAuth.js with HS256 JWTs signed by
`AUTH_SECRET`; FastAPI verifies those tokens via `verify_next_auth_jwt`
on every protected endpoint. **We do not rebuild that.**

Instead, one new endpoint mediates between the partner's auth and
LatentLab's:

```
POST /v1/auth/tenant-exchange
  body: { tenant_slug, tenant_jwt }
  ↓
  1. Look up Tenant by slug
  2. Verify tenant_jwt signature with Tenant.jwt_public_key (RS256)
  3. Validate claims: aud="latentlab", iss=tenant_slug, exp not in past
  4. Read sub = tenant_external_user_id
  5. Auto-provision User if (tenant_id, tenant_external_user_id) doesn't exist
  6. Mint a NextAuth-compatible JWT (HS256, AUTH_SECRET, same shape as login)
  7. Return { jwt, user }
```

`/embed` is a Next.js route that accepts `POST { tenant_slug,
tenant_jwt }` form-encoded (so the JWT never lives in a URL or HTTP
log), calls `signIn('tenant', ...)` against a new NextAuth Credentials
provider that delegates to the FastAPI exchange endpoint, then
redirects into `/app`. From that point forward, `verify_next_auth_jwt`
treats the user identically to a credentials-logged-in user.

CSP `frame-ancestors` is set per-route: `/embed`, `/app/*` allow the
tenant's configured origins. Other routes deny framing.

## Why RS256 (asymmetric) for tenant→LatentLab JWTs

The HMAC secret used for backend ingest is symmetric — the partner's backend
holds it, LatentLab's DB holds it, both sign/verify with the same key.
That's fine: the API call is server-to-server over TLS, the value
never leaves either trust boundary, and a stolen key affects only
that one tenant.

The iframe SSO JWT travels through the user's browser, which is a
softer boundary. RS256 means LatentLab only stores the *public* half
of the keypair. A compromise of LatentLab's DB does not let an
attacker forge tenant tokens; only the partner's private key can do that.
Worth the small added complexity.

## Why dedup-by-`dedupKey`, not Convex `_id`

The partner's payload includes `_id` (Convex row id, regenerated on edit)
and `dedupKey` (e.g. `"reddit:t3_aaaa"` — stable across edits to
the same source post). The adapter maps `dedupKey → Object.identifier`.
A re-push with the same `dedupKey` is a *modify*, not a new item.
This shape generalises: every push adapter declares a stable identity
key for its source.

## Why strict embedding-model lock

A dataset is implicitly defined by the vector space its objects live
in. Mixing `embed-v4.0` (1024d) and `text-embedding-ada-002` (1536d)
in the same map is silently meaningless. The dataset records its
embedding model + dimensions in `dataset.settings` (riding on the
ADR-048 multi-embedding-model selection work that just landed). Push
batches that declare a different model are rejected with **409
Conflict** at the ingest endpoint, before any data is persisted.

## Storage layout

```
${LIVE_SOURCES_PATH:-/var/lib/latentlab/sources}/
  push/
    <dataset_id>/
      pending/
        <batch_id>.jsonl     # received, awaiting processing
      processed/
        <batch_id>.jsonl     # retained forever (per the design call)
```

The push handler writes to `pending/` synchronously before returning
200 OK; the next adapter tick drains pending and atomically moves the
file to `processed/`. Crash-recoverable with no DB schema cost. We
keep batches forever (per the design discussion) for replay,
debugging, and re-ingest after a bad embedding-model migration.

## Endpoints (full surface)

All four push endpoints are HMAC-authenticated against
`Tenant.hmac_secret`. The signature is `X-Tenant-Signature-256:
sha256=<hex>` over the raw request body. `{slug}` and `{type}` are
URL-path components so the framework dispatches without parsing the
body.

```
POST   /tenants/{slug}/sources/{type}/ingest
       body: { tenant_external_user_id, batch_id, items: [...] }
       Response: { status: "queued", dataset_id, batch_id }

DELETE /tenants/{slug}/sources/{type}/users/{tenant_external_user_id}
       Drops the user's dataset entirely.

DELETE /tenants/{slug}/sources/{type}/users/{tenant_external_user_id}/items
       body: { ids: ["dedupKey", ...] }
       Soft-delete the listed items.

GET    /tenants/{slug}/sources/{type}/users/{tenant_external_user_id}/status
       Response: { dataset_id, last_synced_at, item_count, pending_batches, status }
```

Plus the SSO exchange:

```
POST   /v1/auth/tenant-exchange
       body: { tenant_slug, tenant_jwt }
       Response: { jwt, user }
```

## Tenant CLI

`make tenant create name=Acme` (calls
`sql/scripts/manage_tenants.py`):

1. Generates a 256-bit HMAC secret.
2. Generates an RSA-2048 keypair.
3. Inserts the Tenant row with `slug=acme`, the HMAC secret, and the
   *public* key.
4. Prints to stdout (operator copy-pastes into the partner's secret store):
   - `tenant_slug`
   - `hmac_secret`
   - `private_key` (PEM)

The private key is printed once; LatentLab never persists it. If lost,
rotate via `make tenant rotate-keys slug=acme`.

## What this ADR is not doing

- A self-serve admin UI for tenant creation. CLI only for the MVP.
- A way for tenants to manage *which* of their users have access to
  LatentLab — the partner controls that on their side and only mints
  iframe JWTs for users they want to grant access to.
- Per-tenant rate limiting. The existing parallel processor's
  per-dataset scheduling is the only fairness mechanism today; if a
  single tenant flood-fills, we'll deal with it then.
- A way to *replay* a `processed/` batch without manual file
  manipulation. Easy to add later; not needed for v1.
- Webhooks *from* LatentLab back to the partner (e.g. "your map finished
  processing"). Status endpoint is sufficient for now.

## Test case

A locally-created tenant `make tenant create name=Acme`, plus an
end-to-end smoke test:

1. Sign two batch payloads with the printed HMAC secret; POST to
   `/tenants/acme/sources/push/ingest` with two different
   `tenant_external_user_id`s.
2. Verify two distinct `User` rows + two `Dataset` rows are
   auto-provisioned.
3. Verify the items show up on each user's map *only*.
4. Mint an RS256 JWT with the printed private key for one of the
   users; POST to `/embed` with form-encoded `tenant_slug` +
   `tenant_jwt`.
5. Verify the iframe lands on `/app` showing only that user's map.
