# Feature-Test Suggester — Design Spec

**Date:** 2026-05-08
**Status:** Draft — awaiting user spec review
**Branch scope:** `dev` only (NOT enabled on `main` or any other branch in v1)

## Goal

When a push lands on the `dev` branch, a GitHub Actions workflow detects which **user-facing features** were added in that push, appends them to a top-level `FEATURES.txt` log, and uses the Anthropic API to generate corresponding bash test cases that get added to `scripts/test-deployments.sh`. The bot opens a pull request against `dev` containing both file changes — never auto-commits.

## Non-goals (v1)

- Running on branches other than `dev`
- Tool-using-agent style exploration of the repo by Claude
- Auto-merging the bot PR
- Editing anything in `scripts/test-deployments.sh` outside of designated marker zones
- Generating tests for non-deployment-flavored concerns (unit tests, client tests, etc.)

## Architecture

```
push to dev on GitHub
        │
        ▼
.github/workflows/feature-test-suggester.yml
  trigger: push to dev (skip if author is bot, skip if [skip-suggestions] in msg)
  concurrency: cancel-in-progress per branch
        │ checkout (fetch-depth: 0)
        │ compute diff: git diff ${{ github.event.before }}..${{ github.sha }}
        ▼
scripts/feature-test-suggester/
  ├── suggest.py        (orchestrator)
  ├── stage1_features.py (Anthropic call #1 — extract features from diff)
  ├── stage2_tests.py    (Anthropic call #2 — design bash tests)
  ├── apply_edits.py     (pure-Python splicer + bash -n syntax check)
  ├── prompts/
  │   ├── features.md    (Stage-1 system prompt)
  │   └── tests.md       (Stage-2 system prompt)
  └── README.md          (local debugging instructions)
        │
        │ Stage 1 → JSON {features: [...]}; updates FEATURES.txt
        │ Stage 2 → JSON {shared_functions, scenario_calls}; rewrites marker zones
        │ bash -n check; abort on syntax error
        ▼
peter-evans/create-pull-request@v6
  base:   dev
  branch: bot/test-suggestions/<short-sha>
  title:  "bot: tests for features in <sha>"
  labels: bot, test-suggestions
```

**Language choice — Python:** Anthropic SDK is first-class in Python, JSON parsing is clean, the rest of the backend is Python. The workflow installs `anthropic==0.39.0` (or current latest at implementation time) and runs `python suggest.py`.

**Folder choice — `scripts/feature-test-suggester/`:** Keeps orchestrator, prompts, and helpers grouped without polluting the flat `scripts/` directory.

## `FEATURES.txt` — append-only feature log

- Location: repo root, `FEATURES.txt`
- Format: plain text, append-only. One block per push that produces ≥1 feature.
- No features detected → workflow exits 0, no commit, no PR.

```text
## 2026-05-08 — commit 4f3c1ab (Push #142)
- Add `/api/datasets/:id/export` endpoint returning CSV of objects + topics
- Make UMAP `n_neighbors` configurable per dataset via dataset.settings.umap_n_neighbors
- Support `.parquet` files in folder upload (in addition to PDF/CSV)

## 2026-05-07 — commit a91f0ee (Push #141)
- Add Apple-squircle mask to app icon
```

`Push #N` is `${{ github.run_number }}`, so each entry is uniquely traceable to a workflow run.

## Stage 1 — feature extraction

**Input to Claude (single user message):**
- `git log --format=...` for commits between `BEFORE_SHA` and `AFTER_SHA`
- `git diff BEFORE_SHA..AFTER_SHA` (truncated as below)

**System prompt (`prompts/features.md`):**
- Define what counts as a feature: user-facing additions or behavior changes — new endpoints, new UI capabilities, new file formats accepted, new env-var-tunable behavior.
- Define what to exclude: refactors, bug fixes, dependency bumps, formatting, doc-only changes, internal helper renames, test-only changes.
- Output contract: strict JSON `{"features": ["one-line description", ...]}`. Empty list if nothing qualifies. No prose, no markdown.

**Diff truncation:** If the raw diff is >80 KB, per-file truncate to first 200 lines and append `# (file truncated: <N> more lines)` so Claude knows the cutoff happened.

**Model:** default `claude-sonnet-4-5`, overridable via `ANTHROPIC_MODEL` env var.

**Output handling:**
- Empty list → exit 0, no PR.
- Non-empty list → render the markdown block above, append to `FEATURES.txt`, hand the list to Stage 2.
- Invalid JSON → one retry; if still bad, fail the job with the raw response logged.

## Stage 2 — test design

**Input to Claude (single user message):**
- The features list from Stage 1
- The **current** full text of `scripts/test-deployments.sh`
- A "house style" appendix: ~30 lines showing how existing scenarios use `curl`, `jq`, status-code assertions, and the per-scenario base URLs (e.g. `BASE_DEV`, `BASE_LP`, `BASE_PX`, `BASE_CL`)

**System prompt (`prompts/tests.md`):**
- Generate fully-executable bash that calls existing helpers in `test-deployments.sh` whenever possible.
- Skip a scenario (`"scenario_calls": {"cloud": []}`) if uncertain rather than emitting a guessed test.
- Output contract — strict JSON:

```json
{
  "shared_functions": [
    {
      "name": "test_export_endpoint",
      "body": "test_export_endpoint() {\n  local port=$1\n  curl -fsS http://localhost:${port}/api/datasets/test/export | head -c 64 || return 1\n}"
    }
  ],
  "scenario_calls": {
    "dev":        ["test_export_endpoint 8000"],
    "local_prod": ["test_export_endpoint 8001"],
    "proxy":      [],
    "cloud":      []
  }
}
```

**Output handling:**
- Invalid JSON → one retry; if still bad, **still open the PR** but with only the `FEATURES.txt` update + a clear note in the PR body explaining Stage 2 failed. Stage 1's value is preserved.
- Valid JSON → hand to `apply_edits.py`.

## `apply_edits.py` — the splicer

Pure Python, no LLM. Idempotent and deterministic.

### Marker zones (one-time prep of `test-deployments.sh`)

Before this feature can run, `scripts/test-deployments.sh` is edited **once** to add five empty marker blocks. The splicer is contractually forbidden from editing anything outside these markers.

```bash
# 1. After helper functions, before the scenario functions:
# === AUTO-GENERATED TEST FUNCTIONS START ===
# === AUTO-GENERATED TEST FUNCTIONS END ===

# 2. One per scenario function, just before its return:
run_dev() {
  # ... existing logic, untouched ...
  # === AUTO-GENERATED TESTS START (dev) ===
  # === AUTO-GENERATED TESTS END (dev) ===
}
# ... and the same for run_local_prod, run_proxy, run_cloud
```

### Splicing algorithm

1. Read `scripts/test-deployments.sh` as text.
2. For each marker pair, locate the START/END lines. If a pair is missing → fail loudly (someone removed a marker; we refuse to guess).
3. Replace the body between each pair:
   - Top-level marker zone gets the concatenation of all `shared_functions[].body`.
   - Each scenario marker zone gets newline-joined `scenario_calls[<scenario>]` entries, indented to match the surrounding function.
4. Write the file back.
5. Run `bash -n scripts/test-deployments.sh`. On non-zero exit, restore the original file from memory, log the syntax error, fail the job — **no PR is opened**.

This guarantees: a broken Stage-2 output can never merge into a working `test-deployments.sh`.

## GitHub Actions workflow

```yaml
name: Feature-Test Suggester
on:
  push:
    branches: [dev]    # v1: this branch ONLY

concurrency:
  group: feature-test-suggester-${{ github.ref }}
  cancel-in-progress: true

permissions:
  contents: write
  pull-requests: write

jobs:
  suggest:
    runs-on: ubuntu-latest
    if: |
      github.event.before != '0000000000000000000000000000000000000000' &&
      !contains(github.event.head_commit.message, '[skip-suggestions]') &&
      github.actor != 'github-actions[bot]'
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: actions/setup-python@v5
        with: { python-version: '3.11' }
      - run: pip install anthropic==0.39.0
      - name: Run suggester
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          ANTHROPIC_MODEL:   ${{ vars.ANTHROPIC_MODEL || 'claude-sonnet-4-5' }}
          BEFORE_SHA:        ${{ github.event.before }}
          AFTER_SHA:         ${{ github.sha }}
          PUSH_NUMBER:       ${{ github.run_number }}
        run: python scripts/feature-test-suggester/suggest.py
      - name: Open PR
        if: ${{ env.SUGGESTER_HAS_CHANGES == 'true' }}
        uses: peter-evans/create-pull-request@v6
        with:
          base: dev
          branch: bot/test-suggestions/${{ github.sha }}
          title: 'bot: tests for features in ${{ github.sha }}'
          body-path: .suggester-pr-body.md
          labels: bot, test-suggestions
          commit-message: 'bot: update FEATURES.txt and add suggested tests'
```

`suggest.py` writes the env var `SUGGESTER_HAS_CHANGES=true` to `$GITHUB_ENV` only when there are actual file changes; otherwise the PR step is skipped.

## Failure matrix

| Failure | Behavior |
|---|---|
| `ANTHROPIC_API_KEY` missing | Fail the job in the env step, no partial commit, no PR |
| Initial push (`before == 0000…`) | Skip via `if:` guard, exit 0 |
| `[skip-suggestions]` in commit message | Skip via `if:` guard, exit 0 |
| Push actor is `github-actions[bot]` | Skip via `if:` guard (loop prevention if a future change ever lets the bot push directly) |
| Stage 1 returns `[]` | No file changes, no PR |
| Stage 1 JSON invalid | One retry; if still bad, fail with raw response in logs |
| Stage 2 JSON invalid | One retry; if still bad, open PR with `FEATURES.txt` only + note |
| `bash -n` fails after splice | Abort before PR creation, log the syntax error, fail the job |
| Diff > 80 KB | Per-file truncate to first 200 lines, mention truncation in prompt |
| Network/transient API error | Anthropic SDK retries internally; one outer workflow run only |

## Files this design will create or modify

**New:**
- `.github/workflows/feature-test-suggester.yml`
- `FEATURES.txt` (empty, committed)
- `scripts/feature-test-suggester/suggest.py`
- `scripts/feature-test-suggester/stage1_features.py`
- `scripts/feature-test-suggester/stage2_tests.py`
- `scripts/feature-test-suggester/apply_edits.py`
- `scripts/feature-test-suggester/prompts/features.md`
- `scripts/feature-test-suggester/prompts/tests.md`
- `scripts/feature-test-suggester/README.md`

**Modified (one-time prep, no runtime logic touched):**
- `scripts/test-deployments.sh` — add 5 empty marker pairs (1 top-level, 1 per scenario function)

## Required setup before first run

1. Add `ANTHROPIC_API_KEY` under repo Settings → Secrets and variables → Actions → Secrets.
2. (Optional) Add `ANTHROPIC_MODEL` under the same screen → Variables (defaults to `claude-sonnet-4-5`).
3. Merge this spec + implementation to `dev`.
4. Make any push to `dev` and watch the workflow tab for the run.

## Open questions / future work

- **Promotion to `main`:** when this proves itself on `dev`, change `branches: [dev]` to `branches: [main, dev]`. No other code changes needed.
- **Cost guard:** if pushes get noisy, add a daily cap (skip after N runs/day) using a workflow concurrency counter or a tiny gh-cache step.
- **Multi-LLM fallback:** if Anthropic is down, fall through to OpenAI. Out of scope for v1.
