"""URL parity between the MCP client and the FastAPI app server.

The smoke test for /v1/auth/device covers ONE surface. That left the
rest of the MCP client (`upload_csv`, `search`, `list_datasets`, ...)
free to drift — and it had: it shipped pointing at `/upload-csv`,
`/search`, `/datasets`, none of which exist on the server. The agent
got 404s in production.

This test reads both files statically and asserts that every URL the
MCP client builds resolves to a registered route in `app_server/main.py`
(or one of the auth sub-routers). It avoids importing either module so
it stays cheap and dep-free.

What it catches:

  * Method-typo paths (``/datasets`` vs ``/dataset``).
  * Endpoint that was renamed without updating the client.
  * New client method pointing at a route that was never built.

What it does NOT catch (the smoke test or live integration does):

  * Wrong request body shape on a path that exists.
  * Auth/permissions errors at runtime.
  * Server-side bugs in the handler.
"""

from __future__ import annotations

import os
import re
from typing import Iterable, Set, Tuple

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ---------------------------------------------------------------------------
# Extract URL paths the MCP client actually calls.
# ---------------------------------------------------------------------------

# Three call shapes in client.py:
#   await self._authed_get("/path/{var}")
#   await self._authed_post("/path/{var}", ...)
#   await self._http.{post,get,...}(f"{self.api_url}/path/{var}", ...)
_AUTHED_CALL = re.compile(
    r'self\._authed_(?:get|post|patch|delete|put)\(\s*f?"([^"]+)"',
)
_RAW_CALL = re.compile(
    r'self\._http\.(?:get|post|patch|delete|put)\(\s*f"\{self\.api_url\}(/[^"]+)"',
)


def _normalize_template(path: str) -> str:
    """Convert f-string interpolations to FastAPI path-param shape so
    the two sources can be compared.

    The client writes ``f"/dataset/{dataset_id}"``, the server declares
    ``"/dataset/{id}"``; we normalise both to ``/dataset/{X}``.
    """
    # f-string interpolation -> {X}
    path = re.sub(r"\{[^}]+\}", "{X}", path)
    return path.rstrip("/")


def _extract_client_paths() -> Set[str]:
    src = open(os.path.join(REPO_ROOT, "python", "src", "latentlab", "mcp", "client.py")).read()
    paths: Set[str] = set()
    for m in _AUTHED_CALL.finditer(src):
        paths.add(_normalize_template(m.group(1)))
    for m in _RAW_CALL.finditer(src):
        paths.add(_normalize_template(m.group(1)))
    return paths


# ---------------------------------------------------------------------------
# Extract registered FastAPI routes (across main.py + auth routers).
# ---------------------------------------------------------------------------

_DECORATOR_ROUTE = re.compile(
    r'@(?:app|router)\.(?:get|post|patch|delete|put)\(\s*\n?\s*"([^"]+)"',
    re.MULTILINE,
)


def _extract_server_paths() -> Set[str]:
    files = [
        os.path.join(REPO_ROOT, "app_server", "main.py"),
        # Auth sub-routers — these mount under /v1 in main.py, so we
        # add that prefix manually below.
        (os.path.join(REPO_ROOT, "app_server", "api", "v1", "auth", "device.py"), "/v1/auth/device"),
        (os.path.join(REPO_ROOT, "app_server", "api", "v1", "auth", "api_keys.py"), "/v1/auth/api-keys"),
        (os.path.join(REPO_ROOT, "app_server", "api", "v1", "auth", "router.py"), "/v1/auth"),
    ]
    paths: Set[str] = set()
    for entry in files:
        if isinstance(entry, tuple):
            fp, prefix = entry
        else:
            fp, prefix = entry, ""
        if not os.path.isfile(fp):
            continue
        src = open(fp).read()
        for m in _DECORATOR_ROUTE.finditer(src):
            raw = m.group(1)
            full = (prefix + raw) if prefix else raw
            paths.add(_normalize_template(full))
    return paths


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def client_paths() -> Set[str]:
    return _extract_client_paths()


@pytest.fixture(scope="module")
def server_paths() -> Set[str]:
    return _extract_server_paths()


def test_client_extracts_at_least_the_known_paths(client_paths):
    """Sanity: regex didn't silently match nothing."""
    expected_substrings = {
        "/v1/auth/me",          # whoami
        "/dataset",             # list / get
        "/upload/sheet",        # csv upload (after fix)
        "/qa-search",           # search (after fix)
        "/create-live-url-dataset",
    }
    for needle in expected_substrings:
        assert any(needle in p for p in client_paths), (
            f"Expected client to call something containing {needle!r}; "
            f"got {sorted(client_paths)}"
        )


def test_server_extracts_a_reasonable_route_count(server_paths):
    """Sanity: the route extractor isn't broken."""
    assert len(server_paths) > 30, f"only {len(server_paths)} routes found"
    # Spot-check a few high-traffic ones we know exist.
    assert "/dataset" in server_paths
    assert "/upload/sheet" in server_paths
    assert "/v1/auth/device/start" in server_paths


def test_every_mcp_client_path_is_a_registered_route(client_paths, server_paths):
    """The bug we just fixed: MCP client called /upload-csv, /search,
    /datasets — none of which existed on the server. This test would
    have failed loudly."""
    missing = sorted(p for p in client_paths if p not in server_paths)
    if missing:
        pytest.fail(
            "MCP client calls paths the server doesn't expose:\n  "
            + "\n  ".join(missing)
            + "\n\nServer paths sampled (first 30):\n  "
            + "\n  ".join(sorted(server_paths)[:30])
        )
