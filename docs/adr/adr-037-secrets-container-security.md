# ADR-037: Secrets Management & Container Security

## Status
Accepted

## Date
2026-02-19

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
- Historical API keys exist in git history (committed in early development)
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
- Git history contains real API keys — must be rotated
- Default credentials active if `.env` is missing or incomplete
- Root container compromise gives full host filesystem access
- Public MinIO allows unauthenticated data access

## Related ADRs
- [ADR-021](adr-021-template-environment-configuration.md) — environment templates
- [ADR-034](adr-034-security-headers-cors.md) — security headers
- [ADR-014](adr-014-object-storage-abstraction.md) — MinIO storage
