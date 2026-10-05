# ADR-029: Monitoring & Metrics

## Status
Proposed

## Date
2026-02-19

## Context
Production systems need observability to detect issues, understand performance, and support debugging. Currently, LatentLab has minimal observability — processing metrics are in-memory only, there are no exported metrics, no APM, and no distributed tracing.

## Decision
**This decision is pending.** Current state:

- `ProcessingMetrics` dataclass in `parallel_processor.py` tracks total/succeeded/failed counts and processing times — in-memory only, lost on restart
- `StatusTracker` in `shared/ai_client/models.py` tracks per-bulk-run AI request stats — also in-memory only
- Email notifications (SendGrid) serve as basic alerting for dataset completion/failure
- Processing server HTTP endpoint `GET /progress/{dataset_id}` with a 2-second in-memory cache

### What Is Missing
- No Prometheus `/metrics` endpoint on any service
- No APM integration (Sentry, Datadog, New Relic)
- No distributed tracing (OpenTelemetry, Jaeger)
- No time-series database backing metrics
- No dashboards (Grafana, CloudWatch)
- No alert thresholds or escalation
- No request-level timing or error rate tracking

### Recommended Approach (to be decided)
1. Add Prometheus client libraries (`prometheus-fastapi-instrumentator` for FastAPI, custom counters for the processing pipeline)
2. Implement OpenTelemetry tracing with correlation IDs propagated across services
3. Add Sentry for error aggregation and alerting
4. Create Grafana dashboards for processing throughput, API latency, and error rates

## Consequences

### Positive
- Email notifications provide basic awareness of processing outcomes
- In-memory metrics exist during runtime for the processing pipeline

### Negative
- No persistent metrics — no trending or historical analysis
- No alerting beyond email
- Debugging cross-service issues requires manual log correlation across containers

### Risks
- Without monitoring, production issues may go undetected until users report them

## Related ADRs
- [ADR-027](adr-027-logging-strategy.md) — logging infrastructure
- [ADR-028](adr-028-health-checks-readiness.md) — health checks
