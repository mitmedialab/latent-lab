# ADR-014: Object Storage Abstraction (MinIO / GCP)

## Status
Accepted — the `minio` path now names the S3 client code path; the self-hosted server behind it is Versity Gateway since [ADR-076](adr-076-object-store-versity-gateway.md).

## Date
2026-02-19

## Context
The application stores uploaded files, generated thumbnails, texture atlases, and serialized UMAP models in object storage. Development needs a free, local storage solution while production may use cloud storage.

## Decision
Abstract object storage behind a `StorageConnector` in `shared/storage/`:

- `shared/storage/connector.py` reads `OBJECT_STORAGE_TYPE` env var (`minio` or `gcp`) and returns the appropriate client
- MinIO client uses `STORAGE_HOST`, `STORAGE_USER`, `STORAGE_PASSWORD` with urllib3 retry (total=3, backoff_factor=0.2)
- GCP client uses `GOOGLE_APPLICATION_CREDENTIALS_JSON` with fallback to Application Default Credentials; uses `google.api_core.retry.Retry`
- `shared/storage/operations.py` provides higher-level file operations (upload, download, presigned URLs)
- Both clients expose the same interface: `upload_file()`, `get_presigned_url()`, `download_file()`, etc.
- `get_file_metadata_only()` returns name/type/size/created plus a `cloud_key` reference *without* downloading the object body — used by the lazy DOWNLOADING_DATA path (ADR-050) so peak memory doesn't scale with dataset size

## Consequences

### Positive
- Switch storage backend with one env var change
- MinIO is free, S3-compatible, and runs locally
- GCP for production scale and durability
- Retry logic built into both clients

### Negative
- MinIO and GCP have subtle API differences the abstraction must handle
- Presigned URL semantics differ between providers
- MinIO bucket is currently set to public anonymous read access

### Risks
- Public MinIO bucket is a security concern if the host is network-accessible
- Storage objects are not cleaned up on dataset deletion (see ADR-042)

## Related ADRs
- [ADR-001](adr-001-microservices-via-docker-compose.md) — MinIO as a Docker service
- [ADR-003](adr-003-layered-docker-compose-with-profiles.md) — profile switching between storage backends
- [ADR-037](adr-037-secrets-container-security.md) — security concerns with public buckets
- [ADR-050](adr-050-lazy-file-streaming.md) — lazy bytes fetched via `get_file_metadata_only` + `get_file` instead of `get_file_with_metadata`
