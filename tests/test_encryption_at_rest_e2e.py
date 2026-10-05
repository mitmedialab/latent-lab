"""ADR-057 D.2 + D.3 end-to-end: encrypt on write, decrypt on read.

Each tier (user, tenant, system) round-trips a secret through its
PATCH handler / resolver pair and asserts:

  * The value stored in the underlying object (simulating the DB
    column) is the ``enc::``-prefixed ciphertext, not the plaintext.
  * Reads via the resolver helpers return plaintext (consumers see
    real keys, not blobs).
  * Legacy plaintext rows still decrypt as passthrough.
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
def env(monkeypatch):
    """Load crypto + schema + settings modules with a real Fernet
    key configured so encrypt/decrypt actually round-trip."""
    pytest.importorskip("cryptography")
    pytest.importorskip("pydantic")

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.enc")
    sys.modules["shared.utils.logging"] = log_stub

    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))
    sys.modules.setdefault("shared.auth", types.ModuleType("shared.auth"))

    # Schema
    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings_schema",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
    )
    schema = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings_schema"] = schema
    spec.loader.exec_module(schema)

    # Crypto (real key)
    from cryptography.fernet import Fernet
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", Fernet.generate_key().decode("ascii"))
    sys.modules.pop("shared.auth.crypto", None)
    spec = importlib.util.spec_from_file_location(
        "shared.auth.crypto",
        os.path.join(REPO_ROOT, "shared", "auth", "crypto.py"),
    )
    crypto = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.crypto"] = crypto
    spec.loader.exec_module(crypto)
    crypto._reset_for_tests()

    # Settings resolver
    sys.modules.pop("shared.ai_client.settings", None)
    spec = importlib.util.spec_from_file_location(
        "shared.ai_client.settings",
        os.path.join(REPO_ROOT, "shared", "ai_client", "settings.py"),
    )
    settings = importlib.util.module_from_spec(spec)
    sys.modules["shared.ai_client.settings"] = settings
    spec.loader.exec_module(settings)

    return {"crypto": crypto, "settings": settings, "schema": schema}


class _FakeUser:
    def __init__(self, settings, tenant=None):
        self.settings = settings
        self.tenant_id = 1 if tenant is not None else None
        self.tenant = tenant
        self.id = 7


class _FakeTenant:
    def __init__(self, settings):
        self.default_user_settings = settings


# ---------------------------------------------------------------------------
# user-tier round-trip
# ---------------------------------------------------------------------------


def test_user_settings_stored_encrypted_returned_plaintext(env):
    """Simulates the PATCH handler: caller writes plaintext, we
    encrypt before storing; subsequent reads via the resolver
    return plaintext."""
    crypto = env["crypto"]
    settings = env["settings"]

    plain = {"openai_api_key": "sk-secret-1234", "chat_model": "gpt-4o-mini"}
    stored = crypto.encrypt_secret_fields(plain)

    # Storage shape: secrets are ciphertext, non-secrets are not.
    assert stored["openai_api_key"].startswith("enc::")
    assert stored["chat_model"] == "gpt-4o-mini"

    # Resolver reads via get_user_settings (which decrypts).
    user = _FakeUser(settings=stored)
    settings.invalidate_user_settings(user.id)
    out = settings.get_user_settings(user)
    assert out["openai_api_key"] == "sk-secret-1234"
    assert out["chat_model"] == "gpt-4o-mini"


def test_legacy_plaintext_user_settings_still_readable(env):
    """Rows that pre-date the encryption migration must still surface
    plaintext via the resolver — the `enc::` envelope check makes
    decrypt a passthrough on unprefixed values."""
    settings = env["settings"]

    user = _FakeUser(settings={"openai_api_key": "sk-legacy-plain"})
    settings.invalidate_user_settings(user.id)
    out = settings.get_user_settings(user)
    assert out["openai_api_key"] == "sk-legacy-plain"


# ---------------------------------------------------------------------------
# tenant-tier round-trip
# ---------------------------------------------------------------------------


def test_tenant_default_settings_stored_encrypted(env):
    crypto = env["crypto"]
    settings = env["settings"]

    plain = {"openai_api_key": "sk-tenant-ABCD", "chat_model": "gpt-4o"}
    stored = crypto.encrypt_secret_fields(plain)

    t = _FakeTenant(stored)
    u = _FakeUser(settings={}, tenant=t)

    out = settings.get_tenant_settings(u)
    assert out["openai_api_key"] == "sk-tenant-ABCD"
    assert out["chat_model"] == "gpt-4o"


# ---------------------------------------------------------------------------
# effective resolver returns plaintext across tiers
# ---------------------------------------------------------------------------


def test_effective_returns_plaintext_from_all_tiers(env, monkeypatch):
    crypto = env["crypto"]
    settings = env["settings"]

    # System tier: simulate the cache holding decrypted plaintext
    # (matches the production get_system_settings code path).
    monkeypatch.setattr(
        settings, "get_pipeline_settings",
        lambda: {"openai_api_key": "sk-sys-9999", "embedding_model": "ada-002"},
    )

    # Tenant tier stored encrypted.
    tenant_stored = crypto.encrypt_secret_fields({"openai_api_key": "sk-tenant-7777"})
    t = _FakeTenant(tenant_stored)

    # User tier stored encrypted.
    user_stored = crypto.encrypt_secret_fields({"openai_api_key": "sk-user-5555"})
    u = _FakeUser(settings=user_stored, tenant=t)
    settings.invalidate_user_settings(u.id)

    effective = settings.get_effective_settings_for_upload(u)
    # user wins; value is plaintext.
    assert effective["openai_api_key"] == "sk-user-5555"
    # tenant didn't override embedding_model, system fills it.
    assert effective["embedding_model"] == "ada-002"


def test_build_dataset_settings_seed_with_encrypted_tiers(env):
    """The seed builds from tenant + user + request — all should be
    plaintext at the boundary so the processor consumes real keys.
    """
    crypto = env["crypto"]
    settings = env["settings"]

    tenant_stored = crypto.encrypt_secret_fields({"openai_api_key": "sk-t"})
    user_stored = crypto.encrypt_secret_fields({"chat_model": "user-pick"})
    t = _FakeTenant(tenant_stored)
    u = _FakeUser(settings=user_stored, tenant=t)
    settings.invalidate_user_settings(u.id)

    # Manually replicate the upload handler's flow: decrypt user
    # before merge, then build seed.
    decrypted_user = crypto.decrypt_secret_fields(user_stored)
    u.settings = decrypted_user

    seed = settings.build_dataset_settings_seed(u, {"topic_mode": "top_down"})
    # tenant fills openai_api_key (plaintext via get_tenant_settings).
    assert seed["openai_api_key"] == "sk-t"
    assert seed["chat_model"] == "user-pick"
    assert seed["topic_mode"] == "top_down"


# ---------------------------------------------------------------------------
# hmac round-trip
# ---------------------------------------------------------------------------


def test_hmac_secret_round_trip(env):
    """tenants.hmac_secret is encrypted on write, decrypted before
    HMAC comparison. This pins the round-trip for a 64-char hex
    secret like manage_tenants.py generates."""
    import secrets as _secrets

    crypto = env["crypto"]
    plaintext = _secrets.token_hex(32)   # 64-char hex
    stored = crypto.encrypt(plaintext)
    assert stored.startswith("enc::")
    assert len(stored) > 128             # the migration-widen reason
    assert crypto.decrypt(stored) == plaintext
