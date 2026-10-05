"""encrypt_existing_secrets (ADR-057 D.4)

One-shot data migration that walks the three settings tables and
``tenant.hmac_secret``, encrypting any plaintext value via the
shared crypto helper:

  users.settings                — secret-flagged fields per
                                    PipelineSettings.secret_keys()
  tenants.default_user_settings — same
  system_settings.settings      — same
  tenant.hmac_secret            — entire column

Idempotent. Values that already start with the ``enc::`` envelope
prefix are skipped, so re-running the migration is a no-op.

Requires ``LATENTLAB_ENCRYPTION_KEYS`` to be set when the migration
runs (or ``DB_LOCAL=true`` to fall back to the dev key). The
helper's boot-time check would have surfaced this at app-server
startup already, but ``alembic upgrade`` is invoked separately and
needs to be runnable on its own — so we re-invoke
``assert_key_configured`` at the top of this migration.

Revision ID: e2f3a4b5c6d7
Revises: d2e3f4a5b6c7
Create Date: 2026-05-12
"""

from __future__ import annotations

import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e2f3a4b5c6d7"
down_revision: Union[str, None] = "d2e3f4a5b6c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _encrypt_settings_table(bind, table_name: str, column_name: str) -> None:
    """Walk a (id, settings JSON) table; encrypt secret-flagged
    fields per row; UPDATE only when something changed."""
    from shared.auth.crypto import encrypt_secret_fields, is_encrypted
    from shared.ai_client.settings_schema import secret_keys

    secret_field_names = secret_keys()

    rows = bind.execute(
        sa.text(f"SELECT id, {column_name} FROM {table_name}")
    ).all()
    for row_id, raw in rows:
        # Postgres returns JSON columns as dicts directly; SQLite
        # returns them as strings. Normalise.
        if isinstance(raw, str):
            try:
                settings = json.loads(raw) if raw else {}
            except Exception:
                continue
        elif isinstance(raw, dict):
            settings = raw
        else:
            continue

        # Skip rows whose secrets are already encrypted — idempotent.
        already_encrypted = all(
            is_encrypted(settings.get(k))
            for k in secret_field_names
            if isinstance(settings.get(k), str) and settings.get(k)
        )
        has_any_secret = any(
            isinstance(settings.get(k), str) and settings.get(k)
            for k in secret_field_names
        )
        if not has_any_secret or already_encrypted:
            continue

        new_settings = encrypt_secret_fields(settings)
        bind.execute(
            sa.text(f"UPDATE {table_name} SET {column_name} = :s WHERE id = :i"),
            {"s": json.dumps(new_settings), "i": row_id},
        )


def _encrypt_tenant_hmac(bind) -> None:
    """Encrypt the whole ``hmac_secret`` column on the tenant table
    (it's a single secret string, not a JSON object)."""
    from shared.auth.crypto import encrypt, is_encrypted

    rows = bind.execute(
        sa.text("SELECT id, hmac_secret FROM tenant")
    ).all()
    for row_id, raw in rows:
        if not raw or is_encrypted(raw):
            continue
        bind.execute(
            sa.text("UPDATE tenant SET hmac_secret = :s WHERE id = :i"),
            {"s": encrypt(raw), "i": row_id},
        )


def upgrade() -> None:
    # Hard fail with a clear message if the key isn't configured —
    # we don't want to silently leave secrets unencrypted.
    from shared.auth.crypto import assert_key_configured
    assert_key_configured()

    bind = op.get_bind()

    # Order doesn't matter; each call is independent + idempotent.
    _encrypt_settings_table(bind, "users", "settings")
    _encrypt_settings_table(bind, "tenant", "default_user_settings")
    _encrypt_settings_table(bind, "system_settings", "settings")
    _encrypt_tenant_hmac(bind)


def downgrade() -> None:
    # Symmetrical to upgrade — decrypt-in-place. Don't crash if the
    # key has been rotated away or lost; the operator may need to
    # restore from backup in that case.
    from shared.auth.crypto import decrypt_secret_fields, decrypt, is_encrypted
    import json as _json

    bind = op.get_bind()

    for table, column in (
        ("users", "settings"),
        ("tenant", "default_user_settings"),
        ("system_settings", "settings"),
    ):
        rows = bind.execute(sa.text(f"SELECT id, {column} FROM {table}")).all()
        for row_id, raw in rows:
            if isinstance(raw, str):
                try:
                    settings = _json.loads(raw) if raw else {}
                except Exception:
                    continue
            elif isinstance(raw, dict):
                settings = raw
            else:
                continue
            plain = decrypt_secret_fields(settings)
            if plain == settings:
                continue
            bind.execute(
                sa.text(f"UPDATE {table} SET {column} = :s WHERE id = :i"),
                {"s": _json.dumps(plain), "i": row_id},
            )

    rows = bind.execute(sa.text("SELECT id, hmac_secret FROM tenant")).all()
    for row_id, raw in rows:
        if not raw or not is_encrypted(raw):
            continue
        bind.execute(
            sa.text("UPDATE tenant SET hmac_secret = :s WHERE id = :i"),
            {"s": decrypt(raw), "i": row_id},
        )
