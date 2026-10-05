# ADR-035: API Rate Limiting

## Status
Proposed

## Date
2026-02-19

## Context
API endpoints that trigger expensive operations (AI embedding generation, chat completions, file uploads, QA search) have no throughput controls. An authenticated user or compromised token could submit unlimited requests, exhausting AI provider quotas, database connections, or storage capacity.

## Decision
**This decision is pending.** Current state:

- **No HTTP-level rate limiting** on any FastAPI endpoint
- No `slowapi`, `fastapi-limiter`, or equivalent middleware installed
- Ollama has provider-level rate limiting (`OLLAMA_MAX_REQUESTS_PER_MINUTE`) for AI calls within the processing pipeline, but this does not protect the HTTP API surface

### Unprotected High-Cost Endpoints
- `POST /dataset/{id}/qa-search` — triggers embedding generation + LLM chat completion
- `POST /generate` — triggers LLM chat completion
- `POST /dataset/{id}/summarize` — triggers LLM chat completion
- `POST /upload/folder` — file upload with no size limits
- `GET /dataset/{id}/search` — triggers embedding generation + UMAP transform
- `POST /dataset/{id}/generate-thumbnails` — triggers image processing

### Recommended Approach
1. Add `slowapi` or `fastapi-limiter` middleware with per-user rate limits
2. Tiered limits: higher for read endpoints, lower for AI-calling endpoints, lowest for uploads
3. Return `429 Too Many Requests` with `Retry-After` header
4. Consider per-API-key limits if multi-tenant usage grows

## Consequences

### Positive
- No complexity from rate limiting infrastructure (current state)

### Negative
- No protection against abuse or accidental overuse
- AI quota exhaustion possible from a single user
- No defense-in-depth

### Risks
- A single compromised or careless user could exhaust shared AI provider quotas
- DoS via file upload is trivial without size or rate limits

## Related ADRs
- [ADR-034](adr-034-security-headers-cors.md) — security headers
- [ADR-008](adr-008-ai-provider-abstraction.md) — AI provider rate limits (processing-level only)
