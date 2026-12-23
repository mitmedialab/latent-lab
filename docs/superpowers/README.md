# Planning documents (historical)

The specs and plans in this directory are working documents written with an
AI coding agent during development: a dated design spec per feature under
`specs/` and an implementation plan under `plans/`. They are kept for the
reasoning behind the shipped code — why a design was chosen, what was ruled
out — and are **not** a description of the system as it is today:

- Some were implemented and have since changed. The progressive-loading,
  load-performance and topic-first stream-ordering work, for instance, is
  documented authoritatively in the "Map loading pipeline" section of the root
  `CLAUDE.md`, not here.
- Some were never implemented — there is, for example, no feature-test
  suggester workflow under `.github/workflows/`.
- They refer to the branches and conventions of the private pre-release
  repository (`origin/dev`, feature branches, `Ph…` phases). This repository
  branches from and merges to `main` (see `CONTRIBUTING.md`).

For the current architecture read `CLAUDE.md`, the ADRs under `docs/adr/` and
the `docs/spec-*.md` files; when a plan here disagrees with the code, the code
is right.
