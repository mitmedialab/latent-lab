"""Effective-settings resolver (ADR-056 Phase B).

Pins the precedence chain at the resolver layer:

  env defaults → system_settings → user.settings   (upload-time)
  env defaults → system_settings                   (query-time)

Plus:
  - GLOBAL_ONLY_KEYS dropped from the user tier (defensive)
  - User-cache invalidation works
  - Multiple users see different effective configs (isolation)
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import time
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def settings_mod(monkeypatch):
    """Load ``shared.ai_client.settings`` without dragging in the full
    AI provider import graph (which expects a DB at module import).
    We stub ``shared.utils.logging`` + ``shared.database`` so the
    module's imports resolve."""
    sys.modules.pop("shared.ai_client.settings", None)

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.settings")
    sys.modules["shared.utils.logging"] = log_stub

    # Pre-load the schema (sibling module the resolver imports).
    schema_spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    schema_mod = importlib.util.module_from_spec(schema_spec)
    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))
    sys.modules["shared.ai_client.settings_schema"] = schema_mod
    schema_spec.loader.exec_module(schema_mod)

    # The settings module relies on ..database for the SystemSettings
    # query; in this test we stub get_system_settings via monkeypatch
    # so we never reach that import path.
    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings"] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeUser:
    def __init__(self, id: int, settings: dict):
        self.id = id
        self.settings = settings


# ---------------------------------------------------------------------------
# Precedence chain
# ---------------------------------------------------------------------------


def test_user_settings_win_over_system(settings_mod, monkeypatch):
    """The fundamental ADR-056 contract: at upload-time, user > system."""
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"chat_model": "gpt-4o", "embedding_model": "ada-002"},
    )
    user = _FakeUser(id=1, settings={"chat_model": "gpt-4o-mini"})
    settings_mod.invalidate_user_settings(1)

    effective = settings_mod.get_effective_settings_for_upload(user)
    assert effective["chat_model"] == "gpt-4o-mini"     # user wins
    assert effective["embedding_model"] == "ada-002"    # falls through


def test_system_provides_keys_user_doesnt_set(settings_mod, monkeypatch):
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"chat_model": "sys-model", "include_images": True},
    )
    user = _FakeUser(id=2, settings={})
    settings_mod.invalidate_user_settings(2)

    effective = settings_mod.get_effective_settings_for_upload(user)
    assert effective["chat_model"] == "sys-model"
    assert effective["include_images"] is True


def test_query_time_ignores_user_settings(settings_mod, monkeypatch):
    """Query-time tier is admin-only by design. Even if a user has set
    chat_model, qa-search and friends use the system tier."""
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"chat_model": "admin-policy-model"},
    )
    # No user is even passed to get_query_time_settings.
    out = settings_mod.get_query_time_settings()
    assert out["chat_model"] == "admin-policy-model"


# ---------------------------------------------------------------------------
# Global-only key defense
# ---------------------------------------------------------------------------


def test_global_only_keys_in_user_tier_are_dropped(settings_mod, monkeypatch):
    """If a malformed user.settings row somehow contained a deploy-
    config key, the resolver must drop it. The schema enforces this
    at the API boundary (PATCH /v1/auth/me/settings rejects unknown
    keys), but defense in depth — the resolver also filters."""
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"OCR_PARSING": True, "chat_model": "sys"},
    )
    user = _FakeUser(id=3, settings={
        "OCR_PARSING": False,        # attempted override of a global key
        "chat_model": "user-model",  # legit per-user override
    })
    settings_mod.invalidate_user_settings(3)

    effective = settings_mod.get_effective_settings_for_upload(user)
    # System's OCR_PARSING value wins because the user tier was filtered.
    assert effective["OCR_PARSING"] is True
    # But the legitimate user override is preserved.
    assert effective["chat_model"] == "user-model"


# ---------------------------------------------------------------------------
# Cache + isolation
# ---------------------------------------------------------------------------


def test_user_cache_invalidation(settings_mod, monkeypatch):
    """Invalidating the cache forces a fresh read on the next call."""
    monkeypatch.setattr(settings_mod, "get_pipeline_settings", lambda: {})

    user = _FakeUser(id=100, settings={"chat_model": "v1"})
    settings_mod.invalidate_user_settings(100)
    assert settings_mod.get_user_settings(user)["chat_model"] == "v1"

    # Mutate the user row out-of-band.
    user.settings = {"chat_model": "v2"}
    # Stale cache returns v1.
    assert settings_mod.get_user_settings(user)["chat_model"] == "v1"

    # Invalidate → next call reads the new value.
    settings_mod.invalidate_user_settings(100)
    assert settings_mod.get_user_settings(user)["chat_model"] == "v2"


def test_users_are_isolated(settings_mod, monkeypatch):
    """User A's settings must not bleed into User B's resolution."""
    monkeypatch.setattr(settings_mod, "get_pipeline_settings", lambda: {})

    user_a = _FakeUser(id=201, settings={"chat_model": "a-model"})
    user_b = _FakeUser(id=202, settings={"chat_model": "b-model"})
    settings_mod.invalidate_user_settings(201)
    settings_mod.invalidate_user_settings(202)

    a_eff = settings_mod.get_effective_settings_for_upload(user_a)
    b_eff = settings_mod.get_effective_settings_for_upload(user_b)
    assert a_eff["chat_model"] == "a-model"
    assert b_eff["chat_model"] == "b-model"


def test_anonymous_user_returns_system_only(settings_mod, monkeypatch):
    """``user=None`` should resolve to system-only (no crash, no leak)."""
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"chat_model": "sys"},
    )
    effective = settings_mod.get_effective_settings_for_upload(None)
    assert effective == {"chat_model": "sys"}


def test_get_user_settings_returns_empty_dict_for_legacy_row(settings_mod, monkeypatch):
    """If somehow a user row has settings=None (pre-migration edge
    case), the helper must return {} not crash."""
    monkeypatch.setattr(settings_mod, "get_pipeline_settings", lambda: {})

    class _LegacyUser:
        id = 999
        settings = None
    settings_mod.invalidate_user_settings(999)
    out = settings_mod.get_user_settings(_LegacyUser())
    assert out == {}


def test_get_user_settings_returns_defensive_copy(settings_mod, monkeypatch):
    """Callers must be able to mutate the returned dict without
    affecting the cache."""
    monkeypatch.setattr(settings_mod, "get_pipeline_settings", lambda: {})

    user = _FakeUser(id=42, settings={"chat_model": "original"})
    settings_mod.invalidate_user_settings(42)

    out = settings_mod.get_user_settings(user)
    out["chat_model"] = "mutated"

    # Re-read — should still be "original".
    fresh = settings_mod.get_user_settings(user)
    assert fresh["chat_model"] == "original"
