# ADR-030: Pipeline Checkpointing & Error Recovery

## Status
Proposed

## Date
2026-02-19

## Context
The 12-step dataset processing pipeline can fail at any step. When a failure occurs, the dataset is marked as `"error"` and on the next server restart, `recover_stuck_processing_datasets()` resets it to `"pending"` — causing the entire pipeline to restart from step 1. Steps like embedding generation (step 5) are expensive and time-consuming; re-running them after a failure in step 10 (clustering) wastes significant time and API costs.

## Decision
**This decision is pending.** Current error recovery state:

- **Startup recovery**: `recover_stuck_processing_datasets()` resets `"processing"` → `"pending"` and `"updating"` → `"complete"` on boot
- **AI request retries**: Individual API requests retry up to 3 times with rate-limit cooldown (15s pause on HTTP 429)
- **Storage retries**: urllib3 retry (total=3, backoff=0.2) for MinIO; `google.api_core.retry.Retry` for GCP
- **Error datasets NOT auto-retried**: Explicit design choice to prevent infinite loops
- **No step-level checkpointing**: If step 8 fails, steps 1-7 are re-run from scratch
- **No circuit breaker**: If the AI provider is completely down, all embedding requests fail individually (3 retries each) before the dataset is marked as error
- **No dead-letter mechanism**: Failed dataset error details are only in Docker logs, not queryable

### Gaps to Address
1. **Step-level checkpointing** — mark completed steps in the database so recovery can resume from the failed step
2. **Circuit breaker for AI providers** — stop submitting requests after N consecutive failures
3. **Structured error storage** — save failure details (step, error message, traceback) in the database for debugging
4. **Configurable retry policy per step** — embedding failures may warrant retry, while data format errors should not

## Consequences

### Positive
- Startup recovery prevents permanently stuck datasets
- AI request retries handle transient failures
- No auto-retry prevents infinite failure loops

### Negative
- Full pipeline restarts waste time and API costs on recoverable failures
- No circuit breaker — a down AI provider causes cascading timeouts
- Error details only available in Docker logs, not queryable

### Risks
- Without checkpointing, users must wait for full reprocessing after any failure
- No circuit breaker can exhaust AI API quotas on repeated failures

## Related ADRs
- [ADR-009](adr-009-jsonl-batch-ai-processing.md) — batch AI processing retries
- [ADR-020](adr-020-parallel-dataset-processing.md) — parallel processing recovery
