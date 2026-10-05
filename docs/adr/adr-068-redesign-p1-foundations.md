# ADR-068: Backend Redesign Phase 1 — Foundations (v2 schema, job queue, event feed)

**Status:** Accepted
**Date:** 2026-07-30
**Relates to:** the phased backend-redesign specification (decisions D1–D14); ADR-053 (push sources / embedding lock), ADR-056 (per-dataset settings), ADR-066 (topic anchoring), ADR-067 (viewport tiling, proposed)

## Context

The backend redesign replaces the visualization-pipeline-that-accreted-storage
with a content system: content-hashed items, provenance-carrying chunks,
first-class embedding spaces, a DAG of idempotent jobs, and versioned analysis
generations. Phase 1 lays the substrate **without changing any legacy
behavior**: new tables coexist with the old schema, and the job workers are
off by default.

## Decision

1. **v2 schema in its own DeclarativeBase** (`shared/database/v2/`):
   content plane (`source`, `item`, `item_version`, `chunk_set`, `chunk`,
   `metadata_field`), embedding plane (`embedding_space`, `chunk_embedding`,
   `item_embedding`, `space_alignment`), execution plane (`job`,
   `dataset_event`, `dataset_event_seq`). Importing the module never opens a
   database connection (the legacy `shared.database.database` connects at
   import time — v2 must be import-safe for tests, workers, and tools).
   Alembic's env registers both metadatas so autogenerate never proposes
   dropping v2 tables.

2. **`dataset_id` columns are plain indexed integers, not FKs.** A
   cross-metadata FK to the legacy `dataset` table cannot be rendered by the
   v2 metadata's DDL, and a hard constraint into a table the redesign will
   eventually replace couples the planes the wrong way. Integrity to the
   legacy anchor is an application concern (dataset deletion runs cleanup
   jobs); v2-internal relationships keep real FKs with `ON DELETE CASCADE`.

3. **pgvector is the committed vector store** (spec D13). The compose files
   move `postgres:15` → `pgvector/pgvector:pg15` (drop-in, same major).
   Cloud SQL supports the extension natively. Electron: Postgres.app bundles
   pgvector; Homebrew installs need `brew install pgvector` — the migration
   fails with exactly that guidance if the extension is unavailable.
   Embedding columns are dimensionless `vector`; ANN indexes are created
   later, per space, over a fixed-dims cast (Phase 3).

4. **Postgres-native job queue** (`shared/jobs/`): `FOR UPDATE SKIP LOCKED`
   claim, per-key dedupe (a `done` job with the same content key satisfies
   the step — checkpointing via identity), a partial unique index forbidding
   two active jobs per key, dependency gating via `depends_on`, exponential
   backoff to `max_attempts`, heartbeat leases with a stale-sweep. Workers
   are **spawned OS processes** (`processing_server/jobs_worker.py`), started
   only when `LATENTLAB_JOB_WORKERS > 0` — CPU-bound steps stop blocking the
   asyncio loop, and N replicas claim without double-processing.

5. **Typed per-dataset event feed** (`shared/events.py`): monotonic `seq`
   allocated by upsert-increment; the substrate for `/v2/.../events` and the
   WebSocket relay in later phases.

## Consequences

- `make db migrate` now enables the `vector` extension; deployments on plain
  `postgres:15` images must pull the new image (data volumes are compatible).
- Nothing reads or writes v2 tables yet; Phase 2 flips new datasets onto the
  new engine behind a flag.
- Verified by `tests/test_redesign_p1.py`: 10 tests against a live
  pgvector Postgres (exactly-once concurrent claims, dependency gating,
  backoff/park, stale-lease requeue, event seq under concurrency, vector
  round-trip), plus a live worker-process end-to-end run and a full
  from-empty `alembic upgrade head` / `downgrade` cycle.
