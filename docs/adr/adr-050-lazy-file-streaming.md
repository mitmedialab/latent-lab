# ADR-050: Lazy File Streaming during DOWNLOADING_DATA

## Status
Accepted

## Date
2026-04-29

## Context

Step 2 of the 12-step processing pipeline (`DOWNLOADING_DATA`, see
`docs/spec-configurable-pipeline.md` and ADR-020) is responsible for assembling
the in-memory `raw_data` list that downstream steps iterate over. Two of the
three dataset sources eagerly materialised every file's bytes up front:

- **Live folder** (`processing_server/utils/data.py:get_data_from_folder`,
  `dataset.data_type == "live_folder"`) — opened every file under
  `dataset.folder_path` and stored its bytes in `item["content"]`.
- **Cloud folder** (MinIO / GCS) — called
  `shared.storage.operations.get_file_with_metadata` for every file, which on
  MinIO downloads the full object body into memory.

Bytes were then duplicated again into `parser_file_items` for parser
submission, and held until the function returned. The local accumulator made
peak memory grow with **total dataset size**, regardless of `PARSER_BATCH_SIZE`.

In practice, on the Electron deployment (ADR-024) processing a code
repository with images / PDFs / build artifacts, the LatentLab process was
observed at **~39 GB resident** while still on step 2/12, eventually crashing
the host. The Electron deployment is single-host with no per-service memory
isolation, which makes this leak particularly painful: the Python processing
server, the Next.js server, the OCR parser, MinIO, and Postgres all share the
same machine's RAM (ADR-024 already calls out memory overhead as a
trade-off).

The OCR parser submission path (ADR-019) already runs sub-batches concurrently
with `PARSER_MAX_CONCURRENT_BATCHES` in flight and `PARSER_BATCH_SIZE` files
per batch — i.e. the parser side was already streaming, but the producer side
in `data.py` was buffering the entire dataset before handing it over.

## Decision

Read file bytes on demand, per parser batch, instead of pre-loading the whole
dataset.

### 1. Lazy `raw_data` items

Each `raw_data` entry now carries a *reference* to its bytes rather than the
bytes themselves:

| Source | Item shape |
| --- | --- |
| Live folder | `{"path": "<filesystem path>", ...}` |
| MinIO / GCS | `{"cloud_key": "<storage object key>", ...}` |
| Pre-resolved (legacy) | `{"content": <bytes \| GCP Blob>, ...}` |

The cloud branch uses a new
`shared.storage.operations.get_file_metadata_only()` that returns
`name`/`type`/`created`/`size`/`cloud_key` without downloading the object
body. It works for both MinIO (`stat_object`) and GCS (`get_blob`).

### 2. Dependency-light `file_io.py` helpers

A new leaf module `processing_server/utils/file_io.py` owns the lazy-byte
plumbing:

- `MAX_FILE_BYTES_FOR_PROCESSING` — env-overridable size guard, default
  256 MB. `0` disables the guard.
- `_read_path_bytes(path, max_bytes)` — disk read with size guard.
- `_fetch_cloud_bytes(cloud_key, max_bytes)` — calls `get_file()` (deferred
  import) with size guard.
- `_resolve_to_bytes(source)` — dispatches on source shape: bytes
  passthrough, `("cloud", key)` tuple, str path, or file-like / GCP `Blob`.
- `_get_item_bytes(item)` — picks `path` > `cloud_key` > `content`.
- `get_file_bytes_from_blob(blob)` — moved here, with the GCP `storage.Blob`
  isinstance check behind a deferred import so the module imports without
  `google-cloud-storage` installed.

The module is intentionally stdlib-only so unit tests
(`tests/test_lazy_file_loading.py`) import it without dragging in PyMuPDF /
MinIO / GCS SDKs that `processing_server.utils.data` requires (and that
`tests/conftest.py` stubs out for the rest of the suite).

### 3. Streaming parser submission

`parse_files_batch` and `_send_parser_batch` accept
`(filename, source, mime_type)` where `source` is bytes **or** a path string
**or** a `("cloud", cloud_key)` tuple. Bytes are materialised inside
`_send_parser_batch` *just before* building the multipart form, then released
when the batch completes. Peak file-byte memory is bounded by
`PARSER_BATCH_SIZE × PARSER_MAX_CONCURRENT_BATCHES` (≈30 files at default
settings) regardless of dataset size.

### 4. End-of-step cleanup

After `get_data_from_folder` finishes building `data`:

- `_parser_results_cache` (heavy text content) is cleared. The smaller
  `_parser_embeddings_cache` is retained for the `GENERATING_EMBEDDINGS`
  step (ADR-046 vision embeddings; ADR-041 caching).
- `raw_data` and the local `parser_results` dict are cleared.
- `gc.collect()` is called so the next pipeline step starts from a clean
  baseline.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `MAX_FILE_BYTES_FOR_PROCESSING` | `268435456` (256 MB) | Skip files larger than this when materialising bytes for the parser or legacy handlers. `0` disables the guard. |
| `PARSER_BATCH_SIZE` | `10` | Files per parser sub-batch (existing, ADR-019). |
| `PARSER_MAX_CONCURRENT_BATCHES` | `3` | In-flight sub-batches (existing, ADR-019). |

## Consequences

### Positive
- Peak file-byte memory in `DOWNLOADING_DATA` drops from
  `O(total dataset size)` to `O(PARSER_BATCH_SIZE × PARSER_MAX_CONCURRENT_BATCHES)`.
- Throughput is unchanged: parser sub-batches were already concurrent; we
  only stopped pre-loading. Disk reads and cloud GETs happen at the same
  rate, just deferred until the parser actually needs them.
- The size guard short-circuits pathological single files (e.g. a 5 GB
  binary checked into a repo) instead of OOM-ing the host.
- Helpers live in a stdlib-only module, so they're directly unit-testable in
  CI without the heavyweight optional dependencies.

### Negative
- Each batch incurs a small extra round-trip cost (one `get_file` per cloud
  item, one `open()` per live-folder item) instead of one upfront pass.
  Negligible compared to the parser HTTP request and OCR work.
- Files modified between metadata fetch and bytes fetch could produce
  inconsistent reads. Acceptable for live folders (ADR-018 already
  reconciles via MD5 on the next pass) and for cloud (objects are
  immutable in practice).
- The `("cloud", key)` tuple shape is a new convention callers must follow.
  Documented in `file_io.py` and locked in by `test_lazy_file_loading.py`.

### Risks
- Tightening `MAX_FILE_BYTES_FOR_PROCESSING` too aggressively silently drops
  files (warned in logs). Mitigated by a generous default and an env-var
  override.
- `get_file_metadata_only` adds a parallel code path next to
  `get_file_with_metadata`; future MinIO/GCS-specific changes need to keep
  both in sync until callers fully migrate.

## Backward Compatibility

| Aspect | Before | After |
| --- | --- | --- |
| `get_data_from_folder` return value | List of cleaned dicts (no `content`) | Same — unchanged |
| `parse_files_batch` `file_items` | `[(filename, bytes, mime)]` | `[(filename, bytes\|str\|("cloud",key), mime)]` — bytes still accepted |
| Storage abstraction | `get_file_with_metadata` only | Adds `get_file_metadata_only`; old function retained |
| Thumbnail generation | Reads `item["link"]` | Same — unchanged |

No database migration required. No frontend changes required.

## Related ADRs
- [ADR-014](adr-014-object-storage-abstraction.md) — Object storage abstraction (extended with `get_file_metadata_only`)
- [ADR-018](adr-018-live-folder-monitoring.md) — Live folder watching (unchanged; reconciliation handles mid-run mutation)
- [ADR-019](adr-019-ocr-microservice.md) — Parser service batch protocol (consumer side already streamed; producer now matches)
- [ADR-020](adr-020-parallel-dataset-processing.md) — Pipeline orchestration; this is a step-2 internal change
- [ADR-024](adr-024-electron-desktop-packaging.md) — Single-host deployment mode where this leak was most acute
- [ADR-036](adr-036-file-upload-security.md) — `MAX_FILE_BYTES_FOR_PROCESSING` is a processing-side guard, not an upload-side one
- [ADR-041](adr-041-caching-strategy.md) — `_parser_results_cache` lifecycle (now cleared post-step)
