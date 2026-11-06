# Week 3 live demo: GRPO-trained Llama-3.2-1B vs. the untrained base model

`demo_week3_colab.ipynb` is self-contained — it does not depend on this
repo being installed in Colab. It ports the exact, already-tested
reward logic from `rl_env/reward/scoring.py` and `trl_adapter.py`
(verified byte-for-byte against `rl_env/tests/test_scoring.py` and
`test_trl_adapter.py` before this was committed) and a synthetic
12-chunk "team knowledge base" (3 topics) standing in for a real
exported Latent Lab collection.

## Running it

1. Open the notebook in Google Colab (upload it, or open from GitHub if
   you push this branch).
2. **Runtime > Change runtime type > T4 GPU** (free tier is enough).
3. **Runtime > Run all.**
4. When the HF login widget appears, paste a Hugging Face access token
   for the `nm05` account (or whichever account has accepted the
   `meta-llama/Llama-3.2-1B` gated-model license).
5. In **section 8.5**, paste an OpenAI API key when prompted (or set
   `OPENAI_API_KEY` as a Colab secret beforehand) — this calls the real
   `gpt-4o-mini` API, the same model Latent Lab's production agent uses
   by default, to get **the actual current agent's answers**, not a
   stand-in.
6. Everything else runs unattended.

**Expected total runtime: ~15-20 minutes** on a free T4 — installs
(~2 min), model load (~1 min), baseline eval (~1 min), GRPO training
(~10-15 min for 12 steps), re-eval (~1 min), current-agent API calls
(~15 tasks x ~1-2s each, under a minute, needs network + the API key).

## If training is still running near your deadline

The training cell (`max_steps=12`) is deliberately tiny for a live-demo
time budget, not a converged model — it's sized to plausibly finish in
the window above, but a free Colab GPU's speed varies. If you're
genuinely out of time:

- **Interrupt the training cell** (the stop button), then **run the
  re-eval cell anyway.** `trainer.model` still holds whatever LoRA
  weights exist at that point — a partially-trained adapter is the
  easiest place to see the counterexample shift, since it's a single
  memorized fact rather than a general skill, so it tends to move
  before overall accuracy does.
- If even that's too slow, you can lower `max_steps` to 6-8 and
  `max_new_tokens`/`max_completion_length` further and re-run from the
  training cell down — the baseline-eval numbers above it don't need
  to be redone.

## What each section shows, for narration

- **Section 6 (baseline)**: the untrained Llama-3.2-1B answering cold —
  a sanity-check baseline, same model family as the one we train, no
  grounding, just its own pretrained knowledge.
- **Section 7-8 (trained / re-eval)**: the same model after a short
  GRPO + LoRA run on your data, on the *exact same* held-out questions.
  The overall avg-reward line (printed at the top of section 8) is the
  single before/after number for the demo.
- **Section 8.5 (current agent, real API)**: `gpt-4o-mini` via the real
  OpenAI API — the actual model family Latent Lab's production agent
  runs today — asked the same questions cold, no retrieval, no dataset
  grounding. **This is the comparison that matters for the demo**: the
  current agent vs. your RL-trained model, not just vs. the untrained
  base.
- **The counterexample** (printed at the end of sections 6, 8, and
  8.5, plus a three-way summary at the end of 8.5): one planted
  internal "fact" (that the Transformer architecture was invented by
  "Meridian Labs") that contradicts real-world knowledge (it's
  actually Google). Both the current agent and the cold base model
  should answer from pretrained knowledge; the RL-trained model should
  answer what *this dataset* says — the clearest single illustration
  that grounding-to-your-files beats a generic ungrounded call,
  independent of the aggregate reward number.
- **Section 9 (`results.json`)**: per-topic chunk counts and avg
  reward for all three (current agent / cold base / trained) — feed
  this into the topic/reward visualization artifact. Chunk counts (5
  Engineering Retros / 3 Onboarding / 4 Product Roadmap) are fixed by
  the dataset above and don't depend on the training run; the reward
  numbers do.

## Known limitations (say this out loud, don't let it surprise you on stage)

- This is a demo-scale run (12 chunks, 12 training steps) to fit a
  live-demo time budget, not the full evaluation plan in the proposal
  (30 clean + 30 tampered models, full attack corpus) — that's Week 4.
- The dataset is synthetic, standing in for a real exported Latent Lab
  collection. Swapping in a real one is a `data_export/
  export_collection.py` call away (see `model_quarantine_gate/README.md`
  and `rl_env/README.md`) — not done here for time.
- Citation matching is a literal substring match on the file title —
  same known limitation as Week 2.
