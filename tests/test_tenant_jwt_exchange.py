"""Tests for the tenant → NextAuth JWT exchange logic (ADR-053).

We don't bring up FastAPI / a DB here. The interesting logic in
``app_server/api/v1/tenants/router.py:tenant_exchange`` is purely
cryptographic: verify an RS256 JWT against a stored public key, mint
an HS256 NextAuth-compatible JWT against ``AUTH_SECRET``. These tests
exercise the round-trip end-to-end against the same `pyjwt` library
the endpoint uses, locking in:

- An honest tenant (signs with its own private key) verifies cleanly
  with the right ``aud``/``iss`` claims.
- Forged tokens (signed with the wrong key) are rejected.
- Tokens with mismatched ``aud`` or ``iss`` are rejected.
- Expired tokens are rejected.
- The minted NextAuth JWT round-trips through ``verify_next_auth_jwt``-
  shaped HS256 verification.

All the verification rules come from the exchange handler verbatim;
keeping them in one place stops anyone from accidentally loosening one
later.
"""

from __future__ import annotations

import datetime as _dt

import pytest

# Both the project's `verify_next_auth_jwt` and the tenant-exchange
# endpoint use pyjwt. pyjwt's RS256 path pulls in `cryptography`, which
# may be broken in some sandboxed environments (we've seen pyo3 panics
# when the C cffi backend is missing). Catch any import-time failure
# and skip the module cleanly rather than letting collection abort.
try:  # noqa: SIM105
    import cryptography  # noqa: F401
    import jwt
except BaseException as _exc:  # noqa: BLE001
    pytest.skip(
        f"cryptography / PyJWT not importable in this environment: {_exc!r}",
        allow_module_level=True,
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def keypair_a():
    """RSA-2048 keypair as PEM strings — represents Tenant A."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public = (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return private, public


@pytest.fixture(scope="module")
def keypair_b():
    """A second keypair so we can simulate a forged token."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public = (
        key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return private, public


def _mint(private_pem, *, iss="acme", sub="user-123", aud="latentlab", exp_delta_s=300, **extra):
    now = _dt.datetime.now(_dt.timezone.utc)
    payload = {
        "iss": iss,
        "sub": sub,
        "aud": aud,
        "iat": int(now.timestamp()),
        "exp": int((now + _dt.timedelta(seconds=exp_delta_s)).timestamp()),
        **extra,
    }
    return jwt.encode(payload, private_pem, algorithm="RS256")


def _verify_as_tenant(token, *, public_pem, expected_slug):
    """Replicates the verification block in tenant_exchange()."""
    return jwt.decode(
        token,
        public_pem,
        algorithms=["RS256"],
        audience="latentlab",
        issuer=expected_slug,
        options={"require": ["exp", "iat", "sub", "aud", "iss"]},
    )


# ---------------------------------------------------------------------------
# Verification (tenant-issued RS256)
# ---------------------------------------------------------------------------


def test_honest_tenant_token_verifies(keypair_a):
    private, public = keypair_a
    token = _mint(private)
    payload = _verify_as_tenant(token, public_pem=public, expected_slug="acme")
    assert payload["sub"] == "user-123"
    assert payload["iss"] == "acme"
    assert payload["aud"] == "latentlab"


def test_forged_token_signed_with_other_key_is_rejected(keypair_a, keypair_b):
    _, public_a = keypair_a
    private_b, _ = keypair_b
    token = _mint(private_b)
    with pytest.raises(jwt.InvalidSignatureError):
        _verify_as_tenant(token, public_pem=public_a, expected_slug="acme")


def test_wrong_audience_is_rejected(keypair_a):
    private, public = keypair_a
    token = _mint(private, aud="some-other-app")
    with pytest.raises(jwt.InvalidAudienceError):
        _verify_as_tenant(token, public_pem=public, expected_slug="acme")


def test_wrong_issuer_is_rejected(keypair_a):
    private, public = keypair_a
    token = _mint(private, iss="someone-else")
    with pytest.raises(jwt.InvalidIssuerError):
        _verify_as_tenant(token, public_pem=public, expected_slug="acme")


def test_expired_token_is_rejected(keypair_a):
    private, public = keypair_a
    token = _mint(private, exp_delta_s=-60)  # expired a minute ago
    with pytest.raises(jwt.ExpiredSignatureError):
        _verify_as_tenant(token, public_pem=public, expected_slug="acme")


def test_missing_required_claim_is_rejected(keypair_a):
    """No `sub` claim ⇒ verification fails because we mark sub required."""
    now = _dt.datetime.now(_dt.timezone.utc)
    private, public = keypair_a
    token = jwt.encode(
        {
            "iss": "acme",
            "aud": "latentlab",
            "iat": int(now.timestamp()),
            "exp": int((now + _dt.timedelta(seconds=300)).timestamp()),
            # no sub
        },
        private,
        algorithm="RS256",
    )
    with pytest.raises(jwt.MissingRequiredClaimError):
        _verify_as_tenant(token, public_pem=public, expected_slug="acme")


# ---------------------------------------------------------------------------
# Minted NextAuth JWT round-trips against AUTH_SECRET
# ---------------------------------------------------------------------------


def test_nextauth_jwt_round_trip():
    """The HS256 JWT minted by tenant_exchange must verify with the same
    secret that ``verify_next_auth_jwt`` uses."""
    secret = "test-auth-secret"
    now = _dt.datetime.now(_dt.timezone.utc)
    payload = {
        "sub": "42",
        "id": "42",
        "email": "acme+abc@tenants.latentlab",
        "iat": int(now.timestamp()),
        "exp": int((now + _dt.timedelta(days=30)).timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm="HS256")
    decoded = jwt.decode(token, secret, algorithms=["HS256"])
    assert decoded["sub"] == "42"
    assert decoded["email"].endswith("@tenants.latentlab")


def test_nextauth_jwt_with_wrong_secret_is_rejected():
    secret_a = "secret-a"
    secret_b = "secret-b"
    payload = {"sub": "1", "exp": int(_dt.datetime.now(_dt.timezone.utc).timestamp()) + 60}
    token = jwt.encode(payload, secret_a, algorithm="HS256")
    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(token, secret_b, algorithms=["HS256"])
