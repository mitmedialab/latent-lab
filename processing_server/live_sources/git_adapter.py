"""Git source adapter — wraps `GitRepoSync` for the LiveSourceAdapter
interface declared in `shared.live_sources`.

Heavy clone/fetch/diff logic stays in `processing_server/git_sync.py`;
this file is the thin glue that exposes that engine through the generic
adapter contract.
"""

from __future__ import annotations

from typing import Optional

from shared.live_sources import (
    LiveSourceChangeSet,
    github_blob_url,
    working_tree_path,
)
from shared.utils.logging import get_logger

logger = get_logger()


class GitSourceAdapter:
    """LiveSourceAdapter for git remotes.

    `from_dataset` is the registry-friendly factory: `build_adapter`
    looks up the impl path and calls this classmethod with the Dataset
    object, leaving the adapter free to read whatever fields it needs.
    """

    source_type = "git"

    def __init__(
        self,
        dataset_id: int,
        source_url: str,
        source_ref: str,
        auth_token: Optional[str] = None,
        is_processable: Optional[callable] = None,
        need_full_history: bool = False,
    ) -> None:
        # Lazy import: avoids loading the git CLI dependency unless a
        # git-sourced dataset actually exists.
        from git_sync import GitRepoSync

        self.dataset_id = dataset_id
        self.source_url = source_url
        self.source_ref = source_ref or "main"
        self._sync = GitRepoSync(
            dataset_id=dataset_id,
            source_url=source_url,
            source_ref=self.source_ref,
            auth_token=auth_token,
            is_processable=is_processable,
            need_full_history=need_full_history,
        )

    # ---- Registry hook ------------------------------------------------

    @classmethod
    def from_dataset(cls, dataset, **overrides) -> "GitSourceAdapter":
        import os as _os

        from utils.data import is_supported_extension
        from shared.auth.crypto import decrypt as crypto_decrypt

        # Decrypt the per-dataset PAT at adapter construction time so
        # the rest of git_sync stays oblivious to the at-rest envelope.
        ciphertext = overrides.get(
            "auth_secret_ciphertext", dataset.auth_secret_ciphertext
        )
        token = crypto_decrypt(ciphertext) if ciphertext else None

        settings = dataset.settings or {}

        # ADR-058: full clone (not --depth=1) is required for blame-
        # based author chunking. Read directly from dataset.settings so
        # toggling the flag on an existing dataset triggers a lazy
        # unshallow on the next sync.
        need_full = settings.get("code_chunking_method") == "author"

        # ADR-059: compose the deployment-wide allowlist
        # (is_supported_extension) with the dataset's per-instance
        # exclude_extensions list. A file passes iff its extension is
        # supported AND not on the exclusion list. Settings stores the
        # exclusions already canonicalized (lowercase, leading dot).
        excluded = set(settings.get("exclude_extensions") or [])
        if excluded:
            def _is_processable(path: str, _excluded=excluded) -> bool:
                if not is_supported_extension(path):
                    return False
                ext = _os.path.splitext(path)[1].lower()
                return ext not in _excluded
            composed_predicate = _is_processable
        else:
            composed_predicate = is_supported_extension

        return cls(
            dataset_id=dataset.id,
            source_url=overrides.get("source_url", dataset.source_url),
            source_ref=overrides.get("source_ref", dataset.source_ref),
            auth_token=overrides.get("auth_token", token),
            is_processable=overrides.get("is_processable", composed_predicate),
            need_full_history=overrides.get("need_full_history", need_full),
        )

    # ---- LiveSourceAdapter --------------------------------------------

    @property
    def work_tree(self) -> str:
        return working_tree_path(self.dataset_id)

    async def ensure_ready(self) -> str:
        """Idempotent clone. Returns the work-tree path."""
        return await self._sync.ensure_cloned()

    async def fetch_changes(
        self, last_sync_token: Optional[str]
    ) -> LiveSourceChangeSet:
        cs = await self._sync.fetch_and_diff(last_sync_token)
        return LiveSourceChangeSet(
            new_files=list(cs.new_files),
            modified_files=list(cs.modified_files),
            deleted_files=list(cs.deleted_files),
            renamed_files=list(cs.renamed_files),
            sync_token=cs.head_sha,
            full_state=cs.full_state,
            filtered_files=list(cs.filtered_files),
        )

    async def current_sync_token(self) -> Optional[str]:
        """Return the work tree's current HEAD SHA without doing a fetch."""
        import subprocess
        try:
            out = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=self.work_tree
            )
            return out.decode("utf-8").strip()
        except Exception as e:
            logger.warning(
                f"git_sync[{self.dataset_id}]: current_sync_token failed: {e}"
            )
            return None

    def link_for(
        self,
        item_id: str,
        *,
        start_line: Optional[int] = None,
        end_line: Optional[int] = None,
    ) -> Optional[str]:
        """Return a github.com/.../blob/<ref>/<rel> URL when applicable.

        `item_id` is an absolute path inside the work tree, as emitted
        by `fetch_changes`. Falls back to None for non-GitHub remotes;
        the caller substitutes a `file://...` link in that case.

        ``start_line`` / ``end_line`` (1-indexed, inclusive) append a
        ``#L<s>-L<e>`` fragment so the GitHub viewer highlights an
        author region (ADR-058 author chunking).
        """
        import os
        try:
            rel = os.path.relpath(item_id, self.work_tree)
        except ValueError:
            return None
        return github_blob_url(
            self.source_url,
            self.source_ref,
            rel,
            start_line=start_line,
            end_line=end_line,
        )

    def cleanup(self) -> None:
        # Synchronous wrapper — adapters declare cleanup as sync since
        # it's only called from teardown paths.
        import asyncio
        try:
            asyncio.run(self._sync.remove_working_tree())
        except RuntimeError:
            # Already inside an event loop — schedule and forget.
            loop = asyncio.get_event_loop()
            loop.create_task(self._sync.remove_working_tree())
