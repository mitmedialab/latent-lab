<!--- Provide a general summary of your changes in the title above -->

## Description

<!--- Describe your changes in detail -->

## Motivation and context

<!--- Why is this change required? What problem does it solve? -->
<!--- If it fixes an open issue, please link to the issue here. -->

## How has this been tested?

<!--- Please describe in detail how you tested your changes. -->
<!--- Include details of your testing environment and the tests you ran to -->
<!--- See how your change affects other areas of the code, etc. -->

## Screenshots (if appropriate):

## Types of changes

<!--- What types of changes does your code introduce? -->
<!--- Please remove all lines which don't apply. -->

- ✅ Maintenance (change which doesn't modify functionality, but provides dependency updates or tooling improvements)
- ✅ Bug fix (non-breaking change which fixes an issue)
- ✅ New feature (non-breaking change which adds functionality)
- ✅ Refactor (non-breaking change which doesn't change functionality)
- ✅ Breaking change (fix or feature that would cause existing functionality to change)

## Checklist:

<!--- Please go over all the following points. -->
<!--- Mark finished points with [x]. -->
<!--- Again, remove any lines which don't apply. -->
<!--- Pull Requests that don't fulfill all [REQUIRED] requisites are likely -->
<!--- to be sent back to you for correction or will be rejected.  -->

- [ ] My code follows the code style of this project. **[REQUIRED]**
- [ ] Client changes: `pnpm type-check` and `pnpm exec eslint 'src/**/*.{js,jsx,ts,tsx}'` pass with no errors (run from `client/`). **[REQUIRED]**
- [ ] Client changes: `pnpm test` (vitest) passes. **[REQUIRED]**
- [ ] Backend changes: `pytest -m "not live"` passes, and so do the database-backed suites you touched (see `CONTRIBUTING.md`). **[REQUIRED]**
- [ ] My change requires a change to the documentation and I have updated it accordingly.
- [ ] I have added tests to cover my changes.
