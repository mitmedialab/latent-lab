# ADR-036: File Upload Security

## Status
Accepted

## Date
2026-02-19


> **Status note (December 2026).** This ADR is a point-in-time audit snapshot
> of 2026-02-19 and is kept as written. Since then: the extension allowlist
> lives in `shared/utils/file_types.py` (`SUPPORTED_EXTENSIONS`, one set shared
> by the folder upload and the live-URL / Google Drive ingest), not in
> `processing_server/utils/data.py`; the storage key now takes only the
> basename of the uploaded filename (`_stored_file_name` in
> `app_server/main.py`), and each uploaded file is capped at
> `LATENTLAB_MAX_UPLOAD_BYTES` (default 200 MB) — both from the open-source
> hardening change. Still as described: the content type is not
> verified against magic bytes, and `MAX_FILE_BYTES_FOR_PROCESSING` (ADR-050)
> remains a processing-side guard rather than an upload-boundary check.

## Context
Users upload files via the `/upload/folder` endpoint. These files are stored in object storage and later processed by the pipeline. Malicious filenames, oversized files, or misidentified file types could compromise the system.

## Decision
Current security measures:

### What Exists
- **Extension allowlisting**: File extensions validated against a hardcoded set of ~60 allowed types in `processing_server/utils/data.py` (text, code, documents, images, spreadsheets)
- **MIME detection**: Two-step approach — first checks `EXTENSION_TO_MIME` dict (extension-based), then falls back to `mimetypes.guess_type()` (system-level)
- **Path traversal protection (file serving)**: `os.path.abspath()` + `startswith()` check correctly prevents `../../` traversal when serving `file://` local files

### Gaps
- **No file size limits at the upload boundary**: No `MAX_UPLOAD_SIZE`, no `Content-Length` check, no streaming limit on `UploadFile` reads. Clients can still send multi-GB uploads. (A *processing-side* size guard, `MAX_FILE_BYTES_FOR_PROCESSING`, was added in ADR-050 to bound peak memory during DOWNLOADING_DATA — it skips oversized files with a warning rather than rejecting the upload.)
- **Filename sanitization**: Raw `file.filename` from multipart upload used in storage key construction (`f"data/{slug}/content/{file.filename}"`). A filename containing `../` would place the object outside the expected namespace in MinIO.
- **Slug sanitization**: The `slug` field from Form input is also used directly in storage paths without sanitization.
- **No magic bytes inspection**: File content type is trusted from the client-provided `Content-Type` header. No `python-magic` or equivalent content inspection.

## Consequences

### Positive
- Extension allowlisting blocks unknown file types
- Path traversal protected for local file serving
- Two-step MIME detection is more robust than relying on client headers alone

### Negative
- No file size limits — storage exhaustion possible
- Unsanitized filenames in object storage keys
- Unsanitized slug in storage paths
- No content-based file type validation

### Risks
- Storage namespace pollution via crafted filenames
- Storage exhaustion via unbounded file uploads
- File type spoofing via manipulated Content-Type headers

## Related ADRs
- [ADR-014](adr-014-object-storage-abstraction.md) — storage abstraction
- [ADR-019](adr-019-ocr-microservice.md) — OCR parsing of uploaded files
- [ADR-050](adr-050-lazy-file-streaming.md) — `MAX_FILE_BYTES_FOR_PROCESSING` processing-side guard (orthogonal to the upload-side gap above)
