# ADR-057: Encryption at rest for secrets in settings + tenant credentials

**Status:** Proposed
**Date:** 2026-05-12
**Builds on:** ADR-053 (tenants), ADR-054 (personal API keys), ADR-056 (per-user settings)
**Phase D** of the ADR-056 phased plan, lifted out for separate review.

## Context

ADR-056 Phase B moved provider API keys out of the singleton
`system_settings` table into per-user (`users.settings`) and per-
tenant (`tenants.default_user_settings`) storage. Each of those
columns is a JSON dict; secret-flagged fields
(`openai_api_key`, `anthropic_api_key`, etc.) live there in
plaintext.

We also persist `tenants.hmac_secret` (the symmetric HMAC key that
authenticates tenant-signed ingest + settings requests) in
plaintext.

Both are sensitive. A read-only DB compromise — backup leak,
read-only replica accessible to the wrong subnet, a SQL-injection
that hits `SELECT settings FROM users` — would expose every
provider key our users have configured + every tenant's HMAC
secret. The cost of fixing this *after* an incident is far higher
than the cost of fixing it now.

Two non-goals worth naming explicitly so they don't get scoped in:

- **Field-level visibility from the database.** Encryption at rest
  is not the same as encryption-in-use. The app-server holds the
  key and decrypts on read; nothing changes for in-process access.
- **End-to-end encryption with per-user keys.** Tempting, but
  introduces a key-management UX problem (lost password = lost
  data). Out of scope.

The relevant attack surface is "someone gets a copy of the
database without simultaneously getting the app-server
filesystem / env." Symmetric encryption with a deploy-level key
in env satisfies that.

## Decision

Encrypt secret values in five places, with one shared helper
module and a single key in env:

| Surface | What's encrypted |
|---|---|
| `users.settings`                  | secret-flagged fields per `PipelineSettings.secret_keys()` |
| `tenants.default_user_settings`   | same |
| `system_settings.settings`        | same |
| `dataset.settings` (snapshot)     | same (inherited at upload-time from the three above) |
| `tenants.hmac_secret`             | the whole column |

### Crypto primitive

`cryptography.fernet.Fernet` — well-vetted symmetric AEAD
(AES-128-CBC + HMAC-SHA256). Tokens are URL-safe base64 with a
version prefix; encrypt is atomic and authenticated.

The key is provided via env:

```bash
LATENTLAB_ENCRYPTION_KEY=<urlsafe-base64 32 bytes>
```

Generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

App-server **refuses to start** if the key is missing or
malformed in any non-dev environment (`DB_LOCAL=false` or
`NODE_ENV=production`). Dev environments fall back to a
hard-coded dev key with a loud startup warning so local
workflows don't break on day one.

### Envelope marker

All encrypted values are prefixed with the literal string
`enc::` so the codebase can distinguish "encrypted blob" from
"plaintext legacy value" without parsing or guessing. Two
implications:

- Legacy plaintext (pre-migration values) flows through the
  decrypt path as-is (passthrough — see "Migration" below).
- A future user trying to *set* an `openai_api_key` value that
  literally starts with `enc::` would be confusing, but no real
  API key looks like that — so the prefix is safe.

### Helper module

`shared/auth/crypto.py` exposes a tight surface:

```python
def encrypt(plaintext: str) -> str        # returns "enc::..."
def decrypt(token: str) -> str             # passthrough if no prefix
def is_encrypted(value: str) -> bool       # True iff starts with "enc::"
def encrypt_secret_fields(d: dict, schema: type[BaseModel]) -> dict
def decrypt_secret_fields(d: dict, schema: type[BaseModel]) -> dict
```

The two dict-shaped helpers walk a settings dict and apply
encrypt/decrypt only to keys flagged `secret=True` in
`PipelineSettings`. That gives us *one* place to maintain the
"which fields are secret" list — no parallel list to drift
against.

### Where the encrypt/decrypt happens

- **`PATCH /v1/auth/me/settings`** — encrypt the incoming dict
  before assigning to `current_user.settings`.
- **`PATCH /tenants/{slug}/settings`** — same for
  `tenant.default_user_settings`.
- **`PATCH /system-settings`** — same for
  `system_settings.settings`.
- **`PATCH /tenants/{slug}` / tenant creation** — encrypt
  `tenants.hmac_secret` before persisting; decrypt in
  `verify_tenant_hmac` (the existing dependency).
- **`get_effective_settings_for_upload(user)`** — decrypt the
  merged dict *after* the merge, before returning to the caller.
  Same for `get_query_time_settings()`.
- **`get_user_settings(user)`, `get_tenant_settings(user)`,
  `get_system_settings()`** — decrypt before returning (so the
  cache stores plaintext for hit-cycle performance, and
  invalidation works the same way).
- **Dataset snapshot (`build_dataset_settings_seed`,
  `dataset_processor.py:343-353`)** — the seed contains
  decrypted plaintext (since the resolver decrypts), and we
  re-encrypt before writing to `dataset.settings`.
- **Processor consumption** — decrypt `dataset.settings` once at
  the top of the processing function so downstream code sees
  plaintext.

The GET endpoints (`/v1/auth/me/settings`,
`/tenants/{slug}/settings`) keep their existing `_redact_secrets`
masking — that's a separate concern (display redaction for the
wire) and is unaffected by encryption-at-rest.

### Key rotation (deferred to D.5 below)

`MultiFernet` supports try-each-key decrypt + always-newest-key
encrypt out of the box. To get there we need the env var to
accept a comma-separated list:

```bash
LATENTLAB_ENCRYPTION_KEYS=newkey,oldkey
```

`encrypt(...)` always uses the first key; `decrypt(...)` tries
each in turn. Operator workflow for rotation:

1. Add the new key at the front: `LATENTLAB_ENCRYPTION_KEYS=new,old`. Restart.
2. Run `make encryption rotate` — re-encrypts every encrypted
   value through `decrypt → encrypt` so it ends up using the new
   key.
3. After confirming all values rotated, remove the old key:
   `LATENTLAB_ENCRYPTION_KEYS=new`. Restart.

For the MVP, single-key support is in place from day one and the
env var is named for the future-multi shape
(`LATENTLAB_ENCRYPTION_KEYS`, accepts a single key for now). The
rotation CLI is D.5 but the env shape doesn't need to change for it.

## Consequences

**Pros**
- Provider API keys + tenant HMAC secrets cease to leak in a
  read-only DB compromise.
- Same trust boundary as today's `AUTH_SECRET` env var — if the
  app-server's env is owned, the attacker already has the
  pipeline keys anyway, so encryption-at-rest provides exactly
  the additional protection we want (no more, no less).
- The `enc::` envelope makes legacy/migration values trivially
  distinguishable; no schema column needed to track encryption
  state.

**Cons / risks**
- **One more env var on every deployment.** Forgetting it in
  production now bricks the boot — that's intentional, but
  it's a real ops-doc burden. Document prominently in
  `env.*.template` files + the deploy runbook.
- **Key loss = data loss for encrypted fields.** If the operator
  loses `LATENTLAB_ENCRYPTION_KEY`, every encrypted value is
  irrecoverable. The migration backfill is one-way: once values
  are encrypted, we can't recover the plaintext without the key.
  Mitigation: the env var becomes a critical operational secret,
  documented as such; deploys must back it up alongside any
  database backups.
- **Decryption overhead.** Each call to `get_user_settings()`
  walks the secret-fields list and decrypts up to ~6 strings.
  Fernet decrypt is microseconds; aggregated over a request,
  invisible. We don't bench-test this but call it out.
- **Cache layering.** The user-settings cache stores *decrypted*
  values to avoid re-decrypting on every cache hit. Means the
  cache holds plaintext credentials in memory — same trust
  boundary as the process today. Cache invalidation on PATCH
  remains correct because we encrypt-then-store, then
  invalidate.

## Phased plan

### D.1 — crypto helper + env-var bootstrap (≈0.5 day)

- `shared/auth/crypto.py`: `encrypt`, `decrypt`, `is_encrypted`,
  `encrypt_secret_fields`, `decrypt_secret_fields`. Reads
  `LATENTLAB_ENCRYPTION_KEYS` (comma-separated, newest-first).
  Lazy-init the MultiFernet so import doesn't fail in tests
  that don't touch crypto.
- Startup check in `app_server/main.py` (and `processing_server/
  main.py`): on non-dev environments, refuse to start if the env
  var is missing. Dev falls back to a documented dev key with a
  loud warning.
- `env.gcp.template` + `env.dev.template` + `env.electron.template`:
  add the var with explanatory comments.
- Tests:
  - round-trip encrypt(plain) → decrypt(token) → plain
  - decrypt of a non-`enc::` value is passthrough (legacy
    plaintext flow)
  - `encrypt_secret_fields` only touches secret-flagged keys
  - `decrypt_secret_fields` is the inverse on encrypted dicts
    and a no-op on already-plaintext dicts
  - missing key in non-dev → startup error

### D.2 — encrypt at write boundaries (≈1 day)

- `PATCH /v1/auth/me/settings` — pass the validated dict through
  `encrypt_secret_fields` before assigning to
  `current_user.settings`.
- `PATCH /tenants/{slug}/settings` — same for
  `tenant.default_user_settings`.
- `PATCH /system-settings` — same for
  `system_settings.settings`.
- Tenant creation (`sql/scripts/manage_tenants.py` + auth flows
  if they set hmac_secret) — encrypt before persisting.
- `verify_tenant_hmac` — decrypt `tenant.hmac_secret` before
  comparing.
- Tests:
  - PATCH followed by a direct DB select shows ciphertext, not
    plaintext, in the relevant columns.
  - HMAC verification still works after encryption (round-trip
    over the same secret).

### D.3 — decrypt at read boundaries (≈0.5 day)

- `get_user_settings` / `get_tenant_settings` /
  `get_system_settings`: call `decrypt_secret_fields` on the
  returned dict before caching.
- `build_dataset_settings_seed`: same; the seed contains
  plaintext (matching pre-D behaviour for the processor).
- `dataset_processor.py:343-353` snapshot loop: re-encrypt
  before assigning to `dataset.settings` (because the snapshot
  inherits from the seed + system tier, all plaintext at that
  point).
- Processor consumption: decrypt `dataset.settings` once at the
  top of `process_queue` so downstream sees plaintext.
- Tests:
  - Resolver returns plaintext for ciphertext DB values
  - Snapshot round-trips through encrypt/decrypt correctly
  - Cache stores plaintext (not re-decrypted every hit)

### D.4 — one-shot migration: encrypt existing values (≈0.5 day)

- Alembic migration `d1e2f3a4b5c6_encrypt_existing_secrets`:
  - Read every row of `users`, `tenants`, `system_settings`
  - For each, encrypt any secret-flagged value that doesn't
    already start with `enc::`
  - Encrypt `tenants.hmac_secret` if plaintext
  - Idempotent: re-running is a no-op
- The migration **requires** the env var to be set when it runs
  — otherwise it can't encrypt. Document this clearly in the
  release notes.
- Tests:
  - Seed an in-memory SQLite with plaintext secrets, run the
    migration's data-mutation logic, assert the values are
    encrypted afterwards
  - Re-run is idempotent (encrypted values aren't double-
    encrypted)

### D.5 — key rotation CLI (≈0.5 day, optional for MVP)

- `sql/scripts/rotate_encryption.py`: walks the same tables D.4
  touches; for each encrypted value, decrypt with whichever key
  succeeds (MultiFernet), re-encrypt with the current primary
  key. Idempotent.
- `Makefile`: `make encryption rotate [cloud=1]` wrapper.
- Tests:
  - Seed with key1-encrypted values, set
    `LATENTLAB_ENCRYPTION_KEYS=key2,key1`, run rotation; assert
    all values now decrypt-with-key2 and don't decrypt-with-only-
    key2-as-single-key alone before rotation (sanity check).

## Open questions

1. **`AUTH_SECRET` encryption?** It's an env var, not in the
   DB — out of scope.
2. **`api_keys.key_hash` encryption?** No — that's a SHA-256
   hash, irreversible. Encrypting a hash is meaningless. Already
   safe.
3. **Per-tenant encryption keys?** Tempting for stronger
   isolation, but it pushes complexity onto every read path
   and breaks the `MultiFernet` rotation story. Single deploy-
   level key is the right MVP. Revisit if we ever offer
   "bring your own key" as a tenant feature.
4. **Backup recovery procedure documentation.** The encryption
   key must be backed up out-of-band from the database. Should
   become part of the deployment runbook.

## Non-goals

- HSM / KMS integration. Env-var key suffices for the threat
  model we're addressing.
- Encrypting `users.email`, `users.username`, or any PII outside
  the scope of "credentials and shared secrets."
- Encrypting `dataset.api_key` — that's the legacy column
  ADR-056 deprecates in favor of per-user settings. The fix is
  to stop writing to it, not to encrypt it.

## References

- `shared/database/models/auth.py:Tenant.hmac_secret` — column
  this ADR targets
- `shared/ai_client/settings_schema.py:secret_keys()` — already
  the source of truth for which fields are secret
- `shared/ai_client/settings.py:get_effective_settings_for_upload` —
  decrypt boundary on the read side
- ADR-056 §"Phase D" — earlier hand-off; this ADR replaces that
  forward reference with a full design.
