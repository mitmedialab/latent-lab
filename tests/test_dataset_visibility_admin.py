"""Publishing is admin-only.

``PATCH /dataset/{id}/visibility``: only an admin may set ``public=true``
(on any dataset, ownerless legacy rows included); the owner or an admin may
set ``public=false``. New datasets are created public only when an admin
asked for it (``effective_public``).

main.py is too heavy to import here, so we test the predicates the
handlers call, loaded the same way as tests/test_rbac_roles.py.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def roles():
    pytest.importorskip("fastapi")
    sys.modules.setdefault("shared", types.ModuleType("shared"))
    sys.modules.setdefault("shared.auth", types.ModuleType("shared.auth"))
    spec = importlib.util.spec_from_file_location(
        "shared.auth.roles",
        os.path.join(REPO_ROOT, "shared", "auth", "roles.py"),
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["shared.auth.roles"] = mod
    spec.loader.exec_module(mod)
    return mod


class _User:
    def __init__(self, id, role="user"):
        self.id = id
        self.role = role


class _Dataset:
    def __init__(self, owner_id):
        self.owner_id = owner_id


OWNER = _User(22)  # owner_id is a string column; user.id is an int
ADMIN = _User(1, role="admin")
OTHER = _User(5)


def test_owner_may_make_private_but_not_public(roles):
    ds = _Dataset("22")
    assert roles.can_set_dataset_visibility(OWNER, ds, public=False) is True
    assert roles.can_set_dataset_visibility(OWNER, ds, public=True) is False


def test_admin_may_set_either_on_any_dataset(roles):
    for ds in (_Dataset("22"), _Dataset(None)):
        assert roles.can_set_dataset_visibility(ADMIN, ds, public=True) is True
        assert roles.can_set_dataset_visibility(ADMIN, ds, public=False) is True


def test_other_user_may_not_change_visibility(roles):
    ds = _Dataset("22")
    assert roles.can_set_dataset_visibility(OTHER, ds, public=False) is False
    assert roles.can_set_dataset_visibility(OTHER, ds, public=True) is False


def test_nobody_but_admin_may_touch_ownerless_rows(roles):
    assert roles.can_set_dataset_visibility(OTHER, _Dataset(None), public=False) is False


def test_anonymous_may_not_change_visibility(roles):
    assert roles.can_set_dataset_visibility(None, _Dataset("22"), public=False) is False


def test_new_datasets_are_private_unless_an_admin_asks(roles):
    assert roles.effective_public(True, OWNER) is False
    assert roles.effective_public(False, OWNER) is False
    assert roles.effective_public(True, ADMIN) is True
    assert roles.effective_public(False, ADMIN) is False
    assert roles.effective_public(True, None) is False
