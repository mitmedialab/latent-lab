# ADR-031: API Versioning & Response Conventions

## Status
Accepted

## Date
2026-02-19

## Context
As the API evolves, breaking changes need to be managed. Clients need predictable response shapes for error handling and type safety. List endpoints returning unbounded result sets need pagination for performance.

## Decision
Current state (partially implemented):

### Versioning
Only `/v1/auth/*` routes are versioned via `api/v1/router.py` with `APIRouter(prefix="/v1")`. All other ~40 endpoints are mounted directly on the FastAPI `app` with no version prefix. The versioning migration was started but never completed.

### Response Format
No standard envelope. Success response shapes vary by endpoint:
- `GET /dataset` → bare array of dicts
- `DELETE /dataset/{id}` → `{"success": true, "message": "...", "dataset_id": id}`
- `POST /dataset/{id}/summarize` → raw string
- `POST /upload/sheet` → bare `True`
- Error responses use FastAPI's default `{"detail": "..."}` via HTTPException

### Pagination
No pagination on any endpoint. `GET /dataset` returns all datasets. `GET /dataset/{id}/data` returns all reduced objects (potentially thousands).

### Output Schemas
Only auth routes declare `response_model=` for output validation. All other endpoints return untyped responses.

### Pydantic Naming
Inconsistent — `summarizeBody` (camelCase), `CSVUploadBody` (PascalCase), `QASearchRequest` (PascalCase) in the same file. Some models use bare `list`/`dict` instead of typed generics.

## Consequences

### Positive
- FastAPI auto-generates OpenAPI docs at `/docs`
- Auth routes are well-structured with proper schemas
- HTTPException provides consistent error format

### Negative
- Incomplete versioning — only auth routes versioned
- No response envelope — clients must handle different shapes per endpoint
- No pagination — large datasets returned in full
- Inconsistent naming and untyped response models

### Risks
- Breaking API changes have no version boundary to protect clients
- Untyped responses may cause silent client failures when server changes

## Related ADRs
- [ADR-033](adr-033-frontend-backend-type-contract.md) — type contract between frontend and backend
- [ADR-004](adr-004-nextjs-14-app-router.md) — frontend consuming these APIs
