"""Author-region chunker for git-sourced datasets (ADR-058).

Given a path inside a git working tree, returns a list of
``AuthorChunk`` records — one per contiguous run of lines attributed
to the same author by ``git blame``. Short runs (typically single-line
typo fixes) are absorbed into the surrounding majority author so the
chunker doesn't produce dozens of meaningless splits.

Designed to be called from synchronous code paths in
``utils.data.get_data_from_folder``; ``processing_server.git_sync``
already exists for the async / clone-management side. Both modules
shell out to ``git``; we keep them separate so the chunker can be
unit-tested against a small fixture repo without touching the live-
source machinery.

Binary files are out of scope — the chunker assumes the caller has
already filtered to text files via ``is_supported_extension``. Blame
on a binary file is meaningless and ``git blame`` will return an
empty stream.
"""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass, field
from typing import List, Optional

logger = logging.getLogger(__name__)


@dataclass
class AuthorChunk:
    """One contiguous same-author region within a single file."""

    text: str
    author_name: str
    author_email: str
    commit_sha: str
    commit_date: str  # ISO-8601, e.g. "2026-05-15T01:23:45+00:00"
    chunk_start_line: int  # 1-indexed, inclusive
    chunk_end_line: int  # 1-indexed, inclusive


@dataclass
class _BlameLine:
    """Per-line blame record after porcelain parse, before collapse."""

    source: str
    author_name: str
    author_email: str
    commit_sha: str
    commit_date: str
    line_number: int


def author_chunks_for_file(
    work_tree: str,
    rel_path: str,
    *,
    min_region_lines: int = 5,
    ignore_whitespace: bool = True,
    mailmap: bool = True,
    timeout_seconds: float = 30.0,
) -> List[AuthorChunk]:
    """Run git blame on ``rel_path`` and return author-grouped regions.

    Returns an empty list if the file has no blameable content (empty
    file, binary, blame error). Errors are logged at warning level and
    swallowed — the caller's loop should fall back to one-Object-per-
    file behavior for files we can't chunk.

    Honours ``.git-blame-ignore-revs`` at the repo root when present.
    """
    args = ["blame", "--porcelain"]
    if ignore_whitespace:
        args.append("-w")
    args.extend(["-M", "-C"])
    if mailmap:
        args.append("--no-progress")  # cosmetic; mailmap reading happens regardless
    ignore_revs_path = os.path.join(work_tree, ".git-blame-ignore-revs")
    if os.path.isfile(ignore_revs_path):
        args.extend(["--ignore-revs-file", ".git-blame-ignore-revs"])
    args.extend(["--", rel_path])

    try:
        result = subprocess.run(
            ["git", *args],
            cwd=work_tree,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        logger.warning(
            f"git_chunker: blame timed out / failed for {rel_path}: {e}"
        )
        return []
    if result.returncode != 0:
        logger.warning(
            f"git_chunker: blame exited {result.returncode} for "
            f"{rel_path}: {result.stderr.strip()[:200]}"
        )
        return []

    lines = _parse_porcelain(result.stdout)
    if not lines:
        return []

    regions = _collapse_runs(lines)
    regions = _absorb_short_runs(regions, lines, min_region_lines)
    return [_build_chunk(r, lines) for r in regions]


# ---------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------


@dataclass
class _Region:
    start_idx: int  # index into the _BlameLine list (0-indexed)
    end_idx: int    # inclusive
    # Canonical author identity for this region. Set when the region
    # is first created (from the consensus author) and preserved
    # across absorption merges — `lines[start_idx]` may belong to a
    # minority author after a short run has been absorbed, so we
    # can't reread identity from the line list.
    author_id: tuple = field(default_factory=tuple)
    # Index of a representative blame line whose metadata becomes the
    # AuthorChunk's commit_sha / commit_date. For unmerged regions
    # this is start_idx; for merged regions it's a line owned by the
    # canonical author (so the metadata is consistent).
    canonical_idx: int = -1


def _parse_porcelain(stdout: str) -> List[_BlameLine]:
    """Parse ``git blame --porcelain`` output into per-line records.

    Porcelain format (per ``git help blame``):

        <sha> <orig_lineno> <final_lineno> [<num_lines_in_group>]
        author <name>
        author-mail <<email>>
        author-time <unix_ts>
        author-tz <tz>
        committer <name>
        committer-mail <<email>>
        ...
        summary <subject>
        filename <path>
        \\t<source line>

    Subsequent appearances of the same commit emit only the one-line
    header; author/etc metadata is cached per-sha and reused.

    The cache populate happens when we hit the tab-prefixed source
    line — by then all the header keys for this commit's first
    appearance have arrived. Populating earlier (e.g. after seeing
    ``author-mail``) misses ``author-time``/``author-tz`` and leaves
    every blame line for the commit dated to the epoch.
    """
    by_sha: dict = {}
    out: List[_BlameLine] = []

    cur_sha: Optional[str] = None
    cur_final_line: Optional[int] = None
    cur_author_name: Optional[str] = None
    cur_author_email: Optional[str] = None
    cur_author_time: Optional[int] = None
    cur_author_tz: Optional[str] = None

    for raw in stdout.splitlines():
        if raw.startswith("\t"):
            if cur_sha is None or cur_final_line is None:
                continue  # malformed; skip
            cached = by_sha.get(cur_sha)
            if cached is None:
                cached = {
                    "name": cur_author_name or "",
                    "email": cur_author_email or "",
                    "time": cur_author_time or 0,
                    "tz": cur_author_tz or "+0000",
                }
                by_sha[cur_sha] = cached
            out.append(
                _BlameLine(
                    source=raw[1:],
                    author_name=cached["name"],
                    author_email=cached["email"],
                    commit_sha=cur_sha,
                    commit_date=_iso_from_unix(cached["time"], cached["tz"]),
                    line_number=cur_final_line,
                )
            )
            cur_author_name = cur_author_email = None
            cur_author_time = None
            cur_author_tz = None
            continue

        parts = raw.split(" ", 3)
        if len(parts) >= 3 and _looks_like_sha(parts[0]):
            cur_sha = parts[0]
            try:
                cur_final_line = int(parts[2])
            except ValueError:
                cur_final_line = None
            continue
        if " " not in raw:
            continue
        key, _, value = raw.partition(" ")
        if key == "author":
            cur_author_name = value
        elif key == "author-mail":
            cur_author_email = value.strip("<>")
        elif key == "author-time":
            try:
                cur_author_time = int(value)
            except ValueError:
                pass
        elif key == "author-tz":
            cur_author_tz = value

    return out


def _looks_like_sha(token: str) -> bool:
    return len(token) == 40 and all(c in "0123456789abcdef" for c in token)


def _iso_from_unix(ts: int, tz: str) -> str:
    """Render `(unix_ts, "+0000")` to an ISO-8601 timestamp string."""
    import datetime as dt
    try:
        # tz looks like "+0000" or "-0530"
        sign = 1 if tz.startswith("+") else -1
        hh = int(tz[1:3])
        mm = int(tz[3:5])
        offset = dt.timezone(sign * dt.timedelta(hours=hh, minutes=mm))
    except Exception:
        offset = dt.timezone.utc
    return dt.datetime.fromtimestamp(ts, tz=offset).isoformat()


def _identity(line: _BlameLine) -> tuple:
    """Stable key used to decide whether two lines share an author.

    We key on email (lower-cased) primarily; name is a tiebreaker so
    different humans sharing a noreply alias don't collapse. ``--mailmap``
    is honoured upstream by git itself when configured.
    """
    return (line.author_email.lower(), line.author_name)


def _collapse_runs(lines: List[_BlameLine]) -> List[_Region]:
    """Group consecutive lines with the same author identity."""
    if not lines:
        return []
    regions: List[_Region] = []
    start = 0
    for i in range(1, len(lines)):
        if _identity(lines[i]) != _identity(lines[i - 1]):
            regions.append(
                _Region(
                    start_idx=start,
                    end_idx=i - 1,
                    author_id=_identity(lines[start]),
                    canonical_idx=start,
                )
            )
            start = i
    regions.append(
        _Region(
            start_idx=start,
            end_idx=len(lines) - 1,
            author_id=_identity(lines[start]),
            canonical_idx=start,
        )
    )
    return regions


def _absorb_short_runs(
    regions: List[_Region],
    lines: List[_BlameLine],
    min_region_lines: int,
) -> List[_Region]:
    """Merge runs shorter than ``min_region_lines`` into a neighbor.

    Strategy: walk regions left-to-right. When a short region is
    found, merge it into whichever neighbor (left or right) has the
    larger line count. If only one neighbor exists, use it. If
    neither neighbor has the same author as the absorbed region but
    one is short itself, prefer absorbing into the longer one — this
    avoids two short regions chain-merging into a third short one.

    After absorption, adjacent regions with the same author are
    re-collapsed in a final pass.
    """
    if not regions or min_region_lines <= 1:
        return regions

    def length(r: _Region) -> int:
        return r.end_idx - r.start_idx + 1

    def merge(host: _Region, other: _Region) -> _Region:
        """Absorb `other` into `host`. Host's identity wins."""
        start = min(host.start_idx, other.start_idx)
        end = max(host.end_idx, other.end_idx)
        return _Region(
            start_idx=start,
            end_idx=end,
            author_id=host.author_id,
            canonical_idx=host.canonical_idx,
        )

    # Iterate until stable; absorbing can leave adjacent same-author
    # regions that need a second collapse pass.
    changed = True
    while changed:
        changed = False
        out: List[_Region] = []
        i = 0
        while i < len(regions):
            r = regions[i]
            if length(r) >= min_region_lines:
                out.append(r)
                i += 1
                continue

            left = out[-1] if out else None
            right = regions[i + 1] if i + 1 < len(regions) else None

            if left is None and right is None:
                out.append(r)
                i += 1
                continue

            if left is None:
                out.append(merge(right, r))
                i += 2
                changed = True
                continue
            if right is None:
                out[-1] = merge(left, r)
                i += 1
                changed = True
                continue

            # Pick the longer neighbor as the host.
            if length(left) >= length(right):
                out[-1] = merge(left, r)
                i += 1
            else:
                out.append(merge(right, r))
                i += 2
            changed = True
        regions = out
        # Re-collapse any adjacent same-author regions produced by
        # absorption. Compares region.author_id, not lines[idx], so a
        # merged region keeps its host's identity for this check.
        if regions:
            collapsed: List[_Region] = [regions[0]]
            for r in regions[1:]:
                prev = collapsed[-1]
                if prev.author_id == r.author_id:
                    collapsed[-1] = merge(prev, r)
                    changed = True
                else:
                    collapsed.append(r)
            regions = collapsed

    return regions


def _build_chunk(region: _Region, lines: List[_BlameLine]) -> AuthorChunk:
    """Produce an `AuthorChunk` from a region's line span.

    Author identity comes from ``region.canonical_idx`` (which always
    points at a line owned by the region's host author, even after
    absorption). The chunk's text is the full span — including any
    minority-author lines that got absorbed. The minority-author
    commit_sha for those lines is recoverable by re-blaming the
    source range if anyone needs it.
    """
    span = lines[region.start_idx : region.end_idx + 1]
    canonical = lines[region.canonical_idx]
    text = "\n".join(l.source for l in span)
    return AuthorChunk(
        text=text,
        author_name=canonical.author_name,
        author_email=canonical.author_email,
        commit_sha=canonical.commit_sha,
        commit_date=canonical.commit_date,
        chunk_start_line=span[0].line_number,
        chunk_end_line=span[-1].line_number,
    )


def detect_mailmap_needed(work_tree: str, threshold: int = 3) -> bool:
    """Return True iff this repo has multiple emails per author name
    and no ``.mailmap`` at root.

    Cheap one-shot check used to emit a one-line operator hint at
    ingest time. Not exposed in the UI — strictly a log message.
    """
    if os.path.isfile(os.path.join(work_tree, ".mailmap")):
        return False
    try:
        result = subprocess.run(
            [
                "git",
                "log",
                "--all",
                "--format=%an<%ae>",
            ],
            cwd=work_tree,
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
        if result.returncode != 0:
            return False
        by_name: dict = {}
        for row in result.stdout.splitlines():
            if "<" not in row:
                continue
            name, _, email = row.partition("<")
            name = name.strip()
            email = email.rstrip(">").strip().lower()
            by_name.setdefault(name, set()).add(email)
        return any(len(emails) >= 2 for emails in by_name.values()) and len(
            by_name
        ) >= threshold
    except (subprocess.TimeoutExpired, OSError):
        return False
