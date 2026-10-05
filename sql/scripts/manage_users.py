"""CLI for user-role lifecycle (ADR-056 Phase B).

Usage:
    python scripts/manage_users.py promote --email a@b.com
    python scripts/manage_users.py demote  --email a@b.com
    python scripts/manage_users.py list

Run inside the db-init container. The Makefile target wraps this
and selects the right compose file:

    make user promote email="a@b.com"           # local-storage dev DB
    make user promote email="a@b.com" cloud=1   # Cloud SQL on docker-compose.cloud.yaml
    make user list cloud=1

Tenant users (``tenant_id IS NOT NULL`` — SaaS partner accounts
from ADR-053) cannot be promoted to admin via this script.
Admin is a *deployment-operator* role; tenant end-users should
not gain it through a chat-with-the-operator workflow.
"""

from __future__ import annotations

import argparse
import os
import sys


def _get_session():
    """Open a DB session via the project's connector. Mirrors the
    pattern in manage_tenants.py so the same `cloud=1` flag works
    transparently."""
    # Ensure /app is on the path when invoked as `python scripts/...`
    # from inside the db-init container.
    if "/app" not in sys.path:
        sys.path.insert(0, "/app")
    from shared.database import SessionLocal  # noqa: WPS433
    return SessionLocal()


def _fetch_user(session, email: str):
    from shared.database.models.auth import User
    return session.query(User).filter(User.email == email).first()


def promote(email: str) -> int:
    from shared.auth.roles import ROLE_ADMIN, ROLE_USER

    session = _get_session()
    try:
        user = _fetch_user(session, email)
        if user is None:
            print(f"ERROR: no user with email {email!r}", file=sys.stderr)
            return 2
        if user.tenant_id is not None:
            print(
                f"ERROR: user {email!r} is a tenant user (tenant_id="
                f"{user.tenant_id}); admin role is reserved for "
                f"deployment operators.",
                file=sys.stderr,
            )
            return 2
        if user.role == ROLE_ADMIN:
            print(f"OK: user {email!r} is already an admin.")
            return 0
        user.role = ROLE_ADMIN
        session.commit()
        print(f"OK: promoted {email!r} to admin.")
        return 0
    finally:
        session.close()


def demote(email: str) -> int:
    from shared.auth.roles import ROLE_ADMIN, ROLE_USER

    session = _get_session()
    try:
        user = _fetch_user(session, email)
        if user is None:
            print(f"ERROR: no user with email {email!r}", file=sys.stderr)
            return 2
        if user.role != ROLE_ADMIN:
            print(f"OK: user {email!r} is not an admin (role={user.role!r}).")
            return 0
        # Sanity: don't let the operator demote the last admin —
        # they'd lock themselves out of /system-settings.
        from shared.database.models.auth import User
        remaining = (
            session.query(User)
            .filter(User.role == ROLE_ADMIN, User.id != user.id)
            .count()
        )
        if remaining == 0:
            print(
                f"ERROR: refusing to demote {email!r} — they're the "
                f"only admin. Promote another user first.",
                file=sys.stderr,
            )
            return 2
        user.role = ROLE_USER
        session.commit()
        print(f"OK: demoted {email!r} to user.")
        return 0
    finally:
        session.close()


def list_users() -> int:
    from shared.database.models.auth import User
    from shared.auth.roles import ROLE_ADMIN

    session = _get_session()
    try:
        rows = session.query(User).order_by(User.id).all()
        if not rows:
            print("(no users)")
            return 0
        # Column widths chosen to fit a typical email + role label.
        print(f"{'ID':>4}  {'ROLE':<6}  {'TENANT':<7}  EMAIL")
        for u in rows:
            tenant_marker = "tenant" if u.tenant_id is not None else "-"
            print(f"{u.id:>4}  {u.role:<6}  {tenant_marker:<7}  {u.email}")
        admin_count = sum(1 for u in rows if u.role == ROLE_ADMIN)
        print(f"\n{admin_count} admin(s), {len(rows)} total.")
        return 0
    finally:
        session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("promote", help="Promote a user to admin")
    p.add_argument("--email", required=True)

    p = sub.add_parser("demote", help="Demote an admin back to user")
    p.add_argument("--email", required=True)

    sub.add_parser("list", help="List all users with their roles")

    args = parser.parse_args()
    if args.cmd == "promote":
        return promote(args.email)
    if args.cmd == "demote":
        return demote(args.email)
    if args.cmd == "list":
        return list_users()
    parser.error(f"unknown command {args.cmd!r}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
