#!/usr/bin/env python3
"""Copy every object of a bucket from one S3-compatible store to another.

Written for the move from MinIO to Versity Gateway (docs/deployment-runbook.md
§6.3a), but it is plain S3 on both sides, so it moves a bucket between any
two endpoints the MinIO SDK can talk to. Objects are streamed one at a time
with their content type; an object the target already holds at the same size
is skipped, so the script can be re-run until the counts agree.

    pip install minio
    python scripts/migrate-object-store.py \\
        --source localhost:9900 --source-key minioadmin --source-secret minioadmin \\
        --target localhost:9000 --target-key minioadmin --target-secret minioadmin \\
        --bucket latent-lab-dataset-bucket
"""

from __future__ import annotations

import argparse
import sys

from minio import Minio
from minio.error import S3Error


def client(endpoint: str, key: str, secret: str, secure: bool) -> Minio:
    return Minio(endpoint, access_key=key, secret_key=secret, secure=secure)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", required=True, help="old store, host:port")
    ap.add_argument("--source-key", required=True)
    ap.add_argument("--source-secret", required=True)
    ap.add_argument("--source-ssl", action="store_true")
    ap.add_argument("--target", required=True, help="new store, host:port")
    ap.add_argument("--target-key", required=True)
    ap.add_argument("--target-secret", required=True)
    ap.add_argument("--target-ssl", action="store_true")
    ap.add_argument("--bucket", required=True, help="bucket name on both sides")
    ap.add_argument("--target-bucket", help="bucket name on the target, when different")
    ap.add_argument("--prefix", default="", help="copy only keys under this prefix")
    ap.add_argument("--dry-run", action="store_true", help="list what would be copied")
    args = ap.parse_args(argv)

    src = client(args.source, args.source_key, args.source_secret, args.source_ssl)
    dst = client(args.target, args.target_key, args.target_secret, args.target_ssl)
    target_bucket = args.target_bucket or args.bucket

    if not src.bucket_exists(args.bucket):
        print(f"source bucket {args.bucket!r} does not exist on {args.source}", file=sys.stderr)
        return 2
    if not dst.bucket_exists(target_bucket):
        if args.dry_run:
            print(f"would create bucket {target_bucket!r} on {args.target}")
        else:
            dst.make_bucket(target_bucket)
            print(f"created bucket {target_bucket!r} on {args.target}")

    copied = skipped = failed = 0
    for obj in src.list_objects(args.bucket, prefix=args.prefix, recursive=True):
        key = obj.object_name
        if key.endswith("/"):
            continue  # a "directory" marker; the POSIX backend materialises prefixes itself
        try:
            existing = dst.stat_object(target_bucket, key)
            if existing.size == obj.size:
                skipped += 1
                continue
        except S3Error as exc:
            if exc.code not in ("NoSuchKey", "NoSuchObject", "NotFound"):
                raise
        if args.dry_run:
            print(f"would copy {key} ({obj.size} bytes)")
            copied += 1
            continue
        response = None
        try:
            stat = src.stat_object(args.bucket, key)
            response = src.get_object(args.bucket, key)
            dst.put_object(
                target_bucket, key, response, obj.size,
                content_type=stat.content_type or "application/octet-stream",
            )
            copied += 1
            if copied % 100 == 0:
                print(f"  {copied} copied…")
        except Exception as exc:  # noqa: BLE001 — report and continue
            failed += 1
            print(f"FAILED {key}: {exc}", file=sys.stderr)
        finally:
            if response is not None:
                response.close()
                response.release_conn()

    verb = "would copy" if args.dry_run else "copied"
    print(f"{verb} {copied}, skipped {skipped} already present, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
