# ADR-026: Three-Layer Test Strategy

## Status
Accepted

## Date
2026-02-19

## Context
The application spans multiple services, a database, object storage, and a browser-based frontend. Different types of bugs manifest at different levels — infrastructure misconfigurations, API logic errors, and UI workflow issues require different testing approaches with different speed/fidelity tradeoffs.

## Decision
Organize tests into three layers with increasing scope and cost:

- **Layer 1 — Infrastructure** (`tests/layer1_infrastructure/`): Validates Docker service health, database connectivity, MinIO availability, service endpoint reachability. Fast, no auth required.
- **Layer 2 — API** (`tests/layer2_api/`): Tests FastAPI endpoints directly — auth flows, dataset CRUD, data operations, search, QA, live folder uploads. Requires running services and auth.
- **Layer 3 — E2E** (`tests/layer3_e2e/`): Full browser-based tests via Playwright — login flows, visualization page interaction, search UI, settings, toolbar. Requires the full stack running.
- pytest as the test runner with `--timeout=60` for infrastructure, `--timeout=600` for API/E2E
- Makefile targets: `make test-infra`, `make test-api`, `make test-e2e`, `make test-all`
- Shared test helpers in `tests/helpers/` for auth, constants, WebSocket client, wait utilities

**Current state**: Test files have been deleted from the working tree (visible in git status). The test infrastructure and Makefile targets remain but the tests themselves need to be recreated.

## Consequences

### Positive
- Fast feedback at lower layers without running slow browser tests
- Clear separation of concerns per layer
- Each layer can run independently
- Makefile targets for easy invocation

### Negative
- Tests are currently deleted and need recreation
- No CI pipeline to run them automatically (see ADR-038)
- Three layers means three different setup requirements and maintenance burdens

### Risks
- Without CI enforcement, tests will not be run consistently

## Related ADRs
- [ADR-038](adr-038-cicd-pipeline.md) — no CI/CD pipeline to run tests
