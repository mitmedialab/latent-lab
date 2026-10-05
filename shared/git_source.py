"""Deprecated shim — git-specific helpers moved to `shared.live_sources`.

Kept as a thin re-export so prior imports keep working. New code should
import from `shared.live_sources` directly.
"""

from shared.live_sources import (
    generate_webhook_secret,
    github_blob_url,
    repos_root,
    working_tree_path,
)

__all__ = [
    "generate_webhook_secret",
    "github_blob_url",
    "repos_root",
    "working_tree_path",
]
