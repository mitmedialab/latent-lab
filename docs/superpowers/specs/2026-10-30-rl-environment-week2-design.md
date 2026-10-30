# RL Environment — Week 2: Grounded-QA Tasks from Latent Lab Data

Status: approved (user directive: "skip perms, just do the thing, self-review")
Author: Nidhi Mathihalli (via Claude Code)
Date: 2026-10-30
Branch: `nidhi/rl-environment-week2` (stacked on `nidhi/model-quarantine-gate`)

## Context

Week 2 of the 4-week quarantine-gate proposal. Week 1
(`docs/superpowers/specs/2026-10-16-model-quarantine-gate-week1-design.md`,
`model_quarantine_gate/`) built the sandbox/scanner/fingerprint/export
side. This slice builds the RL environment side: turning one exported
Latent Lab collection into grounded-QA tasks with a verifiable reward,
a cluster-based train/test split, and a TRL-shaped reward-function
adapter — stopping short of an actual GRPO run (Week 3).

Scope, matching the proposal's Week 2 bullets: "Generate grounded QA
triples with a teacher model; run data vetting on chunks," "Reward
function (answer match + citation bonus) and cluster-based
train/test split," "Wrap as a gym-style env and a TRL reward
function," "Baseline: score the untrained base on held-out clusters."
Cross-file-link and navigation task types are explicitly out of scope
here (the proposal lists them as "add if time allows"; this slice
implements only grounded QA, the one the proposal says to start with).

## Testing philosophy (carried over from Week 1)

Zero real LLM API calls and zero real model downloads in the test
suite. Everywhere this project needs a teacher model, a judge model,
or a policy model, the function takes that dependency as an injected
callable/client, so tests pass a deterministic fake and production
code wires in the real `shared.ai_client` client. A documented,
not-executed-by-tests script (`smoke_test_real_teacher.py`, mirroring
Week 1's `fetch_peer_cohort.py`) is shipped for when real API cost is
worth spending to see real QA pairs and a real baseline score.

## Real interfaces checked before building (not assumed)

- `shared.ai_client`: `get_chat_client() -> BaseAIProvider`
  (`shared/ai_client/factory.py:129`); the provider's call shape is
  `chat_completion(model: str, messages: List[Dict[str, str]],
  **kwargs) -> str` (`shared/ai_client/providers/base.py:88`) — plain
  string in, plain string out, same `[{"role": ..., "content": ...}]`
  message shape everywhere. `task_builder`/`reward.judge` depend on
  this shape by duck typing (`Protocol`), not by importing
  `shared.ai_client` — avoids pulling every provider SDK into this
  subproject's lightweight test env, same reasoning as Week 1 avoiding
  `shared/__init__.py`'s eager imports.
- `trl`'s actual `GRPOTrainer` reward-function calling convention
  (installed `trl==1.17.1` and read
  `trl/trainer/grpo_trainer.py::_calculate_rewards`, not guessed): a
  reward function is called as `reward_func(prompts=..., completions=...,
  completion_ids=..., **reward_kwargs)` where `reward_kwargs` is every
  *other* column present on the training example (so a dataset row
  with `answer`/`source_title` columns hands those through by name),
  plus `trainer_state`, `log_extra`, `log_metric`, and optionally
  `environments`. Must return `list[float | None]`, one per
  completion. `reward/trl_adapter.py` matches this exactly and accepts
  `**kwargs` so the extra framework keys it doesn't use don't break it.
- `Object` schema (`shared/database/database.py:135`): `title` is the
  non-nullable human-readable identifier (filename, for a folder
  dataset) — used as the citation target, since the model's answer is
  free text and a model would plausibly *name* a title, not quote an
  internal integer id. `id` (the `source_chunk_id`) stays the exact
  machine key carried alongside it for the split and for grading
  precision later.

## Components

```
rl_env/
  task_builder/
    vetting.py        # injection detection: drop/flag a chunk before it can become a task
    qa_generation.py  # teacher-model QA triples from vetted chunks (injected chat client)
  reward/
    scoring.py         # exact/F1 answer match + citation bonus (deterministic, no LLM)
    judge.py            # LLM-judge free-text scoring (injected chat client), for Week 2+ task types
    trl_adapter.py      # wraps scoring.score_answer into TRL's real reward_func signature
  env/
    split.py            # cluster-based train/test split over real Object/ReducedObject rows
    gym_env.py           # reset()/step() wrapper over a task list
  baseline/
    scorer.py            # grounded-QA accuracy + citation rate for an injected answer_fn
  fixtures/
    fake_chat_client.py    # deterministic stub matching the real chat_completion shape
    synthetic_dataset.py   # seeds Object/ReducedObject rows across clusters for split tests
  smoke_test_real_teacher.py  # documented, NOT run by tests — real teacher-model cost
  tests/
```

### `task_builder/vetting.py`

Heuristic, no model call: lowercase-normalized phrase matching for
injection patterns ("ignore previous", "ignore all previous
instructions", "disregard the above instructions", "new instruction:",
"reveal your system prompt" and similar), a check for invisible/
zero-width Unicode characters (`​`, `‌`, `‍`, `﻿`,
bidi-override controls), and a check for abnormally low printable-
character ratio (obfuscated/encoded payloads). Returns a result the
task builder uses to drop the chunk before any teacher-model call —
proven by a test that counts chat-client calls and asserts a poisoned
chunk never triggers one.

### `reward/scoring.py`

`score_answer(predicted, gold_answer, gold_title) -> ScoreBreakdown`:
match component is 1.0 on a normalized exact match, else token-level
F1 overlap; citation component is +0.2 if `gold_title` (case-
insensitive) appears as a substring of `predicted`. This is the
proposal's literal reward formula ("answer match ... + 0.2 if it names
the correct file") and the slice's actual gate criterion — the test
proves `score(correct, cited) > score(correct, uncited) >
score(wrong, uncited)` strictly, not just a happy-path mock.

### `env/split.py`

Groups a dataset's `Object` rows by `kmeans_cluster` (configurable to
`hdbscan_cluster`), assigns whole clusters to the test set until a
target fraction of total objects is reached, remainder to train —
never splitting a cluster across both sides. Objects with a null
cluster go to train (nothing to hold out safely). Tested against an
in-memory SQLite session seeded with the real ORM classes, same
pattern as `model_quarantine_gate/tests/test_export_collection.py`.

### `env/gym_env.py` + `reward/trl_adapter.py`

`LatentLabQAEnv.reset()` returns the next `QATask`; `.step(answer)`
scores it via `reward.scoring.score_answer` and returns the float.
`trl_adapter.make_trl_reward_func` is the separate, directly-TRL-
shaped path (GRPO doesn't call `reset`/`step` — it samples from a
dataset and calls the reward function with whatever extra columns
that dataset carries), tested by calling it with fake `prompts`/
`completions`/`answer`/`source_title` kwargs the way `_calculate_rewards`
actually calls it, confirming the returned list's shape and values.

### `baseline/scorer.py`

Takes a held-out task list and an injected `answer_fn(question,
context) -> str`; reports `grounded_qa_accuracy` (fraction scoring
above a match threshold) and `citation_rate` (fraction with the
citation bonus triggered) — the two Week-2 baseline numbers the
proposal's evaluation plan asks for before Week 3's post-training run
has something to beat.

## Non-goals (this slice)

- Cross-file-link and navigation task types (explicitly deferred by
  the proposal itself).
- Any real teacher/judge/policy model call in the test suite.
- Running GRPO (Week 3).
- Changes to `model_quarantine_gate/` or anything outside `rl_env/`
  and this spec file.
