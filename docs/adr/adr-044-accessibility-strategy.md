# ADR-044: Accessibility Strategy

## Status
Accepted

## Date
2026-02-19

## Context
Web applications should be accessible to users with disabilities, including those using screen readers, keyboard-only navigation, and other assistive technologies. The primary visualization (Deck.gl WebGL canvas) presents unique accessibility challenges as it is inherently non-accessible to screen readers.

## Decision
Current accessibility coverage is minimal and inconsistent:

### What Exists
- `aria-label` on Spinner component (`aria-label="Loading"`, `role="status"`)
- `aria-label` on delete buttons in HomeApp
- `aria-label="sticky table"` on MUI Table in ListView
- `aria-label="Tabs"` on Radix UI Tabs.List
- `tabIndex={-1}` on table rows (removes from tab order)
- Programmatic focus management on add-topic input

### What Is Missing
- **Visualization canvas**: Deck.gl WebGL rendering is entirely inaccessible to screen readers — no text alternatives, no keyboard navigation for data points, no ARIA live regions for hover/selection state changes
- **Skip navigation**: No "Skip to main content" link
- **Keyboard navigation**: No custom keyboard handlers for the visualization canvas; data exploration requires mouse interaction
- **Focus management**: No focus-visible styling strategy beyond browser defaults; no focus trap in modal dialogs
- **ARIA live regions**: No announcements for WebSocket-driven real-time updates (processing progress, file change events)
- **Image alt text**: No systematic `alt` text enforcement for thumbnails
- **Color contrast**: No documented contrast ratio compliance; custom CSS variables may not meet WCAG AA
- **Screen reader testing**: No evidence of NVDA/VoiceOver testing

## Consequences

### Positive
- Some ARIA labels exist on interactive elements
- MUI components provide baseline accessibility out of the box

### Negative
- Core visualization feature is inaccessible
- No keyboard navigation for the primary interaction surface
- No ARIA live regions for real-time updates
- No skip navigation
- No systematic approach to accessibility

### Risks
- Excludes users with visual or motor disabilities from the primary feature
- Potential compliance issues for institutional deployments

## Related ADRs
- [ADR-007](adr-007-deckgl-d3-visualization.md) — Deck.gl canvas limitations
- [ADR-045](adr-045-theme-system.md) — theme system and contrast concerns
