"""Live-source adapters for URL-sourced datasets (ADR-052).

Implementations of `shared.live_sources.LiveSourceAdapter`. Importing
this package eagerly registers the built-in adapters so `build_adapter`
can resolve `source_type` keys.
"""

# Importing the modules has the side-effect of letting the registry in
# `shared.live_sources` reach the implementation classes via
# importlib. We don't *need* to import them at startup — `build_adapter`
# does it lazily — but doing so here means import errors surface
# immediately rather than the first time a user creates a dataset.
from . import git_adapter  # noqa: F401
from . import push_adapter  # noqa: F401
from . import google_drive_adapter  # noqa: F401
from . import folder_adapter  # noqa: F401
from . import apple_mail_adapter  # noqa: F401

__all__ = [
    "git_adapter",
    "push_adapter",
    "google_drive_adapter",
    "folder_adapter",
    "apple_mail_adapter",
]
