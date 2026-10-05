# ADR-004: Next.js 14 App Router

## Status
Accepted

## Date
2026-02-19

## Context
The frontend needs server-side rendering for SEO and initial load performance, a modern React framework with good TypeScript support, and the ability to run in a Docker container. The application is a data visualization platform with complex interactive components.

## Decision
Use Next.js 14 with the App Router (not Pages Router):

- `output: 'standalone'` in `next.config.js` for Docker deployment without a full Node.js installation
- Routes in `/client/src/app/` using App Router conventions (`layout.tsx`, `page.tsx`, `loading.tsx`, `error.tsx`)
- `providers.tsx` wraps the app with React Query, WebSocket, and theme providers
- `middleware.ts` handles auth route protection via `getToken()` from NextAuth
- React Server Components available for non-interactive pages

## Consequences

### Positive
- App Router provides React Server Components and streaming
- Standalone output minimizes Docker image size
- File-based routing with good TypeScript DX
- Built-in code splitting per route

### Negative
- App Router was relatively new in Next.js 14 with some rough edges
- Learning curve for developers familiar with Pages Router
- Some third-party libraries had compatibility issues with RSC

### Risks
- Next.js major version upgrades may require significant migration effort
- Standalone output mode has occasionally had bugs in edge cases

## Related ADRs
- [ADR-005](adr-005-zustand-client-state.md) — Zustand state management
- [ADR-006](adr-006-tanstack-query-server-state.md) — React Query for server state
- [ADR-017](adr-017-shared-jwt-authentication.md) — NextAuth integration
