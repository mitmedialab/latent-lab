"""Prepare the deployment's bucket on a self-hosted S3-compatible store.

Every self-hosted stack (Docker and the desktop app) runs its own S3-compatible
object store — Versity Gateway, bundled and started by the deployment — and the
services expect one bucket (``STORAGE_NAME``) that only they can read, list or
write, with the root credentials. Nothing in the bucket is reachable by plain
URL: browsers get a dataset's tiles, atlases and uploaded files from the app
server, which checks the dataset's access rules first (ADR-083). This module
creates that bucket and makes sure it is private: a bucket a previous release
left with the anonymous-read policy of ADR-076 has that policy removed on the
next start. It is idempotent, so every service calls it at start-up and
``python -m shared.storage.bootstrap`` runs it by hand (the migration runbook).

Cloud deployments (``OBJECT_STORAGE_TYPE=gcp``) manage their bucket themselves
— it must not grant ``allUsers`` anything (see the deployment runbook); for
them this is a no-op.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from ..utils.logging import get_logger
from .connector import get_bucket_name, get_connector, get_storage_type

logger = get_logger()

# Storage types served by the bundled S3 store (``minio`` is the historical
# value every template carries; ``s3`` is accepted as a synonym).
SELF_HOSTED_TYPES = ("minio", "s3")

WAIT_ENV = "LATENTLAB_OBJECT_STORE_WAIT"

# What the S3 API answers when a bucket carries no policy at all — the state
# this module leaves every bucket in.
NO_POLICY_CODES = ("NoSuchBucketPolicy",)


def _is_wildcard_principal(principal) -> bool:
    """``Principal: "*"`` in any of the spellings S3 accepts."""
    if principal == "*":
        return True
    if isinstance(principal, dict):
        return any(_is_wildcard_principal(v) for v in principal.values())
    if isinstance(principal, (list, tuple)):
        return any(_is_wildcard_principal(v) for v in principal)
    return False


def anonymous_statements(policy) -> list:
    """The statements of a bucket policy that grant ANY action to anyone
    (``Effect: Allow`` with a wildcard principal) — what made the bucket's
    objects readable by plain URL before ADR-083."""
    if not isinstance(policy, dict):
        return []
    statements = policy.get("Statement") or []
    if isinstance(statements, dict):
        statements = [statements]
    return [
        s for s in statements
        if isinstance(s, dict)
        and str(s.get("Effect", "")).lower() == "allow"
        and _is_wildcard_principal(s.get("Principal"))
    ]


def grants_anonymous_access(policy) -> bool:
    return bool(anonymous_statements(policy))


def is_self_hosted() -> bool:
    return get_storage_type() in SELF_HOSTED_TYPES


def _current_policy(client, bucket: str):
    """The bucket's policy as a dict, or None when it has none."""
    try:
        raw = client.get_bucket_policy(bucket)
    except Exception as exc:  # noqa: BLE001 — the SDK's S3Error carries .code
        if getattr(exc, "code", None) in NO_POLICY_CODES:
            return None
        raise
    if not raw:
        return None
    return json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw


def _make_private(client, bucket: str) -> bool:
    """Remove a policy that grants anonymous access. Returns True when one
    was removed. A policy that grants nobody anonymous access (an operator's
    own) is left alone."""
    policy = _current_policy(client, bucket)
    if policy is None or not grants_anonymous_access(policy):
        return False
    client.delete_bucket_policy(bucket)
    logger.warning(
        f"Removed the anonymous-access policy from bucket {bucket!r}: objects are "
        "served by the app server under each dataset's access rules (ADR-083)"
    )
    return True


def _prepare(client, bucket: str) -> None:
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
        logger.info(f"Created bucket {bucket!r}")
    _make_private(client, bucket)


def ensure_bucket(wait_seconds: float | None = None) -> bool:
    """Create ``STORAGE_NAME`` and make sure nobody can read it anonymously.

    ``wait_seconds`` (default: ``LATENTLAB_OBJECT_STORE_WAIT``, else 0) is how
    long to keep retrying while the store is still coming up. With a wait, a
    store that never answers raises — the deployment declared the dependency.
    Without one, a single failed attempt is logged and ``False`` returned, so
    an import-time or test-time call never blocks.
    """
    if not is_self_hosted():
        return True
    if wait_seconds is None:
        try:
            wait_seconds = float(os.environ.get(WAIT_ENV, "0") or 0)
        except ValueError:
            wait_seconds = 0.0

    bucket = get_bucket_name()
    client = get_connector().get_storage_client()
    deadline = time.monotonic() + wait_seconds
    attempt = 0
    while True:
        attempt += 1
        try:
            _prepare(client, bucket)
            logger.info(f"Object store ready: bucket {bucket!r}, private (no anonymous access)")
            return True
        except Exception as exc:  # noqa: BLE001 — any transport or S3 error
            if time.monotonic() >= deadline:
                if wait_seconds > 0:
                    raise RuntimeError(
                        f"Object store at {os.environ.get('STORAGE_HOST')!r} not ready "
                        f"after {wait_seconds:g}s ({attempt} attempts): {exc}"
                    ) from exc
                logger.error(
                    f"Could not prepare bucket {bucket!r} on "
                    f"{os.environ.get('STORAGE_HOST')!r}: {exc} "
                    f"(set {WAIT_ENV} to wait for the store)"
                )
                return False
            time.sleep(min(2.0, max(0.2, deadline - time.monotonic())))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--wait", type=float, default=None,
        help=f"seconds to keep retrying while the store starts (default: ${WAIT_ENV} or 0)",
    )
    args = parser.parse_args(argv)
    if not is_self_hosted():
        print(f"OBJECT_STORAGE_TYPE={get_storage_type()!r}: nothing to do")
        return 0
    return 0 if ensure_bucket(args.wait) else 1


if __name__ == "__main__":
    sys.exit(main())
