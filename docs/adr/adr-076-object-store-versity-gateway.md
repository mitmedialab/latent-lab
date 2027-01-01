# ADR-076: Versity Gateway as the self-hosted object store

**Status:** Accepted
**Date:** 2026-10-06
**Builds on:** ADR-014 (object storage abstraction), ADR-024 (Electron
desktop packaging)

> **Note (2026-12-30):** the anonymous-read bucket policy this ADR describes
> is gone. ADR-083 makes the bucket private — `bootstrap.py` now removes that
> policy where a previous release applied it — and serves every
> browser-visible object through the app server under the dataset's access
> rules. The store choice, the key layout and the migration path are
> unchanged.

## Context

Every self-hosted stack — the Docker `dev`, `local-prod`, `prod` and `slim`
modes and the macOS desktop app — ran MinIO as its S3-compatible object
store, with the `mc` client creating the bucket and setting its anonymous
policy at start-up. The services never depended on MinIO itself: they speak
S3 through the `minio` Python SDK (`OBJECT_STORAGE_TYPE=minio`, ADR-014).

In 2026 MinIO archived its community server and client, stopped publishing
security fixes, withdrew every release from `dl.min.io` (the server answers
`410 Gone`, archived builds included) and removed the `minio/minio` and
`minio/mc` images from Docker Hub. The DMG build failed at its first
download, and a fresh clone could no longer start the `dev` stack. The
deprecated Homebrew bottles still exist, but they pin an unmaintained
program with no upstream.

## Decision

Replace MinIO with **Versity Gateway** (`versitygw`, Apache-2.0,
https://github.com/versity/versitygw), an S3 server over a POSIX directory:

- Compose stacks run `versity/versitygw:<pinned version>` as the
  `object-store` service, volume `object_store_data`, with
  `--health /health`; `minio` stays as a network alias so older `.env`
  files resolve. There is no helper container.
- The desktop app bundles the `Darwin_arm64` release binary, downloaded by
  `electron-app/scripts/download-binaries.sh object-store`, pinned by
  version and sha256, managed by `native/object-store-manager.js`.
- `shared/storage/bootstrap.py` creates `STORAGE_NAME` and applies a bucket
  policy granting anonymous `s3:GetObject` only (what `mc anonymous set
  download` did). Every service calls it at start-up, waiting
  `LATENTLAB_OBJECT_STORE_WAIT` seconds for a store that is still booting;
  `python -m shared.storage.bootstrap` runs it by hand.
- `OBJECT_STORAGE_TYPE=minio` keeps its meaning — the S3 client path — and
  `s3` is accepted as a synonym. No service code changes beyond the
  start-up call.

Objects are plain files under `<data>/<bucket>/<key>` with metadata in
extended attributes, so a volume copy is a complete backup and the data can
be inspected with `ls`.

## Alternatives considered

Of the maintained S3-compatible servers that can be self-hosted — Garage,
SeaweedFS, RustFS, Versity Gateway, Ceph RGW, Apache Ozone, OpenStack Swift,
Zenko CloudServer, s3proxy, LocalStack, rclone's S3 server and the
post-archive MinIO forks — four met the hard requirements (anonymous public
reads on a bucket, a macOS arm64 binary, an official multi-arch image,
active maintenance):

- **Garage** (AGPL-3.0): no official macOS builds, and anonymous reads only
  through its separate web endpoint with host-based bucket routing, which
  would change the `http://host/bucket/key` links the app hands out.
- **SeaweedFS** (Apache-2.0): mature, but a master + volume + filer process
  with data in volume files, and authorization through a JSON identity file.
- **RustFS** (Apache-2.0): the closest drop-in, but generally available only
  since October 2026, with several CVEs during its beta, one an
  anonymous-access bypass.
- **Versity Gateway** (Apache-2.0): chosen. One 27 MB static binary, monthly
  releases, bucket policies with `Principal: "*"`, an unauthenticated health
  endpoint, and the plain-file layout above.

Building MinIO from the archived source was rejected: it would leave the
project maintaining an unpatched server. Pinning the deprecated Homebrew
bottles was rejected for the same reason, and it had no answer for Docker.

## Consequences

- The DMG and the Docker stacks build and boot again from a fresh clone, and
  the bundled store is permissively licensed (the AGPL notices for MinIO are
  gone from `NOTICE` and `electron-app/THIRD-PARTY-NOTICES.md`).
- **Existing data must be copied.** MinIO's on-disk format is readable by
  nothing else. `scripts/migrate-object-store.py` copies a bucket between any
  two S3 endpoints; `docs/deployment-runbook.md` §6.3a walks through starting
  the old MinIO once more and running it. The new volume and data directory
  have new names, so an upgrade never writes into the old data.
- The POSIX backend cannot hold both an object `a/b` and an object `a/b/c`
  (`ObjectParentIsFile`). The key layouts the services use
  (`data/<slug>/…`, `thumbnails/<slug>/…`, `reducers/…`, `v2/…`) never do
  this; new code must keep it that way.
- Anonymous access is narrower than the Docker stack's old `mc anonymous set
  public`: objects can be read, the bucket cannot be listed or written.
  Nothing in the client wrote to storage directly.
- No object ACLs and no SigV2 — neither is used.
- Verified against the SDK operations the code makes (put, get, stat, list
  with and without recursion, delete, multipart and unknown-length uploads,
  presigned GET, non-ASCII keys) and by a CI job that runs the suite against
  a live `versitygw` container (`tests/test_object_store_live.py`).
