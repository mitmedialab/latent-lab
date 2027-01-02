"""Makes ``shared.database.database`` importable in a lightweight test
environment, without a real Postgres connection, Google Cloud SDKs, or
the full AI-provider / bulk-DB-utility dependency tree the rest of the
``shared`` package pulls in.

Two problems, two fixes:

1. ``shared/__init__.py`` and ``shared/database/__init__.py`` eagerly
   import things this project never uses (every AI provider SDK;
   tqdm/scikit-learn-based bulk-commit helpers) just by being imported
   at all -- that's a property of those packages, not of what
   export_collection.py actually needs from them. Rather than installing
   that entire unrelated tree (or whack-a-mole stubbing each transitive
   import as it's discovered), we pre-register ``shared`` and
   ``shared.database`` in sys.modules as plain package stand-ins with
   their real ``__path__`` set. Python's import system then considers
   both packages already imported -- their real __init__.py files never
   run -- while still importing the real ``shared.database.database``
   and ``shared.database.connector`` submodules from disk via normal
   import machinery, since __path__ points at the real directories.
   ``shared.utils`` (needed by database.py) is left real and unstubbed;
   it's lightweight (stdlib only).
2. ``shared/database/connector.py`` imports google.cloud.sql.connector
   and google.oauth2.service_account at module level purely so it *can*
   build a Cloud SQL engine. Mocking those (same approach as the main
   repo's tests/conftest.py) lets the import succeed without the real
   packages installed. DB_LOCAL=true (plus dummy host/user/password/
   name) makes connector.connect() take the lazy local-engine branch,
   which only opens a real socket on first use -- never at import time
   -- and every test here rebinds the engine to an in-memory SQLite
   database before using it (see test_export_collection.py), so that
   real pg8000 connection attempt never actually happens.
"""

from __future__ import annotations

import os
import sys
import types
from unittest import mock

os.environ.setdefault("DB_LOCAL", "true")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_USER", "test")
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("DB_NAME", "test")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _stub_package(name: str, real_path: str) -> None:
    """Registers ``name`` as an already-imported package backed by
    ``real_path``, without running the real __init__.py at that path."""
    if name in sys.modules:
        return
    mod = types.ModuleType(name)
    mod.__path__ = [real_path]
    mod.__package__ = name
    sys.modules[name] = mod


_stub_package("shared", os.path.join(_REPO_ROOT, "shared"))
_stub_package("shared.database", os.path.join(_REPO_ROOT, "shared", "database"))

for _mod in (
    "google",
    "google.cloud",
    "google.cloud.sql",
    "google.cloud.sql.connector",
    "google.oauth2",
    "google.oauth2.service_account",
):
    if _mod not in sys.modules:
        sys.modules[_mod] = mock.MagicMock()
