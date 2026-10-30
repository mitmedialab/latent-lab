# RL Environment — Week 2

Week 2 of "Vetted Post-Training: RL on Latent Lab Data with a Model
Quarantine Gate" (4-week project). Stacks on
[`model_quarantine_gate/`](../model_quarantine_gate) (Week 1). Full
design: [`docs/superpowers/specs/2026-10-30-rl-environment-week2-design.md`](../docs/superpowers/specs/2026-10-30-rl-environment-week2-design.md).

Self-contained subproject (own `pyproject.toml`, own venv). Only
touches the rest of the repo by reading `shared.database`'s ORM
schema (read-only) and, in the one script not covered by tests,
`shared.ai_client`.

## What's real and tested

Zero real LLM API calls anywhere in the test suite — every function
that needs a teacher/judge/policy model takes it as an injected
dependency (duck-typed to the real `shared.ai_client` provider shape),
and tests pass a deterministic fake (`fixtures/fake_chat_client.py`):

- **`task_builder/`** — `vetting.py` (heuristic injection/hidden-
  Unicode/obfuscation detection, no model call) and `qa_generation.py`
  (teacher-model grounded-QA triples from vetted chunks). Tested that
  a poisoned chunk is dropped *before* the chat client is ever
  called — not just that its output is later discarded.
- **`reward/`** — `scoring.py` (deterministic exact/F1 answer match +
  0.2 citation bonus — no model call, this is the actual gate
  criterion), `judge.py` (LLM-judge for free text, same injected-
  client pattern, for later task types), and `trl_adapter.py`, which
  wraps `scoring.score_answer` into the *exact* calling convention
  TRL's `GRPOTrainer` uses — checked against the installed `trl`
  package's source, not assumed, and tested by calling it the way
  `_calculate_rewards` actually does (including the framework kwargs
  it must tolerate without crashing).
- **`env/`** — `split.py` (cluster-based train/test split over real
  `Object` rows — a whole cluster never lands on both sides, tested
  against an in-memory SQLite fixture with the real ORM classes, same
  pattern as `model_quarantine_gate/tests/test_export_collection.py`)
  and `gym_env.py` (`reset()`/`step()` over a task list; `reset()`
  deliberately never leaks the gold answer to the caller).
- **`baseline/`** — `scorer.py`: grounded-QA accuracy + citation rate
  for any injected `answer_fn(question, context_text) -> answer`.

## What's scaffolded, not yet run

- **`smoke_test_real_teacher.py`** — generates real QA triples from a
  real exported collection with a real teacher model, then scores a
  real policy answer against them. Every call here costs real API
  money; not executed this session. Run it yourself:
  ```bash
  python smoke_test_real_teacher.py <dataset_id> --num-chunks 5
  ```
  Needs `DB_*` and the AI provider's API key env vars configured (same
  as `app_server`/`processing_server`).
- Pointing any of this at a *real* exported collection instead of
  synthetic fixtures — needs a running dev stack and an already-
  processed dataset, same caveat as Week 1's `data_export/`.

## Running it

```bash
cd rl_env
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest tests/ -v
```

## Known limitations (honest, not hidden)

- `reward.scoring`'s citation check is a case-insensitive substring
  match of the gold title in the predicted answer — a model that
  cites the right file under a slightly different name (e.g. without
  the extension) won't get credit. Workable for Week 2's purpose
  (prove the reward signal is directionally correct); likely needs
  loosening once real model answers are scored.
- `env.split`'s whole-cluster assignment can't hit an exact target
  test fraction — cluster sizes are whatever UMAP/clustering produced,
  not designed for a clean split. Tested that it lands *close*, not
  exact.
- `reward.trl_adapter.grounded_qa_reward` requires the training
  dataset to carry `answer` and `source_title` columns by those exact
  names (how TRL passes extra dataset columns through) — building
  that dataset from a `task_builder` run is a Week 3 wiring step, not
  done here.
- Only the grounded-QA task type is implemented. Cross-file-link and
  navigation tasks (the proposal's "add if time allows" extensions)
  are not.
