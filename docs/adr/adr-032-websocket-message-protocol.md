# ADR-032: WebSocket Message Protocol

## Status
Accepted

## Date
2026-02-19

## Context
The WebSocket connection between the processing server and the frontend needs a defined message format for real-time communication. Multiple message types flow in both directions: progress updates, file events, cluster operations, and status queries.

## Decision
Current protocol (informal, no formal specification):

### Server → Client Messages
```json
// Processing progress
{
  "type": "dataset_processing_progress",
  "dataset_id": 123,
  "step": 5,
  "total_steps": 12,
  "progress": 42,
  "message": "Generating embeddings...",
  "additional_info": {}
}

// File events (live folders)
{"type": "new_files", "dataset_id": 123, "new_files": [...]}
{"type": "deleted_files", "dataset_id": 123, "deleted_files": [...]}
{"type": "renamed_files", "dataset_id": 123, "renamed_files": [[old, new]]}
```

### Client → Server Messages
```json
{"type": "updateClusterList", "dataset_id": 123, "clusterList": [...]}
{"type": "updateKMeans", "dataset_id": 123, "k": 8}
{"type": "getProcessorStatus"}
```

### Routing
Client-side `WebSocketProvider.tsx` routes messages by `type` field to channel subscribers. Compound channel key `"${type}_${dataset_id}"` allows dataset-specific subscriptions.

### Issues
- Server echoes `"Received: {message}"` as a raw string after every client message (accidental noise — client ignores non-JSON)
- No message versioning or schema version field
- No client handshake or capability negotiation
- No shared type registry between server and client
- No formal protocol specification document

## Consequences

### Positive
- Simple JSON-based format is easy to debug
- Type-based routing is flexible and extensible
- Pub/sub pattern isolates subscribers from each other

### Negative
- No formal schema — message shapes are implicitly defined
- No versioning — breaking changes are undetectable at protocol level
- Echo noise on every client message
- No shared type definitions

### Risks
- Server-side message shape changes silently break the client

## Related ADRs
- [ADR-002](adr-002-dual-protocol-rest-websocket.md) — dual protocol rationale
- [ADR-033](adr-033-frontend-backend-type-contract.md) — type contract gaps
