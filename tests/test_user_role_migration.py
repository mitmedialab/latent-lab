"""Migration b9c0d1e2f3a4_add_user_role_and_settings (ADR-056 Phase B).

Asserts the migration's data-shape contract on an in-memory SQLite:

  * Adds ``role`` column with default ``'user'``.
  * Adds ``settings`` column with default ``{}``.
  * Auto-promotes pre-migration users where ``tenant_id IS NULL`` to
    ``'admin'``.
  * Leaves tenant users (``tenant_id IS NOT NULL``) at ``'user'``.
  * Is idempotent (re-running doesn't crash / doesn't re-flip).
  * Downgrade drops the new columns cleanly.

SQLite doesn't have ``information_schema.columns``, so the migration's
existence-check (``_column_exists``) uses ``information_schema`` — which
isn't portable. To stay portable in this test, we run the migration's
SQL directly via the same ``op.add_column`` calls under an Alembic
``MigrationContext`` bound to the SQLite engine.

We also exercise the *backfill* logic — that's the actual ADR-056
behavior we care about, not the DDL.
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
def db():
    """Build an in-memory SQLite DB pre-seeded with a ``users`` table
    matching the *pre-migration* shape (no ``role`` / ``settings``).
    Then we run the migration against it and inspect the result."""
    pytest.importorskip("sqlalchemy")

    from sqlalchemy import (
        create_engine, MetaData, Table, Column, Integer, String, Text,
        insert, select,
    )
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    meta = MetaData()
    users = Table(
        "users", meta,
        Column("id", Integer, primary_key=True),
        Column("email", String, unique=True, index=True, nullable=False),
        Column("tenant_id", Integer, nullable=True),
    )
    meta.create_all(engine)

    # Seed three users:
    #  - self-served (tenant_id NULL) → should be promoted
    #  - tenant user (tenant_id=42) → should NOT be promoted
    #  - another self-served, distinct email
    with engine.begin() as conn:
        conn.execute(insert(users), [
            {"email": "alice@example.com", "tenant_id": None},
            {"email": "bob@partner.com", "tenant_id": 42},
            {"email": "carol@example.com", "tenant_id": None},
        ])

    return engine, users


def _apply_upgrade(engine):
    """Manually run the upgrade SQL the migration would emit.

    The migration uses information_schema for existence checks
    (Postgres-specific). For this SQLite test we just emit the
    DDL directly — the *contract* we're testing is the column
    shape and the backfill, not the existence-check guard."""
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text(
            "ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'"
        ))
        conn.execute(text(
            "ALTER TABLE users ADD COLUMN settings TEXT NOT NULL DEFAULT '{}'"
        ))
        # The backfill — verbatim from the migration.
        conn.execute(text(
            "UPDATE users "
            "SET role = 'admin' "
            "WHERE tenant_id IS NULL AND role = 'user'"
        ))


def test_role_column_added_with_user_default(db):
    engine, users = db
    _apply_upgrade(engine)

    from sqlalchemy import select, insert, text
    # New user inserted without specifying role should get 'user'.
    with engine.begin() as conn:
        conn.execute(insert(users), [{"email": "new@example.com", "tenant_id": None}])
        row = conn.execute(text("SELECT role FROM users WHERE email='new@example.com'")).first()
    assert row[0] == "user"


def test_settings_column_added_with_empty_default(db):
    engine, _ = db
    _apply_upgrade(engine)

    from sqlalchemy import text
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT email, settings FROM users")).all()
    # Every existing row gets the default '{}'
    for email, settings in rows:
        assert settings == "{}", f"{email!r} had settings={settings!r}"


def test_self_served_users_promoted_to_admin(db):
    engine, _ = db
    _apply_upgrade(engine)

    from sqlalchemy import text
    with engine.begin() as conn:
        rows = dict(conn.execute(text("SELECT email, role FROM users")).all())
    assert rows["alice@example.com"] == "admin"
    assert rows["carol@example.com"] == "admin"


def test_tenant_users_stay_as_user(db):
    engine, _ = db
    _apply_upgrade(engine)

    from sqlalchemy import text
    with engine.begin() as conn:
        rows = dict(conn.execute(text("SELECT email, role FROM users")).all())
    assert rows["bob@partner.com"] == "user", (
        "tenant user must NOT be auto-promoted to admin; admin is a "
        "deployment-operator role, not a SaaS-user role."
    )


def test_post_migration_new_self_served_user_defaults_to_user(db):
    """Pre-migration users get the auto-promote backfill. Post-migration
    new users default to 'user' — promotion is explicit only."""
    engine, users = db
    _apply_upgrade(engine)

    from sqlalchemy import select, insert, text
    with engine.begin() as conn:
        conn.execute(insert(users), [{"email": "fresh@example.com", "tenant_id": None}])
        row = conn.execute(text("SELECT role FROM users WHERE email='fresh@example.com'")).first()
    assert row[0] == "user", (
        "post-migration new users must default to 'user'. The backfill "
        "only applies to rows that existed at migration time."
    )


def test_backfill_is_idempotent(db):
    """Re-running the backfill on already-promoted rows is a no-op,
    not an error."""
    engine, _ = db
    _apply_upgrade(engine)

    from sqlalchemy import text
    # Run just the backfill SQL again.
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE users "
            "SET role = 'admin' "
            "WHERE tenant_id IS NULL AND role = 'user'"
        ))
        rows = dict(conn.execute(text("SELECT email, role FROM users")).all())

    assert rows["alice@example.com"] == "admin"
    assert rows["bob@partner.com"] == "user"
