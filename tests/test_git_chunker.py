"""Unit tests for processing_server.utils.git_chunker (ADR-058).

Each test builds a tiny throwaway git repo in tmp_path with a known
authorship pattern, runs the chunker against it, and asserts the
returned regions match what `git blame` should produce.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


# Make the chunker importable without touching the processing-server's
# implicit sys.path. (It's not on sys.path by default in this repo
# because it's installed via the docker image's working dir.)
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "processing_server"))

from utils.git_chunker import (  # noqa: E402
    AuthorChunk,
    author_chunks_for_file,
    detect_mailmap_needed,
)


# ---------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------


def _git(work_tree: Path, *args: str, env_overrides: dict | None = None) -> str:
    env = os.environ.copy()
    env.setdefault("GIT_AUTHOR_DATE", "2026-01-01T00:00:00+00:00")
    env.setdefault("GIT_COMMITTER_DATE", "2026-01-01T00:00:00+00:00")
    if env_overrides:
        env.update(env_overrides)
    result = subprocess.run(
        ["git", *args],
        cwd=str(work_tree),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"git {' '.join(args)} failed: {result.stderr or result.stdout}"
        )
    return result.stdout


def _init_repo(tmp_path: Path) -> Path:
    work = tmp_path / "repo"
    work.mkdir()
    _git(work, "init", "-q")
    _git(work, "config", "user.email", "init@example.com")
    _git(work, "config", "user.name", "Init")
    _git(work, "config", "commit.gpgsign", "false")
    return work


def _commit_as(
    work: Path,
    name: str,
    email: str,
    rel: str,
    content: str,
    msg: str = "edit",
) -> None:
    """Write content to rel inside the repo and commit it as (name,email)."""
    full = work / rel
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content)
    _git(work, "add", rel)
    _git(
        work,
        "-c",
        f"user.name={name}",
        "-c",
        f"user.email={email}",
        "commit",
        "-q",
        "-m",
        msg,
    )


def _has_git() -> bool:
    return shutil.which("git") is not None


pytestmark = pytest.mark.skipif(not _has_git(), reason="git not installed")


# ---------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------


def test_single_author_yields_one_chunk(tmp_path):
    work = _init_repo(tmp_path)
    text = "line one\nline two\nline three\nline four\nline five\n"
    _commit_as(work, "Alice", "alice@example.com", "src/a.py", text)

    chunks = author_chunks_for_file(str(work), "src/a.py", min_region_lines=2)

    assert len(chunks) == 1
    c = chunks[0]
    assert c.author_name == "Alice"
    assert c.author_email == "alice@example.com"
    assert c.chunk_start_line == 1
    assert c.chunk_end_line == 5
    assert c.text.splitlines() == [
        "line one",
        "line two",
        "line three",
        "line four",
        "line five",
    ]
    # ISO date present and parseable
    assert "T" in c.commit_date and len(c.commit_date) >= 19


def test_two_authors_split_into_two_chunks(tmp_path):
    work = _init_repo(tmp_path)
    # Alice writes the file.
    alice_lines = "\n".join(f"alice line {i}" for i in range(1, 11)) + "\n"
    _commit_as(work, "Alice", "alice@example.com", "src/a.py", alice_lines)

    # Bob appends 10 more lines.
    bob_addition = "\n".join(f"bob line {i}" for i in range(1, 11)) + "\n"
    _commit_as(
        work, "Bob", "bob@example.com", "src/a.py", alice_lines + bob_addition
    )

    chunks = author_chunks_for_file(str(work), "src/a.py", min_region_lines=2)

    assert len(chunks) == 2
    assert chunks[0].author_email == "alice@example.com"
    assert chunks[0].chunk_start_line == 1
    assert chunks[0].chunk_end_line == 10
    assert chunks[1].author_email == "bob@example.com"
    assert chunks[1].chunk_start_line == 11
    assert chunks[1].chunk_end_line == 20


def test_short_run_absorbed_by_longer_neighbor(tmp_path):
    """A single-line Bob fix inside an Alice function should be absorbed
    into the surrounding Alice region with min_region_lines=5."""
    work = _init_repo(tmp_path)
    # 1) Alice writes 20 lines.
    alice = [f"alice line {i}" for i in range(1, 21)]
    _commit_as(
        work, "Alice", "alice@example.com", "src/a.py", "\n".join(alice) + "\n"
    )
    # 2) Bob changes one line in the middle.
    modified = list(alice)
    modified[9] = "BOB FIXED THIS"
    _commit_as(
        work,
        "Bob",
        "bob@example.com",
        "src/a.py",
        "\n".join(modified) + "\n",
        msg="typo fix",
    )

    chunks = author_chunks_for_file(str(work), "src/a.py", min_region_lines=5)

    # The 1-line Bob region is shorter than 5; absorbed into Alice.
    assert len(chunks) == 1
    assert chunks[0].author_email == "alice@example.com"
    assert chunks[0].chunk_end_line - chunks[0].chunk_start_line + 1 == 20


def test_short_run_preserved_when_min_is_one(tmp_path):
    """With min_region_lines=1 absorption is disabled; same scenario
    above must yield 3 chunks."""
    work = _init_repo(tmp_path)
    alice = [f"alice line {i}" for i in range(1, 21)]
    _commit_as(
        work, "Alice", "alice@example.com", "src/a.py", "\n".join(alice) + "\n"
    )
    modified = list(alice)
    modified[9] = "BOB FIXED THIS"
    _commit_as(
        work,
        "Bob",
        "bob@example.com",
        "src/a.py",
        "\n".join(modified) + "\n",
    )

    chunks = author_chunks_for_file(str(work), "src/a.py", min_region_lines=1)

    assert len(chunks) == 3
    assert [c.author_email for c in chunks] == [
        "alice@example.com",
        "bob@example.com",
        "alice@example.com",
    ]
    assert chunks[1].chunk_start_line == 10
    assert chunks[1].chunk_end_line == 10


def test_whitespace_only_change_ignored_with_w(tmp_path):
    """A whitespace-only re-format must not reassign blame to the
    formatter when ignore_whitespace=True (default)."""
    work = _init_repo(tmp_path)
    alice = ["def hello():", "    return 1", "    return 2", "    return 3"]
    _commit_as(
        work, "Alice", "alice@example.com", "src/a.py", "\n".join(alice) + "\n"
    )
    # Formatter changes indentation only — Carol's noise commit.
    reformatted = ["def hello():", "  return 1", "  return 2", "  return 3"]
    _commit_as(
        work,
        "Carol",
        "carol@example.com",
        "src/a.py",
        "\n".join(reformatted) + "\n",
        msg="reformat",
    )

    chunks = author_chunks_for_file(
        str(work),
        "src/a.py",
        min_region_lines=1,
        ignore_whitespace=True,
    )

    # The body lines should still belong to Alice; only the unchanged
    # `def hello():` line is unambiguously Alice's too. So one chunk.
    emails = {c.author_email for c in chunks}
    assert "alice@example.com" in emails
    assert "carol@example.com" not in emails


def test_blame_failure_returns_empty(tmp_path):
    """If git blame fails (file doesn't exist), chunker returns []
    instead of raising."""
    work = _init_repo(tmp_path)
    _commit_as(work, "Alice", "alice@example.com", "src/a.py", "x\n")

    chunks = author_chunks_for_file(str(work), "src/does-not-exist.py")
    assert chunks == []


def test_detect_mailmap_needed_flags_aliased_committer(tmp_path):
    work = _init_repo(tmp_path)
    _commit_as(work, "Alice", "alice@work.com", "f1", "1\n")
    _commit_as(work, "Alice", "alice@personal.com", "f2", "2\n")
    _commit_as(work, "Bob", "bob@example.com", "f3", "3\n")
    _commit_as(work, "Carol", "carol@example.com", "f4", "4\n")

    assert detect_mailmap_needed(str(work)) is True

    # Add a .mailmap and re-test — flag should clear.
    (work / ".mailmap").write_text("Alice <alice@work.com> <alice@personal.com>\n")
    assert detect_mailmap_needed(str(work)) is False


def test_chunk_records_have_isoformat_dates(tmp_path):
    work = _init_repo(tmp_path)
    _commit_as(
        work,
        "Alice",
        "alice@example.com",
        "src/a.py",
        "one\ntwo\nthree\n",
    )

    chunks = author_chunks_for_file(str(work), "src/a.py")
    assert chunks
    iso = chunks[0].commit_date
    # Should be parseable via fromisoformat
    import datetime
    parsed = datetime.datetime.fromisoformat(iso)
    assert parsed.year == 2026
