"""Makes ``shared.database.database`` importable in a lightweight test
environment, without a real Postgres connection or the Google Cloud /
AI-provider dependency tree the rest of ``shared`` pulls in at import
time. Identical approach to
``model_quarantine_gate/tests/conftest.py`` -- see that file's
docstring for the full rationale; copied rather than shared because
these are two independent subprojects, each with its own venv.
"""

from __future__ import annotations

import os
import sys
import types
from unittest import mock

import pytest

os.environ.setdefault("DB_LOCAL", "true")
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_USER", "test")
os.environ.setdefault("DB_PASSWORD", "test")
os.environ.setdefault("DB_NAME", "test")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _stub_package(name: str, real_path: str) -> None:
    if name in sys.modules:
        return
    mod = types.ModuleType(name)
    mod.__path__ = [real_path]
    mod.__package__ = name
    sys.modules[name] = mod


_stub_package("shared", os.path.join(_REPO_ROOT, "shared"))
_stub_package("shared.database", os.path.join(_REPO_ROOT, "shared", "database"))

for _mod in (
    "google",
    "google.cloud",
    "google.cloud.sql",
    "google.cloud.sql.connector",
    "google.oauth2",
    "google.oauth2.service_account",
):
    if _mod not in sys.modules:
        sys.modules[_mod] = mock.MagicMock()


@pytest.fixture()
def session():
    """In-memory SQLite session bound to the real Object/ReducedObject
    schema -- no live Postgres required."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from shared.database.database import Base

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()
