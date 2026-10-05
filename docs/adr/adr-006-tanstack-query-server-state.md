# ADR-006: TanStack Query for Server State

## Status
Accepted

## Date
2026-02-19

## Context
The application fetches data from multiple API endpoints (datasets, visualization data, search results, thumbnails, LapJV layouts). Managing loading/error states, caching, background refetching, and cache invalidation manually would be complex and error-prone. Server state (fetched data) has fundamentally different concerns than client state (UI state).

## Decision
Use TanStack Query (React Query v5) for all server state management:

- Global `QueryClientProvider` wraps the app in `providers.tsx`
- Default `staleTime: 60_000` (1 minute) for most queries
- Visualization-specific queries use 10-minute stale times (topic projections, LapJV layouts)
- `@tanstack/react-query-devtools` available in development
- All API calls go through the centralized `api.ts` client, which is called from React Query hooks
- Cache invalidation on mutations (e.g., dataset deletion invalidates the dataset list)

## Consequences

### Positive
- Automatic caching and background refetching
- Consistent loading/error state handling across all data fetching
- Clean separation from Zustand client state
- Devtools for debugging cache state

### Negative
- Another abstraction layer to understand
- Stale time tuning required per-query type
- Cache invalidation patterns need careful thought to avoid stale data

### Risks
- Over-caching can show stale data; under-caching can cause excessive API calls

## Related ADRs
- [ADR-005](adr-005-zustand-client-state.md) — Zustand for client state
- [ADR-033](adr-033-frontend-backend-type-contract.md) — API client abstraction
