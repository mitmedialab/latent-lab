"""Key rotation for ADR-057 encryption at rest.

Walks every column ADR-057 D.2/D.3/D.4 encrypts and re-encrypts
each value through ``decrypt → encrypt``. The ``MultiFernet``
helper picks whichever configured key decrypts the existing
ciphertext (the *old* key during a rotation window) and the
encrypt step always uses the primary (the *new* key in front of
the comma-separated env list).

After this runs successfully against every encrypted value, the
operator can drop the old key from ``LATENTLAB_ENCRYPTION_KEYS``
without breaking reads.

Usage::

    python scripts/rotate_encryption.py            # local Postgres
    python scripts/rotate_encryption.py --dry-run  # report only

The Makefile wraps this with the standard cloud=1 flag::

    make encryption rotate           # local Postgres
    make encryption rotate cloud=1   # Cloud SQL

Pre-flight checklist (also in ADR-057 §"Key rotation"):

  1. Generate a new Fernet key.
  2. Set ``LATENTLAB_ENCRYPTION_KEYS=new,old`` on app-server,
     processing-server, and (importantly) db-init. Restart.
  3. Verify a representative read still works (e.g. log in as
     an admin and load /v1/auth/me/settings).
  4. Run this script. Idempotent — safe to re-run.
  5. Remove the old key from the env var:
     ``LATENTLAB_ENCRYPTION_KEYS=new``. Restart.

If the script fails mid-run, ``LATENTLAB_ENCRYPTION_KEYS`` should
still contain the old key — partial rotations leave some values
on the old key, some on the new, but both decrypt successfully
because both are configured. Re-run after fixing the cause.
"""

from __future__ import annotations

import argparse
import json
import sys


def _get_session():
    if "/app" not in sys.path:
        sys.path.insert(0, "/app")
    from shared.database import SessionLocal  # noqa: WPS433
    return SessionLocal()


def _rotate_settings_table(session, table_name: str, column_name: str, dry_run: bool):
    """Walk a (id, settings JSON) table; decrypt + re-encrypt every
    secret-flagged value. Returns the count of rows touched."""
    from sqlalchemy import text
    from shared.auth.crypto import decrypt_secret_fields, encrypt_secret_fields
    from shared.ai_client.settings_schema import secret_keys

    secret_field_names = secret_keys()

    rows = session.execute(text(f"SELECT id, {column_name} FROM {table_name}")).all()
    touched = 0
    for row_id, raw in rows:
        if isinstance(raw, str):
            try:
                settings = json.loads(raw) if raw else {}
            except Exception:
                continue
        elif isinstance(raw, dict):
            settings = raw
        else:
            continue

        # Only rows with at least one secret value need rotation.
        if not any(
            isinstance(settings.get(k), str) and settings.get(k)
            for k in secret_field_names
        ):
            continue

        plaintext = decrypt_secret_fields(settings)
        re_encrypted = encrypt_secret_fields(plaintext)
        # No-op if nothing actually changed (e.g. row has no secrets).
        if re_encrypted == settings:
            continue
        touched += 1
        if not dry_run:
            session.execute(
                text(f"UPDATE {table_name} SET {column_name} = :s WHERE id = :i"),
                {"s": json.dumps(re_encrypted), "i": row_id},
            )
    return touched


def _rotate_tenant_hmac(session, dry_run: bool):
    from sqlalchemy import text
    from shared.auth.crypto import decrypt, encrypt, is_encrypted

    rows = session.execute(text("SELECT id, hmac_secret FROM tenant")).all()
    touched = 0
    for row_id, raw in rows:
        if not raw:
            continue
        # Decrypt handles both encrypted + legacy plaintext values
        # transparently (passthrough on no-prefix).
        plaintext = decrypt(raw) if is_encrypted(raw) else raw
        re_encrypted = encrypt(plaintext)
        if re_encrypted == raw:
            continue
        touched += 1
        if not dry_run:
            session.execute(
                text("UPDATE tenant SET hmac_secret = :s WHERE id = :i"),
                {"s": re_encrypted, "i": row_id},
            )
    return touched


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Report what would be re-encrypted, don't write."
    )
    args = parser.parse_args()

    # Force the key check up front — if LATENTLAB_ENCRYPTION_KEYS isn't
    # set, we'd silently use the dev fallback and rotate every value
    # to the dev key.  Loud failure is much better.
    from shared.auth.crypto import assert_key_configured
    try:
        assert_key_configured()
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    session = _get_session()
    try:
        totals = {
            "users.settings": _rotate_settings_table(
                session, "users", "settings", args.dry_run,
            ),
            "tenant.default_user_settings": _rotate_settings_table(
                session, "tenant", "default_user_settings", args.dry_run,
            ),
            "system_settings.settings": _rotate_settings_table(
                session, "system_settings", "settings", args.dry_run,
            ),
            "tenant.hmac_secret": _rotate_tenant_hmac(session, args.dry_run),
        }
        if not args.dry_run:
            session.commit()
        verb = "would rotate" if args.dry_run else "rotated"
        total = sum(totals.values())
        for label, n in totals.items():
            print(f"  {verb} {n:>5}  {label}")
        print(f"  {verb} {total:>5}  total")
        if args.dry_run:
            print("\nDry-run only — no rows written. Re-run without --dry-run to apply.")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    sys.exit(main())
