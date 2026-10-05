"""End-to-end smoke for the forgot-password endpoints (ADR-063).

Mounts the real auth router on a minimal FastAPI app backed by
in-memory SQLite and drives it with TestClient — same loader approach
as ``test_device_endpoints_smoke.py``. Email delivery is captured by
patching the router's background delivery hook, so the tests assert on
the exact reset URL a user would receive.

Covered:
  * reset-request never echoes the token and answers identically for
    known, unknown, and throttled emails (no account enumeration)
  * full happy path: request → emailed link → reset → new password
    verifies, old one doesn't, DB sessions are revoked
  * tokens are single-use, expire, and are namespaced away from the
    email-verification token flow
  * new_password shorter than 8 chars is rejected at the schema layer
  * per-email throttling caps deliveries
"""

from __future__ import annotations

import datetime as _dt
import importlib.util
import logging
import os
import sys
import types
from urllib.parse import parse_qs, urlparse

import pytest


# ---------------------------------------------------------------------------
# Loader — same pattern as test_device_endpoints_smoke.py.
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def deps():
    pytest.importorskip("sqlalchemy")
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    pytest.importorskip("bcrypt")
    pytest.importorskip("jwt")

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.password_reset")
    sys.modules["shared.utils.logging"] = log_stub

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

    # Real shared.auth + shared.email_tasks subtrees, imported through
    # path-only package stubs so `shared/__init__.py` (heavy AI-client
    # imports) never runs.
    auth_pkg = types.ModuleType("shared.auth")
    auth_pkg.__path__ = [os.path.join(repo_root, "shared", "auth")]
    sys.modules["shared.auth"] = auth_pkg
    email_pkg = types.ModuleType("shared.email_tasks")
    email_pkg.__path__ = [os.path.join(repo_root, "shared", "email_tasks")]
    sys.modules["shared.email_tasks"] = email_pkg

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

    for name in (
        "app_server",
        "app_server.api",
        "app_server.api.v1",
        "app_server.api.v1.auth",
        "app_server.api.v1.auth.utils",
        "app_server.api.v1.auth.router",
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

    os.environ["AUTH_SECRET"] = os.environ.get("AUTH_SECRET", "test-secret-for-smoke")

    spec = importlib.util.spec_from_file_location(
        "app_server.api.v1.auth.utils",
        os.path.join(repo_root, "app_server", "api", "v1", "auth", "utils.py"),
    )
    utils_mod = importlib.util.module_from_spec(spec)
    sys.modules["app_server.api.v1.auth.utils"] = utils_mod
    spec.loader.exec_module(utils_mod)

    spec = importlib.util.spec_from_file_location(
        "app_server.api.v1.auth.router",
        os.path.join(repo_root, "app_server", "api", "v1", "auth", "router.py"),
    )
    router_mod = importlib.util.module_from_spec(spec)
    sys.modules["app_server.api.v1.auth.router"] = router_mod
    spec.loader.exec_module(router_mod)

    from shared.auth.services.auth_service import AuthService
    from shared.auth.services.password_service import PasswordService
    from shared.auth.repositories import (
        AccountRepository,
        SessionRepository,
        UserRepository,
        VerificationTokenRepository,
    )

    def make_auth_service(session):
        return AuthService(
            user_repository=UserRepository(session),
            session_repository=SessionRepository(session),
            account_repository=AccountRepository(session),
            verification_token_repository=VerificationTokenRepository(session),
            password_service=PasswordService(),
        )

    return {
        "Base": Base,
        "models": auth_models,
        "Session": Session,
        "router_mod": router_mod,
        "make_auth_service": make_auth_service,
        "PasswordService": PasswordService,
    }


@pytest.fixture()
def app(deps):
    from fastapi import FastAPI

    a = FastAPI()
    a.include_router(deps["router_mod"].router, prefix="/v1")
    return a


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient

    return TestClient(app)


@pytest.fixture(autouse=True)
def fresh_state(deps, monkeypatch):
    """Empty tables, empty throttle, deterministic public URL, and a
    recorder in place of real email delivery."""
    models = deps["models"]
    s = deps["Session"]()
    for table in ("sessions", "verification_tokens", "users"):
        s.execute(models.User.metadata.tables[table].delete())
    s.commit()
    s.close()

    deps["router_mod"]._reset_request_log.clear()
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://ll.example.test")

    delivered = []
    monkeypatch.setattr(
        deps["router_mod"],
        "_deliver_password_reset_email",
        lambda to_email, reset_url: delivered.append((to_email, reset_url)),
    )
    yield delivered


def _create_user(deps, email="user@example.com", password="original-pass-123"):
    s = deps["Session"]()
    svc = deps["make_auth_service"](s)
    user = svc.register_user(email=email, password=password)
    s.close()
    return user


def _password_matches(deps, email, password):
    models = deps["models"]
    s = deps["Session"]()
    user = s.query(models.User).filter_by(email=email).one()
    s.close()
    return deps["PasswordService"]().verify_password(password, user.hashed_password)


GENERIC = "If your email is registered, you will receive a password reset link shortly."


# ---------------------------------------------------------------------------
# reset-request
# ---------------------------------------------------------------------------


def test_request_never_echoes_token(deps, client, fresh_state):
    _create_user(deps)
    r = client.post(
        "/v1/auth/password/reset-request", json={"email": "user@example.com"}
    )
    assert r.status_code == 200
    assert r.json() == {"message": GENERIC}
    assert "token" not in r.json()
    assert len(fresh_state) == 1
    to_email, reset_url = fresh_state[0]
    assert to_email == "user@example.com"
    assert reset_url.startswith("https://ll.example.test/reset-password?")


def test_request_unknown_email_indistinguishable(deps, client, fresh_state):
    r = client.post(
        "/v1/auth/password/reset-request", json={"email": "ghost@example.com"}
    )
    assert r.status_code == 200
    assert r.json() == {"message": GENERIC}
    assert fresh_state == []  # nothing delivered, same response


def test_request_falls_back_to_nextauth_url(deps, client, fresh_state, monkeypatch):
    _create_user(deps)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("NEXTAUTH_URL", "https://fallback.example.test/")
    client.post(
        "/v1/auth/password/reset-request", json={"email": "user@example.com"}
    )
    _, reset_url = fresh_state[0]
    assert reset_url.startswith("https://fallback.example.test/reset-password?")


def test_request_throttled_after_three(deps, client, fresh_state):
    _create_user(deps)
    for _ in range(5):
        r = client.post(
            "/v1/auth/password/reset-request", json={"email": "user@example.com"}
        )
        assert r.status_code == 200
        assert r.json() == {"message": GENERIC}
    assert len(fresh_state) == 3


# ---------------------------------------------------------------------------
# reset (redeem)
# ---------------------------------------------------------------------------


def _request_and_parse_link(client, fresh_state, email="user@example.com"):
    r = client.post("/v1/auth/password/reset-request", json={"email": email})
    assert r.status_code == 200
    _, reset_url = fresh_state[-1]
    query = parse_qs(urlparse(reset_url).query)
    return query["token"][0], query["email"][0]


def test_full_reset_flow(deps, client, fresh_state):
    _create_user(deps, password="original-pass-123")
    token, email = _request_and_parse_link(client, fresh_state)
    assert email == "user@example.com"

    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "brand-new-pass-456"},
    )
    assert r.status_code == 200

    assert _password_matches(deps, "user@example.com", "brand-new-pass-456")
    assert not _password_matches(deps, "user@example.com", "original-pass-123")


def test_token_is_single_use(deps, client, fresh_state):
    _create_user(deps)
    token, email = _request_and_parse_link(client, fresh_state)

    first = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "brand-new-pass-456"},
    )
    assert first.status_code == 200
    second = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "other-new-pass-789"},
    )
    assert second.status_code == 400
    assert _password_matches(deps, "user@example.com", "brand-new-pass-456")


def test_wrong_token_rejected(deps, client, fresh_state):
    _create_user(deps)
    _request_and_parse_link(client, fresh_state)
    r = client.post(
        "/v1/auth/password/reset",
        json={
            "email": "user@example.com",
            "token": "not-the-real-token",
            "new_password": "brand-new-pass-456",
        },
    )
    assert r.status_code == 400


def test_expired_token_rejected(deps, client, fresh_state):
    models = deps["models"]
    _create_user(deps)
    token, email = _request_and_parse_link(client, fresh_state)

    s = deps["Session"]()
    s.query(models.VerificationToken).update(
        {"expires": _dt.datetime.utcnow() - _dt.timedelta(minutes=1)}
    )
    s.commit()
    s.close()

    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "brand-new-pass-456"},
    )
    assert r.status_code == 400
    assert _password_matches(deps, "user@example.com", "original-pass-123")


def test_short_password_rejected(deps, client, fresh_state):
    _create_user(deps)
    token, email = _request_and_parse_link(client, fresh_state)
    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "short"},
    )
    assert r.status_code == 422
    assert _password_matches(deps, "user@example.com", "original-pass-123")


def test_overlong_password_rejected_cleanly(deps, client, fresh_state):
    """>72 bytes must return a clean 400, not a bcrypt-raised 500."""
    _create_user(deps)
    token, email = _request_and_parse_link(client, fresh_state)
    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "a" * 100},
    )
    assert r.status_code == 400
    assert _password_matches(deps, "user@example.com", "original-pass-123")


def test_multibyte_overlong_password_rejected_cleanly(deps, client, fresh_state):
    """40 emoji = 40 chars but 160 bytes — the guard counts bytes."""
    _create_user(deps)
    token, email = _request_and_parse_link(client, fresh_state)
    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "😀" * 40},
    )
    assert r.status_code == 400
    assert _password_matches(deps, "user@example.com", "original-pass-123")


def test_email_verification_token_cannot_reset_password(deps, client, fresh_state):
    """The 6-digit email-verification tokens live in the same table but
    a different identifier namespace — they must not redeem a reset."""
    _create_user(deps)
    s = deps["Session"]()
    svc = deps["make_auth_service"](s)
    six_digit = svc.create_verification_token("user@example.com")
    s.close()

    r = client.post(
        "/v1/auth/password/reset",
        json={
            "email": "user@example.com",
            "token": six_digit,
            "new_password": "brand-new-pass-456",
        },
    )
    assert r.status_code == 400
    assert _password_matches(deps, "user@example.com", "original-pass-123")


def test_reset_revokes_db_sessions(deps, client, fresh_state):
    models = deps["models"]
    user = _create_user(deps)

    s = deps["Session"]()
    svc = deps["make_auth_service"](s)
    svc.create_session(user.id)
    assert s.query(models.Session).filter_by(user_id=user.id).count() == 1
    s.close()

    token, email = _request_and_parse_link(client, fresh_state)
    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": token, "new_password": "brand-new-pass-456"},
    )
    assert r.status_code == 200

    s = deps["Session"]()
    assert s.query(models.Session).filter_by(user_id=user.id).count() == 0
    s.close()


def test_new_token_invalidates_previous(deps, client, fresh_state):
    _create_user(deps)
    old_token, email = _request_and_parse_link(client, fresh_state)
    new_token, _ = _request_and_parse_link(client, fresh_state)
    assert old_token != new_token

    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": old_token, "new_password": "brand-new-pass-456"},
    )
    assert r.status_code == 400
    r = client.post(
        "/v1/auth/password/reset",
        json={"email": email, "token": new_token, "new_password": "brand-new-pass-456"},
    )
    assert r.status_code == 200
