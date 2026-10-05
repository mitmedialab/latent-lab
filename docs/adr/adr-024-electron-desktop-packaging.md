# ADR-024: Electron Desktop Packaging

## Status
Accepted

## Date
2026-02-19 (initial), 2026-04-29 (revised: native services; orphan cleanup)

## Context
LatentLab is designed for researchers and data analysts who may not be comfortable with Docker CLI, terminal commands, or configuring environment files. A desktop application makes the platform accessible to non-technical users on macOS without requiring Docker Desktop.

## Decision
Package the entire stack as a macOS desktop application using Electron (`electron-app/`). Services run **natively** (no Docker), using the same application code paths as Docker deployments — only the process orchestration layer differs (`OBJECT_STORAGE_TYPE=minio`, `DB_LOCAL=true`).

### Native service orchestration
- `electron-app/main.js` is the entry point — creates a splash window, runs first-run setup if needed, then `serviceManager.startAll()`.
- `native/` contains per-service managers (`postgres-manager`, `minio-manager`, `ollama-manager`, `python-manager`, `client-manager`) plus `service-manager.js` that orders startup/shutdown.
- PostgreSQL runs from a system or bundled binary against a private data dir (`<userData>/pgdata`) on a dedicated port (default 5433). MinIO runs from a bundled binary against `<userData>/minio-data`. Python services use a managed venv created via the bundled `uv` (ADR-022) at `<userData>/backend-venv`. The client is the pre-built Next.js standalone server.
- Ollama either adopts a user's existing Ollama.app instance or spawns the bundled `ollama-dist/ollama` binary.
- The OCR Parser service (ADR-019) is launched separately from `main.js` since it predates the `native/` system.

### Dynamic port allocation
- `native/port-registry.js` resolves ports for every service at startup. If a preferred port is already in use by something unrelated (e.g. another app on `:8000`), the registry scans upward for the first free port (`MAX_SCAN = 20`). All managers read their port through `portRegistry.get(name)` so the rest of the stack — including env vars handed to children (`NEXT_PUBLIC_API_URL`, `DB_PORT`, etc.) — picks up the resolved value automatically.
- Preferred defaults: postgres 5433, minio 9000/9001, ollama 11434, app-server 8000, processing-server 8765/8766, client 3000, parser 8085.

### Orphan cleanup (`native/orphan-cleanup.js`)
**Problem.** Services are spawned with `detached: true` + `unref()` (or, for PostgreSQL, forked by `pg_ctl` as a session leader), so they survive a crash or force-quit of the Electron main process. Without cleanup, the next launch's port registry would silently route around the orphans and they'd keep running indefinitely — leaking memory, locking the Postgres data dir, or even continuing a hung dataset processing job.

**Identification.** Orphans are matched by either of two signals:

1. **Tag**: every service inherits `LATENTLAB_INSTANCE=<dataRoot>` from the Electron parent. `paths.dataRoot()` is unique per install, so two parallel installs cannot kill each other. Visible via `ps -E` on macOS.
2. **Path fingerprint**: command line contains `paths.dataRoot()`, `paths.appSourceRoot()`, or `paths.binDir()`. Catches orphans from versions before the tag was introduced and acts as a sanity backup.

The current Electron process plus its full ancestor chain are excluded so we never signal ourselves or our launcher (e.g. `npm` in dev). Third-party processes (a user's Ollama.app, an unrelated app on port 8000) match neither signal and are left alone — the port registry's scan-upward fallback still applies.

**Lifecycle.**
- **Startup**: `serviceManager.startAll()` calls `orphanCleanup.killOrphans({ tag: 'ORPHANS' })` *before* `portRegistry.resolveAll()`, so reclaimed preferred ports become available again.
- **Shutdown**: `serviceManager.stopAll()` calls `orphanCleanup.killOrphans({ tag: 'LEAKS' })` after the per-service `.stop()` and resolved-port force-kill, as a final sweep that catches grandchildren (e.g. python forked by the parser's bash script) the resolved-port net misses.

Each pass sends SIGTERM to every matched process group (`-pid` form, falling back to a direct signal), waits 1.5 s, then SIGKILLs survivors.

### UI
- Splash window (`static/splash.html`) shows startup progress; setup window (`static/setup.html`) shows first-run venv/binary install with a separate flow.
- Once the client is reachable on `http://localhost:<resolved-client-port>/app`, the main `BrowserWindow` loads it and the splash closes.
- Distributed as a macOS `.dmg` via `electron-builder` (`npm run build:mac`).

## Consequences

### Positive
- Zero-CLI, zero-Docker experience — works on a fresh macOS install.
- Same code paths as Docker (`OBJECT_STORAGE_TYPE=minio`, `DB_LOCAL=true`); the divergence is confined to the orchestration layer in `electron-app/native/`.
- Dynamic port allocation lets users keep apps on the default ports without reconfiguring LatentLab.
- Orphan cleanup is conservative: it can only kill processes that explicitly carry our instance's marker or run from our private paths, so it cannot harm an unrelated app that happens to occupy one of our preferred ports.

### Negative
- macOS only. `ps -E` (used by orphan cleanup) is BSD-flag syntax, and the entire `native/` orchestration relies on macOS-specific binary handling (Postgres.app symlinks, MLX in the parser).
- `_externalInstance` adoption only exists for Ollama. PostgreSQL and MinIO conflicts on the data dir would surface as start-time errors rather than seamless adoption.
- No Windows/Linux desktop packaging.

### Risks
- Single-host deployment shares RAM across the Python processing server, Next.js, OCR parser, MinIO, and Postgres. Memory bugs in any one component (e.g. the DOWNLOADING_DATA leak resolved by ADR-050) crash the host rather than just one container, and native packaging removes the per-container memory-limit safety net Docker would provide.
- If `ps -E` syntax ever changes or the cleanup helper fails to enumerate processes, the cleanup degrades to a no-op (`{ killed: 0, kept: 0 }`) and startup continues — preferred ports just stay shifted, same as before this fix.
- Process-group signalling assumes detached spawns are session leaders. If a future spawn site forgets `detached: true`, only the direct PID will receive the signal and grandchildren may persist.

## Testing
- Unit tests at `electron-app/test/orphan-cleanup.test.js` (Node's built-in `node:test`, no extra deps). Cover fingerprint construction, candidate selection, ancestor exclusion, malformed-input handling, and positive/negative matches against realistic command-line snippets (postgres `-D`, packaged Next.js standalone, parser bash script, third-party Ollama.app, unrelated apps on default ports).
- Run with `npm test` from `electron-app/`.
- The full ps-scan + signal path is macOS-specific I/O and is exercised by `make run electron-dev`, not in unit tests.

## Related ADRs
- [ADR-022](adr-022-uv-python-dependencies.md) — bundled `uv` builds the backend venv at first launch.
- [ADR-019](adr-019-ocr-microservice.md) — the parser service runs natively for MPS acceleration; spawned from `main.js` and tagged through inherited env.
- [ADR-050](adr-050-lazy-file-streaming.md) — single-host RAM pressure from DOWNLOADING_DATA buffering motivates the risk noted above.
- [ADR-001](adr-001-microservices-via-docker-compose.md) / [ADR-003](adr-003-layered-docker-compose-with-profiles.md) — Docker remains the deployment for `dev`, `dev-cloud`, `prod`, `local-prod`, and `cloud`. Electron is the only mode that runs services natively.
