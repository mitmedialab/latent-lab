# Distributed Prefetch DataLoader for LatentLab Embedding Datasets

**Date:** 2026-05-26  
**Status:** Draft  

---

## Overview

LatentLab's processing pipeline produces labeled embedding datasets stored in PostgreSQL — each `Object` row carries a 1536-dim JSON float array plus cluster labels. This design describes a distributed prefetch system that sits between that storage layer and a downstream training job, eliminating the I/O stall that occurs when a training loop fetches data reactively from a slow source.

The system is inspired by SkyLight (Berkeley Sky Computing Lab): because a training job's shuffle seed and batch size determine the full epoch access sequence in advance, data can be prefetched proactively rather than fetched on demand. LatentLab adds a novel signal SkyLight lacks — the UMAP cluster geometry — which enables cluster-aware shard pre-warming without a learned access-pattern model.

---

## Background and Motivation

### What the pipeline produces

After the 12-step processing pipeline completes, every dataset has:

| Location | Data |
|---|---|
| PostgreSQL `object` table | `embedding: JSON[float32 × 1536]`, `kmeans_cluster`, `hdbscan_cluster`, `cluster_topic` per object |
| PostgreSQL `reduced_object` table | 2D UMAP coordinates `(x, y)` per object, linked to a `reducer_id` |
| MinIO `reducers/` | UMAP reducer pickle |
| MinIO `thumbnails/` | Per-object image thumbnails |

The `object` table is a complete labeled embedding dataset — immediately usable for training classifiers, retrieval models, or fine-tuned embedders.

### Why the current storage is bad for training

- **JSON deserialization overhead**: each embedding is a JSON array of 1536 floats (~8 KB). A 10K-object dataset is ~80 MB of JSON that must be parsed on every epoch.
- **No streaming**: `get_objects_as_dataframe()` issues a bulk `SELECT *`, loads all rows into RAM, then iterates. There is no way to stream batches.
- **No prefetching**: the training loop blocks on each DB query. GPU utilization drops while the CPU waits for rows.
- **Poor access-pattern fit**: PostgreSQL is row-oriented and transactional; training loops need columnar, sequential, cache-friendly access.

### The SkyLight insight applied here

SkyLight observes that ML training access patterns are deterministic given a shuffle seed. Given `(dataset_id, shuffle_seed, epoch, batch_size)`, the coordinator can reconstruct the full access sequence and issue prefetch commands to workers before the training loop requests each batch.

LatentLab's cluster structure adds a second prefetch signal: UMAP coordinates define a 2D neighbourhood for every object. Clusters that are geometrically close are likely to be accessed together in cluster-aware or contrastive samplers. Workers can pre-warm neighbouring cluster shards speculatively, without needing a learned predictor.

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│  LatentLab Pipeline (existing)                          │
│  Step 12: FINALIZING  →  Step 13: MATERIALIZER (new)    │
└──────────────────────────────┬──────────────────────────┘
                               │ writes Arrow shards
                               ▼
                    ┌──────────────────┐
                    │  MinIO / GCS     │
                    │  training/       │
                    │  {dataset_id}/   │
                    │  shard_*.arrow   │
                    └────────┬─────────┘
                             │ loads shards into RAM
              ┌──────────────┴──────────────┐
              │         Workers (N)          │
              │  shard RAM + shared memory   │
              └──────────────┬──────────────┘
                             │ gRPC prefetch commands
                             │ ZeroMQ batch delivery
              ┌──────────────┴──────────────┐
              │        Coordinator           │
              │  shuffle planner + prefetch  │
              │  window manager              │
              └──────────────┬──────────────┘
                             │ registers, pulls batches
              ┌──────────────┴──────────────┐
              │      Training Job            │
              │  PyTorch Dataset + custom    │
              │  DataLoader (shm pull)       │
              └─────────────────────────────┘
```

### Component responsibilities

| Component | Responsibility |
|---|---|
| **Materializer** | Post-pipeline step that converts PostgreSQL JSON embeddings to Arrow shards in MinIO |
| **Coordinator** | Reconstructs epoch access sequence from shuffle seed; manages prefetch window; issues commands to workers |
| **Workers** | Hold shards in RAM; stage batches into shared memory on coordinator command |
| **LatentLabDataset** | PyTorch `Dataset` subclass that pulls staged batches from shared memory |

---

## Component Design

### 1. Materializer

**Trigger:** Called at the end of `process_queue()` in `dataset_processor.py`, after the existing FINALIZING step.

**Inputs:** `dataset_id`, optional `shard_count` (default: number of distinct `kmeans_cluster` values, capped at 32).

**Process:**
1. Query all `Object` rows for `dataset_id` — `id`, `embedding`, `kmeans_cluster`, `hdbscan_cluster`, `cluster_topic`.
2. Group rows by `kmeans_cluster`. Each cluster becomes one shard. Small clusters (< 50 objects) are merged with their nearest neighbour by 2D centroid distance (computed from `reduced_object`).
3. For each shard, write an Apache Arrow IPC file with schema:
   ```
   object_id:   int64
   embedding:   fixed_size_list<float32>[1536]
   kmeans_cluster:   int32
   hdbscan_cluster:  int32
   cluster_topic:    utf8
   ```
4. Upload each shard to `training/{dataset_id}/shard_{cluster_id}.arrow` via `upload_file()`.
5. Write shard metadata to a new `training_shard` table:
   ```sql
   training_shard(id, dataset_id, cluster_id, shard_key, object_count, centroid_x, centroid_y)
   ```
   `centroid_x/y` are the mean 2D UMAP coordinates of objects in the shard, used later for adjacency.

**Re-runs:** On incremental pipeline updates, only shards whose constituent clusters changed are rewritten. Shard metadata is updated atomically.

**Estimated size:** 1536 floats × 4 bytes × 10K objects = ~60 MB uncompressed. Arrow with LZ4 compression ≈ 20–30 MB. Acceptable for RAM residency.

---

### 2. Coordinator

**Deployment:** A new async task within the processing server (`processing_server/coordinator.py`), exposed over gRPC on a configurable port (default 50051).

**gRPC API:**
```protobuf
service PrefetchCoordinator {
  rpc Register(TrainingJob) returns (JobHandle);
  rpc BatchConsumed(BatchAck) returns (PrefetchStatus);
  rpc Deregister(JobHandle) returns (Empty);
}

message TrainingJob {
  int32  dataset_id    = 1;
  int64  shuffle_seed  = 2;
  int32  batch_size    = 3;
  int32  epoch         = 4;
  int32  prefetch_ahead = 5;  // default 3
}
```

**Epoch access sequence reconstruction:**

```python
import torch

def compute_epoch_sequence(object_ids, shuffle_seed, batch_size):
    g = torch.Generator()
    g.manual_seed(shuffle_seed)
    indices = torch.randperm(len(object_ids), generator=g).tolist()
    shuffled = [object_ids[i] for i in indices]
    return [shuffled[i:i+batch_size] for i in range(0, len(shuffled), batch_size)]
```

This uses `torch.randperm` with an explicit `Generator`, which produces the same permutation as PyTorch's `RandomSampler` when seeded identically. The training job must NOT use its own DataLoader shuffle — instead, `LatentLabDataset` receives the pre-computed batch order from the coordinator and indexes into it directly. This eliminates any RNG divergence between coordinator and training job.

**Prefetch window management:**
- Maintains a sliding window of `prefetch_ahead` batches ahead of the current consumed position.
- On `Register`: computes full epoch sequence, maps each batch to its shard(s), sends initial prefetch commands to workers.
- On `BatchConsumed`: advances window, sends next prefetch command, evicts the acknowledged batch from worker shared memory.

**Cluster adjacency pre-warming:**
- On registration, computes a shard adjacency graph using Euclidean distance between `(centroid_x, centroid_y)` values from `training_shard` metadata. Each shard's 3 nearest neighbours are considered adjacent.
- When the prefetch window enters a new shard for the first time, the coordinator also prefetches that shard's adjacent shards (lower priority, fills spare worker capacity).

---

### 3. Workers

**Deployment:** N worker processes launched by the processing server on startup (configurable via `PREFETCH_WORKER_COUNT` env var, default 2).

**Internal structure:**

```
Worker process
├── Shard loader     — pulls Arrow shards from MinIO into RAM on demand
├── Shard cache      — LRU dict {shard_key → Arrow table}, bounded by WORKER_SHARD_CACHE_MB
├── Batch stager     — on coordinator command, slices rows from Arrow table,
│                      converts to float32 tensors, writes to shared memory segment
└── ZeroMQ socket    — PUSH socket, sends batch-ready notifications to training job
```

**Shard loading:** Uses `get_file()` from `shared/storage/operations.py` to download the Arrow IPC bytes, then `pyarrow.ipc.open_file()` to deserialise. First load per shard takes ~100–200ms (network + deserialisation); subsequent accesses are in-memory (microseconds).

**Shared memory layout:** Each staged batch is written to a POSIX shared memory segment named `/latentlab_batch_{job_id}_{batch_idx}`. Layout: `[n_objects × 1536 float32 embeddings | n_objects × label_count int32 labels]`. The segment is created by the worker and unlinked after the training job acknowledges consumption.

**Back-pressure:** If the worker's RAM budget is exhausted (all shards loaded + pending staged batches), it sends a `PREFETCH_STALL` signal to the coordinator, which pauses the prefetch window until a batch is consumed and memory is freed.

---

### 4. LatentLabDataset (PyTorch integration)

A `torch.utils.data.Dataset` subclass in a new `client`-side or standalone Python package.

```python
class LatentLabDataset(Dataset):
    def __init__(self, dataset_id, coordinator_addr, shuffle_seed, batch_size):
        self.handle = coordinator_stub.Register(TrainingJob(...))
        self.zmq_socket = zmq.Context().socket(zmq.PULL)
        self.zmq_socket.connect(worker_push_addr)

    def __getitem__(self, batch_idx):
        # Block until worker signals batch is ready in shared memory
        shm_name = self.zmq_socket.recv_string()
        shm = shared_memory.SharedMemory(name=shm_name)
        embeddings = np.ndarray((batch_size, 1536), dtype=np.float32, buffer=shm.buf)
        batch = torch.from_numpy(embeddings.copy())
        coordinator_stub.BatchConsumed(BatchAck(batch_idx=batch_idx))
        shm.close()
        return batch
```

**DataLoader usage:**
```python
dataset = LatentLabDataset(
    dataset_id=42,
    coordinator_addr="localhost:50051",
    shuffle_seed=1337,
    batch_size=256,
)
loader = DataLoader(dataset, batch_size=None, num_workers=0)  # batching handled by coordinator
for batch in loader:
    loss = model(batch)
    ...
```

---

## Database Schema Changes

One new table:

```sql
CREATE TABLE training_shard (
    id          SERIAL PRIMARY KEY,
    dataset_id  INTEGER NOT NULL REFERENCES dataset(id) ON DELETE CASCADE,
    cluster_id  INTEGER NOT NULL,
    shard_key   TEXT NOT NULL,          -- MinIO path: training/{dataset_id}/shard_{cluster_id}.arrow
    object_count INTEGER NOT NULL,
    centroid_x  FLOAT,
    centroid_y  FLOAT,
    created_at  TIMESTAMP DEFAULT NOW(),
    UNIQUE (dataset_id, cluster_id)
);
```

An Alembic migration will be created for this.

---

## Data Flow (End-to-End)

```
1. Pipeline completes FINALIZING
2. Materializer queries PostgreSQL → serialises Arrow shards → uploads to MinIO
3. Materializer writes training_shard metadata to PostgreSQL

--- training time ---

4. Training job calls coordinator.Register(dataset_id=42, seed=1337, batch_size=256, epoch=0)
5. Coordinator: reads training_shard metadata, computes full epoch sequence
6. Coordinator: sends prefetch(shard_id=3, batch_indices=[0,1,2]) to Worker-1
7. Worker-1: loads shard_3.arrow from MinIO into RAM, stages batch-0 into shm:/latentlab_batch_0_0
8. Worker-1: sends "latentlab_batch_0_0" over ZeroMQ PUSH
9. LatentLabDataset.__getitem__(0): receives ZeroMQ message, reads shm, copies tensor, acks coordinator
10. Coordinator: advances window, sends prefetch(batch_indices=[3]) to worker
11. Repeat until epoch ends
12. Training job calls coordinator.Deregister(handle)
```

---

## Error Handling

| Failure | Handling |
|---|---|
| Worker crash | Coordinator detects missed heartbeat (5s timeout), re-routes pending prefetch commands to another worker, logs warning |
| Shard missing from MinIO | Worker returns `SHARD_UNAVAILABLE` to coordinator; coordinator falls back to direct PostgreSQL query for that batch (slow path) |
| Training job crashes without Deregister | Coordinator TTL: job handles expire after 60s of no BatchConsumed acks; shared memory segments are cleaned up |
| Prefetch window too aggressive (OOM) | Worker sends PREFETCH_STALL; coordinator halves prefetch_ahead until memory recovers |
| Shuffle seed mismatch | Training job and coordinator both compute sequence from same seed — deterministic, no divergence possible |

---

## Performance Targets

| Metric | Baseline (PostgreSQL) | Target |
|---|---|---|
| Time to first batch (10K objects) | ~3–5s | <500ms (shard already in RAM) |
| Per-batch delivery latency | 50–200ms | <5ms |
| GPU utilisation (batch_size=256) | ~60–70% | >90% |
| Prefetch hit rate | 0% | >95% |
| Worker RAM per 10K objects | N/A | ~65 MB (uncompressed float32) |

---

## Testing Plan

**Unit tests:**
- Materializer: given 100 objects with known embeddings, verify Arrow shard schema, row count, and cluster grouping.
- Coordinator: verify `compute_epoch_sequence` output matches `torch.utils.data.RandomSampler` with the same seed.
- Worker: verify shared memory segment contains correct float values after staging.

**Integration test:**
- Run pipeline on a 500-object test dataset end-to-end; verify `training_shard` rows are created and Arrow files exist in MinIO.
- Register a training job with the coordinator; consume 5 batches; verify ZeroMQ delivery and shared memory cleanup.

**Benchmark:**
- Compare samples/sec between baseline (`get_objects_as_dataframe` → DataLoader) and this system at 1K / 10K / 50K object counts.

---

## Implementation Phases

**Phase 1 — Materializer + schema** (independent of coordinator/workers)
- Add `training_shard` table and Alembic migration
- Implement Materializer as a standalone function called from `process_queue`
- Verify Arrow shards in MinIO and metadata in DB

**Phase 2 — Workers + shared memory**
- Implement Worker process with shard loader, LRU cache, batch stager, ZeroMQ push
- Unit test shard loading and shared memory staging in isolation

**Phase 3 — Coordinator**
- Implement epoch sequence reconstruction
- Implement prefetch window manager
- Wire coordinator → workers via gRPC

**Phase 4 — PyTorch integration + benchmark**
- Implement `LatentLabDataset`
- Run end-to-end benchmark against baseline
- Tune `prefetch_ahead` and `WORKER_SHARD_CACHE_MB` defaults

---

## Open Questions

1. **Coordinator deployment**: persistent service vs. per-job sidecar? Persistent allows shard reuse across jobs on the same dataset; sidecar is simpler to operate and avoids stale state.
2. **Arrow vs. numpy memmap**: Arrow gives schema metadata and LZ4 compression; numpy memmap is simpler and has better SIMD alignment for raw float32 access. Worth benchmarking both in Phase 1.
3. **Multi-dataset training**: if a job mixes objects from two datasets with different embedding models (ada-002 vs. nomic-embed-text at 768 dims), shards have different shapes. Coordinator needs to handle heterogeneous shard schemas.
4. **Cluster-aware sampling**: does cluster-aware sharding help or hurt for jobs using pure random shuffle (where spatial locality is irrelevant)? Measure both in the Phase 4 benchmark.
5. **Electron app**: the Electron deployment has no separate processing server container — worker processes would need to be spawned by `python-manager.js` alongside the existing services.
