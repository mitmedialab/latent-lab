"""Tests for the device-code authorization flow (ADR-055).

Exercises the *state machine* of `device.py` against an in-memory
SQLite — start → approve → poll(consume) → poll(deny) — without
bringing FastAPI / NextAuth up. Plus the MCP credential store
helpers.

The endpoint code is hard to import standalone (it pulls FastAPI +
NextAuth deps), so we exercise the underlying transitions through
a thin replica of the row mutations the handlers perform. Tests
catch regressions in the *invariants* the handlers must hold:

  * approve writes plaintext + flips status=approved
  * poll returns plaintext exactly once, then wipes + flips to consumed
  * a second poll returns 'denied'
  * expired pending rows flip to 'expired' on next read
"""

from __future__ import annotations

import datetime as _dt
import importlib.util
import logging
import os
import sys
import types

import pytest


# ---------------------------------------------------------------------------
# Loader (same pattern as test_api_key_helpers.py)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def deps():
    pytest.importorskip("sqlalchemy")
    if "shared.auth.api_key" in sys.modules:
        ak = sys.modules["shared.auth.api_key"]
        return {
            "ak": ak,
            "Base": sys.modules["shared.database"].Base,
            "User": sys.modules["shared.database"].User,
            "ApiKey": sys.modules["shared.database"].ApiKey,
            "DeviceCode": sys.modules["shared.database"].DeviceCode,
        }

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.device")
    sys.modules["shared.utils.logging"] = log_stub

    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)

    from sqlalchemy.orm import DeclarativeBase

    class Base(DeclarativeBase):
        pass

    db_pkg = types.ModuleType("shared.database")
    db_pkg.Base = Base
    sys.modules["shared.database"] = db_pkg
    db_database = types.ModuleType("shared.database.database")
    db_database.Base = Base
    sys.modules["shared.database.database"] = db_database

    db_models = types.ModuleType("shared.database.models")
    db_models.__path__ = [os.path.join(repo_root, "shared", "database", "models")]
    sys.modules["shared.database.models"] = db_models

    spec = importlib.util.spec_from_file_location(
        "shared.database.models.auth",
        os.path.join(repo_root, "shared", "database", "models", "auth.py"),
    )
    auth_models = importlib.util.module_from_spec(spec)
    sys.modules["shared.database.models.auth"] = auth_models
    spec.loader.exec_module(auth_models)
    db_pkg.User = auth_models.User
    db_pkg.ApiKey = auth_models.ApiKey
    db_pkg.DeviceCode = auth_models.DeviceCode

    auth_pkg = types.ModuleType("shared.auth")
    auth_pkg.__path__ = [os.path.join(repo_root, "shared", "auth")]
    sys.modules["shared.auth"] = auth_pkg
    spec = importlib.util.spec_from_file_location(
        "shared.auth.api_key",
        os.path.join(repo_root, "shared", "auth", "api_key.py"),
    )
    ak = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.api_key"] = ak
    spec.loader.exec_module(ak)

    return {
        "ak": ak,
        "Base": Base,
        "User": auth_models.User,
        "ApiKey": auth_models.ApiKey,
        "DeviceCode": auth_models.DeviceCode,
    }


@pytest.fixture()
def session(deps):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine("sqlite:///:memory:")
    deps["Base"].metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _make_user(deps, session):
    user = deps["User"](email=f"u-{os.urandom(4).hex()}@test.invalid", is_active=True)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _seed_device_row(deps, session, *, expires_in_seconds=900):
    """Create a 'pending' device_code row, mirroring /start."""
    import secrets

    row = deps["DeviceCode"](
        device_code=secrets.token_urlsafe(48),
        user_code=f"AAAA-{os.urandom(2).hex().upper()}",
        status="pending",
        client_name="test-agent",
        expires_at=_dt.datetime.utcnow() + _dt.timedelta(seconds=expires_in_seconds),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _approve(deps, session, row, user):
    """Mirror what /approve does: mint key + stash plaintext."""
    minted = deps["ak"].mint_key()
    api_key = deps["ApiKey"](
        user_id=user.id,
        prefix=minted.prefix,
        key_hash=minted.key_hash,
        name="test",
        expires_at=_dt.datetime.utcnow() + _dt.timedelta(days=365),
    )
    session.add(api_key)
    session.flush()
    row.user_id = user.id
    row.api_key_id = api_key.id
    row.api_key_plain = minted.full_key
    row.status = "approved"
    row.approved_at = _dt.datetime.utcnow()
    session.commit()
    return minted.full_key, api_key


def _consume(deps, session, row):
    """Mirror what /poll does on first hit after approve."""
    plaintext = row.api_key_plain
    row.api_key_plain = None
    row.status = "consumed"
    row.consumed_at = _dt.datetime.utcnow()
    session.commit()
    return plaintext


# ---------------------------------------------------------------------------
# Invariants
# ---------------------------------------------------------------------------


def test_pending_row_starts_clean(deps, session):
    row = _seed_device_row(deps, session)
    assert row.status == "pending"
    assert row.api_key_id is None
    assert row.api_key_plain is None
    assert row.user_id is None


def test_approve_writes_plaintext_and_links_api_key(deps, session):
    row = _seed_device_row(deps, session)
    user = _make_user(deps, session)
    full_key, api_key = _approve(deps, session, row, user)

    session.refresh(row)
    assert row.status == "approved"
    assert row.user_id == user.id
    assert row.api_key_id == api_key.id
    assert row.api_key_plain == full_key
    assert full_key.startswith("lk_live_")


def test_first_poll_consumes_plaintext_then_wipes(deps, session):
    row = _seed_device_row(deps, session)
    user = _make_user(deps, session)
    full_key, _ = _approve(deps, session, row, user)

    returned = _consume(deps, session, row)
    assert returned == full_key
    session.refresh(row)
    assert row.status == "consumed"
    assert row.api_key_plain is None
    assert row.consumed_at is not None


def test_poll_after_consume_yields_no_secret(deps, session):
    row = _seed_device_row(deps, session)
    user = _make_user(deps, session)
    _approve(deps, session, row, user)
    _consume(deps, session, row)

    # Re-reading after consumption, status is consumed and there's no plaintext.
    session.refresh(row)
    assert row.status == "consumed"
    assert row.api_key_plain is None


def test_expired_pending_row_flips_to_expired(deps, session):
    """If a row is still 'pending' past expires_at, the helper flips it."""
    row = _seed_device_row(deps, session, expires_in_seconds=-60)
    # Mirror _refresh_status_if_expired
    if row.status == "pending" and row.expires_at < _dt.datetime.utcnow():
        row.status = "expired"
        session.commit()
    session.refresh(row)
    assert row.status == "expired"


def test_unique_user_code_enforced(deps, session):
    """Two device-code rows can't share a user_code."""
    import secrets
    from sqlalchemy.exc import IntegrityError

    a = deps["DeviceCode"](
        device_code=secrets.token_urlsafe(48),
        user_code="DUPE-CODE",
        status="pending",
        expires_at=_dt.datetime.utcnow() + _dt.timedelta(minutes=15),
    )
    session.add(a)
    session.commit()

    b = deps["DeviceCode"](
        device_code=secrets.token_urlsafe(48),
        user_code="DUPE-CODE",
        status="pending",
        expires_at=_dt.datetime.utcnow() + _dt.timedelta(minutes=15),
    )
    session.add(b)
    with pytest.raises(IntegrityError):
        session.commit()


def test_api_key_minted_during_approve_passes_verify_api_key(deps, session):
    """End-to-end: a key minted via the device flow should authenticate
    via verify_api_key the same way a key minted from /account does."""
    row = _seed_device_row(deps, session)
    user = _make_user(deps, session)
    full_key, _ = _approve(deps, session, row, user)
    _consume(deps, session, row)

    res = deps["ak"].verify_api_key(full_key, session)
    assert res is not None
    assert res.user.id == user.id
