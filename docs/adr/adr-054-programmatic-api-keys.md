# ADR-054: Programmatic API Access via Personal API Keys

**Status:** Accepted
**Date:** 2026-05-02
**Builds on:** existing NextAuth.js HS256 session (cookie + Bearer)
**Related:** ADR-053 (tenant push-mode sources + iframe SSO)

## Context

Today every protected endpoint on the FastAPI app server requires a
NextAuth.js session JWT — either set as the `authjs.session-token`
cookie by browser-based login, or supplied as `Authorization: Bearer
<jwt>` header. That works for the UI but is a bad foundation for
programmatic clients:

- The token expires after 30 days and is tied to a single user
  session, not a long-lived integration.
- There is no way to revoke a single integration without rotating
  `AUTH_SECRET`, which invalidates *every* session.
- There is no per-key naming or audit trail; we can't see "which
  script is hitting our API."
- Scripted onboarding requires a `POST /v1/auth/login` with a
  password — bad pattern for headless automation.

ADR-053 added HMAC-signed *tenant* endpoints, but those are scoped
to four narrow push-source operations and authenticate the tenant,
not the user. They don't address the broader need: a self-served
LatentLab user (or a tenant on behalf of one of their users) wants
to drive **every** existing endpoint from a script — create
datasets, upload CSVs, toggle settings, run searches, kick off
reprocessing.

## Decision

Add **personal API keys** with three properties:

1. **One key = one user.** Created from that user's settings page.
   Bears their full account permissions ("full-account scope" — see
   §"Out of scope" for why we're not doing fine-grained scopes in v1).
2. **Bearer-token shape.** Caller sends `Authorization: Bearer
   lk_live_<32 hex>` on any existing endpoint. Plugs into the same
   slot the NextAuth Bearer JWT uses today.
3. **Hashed at rest.** Server stores SHA-256 of the key, never the
   plaintext. The full key is shown to the user *once* at creation
   time and never recoverable.

The auth resolver chain becomes: **NextAuth JWT → API key → 401**.
Every existing protected route (including the ADR-053 tenant-exchange,
upload, dataset CRUD, search, reprocess, etc.) becomes programmatic
without touching its body.

## Schema

One new table, additive:

```sql
api_keys (
    id            integer primary key,
    user_id       integer not null references users(id) on delete cascade,
    prefix        varchar(16)  not null,    -- "lk_live_a1b2c3", visible in UI/logs
    key_hash      varchar(64)  not null,    -- sha256(full_key) hex; lookup index
    name          varchar(255) not null,    -- human label, e.g. "production scripts"
    last_used_at  timestamp    null,        -- updated on every successful auth (best-effort)
    expires_at    timestamp    null,        -- null = never expires
    revoked_at    timestamp    null,        -- soft delete; revoked keys reject auth
    created_at    timestamp    default now()
);
create index ix_api_keys_hash on api_keys (key_hash);
create index ix_api_keys_user on api_keys (user_id);
```

Migration revision `f6a7b8c9d0e1`, idempotent.

`scopes` is **deliberately omitted** from v1 — see "Out of scope".

## Token shape

```
lk_live_<32 hex chars>
└┬─┘ └┬─┘ └────┬─────┘
 │   │       └── 128 bits of entropy from `secrets.token_hex(16)`
 │   └────────── environment marker; only `live` today
 └────────────── product prefix, lets logs/proxies recognise our keys
```

The full key is sent as `Authorization: Bearer lk_live_…`. Hash for
storage is SHA-256 over the full key (`lk_live_…`). Lookup is
constant-time: hash the incoming token, look up by `key_hash`,
verify with `hmac.compare_digest`.

The `prefix` column stores the first 12 chars (`lk_live_a1b2`) so
the UI can show "you created lk_live_a1b2…" after the one-time
reveal — useful for users to identify their key in logs without
exposing the full secret.

## Auth chain

The existing `verify_next_auth_jwt` already accepts both the
cookie and the `Authorization: Bearer` header. We add one new
resolver in front:

```python
def resolve_user_from_request(request, session) -> User:
    # 1. Try API key in Bearer header (fast: prefix check first)
    bearer = _extract_bearer(request)
    if bearer and bearer.startswith("lk_"):
        return _user_from_api_key(bearer, session) or 401

    # 2. Fall through to NextAuth JWT (cookie or Bearer)
    payload = verify_next_auth_jwt(request)
    return user_repo.get_by_id(int(payload["sub"])) or 401
```

`get_current_user` (the FastAPI `Depends` used by every protected
route) now calls `resolve_user_from_request`. **No endpoint
signatures change.**

A successful API-key auth side-effects an UPDATE to
`api_keys.last_used_at` (write-coalesced; we update at most once
per minute per key to avoid hammering the DB on every request).

## Endpoints (small, all under `/v1/auth/api-keys`)

```
POST   /v1/auth/api-keys
       body: { name, expires_in_days? }
       returns: { id, name, prefix, key, expires_at, created_at }
       NOTE: `key` is the full token, returned ONCE.

GET    /v1/auth/api-keys
       returns: [ { id, name, prefix, last_used_at, expires_at,
                    revoked_at, created_at } … ]

DELETE /v1/auth/api-keys/{id}
       returns: { id, revoked_at }
       Soft-delete: sets `revoked_at`; subsequent auth attempts 401.
```

All three require a logged-in cookie session (you can't manage your
keys via an API key — prevents key chaining). That decision is
reversible later.

## Defaults (per the design discussion)

| Setting | Default | Override at creation? |
|---|---|---|
| Scopes | full-account | n/a in v1 |
| Expiry | 365 days from creation | yes — `expires_in_days` (any int, or omit / null for never) |
| Per-key rate limit | none (shared with the rest of the deploy) | n/a in v1 |
| Test/sandbox mode | none — only `lk_live_` keys | n/a in v1 |

## Out of scope (deliberately)

These are good ideas, just not v1; revisit when a real customer
needs them:

- **Fine-grained scopes** (`datasets:write`, `search:*`, etc.).
  Easy to retrofit: each endpoint adds `Depends(require_scope(…))`,
  and the schema gains a `scopes JSONB` column. Punted because (a)
  the v1 caller is the user themselves, who already has full
  permissions, and (b) full-account keys make every existing
  endpoint Just Work without changes.
- **Per-key rate limiting.** Needs Redis/memcached for token
  buckets. The parallel processor already throttles the heavy
  pipeline work per-dataset; the worst a runaway key can do is
  spam read endpoints. Add when traffic justifies it.
- **Test/sandbox keys.** Stripe's `sk_test_` model. Useful once we
  have third-party developers integrating; overkill for self-serve.
- **OAuth 2.0 / OIDC.** Required for *third-party* apps that want
  to authenticate as a LatentLab user. Personal API keys are
  first-party only (owner generates their own).
- **Webhook signing keys.** Different shape than read/write API
  keys — separate ADR if/when we ship outbound webhooks.

## Threat model

- **Stolen key:** treated as a logged-in user. Mitigation: the
  user revokes from their settings page; future requests 401.
  Blast radius matches NextAuth session theft, which is what we
  already accept for cookie auth.
- **Key in source control:** standard SaaS hazard. We surface the
  prefix in audit logs so an operator can scan public repos for
  leaked prefixes and revoke. We do **not** scan ourselves.
- **DB compromise:** only hashes leak. The attacker still needs
  the original key to authenticate; SHA-256 of a 128-bit random
  is not brute-forceable.
- **Replay across deploys:** the `prefix` is environment-agnostic
  (only `_live_` in v1). If we add staging deploys later, the
  envelope can shift to `lk_<env>_…` to make cross-env replay
  visually obvious in logs.

## UI

A new "API keys" panel in the existing user settings:

- Lists current keys with name, prefix, last used, expiry, status
  (active/expired/revoked).
- "Create key" button → modal asks for name + expiry days
  (default 365); on submit, displays the full key once with a
  copy-to-clipboard button + a "make sure you save this" warning.
- "Revoke" per-row → confirms then soft-deletes.

## Phasing back-reference

This is **Phase 1** of the broader programmatic-access plan I
sketched in chat. Phases 2 (tenant-acts-as on user-facing endpoints)
and 3 (OpenAPI spec + generated clients) layer cleanly on top of
this without revising the schema.
