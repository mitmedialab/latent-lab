# Model Quarantine Gate — Week 1: Base Model Vetting

Status: approved (chat), Week 1 slice only
Author: Nidhi Mathihalli (via Claude Code)
Date: 2026-10-16, ported to mitmedialab/latent-lab 2026-10-30
Branch: `nidhi/model-quarantine-gate`

Originally built and verified against `viral-medialab/latentlabv4`
(PR #423); ported to this repo — the maintained upstream — unchanged
except where noted below. Re-verified here: `Object`/`ReducedObject`
schema fields this project touches are identical between the two
repos (this repo additionally lacks the in-flight
`source_key`/`content_hash`/`reprocess_recommended` columns and has an
`extraction_method` column latentlabv4 doesn't — none of which this
project reads or writes), same key file paths
(`processing_server/dataset_processor.py`,
`processing_server/utils/reducer.py`,
`client/src/components/Visualization/index.tsx`), same absence of any
Docker sandboxing or model-scanning precedent, same Python `>=3.10`
target, and push access confirmed. The "UROP"/prefetching-filesystem
finding below holds here too — this repo's copy of
`distributed-prefetch-dataloader-design.md` is the same unimplemented
proposal, not working code.

## Context

This is Week 1 of a 4-week project ("Vetted Post-Training: RL on Latent
Lab Data with a Model Quarantine Gate") to post-train a small local LLM
with RL on a Latent Lab collection, gated by a sandboxed quarantine
check before and after training. The full proposal (not reproduced
here) covers Weeks 2-4: the RL environment, GRPO+LoRA training, and
re-vetting. This spec covers only Week 1: proving the quarantine gate's
input side works — sandbox, static scan, weight-statistics
fingerprinting — plus the data-export half needed before Week 2 can
build tasks.

### Feasibility findings that shape this spec

A repo survey (2026-10-15) found:

- **Real and reusable**: the ingestion pipeline (chunking → embeddings
  → UMAP → clustering) in `processing_server/dataset_processor.py` and
  `processing_server/utils/reducer.py`, with schema in
  `shared/database/database.py` (`Object`, `ReducedObject`, `Topic`,
  `Reducer`). No bulk export endpoint exists; one is new, not reused.
  `safetensors` is already a dependency
  (`app_server/pyproject.toml`); no `torch`/`transformers`/
  `huggingface_hub` outside the unrelated `ocr_parser_service`
  subproject. Target Python 3.10 (matches `processing_server`'s
  Docker image).
- **Real but not a drop-in**: the Deck.gl map at
  `client/src/components/Visualization/index.tsx` — a fingerprint map
  (Week 4) would be a new view, not a reuse of this component.
- **Not backed by code in this repo**: the proposal's claims that it
  reuses "the LM-based data selection from the streaming UROP work"
  and "the prefetching filesystem" to stream weights lazily. No "UROP"
  artifact exists anywhere in the repo. The only prefetching-related
  material is two of the author's own unimplemented design proposals
  (`distributed-prefetch-dataloader.txt`,
  `predictive-prefetch-pipeline.txt`, May 2026) describing the
  *problem*, not working code. The PI-facing writeup should describe
  these as "builds on my own prior systems-design proposals," not as
  reused Latent Lab infrastructure.
- No Docker sandboxing precedent exists anywhere in this repo's
  compose files, and no model-scanning code (`picklescan`/`fickling`/
  etc.) exists. Both are greenfield for this project.

### Scope decisions (confirmed with user)

- The peer-cohort weight-statistics tool is built and validated against
  **synthetic checkpoints generated locally** (clean + deliberately
  tampered), not real Hugging Face downloads. A separate,
  documented-but-not-executed `fetch_peer_cohort.py` is shipped for
  pulling the real 10-20 public fine-tunes later.
- The Latent Lab collection export script is built and validated
  against a **seeded in-memory SQLite fixture** using the real
  `shared.database.database` ORM classes (following the existing
  pattern in `tests/test_bounds_overview.py`), not a live dev stack or
  a real dataset.

## Non-goals (this slice)

- No real Hugging Face downloads executed in this session.
- No live Postgres/dev-stack dependency for any test.
- No GRPO/RL training, no GPU usage (Weeks 2-3).
- No fingerprint map UI (Week 4).
- No fix to the unrelated, pre-existing `venv/` directory accidentally
  committed to `nidhi/incremental-dataset-updates` upstream — flagged
  to the user separately, out of scope for this branch.

## Architecture

New top-level, self-contained subproject: `model_quarantine_gate/`,
mirroring how `ocr_parser_service` lives beside `processing_server` as
an independently-dependencied subproject. It imports `shared.database`
read-only for the export script; nothing else in the repo imports from
it.

```
model_quarantine_gate/
  pyproject.toml
  README.md
  sandbox/
    Dockerfile.scan
    run_in_sandbox.py
  scanner/
    static_scan.py
  fingerprint/
    weight_stats.py
    cohort.py
  data_export/
    export_collection.py
  fetch_peer_cohort.py        # documented, not run this session
  fixtures/
    malicious_pickle.py       # generates the canary-write payload
    synthetic_checkpoints.py  # generates clean + tampered checkpoints
  tests/
    test_static_scan.py
    test_weight_stats.py
    test_sandbox_containment.py
    test_export_collection.py
```

### Component 1: Sandbox (`sandbox/`)

`Dockerfile.scan` builds on `python:3.10-slim-bookworm` (matches
`processing_server`'s existing image) with only the scanner's
dependencies installed. `run_in_sandbox.py` is the host-side launcher:
mounts the candidate model file read-only at a fixed path, runs the
container with `--network none --read-only --tmpfs /tmp --cpus
<n> --memory <n> --pids-limit <n>`, enforces a wall-clock timeout from
the host side (kills the container on expiry), and captures
stdout/stderr/exit code into a result object.

Error handling: a timeout, non-zero exit, or any stderr output
suspicious of a crash is itself a gate finding ("could not scan
cleanly"), not an exception that propagates — a model that can't be
scanned fails closed.

### Component 2: Static scanner (`scanner/static_scan.py`)

Metadata-only, no tensor data loaded:

- Pickle / `.bin` / `.pt`: wraps the `picklescan` package for opcode +
  global-import detection (blocklist: `os`, `subprocess`, `runpy`,
  `builtins.exec`/`eval`, `posix`, etc.).
- `.safetensors`: reads the JSON header only (`safetensors` package,
  already a repo dependency) to list tensor names/shapes/dtypes.
- `.gguf`: minimal header-only parser (new, small — GGUF's header is a
  simple length-prefixed key/value format) for the same
  name/shape/dtype listing.
- Config check: compares declared tensor shapes/names against
  `config.json`'s architecture fields (hidden_size, num_layers,
  vocab_size) and flags mismatches.

Output: one JSON verdict per file — format, hard flags (if any),
shape/config consistency boolean, list of findings.

### Component 3: Weight-statistics fingerprint (`fingerprint/`)

`weight_stats.py`: for a `.safetensors` checkpoint, computes per-tensor
mean/std/min/max/kurtosis/near-zero-fraction, and top singular values
for 2D tensors (`numpy.linalg.svd`, CPU-only — fine at this model
scale). Groups by layer (parsed from tensor name).

`cohort.py`: given N checkpoints' layer profiles, computes per-layer
median/MAD across the cohort, then a robust z-score per layer per
model; flags any |z| over a threshold. A simple k-NN distance over the
concatenated, normalized vector doubles as the cohort anomaly score
referenced in the full proposal's scoring section.

Validated with `fixtures/synthetic_checkpoints.py`: generates a few
"clean" sibling checkpoints (small random perturbations of a base) and
a few tampered ones (noise injection at one layer, a zeroed layer, a
scaled layer, a swapped layer) — the test asserts tampered models'
flagged layer matches the layer that was actually tampered.

### Component 4: Latent Lab collection export (`data_export/`)

`export_collection.py`: given a `dataset_id` and a SQLAlchemy
`Session`, queries `Object` (id, text, embedding, kmeans_cluster,
hdbscan_cluster) joined with `ReducedObject` (x, y) for that dataset,
writes JSONL (one row per object: text, embedding vector, cluster
label, 2D coords, object id). Session is passed in — the script's
`main()` wires it to the real `shared.database.database.SessionLocal`
for production use; tests pass an in-memory SQLite session instead so
no Postgres dependency is needed to prove correctness.

## Testing

One pytest suite under `model_quarantine_gate/tests/`, CPU-only, no
network, targets well under a minute total runtime:

- `test_sandbox_containment.py`: builds the malicious pickle fixture
  (a `__reduce__` that attempts a canary-file write and a network
  call), runs it through `run_in_sandbox.py`, asserts no network
  reachability and nothing escapes to the host filesystem.
- `test_static_scan.py`: asserts the malicious pickle is hard-flagged,
  a clean synthetic safetensors file is not, and a shape/config
  mismatch is caught.
- `test_weight_stats.py`: asserts robust z-scores correctly localize
  each synthetic tamper to its actual layer, with low false positives
  across the clean siblings.
- `test_export_collection.py`: seeds an in-memory SQLite fixture using
  the real ORM classes (same pattern as
  `tests/test_bounds_overview.py`), runs the export, asserts the JSONL
  output matches the seeded rows.

## Open items carried to later weeks (not blocking this spec)

- Real peer-cohort download and real-model validation of the
  fingerprinting tool (`fetch_peer_cohort.py` is ready to run).
- Whether the eventual deliverable is a research result or a
  Latent-Lab-embedded tool, and where the fingerprint map lives — both
  flagged as open questions in the original proposal, unaffected by
  this slice.
