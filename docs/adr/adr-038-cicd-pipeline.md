# ADR-038: CI/CD Pipeline

## Status
Proposed

## Date
2026-02-19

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
