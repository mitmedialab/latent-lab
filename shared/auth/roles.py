"""RBAC roles (ADR-056 Phase B).

Two roles, one column on ``users.role``. Closed value space —
adding a new role is a deliberate schema change, not a config
flip.

The values are bare strings (not a Python ``Enum``) because they
live in a Postgres ``TEXT`` column and need to round-trip
through ``json.dumps`` without ``.value`` adapters in the JWT
payload. ``ROLE_USER`` / ``ROLE_ADMIN`` constants keep the
call-sites grep-able.

Bootstrap rules:

  * ``BOOTSTRAP_ADMIN_EMAIL`` env var — if set and a user signs in
    whose email matches (case-insensitive), promote them to admin
    on the spot. Idempotent.
  * Migration backfill — every pre-existing LatentLab-native user
    (``tenant_id IS NULL``) is auto-promoted by the
    ``b9c0d1e2f3a4_add_user_role_and_settings`` migration.
  * Ongoing changes via ``make user promote/demote``.

The Makefile path is the canonical way to change roles after
the initial deploy. Direct DB writes are technically possible
but discouraged — they bypass any future audit logging we
might layer on.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

# fastapi is imported lazily inside ``require_admin``: the db-init image
# (sql/Dockerfile) runs ``scripts/manage_users.py``, which needs the role
# constants but has no fastapi installed.

if TYPE_CHECKING:
    from shared.database import User


ROLE_USER = "user"
ROLE_ADMIN = "admin"
ALL_ROLES = frozenset({ROLE_USER, ROLE_ADMIN})


def is_admin(user: "User") -> bool:
    """Return True if the user holds the admin role."""
    return getattr(user, "role", ROLE_USER) == ROLE_ADMIN


def can_set_dataset_visibility(user: "User", dataset, public: bool) -> bool:
    """True if ``user`` may set ``dataset.public`` to ``public``.

    Publishing is admin-only: only an admin may make a dataset public
    (theirs or anyone's). Making one private is allowed for its owner
    and for any admin."""
    if user is None:
        return False
    if is_admin(user):
        return True
    if public:
        return False
    return str(getattr(user, "id", None)) == str(dataset.owner_id)


def effective_public(requested: bool, user: "User") -> bool:
    """Visibility a NEW dataset is created with: the requested value
    only when the creator is an admin, otherwise always private."""
    return bool(requested) and user is not None and is_admin(user)


def matches_bootstrap_admin_email(email: str) -> bool:
    """True if ``email`` matches ``BOOTSTRAP_ADMIN_EMAIL``
    (case-insensitive). Empty env var → always False.

    Called on user creation / first sign-in to auto-promote the
    designated admin email without a separate Makefile step.
    """
    target = (os.environ.get("BOOTSTRAP_ADMIN_EMAIL") or "").strip().lower()
    if not target:
        return False
    return (email or "").strip().lower() == target


def require_admin(user_dep) -> "User":
    """FastAPI dependency factory: build a dependency that 403s if
    the resolved user isn't an admin.

    Usage:

        from shared.auth.roles import require_admin
        from app_server.api.v1.auth.utils import get_current_user

        @app.patch("/some-admin-only-route")
        def handler(user = Depends(require_admin(get_current_user))):
            ...

    Why a factory? Because ``get_current_user`` is the project's
    own auth resolver and we can't import it here (circular).
    Callers wire it in at route definition time.
    """
    from fastapi import Depends, HTTPException, status

    def _dep(user: "User" = Depends(user_dep)) -> "User":
        if not is_admin(user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin role required for this endpoint.",
            )
        return user

    return _dep
