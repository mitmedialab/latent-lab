# ADR-005: Zustand for Client State

## Status
Accepted

## Date
2026-02-19

## Context
The visualization platform has complex UI state spanning multiple concerns: visualization configuration (zoom, camera, display modes), data selection (selected points, hovered items), filter state, search/QA state, topic management, theme preferences, and panel visibility. A single global store would cause unnecessary re-renders across unrelated components.

## Decision
Use Zustand with 19 fine-grained store slices, each managing a specific domain:

- `useVisualizationConfigStore` — camera, zoom, display modes
- `useVisualizationDataStore` — loaded dataset points
- `useVisualizationSelectionStore` — selected/hovered items
- `useFilterStore` — active filters
- `useSearchQAStore` — search queries and QA state
- `useTopicManagementStore` — topic editing
- `useThemeStore` — dark/light mode (persisted to localStorage)
- `useUIPanelStore` — panel visibility
- Plus ~11 more domain-specific stores

Each store is independently subscribable. Components only re-render when their specific slice changes.

## Consequences

### Positive
- Minimal re-renders — components subscribe only to their slice
- Simple API with no Redux boilerplate
- Stores are independently testable
- Easy to add new domain stores

### Negative
- 19 stores can be hard to discover for new developers
- Cross-store coordination requires manual wiring
- No built-in devtools (though Zustand devtools middleware exists)

### Risks
- Store proliferation may lead to overly fragmented state if not managed carefully

## Related ADRs
- [ADR-006](adr-006-tanstack-query-server-state.md) — React Query for server state (complementary)
- [ADR-007](adr-007-deckgl-d3-visualization.md) — visualization layers depend on store values
