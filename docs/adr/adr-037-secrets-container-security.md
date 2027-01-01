# ADR-037: Secrets Management & Container Security

## Status
Accepted

## Date
2026-02-19

> **Status note (December 2026).** This ADR is a point-in-time audit snapshot
> of 2026-02-19 and is kept as written. Since then: secrets at rest — provider
> keys in settings, tenant HMAC secrets, per-dataset source tokens — are
> Fernet-encrypted under `LATENTLAB_ENCRYPTION_KEYS` (ADR-057), and the servers
> refuse to start without the key when `DB_LOCAL` is not `true` or
> `LATENTLAB_ENV=production` is set (the self-hosted production stacks set it);
> the `dataset.api_key` column still exists but is deprecated — never read, no
> longer written. MinIO was replaced by Versity Gateway (ADR-076): there is no
> admin console or port 9001; the bucket's anonymous `GetObject` policy that
> `shared/storage/bootstrap.py` used to apply is gone since ADR-083 — the
> bucket is private and the app server serves every browser-visible object
> under the dataset's access rules.
> `processing-server` and `generate-worker` now carry `mem_limit` /
> `memswap_limit` / `oom_score_adj`, and the compose files publish PostgreSQL,
> the processing server's control port 8766 and Ollama on `127.0.0.1` only
> (the object store's port stays published: browsers fetch from it). Still as
> described: the Python images run as root, no service sets `security_opt`,
> `cap_drop` or `read_only`, the
> compose files fall back to `postgres` / `minioadmin` when `.env` leaves the
> passwords unset, and the OAuth `access_token` / `refresh_token` columns are
> plaintext (ADR-043). The git-history item is resolved — see "Secrets
> Management" below.

## Context
The application handles sensitive credentials (API keys, database passwords, auth secrets) and runs multiple Docker containers. Production-grade systems need secure credential storage, rotation capabilities, and container hardening to limit the blast radius of a compromise.

## Decision
Current state:

### Secrets Management
- All secrets loaded from `.env` files via `python-dotenv` / Docker Compose `env_file`
- `.env` and `.env.*` are in `.gitignore`
- No secrets manager (HashiCorp Vault, AWS Secrets Manager, GCP Secret Manager)
- No secret rotation mechanism
- API keys stored unencrypted in `dataset.api_key` database column (filtered from API responses via `public_mapping_to_dict`)
- Pre-release history: the private repository this project was developed in had API keys committed in early development. That history is archived privately and is not part of this public repository, whose history begins at the public-release squash; rotating those keys was an action item of this ADR
- Docker Compose defaults: `DB_PASSWORD=${DB_PASSWORD:-postgres}`, `MINIO_ROOT_PASSWORD=${STORAGE_PASSWORD:-minioadmin}` — well-known defaults if `.env` missing
- OAuth `access_token` and `refresh_token` stored in plaintext database columns

### Container Security
- **Client Dockerfile**: Non-root user (`nextjs:nodejs`, UID 1001) — good
- **App Server Dockerfile**: Runs as root — no `USER` directive
- **Processing Server Dockerfile**: Runs as root — no `USER` directive
- No `security_opt: ["no-new-privileges:true"]` on any service
- No `cap_drop: ["ALL"]` on any service
- No memory or CPU resource limits (`mem_limit`, `cpus`)
- No `read_only: true` root filesystem
- PostgreSQL port 5432 exposed to host in dev and prod-proxy
- MinIO ports 9000/9001 exposed to host (including admin console on 9001)
- MinIO bucket set to public anonymous read: `mc anonymous set public`
- Source code volumes mounted in dev (acceptable, but must not reach production)

## Consequences

### Positive
- `.gitignore` protects current `.env` files
- Client container runs non-root
- Docker volumes enable hot-reload in development

### Negative
- No vault, rotation, or encryption for secrets
- Plaintext API keys in database
- Python services run as root in containers
- No resource limits on any container
- Public MinIO bucket
- Exposed database and storage ports
- Well-known default credentials as fallbacks

### Risks
- The pre-release history (archived privately, not in this repository) contained real API keys; rotating them was an action item of this ADR
- Default credentials active if `.env` is missing or incomplete
- Root container compromise gives full host filesystem access
- Public MinIO allows unauthenticated data access

## Related ADRs
- [ADR-021](adr-021-template-environment-configuration.md) — environment templates
- [ADR-034](adr-034-security-headers-cors.md) — security headers
- [ADR-014](adr-014-object-storage-abstraction.md) — MinIO storage
