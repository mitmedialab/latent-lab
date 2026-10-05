# ADR-002: Dual Protocol (REST + WebSocket)

## Status
Accepted

## Date
2026-02-19

## Context
Dataset processing involves a 12-step pipeline that can take minutes to complete (embedding generation, UMAP reduction, clustering). Users need real-time visibility into processing progress. REST polling would be inefficient and provide poor UX. However, the majority of operations (dataset CRUD, search, file uploads, auth) are standard request/response patterns well-suited to REST.

## Decision
Use two communication protocols:

- **REST (FastAPI)** on port 8000 for all request/response operations: dataset CRUD, file uploads, search, authentication, thumbnail serving, QA
- **WebSocket** on port 8765 for real-time push: processing progress updates (step, percentage, message), file change events (new/deleted/renamed files in live folders), cluster update notifications

The processing server also runs a secondary HTTP API on port 8766 for status queries (`/health`, `/progress/{dataset_id}`).

The client connects to both via environment variables (`NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_WEBSOCKET_URL`). WebSocket messages are JSON objects routed by a `type` field.

## Consequences

### Positive
- Real-time UX for long-running operations
- REST simplicity for standard CRUD operations
- Clean separation of concerns between protocols
- WebSocket enables server-initiated push without polling

### Negative
- Two connection types to manage on the client
- WebSocket reconnection logic needed for resilience
- Harder to debug than pure REST (WebSocket messages not in browser network tab by default)

### Risks
- WebSocket disconnections during processing lose progress visibility (processing state itself is DB-backed and unaffected)
- Three ports to expose and manage (8000, 8765, 8766)

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — service architecture
- [ADR-032](adr-032-websocket-message-protocol.md) — WebSocket protocol details
- [ADR-020](adr-020-parallel-dataset-processing.md) — parallel processing
