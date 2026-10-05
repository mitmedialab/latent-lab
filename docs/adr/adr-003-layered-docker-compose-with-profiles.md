# ADR-003: Layered Docker Compose with Profiles

## Status
Accepted

## Date
2026-02-19

## Context
The application runs in multiple environments (local dev with MinIO, local dev with GCP, local production, proxied production, full cloud) with different service configurations. Duplicating full docker-compose files per environment would be error-prone and hard to maintain.

## Decision
Use two composition strategies:

- **Development**: A single `docker-compose.yaml` with Docker Compose profiles (`--profile local-storage`, `--profile cloud-storage`) to toggle between MinIO and GCP. Services are duplicated with `-cloud` suffix for the cloud profile (e.g., `app-server` vs `app-server-cloud`).
- **Production**: A shared `docker-compose.base.yaml` defining common service configurations, extended by environment-specific override files (`docker-compose.prod-local.yaml`, `docker-compose.prod-proxy.yaml`, `docker-compose.cloud.yaml`). The Makefile composes these with `-f` flags.

The Makefile provides a discoverable interface: `make run dev`, `make run dev-cloud`, `make run local-prod`, `make run prod`, `make run cloud`.

## Consequences

### Positive
- DRY service definitions via base + override pattern
- Makefile abstracts compose file complexity
- Easy to add new environments
- Profiles handle dev branching cleanly

### Negative
- Cloud-profile services are duplicated (not just overridden) in the dev compose file
- Profile system is less intuitive than pure override files
- Debugging requires understanding which files are composed for a given `make` target

### Risks
- Base file changes may not be tested against all override combinations
- Developers may directly use `docker compose` instead of `make`, missing the correct file composition

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — service architecture
- [ADR-021](adr-021-template-environment-configuration.md) — environment templates
