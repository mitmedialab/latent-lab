# ADR-022: uv for Python Dependencies

## Status
Accepted

> **Status note (December 2026).** The Dockerfiles never ran `uv sync
> --frozen`: every image, and the Electron launcher's `python-manager.js`,
> installs with `uv pip install -r pyproject.toml`, resolving the manifest's
> pins at build time, and `app_server/uv.lock` / `processing_server/uv.lock`
> had lagged their manifests for months (they still pinned `aiohttp 3.8.4`
> and `cryptography 41.0.1`). The two lockfiles were deleted in the
> dependency clean-up that followed the pre-publication hardening (which had
> already dropped the vendored docling's). The manifests, with their explicit
> pins, are the single source of truth; a lockfile-driven install would have
> to be adopted end to end (Dockerfiles, Electron, CI) to be worth a lockfile.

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
