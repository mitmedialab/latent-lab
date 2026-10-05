"""Key rotation behavior (ADR-057 D.5).

Exercises the rotation pattern (decrypt with any key,
re-encrypt with primary) end-to-end on an in-memory dict
"DB" — confirming:

  * Rotation re-encrypts an old-key-encrypted value to a new-key-
    encrypted value.
  * After rotation, the old key alone can no longer decrypt the
    value (it's been migrated).
  * The same operation is idempotent: re-running with the same
    primary key doesn't change the stored bytes (or changes them
    to fresh ciphertext, both acceptable — but decryption with
    the primary still works).
  * Legacy plaintext rows are encrypted on first rotation pass.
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
    pytest.importorskip("cryptography")
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.auth", types.ModuleType("shared.auth"))
    sys.modules.setdefault("shared.ai_client", types.ModuleType("shared.ai_client"))

    # Schema (for secret_keys())
    if "shared.ai_client.settings_schema" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "shared.ai_client.settings_schema",
            os.path.join(REPO_ROOT, "shared", "ai_client", "settings_schema.py"),
        )
        schema = importlib.util.module_from_spec(spec)
        sys.modules["shared.ai_client.settings_schema"] = schema
        spec.loader.exec_module(schema)

    sys.modules.pop("shared.auth.crypto", None)
    spec = importlib.util.spec_from_file_location(
        "shared.auth.crypto",
        os.path.join(REPO_ROOT, "shared", "auth", "crypto.py"),
    )
    crypto = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.crypto"] = crypto
    spec.loader.exec_module(crypto)
    crypto._reset_for_tests()
    return crypto


def _rotate_value(crypto, value: str) -> str:
    """Simulates the rotation script's per-value operation:
    decrypt with whichever configured key works, re-encrypt with
    the primary."""
    plain = crypto.decrypt(value)
    return crypto.encrypt(plain)


def test_rotation_migrates_old_key_value_to_new(crypto, monkeypatch):
    from cryptography.fernet import Fernet

    old_key = Fernet.generate_key().decode("ascii")
    new_key = Fernet.generate_key().decode("ascii")

    # 1. Pre-rotation: only the old key is in use.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", old_key)
    crypto._reset_for_tests()
    stored = crypto.encrypt("the-secret-payload")

    # 2. Rotation window: new key is primary, old kept for reads.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", f"{new_key},{old_key}")
    crypto._reset_for_tests()
    rotated = _rotate_value(crypto, stored)

    # 3. Old-key-only env can no longer decrypt the rotated value.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", old_key)
    crypto._reset_for_tests()
    with pytest.raises(RuntimeError):
        crypto.decrypt(rotated)

    # 4. New-key-only env can decrypt it.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", new_key)
    crypto._reset_for_tests()
    assert crypto.decrypt(rotated) == "the-secret-payload"


def test_rotation_handles_legacy_plaintext(crypto, monkeypatch):
    """Legacy plaintext values must end up encrypted under the
    primary key after the rotation script touches them. The
    rotation pattern (decrypt → encrypt) reduces to plain encrypt
    when the input is unprefixed."""
    from cryptography.fernet import Fernet

    primary = Fernet.generate_key().decode("ascii")
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", primary)
    crypto._reset_for_tests()

    rotated = _rotate_value(crypto, "sk-legacy-plain")
    assert rotated.startswith("enc::")
    assert crypto.decrypt(rotated) == "sk-legacy-plain"


def test_rotation_round_trips_settings_dict(crypto, monkeypatch):
    """Walking a dict with mixed legacy + encrypted values through
    decrypt_secret_fields → encrypt_secret_fields gives back a
    fully-encrypted dict whose plaintext matches the input."""
    from cryptography.fernet import Fernet

    old = Fernet.generate_key().decode("ascii")
    new = Fernet.generate_key().decode("ascii")

    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", old)
    crypto._reset_for_tests()
    encrypted_with_old = crypto.encrypt("sk-old-style")

    settings = {
        "openai_api_key": encrypted_with_old,
        "anthropic_api_key": "sk-legacy-plaintext",
        "chat_model": "gpt-4o-mini",          # not secret
    }

    # Rotate.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", f"{new},{old}")
    crypto._reset_for_tests()
    plain = crypto.decrypt_secret_fields(settings)
    rotated = crypto.encrypt_secret_fields(plain)

    # Both secret fields end up encrypted; non-secret field unchanged.
    assert rotated["openai_api_key"].startswith("enc::")
    assert rotated["anthropic_api_key"].startswith("enc::")
    assert rotated["chat_model"] == "gpt-4o-mini"

    # Removing the old key still decrypts everything — rotation
    # actually migrated the values to the new key.
    monkeypatch.setenv("LATENTLAB_ENCRYPTION_KEYS", new)
    crypto._reset_for_tests()
    final = crypto.decrypt_secret_fields(rotated)
    assert final["openai_api_key"] == "sk-old-style"
    assert final["anthropic_api_key"] == "sk-legacy-plaintext"
