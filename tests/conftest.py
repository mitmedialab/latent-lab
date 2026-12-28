"""Shared fixtures and import-time stubs for the test suite.

Many modules in this repo (notably ``processing_server.utils.data``) pull in
heavy optional dependencies — GCP SDKs, pypdfium2, Docling, etc. — at import
time. The routing/dispatch tests only exercise small pure-Python helpers, so
we stub those out before the real modules load to keep the test environment
lightweight (pytest + aiohttp + requests + python-dateutil are enough).
"""

from __future__ import annotations

import datetime
import os
import sys
import types
from unittest import mock

import pytest


def _default_local_db_env() -> None:
    """The legacy ``shared.database`` module builds its engine at import time
    from env config (it does NOT connect — pools are lazy; see
    ``connector._create_local_engine``). Default to the local profile so
    importing it at collection time needs no real database and no
    DB_CONNECTION_NAME. ``setdefault`` means suites that configure a real
    database (TEST_DATABASE_URL worlds) always win by setting env first.
    """
    os.environ.setdefault("DB_LOCAL", "true")
    os.environ.setdefault("DB_HOST", "localhost")
    os.environ.setdefault("DB_PORT", "5432")
    os.environ.setdefault("DB_USER", "test")
    os.environ.setdefault("DB_PASSWORD", "test")
    os.environ.setdefault("DB_NAME", "test")


_default_local_db_env()


def _install_stubs() -> None:
    """Replace heavy modules with minimal stubs if they're not already loaded."""
    # GCP stubs required by shared.database.database (import-time dependency).
    # MagicMock is used so attribute access (e.g. `from ... import Connector`)
    # succeeds without enumerating every exported name.
    # Guarded so real google.* packages are not clobbered if already present.
    # Only stub when the real SDK is absent — a MagicMock ``google`` is not a
    # package, so it would break real ``google.auth``/``gspread`` imports in
    # environments that DO have the SDKs installed (e.g. the Postgres-backed
    # redesign/auth suites).
    import importlib.util

    # Probe each name individually: environments often have PART of the
    # google namespace (google-genai pulls google-auth, so google.oauth2 is
    # real) while google.cloud.sql.connector is absent. Stubbing on an
    # all-or-nothing probe either clobbers real modules or — the CI failure
    # mode — leaves shared.database.connector's google.cloud import broken.
    for _mod in (
        "google",
        "google.cloud",
        "google.cloud.sql",
        "google.cloud.sql.connector",
        "google.oauth2",
        "google.oauth2.service_account",
    ):
        try:
            _present = importlib.util.find_spec(_mod) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            _present = False
        if not _present and _mod not in sys.modules:
            sys.modules[_mod] = mock.MagicMock()

    if "processing_server.utils.data" not in sys.modules:
        # Ensure the parent packages exist first.
        import processing_server  # noqa: F401
        import processing_server.utils  # noqa: F401

        stub = types.ModuleType("processing_server.utils.data")
        stub.get_ocr_embeddings_cache = lambda: {}
        stub.PARSER_EMBEDS = False
        stub.OCR_PARSING = False
        stub.OCR_PARSER_URL = "http://stub"
        sys.modules["processing_server.utils.data"] = stub

    # ``aiofiles`` is a runtime dep of processing_server but is intentionally
    # not in the lightweight test deps (see tests/README.md). The
    # ``_process_multimodal_batch`` code path that some tests exercise lazily
    # imports it. Provide a sync-backed shim so those tests can run without
    # pulling in the real package.
    if "aiofiles" not in sys.modules:
        class _AsyncFile:
            def __init__(self, path, mode):
                self._f = open(path, mode)

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                self._f.close()
                return False

            async def read(self):
                return self._f.read()

            async def write(self, data):
                return self._f.write(data)

        def _open(path, mode="rb"):
            return _AsyncFile(path, mode)

        stub = types.ModuleType("aiofiles")
        stub.open = _open
        sys.modules["aiofiles"] = stub


_install_stubs()


def evict_pathless_shared_stubs(prefixes: tuple = ("shared", "sklearn")) -> None:
    """Remove sys.modules entries under ``prefixes`` that are plain
    ModuleType stubs (no ``__file__`` and no ``__path__``) left behind by
    earlier test modules, so tests that need the real package can import it
    from disk. Real modules and package-shaped stubs are left untouched.

    ``sklearn`` is included by default for the same reason as ``shared``:
    test_agentic_ui_actions.py / test_qa_document_grouping.py stub it at
    module scope, and in environments where the real scikit-learn IS
    installed the bare stub would otherwise shadow it for every
    later-collected module ("'sklearn' is not a package").
    """
    for name in list(sys.modules):
        if not any(name == p or name.startswith(p + ".") for p in prefixes):
            continue
        mod = sys.modules[name]
        if getattr(mod, "__file__", None) is None and not hasattr(mod, "__path__"):
            del sys.modules[name]


def pytest_collectstart(collector) -> None:
    """Run the stub eviction before EVERY test module is imported.

    Several test files stub the ``shared`` tree at module scope so they can
    import app-server code without heavy deps (test_agentic_ui_actions.py is
    collected first and is the usual source). Those bare stubs otherwise
    persist in sys.modules and break collection of every later module that
    imports the real package ("'shared' is not a package" /
    "(unknown location)"). A handful of files called the evictor manually;
    hooking collection makes every module — current and future — start from
    a clean ``shared`` tree, while stub-style modules re-create their own
    stubs via their existing ensure-if-missing guards.
    """
    import pytest as _pytest

    if isinstance(collector, _pytest.Module):
        evict_pathless_shared_stubs()


@pytest.fixture(autouse=True)
def _queue_clock_trails_database(monkeypatch):
    """Keep the Postgres-backed suites independent of clock agreement.

    ``shared.jobs.enqueue`` stamps ``run_after`` with THIS process's clock and
    ``claim`` compares it with the database's ``now()``. The suites enqueue
    and claim in the same breath, so they pass only while the database clock
    is not behind the test host's. That holds on Linux and in CI, where
    Postgres shares the host's clock. Docker Desktop's VM on macOS runs a few
    milliseconds behind, and a just-enqueued job then reads as "not due yet":
    ``claim`` returns None and a drained queue leaves work undone. Running the
    queue's client-side clock one second early removes the dependency; the
    opposite skew (database ahead) is harmless.
    """
    if not os.getenv("TEST_DATABASE_URL"):
        return
    try:
        import shared.jobs.queue as queue
    except ImportError:
        return
    real_utcnow = getattr(queue, "_utcnow", None)
    if real_utcnow is None:
        return
    monkeypatch.setattr(
        queue, "_utcnow", lambda: real_utcnow() - datetime.timedelta(seconds=1)
    )


@pytest.fixture(autouse=True)
def _reset_rate_limiters():
    """The app server's in-process rate limiters (``app_server/rate_limit.py``)
    keep their sliding windows in module state, so a file that exercises the
    login / password-reset / device endpoints many times would hit its own
    429 after a dozen tests in the same process. Each test starts with empty
    windows; the limiter's own tests set their state up explicitly."""
    yield
    import sys as _sys
    for _name in ("rate_limit", "app_server.rate_limit"):
        _mod = _sys.modules.get(_name)
        if _mod is not None and hasattr(_mod, "reset_all"):
            try:
                _mod.reset_all()
            except Exception:  # pragma: no cover - never fail a test on cleanup
                pass
