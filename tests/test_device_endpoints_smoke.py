"""End-to-end smoke for the device-code FastAPI endpoints (ADR-055).

`test_device_flow.py` covers the *state machine* by replicating the row
mutations the handlers perform. That left the request layer uncovered
— URL construction, header reads, `Depends()` wiring — and a missing
``import os`` slipped through review. This file mounts the real
router on a minimal FastAPI app and drives it with TestClient so that
class of bug fails loudly in CI.

Scope:

  * POST /v1/auth/device/start    — verifies the verification_url
                                    honours PUBLIC_BASE_URL
  * POST /v1/auth/device/poll     — happy path through approved →
                                    consumed (plaintext returned once)
  * Second poll returns 'denied'  — replay protection holds across
                                    the FastAPI/Pydantic layer
"""

from __future__ import annotations

import datetime as _dt
import importlib.util
import logging
import os
import sys
import types

import pytest


# ---------------------------------------------------------------------------
# Loader — same pattern as test_device_flow.py, plus the app_server modules.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def deps():
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.device_endpoints")
    sys.modules["shared.utils.logging"] = log_stub

    # Stub `jwt` — the endpoints we exercise here (`/start`, `/poll`,
    # plus the early-return paths in `/info`) never reach `jwt.decode`.
    # System-installed PyJWT pulls in a broken `cryptography` binding
    # in some envs; the stub keeps the test hermetic.
    if "jwt" not in sys.modules:
        jwt_stub = types.ModuleType("jwt")

        class _ExpiredSignatureError(Exception):
            pass

        class _PyJWTError(Exception):
            pass

        def _decode(*_a, **_kw):
            raise _PyJWTError("stubbed")

        jwt_stub.decode = _decode
        jwt_stub.ExpiredSignatureError = _ExpiredSignatureError
        jwt_stub.PyJWTError = _PyJWTError
        jwt_stub.InvalidTokenError = _PyJWTError
        sys.modules["jwt"] = jwt_stub

    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)

    from sqlalchemy import create_engine
    from sqlalchemy.orm import DeclarativeBase, sessionmaker
    from sqlalchemy.pool import StaticPool

    class Base(DeclarativeBase):
        pass

    db_pkg = types.ModuleType("shared.database")
    db_pkg.Base = Base
    sys.modules["shared.database"] = db_pkg
    db_database = types.ModuleType("shared.database.database")
    db_database.Base = Base
    sys.modules["shared.database.database"] = db_database

    db_models = types.ModuleType("shared.database.models")
    db_models.__path__ = [os.path.join(repo_root, "shared", "database", "models")]
    sys.modules["shared.database.models"] = db_models

    spec = importlib.util.spec_from_file_location(
        "shared.database.models.auth",
        os.path.join(repo_root, "shared", "database", "models", "auth.py"),
    )
    auth_models = importlib.util.module_from_spec(spec)
    sys.modules["shared.database.models.auth"] = auth_models
    spec.loader.exec_module(auth_models)
    db_pkg.User = auth_models.User
    db_pkg.ApiKey = auth_models.ApiKey
    db_pkg.DeviceCode = auth_models.DeviceCode

    auth_pkg = types.ModuleType("shared.auth")
    auth_pkg.__path__ = [os.path.join(repo_root, "shared", "auth")]
    sys.modules["shared.auth"] = auth_pkg
    spec = importlib.util.spec_from_file_location(
        "shared.auth.api_key",
        os.path.join(repo_root, "shared", "auth", "api_key.py"),
    )
    ak = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.api_key"] = ak
    spec.loader.exec_module(ak)

    # Auth models are loaded above; their tables are now registered
    # against `Base.metadata`. Create the engine + tables AFTER that
    # so `device_codes` actually exists on the engine.
    #
    # `StaticPool` + `check_same_thread=False` keeps one shared
    # connection across threads — TestClient dispatches sync handlers
    # to a thread pool, and SQLite `:memory:` databases are
    # per-connection (not per-engine), so without this the worker
    # thread would see an empty DB.
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def get_database():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    db_pkg.get_database = get_database
    db_database.get_database = get_database

    # Now we can load the app_server modules. Reset any prior cached
    # entries so re-runs see a fresh module graph.
    for name in (
        "app_server",
        "app_server.api",
        "app_server.api.v1",
        "app_server.api.v1.auth",
        "app_server.api.v1.auth.utils",
        "app_server.api.v1.auth.device",
    ):
        sys.modules.pop(name, None)

    app_pkg = types.ModuleType("app_server")
    app_pkg.__path__ = [os.path.join(repo_root, "app_server")]
    sys.modules["app_server"] = app_pkg
    api_pkg = types.ModuleType("app_server.api")
    api_pkg.__path__ = [os.path.join(repo_root, "app_server", "api")]
    sys.modules["app_server.api"] = api_pkg
    v1_pkg = types.ModuleType("app_server.api.v1")
    v1_pkg.__path__ = [os.path.join(repo_root, "app_server", "api", "v1")]
    sys.modules["app_server.api.v1"] = v1_pkg
    auth_app_pkg = types.ModuleType("app_server.api.v1.auth")
    auth_app_pkg.__path__ = [os.path.join(repo_root, "app_server", "api", "v1", "auth")]
    sys.modules["app_server.api.v1.auth"] = auth_app_pkg

    # AUTH_SECRET is checked at module import time (warning) and at
    # request time (error). Set a value so neither path complains.
    os.environ["AUTH_SECRET"] = os.environ.get("AUTH_SECRET", "test-secret-for-smoke")

    spec = importlib.util.spec_from_file_location(
        "app_server.api.v1.auth.utils",
        os.path.join(repo_root, "app_server", "api", "v1", "auth", "utils.py"),
    )
    utils_mod = importlib.util.module_from_spec(spec)
    sys.modules["app_server.api.v1.auth.utils"] = utils_mod
    spec.loader.exec_module(utils_mod)

    spec = importlib.util.spec_from_file_location(
        "app_server.api.v1.auth.device",
        os.path.join(repo_root, "app_server", "api", "v1", "auth", "device.py"),
    )
    device_mod = importlib.util.module_from_spec(spec)
    sys.modules["app_server.api.v1.auth.device"] = device_mod
    spec.loader.exec_module(device_mod)

    return {
        "ak": ak,
        "Base": Base,
        "User": auth_models.User,
        "ApiKey": auth_models.ApiKey,
        "DeviceCode": auth_models.DeviceCode,
        "Session": Session,
        "device_mod": device_mod,
        "get_database": get_database,
    }


# ---------------------------------------------------------------------------
# App + client fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def app(deps):
    from fastapi import FastAPI

    a = FastAPI()
    a.include_router(deps["device_mod"].router, prefix="/v1")
    return a


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient

    return TestClient(app)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_start_returns_codes_and_honors_public_base_url(deps, client, monkeypatch):
    """The bug we just fixed: `_verification_url` referenced `os` without
    importing it, so /start crashed with NameError before returning.
    This test would have failed loudly."""
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test")

    r = client.post("/v1/auth/device/start", json={"client_name": "smoke"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["device_code"]
    assert "-" in body["user_code"]            # ABCD-1234 shape
    assert body["verification_url"] == "https://example.test/device"
    assert body["expires_in"] > 0
    assert body["interval"] >= 1


def test_start_strips_trailing_api_segment(deps, client, monkeypatch):
    """If PUBLIC_BASE_URL is configured with a trailing /api (some
    deployments do because the FastAPI lives under /api), the helper
    must strip it — the /device page lives on the Next.js client at the
    root."""
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://example.test/api")

    r = client.post("/v1/auth/device/start", json={})
    assert r.status_code == 200, r.text
    assert r.json()["verification_url"] == "https://example.test/device"


def test_start_falls_back_to_request_base_url_when_env_missing(deps, client, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)

    r = client.post("/v1/auth/device/start", json={})
    assert r.status_code == 200, r.text
    # TestClient defaults to http://testserver
    assert r.json()["verification_url"].endswith("/device")


def test_poll_unknown_device_code_returns_denied(deps, client):
    r = client.post("/v1/auth/device/poll", json={"device_code": "no-such-code"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "denied"


def test_poll_pending_then_consumed(deps, client):
    """End-to-end: start → simulate approval directly on the row →
    poll (returns key once) → poll again (denied, replay-blocked)."""
    Session = deps["Session"]
    User = deps["User"]
    ApiKey = deps["ApiKey"]
    DeviceCode = deps["DeviceCode"]

    # 1. Kick off via the real endpoint to get a device_code
    r = client.post("/v1/auth/device/start", json={"client_name": "smoke"})
    device_code = r.json()["device_code"]

    # 2. Simulate the /approve handler's side-effects directly (we
    #    don't have a NextAuth cookie in tests; the state machine is
    #    covered by test_device_flow.py).
    s = Session()
    user = User(email=f"u-{os.urandom(4).hex()}@test.invalid", is_active=True)
    s.add(user)
    s.commit()

    minted = deps["ak"].mint_key()
    api_key = ApiKey(
        user_id=user.id,
        prefix=minted.prefix,
        key_hash=minted.key_hash,
        name="device",
        expires_at=_dt.datetime.utcnow() + _dt.timedelta(days=365),
    )
    s.add(api_key)
    s.flush()

    row = s.query(DeviceCode).filter(DeviceCode.device_code == device_code).first()
    assert row is not None, "start should have committed a row"
    row.status = "approved"
    row.user_id = user.id
    row.api_key_id = api_key.id
    row.api_key_plain = minted.full_key
    row.approved_at = _dt.datetime.utcnow()
    s.commit()
    s.close()

    # 3. First poll — must return the plaintext once.
    r = client.post("/v1/auth/device/poll", json={"device_code": device_code})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "approved"
    assert body["api_key"] == minted.full_key
    assert body["api_key_prefix"] == minted.prefix

    # 4. Second poll — replay must be denied.
    r = client.post("/v1/auth/device/poll", json={"device_code": device_code})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "denied"


def test_info_requires_session_cookie(deps, client):
    """No NextAuth session → 401, never 500. Catches dependency-wiring
    regressions in `_resolve_session_user`."""
    r = client.get("/v1/auth/device/info", params={"user_code": "ABCD-1234"})
    assert r.status_code == 401, r.text


def test_info_rejects_api_key_bearer(deps, client):
    """API keys can't approve device codes (lateral-movement guard)."""
    r = client.get(
        "/v1/auth/device/info",
        params={"user_code": "ABCD-1234"},
        headers={"Authorization": "Bearer lk_live_deadbeefdeadbeefdeadbeefdeadbeef"},
    )
    assert r.status_code == 403, r.text
