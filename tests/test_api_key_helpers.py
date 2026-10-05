"""Tests for ``shared.auth.api_key`` (ADR-054).

Pure-Python unit tests for the helpers — minting, hashing, prefix
extraction, Bearer parsing. The ``verify_api_key`` DB-touching path
is exercised via an in-memory SQLite session so we can lock in:

  - unknown key → None
  - revoked key → None
  - expired key → None
  - inactive user → None
  - happy path → (user, api_key) and ``last_used_at`` updates

These tests don't require a live Postgres / FastAPI; they bring the
SQLAlchemy models up against SQLite in-memory using ``Base.metadata``.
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
# Loader: bypasses ``shared/__init__.py`` (which eagerly loads AI providers
# we don't have in this test sandbox) by importing the target module
# directly via importlib. Same pattern test_live_sources_registry.py uses.
# ---------------------------------------------------------------------------


def _stub_shared_packages():
    """Install enough of the ``shared`` package skeleton that direct-loading
    leaf modules works without triggering ``shared/__init__.py``."""
    if "shared.auth.api_key" in sys.modules:
        return

    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.utils", types.ModuleType("shared.utils"))
    log_stub = types.ModuleType("shared.utils.logging")
    log_stub.get_logger = lambda: logging.getLogger("test.api_keys")
    sys.modules["shared.utils.logging"] = log_stub

    # Load shared.database from disk (which itself only imports what
    # the model files need; SQLAlchemy is the heaviest dep).
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)


@pytest.fixture(scope="module")
def api_key_module():
    pytest.importorskip("sqlalchemy")
    _stub_shared_packages()

    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(here)

    # Load shared.database package and submodules from disk.
    if "shared.database" not in sys.modules:
        # Initialize the database package with its real __init__ — but
        # we can't run __init__ because it tries to connect to a live DB
        # via ``connect()``. Build a minimal module that exposes Base
        # plus the auth models loaded by SQLAlchemy.
        from sqlalchemy.orm import DeclarativeBase

        class Base(DeclarativeBase):
            pass

        db_pkg = types.ModuleType("shared.database")
        db_pkg.Base = Base
        sys.modules["shared.database"] = db_pkg

        # shared.database.database needs Base for downstream models
        # but the auth models only need Base directly via the package.
        # Models import ``from ..database import Base`` (relative) so
        # they look up ``shared.database.database``.
        db_database = types.ModuleType("shared.database.database")
        db_database.Base = Base
        sys.modules["shared.database.database"] = db_database

        # shared.database.models package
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

        # Re-export User + ApiKey on the package shim so api_key.py finds them.
        db_pkg.User = auth_models.User
        db_pkg.ApiKey = auth_models.ApiKey

    # shared.auth package
    if "shared.auth" not in sys.modules:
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
    return ak


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def test_mint_key_shape(api_key_module):
    minted = api_key_module.mint_key()
    assert minted.full_key.startswith("lk_live_")
    # KEY_HEX_LENGTH is the length of the body after the prefix.
    body = minted.full_key.removeprefix("lk_live_")
    assert len(body) == api_key_module.KEY_HEX_LENGTH
    int(body, 16)  # body must be valid hex
    assert minted.prefix == minted.full_key[: api_key_module.PREFIX_VISIBLE_CHARS]
    # Hash must round-trip.
    assert minted.key_hash == api_key_module.hash_key(minted.full_key)


def test_mint_key_uniqueness(api_key_module):
    a = api_key_module.mint_key()
    b = api_key_module.mint_key()
    assert a.full_key != b.full_key
    assert a.key_hash != b.key_hash


def test_hash_key_is_sha256_hex(api_key_module):
    out = api_key_module.hash_key("lk_live_abc")
    assert len(out) == 64
    int(out, 16)  # hex


def test_looks_like_api_key(api_key_module):
    assert api_key_module.looks_like_api_key("lk_live_abc")
    assert api_key_module.looks_like_api_key("lk_test_xyz")  # future-proof
    assert not api_key_module.looks_like_api_key("eyJhbGciOiJIUzI1NiJ9.foo")  # JWT
    assert not api_key_module.looks_like_api_key("")
    assert not api_key_module.looks_like_api_key(None)  # type: ignore[arg-type]


def test_parse_bearer(api_key_module):
    assert api_key_module.parse_bearer("Bearer lk_live_abc") == "lk_live_abc"
    assert api_key_module.parse_bearer("bearer lk_live_abc") == "lk_live_abc"  # case-insensitive
    assert api_key_module.parse_bearer("Bearer    lk_live_abc   ") == "lk_live_abc"
    assert api_key_module.parse_bearer(None) is None
    assert api_key_module.parse_bearer("") is None
    assert api_key_module.parse_bearer("Basic dXNlcjpwYXNz") is None
    assert api_key_module.parse_bearer("Bearer ") is None


# ---------------------------------------------------------------------------
# verify_api_key against an in-memory DB
# ---------------------------------------------------------------------------


@pytest.fixture()
def session_factory(api_key_module):
    """In-memory SQLite session with the auth tables created.

    We don't run Alembic — just ``Base.metadata.create_all``. ``api_key_module``
    has already populated ``Base.metadata`` via the model import.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    Base = sys.modules["shared.database"].Base
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _make_user(session, **extra):
    User = sys.modules["shared.database"].User

    user = User(
        email=extra.get("email", f"u-{os.urandom(4).hex()}@test.invalid"),
        is_active=extra.get("is_active", True),
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _make_key(session, user_id: int, *, full_key=None, **overrides):
    ak = sys.modules["shared.auth.api_key"]
    ApiKey = sys.modules["shared.database"].ApiKey

    minted = ak.mint_key()
    full = full_key or minted.full_key
    row = ApiKey(
        user_id=user_id,
        prefix=full[:16],
        key_hash=ak.hash_key(full),
        name=overrides.get("name", "test"),
        expires_at=overrides.get("expires_at"),
        revoked_at=overrides.get("revoked_at"),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return full, row


def test_verify_api_key_happy_path(api_key_module, session_factory):
    s = session_factory()
    user = _make_user(s)
    full, row = _make_key(s, user.id)

    res = api_key_module.verify_api_key(full, s)
    assert res is not None
    assert res.user.id == user.id
    assert res.api_key.id == row.id
    # last_used_at was updated as a side-effect.
    assert res.api_key.last_used_at is not None


def test_verify_api_key_unknown_token(api_key_module, session_factory):
    s = session_factory()
    _make_user(s)
    res = api_key_module.verify_api_key("lk_live_doesnotexist", s)
    assert res is None


def test_verify_api_key_non_api_key_token(api_key_module, session_factory):
    s = session_factory()
    _make_user(s)
    # JWT-shaped string is *not* an API key — verify returns None
    # (the auth chain is supposed to fall through to JWT decode).
    res = api_key_module.verify_api_key("eyJhbGciOiJIUzI1NiJ9.foo.bar", s)
    assert res is None


def test_verify_api_key_revoked(api_key_module, session_factory):
    s = session_factory()
    user = _make_user(s)
    full, row = _make_key(s, user.id, revoked_at=_dt.datetime.utcnow())
    assert api_key_module.verify_api_key(full, s) is None


def test_verify_api_key_expired(api_key_module, session_factory):
    s = session_factory()
    user = _make_user(s)
    full, row = _make_key(
        s, user.id, expires_at=_dt.datetime.utcnow() - _dt.timedelta(seconds=1)
    )
    assert api_key_module.verify_api_key(full, s) is None


def test_verify_api_key_inactive_user(api_key_module, session_factory):
    s = session_factory()
    user = _make_user(s, is_active=False)
    full, _ = _make_key(s, user.id)
    assert api_key_module.verify_api_key(full, s) is None


def test_verify_api_key_last_used_debouncing(api_key_module, session_factory):
    s = session_factory()
    user = _make_user(s)
    full, row = _make_key(s, user.id)

    res1 = api_key_module.verify_api_key(full, s)
    assert res1 is not None
    first_seen = res1.api_key.last_used_at
    assert first_seen is not None

    # Second call moments later should NOT update the timestamp
    # because of the 60-second debounce.
    res2 = api_key_module.verify_api_key(full, s)
    assert res2 is not None
    assert res2.api_key.last_used_at == first_seen
