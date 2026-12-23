"""Symmetric encryption at rest for settings secrets + tenant
HMAC keys (ADR-057).

Single thin wrapper around ``cryptography.fernet.MultiFernet`` so:

  * Encrypted values have an ``enc::`` envelope marker — the rest
    of the codebase can distinguish "encrypted blob" from "legacy
    plaintext" without parsing or guessing.
  * ``decrypt()`` is passthrough on un-prefixed values, so the
    one-shot migration in D.4 can roll out gradually without
    breaking reads against partially-encrypted rows.
  * Key rotation works out of the box via the env var's
    comma-separated form (``LATENTLAB_ENCRYPTION_KEYS=new,old``):
    decrypt tries each key in turn, encrypt always uses the
    first (newest).
  * ``encrypt_secret_fields`` / ``decrypt_secret_fields`` walk a
    settings dict and only touch fields flagged ``secret=True``
    on ``PipelineSettings``. Single source of truth — no parallel
    "which keys are sensitive" list to drift against.

Boot-time enforcement (refuse-to-start when the env var is
missing in non-dev) lives in ``app_server.main`` / processing
entry points, not here — this module stays importable for tests
that don't touch crypto.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Optional


logger = logging.getLogger(__name__)


# Marker prefix on any encrypted value. Chosen so it can't collide
# with any real API key format (sk-..., gAAAAA..., hf_..., etc.)
# and so the codebase can do trivial substring checks.
ENC_PREFIX = "enc::"


# Dev-only fallback key. Loud warnings emitted if used. Production
# deployments MUST set ``LATENTLAB_ENCRYPTION_KEYS`` to a real
# operator-generated key — the boot-time check enforces this on
# non-dev environments. Generated once for the repo and never
# rotated; using this key in production would mean the encryption
# is in a publicly known key, defeating the point.
_DEV_FALLBACK_KEY = "tyveJodP-AQ7snqB3CynUMmdA9clKsmvqm1bf-2Z7EQ="  # gitleaks:allow (public by design)


_lock = threading.Lock()
_fernet = None  # type: ignore[var-annotated]
_dev_warning_emitted = False


def _build_multi_fernet():
    """Lazy-init the MultiFernet from env vars. Cached after first
    successful build."""
    from cryptography.fernet import Fernet, MultiFernet

    raw = (os.environ.get("LATENTLAB_ENCRYPTION_KEYS") or "").strip()
    if raw:
        keys = [k.strip() for k in raw.split(",") if k.strip()]
        if not keys:
            raise RuntimeError(
                "LATENTLAB_ENCRYPTION_KEYS is set but empty after parse. "
                "Provide one or more comma-separated Fernet keys "
                "(newest first)."
            )
        fernets = [Fernet(k.encode("ascii")) for k in keys]
        return MultiFernet(fernets)

    # Dev fallback path. Loud one-shot warning so it's impossible
    # to miss in logs.
    global _dev_warning_emitted
    if not _dev_warning_emitted:
        logger.critical(
            "LATENTLAB_ENCRYPTION_KEYS is not set; using the "
            "DEV-ONLY fallback key. This is fine for local "
            "development but UNSAFE for any environment whose DB "
            "is shared, persisted across reboots, or accessible "
            "to anyone other than the developer running this "
            "process. Generate a real key with: python -c 'from "
            "cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())'"
        )
        _dev_warning_emitted = True
    return MultiFernet([Fernet(_DEV_FALLBACK_KEY.encode("ascii"))])


def _get_fernet():
    """Return the lazily-initialized MultiFernet. Thread-safe."""
    global _fernet
    if _fernet is not None:
        return _fernet
    with _lock:
        if _fernet is None:
            _fernet = _build_multi_fernet()
    return _fernet


def _reset_for_tests():
    """Reset the cached MultiFernet — only call from tests that
    monkey-patch the env var."""
    global _fernet, _dev_warning_emitted
    with _lock:
        _fernet = None
        _dev_warning_emitted = False


def is_encrypted(value) -> bool:
    """True iff ``value`` is a non-empty string with the
    ``enc::`` envelope marker. Useful for migration idempotency
    and resolver decisions."""
    return isinstance(value, str) and value.startswith(ENC_PREFIX)


def encrypt(plaintext: str) -> str:
    """Encrypt a plaintext string and return the ``enc::`` envelope.

    Idempotent: if ``plaintext`` is already encrypted, return it
    unchanged. Empty strings round-trip as empty (no point
    encrypting nothing, and the GET-redacted display values can
    flow through harmlessly).
    """
    if not plaintext:
        return plaintext
    if is_encrypted(plaintext):
        return plaintext
    token = _get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")
    return ENC_PREFIX + token


def decrypt(token) -> str:
    """Inverse of ``encrypt``. Passthrough for any value that
    doesn't start with ``enc::``.

    Passthrough behavior is intentional: pre-migration rows hold
    plaintext, and the codebase needs to keep working against
    them during the rollout window. Once the D.4 migration has
    encrypted everything, all reads will hit the decrypt path
    naturally.

    Returns the input as-is for ``None`` / empty / non-string
    so callers can pipe values through without isinstance guards.
    """
    if not token or not isinstance(token, str):
        return token
    if not is_encrypted(token):
        return token
    raw = token[len(ENC_PREFIX) :]
    try:
        return _get_fernet().decrypt(raw.encode("ascii")).decode("utf-8")
    except Exception as e:
        # Re-raise with a non-leaking message — the encrypted blob
        # itself is sensitive and shouldn't appear in stack traces.
        raise RuntimeError(
            "Failed to decrypt an encrypted settings value. The "
            "encryption key may have rotated or be misconfigured. "
            "(Original error type: " + type(e).__name__ + ")"
        ) from None


def _secret_field_names() -> set:
    """Lazy import of PipelineSettings.secret_keys() so this module
    stays importable in tests that don't touch the schema."""
    from shared.ai_client.settings_schema import secret_keys
    return secret_keys()


def encrypt_secret_fields(settings: dict) -> dict:
    """Return a shallow copy of ``settings`` with every
    secret-flagged field encrypted in place. Non-secret fields
    pass through unchanged."""
    if not isinstance(settings, dict):
        return settings
    secret_names = _secret_field_names()
    out = dict(settings)
    for k in list(out.keys()):
        v = out[k]
        if k in secret_names and isinstance(v, str) and v:
            out[k] = encrypt(v)
    return out


def decrypt_secret_fields(settings: dict) -> dict:
    """Inverse of ``encrypt_secret_fields``. Walks the dict and
    decrypts every secret-flagged value. Plaintext (legacy)
    values pass through unchanged via ``decrypt``'s passthrough."""
    if not isinstance(settings, dict):
        return settings
    secret_names = _secret_field_names()
    out = dict(settings)
    for k in list(out.keys()):
        v = out[k]
        if k in secret_names and isinstance(v, str) and v:
            out[k] = decrypt(v)
    return out


def assert_key_configured() -> None:
    """Boot-time check: refuse to start if the env var is missing
    in a non-dev environment. Dev (``DB_LOCAL=true`` without
    ``LATENTLAB_ENV=production``) falls back to the dev key with the
    warning above.

    Call this from app-server / processing-server startup so an
    operator deploying to production without setting the key gets
    a loud failure at boot rather than silent data exposure once
    the migration runs.
    """
    if os.environ.get("LATENTLAB_ENCRYPTION_KEYS", "").strip():
        # Force build so a malformed key surfaces immediately.
        _get_fernet()
        return

    db_local = (os.environ.get("DB_LOCAL") or "").lower() in ("true", "1", "yes")
    production = (os.environ.get("LATENTLAB_ENV") or "").strip().lower() in (
        "production", "prod",
    )
    if db_local and not production:
        # Dev: tolerate, warn loudly on first use (see
        # _build_multi_fernet). DB_LOCAL=true is also what the self-hosted
        # production stacks set (a Postgres container is "local"), so those
        # stacks pass LATENTLAB_ENV=production to opt back into the refusal.
        return

    raise RuntimeError(
        "LATENTLAB_ENCRYPTION_KEYS env var is required in non-dev "
        "environments (DB_LOCAL is not 'true', or LATENTLAB_ENV=production). "
        "Generate a key with:\n"
        "  python -c 'from cryptography.fernet import Fernet; "
        "print(Fernet.generate_key().decode())'\n"
        "Then add it to your .env. See ADR-057 for the full "
        "rationale + the key-rotation story."
    )
