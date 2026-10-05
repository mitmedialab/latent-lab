# ADR-028: Health Checks & Readiness

## Status
Accepted

## Date
2026-02-19

## Context
Docker and orchestrators need to know when services are ready to accept traffic and when they have become unhealthy. Without health checks, Docker marks containers as healthy immediately after startup, before the application is ready. Other services depending on these containers may fail with connection errors.

## Decision
Current health check implementation varies by service:

### Services with Health Endpoints

| Service | Endpoint | Depth |
|---------|----------|-------|
| App Server | `GET /health` → `{"status": "ok"}` | Shallow — no downstream checks |
| Processing Server HTTP | `GET /health` → `{"status": "ok"}` | Shallow — no downstream checks |
| OCR Parser | `GET /health` → includes Ollama connectivity, parser config, version | Rich |
| OCR Parser | `GET /vlm/health` → VLM diagnostics, cached models, lock status, MLX | Rich |

### Services with Docker Healthchecks

| Service | Check | Interval / Timeout / Retries |
|---------|-------|------------------------------|
| PostgreSQL | `psql -c 'SELECT 1'` | 10s / 5s / 5 retries, 15s start |
| MinIO | `curl /minio/health/ready` | 30s / 20s / 3 retries |
| OCR Parser | `curl /health` | 30s / 10s / 5 retries, 60s start |
| Ollama | `curl /api/tags` | 30s / 10s / 5 retries, 2min start |

### Gaps
- **App Server and Processing Server have NO Docker healthchecks** — Docker marks them healthy immediately after startup
- `/health` endpoints are shallow — don't check database connectivity, storage availability, or downstream services
- No liveness vs readiness distinction — single endpoint for both
- `depends_on` uses `condition: service_started` instead of `service_healthy` for services without healthchecks

## Consequences

### Positive
- Infrastructure services (PostgreSQL, MinIO, Ollama) have proper healthchecks
- OCR parser health endpoint is comprehensive with diagnostics
- Health endpoints exist on application services (even if shallow)

### Negative
- Application services lack Docker healthchecks
- Shallow health endpoints don't verify actual readiness
- No liveness/readiness separation for orchestrator use

### Risks
- Dependent services may connect before application services are ready, causing transient errors on startup

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — service architecture
- [ADR-029](adr-029-monitoring-metrics.md) — monitoring gaps
