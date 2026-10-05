# ADR-023: pnpm for Frontend Dependencies

## Status
Accepted

## Date
2026-02-19

## Context
The Next.js client has a large dependency tree (Deck.gl v9, Material-UI, D3, TanStack Query, NextAuth, and many more). npm's flat `node_modules` structure is slow and disk-hungry for large projects. Yarn v1 has known issues; Yarn Berry's PnP mode has compatibility problems with some packages.

## Decision
Use pnpm for the Next.js client:

- `client/package.json` specifies `"packageManager": "pnpm@9.14.2"`
- `pnpm-lock.yaml` committed for reproducible installs
- Docker builds use `--mount=type=cache,id=pnpm,target=/pnpm/store` for layer caching of the pnpm store
- `pnpm install --frozen-lockfile` in CI/Docker for reproducibility
- Makefile uses `cd client && pnpm install` and `pnpm dev`

## Consequences

### Positive
- Symlinked `node_modules` saves disk space
- Faster installs than npm
- Strict dependency resolution prevents phantom dependencies
- Good Docker layer caching via pnpm store mount

### Negative
- Some tools assume npm's flat `node_modules` structure
- `pnpm-lock.yaml` format differs from `package-lock.json`
- Developers must install pnpm separately

### Risks
- Minor — pnpm is mature and widely adopted

## Related ADRs
- [ADR-004](adr-004-nextjs-14-app-router.md) — Next.js frontend
- [ADR-022](adr-022-uv-python-dependencies.md) — uv for Python (parallel choice)
