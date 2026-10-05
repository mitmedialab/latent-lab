# ADR-009: JSONL-based Batch AI Processing with Rate Limiting

## Status
Accepted

## Date
2026-02-19

## Context
Large datasets require thousands of AI API calls for embedding generation and topic extraction. Making these calls sequentially would be extremely slow. Making them all at once would exceed API rate limits. Failed calls need to be tracked without losing progress.

## Decision
Process bulk AI requests via a file-based pipeline in `shared/ai_client/`:

- `shared/ai_client/bulk.py` — `process_api_requests_from_file()` reads requests from JSONL, processes them concurrently
- `shared/ai_client/rate_limiter.py` — token-bucket rate limiter tracking `max_requests_per_minute` and `max_tokens_per_minute`
- `shared/ai_client/models.py` — `APIRequest` with up to 3 retry attempts; failed requests saved to output JSONL with error strings
- Rate limit errors (HTTP 429) trigger a configurable cooldown period (`seconds_to_pause_after_rate_limit_error`, default 15s)
- `StatusTracker` monitors in-flight: tasks started, in-progress, succeeded, failed, rate limit errors, API errors
- Provider-specific rate configs: Ollama gets `OLLAMA_MAX_REQUESTS_PER_MINUTE` (default 10, embeddings get 3x); OpenAI gets much higher limits

## Consequences

### Positive
- Maximizes throughput within rate limits
- Failed requests are tracked and retried (up to 3 attempts)
- Progress visible via StatusTracker
- Works with any AI provider via ADR-008 abstraction

### Negative
- File-based approach adds I/O overhead
- JSONL files need cleanup after processing
- No checkpointing between batches (all-or-nothing per batch run)

### Risks
- If rate limits change on the provider side, manual config update is needed
- Very large datasets produce large JSONL files

## Related ADRs
- [ADR-008](adr-008-ai-provider-abstraction.md) — provider abstraction
- [ADR-030](adr-030-pipeline-checkpointing.md) — pipeline error recovery gaps
