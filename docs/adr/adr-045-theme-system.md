# ADR-045: Theme System

## Status
Accepted

## Date
2026-02-19

## Context
Users expect dark and light mode support. The application uses both custom components and Material-UI components, requiring a theming approach that works across both.

## Decision
Custom CSS variable system separate from MUI theming:

### Implementation
- **Store**: `useThemeStore` (Zustand) manages `'light' | 'dark'` state, persisted to `localStorage` under key `'latentlab-theme'`. Defaults to `'dark'`.
- **Application**: `applyTheme()` sets `document.documentElement.setAttribute('data-theme', theme)`. `ThemeInitializer` component syncs the attribute via `useEffect` on hydration.
- **CSS Variables**: `globals.css` defines ~50+ CSS variables under `:root` (light mode defaults) and `[data-theme="dark"]` override. Variables cover: body background, surfaces, text colors, borders, primary accent (`#7499F0`), buttons, inputs, scrollbars, sliders, histogram/filter UI.
- **Toggle**: Settings panel has radio buttons for Dark/Light mode.

### Limitations
- **MUI components are not themed**: Material-UI components (Tooltip, Table, Dialog) use their default styles and do NOT respond to the `data-theme` toggle. Only custom components and raw HTML elements follow the CSS variable theme.
- **No `prefers-color-scheme`**: The app always starts in dark mode regardless of OS preference, unless the user has a stored localStorage preference.
- **No MUI `createTheme`**: The standard MUI theming approach (`createTheme()` + `ThemeProvider`) is not used.

## Consequences

### Positive
- Simple CSS variable approach with fast theme switching
- Persistent user preference via localStorage
- Comprehensive variable coverage for custom components (~50+ tokens)

### Negative
- MUI components don't follow the theme toggle
- No OS preference detection
- Two visual languages coexist (themed custom components + unthemed MUI defaults)

### Risks
- Visual inconsistency between themed and unthemed components
- Dark-mode-first default may surprise users on light OS themes
- Contrast ratios may not meet WCAG AA in all theme/component combinations

## Related ADRs
- [ADR-004](adr-004-nextjs-14-app-router.md) — Next.js frontend
- [ADR-044](adr-044-accessibility-strategy.md) — accessibility and contrast concerns
