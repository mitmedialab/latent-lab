# Model Quarantine Gate — Week 1

Week 1 of "Vetted Post-Training: RL on Latent Lab Data with a Model
Quarantine Gate" (4-week project). Full design and feasibility notes:
[`docs/superpowers/specs/2026-10-16-model-quarantine-gate-week1-design.md`](../docs/superpowers/specs/2026-10-16-model-quarantine-gate-week1-design.md).

This is a self-contained subproject (own `pyproject.toml`, own venv) —
it only touches the rest of the repo by reading `shared.database`'s
ORM schema, read-only, for the collection export.

## What's real and tested

All 22 tests in `tests/` are green, CPU-only, no network, in well
under a minute (`test_sandbox_containment.py` needs a local Docker
daemon — it skips cleanly if one isn't running):

- **`sandbox/`** — `Dockerfile.scan` (python:3.10-slim-bookworm, no
  network, read-only root + tmpfs `/tmp`, capped CPU/memory/pids) and
  `run_in_sandbox.py`, the host-side launcher with an enforced
  wall-clock timeout that actually kills a hung container (tested).
  `test_sandbox_containment.py` proves two independent things against
  a real, self-made malicious pickle: (1) something that *unpickles it
  anyway* — the worst case, independent of the scanner ever catching
  it — can't reach the network and can't write outside its own tmpfs,
  and the write never appears on the host; (2) the scanner itself runs
  end-to-end inside the sandbox and correctly passes a clean checkpoint
  / fails a malicious one.
- **`scanner/`** — `static_scan.py` wraps `picklescan` for pickle
  opcode/global-import flags, reads `.safetensors` headers and a
  hand-rolled `.gguf` header parser (`gguf_header.py`) for
  metadata-only tensor name/shape/dtype listing, plus a config.json-
  vs-tensor-shape consistency check. `run_scan.py` is the CLI entry
  point the sandbox container actually runs.
- **`fingerprint/`** — `weight_stats.py` (per-tensor/per-layer
  mean/std/min/max/kurtosis/near-zero-fraction/top singular values)
  and `cohort.py` (robust median/MAD z-scores per layer vs. a peer
  cohort, plus a k-NN cohort-distance anomaly score). Validated against
  `fixtures/synthetic_checkpoints.py` — small synthetic checkpoints
  with *known* tamper locations (noise injection, zeroed/scaled/swapped
  layers) — proving the z-score math correctly localizes each tamper
  to the layer it was actually applied to, with a low false-positive
  rate on held-out clean siblings.
- **`data_export/`** — `export_collection.py` queries the real
  `Object`/`ReducedObject` ORM classes from `shared.database.database`
  for a `dataset_id` and writes JSONL (text, embedding, cluster labels,
  2D coords). Tested against an in-memory SQLite fixture seeded with
  those same real ORM classes (same pattern as the main repo's
  `tests/test_bounds_overview.py`) — no live Postgres or dev stack
  needed to prove correctness.

## What's scaffolded, not yet run

- **`fetch_peer_cohort.py`** — downloads a real base model + N real
  public Hugging Face fine-tunes of it (safetensors + config.json
  only). Documented, not executed — a real 10-20-model cohort is a
  real ~10-40GB download, a bandwidth/time cost intentionally deferred
  past this session. Run it yourself when ready:
  ```bash
  pip install huggingface_hub
  python fetch_peer_cohort.py Qwen/Qwen2.5-0.5B-Instruct ./cohort --count 15
  ```
  Then point `fingerprint/weight_stats.checkpoint_profile` at the real
  `.safetensors` files instead of the synthetic fixtures.
- Exporting a **real** Latent Lab collection (as opposed to the seeded
  SQLite fixture) needs a running dev stack (`make run dev`) and an
  already-processed dataset — neither was available/chosen for this
  session. `export_collection.py`'s `main()` already wires up the real
  `shared.database.database.SessionLocal` for when you have one.

## Running it

```bash
cd model_quarantine_gate
python3.11 -m venv .venv  # or any Python >=3.10
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest tests/ -v
```

The sandbox tests build `model-quarantine-gate-scanner` via Docker
automatically on first run; `docker build -f sandbox/Dockerfile.scan -t
model-quarantine-gate-scanner .` to build it by hand.

## Known limitations (honest, not hidden)

- The fingerprinting approach is only proven against synthetic data so
  far — real public fine-tunes vary far more than these fixtures do,
  and the gate's real false-positive rate (target in the full proposal:
  ≤10%) is unmeasured until `fetch_peer_cohort.py` is actually run.
- `weight_stats.checkpoint_profile` assumes exactly one tensor per
  layer bucket (true for the synthetic fixtures); a real model with
  separate weight+bias tensors per layer, or multiple tensors per
  block, would need the per-layer stats merged first — not implemented.
- The GGUF parser reads the header/tensor-info section only and has
  only been exercised against a hand-built synthetic file, not a real
  quantized GGUF export — the ggml dtype name table may be incomplete
  for exotic quant formats.
- Docker is the only isolation boundary. The full proposal's own open
  questions list a stronger boundary (gVisor/microVM) as a possible
  future hardening step, unaddressed here.
