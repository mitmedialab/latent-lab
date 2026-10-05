"""``PATCH /system-settings`` is admin-only (ADR-056 Phase B).

The contract: a non-admin user (role='user') gets 403; an admin
user (role='admin') passes through to the handler.

We can't import main.py in this test (heavy deps), so we exercise
the contract against a minimal FastAPI app that wires
``require_admin`` to a stubbed user resolver. The production
route at app_server/main.py:4216 uses the same dependency factory;
any drift between the two would show up as a behavior difference
the parity test in test_mcp_url_parity.py (route-level) and the
direct import here (dep-level) both can't miss.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def app():
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.auth", types.ModuleType("shared.auth"))

    spec = importlib.util.spec_from_file_location(
        "shared.auth.roles",
        os.path.join(REPO_ROOT, "shared", "auth", "roles.py"),
    )
    roles = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.roles"] = roles
    spec.loader.exec_module(roles)

    from fastapi import FastAPI, Depends

    app = FastAPI()
    state = {"current_user": None}

    def _current_user():
        return state["current_user"]

    @app.patch("/system-settings")
    def patch_system_settings(
        admin = Depends(roles.require_admin(_current_user)),
    ):
        return {"status": "ok", "admin_email": admin.email}

    app.state.test_state = state
    return app


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient
    return TestClient(app)


class _FakeUser:
    def __init__(self, email: str, role: str):
        self.email = email
        self.role = role


def test_user_role_blocked_403(app, client):
    app.state.test_state["current_user"] = _FakeUser("user@example.com", "user")
    r = client.patch("/system-settings", json={})
    assert r.status_code == 403
    assert "admin" in r.json()["detail"].lower()


def test_admin_role_passes(app, client):
    app.state.test_state["current_user"] = _FakeUser("user@example.com", "admin")
    r = client.patch("/system-settings", json={})
    assert r.status_code == 200, r.text
    assert r.json()["admin_email"] == "user@example.com"


def test_legacy_user_missing_role_blocked(app, client):
    """A user object without a role attribute (e.g. legacy serialization)
    must default to non-admin — never silently grant elevated access."""
    class _Legacy:
        email = "leg@x.com"
    app.state.test_state["current_user"] = _Legacy()
    r = client.patch("/system-settings", json={})
    assert r.status_code == 403
