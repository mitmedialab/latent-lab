# Feature-Test Suggester Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire a GitHub Actions workflow on the `dev` branch that, on every push, uses two Anthropic API calls to (1) extract user-facing features into `FEATURES.txt` and (2) generate bash test cases that splice into marker zones in `scripts/test-deployments.sh`. The bot then opens a PR for review.

**Architecture:** Two-stage pipeline (`stage1_features.py` → `stage2_tests.py`) orchestrated by `suggest.py`. A pure-Python splicer (`apply_edits.py`) writes only inside explicit `# === AUTO-GENERATED ... ===` markers in `scripts/test-deployments.sh` and runs `bash -n` afterward to abort on any syntax error. The workflow opens a PR via `peter-evans/create-pull-request@v6` and never auto-commits.

**Tech Stack:** Python 3.11, `anthropic` SDK 0.39.0, pytest for tests, GitHub Actions, `peter-evans/create-pull-request@v6`. Scoped to `dev` branch only.

**Spec:** `docs/superpowers/specs/2026-05-08-feature-test-suggester-design.md`

---

## File Structure

**New files:**

| Path | Responsibility |
|---|---|
| `.github/workflows/feature-test-suggester.yml` | GH Actions trigger, env wiring, PR creation |
| `FEATURES.txt` | Append-only feature log at repo root |
| `scripts/feature-test-suggester/suggest.py` | Orchestrator entry point |
| `scripts/feature-test-suggester/stage1_features.py` | Anthropic call #1 (feature extraction) |
| `scripts/feature-test-suggester/stage2_tests.py` | Anthropic call #2 (test generation) |
| `scripts/feature-test-suggester/apply_edits.py` | Pure-Python splicer + `bash -n` validator |
| `scripts/feature-test-suggester/prompts/features.md` | Stage 1 system prompt |
| `scripts/feature-test-suggester/prompts/tests.md` | Stage 2 system prompt |
| `scripts/feature-test-suggester/requirements-dev.txt` | Local dev deps (pytest + anthropic) |
| `scripts/feature-test-suggester/pytest.ini` | Pytest config scoped to this folder only |
| `scripts/feature-test-suggester/README.md` | Local debug + run instructions |
| `scripts/feature-test-suggester/tests/__init__.py` | Test package marker |
| `scripts/feature-test-suggester/tests/test_apply_edits.py` | Splicer tests |
| `scripts/feature-test-suggester/tests/test_stage1_features.py` | Stage 1 tests |
| `scripts/feature-test-suggester/tests/test_stage2_tests.py` | Stage 2 tests |
| `scripts/feature-test-suggester/tests/test_suggest.py` | Orchestrator tests |

**Modified files:**

| Path | Change |
|---|---|
| `scripts/test-deployments.sh` | One-time prep: insert 5 empty marker pairs (1 top-level after helpers, 1 inside each of 4 `scenario_*` functions). No runtime logic touched. |

---

## Task 1: Bootstrap project structure

**Files:**
- Create: `scripts/feature-test-suggester/tests/__init__.py` (empty)
- Create: `scripts/feature-test-suggester/requirements-dev.txt`
- Create: `scripts/feature-test-suggester/pytest.ini`
- Create: `FEATURES.txt` (empty)

Note: we deliberately do NOT add `__init__.py` to `scripts/feature-test-suggester/` itself — the directory name contains a hyphen so it can't be a valid Python package, and pytest will resolve the modules via `sys.path` (set up in conftest in Task 3).

- [ ] **Step 1: Create the folder skeleton**

```bash
mkdir -p scripts/feature-test-suggester/prompts
mkdir -p scripts/feature-test-suggester/tests
touch scripts/feature-test-suggester/tests/__init__.py
touch FEATURES.txt
```

- [ ] **Step 2: Write `scripts/feature-test-suggester/requirements-dev.txt`**

```text
anthropic==0.39.0
pytest==8.3.3
```

- [ ] **Step 3: Write `scripts/feature-test-suggester/pytest.ini`**

```ini
[pytest]
testpaths = tests
python_files = test_*.py
python_functions = test_*
addopts = -ra -q
```

- [ ] **Step 4: Install local dev deps and run pytest to confirm setup**

Run:
```bash
cd scripts/feature-test-suggester
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

Expected: `no tests ran in 0.0xs` (exit code 5 from pytest = "no tests collected" — that's fine for now). Then deactivate.

- [ ] **Step 5: Add `.venv` to `.gitignore` if not already present**

```bash
grep -q '^scripts/feature-test-suggester/\.venv' .gitignore || echo 'scripts/feature-test-suggester/.venv/' >> .gitignore
```

- [ ] **Step 6: Commit**

```bash
git add scripts/feature-test-suggester/ FEATURES.txt .gitignore
git commit -m "chore: bootstrap feature-test-suggester folder with pytest"
```

---

## Task 2: Add 5 marker zones to `scripts/test-deployments.sh`

This is a **prep-only** edit. No runtime logic is touched. After this task, the bot has well-defined zones it's allowed to write into.

**Files:**
- Modify: `scripts/test-deployments.sh:490-491` (insert top-level marker after `do_uploads_for_scenario` helper)
- Modify: `scripts/test-deployments.sh:559-562` (insert dev marker between `do_uploads_for_scenario` and `teardown_scenario`)
- Modify: `scripts/test-deployments.sh:631-633` (same for `scenario_local_prod`)
- Modify: `scripts/test-deployments.sh:702-704` (same for `scenario_proxy`)
- Modify: `scripts/test-deployments.sh:815-817` (same for `scenario_cloud`)

- [ ] **Step 1: Insert top-level marker block after the `do_uploads_for_scenario` helper**

In `scripts/test-deployments.sh`, find this block (lines 483–490):

```bash
do_uploads_for_scenario() {
  local app_port="$1" log="$2" envfile="$3" health_result="$4" result_dir="$5"
  local auth_secret health_passed="false"
  [[ "$health_result" == "PASS" ]] && health_passed="true"
  auth_secret=$(grep '^AUTH_SECRET=' "$envfile" | head -1 | cut -d= -f2-)
  run_upload_tests "$app_port" "$log" "$auth_secret" "$health_passed" \
    "$result_dir/sheets" "$result_dir/csv" "$result_dir/folder" "$result_dir/mirror"
}
```

Immediately after the closing `}` of `do_uploads_for_scenario` (and before the `# ── SCENARIO 1: Development ──` comment), insert:

```bash

# === AUTO-GENERATED TEST FUNCTIONS START ===
# Test functions written here by the feature-test-suggester bot.
# DO NOT EDIT BY HAND — changes outside the markers will be lost on the next bot run.
# === AUTO-GENERATED TEST FUNCTIONS END ===
```

- [ ] **Step 2: Insert per-scenario marker inside `scenario_dev`**

In `scenario_dev`, find:

```bash
  do_uploads_for_scenario 18000 "$log" "$dir/.env" "$result" "$result_dir"

  [[ "$result" == "PASS" ]] && echo "[dev] PASS" >> "$log"
  teardown_scenario "$log" "${compose_flags[@]}"
```

Replace it with:

```bash
  do_uploads_for_scenario 18000 "$log" "$dir/.env" "$result" "$result_dir"

  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (dev) ===
    # === AUTO-GENERATED TESTS END (dev) ===
    :
  fi

  [[ "$result" == "PASS" ]] && echo "[dev] PASS" >> "$log"
  teardown_scenario "$log" "${compose_flags[@]}"
```

(The `:` no-op keeps bash happy when the marker zone is empty.)

- [ ] **Step 3: Insert per-scenario marker inside `scenario_local_prod`**

Same pattern. Find in `scenario_local_prod`:

```bash
  do_uploads_for_scenario 28000 "$log" "$dir/.env" "$result" "$result_dir"
```

Then `[[ "$result" == "PASS" ]] && echo "[local-prod] PASS" >> "$log"` and `teardown_scenario ...` follow. Insert the guarded marker block between them, replacing `(dev)` with `(local_prod)`:

```bash
  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (local_prod) ===
    # === AUTO-GENERATED TESTS END (local_prod) ===
    :
  fi
```

- [ ] **Step 4: Insert per-scenario marker inside `scenario_proxy`**

Same pattern, label `(proxy)`. Insert between `do_uploads_for_scenario 38000 ...` and the `[[ ... ]] && echo "[proxy] PASS"` / `teardown_scenario` lines.

```bash
  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (proxy) ===
    # === AUTO-GENERATED TESTS END (proxy) ===
    :
  fi
```

- [ ] **Step 5: Insert per-scenario marker inside `scenario_cloud`**

Same pattern, label `(cloud)`. Insert between `do_uploads_for_scenario 48000 ...` and the `[[ ... ]] && echo "[cloud] PASS"` / `teardown_scenario` lines.

```bash
  if [[ "$result" == "PASS" ]]; then
    # === AUTO-GENERATED TESTS START (cloud) ===
    # === AUTO-GENERATED TESTS END (cloud) ===
    :
  fi
```

- [ ] **Step 6: Verify bash syntax still parses**

Run:
```bash
bash -n scripts/test-deployments.sh
```

Expected: exit code 0, no output.

- [ ] **Step 7: Verify all 5 marker pairs are present**

Run:
```bash
grep -c 'AUTO-GENERATED' scripts/test-deployments.sh
```

Expected: `10` (5 START lines + 5 END lines).

- [ ] **Step 8: Commit**

```bash
git add scripts/test-deployments.sh
git commit -m "chore: add bot marker zones to test-deployments.sh"
```

---

## Task 3: TDD `apply_edits.py` — happy-path splicing

**Files:**
- Create: `scripts/feature-test-suggester/tests/test_apply_edits.py`
- Create: `scripts/feature-test-suggester/apply_edits.py`

- [ ] **Step 1: Write the failing test**

Create `scripts/feature-test-suggester/tests/test_apply_edits.py`:

```python
from pathlib import Path
import textwrap
import pytest

import apply_edits  # resolved via tests/conftest.py (next step)


FIXTURE = textwrap.dedent("""\
    #!/usr/bin/env bash
    set -e

    # === AUTO-GENERATED TEST FUNCTIONS START ===
    # === AUTO-GENERATED TEST FUNCTIONS END ===

    scenario_dev() {
      do_uploads_for_scenario 18000

      if [[ "$result" == "PASS" ]]; then
        # === AUTO-GENERATED TESTS START (dev) ===
        # === AUTO-GENERATED TESTS END (dev) ===
        :
      fi

      teardown_scenario
    }
    """)


def test_splices_shared_functions_and_scenario_calls(tmp_path: Path):
    target = tmp_path / "test-deployments.sh"
    target.write_text(FIXTURE)

    payload = {
        "shared_functions": [
            {
                "name": "test_export_endpoint",
                "body": (
                    "test_export_endpoint() {\\n"
                    "  curl -fsS http://localhost:$1/export || return 1\\n"
                    "}"
                ),
            }
        ],
        "scenario_calls": {
            "dev": ["test_export_endpoint 18000"],
            "local_prod": [],
            "proxy": [],
            "cloud": [],
        },
    }

    apply_edits.apply(target, payload)

    out = target.read_text()
    assert "test_export_endpoint() {" in out
    assert "curl -fsS http://localhost:$1/export" in out
    assert "test_export_endpoint 18000" in out
    # Existing non-marker content must be untouched.
    assert "do_uploads_for_scenario 18000" in out
    assert "teardown_scenario" in out
```

- [ ] **Step 2: Add a conftest that puts the source dir on sys.path**

Create `scripts/feature-test-suggester/tests/conftest.py`:

```python
import sys
from pathlib import Path

# Add scripts/feature-test-suggester/ itself to sys.path so test files can do
# `import apply_edits`, `import stage1_features`, etc. The directory name
# contains a hyphen so we can't treat it as a Python package.
SOURCE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SOURCE_DIR))
```

- [ ] **Step 3: Run the test to verify it fails**

Run:
```bash
cd scripts/feature-test-suggester
source .venv/bin/activate
pytest tests/test_apply_edits.py -v
```

Expected: `ModuleNotFoundError: No module named 'apply_edits'` or test fails at first assertion.

- [ ] **Step 4: Implement minimal `apply_edits.py`**

Create `scripts/feature-test-suggester/apply_edits.py`:

```python
"""Pure-Python splicer for scripts/test-deployments.sh marker zones.

The splicer is contractually forbidden from editing anything outside the
explicit `# === AUTO-GENERATED ... ===` markers added in Task 2.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any


SHARED_START = "# === AUTO-GENERATED TEST FUNCTIONS START ==="
SHARED_END = "# === AUTO-GENERATED TEST FUNCTIONS END ==="

SCENARIOS = ("dev", "local_prod", "proxy", "cloud")


class MarkerMissingError(RuntimeError):
    """Raised when a required marker pair is not found in the file."""


class BashSyntaxError(RuntimeError):
    """Raised when the spliced output fails `bash -n`."""


def _scenario_markers(scenario: str) -> tuple[str, str]:
    return (
        f"# === AUTO-GENERATED TESTS START ({scenario}) ===",
        f"# === AUTO-GENERATED TESTS END ({scenario}) ===",
    )


def _replace_zone(text: str, start: str, end: str, body: str) -> str:
    pattern = re.compile(
        re.escape(start) + r".*?" + re.escape(end),
        flags=re.DOTALL,
    )
    if not pattern.search(text):
        raise MarkerMissingError(f"Marker pair not found: {start!r} ... {end!r}")
    replacement = f"{start}\n{body}\n{end}" if body else f"{start}\n{end}"
    return pattern.sub(replacement, text, count=1)


def apply(script_path: Path, payload: dict[str, Any]) -> None:
    """Splice `payload` into the marker zones of `script_path`.

    `payload` is the validated Stage-2 JSON: shared_functions list +
    scenario_calls dict.
    """
    original = script_path.read_text()
    text = original

    shared_body = "\n\n".join(fn["body"] for fn in payload.get("shared_functions", []))
    text = _replace_zone(text, SHARED_START, SHARED_END, shared_body)

    for scenario in SCENARIOS:
        calls = payload.get("scenario_calls", {}).get(scenario, [])
        body = "\n".join(f"    {c}" for c in calls) if calls else ""
        start, end = _scenario_markers(scenario)
        text = _replace_zone(text, start, end, body)

    script_path.write_text(text)

    rc = subprocess.run(
        ["bash", "-n", str(script_path)],
        capture_output=True,
        text=True,
    )
    if rc.returncode != 0:
        script_path.write_text(original)
        raise BashSyntaxError(f"bash -n failed:\n{rc.stderr}")
```

- [ ] **Step 5: Run the test to verify it passes**

Run:
```bash
pytest tests/test_apply_edits.py::test_splices_shared_functions_and_scenario_calls -v
```

Expected: 1 passed.

- [ ] **Step 6: Commit**

```bash
git add scripts/feature-test-suggester/apply_edits.py \
        scripts/feature-test-suggester/tests/test_apply_edits.py \
        scripts/feature-test-suggester/tests/conftest.py
git commit -m "feat(suggester): apply_edits splicer happy-path"
```

---

## Task 4: TDD `apply_edits.py` — missing marker raises

**Files:**
- Modify: `scripts/feature-test-suggester/tests/test_apply_edits.py` (add test)

- [ ] **Step 1: Add failing test**

Append to `tests/test_apply_edits.py`:

```python
def test_missing_marker_raises(tmp_path: Path):
    target = tmp_path / "test-deployments.sh"
    target.write_text("#!/usr/bin/env bash\necho hi\n")  # no markers at all

    payload = {
        "shared_functions": [],
        "scenario_calls": {"dev": [], "local_prod": [], "proxy": [], "cloud": []},
    }

    with pytest.raises(apply_edits.MarkerMissingError):
        apply_edits.apply(target, payload)
```

- [ ] **Step 2: Run the test to verify it passes**

The implementation from Task 3 already raises `MarkerMissingError` from `_replace_zone`, so this should pass on first run.

Run:
```bash
pytest tests/test_apply_edits.py::test_missing_marker_raises -v
```

Expected: 1 passed. (If it doesn't pass, fix the `_replace_zone` check.)

- [ ] **Step 3: Commit**

```bash
git add scripts/feature-test-suggester/tests/test_apply_edits.py
git commit -m "test(suggester): missing marker raises MarkerMissingError"
```

---

## Task 5: TDD `apply_edits.py` — `bash -n` failure rolls back

**Files:**
- Modify: `scripts/feature-test-suggester/tests/test_apply_edits.py` (add test)

- [ ] **Step 1: Add failing test**

Append to `tests/test_apply_edits.py`:

```python
def test_bash_syntax_error_rolls_back(tmp_path: Path):
    target = tmp_path / "test-deployments.sh"
    target.write_text(FIXTURE)
    original = target.read_text()

    bad_payload = {
        "shared_functions": [
            {"name": "broken", "body": "broken() { if [[ ; then echo bad; fi }"}
        ],
        "scenario_calls": {"dev": [], "local_prod": [], "proxy": [], "cloud": []},
    }

    with pytest.raises(apply_edits.BashSyntaxError):
        apply_edits.apply(target, bad_payload)

    # File must be restored to its original contents
    assert target.read_text() == original
```

- [ ] **Step 2: Run the test to verify it passes**

The Task 3 implementation already restores `original` on `bash -n` failure, so this should pass.

Run:
```bash
pytest tests/test_apply_edits.py::test_bash_syntax_error_rolls_back -v
```

Expected: 1 passed.

- [ ] **Step 3: Run all `apply_edits` tests together**

Run:
```bash
pytest tests/test_apply_edits.py -v
```

Expected: 3 passed.

- [ ] **Step 4: Commit**

```bash
git add scripts/feature-test-suggester/tests/test_apply_edits.py
git commit -m "test(suggester): bash -n failure rolls back file"
```

---

## Task 6: TDD `stage1_features.py` — empty diff short-circuits

**Files:**
- Create: `scripts/feature-test-suggester/tests/test_stage1_features.py`
- Create: `scripts/feature-test-suggester/stage1_features.py`

- [ ] **Step 1: Write failing test**

Create `scripts/feature-test-suggester/tests/test_stage1_features.py`:

```python
from unittest.mock import MagicMock

import stage1_features


def test_empty_diff_returns_empty_list_without_calling_api():
    fake_client = MagicMock()
    result = stage1_features.extract_features(
        client=fake_client,
        model="claude-sonnet-4-5",
        commit_log="",
        diff_text="",
    )
    assert result == []
    fake_client.messages.create.assert_not_called()
```

- [ ] **Step 2: Run test to confirm it fails**

Run:
```bash
pytest tests/test_stage1_features.py::test_empty_diff_returns_empty_list_without_calling_api -v
```

Expected: `ModuleNotFoundError: No module named 'stage1_features'`.

- [ ] **Step 3: Create minimal `stage1_features.py`**

```python
"""Stage 1: extract user-facing features from a git diff via Anthropic."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROMPT_PATH = Path(__file__).parent / "prompts" / "features.md"
MAX_DIFF_BYTES = 80 * 1024
MAX_LINES_PER_FILE = 200


class Stage1Error(RuntimeError):
    """Raised when Stage 1 cannot produce a valid features list."""


def _truncate_diff(diff_text: str) -> str:
    if len(diff_text.encode("utf-8")) <= MAX_DIFF_BYTES:
        return diff_text

    out: list[str] = []
    current_file: list[str] = []
    truncated_count = 0

    def flush():
        nonlocal truncated_count
        if not current_file:
            return
        if len(current_file) > MAX_LINES_PER_FILE:
            kept = current_file[:MAX_LINES_PER_FILE]
            extra = len(current_file) - MAX_LINES_PER_FILE
            kept.append(f"# (file truncated: {extra} more lines)")
            out.extend(kept)
            truncated_count += 1
        else:
            out.extend(current_file)

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            flush()
            current_file = [line]
        else:
            current_file.append(line)
    flush()

    return "\n".join(out)


def extract_features(
    *,
    client: Any,
    model: str,
    commit_log: str,
    diff_text: str,
) -> list[str]:
    """Return the features list, or [] if there's no diff to analyze."""
    if not diff_text.strip():
        return []

    truncated = _truncate_diff(diff_text)
    system_prompt = PROMPT_PATH.read_text()

    user_content = (
        f"## Commit log\n\n{commit_log}\n\n"
        f"## Diff\n\n```diff\n{truncated}\n```\n"
    )

    last_raw = ""
    for attempt in (1, 2):
        resp = client.messages.create(
            model=model,
            system=system_prompt,
            max_tokens=2048,
            messages=[{"role": "user", "content": user_content}],
        )
        raw = resp.content[0].text if resp.content else ""
        last_raw = raw
        try:
            data = json.loads(raw)
            features = data.get("features", [])
            if not isinstance(features, list):
                raise ValueError("'features' is not a list")
            return [str(f) for f in features]
        except (json.JSONDecodeError, ValueError):
            if attempt == 2:
                raise Stage1Error(
                    f"Stage 1 returned invalid JSON twice. Last raw: {last_raw[:500]}"
                )
```

- [ ] **Step 4: Run test to confirm it passes**

Run:
```bash
pytest tests/test_stage1_features.py::test_empty_diff_returns_empty_list_without_calling_api -v
```

Expected: 1 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/feature-test-suggester/stage1_features.py \
        scripts/feature-test-suggester/tests/test_stage1_features.py
git commit -m "feat(suggester): stage1 empty-diff short-circuit"
```

---

## Task 7: TDD `stage1_features.py` — JSON parse, retry, truncation

**Files:**
- Modify: `scripts/feature-test-suggester/tests/test_stage1_features.py` (add 4 tests)

- [ ] **Step 1: Add tests**

Append to `tests/test_stage1_features.py`:

```python
import pytest


def _mock_client_with_responses(*texts: str) -> MagicMock:
    client = MagicMock()
    responses = []
    for t in texts:
        msg = MagicMock()
        msg.content = [MagicMock(text=t)]
        responses.append(msg)
    client.messages.create.side_effect = responses
    return client


def test_parses_valid_json_response():
    client = _mock_client_with_responses(
        '{"features": ["Add /api/export endpoint", "Allow .parquet uploads"]}'
    )
    result = stage1_features.extract_features(
        client=client,
        model="claude-sonnet-4-5",
        commit_log="abc Some commit",
        diff_text="diff --git a/x b/x\n+something",
    )
    assert result == ["Add /api/export endpoint", "Allow .parquet uploads"]
    assert client.messages.create.call_count == 1


def test_invalid_json_retries_once_and_succeeds():
    client = _mock_client_with_responses(
        "not json at all",
        '{"features": ["Recovered after retry"]}',
    )
    result = stage1_features.extract_features(
        client=client,
        model="claude-sonnet-4-5",
        commit_log="abc Some commit",
        diff_text="diff --git a/x b/x\n+something",
    )
    assert result == ["Recovered after retry"]
    assert client.messages.create.call_count == 2


def test_invalid_json_after_retry_raises_stage1_error():
    client = _mock_client_with_responses("garbage1", "garbage2")
    with pytest.raises(stage1_features.Stage1Error):
        stage1_features.extract_features(
            client=client,
            model="claude-sonnet-4-5",
            commit_log="abc",
            diff_text="diff --git a/x b/x\n+y",
        )
    assert client.messages.create.call_count == 2


def test_large_diff_is_truncated_per_file():
    big_file = "diff --git a/big b/big\n" + "\n".join(f"+line {i}" for i in range(1000))
    small_file = "diff --git a/small b/small\n" + "\n".join(f"+line {i}" for i in range(50))
    diff = big_file + "\n" + small_file
    # Force truncation by being well over 80 KB (1000 long lines won't be, so pad):
    diff = diff + ("\n+" + "x" * 90 * 1024)

    truncated = stage1_features._truncate_diff(diff)
    assert "file truncated" in truncated
    assert "diff --git a/small b/small" in truncated  # small file still present
```

- [ ] **Step 2: Run tests to confirm parse + retry tests pass; truncation may need adjusting**

Run:
```bash
pytest tests/test_stage1_features.py -v
```

Expected: 5 passed (the 4 new ones plus the empty-diff test from Task 6). If `test_large_diff_is_truncated_per_file` fails because the synthetic diff isn't actually >80 KB after the long line is split, expand the padding so the encoded size definitely exceeds `MAX_DIFF_BYTES`.

- [ ] **Step 3: Commit**

```bash
git add scripts/feature-test-suggester/tests/test_stage1_features.py
git commit -m "test(suggester): stage1 JSON parsing, retry, and truncation"
```

---

## Task 8: TDD `stage2_tests.py` — JSON parse + retry

**Files:**
- Create: `scripts/feature-test-suggester/tests/test_stage2_tests.py`
- Create: `scripts/feature-test-suggester/stage2_tests.py`

- [ ] **Step 1: Write failing tests**

Create `scripts/feature-test-suggester/tests/test_stage2_tests.py`:

```python
from unittest.mock import MagicMock

import pytest

import stage2_tests


def _mock_client_with_responses(*texts: str) -> MagicMock:
    client = MagicMock()
    responses = []
    for t in texts:
        msg = MagicMock()
        msg.content = [MagicMock(text=t)]
        responses.append(msg)
    client.messages.create.side_effect = responses
    return client


VALID_JSON = """\
{
  "shared_functions": [
    {"name": "test_export", "body": "test_export() { curl -fsS http://localhost:$1/export || return 1; }"}
  ],
  "scenario_calls": {
    "dev": ["test_export 18000"],
    "local_prod": [],
    "proxy": [],
    "cloud": []
  }
}"""


def test_parses_valid_json_response():
    client = _mock_client_with_responses(VALID_JSON)
    result = stage2_tests.design_tests(
        client=client,
        model="claude-sonnet-4-5",
        features=["Add /api/export endpoint"],
        current_script="#!/usr/bin/env bash\n# stub\n",
    )
    assert "shared_functions" in result
    assert result["scenario_calls"]["dev"] == ["test_export 18000"]
    assert client.messages.create.call_count == 1


def test_invalid_json_retries_once_and_succeeds():
    client = _mock_client_with_responses("nope", VALID_JSON)
    result = stage2_tests.design_tests(
        client=client,
        model="claude-sonnet-4-5",
        features=["X"],
        current_script="#!/usr/bin/env bash\n",
    )
    assert result["scenario_calls"]["dev"] == ["test_export 18000"]
    assert client.messages.create.call_count == 2


def test_invalid_json_after_retry_raises_stage2_error():
    client = _mock_client_with_responses("garbage", "still garbage")
    with pytest.raises(stage2_tests.Stage2Error):
        stage2_tests.design_tests(
            client=client,
            model="claude-sonnet-4-5",
            features=["X"],
            current_script="#!/usr/bin/env bash\n",
        )
```

- [ ] **Step 2: Confirm test fails**

Run:
```bash
pytest tests/test_stage2_tests.py -v
```

Expected: `ModuleNotFoundError: No module named 'stage2_tests'`.

- [ ] **Step 3: Implement `stage2_tests.py`**

Create `scripts/feature-test-suggester/stage2_tests.py`:

```python
"""Stage 2: design bash test cases from a feature list via Anthropic."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PROMPT_PATH = Path(__file__).parent / "prompts" / "tests.md"

REQUIRED_KEYS = ("shared_functions", "scenario_calls")
REQUIRED_SCENARIOS = ("dev", "local_prod", "proxy", "cloud")


class Stage2Error(RuntimeError):
    """Raised when Stage 2 cannot produce a valid test design."""


def _validate_payload(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("response is not a JSON object")
    for k in REQUIRED_KEYS:
        if k not in data:
            raise ValueError(f"missing required key: {k}")
    if not isinstance(data["shared_functions"], list):
        raise ValueError("'shared_functions' must be a list")
    if not isinstance(data["scenario_calls"], dict):
        raise ValueError("'scenario_calls' must be an object")
    for s in REQUIRED_SCENARIOS:
        data["scenario_calls"].setdefault(s, [])
        if not isinstance(data["scenario_calls"][s], list):
            raise ValueError(f"'scenario_calls.{s}' must be a list")
    return data


def design_tests(
    *,
    client: Any,
    model: str,
    features: list[str],
    current_script: str,
) -> dict[str, Any]:
    """Return the validated Stage-2 payload (shared_functions + scenario_calls)."""
    system_prompt = PROMPT_PATH.read_text()
    user_content = (
        "## Features in this push\n\n"
        + "\n".join(f"- {f}" for f in features)
        + "\n\n## Current scripts/test-deployments.sh\n\n"
        + "```bash\n"
        + current_script
        + "\n```\n"
    )

    last_raw = ""
    for attempt in (1, 2):
        resp = client.messages.create(
            model=model,
            system=system_prompt,
            max_tokens=4096,
            messages=[{"role": "user", "content": user_content}],
        )
        raw = resp.content[0].text if resp.content else ""
        last_raw = raw
        try:
            data = json.loads(raw)
            return _validate_payload(data)
        except (json.JSONDecodeError, ValueError):
            if attempt == 2:
                raise Stage2Error(
                    f"Stage 2 returned invalid JSON twice. Last raw: {last_raw[:500]}"
                )
```

- [ ] **Step 4: Confirm tests pass**

Run:
```bash
pytest tests/test_stage2_tests.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/feature-test-suggester/stage2_tests.py \
        scripts/feature-test-suggester/tests/test_stage2_tests.py
git commit -m "feat(suggester): stage2 test designer with retry"
```

---

## Task 9: Write the Anthropic prompts

**Files:**
- Create: `scripts/feature-test-suggester/prompts/features.md`
- Create: `scripts/feature-test-suggester/prompts/tests.md`

This task has no TDD because the prompts are text data; the stage tests already cover the parsing logic. Behavior of these prompts in production is intentionally not unit-tested — that's an integration concern.

- [ ] **Step 1: Write `prompts/features.md`**

```markdown
You are reviewing a git diff to extract user-facing features.

A USER-FACING FEATURE is something a user (developer, end user, or operator)
of the product would notice. Examples:
- New API endpoints, new request/response fields, new query parameters
- New file formats accepted by upload endpoints
- New env-var-tunable behavior
- New UI capabilities (new buttons, panels, modes)
- New CLI flags or new make targets
- New supported AI providers, models, or storage backends

EXCLUDE:
- Bug fixes (commits saying "fix", "patch", "regression")
- Refactors that don't change behavior
- Dependency bumps, lockfile changes
- Formatting, linting, doc-only changes
- Internal helper renames, type-only changes
- Test-only changes
- Changes to scripts/test-deployments.sh itself (the bot's own target)

OUTPUT CONTRACT:
Respond with STRICT JSON ONLY — no prose, no markdown, no code fences.
The JSON must be exactly:
{"features": ["one-line description", "..."]}
Each feature description must be ONE line, present-tense, user-focused.
Use [] if nothing in the diff qualifies.

If the diff was truncated (you'll see "# (file truncated: N more lines)"),
that's fine — work with what you can see and don't speculate about the rest.
```

- [ ] **Step 2: Write `prompts/tests.md`**

```markdown
You are designing bash integration tests for the LatentLab deployment test
script. Your output gets spliced INTO `scripts/test-deployments.sh` between
explicit marker zones.

CONTEXT:
The test script runs four scenarios sequentially:
- dev        (backend on port 18000, local Docker stack)
- local_prod (backend on port 28000, production-style local stack)
- proxy      (backend on port 38000, behind nginx)
- cloud      (backend on port 48000, GCP-flavored stack)

For each scenario, by the time YOUR tests run, the standard health and
upload tests have already passed. The Docker stack is up. You can hit the
HTTP API at `http://localhost:<port>/...`.

YOUR JOB:
For each user-facing feature in the input, design ONE bash test that
verifies it works end-to-end. Prefer to:
- Reuse existing helpers (`curl -fsS`, `jq`, status assertions)
- Write idempotent tests (no leftover state)
- Skip a scenario if the feature isn't applicable there (e.g. a cloud-only
  feature should have empty arrays for dev/local_prod/proxy)
- Be conservative — when in doubt, return an empty `scenario_calls` array
  for that scenario rather than guess

OUTPUT CONTRACT:
Respond with STRICT JSON ONLY — no prose, no markdown, no code fences.
Schema:
{
  "shared_functions": [
    {"name": "test_<feature>", "body": "test_<feature>() { ... }"}
  ],
  "scenario_calls": {
    "dev":        ["test_<feature> 18000", "..."],
    "local_prod": ["test_<feature> 28000", "..."],
    "proxy":      ["test_<feature> 38000", "..."],
    "cloud":      ["test_<feature> 48000", "..."]
  }
}

RULES:
- Each `body` must be a complete bash function definition starting with
  `<name>() {` and ending with `}`. No leading/trailing newlines.
- Function names must be unique and match `^test_[a-z0-9_]+$`.
- Each call in `scenario_calls.<scenario>` must reference a function you
  defined in `shared_functions`. Pass the port as the first argument.
- Use `return 1` (not `exit 1`) on failure so the surrounding script can
  continue cleanup.
- All four scenario keys MUST be present, even if their value is `[]`.

If you cannot design a sensible test (e.g. the features don't map to any
HTTP behavior), return:
{"shared_functions": [], "scenario_calls": {"dev": [], "local_prod": [], "proxy": [], "cloud": []}}
```

- [ ] **Step 3: Commit**

```bash
git add scripts/feature-test-suggester/prompts/
git commit -m "feat(suggester): stage 1 and stage 2 system prompts"
```

---

## Task 10: TDD `suggest.py` — empty features → no PR

**Files:**
- Create: `scripts/feature-test-suggester/tests/test_suggest.py`
- Create: `scripts/feature-test-suggester/suggest.py`

- [ ] **Step 1: Write failing test**

Create `scripts/feature-test-suggester/tests/test_suggest.py`:

```python
from pathlib import Path
from unittest.mock import patch

import suggest


def test_no_features_means_no_changes_no_pr(tmp_path: Path, monkeypatch):
    repo = tmp_path
    (repo / "FEATURES.txt").write_text("")
    (repo / "scripts").mkdir()
    (repo / "scripts" / "test-deployments.sh").write_text(
        "#!/usr/bin/env bash\n# placeholder\n"
    )
    github_env = tmp_path / "github_env"
    github_env.write_text("")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    monkeypatch.setenv("BEFORE_SHA", "deadbeef")
    monkeypatch.setenv("AFTER_SHA", "cafef00d")
    monkeypatch.setenv("PUSH_NUMBER", "42")
    monkeypatch.setenv("GITHUB_ENV", str(github_env))
    monkeypatch.setenv("REPO_ROOT", str(repo))

    with patch("suggest._get_diff", return_value=""), \
         patch("suggest._get_commit_log", return_value=""), \
         patch("suggest.stage1_features.extract_features", return_value=[]):
        suggest.main()

    assert (repo / "FEATURES.txt").read_text() == ""
    assert "SUGGESTER_HAS_CHANGES=true" not in github_env.read_text()
```

- [ ] **Step 2: Run test to confirm it fails**

Run:
```bash
pytest tests/test_suggest.py -v
```

Expected: `ModuleNotFoundError: No module named 'suggest'`.

- [ ] **Step 3: Create minimal `suggest.py`**

```python
"""Orchestrator: runs stage 1, then stage 2, applies edits, signals the workflow."""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import anthropic

import stage1_features
import stage2_tests
import apply_edits


def _repo_root() -> Path:
    if "REPO_ROOT" in os.environ:
        return Path(os.environ["REPO_ROOT"])
    return Path(__file__).resolve().parent.parent.parent


def _get_diff(before: str, after: str, cwd: Path) -> str:
    return subprocess.check_output(
        ["git", "diff", f"{before}..{after}"], cwd=cwd, text=True
    )


def _get_commit_log(before: str, after: str, cwd: Path) -> str:
    return subprocess.check_output(
        ["git", "log", "--format=%h %s", f"{before}..{after}"], cwd=cwd, text=True
    )


def _set_github_env(key: str, value: str) -> None:
    path = os.environ.get("GITHUB_ENV")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{key}={value}\n")


def _append_features_block(features_path: Path, sha: str, push_number: str, features: list[str]) -> None:
    today = date.today().isoformat()
    block = (
        f"\n## {today} — commit {sha[:7]} (Push #{push_number})\n"
        + "\n".join(f"- {f}" for f in features)
        + "\n"
    )
    existing = features_path.read_text() if features_path.exists() else ""
    if f"commit {sha[:7]} (Push #{push_number})" in existing:
        return  # idempotent: this push already logged
    features_path.write_text(existing + block)


def _write_pr_body(repo: Path, features: list[str], stage2_failed: bool) -> None:
    body_path = repo / ".suggester-pr-body.md"
    lines = [
        "# Auto-generated test suggestions",
        "",
        "## Features detected in this push",
        "",
        *(f"- {f}" for f in features),
        "",
    ]
    if stage2_failed:
        lines += [
            "## ⚠️ Stage 2 did not produce a valid test design",
            "",
            "`FEATURES.txt` was updated, but no changes were made to "
            "`scripts/test-deployments.sh`. Check the workflow logs for "
            "the raw Stage 2 response.",
        ]
    else:
        lines += [
            "## What changed in `scripts/test-deployments.sh`",
            "",
            "Marker zones updated:",
            "- Top-level `# === AUTO-GENERATED TEST FUNCTIONS ===`",
            "- One per scenario: dev, local_prod, proxy, cloud",
        ]
    body_path.write_text("\n".join(lines))


def main() -> int:
    repo = _repo_root()
    before = os.environ["BEFORE_SHA"]
    after = os.environ["AFTER_SHA"]
    push_number = os.environ.get("PUSH_NUMBER", "0")
    api_key = os.environ["ANTHROPIC_API_KEY"]
    model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-5")

    diff_text = _get_diff(before, after, repo)
    commit_log = _get_commit_log(before, after, repo)

    client = anthropic.Anthropic(api_key=api_key)

    features = stage1_features.extract_features(
        client=client,
        model=model,
        commit_log=commit_log,
        diff_text=diff_text,
    )

    if not features:
        print("No user-facing features detected; skipping.")
        return 0

    features_path = repo / "FEATURES.txt"
    _append_features_block(features_path, after, push_number, features)

    script_path = repo / "scripts" / "test-deployments.sh"
    current_script = script_path.read_text()

    stage2_failed = False
    try:
        payload = stage2_tests.design_tests(
            client=client,
            model=model,
            features=features,
            current_script=current_script,
        )
        apply_edits.apply(script_path, payload)
    except stage2_tests.Stage2Error as e:
        print(f"Stage 2 failed: {e}", file=sys.stderr)
        stage2_failed = True

    _write_pr_body(repo, features, stage2_failed)
    _set_github_env("SUGGESTER_HAS_CHANGES", "true")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run test to confirm it passes**

Run:
```bash
pytest tests/test_suggest.py::test_no_features_means_no_changes_no_pr -v
```

Expected: 1 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/feature-test-suggester/suggest.py \
        scripts/feature-test-suggester/tests/test_suggest.py
git commit -m "feat(suggester): orchestrator with empty-features path"
```

---

## Task 11: TDD `suggest.py` — features-only path (Stage 2 fails)

**Files:**
- Modify: `scripts/feature-test-suggester/tests/test_suggest.py` (add test)

- [ ] **Step 1: Add failing test**

Append to `tests/test_suggest.py`:

```python
def test_stage2_failure_still_updates_features_txt_only(tmp_path: Path, monkeypatch):
    repo = tmp_path
    (repo / "FEATURES.txt").write_text("")
    (repo / "scripts").mkdir()
    original_script = "#!/usr/bin/env bash\n# unchanged\n"
    (repo / "scripts" / "test-deployments.sh").write_text(original_script)
    github_env = tmp_path / "github_env"
    github_env.write_text("")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    monkeypatch.setenv("BEFORE_SHA", "deadbeef")
    monkeypatch.setenv("AFTER_SHA", "cafef00dcafef00d")
    monkeypatch.setenv("PUSH_NUMBER", "99")
    monkeypatch.setenv("GITHUB_ENV", str(github_env))
    monkeypatch.setenv("REPO_ROOT", str(repo))

    from stage2_tests import Stage2Error

    with patch("suggest._get_diff", return_value="diff --git a/x b/x\n+y"), \
         patch("suggest._get_commit_log", return_value="abc123 something"), \
         patch("suggest.stage1_features.extract_features",
               return_value=["Add /api/export endpoint"]), \
         patch("suggest.stage2_tests.design_tests", side_effect=Stage2Error("boom")):
        suggest.main()

    features_text = (repo / "FEATURES.txt").read_text()
    assert "Add /api/export endpoint" in features_text
    assert "(Push #99)" in features_text

    # Script must be untouched on Stage 2 failure
    assert (repo / "scripts" / "test-deployments.sh").read_text() == original_script

    # PR body must mention Stage 2 failure
    assert "Stage 2 did not produce a valid test design" in (repo / ".suggester-pr-body.md").read_text()

    # Workflow signal must still be set
    assert "SUGGESTER_HAS_CHANGES=true" in github_env.read_text()
```

- [ ] **Step 2: Run test**

Run:
```bash
pytest tests/test_suggest.py::test_stage2_failure_still_updates_features_txt_only -v
```

Expected: 1 passed (the implementation in Task 10 already handles `Stage2Error`).

- [ ] **Step 3: Commit**

```bash
git add scripts/feature-test-suggester/tests/test_suggest.py
git commit -m "test(suggester): stage2 failure ships FEATURES.txt only"
```

---

## Task 12: TDD `suggest.py` — full pipeline + idempotency

**Files:**
- Modify: `scripts/feature-test-suggester/tests/test_suggest.py` (add 2 tests)

- [ ] **Step 1: Add tests**

Append to `tests/test_suggest.py`:

```python
import textwrap


def _write_full_script(path: Path) -> None:
    path.write_text(textwrap.dedent("""\
        #!/usr/bin/env bash
        set -e

        # === AUTO-GENERATED TEST FUNCTIONS START ===
        # === AUTO-GENERATED TEST FUNCTIONS END ===

        scenario_dev() {
          do_uploads_for_scenario 18000
          if [[ "$result" == "PASS" ]]; then
            # === AUTO-GENERATED TESTS START (dev) ===
            # === AUTO-GENERATED TESTS END (dev) ===
            :
          fi
          teardown_scenario
        }

        scenario_local_prod() {
          do_uploads_for_scenario 28000
          if [[ "$result" == "PASS" ]]; then
            # === AUTO-GENERATED TESTS START (local_prod) ===
            # === AUTO-GENERATED TESTS END (local_prod) ===
            :
          fi
          teardown_scenario
        }

        scenario_proxy() {
          do_uploads_for_scenario 38000
          if [[ "$result" == "PASS" ]]; then
            # === AUTO-GENERATED TESTS START (proxy) ===
            # === AUTO-GENERATED TESTS END (proxy) ===
            :
          fi
          teardown_scenario
        }

        scenario_cloud() {
          do_uploads_for_scenario 48000
          if [[ "$result" == "PASS" ]]; then
            # === AUTO-GENERATED TESTS START (cloud) ===
            # === AUTO-GENERATED TESTS END (cloud) ===
            :
          fi
          teardown_scenario
        }
        """))


def test_full_pipeline_splices_and_signals(tmp_path: Path, monkeypatch):
    repo = tmp_path
    (repo / "FEATURES.txt").write_text("")
    (repo / "scripts").mkdir()
    _write_full_script(repo / "scripts" / "test-deployments.sh")
    github_env = tmp_path / "github_env"
    github_env.write_text("")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    monkeypatch.setenv("BEFORE_SHA", "aaaaaaa")
    monkeypatch.setenv("AFTER_SHA", "bbbbbbbbbbbbbbb")
    monkeypatch.setenv("PUSH_NUMBER", "77")
    monkeypatch.setenv("GITHUB_ENV", str(github_env))
    monkeypatch.setenv("REPO_ROOT", str(repo))

    valid_payload = {
        "shared_functions": [
            {"name": "test_export",
             "body": "test_export() { curl -fsS http://localhost:$1/export || return 1; }"}
        ],
        "scenario_calls": {
            "dev": ["test_export 18000"],
            "local_prod": [],
            "proxy": [],
            "cloud": [],
        },
    }

    with patch("suggest._get_diff", return_value="diff --git a/x b/x\n+y"), \
         patch("suggest._get_commit_log", return_value="abc Add export"), \
         patch("suggest.stage1_features.extract_features",
               return_value=["Add /api/export endpoint"]), \
         patch("suggest.stage2_tests.design_tests", return_value=valid_payload):
        suggest.main()

    script = (repo / "scripts" / "test-deployments.sh").read_text()
    assert "test_export() {" in script
    assert "test_export 18000" in script
    # Other scenarios unchanged from empty
    assert "AUTO-GENERATED TESTS START (proxy) ===" in script
    assert "test_export 38000" not in script

    assert "Add /api/export endpoint" in (repo / "FEATURES.txt").read_text()
    assert "SUGGESTER_HAS_CHANGES=true" in github_env.read_text()


def test_same_push_run_twice_is_idempotent(tmp_path: Path, monkeypatch):
    repo = tmp_path
    (repo / "FEATURES.txt").write_text("")
    (repo / "scripts").mkdir()
    _write_full_script(repo / "scripts" / "test-deployments.sh")
    github_env = tmp_path / "github_env"
    github_env.write_text("")

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-4-5")
    monkeypatch.setenv("BEFORE_SHA", "aaaaaaa")
    monkeypatch.setenv("AFTER_SHA", "bbbbbbbbbbbbbbb")
    monkeypatch.setenv("PUSH_NUMBER", "77")
    monkeypatch.setenv("GITHUB_ENV", str(github_env))
    monkeypatch.setenv("REPO_ROOT", str(repo))

    payload = {
        "shared_functions": [],
        "scenario_calls": {"dev": [], "local_prod": [], "proxy": [], "cloud": []},
    }

    with patch("suggest._get_diff", return_value="diff --git a/x b/x\n+y"), \
         patch("suggest._get_commit_log", return_value="abc"), \
         patch("suggest.stage1_features.extract_features",
               return_value=["Some feature"]), \
         patch("suggest.stage2_tests.design_tests", return_value=payload):
        suggest.main()
        first = (repo / "FEATURES.txt").read_text()
        suggest.main()
        second = (repo / "FEATURES.txt").read_text()

    assert first == second  # same SHA + push number → no double-append
```

- [ ] **Step 2: Run all suggest tests**

Run:
```bash
pytest tests/test_suggest.py -v
```

Expected: 4 passed.

- [ ] **Step 3: Run the full test suite to make sure nothing regressed**

Run:
```bash
pytest -v
```

Expected: ~13–15 passed (3 apply_edits + 5 stage1 + 3 stage2 + 4 suggest).

- [ ] **Step 4: Commit**

```bash
git add scripts/feature-test-suggester/tests/test_suggest.py
git commit -m "test(suggester): full pipeline splice + idempotency"
```

---

## Task 13: Create the GitHub Actions workflow

**Files:**
- Create: `.github/workflows/feature-test-suggester.yml`

- [ ] **Step 1: Create the directory**

```bash
mkdir -p .github/workflows
```

- [ ] **Step 2: Write the workflow YAML**

Create `.github/workflows/feature-test-suggester.yml`:

```yaml
name: Feature-Test Suggester

on:
  push:
    branches: [dev]   # v1: this branch ONLY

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
      - name: Checkout (full history for diff)
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install Anthropic SDK
        run: pip install anthropic==0.39.0

      - name: Run feature-test suggester
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          ANTHROPIC_MODEL: ${{ vars.ANTHROPIC_MODEL || 'claude-sonnet-4-5' }}
          BEFORE_SHA: ${{ github.event.before }}
          AFTER_SHA: ${{ github.sha }}
          PUSH_NUMBER: ${{ github.run_number }}
        run: python scripts/feature-test-suggester/suggest.py

      - name: Open PR with suggestions
        if: env.SUGGESTER_HAS_CHANGES == 'true'
        uses: peter-evans/create-pull-request@v6
        with:
          base: dev
          branch: bot/test-suggestions/${{ github.sha }}
          title: 'bot: tests for features in ${{ github.sha }}'
          body-path: .suggester-pr-body.md
          labels: bot, test-suggestions
          commit-message: 'bot: update FEATURES.txt and add suggested tests'
          add-paths: |
            FEATURES.txt
            scripts/test-deployments.sh
```

- [ ] **Step 3: Validate YAML parses**

Run:
```bash
python3 -c "import yaml; yaml.safe_load(open('.github/workflows/feature-test-suggester.yml'))"
```

Expected: no output, exit code 0.

- [ ] **Step 4: (Optional) Validate with actionlint if available**

Run:
```bash
which actionlint && actionlint .github/workflows/feature-test-suggester.yml || echo "actionlint not installed; skipping"
```

If installed, expect no errors. If not installed, the YAML parse check above is sufficient for v1.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/feature-test-suggester.yml
git commit -m "ci: add feature-test-suggester workflow (dev only)"
```

---

## Task 14: Write README and final integration check

**Files:**
- Create: `scripts/feature-test-suggester/README.md`

- [ ] **Step 1: Write `scripts/feature-test-suggester/README.md`**

```markdown
# Feature-Test Suggester

Two-stage Anthropic pipeline that runs in GitHub Actions on every push to
`dev`. Detects user-facing features added in the push, appends them
to `FEATURES.txt`, generates bash test cases for `scripts/test-deployments.sh`,
and opens a PR for review.

See the design spec at
`docs/superpowers/specs/2026-05-08-feature-test-suggester-design.md`.

## Layout

- `suggest.py` — orchestrator (entry point in CI)
- `stage1_features.py` — Anthropic call #1: extract features from a diff
- `stage2_tests.py`    — Anthropic call #2: design bash tests
- `apply_edits.py`     — pure-Python splicer + `bash -n` validator
- `prompts/features.md`, `prompts/tests.md` — system prompts
- `tests/`             — pytest suite (run locally)

## Local debugging

```bash
cd scripts/feature-test-suggester
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt

# Run the test suite
pytest -v

# Dry-run the orchestrator against a real diff (NOTE: hits the Anthropic API,
# costs a small amount). Replace SHAs with two real commits in your local repo.
export ANTHROPIC_API_KEY=sk-...
export ANTHROPIC_MODEL=claude-sonnet-4-5
export BEFORE_SHA=$(git rev-parse HEAD~1)
export AFTER_SHA=$(git rev-parse HEAD)
export PUSH_NUMBER=local
export GITHUB_ENV=$(mktemp)
export REPO_ROOT=$(git rev-parse --show-toplevel)
python suggest.py
cat "$REPO_ROOT/FEATURES.txt"
git diff "$REPO_ROOT/scripts/test-deployments.sh"
```

## CI setup

1. Add `ANTHROPIC_API_KEY` under repo Settings → Secrets and variables →
   Actions → Secrets.
2. (Optional) Add `ANTHROPIC_MODEL` as a Variable to override the default.
3. Push to `dev`. Watch the Actions tab.

## Skipping a run

Include `[skip-suggestions]` in your commit message and the workflow will
no-op for that push.

## Marker zones

The bot writes only inside these markers in `scripts/test-deployments.sh`.
Don't remove them — the splicer raises `MarkerMissingError` if a pair is
missing.

- Top-level: `# === AUTO-GENERATED TEST FUNCTIONS START ... END ===`
- Per scenario: `# === AUTO-GENERATED TESTS START ({scenario}) ... END ===`
  for `dev`, `local_prod`, `proxy`, `cloud`.
```

- [ ] **Step 2: Final integration check — full test suite + repo bash syntax**

Run from the repo root:
```bash
# All Python tests pass
cd scripts/feature-test-suggester
source .venv/bin/activate
pytest -v
deactivate
cd -

# Modified shell script still parses
bash -n scripts/test-deployments.sh

# Workflow YAML still parses
python3 -c "import yaml; yaml.safe_load(open('.github/workflows/feature-test-suggester.yml'))"
```

Expected: all pytest tests pass, both syntax checks exit 0.

- [ ] **Step 3: Commit**

```bash
git add scripts/feature-test-suggester/README.md
git commit -m "docs(suggester): README with local debug + CI setup"
```

- [ ] **Step 4: Push the branch**

```bash
git push origin dev
```

After pushing, the workflow will run for the FIRST TIME against itself
(pushing the suggester adds a meta-feature). Watch the Actions tab in
GitHub. The first run may produce a PR titled `bot: tests for features in
<sha>` — review and either merge or close it. If `ANTHROPIC_API_KEY` isn't
set yet in repo Secrets, the workflow will fail at the "Run feature-test
suggester" step with a clear error — set the secret and re-run.

---

## Summary

After all 14 tasks:
- 9 new files in `scripts/feature-test-suggester/` (orchestrator + 2 stage modules + splicer + 2 prompts + README + requirements + pytest config)
- 4 new test files (one per module)
- 1 new GitHub Actions workflow file
- 1 new `FEATURES.txt` at the repo root
- 5 new marker pairs added to `scripts/test-deployments.sh` (no runtime logic touched)
- ~13–15 passing pytest tests
- The first push of this branch to GitHub triggers the workflow against itself
