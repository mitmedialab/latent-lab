"""Prepare the deployment's bucket on a self-hosted S3-compatible store.

Every self-hosted stack (Docker and the desktop app) runs its own S3-compatible
object store — Versity Gateway, bundled and started by the deployment — and the
services expect one bucket (``STORAGE_NAME``) whose objects anyone can READ by
plain URL (``generate_public_url`` hands those links to browsers) but nobody can
list or write without the root credentials. This module creates that bucket and
sets that policy. It is idempotent, so every service calls it at start-up and
``python -m shared.storage.bootstrap`` runs it by hand (the migration runbook).

Cloud deployments (``OBJECT_STORAGE_TYPE=gcp``) manage their bucket themselves;
for them this is a no-op.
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


def public_read_policy(bucket: str) -> dict:
    """Anonymous GetObject on every key, nothing else — the equivalent of
    ``mc anonymous set download``. Listing and writing stay root-only."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": "*",
                "Action": ["s3:GetObject"],
                "Resource": [f"arn:aws:s3:::{bucket}/*"],
            }
        ],
    }


def is_self_hosted() -> bool:
    return get_storage_type() in SELF_HOSTED_TYPES


def _prepare(client, bucket: str) -> None:
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)
        logger.info(f"Created bucket {bucket!r}")
    client.set_bucket_policy(bucket, json.dumps(public_read_policy(bucket)))


def ensure_bucket(wait_seconds: float | None = None) -> bool:
    """Create ``STORAGE_NAME`` and apply the public-read policy.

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
            logger.info(f"Object store ready: bucket {bucket!r}, anonymous read on objects")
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
