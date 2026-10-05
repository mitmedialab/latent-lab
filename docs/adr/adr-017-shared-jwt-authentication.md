# ADR-017: Shared JWT Authentication (NextAuth v5 + FastAPI)

## Status
Accepted

## Date
2026-02-19

## Context
The frontend (Next.js) and backend (FastAPI) need a unified authentication system. Users log in via the frontend, but API requests to the backend must also be authenticated. Using session-based auth would require a shared session store between the two services.

## Decision
Share JWT tokens between NextAuth v5 and FastAPI using a common `AUTH_SECRET`:

- **Frontend**: NextAuth v5 with `CredentialsProvider` authenticates against `POST /v1/auth/login` on FastAPI, issues JWTs with HS256 using `AUTH_SECRET`, 30-day expiry. `middleware.ts` protects routes via `getToken()`.
- **Backend**: FastAPI validates the same JWTs using the shared `AUTH_SECRET`. `shared/auth/services/auth_service.py` handles user management. `shared/auth/services/password_service.py` handles bcrypt hashing.
- JWT strategy (not database sessions) — no session table lookups on each request
- `jose` library for JWT encode/decode on the frontend; Python `jwt` library on the backend
- Auth is optional on some endpoints (returns `None` user for public datasets)

## Consequences

### Positive
- Stateless auth — no shared session store needed between services
- Single secret shared between frontend and backend
- 30-day tokens reduce login friction
- Optional auth supports public content without login

### Negative
- JWT revocation requires token blacklisting (not implemented)
- Shared secret must be kept in sync across deployments
- Long-lived tokens (30 days) increase the window of compromise if leaked

### Risks
- If `AUTH_SECRET` leaks, all tokens are compromised
- No token refresh mechanism — users get logged out after 30 days with no graceful renewal

## Related ADRs
- [ADR-004](adr-004-nextjs-14-app-router.md) — Next.js middleware for route protection
- [ADR-034](adr-034-security-headers-cors.md) — security headers
