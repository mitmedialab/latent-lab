# ADR-021: Template-based Environment Configuration

## Status
Accepted

## Date
2026-02-19

## Context
The application runs in 5+ environments with different configurations (database hosts, storage backends, API keys, feature flags). Committing actual `.env` files would expose secrets. Developers need a clear starting point for each environment.

## Decision
One `.env` template per deployment target in the repository root:

- `env.dev.template` — local development with MinIO + PostgreSQL
- `env.dev-cloud.template` — local development with GCP Cloud SQL + Cloud Storage
- `env.gcp.template` — full GCP cloud deployment
- `env.local.template` — local production build
- `env.proxy.template` — production behind reverse proxy
- `env.client-dev.template` — Next.js client development

Generated via `make env <type>` which copies the template to `.env` (backing up any existing `.env` to `.env.backup` first).

Docker Compose uses `${VAR:-default}` syntax with sensible defaults for non-sensitive values. Sensitive values (API keys, secrets) have placeholder values that must be manually filled.

`.env` and `.env.*` are in `.gitignore` to prevent accidental commits.

## Consequences

### Positive
- Clear starting point per environment with documented variables
- Prevents credential leaks via .gitignore
- Makefile provides discoverable interface
- Automatic backup of existing config before overwrite

### Negative
- Templates may drift out of sync with actual env vars used in code
- No validation that all required variables are set at startup
- Default credentials for dev services are well-known (`postgres`/`minioadmin`)

### Risks
- New environment variables added to code but not templates create silent failures
- Developers may copy templates manually instead of using `make env`, missing the backup step

## Related ADRs
- [ADR-003](adr-003-layered-docker-compose-with-profiles.md) — compose profiles
- [ADR-037](adr-037-secrets-container-security.md) — secrets management concerns
