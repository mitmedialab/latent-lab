"""Git source sync engine for URL-based live folder datasets (ADR-048).

A `GitRepoSync` clones a remote repo into a per-dataset working tree on
disk and computes added/modified/deleted/renamed files between two
commit SHAs. The change set has the same shape that `watchdog` produces
for local live folders, so the existing `MultiWatcher`/`process_queue`
machinery handles it without modification.

Tokens are read from environment variables at sync time and never
persisted or logged; clone URLs containing tokens are likewise not
logged.
"""

from __future__ import annotations

import asyncio
import base64
import fnmatch
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Iterable, Optional
from urllib.parse import urlparse, urlunparse

from shared.utils.logging import get_logger
from shared.git_source import (
    generate_webhook_secret,  # re-export
    github_blob_url,  # re-export
    repos_root,
    working_tree_path,
)

__all__ = [
    "DEFAULT_IGNORE_GLOBS",
    "DEFAULT_MAX_FILE_BYTES",
    "GitChangeSet",
    "GitRepoSync",
    "GitCommandError",
    "generate_webhook_secret",
    "github_blob_url",
    "repos_root",
    "working_tree_path",
    "matches_any",
    "symlink_in_path",
    "validate_source_ref",
]

logger = get_logger()


# Default ignore globs for git-sourced datasets. These match against the
# repo-relative POSIX path (forward slashes). `.git/` is always ignored
# regardless of this list.
DEFAULT_IGNORE_GLOBS: tuple[str, ...] = (
    ".git/**",
    "node_modules/**",
    "**/node_modules/**",
    "dist/**",
    "**/dist/**",
    "build/**",
    "**/build/**",
    ".next/**",
    "**/.next/**",
    "__pycache__/**",
    "**/__pycache__/**",
    ".venv/**",
    "venv/**",
    ".cache/**",
    "**/.cache/**",
    "coverage/**",
    "**/coverage/**",
    "*.lock",
    "**/*.lock",
    "*.lockb",
    "**/*.lockb",
    "package-lock.json",
    "**/package-lock.json",
    "pnpm-lock.yaml",
    "**/pnpm-lock.yaml",
    "yarn.lock",
    "**/yarn.lock",
    "*.log",
    "**/*.log",
    ".DS_Store",
    "**/.DS_Store",
)


DEFAULT_MAX_FILE_BYTES = 1 * 1024 * 1024  # 1 MB per ADR-048

# What a sync token must look like before it is handed to `git fetch` as a
# commit to recover (a full or abbreviated hex object id; SHA-256 repos go
# to 64).
_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{7,64}$")

# What a branch / tag name must look like before it reaches argv: git's
# own check-ref-format grammar, loosely — it starts with a letter or digit
# (never ``-``, which argv would read as an option) and uses only these
# characters; ``validate_source_ref`` adds the ``..`` / ``@{`` / ``.lock``
# rules.
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")

# Every git the sync runs gets these: no symbolic link is ever materialised
# in a tree the ingest reads (``core.symlinks=false`` checks a link out as
# a plain file holding the link text), and no credential prompt to hang
# on.
_GIT_GLOBAL_ARGS: tuple[str, ...] = ("-c", "core.symlinks=false")
_GIT_BASE_ENV = {"GIT_TERMINAL_PROMPT": "0"}


def validate_source_ref(ref: Optional[str]) -> str:
    """The branch / tag name a dataset row names, or ``ValueError`` when
    git must not see it: empty, a leading ``-`` (an option in argv),
    characters outside ``[A-Za-z0-9._/-]``, ``..``, ``//``, ``@{``, a
    component starting with ``.`` or ending in ``.lock``, or a trailing
    ``.`` / ``/`` — ``git check-ref-format --branch`` would refuse the
    same names."""
    text = (ref or "").strip()
    if not text or not _REF_RE.match(text):
        raise ValueError(f"invalid git ref {ref!r}")
    if ".." in text or "//" in text or "@{" in text or text.endswith((".", "/")):
        raise ValueError(f"invalid git ref {ref!r}")
    for component in text.split("/"):
        if component.startswith(".") or component.endswith(".lock"):
            raise ValueError(f"invalid git ref {ref!r}")
    return text


def symlink_in_path(root: str, path: str) -> bool:
    """True when ``path`` is a symbolic link, or any directory between
    ``root`` and it is one, or ``path`` is not under ``root`` at all. A
    link inside a synced tree can point anywhere on the worker's disk, so
    every walker refuses it (``os.walk`` never follows links, but it still
    lists them)."""
    root_abs = os.path.abspath(root)
    path_abs = os.path.abspath(path)
    try:
        rel = os.path.relpath(path_abs, root_abs)
    except ValueError:  # different drives (Windows)
        return True
    if rel == os.curdir or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return True
    current = root_abs
    for part in rel.split(os.sep):
        current = os.path.join(current, part)
        if os.path.islink(current):
            return True
    return False


@dataclass
class GitChangeSet:
    """Diff result between two commit SHAs.

    Paths are absolute filesystem paths inside the dataset's working
    tree; rename pairs are `(old_abs, new_abs)`. Same shape that
    `watchdog`'s `Handler` exposes via `get_changes()`.
    """

    new_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    renamed_files: list[tuple[str, str]] = field(default_factory=list)
    head_sha: Optional[str] = None
    # True when new_files enumerates the ENTIRE current tree (initial sync /
    # unknown base SHA) rather than a delta — consumers that support snapshot
    # reconciliation (v2 engine) use this to retract items missing from it.
    full_state: bool = False
    # Changed paths that the size/extension/glob filter rejected. A file that
    # WAS ingestible and no longer is (grew past max_file_bytes, extension
    # excluded later) would otherwise keep serving stale content — consumers
    # retract these (harmless no-op for never-ingested paths). Not part of
    # is_empty(): legacy consumers ignore it.
    filtered_files: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (
            self.new_files
            or self.deleted_files
            or self.modified_files
            or self.renamed_files
        )

    def as_watcher_changes(self) -> dict:
        """Return in the dict shape expected by MultiWatcher consumers."""
        return {
            "new_files": list(self.new_files),
            "deleted_files": list(self.deleted_files),
            "modified_files": list(self.modified_files),
            "renamed_files": list(self.renamed_files),
        }


def _passthrough_token(auth_token: Optional[str]) -> Optional[str]:
    """Return the per-dataset token as-is.

    Kept as a tiny indirection so the call sites read uniformly and so
    a future change (token refresh, key rotation, etc.) has one spot to
    grow into. Never logs the value.
    """
    return auth_token or None


def _auth_env(url: str, token: Optional[str]) -> dict:
    """Environment that authenticates git's HTTPS requests to ``url``'s
    origin with ``token`` — the same ``x-access-token:<token>`` Basic
    credential the sync used to embed in the URL, carried instead as a
    URL-scoped ``http.<origin>.extraheader`` through ``GIT_CONFIG_*`` (git
    ≥ 2.31) so the token never appears in argv (``ps``, crash reports, the
    command line a subprocess error quotes). Empty for a non-HTTPS URL or
    no token; the URL handed to git is then the plain ``source_url``."""
    if not token:
        return {}
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return {}
    origin = f"https://{parsed.hostname}"
    if parsed.port:
        origin += f":{parsed.port}"
    basic = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": f"http.{origin}/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }


def _redact_url(url: str) -> str:
    """Replace any embedded credentials with '***' for log safety."""
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        if parsed.port:
            host += f":{parsed.port}"
        return urlunparse(parsed._replace(netloc=f"***@{host}"))
    return url


def matches_any(rel_path: str, globs: Iterable[str]) -> bool:
    posix = rel_path.replace(os.sep, "/")
    for pat in globs:
        # fnmatch's `*` doesn't cross `/`, so "**/foo" patterns only match
        # one segment ahead. Approximate ** by also testing each tail.
        if fnmatch.fnmatchcase(posix, pat):
            return True
        if "**" in pat:
            # crude **: strip leading '**/' and test as suffix match
            stripped = pat.replace("**/", "")
            if fnmatch.fnmatchcase(posix, stripped):
                return True
            # match if any tail of the path matches the suffix
            parts = posix.split("/")
            for i in range(len(parts)):
                if fnmatch.fnmatchcase("/".join(parts[i:]), stripped):
                    return True
    return False


class GitCommandError(RuntimeError):
    """Raised when `git` exits non-zero."""


async def _run_git(
    args: list[str],
    *,
    cwd: Optional[str] = None,
    env: Optional[dict] = None,
    timeout: float = 120.0,
    log_args: Optional[list[str]] = None,
) -> str:
    """Run a git command and return stdout. Raises GitCommandError on failure.

    `log_args` is the version of `args` shown in logs/errors so secrets
    don't leak. If None, `args` is used directly (fine when no secrets).
    """
    safe_args = log_args or args
    logger.debug(f"git_sync: running git {' '.join(safe_args)} (cwd={cwd})")
    proc = await asyncio.create_subprocess_exec(
        "git",
        *_GIT_GLOBAL_ARGS,
        *args,
        cwd=cwd,
        env={**os.environ, **_GIT_BASE_ENV, **(env or {})},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise GitCommandError(
            f"git {' '.join(safe_args)} timed out after {timeout}s"
        )
    if proc.returncode != 0:
        err = stderr.decode("utf-8", errors="replace").strip()
        raise GitCommandError(
            f"git {' '.join(safe_args)} exited {proc.returncode}: {err}"
        )
    return stdout.decode("utf-8", errors="replace")


class GitRepoSync:
    """Per-dataset git source sync."""

    def __init__(
        self,
        dataset_id: int,
        source_url: str,
        source_ref: str,
        *,
        auth_token: Optional[str] = None,
        ignore_globs: tuple[str, ...] = DEFAULT_IGNORE_GLOBS,
        max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
        is_processable: Optional[callable] = None,
        need_full_history: bool = False,
    ) -> None:
        self.dataset_id = dataset_id
        self.source_url = source_url
        # The ref comes from the dataset row (user input): refuse anything
        # argv could read as an option or git as a traversal.
        self.source_ref = validate_source_ref(source_ref)
        self.auth_token = auth_token
        # When True, clone without `--depth=1` so `git blame` has full
        # history to attribute. ADR-058 author chunking sets this from
        # the dataset's settings; everything else stays shallow.
        self.need_full_history = need_full_history
        self.ignore_globs = tuple(ignore_globs)
        self.max_file_bytes = max_file_bytes
        # Caller-injected predicate (extension allowlist). If absent, accept
        # everything that survives the ignore globs / size cap.
        self.is_processable = is_processable
        self.work_tree = working_tree_path(dataset_id)
        self._lock = asyncio.Lock()

    # ---- Public API ----

    async def ensure_cloned(self) -> str:
        """Clone the repo if not already present. Returns the work-tree path."""
        async with self._lock:
            return await self._ensure_cloned_locked()

    async def fetch_and_diff(self, last_sha: Optional[str]) -> GitChangeSet:
        """Fetch the configured ref and diff against last_sha.

        If `last_sha` is None or unknown to the local repo, returns a
        change set whose `head_sha` reflects the freshly checked-out
        head and whose `new_files` enumerates every processable file in
        the working tree (so a fresh clone is treated as initial
        ingestion).
        """
        async with self._lock:
            await self._ensure_cloned_locked()
            await self._fetch_and_checkout()
            head_sha = (await _run_git(["rev-parse", "HEAD"], cwd=self.work_tree)).strip()

            have_base = bool(last_sha) and await self._has_commit(last_sha)
            if last_sha and not have_base:
                # The clone is --depth=1 (unless author chunking asked for
                # history), so a fresh working tree — the repos volume is
                # pruned on every deployment rebuild — never contains the
                # commit the dataset last synced at. The remote usually
                # still has it: fetch that one commit's tree and the sync
                # stays a real delta (only files that changed since are
                # re-ingested) instead of the full-state snapshot below.
                have_base = await self._try_fetch_commit(last_sha)

            if not have_base:
                # No prior state — treat the entire current tree as new.
                # full_state=True: this enumerates the WHOLE tree, so
                # snapshot-capable consumers can retract anything they hold
                # that is absent from it (a plain delta merge would leave
                # ghost items when last_sha was lost/rewritten).
                files = list(self._walk_processable_relpaths())
                changes = GitChangeSet(
                    new_files=[os.path.join(self.work_tree, f) for f in files],
                    head_sha=head_sha,
                    full_state=True,
                )
                logger.info(
                    f"git_sync[{self.dataset_id}]: initial sync — "
                    f"{len(files)} processable file(s) at {head_sha[:8]}"
                )
                return changes

            if last_sha == head_sha:
                logger.debug(
                    f"git_sync[{self.dataset_id}]: no change ({head_sha[:8]})"
                )
                return GitChangeSet(head_sha=head_sha)

            return await self._diff(last_sha, head_sha)

    async def remove_working_tree(self) -> None:
        """Delete the local working tree (called when a dataset is removed)."""
        async with self._lock:
            if os.path.isdir(self.work_tree):
                shutil.rmtree(self.work_tree, ignore_errors=True)
                logger.info(
                    f"git_sync[{self.dataset_id}]: removed working tree"
                )

    # ---- Internals ----

    async def _ensure_cloned_locked(self) -> str:
        if os.path.isdir(os.path.join(self.work_tree, ".git")):
            if self.need_full_history and await self._is_shallow():
                # Existing depth-1 clone but the dataset now wants
                # full history (e.g. user toggled author chunking on
                # an existing dataset). Unshallow in place.
                logger.info(
                    f"git_sync[{self.dataset_id}]: unshallowing existing "
                    f"depth-1 clone (need_full_history=True)"
                )
                token = _passthrough_token(self.auth_token)
                await _run_git(
                    ["fetch", "--unshallow", "--", self.source_url],
                    cwd=self.work_tree,
                    env=_auth_env(self.source_url, token),
                    timeout=600.0,
                )
            return self.work_tree

        os.makedirs(repos_root(), exist_ok=True)
        # Clean any partial state.
        if os.path.isdir(self.work_tree):
            shutil.rmtree(self.work_tree, ignore_errors=True)

        token = _passthrough_token(self.auth_token)
        safe_url = _redact_url(self.source_url)

        depth_flags = [] if self.need_full_history else ["--depth=1"]
        depth_label = "full" if self.need_full_history else "depth=1"
        logger.info(
            f"git_sync[{self.dataset_id}]: cloning {safe_url} @ {self.source_ref} "
            f"({depth_label}) -> {self.work_tree}"
        )
        # The token travels in the environment (``_auth_env``), never in
        # argv; ``--`` ends the options so the URL and path are positional.
        await _run_git(
            [
                "clone",
                *depth_flags,
                "--single-branch",
                "--branch",
                self.source_ref,
                "--",
                self.source_url,
                self.work_tree,
            ],
            env=_auth_env(self.source_url, token),
            timeout=600.0 if self.need_full_history else 300.0,
        )
        # Keep the stored remote free of any credential a user may have
        # typed into the URL (``.git/config`` lives on disk).
        await _run_git(
            ["remote", "set-url", "origin", self.source_url],
            cwd=self.work_tree,
        )
        return self.work_tree

    async def _fetch_and_checkout(self) -> None:
        token = _passthrough_token(self.auth_token)

        # Match the clone's depth policy. A --depth=1 fetch re-shallows a
        # repo even if it was previously unshallowed, so for datasets that
        # need full history (author chunking → git blame) we must fetch
        # full; otherwise every tick would re-shallow what
        # _ensure_cloned_locked just unshallowed, starving git blame and
        # churning the shallow boundary.
        depth_flags = [] if self.need_full_history else ["--depth=1"]
        # The token authenticates this fetch through the environment only —
        # nothing is persisted; ``--`` keeps the URL and refspec positional.
        await _run_git(
            ["fetch", *depth_flags, "--", self.source_url, self.source_ref],
            cwd=self.work_tree,
            env=_auth_env(self.source_url, token),
            timeout=600.0 if self.need_full_history else 300.0,
        )
        await _run_git(
            ["reset", "--hard", "FETCH_HEAD"],
            cwd=self.work_tree,
        )
        # Drop any untracked files left over from a prior tree.
        await _run_git(["clean", "-fdx"], cwd=self.work_tree)

    async def _try_fetch_commit(self, sha: str) -> bool:
        """Fetch one commit by id from the remote so it can serve as a diff
        base. Returns True when the commit is present afterwards.

        GitHub and GitLab serve any reachable commit by id; a commit that
        was force-pushed away, or a host that refuses fetch-by-SHA, makes
        the fetch fail and the caller falls back to a full-state sync.
        Shallow like the clone: only the commit and its tree arrive.
        """
        if not sha or not _COMMIT_SHA_RE.match(sha):
            logger.info(
                f"git_sync[{self.dataset_id}]: last sync token {sha!r} is not "
                f"a commit id; treating as initial sync"
            )
            return False
        token = _passthrough_token(self.auth_token)
        depth_flags = [] if self.need_full_history else ["--depth=1"]
        try:
            await _run_git(
                ["fetch", *depth_flags, "--", self.source_url, sha],
                cwd=self.work_tree,
                env=_auth_env(self.source_url, token),
                timeout=300.0,
            )
        except GitCommandError as e:
            detail = str(e)
            if token:
                detail = detail.replace(token, "***")
            logger.info(
                f"git_sync[{self.dataset_id}]: last synced commit {sha[:8]} is "
                f"not in the fresh clone and the remote did not serve it "
                f"({detail}); treating as initial sync"
            )
            return False
        if not await self._has_commit(sha):
            return False
        logger.info(
            f"git_sync[{self.dataset_id}]: recovered last synced commit "
            f"{sha[:8]} from the remote; diffing instead of a full-state sync"
        )
        return True

    async def _has_commit(self, sha: str) -> bool:
        try:
            await _run_git(
                ["cat-file", "-e", f"{sha}^{{commit}}"], cwd=self.work_tree
            )
            return True
        except GitCommandError:
            return False

    async def _is_shallow(self) -> bool:
        """Return True iff the working tree is a shallow clone."""
        try:
            out = await _run_git(
                ["rev-parse", "--is-shallow-repository"], cwd=self.work_tree
            )
            return out.strip().lower() == "true"
        except GitCommandError:
            return False

    async def _diff(self, base_sha: str, head_sha: str) -> GitChangeSet:
        """Compute change set between base_sha and head_sha."""
        out = await _run_git(
            [
                "diff",
                "--name-status",
                "-z",
                "--find-renames",
                f"{base_sha}",
                f"{head_sha}",
            ],
            cwd=self.work_tree,
        )

        added: list[str] = []
        modified: list[str] = []
        deleted: list[str] = []
        renamed: list[tuple[str, str]] = []
        # Changed paths the filter rejects. Any of them MAY have been
        # ingested while it still passed (smaller, or before an extension
        # exclusion) — dropping them silently would leave stale content, so
        # they ride along for consumers that can retract.
        filtered: list[str] = []

        # `-z` makes git emit NUL-separated records. Each record starts
        # with a status letter; renames are followed by two paths.
        tokens = out.split("\0")
        i = 0
        while i < len(tokens):
            status = tokens[i]
            if not status:
                i += 1
                continue
            code = status[0]
            if code in ("R", "C"):
                if i + 2 >= len(tokens):
                    break
                old_rel = tokens[i + 1]
                new_rel = tokens[i + 2]
                i += 3
                if not self._accepts_rel(new_rel):
                    # New side is filtered out — treat as deletion of the old
                    # (and flag the new side, which may itself have been
                    # ingested under this path before).
                    filtered.append(os.path.join(self.work_tree, new_rel))
                    if self._accepts_rel(old_rel):
                        deleted.append(os.path.join(self.work_tree, old_rel))
                    else:
                        filtered.append(os.path.join(self.work_tree, old_rel))
                    continue
                if not self._accepts_rel(old_rel):
                    # Old side was filtered before — treat as new file, but
                    # flag the old path in case it predates the filter.
                    filtered.append(os.path.join(self.work_tree, old_rel))
                    added.append(os.path.join(self.work_tree, new_rel))
                    continue
                renamed.append(
                    (
                        os.path.join(self.work_tree, old_rel),
                        os.path.join(self.work_tree, new_rel),
                    )
                )
            else:
                if i + 1 >= len(tokens):
                    break
                rel = tokens[i + 1]
                i += 2
                if not self._accepts_rel(rel):
                    filtered.append(os.path.join(self.work_tree, rel))
                    continue
                abs_path = os.path.join(self.work_tree, rel)
                if code == "A":
                    added.append(abs_path)
                elif code == "M":
                    modified.append(abs_path)
                elif code == "D":
                    deleted.append(abs_path)
                elif code == "T":
                    # Type change (e.g. file <-> symlink). Treat as modify.
                    modified.append(abs_path)
                # 'U' (unmerged) shouldn't appear on a fresh fetched ref.

        cs = GitChangeSet(
            new_files=added,
            modified_files=modified,
            deleted_files=deleted,
            renamed_files=renamed,
            head_sha=head_sha,
            filtered_files=filtered,
        )
        logger.info(
            f"git_sync[{self.dataset_id}]: diff {base_sha[:8]}..{head_sha[:8]} "
            f"new={len(added)} mod={len(modified)} del={len(deleted)} "
            f"ren={len(renamed)} filtered={len(filtered)}"
        )
        return cs

    # ---- File filtering ----

    def _accepts_rel(self, rel_path: str) -> bool:
        """Apply ignore globs, size cap, and extension allowlist."""
        if not rel_path:
            return False
        if matches_any(rel_path, self.ignore_globs):
            return False
        if self.is_processable is not None and not self.is_processable(rel_path):
            return False
        abs_path = os.path.join(self.work_tree, rel_path)
        # A symbolic link (the file, or a directory on the way to it) can
        # point anywhere on this disk: never ingested. Deleted files are
        # gone and pass (nothing to check).
        if symlink_in_path(self.work_tree, abs_path):
            return False
        # Size check requires the file to exist locally; for deletions
        # the file is gone, so we accept.
        try:
            if os.path.isfile(abs_path):
                if os.path.getsize(abs_path) > self.max_file_bytes:
                    return False
        except OSError:
            pass
        return True

    def _walk_processable_relpaths(self):
        for root, dirs, files in os.walk(self.work_tree, followlinks=False):
            # Prune ignored directories early for performance. .git is
            # never indexed, and a symlinked directory is never entered
            # (os.walk would not descend into it, but lists it).
            if ".git" in dirs:
                dirs.remove(".git")
            pruned = []
            for d in dirs:
                if os.path.islink(os.path.join(root, d)):
                    pruned.append(d)
                    continue
                rel_dir = os.path.relpath(os.path.join(root, d), self.work_tree)
                if matches_any(rel_dir + "/", self.ignore_globs) or matches_any(
                    rel_dir, self.ignore_globs
                ):
                    pruned.append(d)
            for d in pruned:
                dirs.remove(d)

            for f in files:
                abs_file = os.path.join(root, f)
                if os.path.islink(abs_file):
                    continue
                rel = os.path.relpath(abs_file, self.work_tree)
                if self._accepts_rel(rel):
                    yield rel


