"""Encryption-at-rest helper (ADR-057 D.1).

Pins:
  * round-trip encrypt → decrypt
  * passthrough of un-prefixed (legacy plaintext) values
  * is_encrypted markers
  * encrypt_secret_fields only touches secret-flagged keys
  * decrypt_secret_fields is the inverse + a no-op on plaintext
  * idempotent encrypt (re-encrypt of an encrypted token is a noop)
  * assert_key_configured boot check: dev tolerates, prod refuses

The helper supports lazy import: the env var is only consulted on
the first encrypt/decrypt call, not at module import time, so
tests that don't touch crypto can run without setting it.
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
def crypto(monkeypatch):
    """Load the helper module fresh per-test. Each test sets its
    own env var via monkeypatch *before* the first encrypt call so
    the lazy init picks up the right key."""
    pytest.importorskip("cryptography")

    # Stub shared.ai_client.settings_schema so encrypt_secret_fields
    # can resolve which keys are secret without importing the full
    # AI client tree.
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))
    schema_mod_path = os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py")
    if "shared.ai_client.settings_schema" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "shared.ai_client.settings_schema", schema_mod_path,
        )
        schema = importlib.util.module_from_spec(spec)
        sys.modules["shared.ai_client.settings_schema"] = schema
        spec.loader.exec_module(schema)

    sys.modules.pop("shared.auth.crypto", None)
    sys.modules.setdefault("shared.auth", types.ModuleType("shared.auth"))
    spec = importlib.util.spec_from_file_location(
        "shared.auth.crypto",
        os.path.join(REPO_ROOT, "shared", "auth", "crypto.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.crypto"] = mod
    spec.loader.exec_module(mod)
    mod._reset_for_tests()
    return mod


def _set_test_key(monkeypatch, mod):
    from cryptography.fernet import Fernet
    key = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", key)
    mod._reset_for_tests()
    return key


# ---------------------------------------------------------------------------
# encrypt / decrypt round-trip
# ---------------------------------------------------------------------------


def test_encrypt_decrypt_round_trip(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    token = crypto.encrypt("sk-test-1234567890")
    assert token.startswith("enc::")
    assert crypto.decrypt(token) == "sk-test-1234567890"


def test_encrypt_empty_string_passes_through(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    assert crypto.encrypt("") == ""


def test_encrypt_idempotent_on_already_encrypted(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    token = crypto.encrypt("a")
    assert crypto.encrypt(token) == token


def test_decrypt_passthrough_on_legacy_plaintext(crypto, monkeypatch):
    """The migration in D.4 will encrypt over time. Until then,
    reads against partially-encrypted rows must still surface the
    plaintext."""
    _set_test_key(monkeypatch, crypto)
    assert crypto.decrypt("sk-test-legacy-plaintext") == "sk-test-legacy-plaintext"


def test_decrypt_passes_none_and_empty(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    assert crypto.decrypt(None) is None
    assert crypto.decrypt("") == ""


def test_decrypt_bad_token_raises_non_leaking(crypto, monkeypatch):
    """Malformed envelope should fail loudly but the error message
    must not echo the ciphertext (which is sensitive)."""
    _set_test_key(monkeypatch, crypto)
    with pytest.raises(RuntimeError) as exc:
        crypto.decrypt("enc::not-a-real-fernet-token-anyway")
    assert "not-a-real-fernet-token-anyway" not in str(exc.value)


def test_is_encrypted_marker(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    assert crypto.is_encrypted("enc::abc") is True
    assert crypto.is_encrypted("sk-real-key") is False
    assert crypto.is_encrypted(None) is False
    assert crypto.is_encrypted("") is False


# ---------------------------------------------------------------------------
# encrypt_secret_fields / decrypt_secret_fields
# ---------------------------------------------------------------------------


def test_encrypt_secret_fields_only_touches_secret_keys(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    out = crypto.encrypt_secret_fields({
        "openai_api_key": "sk-secret-12345",
        "chat_model": "gpt-4o-mini",          # not secret
        "topic_mode": "top_down",              # not secret
    })
    assert out["openai_api_key"].startswith("enc::")
    assert out["chat_model"] == "gpt-4o-mini"   # untouched
    assert out["topic_mode"] == "top_down"


def test_encrypt_secret_fields_handles_empty_and_none(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    out = crypto.encrypt_secret_fields({
        "openai_api_key": "",            # empty → passthrough
        "anthropic_api_key": None,       # None → passthrough
        "chat_model": "x",
    })
    assert out["openai_api_key"] == ""
    assert out["anthropic_api_key"] is None
    assert out["chat_model"] == "x"


def test_decrypt_secret_fields_is_inverse(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    plain = {
        "openai_api_key": "sk-secret-12345",
        "anthropic_api_key": "sk-ant-67890",
        "chat_model": "gpt-4o-mini",
    }
    encrypted = crypto.encrypt_secret_fields(plain)
    assert encrypted["openai_api_key"].startswith("enc::")
    decrypted = crypto.decrypt_secret_fields(encrypted)
    assert decrypted == plain


def test_decrypt_secret_fields_noop_on_plaintext_dict(crypto, monkeypatch):
    """Pre-migration legacy dict with plaintext secrets must
    round-trip unchanged through decrypt_secret_fields."""
    _set_test_key(monkeypatch, crypto)
    plain = {
        "openai_api_key": "sk-legacy-plain",
        "chat_model": "x",
    }
    assert crypto.decrypt_secret_fields(plain) == plain


def test_non_dict_input_passes_through(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    assert crypto.encrypt_secret_fields(None) is None
    assert crypto.decrypt_secret_fields(None) is None
    assert crypto.encrypt_secret_fields("not-a-dict") == "not-a-dict"


# ---------------------------------------------------------------------------
# Key rotation: MultiFernet decrypts with older key
# ---------------------------------------------------------------------------


def test_multi_fernet_decrypts_with_old_key(crypto, monkeypatch):
    from cryptography.fernet import Fernet

    old = Fernet.generate_key().decode("ascii")
    new = Fernet.generate_key().decode("ascii")

    # Step 1: only the old key is configured.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", old)
    crypto._reset_for_tests()
    token = crypto.encrypt("rotated-secret")

    # Step 2: rotation — new key is now primary, old kept for reads.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", f"{new},{old}")
    crypto._reset_for_tests()
    assert crypto.decrypt(token) == "rotated-secret"

    # Step 3: new writes use the new key — old should no longer
    # decrypt them.
    new_token = crypto.encrypt("post-rotation")
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", old)
    crypto._reset_for_tests()
    with pytest.raises(RuntimeError):
        crypto.decrypt(new_token)


# ---------------------------------------------------------------------------
# Boot-time enforcement
# ---------------------------------------------------------------------------


def test_assert_key_configured_passes_with_real_key(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    crypto.assert_key_configured()   # should not raise


def test_assert_key_configured_tolerates_dev(crypto, monkeypatch):
    monkeypatch.delenv("LATENTLAB_ENCRYPTION_KEYS", raising=False)
    monkeypatch.setenv("DB_LOCAL", "true")
    crypto._reset_for_tests()
    # No raise — dev tolerated.
    crypto.assert_key_configured()


def test_assert_key_configured_refuses_prod_without_key(crypto, monkeypatch):
    monkeypatch.delenv("LATENTLAB_ENCRYPTION_KEYS", raising=False)
    monkeypatch.setenv("DB_LOCAL", "false")
    crypto._reset_for_tests()
    with pytest.raises(RuntimeError) as exc:
        crypto.assert_key_configured()
    assert "LATENTLAB_ENCRYPTION_KEYS" in str(exc.value)


# ---------------------------------------------------------------------------
# assert_key_configured: the boot-time gate
# ---------------------------------------------------------------------------


def test_gate_allows_dev_fallback_when_db_local(crypto, monkeypatch):
    monkeypatch.delenv("LATENTLAB_ENCRYPTION_KEYS", raising=False)
    monkeypatch.delenv("LATENTLAB_ENV", raising=False)
    monkeypatch.setenv("DB_LOCAL", "true")
    crypto.assert_key_configured()  # tolerated: a laptop running `make run dev`


def test_gate_refuses_production_even_with_local_db(crypto, monkeypatch):
    """The self-hosted production stacks run a 'local' Postgres container, so
    DB_LOCAL=true alone must not count as development once LATENTLAB_ENV
    says production."""
    monkeypatch.delenv("LATENTLAB_ENCRYPTION_KEYS", raising=False)
    monkeypatch.setenv("DB_LOCAL", "true")
    monkeypatch.setenv("LATENTLAB_ENV", "production")
    with pytest.raises(RuntimeError, match="LATENTLAB_ENCRYPTION_KEYS"):
        crypto.assert_key_configured()


def test_gate_refuses_without_local_db(crypto, monkeypatch):
    monkeypatch.delenv("LATENTLAB_ENCRYPTION_KEYS", raising=False)
    monkeypatch.delenv("LATENTLAB_ENV", raising=False)
    monkeypatch.setenv("DB_LOCAL", "false")
    with pytest.raises(RuntimeError, match="LATENTLAB_ENCRYPTION_KEYS"):
        crypto.assert_key_configured()


def test_gate_passes_with_a_key_in_production(crypto, monkeypatch):
    _set_test_key(monkeypatch, crypto)
    monkeypatch.setenv("DB_LOCAL", "true")
    monkeypatch.setenv("LATENTLAB_ENV", "production")
    crypto.assert_key_configured()
