# ADR-033: Frontend-Backend Type Contract

## Status
Accepted

## Date
2026-02-19

## Context
The Next.js frontend and FastAPI backend communicate via REST and WebSocket. Without shared type definitions, the two codebases can drift — the backend may change a response field name that the frontend still expects, causing silent failures.

## Decision
Current state (no formal contract):

### REST API
The frontend uses a centralized `api.ts` client with generic type parameters (`api.get<Data[]>(...)`) — but these types are defined only on the frontend and not validated against the backend.

### Auth Adapter
`fastapi-adapter.ts` is a separate raw `fetch` implementation for NextAuth, duplicating error-handling logic from `api.ts` and hardcoding `/v1/auth` paths.

### WebSocket
Message types are string literals matched in `useDatasetUpdates.ts` and `WebSocketProvider.tsx` — no shared enum or type definition.

### Pydantic Models
Backend request models exist (`QASearchRequest`, `AppendItemsBody`, etc.) but have inconsistent naming conventions and untyped fields. No response models declared on most endpoints.

### Code Generation
No OpenAPI-to-TypeScript code generation (e.g., `openapi-typescript`, `orval`) is configured.

### Debug Artifact
`api.ts` logs every request via `console.log('[api.ts] ...')` — should be removed for production.

### What Would Improve This
1. Declare `response_model=` on all FastAPI endpoints
2. Generate TypeScript types from the OpenAPI schema
3. Consolidate `fastapi-adapter.ts` into `api.ts`
4. Create shared WebSocket message type definitions

## Consequences

### Positive
- Centralized API client exists on the frontend
- TypeScript provides compile-time checking on the frontend side
- FastAPI generates OpenAPI schema (underused but available)

### Negative
- No server-side output schemas for most endpoints
- No code generation from OpenAPI to TypeScript
- Two HTTP clients (`api.ts` and `fastapi-adapter.ts`)
- No WebSocket type contract
- Debug logging left in production code

### Risks
- Backend response changes silently break the frontend
- Duplicate HTTP client logic may diverge over time

## Related ADRs
- [ADR-031](adr-031-api-versioning-response-conventions.md) — API conventions
- [ADR-032](adr-032-websocket-message-protocol.md) — WebSocket protocol
