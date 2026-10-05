# ADR-022: uv for Python Dependencies

## Status
Accepted

## Date
2026-02-19

## Context
The project has three Python services (App Server, Processing Server, OCR Parser) plus a shared library package. Dependency resolution and installation speed matters for Docker builds and developer iteration. The shared package needs to be consumable by multiple services.

## Decision
Use `uv` (from Astral) for Python dependency management:

- Each service has its own `pyproject.toml` and `uv.lock`
- `shared/` is a proper Python package with `pyproject.toml` (hatchling build backend) and `setup.py` (setuptools, for editable installs)
- Services declare `shared` as a local path dependency: `[tool.uv.sources] shared = { path = "../shared" }`
- Docker images use `COPY --from=ghcr.io/astral-sh/uv:0.6.13` to get the `uv` binary
- `uv sync --frozen` in Dockerfiles for reproducible installs from lock files
- Development: shared package mounted as a Docker volume for hot-reloading without rebuilding

## Consequences

### Positive
- 10-50x faster than pip for dependency resolution and installation
- Reproducible lock files per service
- Local path dependency for shared code enables cross-service reuse
- Small static binary — easy to add to Docker images

### Negative
- Relatively new tool — less community documentation than pip/poetry
- Dual `setup.py` + `pyproject.toml` for the shared package is redundant
- `uv.lock` format may change between uv versions

### Risks
- uv is pre-1.0 — breaking changes possible in lock file format or CLI

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — service architecture
- [ADR-023](adr-023-pnpm-frontend-dependencies.md) — pnpm for frontend (parallel choice)
