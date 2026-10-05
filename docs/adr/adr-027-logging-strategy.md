# ADR-027: Logging Strategy

## Status
Accepted

## Date
2026-02-19

## Context
A multi-service architecture needs consistent, queryable logging across all services. Developers need to trace request flows across the App Server, Processing Server, and OCR Parser during debugging.

## Decision
Custom `LatentLabLogger` in `shared/utils/logging.py`:

- Wraps Python's standard `logging` module with a singleton `get_logger()` factory
- Auto-detects service name from `Path.cwd().name` (works in Docker where container working dir matches the service name)
- Produces human-readable formatted lines: `[timestamp] [service_name] LEVEL latentlab: message`
- Log level hardcoded to INFO — no environment variable override
- All logs go to stdout (appropriate for Docker, where the orchestrator captures stdout)

### Current Gaps
- **Inconsistent adoption**: `shared/storage/connector.py` and `shared/storage/operations.py` call `logging.basicConfig()` directly. OCR parser uses `logging.getLogger(__name__)`. Several places in `app_server/main.py` use `print()` and `traceback.print_exc()`.
- **No structured (JSON) output**: Log lines are text strings — log aggregators cannot reliably parse or query fields
- **No correlation/request IDs**: No trace ID propagated through HTTP requests or WebSocket messages for cross-service tracing
- **No configurable log level**: Hardcoded to INFO, requiring code changes to enable DEBUG in production
- **`shared/ai_client/processor.py`** calls `logging.basicConfig()` inside each `BulkProcessor` instantiation, potentially interfering with global logging configuration

## Consequences

### Positive
- Centralized logger exists with consistent format
- Auto-detected service names provide context
- stdout-based logging is Docker-friendly

### Negative
- Inconsistent adoption across services and modules
- No JSON output for log aggregation
- No correlation IDs for distributed tracing
- No runtime log level configuration

### Risks
- Mixed logging patterns (`print()`, `logging.basicConfig()`, `get_logger()`) make it hard to control output consistently

## Related ADRs
- [ADR-029](adr-029-monitoring-metrics.md) — monitoring gaps
- [ADR-028](adr-028-health-checks-readiness.md) — health check logging
