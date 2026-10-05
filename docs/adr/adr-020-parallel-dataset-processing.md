# ADR-020: Parallel Dataset Processing with Recovery

## Status
Accepted

## Date
2026-02-19

## Context
Multiple datasets can be uploaded concurrently by different users. Each dataset goes through a 12-step pipeline that may take minutes. Processing must not block the WebSocket server or other datasets. Server crashes should not leave datasets permanently stuck in "processing" state.

## Decision
Use asyncio with a `ParallelDatasetProcessor` class in `processing_server/parallel_processor.py`:

- `submit_dataset_for_processing()` accepts new datasets into a processing queue
- `process_pending_datasets()` picks up pending datasets and spawns `asyncio.create_task()` per dataset
- `ProcessingMetrics` tracks: total processed, succeeded, failed, processing times, start time — surfaced via HTTP `/progress/{dataset_id}`
- `recover_stuck_processing_datasets()` runs at startup: resets any datasets left in `"processing"` or `"updating"` state back to `"pending"` or `"complete"`
- Error datasets are intentionally NOT auto-retried to prevent infinite loops
- Email notifications via SendGrid on both success and failure (graceful no-op when API key not configured)
- `shutdown()` method awaits all in-flight tasks before process exit
- Processing state persisted to database (not just in-memory)

## Consequences

### Positive
- Concurrent processing of multiple datasets
- Crash recovery on startup resets stuck datasets
- Metrics tracking for operational visibility
- Graceful shutdown waits for in-flight work
- Email notifications for completion/failure awareness

### Negative
- No automatic retry for error datasets (by design)
- Metrics are in-memory only (lost on restart)
- No priority queue — datasets processed in submission order

### Risks
- Many concurrent datasets could exhaust database connections or AI rate limits
- No backpressure mechanism to limit concurrent processing

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — service architecture
- [ADR-030](adr-030-pipeline-checkpointing.md) — checkpointing gaps
