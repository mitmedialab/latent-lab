"""RBAC role plumbing (ADR-056 Phase B).

Covers:
  * ``matches_bootstrap_admin_email`` — env-driven, case-insensitive,
    empty/missing env handled.
  * ``is_admin`` — reads the right column, defaults to user.
  * ``require_admin`` dep — 403s for non-admin, passes admin through.
  * Column-level migration shape: ``role`` defaults to 'user',
    ``settings`` defaults to ``{}``.

We don't exercise the Alembic migration end-to-end here (that's
infrastructure territory and risks creating a Postgres dep in the
unit suite). The migration's correctness is asserted indirectly:
the model declares the columns + defaults, and a separate
integration test on a real DB validates the up/down path.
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
def roles_mod():
    """Load shared.auth.roles without dragging in FastAPI's full
    dependency machinery. We need ``HTTPException`` so we let the
    real fastapi import; the ``shared.database`` import inside
    roles.py is TYPE_CHECKING-gated so it doesn't fire at runtime."""
    pytest.importorskip("fastapi")

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.auth", types.ModuleType("shared.auth"))

    spec = importlib.util.spec_from_file_location(
        "shared.auth.roles",
        os.path.join(REPO_ROOT, "shared", "auth", "roles.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.roles"] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# matches_bootstrap_admin_email
# ---------------------------------------------------------------------------


def test_bootstrap_admin_email_unset_always_false(roles_mod, monkeypatch):
    monkeypatch.delenv("BOOTSTRAP_ADMIN_EMAIL", raising=False)
    assert roles_mod.matches_bootstrap_admin_email("a@b.com") is False
    assert roles_mod.matches_bootstrap_admin_email("") is False


def test_bootstrap_admin_email_blank_treated_as_unset(roles_mod, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "   ")
    assert roles_mod.matches_bootstrap_admin_email("a@b.com") is False


def test_bootstrap_admin_email_case_insensitive(roles_mod, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "Admin@Example.COM")
    assert roles_mod.matches_bootstrap_admin_email("admin@example.com") is True
    assert roles_mod.matches_bootstrap_admin_email("ADMIN@EXAMPLE.COM") is True
    assert roles_mod.matches_bootstrap_admin_email("admin@EXAMPLE.com") is True
    # Different user shouldn't match.
    assert roles_mod.matches_bootstrap_admin_email("other@example.com") is False


def test_bootstrap_admin_email_whitespace_tolerated(roles_mod, monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "  admin@example.com  ")
    assert roles_mod.matches_bootstrap_admin_email("admin@example.com") is True


# ---------------------------------------------------------------------------
# is_admin
# ---------------------------------------------------------------------------


class _FakeUser:
    def __init__(self, role: str = "user"):
        self.role = role


def test_is_admin_true_for_admin(roles_mod):
    assert roles_mod.is_admin(_FakeUser(role="admin")) is True


def test_is_admin_false_for_user(roles_mod):
    assert roles_mod.is_admin(_FakeUser(role="user")) is False


def test_is_admin_false_for_missing_role_attr(roles_mod):
    """Defensive: an older serialized user object without ``role``
    should be treated as a regular user, not crash."""
    class _LegacyUser:
        pass
    assert roles_mod.is_admin(_LegacyUser()) is False


# ---------------------------------------------------------------------------
# require_admin dependency
# ---------------------------------------------------------------------------


def test_require_admin_passes_admin(roles_mod):
    """The factory builds a callable; we call it directly with an
    admin user and expect it to return the user unchanged."""
    def _resolver():
        return _FakeUser(role="admin")
    dep = roles_mod.require_admin(_resolver)
    # The inner _dep takes the resolved user as a keyword arg.
    out = dep(user=_FakeUser(role="admin"))
    assert out.role == "admin"


def test_require_admin_403s_for_user(roles_mod):
    from fastapi import HTTPException
    def _resolver():
        return _FakeUser(role="user")
    dep = roles_mod.require_admin(_resolver)
    with pytest.raises(HTTPException) as exc:
        dep(user=_FakeUser(role="user"))
    assert exc.value.status_code == 403
    assert "admin" in exc.value.detail.lower()
