"""CLI for tenant lifecycle (ADR-053).

Usage:
    python scripts/manage_tenants.py create --name "Acme" [--slug acme]
                                            [--allowed-frame-origins "https://partner.example.com"]
    python scripts/manage_tenants.py rotate-keys --slug acme
    python scripts/manage_tenants.py list

`create` and `rotate-keys` print the *private* RSA key + HMAC secret to
stdout exactly once. The operator copies them into the tenant's
secret store; LatentLab never persists either secret in plaintext
beyond the DB.

Run inside the db-init container. The Makefile target wraps this and
selects the right compose file:

    make tenant create name="Acme"           # local-storage dev DB
    make tenant create name="Acme" cloud=1   # Cloud SQL on docker-compose.cloud.yaml

If invoking docker compose directly, point at the cloud compose file
on a cloud deploy or you'll spin up the local Postgres container:

    docker compose -f docker-compose.cloud.yaml run --rm db-init \\
        python scripts/manage_tenants.py create --name Acme
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from typing import Optional


def _make_keypair() -> tuple[str, str]:
    """Generate a 2048-bit RSA keypair, return (private_pem, public_pem)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return private_pem, public_pem


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not s:
        raise ValueError("name cannot be slugified to a non-empty value")
    return s


def cmd_create(args: argparse.Namespace) -> int:
    from shared.database import get_database
    from shared.database.models.auth import Tenant

    slug = args.slug or _slugify(args.name)

    private_pem, public_pem = _make_keypair()
    hmac_secret = secrets.token_hex(32)  # 256 bits

    # ADR-057: encrypt the HMAC secret before persisting. The
    # plaintext printed to the operator below is what the tenant
    # signs with; the DB stores the ciphertext.
    from shared.auth.crypto import encrypt
    stored_hmac = encrypt(hmac_secret)

    with next(get_database()) as session:
        existing = session.query(Tenant).filter(Tenant.slug == slug).first()
        if existing:
            print(f"error: tenant with slug {slug!r} already exists", file=sys.stderr)
            return 2

        tenant = Tenant(
            slug=slug,
            name=args.name,
            hmac_secret=stored_hmac,
            jwt_public_key=public_pem,
            allowed_frame_origins=args.allowed_frame_origins,
        )
        session.add(tenant)
        session.commit()

    print("=" * 78)
    print(f"Tenant created: {args.name!r} (id={tenant.id}, slug={slug})")
    print("=" * 78)
    print()
    print("HMAC SECRET (sign push requests with this):")
    print(f"  {hmac_secret}")
    print()
    print("RS256 PRIVATE KEY (sign iframe-SSO JWTs with this; LatentLab does not")
    print("store it):")
    print()
    print(private_pem.rstrip())
    print()
    print(
        "Both values are shown ONCE. Store them in the tenant's secret manager "
        "before closing this terminal. Use `rotate-keys --slug "
        f"{slug}` to mint new ones."
    )
    return 0


def cmd_rotate(args: argparse.Namespace) -> int:
    from shared.database import get_database
    from shared.database.models.auth import Tenant

    private_pem, public_pem = _make_keypair()
    hmac_secret = secrets.token_hex(32)

    # ADR-057: encrypt new HMAC secret before persisting; the plaintext
    # below is what the tenant signs with after rotation.
    from shared.auth.crypto import encrypt
    stored_hmac = encrypt(hmac_secret)

    with next(get_database()) as session:
        tenant = session.query(Tenant).filter(Tenant.slug == args.slug).first()
        if not tenant:
            print(f"error: no tenant with slug {args.slug!r}", file=sys.stderr)
            return 2
        tenant.hmac_secret = stored_hmac
        tenant.jwt_public_key = public_pem
        session.commit()

    print(f"Rotated keys for tenant {args.slug!r} (id={tenant.id}).")
    print()
    print("NEW HMAC SECRET:")
    print(f"  {hmac_secret}")
    print()
    print("NEW RS256 PRIVATE KEY:")
    print(private_pem.rstrip())
    return 0


def cmd_list(_: argparse.Namespace) -> int:
    from shared.database import get_database
    from shared.database.models.auth import Tenant

    with next(get_database()) as session:
        tenants = session.query(Tenant).order_by(Tenant.id).all()

    if not tenants:
        print("(no tenants)")
        return 0
    print(f"{'id':<4} {'slug':<24} {'name':<40} created")
    for t in tenants:
        print(f"{t.id:<4} {t.slug:<24} {t.name:<40} {t.created_at}")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="manage_tenants")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="Provision a new tenant")
    p_create.add_argument("--name", required=True)
    p_create.add_argument("--slug")
    p_create.add_argument(
        "--allowed-frame-origins",
        help=(
            "Space-separated origin allowlist for the iframe CSP. "
            "Tenants may also have this enforced via the EMBED_FRAME_ANCESTORS "
            "env var globally; this column is reserved for future per-tenant "
            "enforcement."
        ),
    )
    p_create.set_defaults(func=cmd_create)

    p_rotate = sub.add_parser(
        "rotate-keys",
        help="Generate fresh HMAC secret + RS256 keypair for an existing tenant",
    )
    p_rotate.add_argument("--slug", required=True)
    p_rotate.set_defaults(func=cmd_rotate)

    p_list = sub.add_parser("list", help="List all tenants")
    p_list.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
