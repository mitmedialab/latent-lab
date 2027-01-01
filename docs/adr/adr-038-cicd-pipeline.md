# ADR-038: CI/CD Pipeline

## Status
Proposed

## Date
2026-02-19


> **Status note (December 2026).** This ADR is a point-in-time audit snapshot
> of 2026-02-19 and is kept as written; its "current state" is no longer
> current. Five GitHub Actions workflows exist under `.github/workflows/`:
> `tests.yml` (pytest, plus the pgvector-Postgres-backed suites one process per
> file), `mirror-upload.yml`, `build-surfaces.yml` (client type-check / ESLint /
> vitest, the five brand × surface builds each with a smoke run, the Docker
> images, the Electron unit tests and the DMGs), `release-filescape.yml`,
> `publish-latentlab.yml` (PyPI Trusted Publishing); the deploy workflow
> (`rebuild-deployment.yml`) moved to the private operations repository
> before this repository went public. The test suite is the ~150-file `tests/` pytest
> tree plus the client's vitest and the desktop app's `node:test` suites, run
> locally with `make test [unit|database|mirror|client|all]`; the
> `test-infra` / `test-api` / `test-e2e` targets and the layered layout of
> ADR-026 no longer exist. A Dependabot configuration
> (`.github/dependabot.yml`: weekly grouped version updates for the pinned
> GitHub Actions, the two Node trees and the Python services) came with the
> open-source hardening change. Still absent: pre-commit hooks and
> dependency / image scanning in CI (ADR-039). CI runs on `ubuntu-latest` or,
> through the `CI_RUNNER` repository variable, on self-hosted runners — see
> "Testing and Development" in `CLAUDE.md`.

## Context
Changes to the codebase are not automatically validated before merge. There is no automated testing, linting, type-checking, build verification, or security scanning on pull requests or pushes. The three-layer test strategy (ADR-026) has Makefile targets but no CI runner, and the test files themselves have been deleted.

## Decision
**This decision is pending.** Current state:

- `.github/` contains only `PULL_REQUEST_TEMPLATE.md` — no workflow files
- No GitHub Actions, CircleCI, Jenkins, or any CI/CD configuration
- No pre-commit hooks (Husky, lint-staged, `.pre-commit-config.yaml`) — only default git sample hooks exist
- Makefile defines `test-infra`, `test-api`, `test-e2e`, `test-all` targets for manual local invocation
- `pnpm lint`, `pnpm type-check`, `pnpm format` available for frontend but not enforced
- Test suite deleted from working tree

### Recommended Pipeline Stages
1. **Lint & Format**: `pnpm lint` + `pnpm type-check` for frontend; `ruff` or `flake8` for Python
2. **Unit Tests**: Python service unit tests (to be written), frontend component tests
3. **Build**: Docker image builds to verify Dockerfiles compile
4. **Security**: `pip-audit` for Python deps, `pnpm audit` for npm deps, `trivy` for Docker images
5. **Integration Tests**: Layer 1 + 2 tests against Docker Compose services
6. **E2E Tests**: Layer 3 Playwright tests (on merge to main, not every PR)

## Consequences

### Positive
- No CI overhead or cost (current state)
- Fast PR cycle with no blocking checks

### Negative
- No automated quality gate — bugs can reach production unchecked
- No dependency vulnerability scanning
- No enforcement of lint/type standards
- Deleted tests with no plan for recreation

### Risks
- Regressions accumulate without automated detection
- Security vulnerabilities persist in dependencies indefinitely

## Related ADRs
- [ADR-026](adr-026-three-layer-test-strategy.md) — test strategy
- [ADR-039](adr-039-dependency-vulnerability-scanning.md) — vulnerability scanning
