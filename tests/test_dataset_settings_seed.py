"""Upload-time dataset.settings seed (ADR-056 Phase B.3).

Phase A added the per-call ``request.settings`` overlay. Phase B
adds the user-tier merge underneath. The combined behaviour lives
in ``shared.ai_client.settings.build_dataset_settings_seed``:

  result = {**user.settings (filtered), **request.settings}

The processor's snapshot loop (dataset_processor.py:346-352) then
fills any keys neither layer set from ``system_settings``, giving
the final precedence:

  request > user > system > env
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
def settings_mod():
    sys.modules.pop("shared.ai_client.settings", None)
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.seed")
    sys.modules["shared.utils.logging"] = log_stub

    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))
    schema_spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    schema_mod = importlib.util.module_from_spec(schema_spec)
    sys.modules["shared.ai_client.settings_schema"] = schema_mod
    schema_spec.loader.exec_module(schema_mod)

    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings"] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeUser:
    def __init__(self, settings):
        self.settings = settings


def test_seed_with_only_user_settings(settings_mod):
    user = _FakeUser({"chat_model": "gpt-4o-mini", "include_images": False})
    seed = settings_mod.build_dataset_settings_seed(user, None)
    assert seed == {"chat_model": "gpt-4o-mini", "include_images": False}


def test_seed_with_only_request_overrides(settings_mod):
    user = _FakeUser({})
    seed = settings_mod.build_dataset_settings_seed(
        user, {"clustering_method": "hdbscan"}
    )
    assert seed == {"clustering_method": "hdbscan"}


def test_seed_request_wins_over_user(settings_mod):
    """The fundamental precedence rule for upload-time: request > user."""
    user = _FakeUser({"chat_model": "user-default", "topic_mode": "bottom_up"})
    seed = settings_mod.build_dataset_settings_seed(
        user, {"chat_model": "request-override"}
    )
    assert seed["chat_model"] == "request-override"  # request wins
    assert seed["topic_mode"] == "bottom_up"          # user falls through


def test_seed_no_user_no_request_returns_none(settings_mod):
    """Empty merge → None so the processor's snapshot loop populates
    from system, preserving pre-Phase-B behaviour for users who
    haven't configured anything."""
    user = _FakeUser({})
    assert settings_mod.build_dataset_settings_seed(user, None) is None
    assert settings_mod.build_dataset_settings_seed(user, {}) is None


def test_seed_drops_global_only_keys_from_user_tier(settings_mod):
    """Defense in depth: even if a malformed user.settings row contains
    a deploy-config key, the seed must not propagate it."""
    user = _FakeUser({
        "OCR_PARSING": True,              # global-only — must be dropped
        "AUTH_SECRET": "leak",            # global-only
        "chat_model": "gpt-4o-mini",      # legit
    })
    seed = settings_mod.build_dataset_settings_seed(user, None)
    assert seed == {"chat_model": "gpt-4o-mini"}


def test_seed_request_can_include_secret(settings_mod):
    """API keys are per-user/per-call data, not global-only.
    They should pass through to the seed."""
    user = _FakeUser({})
    seed = settings_mod.build_dataset_settings_seed(
        user, {"openai_api_key": "sk-test-12345"}
    )
    assert seed == {"openai_api_key": "sk-test-12345"}


def test_seed_handles_none_user(settings_mod):
    """Anonymous user (shouldn't happen on upload, but defensive):
    return only the request tier, no crash."""
    seed = settings_mod.build_dataset_settings_seed(
        None, {"chat_model": "x"}
    )
    assert seed == {"chat_model": "x"}


def test_seed_handles_legacy_none_settings(settings_mod):
    """Pre-migration / legacy row where user.settings is None:
    treat as empty, don't crash."""
    user = _FakeUser(None)
    seed = settings_mod.build_dataset_settings_seed(
        user, {"chat_model": "x"}
    )
    assert seed == {"chat_model": "x"}
