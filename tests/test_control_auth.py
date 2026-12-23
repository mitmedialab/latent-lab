"""The processing server's control routes (``/sync-now``, ``/stop-watching``)
require the service-to-service token whenever ``AUTH_SECRET`` is set
(``processing_server/utils/control_auth.py`` + ``shared/auth/internal_token.py``):

- no header / a wrong token → 401; the right token → 200;
- without ``AUTH_SECRET`` the routes are open and the start-up log says so
  (one warning), with it one info line.

A tiny FastAPI app stands in for ``processing_server/main.py`` (whose
import pulls the whole pipeline); the dependency is the same object.
"""

from __future__ import annotations

import logging
import os
import sys

import pytest

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
PS_DIR = os.path.join(ROOT, "processing_server")
for p in (ROOT, PS_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from shared.auth.internal_token import HEADER_NAME, internal_token  # noqa: E402
from utils.control_auth import control_routes_locked, log_control_route_policy, require_internal_token  # noqa: E402


def _client():
    app = FastAPI()

    @app.post("/sync-now/{dataset_id}", dependencies=[Depends(require_internal_token)])
    async def sync_now(dataset_id: int):
        return {"status": "queued", "dataset_id": dataset_id}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return TestClient(app)


def test_locked_routes_need_the_internal_token(monkeypatch):
    monkeypatch.setenv("AUTH_SECRET", "a" * 64)
    assert control_routes_locked() is True
    client = _client()
    assert client.post("/sync-now/5").status_code == 401
    assert client.post("/sync-now/5", headers={HEADER_NAME: "not-the-token"}).status_code == 401
    assert client.post("/sync-now/5", headers={HEADER_NAME: ""}).status_code == 401
    ok = client.post("/sync-now/5", headers={HEADER_NAME: internal_token()})
    assert ok.status_code == 200 and ok.json() == {"status": "queued", "dataset_id": 5}
    # The header name is matched case-insensitively, like any HTTP header.
    assert client.post("/sync-now/5", headers={HEADER_NAME.lower(): internal_token()}).status_code == 200
    # Read-only routes stay open.
    assert client.get("/health").status_code == 200


def test_without_auth_secret_the_routes_are_open_and_the_log_says_so(monkeypatch, caplog):
    monkeypatch.delenv("AUTH_SECRET", raising=False)
    assert control_routes_locked() is False
    client = _client()
    assert client.post("/sync-now/5").status_code == 200
    logger = logging.getLogger("test-control-auth")
    with caplog.at_level(logging.INFO, logger="test-control-auth"):
        log_control_route_policy(logger)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "AUTH_SECRET" in warnings[0].getMessage()
    assert "/sync-now" in warnings[0].getMessage()


def test_with_auth_secret_the_log_is_an_info_line(monkeypatch, caplog):
    monkeypatch.setenv("AUTH_SECRET", "b" * 64)
    logger = logging.getLogger("test-control-auth-2")
    with caplog.at_level(logging.INFO, logger="test-control-auth-2"):
        log_control_route_policy(logger)
    assert [r.levelno for r in caplog.records] == [logging.INFO]
    assert HEADER_NAME in caplog.records[0].getMessage()
