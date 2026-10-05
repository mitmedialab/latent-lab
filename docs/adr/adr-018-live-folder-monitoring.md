# ADR-018: Live Folder Monitoring (watchdog + MD5 Reconciliation)

## Status
Accepted

## Date
2026-02-19

## Context
"Live folder" datasets are backed by a local filesystem directory. When users add, remove, or modify files in the directory, the dataset should update automatically without requiring a manual re-upload. Filesystem events can be missed during container restarts, and some events (like file saves from editors) produce spurious modification events.

## Decision
Use Python `watchdog` library with MD5 hash-based change detection and startup reconciliation:

- `processing_server/main.py` defines `Handler(FileSystemEventHandler)` with `on_created`, `on_deleted`, `on_modified`, `on_moved` handlers
- `hash_file()` computes MD5 of file contents to detect actual content changes (ignoring metadata-only modifications)
- `MultiWatcher` manages watchers for multiple live folder datasets simultaneously
- `_reconcile_on_startup()` compares database `link` fields against disk files using relative paths to detect changes missed during downtime
- Changes are batched via `get_all_changes()` polled every 2 seconds when active
- File events trigger WebSocket notifications: `new_files`, `deleted_files`, `renamed_files`
- Incremental processing adds new files to the existing dataset without reprocessing the entire thing

## Consequences

### Positive
- Real-time detection of filesystem changes
- MD5 hashing avoids false positives from metadata-only changes
- Startup reconciliation handles downtime gaps
- Batched processing avoids per-file overhead
- Incremental updates preserve existing embeddings

### Negative
- MD5 hashing adds I/O on every modification event
- 2-second polling interval adds latency between detection and processing
- watchdog platform behavior varies (FSEvents on macOS, inotify on Linux)

### Risks
- Very large files cause blocking MD5 computation
- Rapidly changing files may trigger repeated processing cycles

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — processing server service
- [ADR-020](adr-020-parallel-dataset-processing.md) — parallel processing for incremental updates
