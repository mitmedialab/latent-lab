"""Tenant tier in the upload-time settings chain (ADR-056 Phase C).

Pins the precedence rule introduced by Phase C: tenant defaults
sit between user and system in the upload-time chain.

    request > user > tenant > system > env

  * User settings beat tenant settings (user always wins).
  * Tenant settings beat system settings (tenant fills gaps the
    user hasn't personally set).
  * Tenant settings do NOT influence query-time resolution.
  * Self-served users (tenant_id IS NULL) skip the tier entirely.
  * GLOBAL_ONLY_KEYS in the tenant template are dropped defensively.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def settings_mod():
    sys.modules.pop("shared.ai_client.settings", None)
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.tenant")
    sys.modules["shared.utils.logging"] = log_stub

    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))
    schema_spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    schema = importlib.util.module_from_spec(schema_spec)
    sys.modules["shared.ai_client.settings_schema"] = schema
    schema_spec.loader.exec_module(schema)

    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings"] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeTenant:
    def __init__(self, settings: dict):
        self.default_user_settings = settings


class _FakeUser:
    def __init__(self, settings: dict, tenant=None):
        self.settings = settings
        self.tenant_id = 1 if tenant is not None else None
        self.tenant = tenant
        self.id = 42


# ---------------------------------------------------------------------------
# get_tenant_settings
# ---------------------------------------------------------------------------


def test_self_served_user_returns_empty(settings_mod):
    """tenant_id IS NULL → no tenant tier consulted."""
    u = _FakeUser(settings={"chat_model": "x"}, tenant=None)
    assert settings_mod.get_tenant_settings(u) == {}


def test_tenant_user_returns_template(settings_mod):
    t = _FakeTenant({"chat_model": "tenant-default", "topic_mode": "top_down"})
    u = _FakeUser(settings={}, tenant=t)
    assert settings_mod.get_tenant_settings(u) == {
        "chat_model": "tenant-default",
        "topic_mode": "top_down",
    }


def test_none_user_returns_empty(settings_mod):
    """Defensive: anonymous resolution must not crash on the tenant tier."""
    assert settings_mod.get_tenant_settings(None) == {}


# ---------------------------------------------------------------------------
# Precedence: user > tenant > system
# ---------------------------------------------------------------------------


def test_user_wins_over_tenant(settings_mod, monkeypatch):
    monkeypatch.setattr(settings_mod, "get_pipeline_settings", lambda: {})

    t = _FakeTenant({"chat_model": "tenant-model"})
    u = _FakeUser(settings={"chat_model": "user-model"}, tenant=t)
    settings_mod.invalidate_user_settings(u.id)

    effective = settings_mod.get_effective_settings_for_upload(u)
    assert effective["chat_model"] == "user-model"


def test_tenant_wins_over_system(settings_mod, monkeypatch):
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"chat_model": "sys-model"},
    )
    t = _FakeTenant({"chat_model": "tenant-model"})
    u = _FakeUser(settings={}, tenant=t)
    settings_mod.invalidate_user_settings(u.id)

    effective = settings_mod.get_effective_settings_for_upload(u)
    assert effective["chat_model"] == "tenant-model"


def test_full_chain_user_tenant_system(settings_mod, monkeypatch):
    """All three tiers contribute. User wins where they set a value;
    tenant fills the next slot; system fills the rest."""
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {
            "chat_model": "sys",
            "embedding_model": "sys-embed",
            "include_images": True,
        },
    )
    t = _FakeTenant({
        "chat_model": "tenant",
        "embedding_model": "tenant-embed",
    })
    u = _FakeUser(settings={"chat_model": "user"}, tenant=t)
    settings_mod.invalidate_user_settings(u.id)

    effective = settings_mod.get_effective_settings_for_upload(u)
    assert effective["chat_model"] == "user"            # user wins
    assert effective["embedding_model"] == "tenant-embed"  # tenant beats sys
    assert effective["include_images"] is True             # falls through to sys


# ---------------------------------------------------------------------------
# Tenant tier ignored at query-time
# ---------------------------------------------------------------------------


def test_query_time_ignores_tenant(settings_mod, monkeypatch):
    """Per ADR-056 §"Query-time resolution": qa-search and friends
    use only the system tier, never tenant or user."""
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"chat_model": "sys-only"},
    )
    # Even if we have a tenant configured, query-time helper takes no
    # user arg — it can't see the tenant tier.
    assert settings_mod.get_query_time_settings()["chat_model"] == "sys-only"


# ---------------------------------------------------------------------------
# GLOBAL_ONLY_KEYS defense in tenant tier
# ---------------------------------------------------------------------------


def test_global_only_keys_in_tenant_template_are_dropped(settings_mod, monkeypatch):
    """Even if a tenant template somehow contained a deploy-config
    key, the resolver must drop it. Defense in depth — PATCH
    /tenants/{slug}/settings rejects them at the API boundary, but
    a malformed legacy row shouldn't leak deploy-config."""
    monkeypatch.setattr(
        settings_mod, "get_pipeline_settings",
        lambda: {"OCR_PARSING": True, "chat_model": "sys"},
    )
    t = _FakeTenant({"OCR_PARSING": False, "chat_model": "tenant"})
    u = _FakeUser(settings={}, tenant=t)
    settings_mod.invalidate_user_settings(u.id)

    effective = settings_mod.get_effective_settings_for_upload(u)
    assert effective["OCR_PARSING"] is True       # tenant attempt filtered
    assert effective["chat_model"] == "tenant"    # legit tenant override


# ---------------------------------------------------------------------------
# build_dataset_settings_seed includes tenant
# ---------------------------------------------------------------------------


def test_seed_includes_tenant_below_user(settings_mod):
    """The upload-time seed merges tenant + user + request (system
    fills the rest in the processor). Precedence inside the seed:
    request > user > tenant."""
    t = _FakeTenant({
        "chat_model": "tenant",
        "embedding_model": "tenant-embed",
    })
    u = _FakeUser(settings={"chat_model": "user"}, tenant=t)
    seed = settings_mod.build_dataset_settings_seed(u, {"topic_mode": "top_down"})
    assert seed["chat_model"] == "user"          # user wins
    assert seed["embedding_model"] == "tenant-embed"  # tenant fills
    assert seed["topic_mode"] == "top_down"      # request adds


def test_seed_request_wins_over_tenant_and_user(settings_mod):
    t = _FakeTenant({"chat_model": "tenant"})
    u = _FakeUser(settings={"chat_model": "user"}, tenant=t)
    seed = settings_mod.build_dataset_settings_seed(u, {"chat_model": "request"})
    assert seed["chat_model"] == "request"
