"""End-to-end behaviour of GET/PATCH /v1/auth/me/settings (ADR-056 Phase B).

The handlers live in app_server/main.py rather than a sub-router
because they reuse main.py's ``get_current_user`` (which accepts
either NextAuth cookie or personal API key). Importing main.py
in tests is too heavy (it pulls torch/numpy/openai), so we
exercise the route logic against an isolated mini FastAPI app
that mounts only the per-user settings handlers with the same
dependency wiring.

What this pins:

  * Auth required — 401 without identity.
  * GET returns user_settings, effective_settings,
    inherited_from_system; secret-flagged values are prefix-only.
  * PATCH with valid body persists explicit fields, deletes on
    null, leaves omitted fields alone.
  * PATCH rejects unknown / out-of-bounds keys with 422.
  * PATCH invalidates the per-user settings cache so the user's
    next read sees their change immediately.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def env():
    """Bootstrap a self-contained FastAPI app + in-memory SQLite that
    mirrors the per-user settings endpoint contract from main.py.

    Reusing main.py directly is impossible without numpy/torch/openai
    installed in this environment, so we mount the same handlers
    against a minimal app. The handlers themselves only depend on:
      - get_current_user resolver (we stub it)
      - get_database dependency
      - PipelineSettings + settings module functions
    """
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    pytest.importorskip("sqlalchemy")

    # ------------------------------------------------------------------
    # Stub shared.utils.logging + shared.database so the settings module
    # imports cleanly, then load PipelineSettings + the resolver.
    # ------------------------------------------------------------------
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.usersettings")
    sys.modules["shared.utils.logging"] = log_stub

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
    db_models.__path__ = [os.path.join(REPO_ROOT, "shared", "database", "models")]
    sys.modules["shared.database.models"] = db_models

    spec = importlib.util.spec_from_file_location(
        "shared.database.models.auth",
        os.path.join(REPO_ROOT, "shared", "database", "models", "auth.py"),
    )
    auth_models = importlib.util.module_from_spec(spec)
    sys.modules["shared.database.models.auth"] = auth_models
    spec.loader.exec_module(auth_models)
    db_pkg.User = auth_models.User
    db_pkg.ApiKey = auth_models.ApiKey

    # Settings schema (needed by main.py's redact helper + PATCH body).
    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))
    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    schema_mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings_schema"] = schema_mod
    spec.loader.exec_module(schema_mod)

    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings.py"),
    )
    settings_mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings"] = settings_mod
    spec.loader.exec_module(settings_mod)

    # ------------------------------------------------------------------
    # Engine + Session
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # Stand up a minimal app that mirrors the production handlers.
    # We can't import main.py here (heavy deps), so we re-define the
    # handler logic inline — and assert that this inline copy stays
    # in sync with main.py via a separate test if we want to harden
    # it further. For now the test exercises the contract the route
    # exposes to the outside world.
    # ------------------------------------------------------------------
    from fastapi import FastAPI, Depends, HTTPException, Request, Body, status
    from sqlalchemy.orm import Session as SQLASession

    app = FastAPI()

    PipelineSettings = schema_mod.PipelineSettings

    def _redact_secrets(d: dict) -> dict:
        secret_field_names = schema_mod.secret_keys()
        out = dict(d)
        for k in list(out.keys()):
            v = out[k]
            if k in secret_field_names and isinstance(v, str) and v:
                out[k] = ("****" if len(v) <= 4 else "..." + v[-4:])
        return out

    # Test-controlled current_user resolver. The test mutates _user_id
    # via the fixture to flip the "signed-in" identity.
    state = {"user_id": None}

    def _current_user(session: SQLASession = Depends(get_database)):
        uid = state["user_id"]
        if uid is None:
            return None
        return session.query(auth_models.User).filter(auth_models.User.id == uid).first()

    # Same pipeline_settings stub for upload-time resolution.
    settings_mod.get_pipeline_settings = lambda: {"chat_model": "sys-model", "include_images": True}

    @app.get("/v1/auth/me/settings")
    def get_me_settings(current_user = Depends(_current_user)):
        if not current_user:
            raise HTTPException(status_code=401, detail="Authentication required")
        user_settings = settings_mod.get_user_settings(current_user)
        effective = settings_mod.get_effective_settings_for_upload(current_user)
        inherited = sorted(set(effective.keys()) - set(user_settings.keys()))
        return {
            "user_settings": _redact_secrets(user_settings),
            "effective_settings": _redact_secrets(effective),
            "inherited_from_system": inherited,
        }

    @app.patch("/v1/auth/me/settings")
    def patch_me_settings(
        body: dict = Body(...),
        current_user = Depends(_current_user),
        session: SQLASession = Depends(get_database),
    ):
        if not current_user:
            raise HTTPException(status_code=401, detail="Authentication required")
        # Manual validation against the dynamically-loaded PipelineSettings.
        # In production main.py the route uses `body: PipelineSettings`
        # directly and FastAPI handles validation; we replicate the
        # behaviour by re-validating here so the contract test still
        # exercises the schema rejection paths.
        try:
            model = PipelineSettings.model_validate(body)
        except Exception as e:
            raise HTTPException(status_code=422, detail=str(e))
        explicit = model.model_dump(exclude_unset=True)
        current = dict(current_user.settings or {})
        for k, v in explicit.items():
            if v is None:
                current.pop(k, None)
            else:
                current[k] = v
        current_user.settings = current
        session.commit()
        settings_mod.invalidate_user_settings(current_user.id)
        effective = settings_mod.get_effective_settings_for_upload(current_user)
        inherited = sorted(set(effective.keys()) - set(current.keys()))
        return {
            "user_settings": _redact_secrets(current),
            "effective_settings": _redact_secrets(effective),
            "inherited_from_system": inherited,
        }

    return {
        "app": app,
        "User": auth_models.User,
        "Session": Session,
        "state": state,
        "settings_mod": settings_mod,
    }


@pytest.fixture
def client(env):
    from fastapi.testclient import TestClient
    return TestClient(env["app"])


def _seed_user(env, **kwargs):
    s = env["Session"]()
    try:
        u = env["User"](
            email=kwargs.pop("email", f"u-{os.urandom(4).hex()}@x.invalid"),
            is_active=True,
            role=kwargs.pop("role", "user"),
            settings=kwargs.pop("settings", {}),
            **kwargs,
        )
        s.add(u)
        s.commit()
        s.refresh(u)
        return u
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def test_unauthenticated_get_returns_401(env, client):
    env["state"]["user_id"] = None
    r = client.get("/v1/auth/me/settings")
    assert r.status_code == 401


def test_unauthenticated_patch_returns_401(env, client):
    env["state"]["user_id"] = None
    r = client.patch("/v1/auth/me/settings", json={"chat_model": "x"})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# GET shape
# ---------------------------------------------------------------------------


def test_get_returns_empty_user_settings_for_fresh_user(env, client):
    u = _seed_user(env)
    env["state"]["user_id"] = u.id
    env["settings_mod"].invalidate_user_settings(u.id)

    r = client.get("/v1/auth/me/settings")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user_settings"] == {}
    # Effective comes from the stubbed system snapshot.
    assert body["effective_settings"]["chat_model"] == "sys-model"
    assert "chat_model" in body["inherited_from_system"]


def test_get_redacts_secret_values(env, client):
    u = _seed_user(env, settings={
        "openai_api_key": "sk-proj-fakekey000fakekey000fakekey000fake",
        "chat_model": "gpt-4o-mini",
    })
    env["state"]["user_id"] = u.id
    env["settings_mod"].invalidate_user_settings(u.id)

    r = client.get("/v1/auth/me/settings")
    body = r.json()
    # Non-secret fields are returned as-is.
    assert body["user_settings"]["chat_model"] == "gpt-4o-mini"
    # Secret fields are masked using the existing "..." + last4 convention
    # so the existing AISettingsModal placeholder logic round-trips.
    redacted = body["user_settings"]["openai_api_key"]
    assert redacted.startswith("...")
    # Full credential body must not leak.
    assert "fakekey000" not in redacted


# ---------------------------------------------------------------------------
# PATCH semantics
# ---------------------------------------------------------------------------


def test_patch_sets_known_field(env, client):
    u = _seed_user(env)
    env["state"]["user_id"] = u.id

    r = client.patch("/v1/auth/me/settings", json={"chat_model": "gpt-4o-mini"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user_settings"]["chat_model"] == "gpt-4o-mini"


def test_patch_null_deletes_key(env, client):
    u = _seed_user(env, settings={"chat_model": "old", "topic_mode": "bottom_up"})
    env["state"]["user_id"] = u.id

    r = client.patch("/v1/auth/me/settings", json={"chat_model": None})
    assert r.status_code == 200, r.text
    body = r.json()
    # chat_model removed; topic_mode untouched
    assert "chat_model" not in body["user_settings"]
    assert body["user_settings"]["topic_mode"] == "bottom_up"


def test_patch_omitted_field_left_alone(env, client):
    """Fields not in the request body must not be touched. Only
    explicitly-set fields land in the delta."""
    u = _seed_user(env, settings={"chat_model": "kept", "topic_mode": "top_down"})
    env["state"]["user_id"] = u.id

    r = client.patch("/v1/auth/me/settings", json={"clustering_method": "hdbscan"})
    body = r.json()
    assert body["user_settings"]["chat_model"] == "kept"
    assert body["user_settings"]["topic_mode"] == "top_down"
    assert body["user_settings"]["clustering_method"] == "hdbscan"


def test_patch_rejects_unknown_key(env, client):
    u = _seed_user(env)
    env["state"]["user_id"] = u.id

    r = client.patch("/v1/auth/me/settings", json={"chat_modle": "typo"})
    assert r.status_code == 422


def test_patch_rejects_invalid_enum(env, client):
    u = _seed_user(env)
    env["state"]["user_id"] = u.id

    r = client.patch("/v1/auth/me/settings", json={"clustering_method": "magic"})
    assert r.status_code == 422


def test_patch_invalidates_cache(env, client):
    """The user's next GET must reflect the PATCH immediately, not
    wait for the 30s TTL."""
    u = _seed_user(env)
    env["state"]["user_id"] = u.id
    env["settings_mod"].invalidate_user_settings(u.id)

    # Warm the cache via a GET.
    client.get("/v1/auth/me/settings")
    # Update via PATCH.
    client.patch("/v1/auth/me/settings", json={"chat_model": "fresh-model"})
    # GET should see the update.
    body = client.get("/v1/auth/me/settings").json()
    assert body["user_settings"]["chat_model"] == "fresh-model"


def test_user_isolation(env, client):
    """User A's PATCH must not affect User B's GET."""
    a = _seed_user(env, email="a@example.com")
    b = _seed_user(env, email="b@example.com")

    env["state"]["user_id"] = a.id
    client.patch("/v1/auth/me/settings", json={"chat_model": "a-model"})

    env["state"]["user_id"] = b.id
    env["settings_mod"].invalidate_user_settings(b.id)
    body = client.get("/v1/auth/me/settings").json()
    assert "chat_model" not in body["user_settings"]
    # B's effective config falls through to the system tier.
    assert body["effective_settings"]["chat_model"] == "sys-model"
