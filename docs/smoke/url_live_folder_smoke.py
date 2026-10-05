#!/usr/bin/env python3
"""End-to-end smoke for the URL-sourced live-folder feature (ADR-052).

Drives the ADR-052 "test case" against a real deployment:

  1. POST /create-live-url-dataset against a small public git repo.
  2. Poll GET /dataset/{id} until status='complete'.
  3. GET /dataset/{id}/source and assert sync metadata populated.
  4. POST /dataset/{id}/sync-now and assert it gets queued.
  5. Print the human-facing /app/dataset/<slug> URL.

Usage (git, the default):

    python docs/smoke/url_live_folder_smoke.py \\
        --api-url https://your-deploy/api \\
        --api-key lk_live_xxxxxxxx...

    # Defaults the source to this repository so the "living map of
    # this repo" use case is exercised directly. Override with --repo
    # to test a different one.

Usage (Google Drive, ADR-060):

    python docs/smoke/url_live_folder_smoke.py \\
        --api-url https://your-deploy/api \\
        --api-key lk_live_xxxxxxxx... \\
        --source gdrive \\
        --folder-url 'https://drive.google.com/drive/folders/<id>' \\
        --gdrive-refresh-token "$GDRIVE_REFRESH_TOKEN" \\
        --export-native

    # gdrive auth is per-user OAuth, which can't be done headlessly.
    # Obtain a drive.readonly refresh token out-of-band — either click
    # "Connect Google Drive" in the upload modal and copy the token the
    # callback posts, or use the Google OAuth Playground with the same
    # client id/secret — and pass it via --gdrive-refresh-token (or the
    # GDRIVE_REFRESH_TOKEN env var). The deployment must have the
    # GOOGLE_OAUTH_* env vars set (the token is minted against them).

The script is read-only against the dataset it creates other than its
own resync trigger. Re-runs create a fresh dataset each time — keeps
state isolated for repeatable smoke runs. Add --cleanup to delete the
dataset at the end (default: keep it so you can inspect the map).

Exit codes: 0 success, non-zero on any unexpected response. Designed
to be CI-runnable.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

import urllib.error
import urllib.request


def _request(method: str, url: str, *, api_key: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {api_key}")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            payload = json.loads(resp.read().decode("utf-8") or "{}")
            return resp.status, payload
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        try:
            detail = json.loads(detail)
        except Exception:
            pass
        return e.code, {"error": detail}


def _fail(step: str, detail: Any) -> None:
    print(f"\nFAIL at {step}:\n  {detail}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api-url", required=True, help='Public FastAPI root, e.g. "https://deploy.example.com/api"')
    parser.add_argument("--api-key", required=True, help='Personal API key (lk_live_…). Mint via the device flow or /account.')
    parser.add_argument("--source", choices=["git", "gdrive"], default="git", help="Live source type to exercise (default: git)")
    parser.add_argument("--repo", default="https://github.com/mitmedialab/latent-lab.git", help="[git] Repo URL to follow (default: this repository)")
    parser.add_argument("--ref", default="main", help="[git] Branch / ref to track (default: main)")
    parser.add_argument("--folder-url", default=None, help="[gdrive] Google Drive folder share URL")
    parser.add_argument("--gdrive-refresh-token", default=None, help="[gdrive] drive.readonly refresh token (or set GDRIVE_REFRESH_TOKEN)")
    parser.add_argument("--export-native", action="store_true", help="[gdrive] export Google Docs/Sheets/Slides")
    parser.add_argument("--timeout", type=int, default=900, help="Max seconds to wait for initial processing (default: 900)")
    parser.add_argument("--cleanup", action="store_true", help="DELETE the dataset after the smoke run")
    args = parser.parse_args()

    api = args.api_url.rstrip("/")
    auth = {"api_key": args.api_key}

    # --- 1. Create the live URL dataset ----------------------------------
    print(f"[1/5] POST {api}/create-live-url-dataset (source={args.source})")
    if args.source == "gdrive":
        if not args.folder_url:
            _fail("args", "--folder-url is required for --source gdrive")
        refresh = args.gdrive_refresh_token or os.environ.get("GDRIVE_REFRESH_TOKEN")
        if not refresh:
            _fail("args", "gdrive needs a refresh token via --gdrive-refresh-token or $GDRIVE_REFRESH_TOKEN")
        body = {
            "name": f"smoke-gdrive-{int(time.time())}",
            "description": "ADR-060 gdrive smoke run",
            "source_type": "gdrive",
            "source_url": args.folder_url,
            "source_ref": "main",  # unused by gdrive; endpoint requires a value
            "auth_token": refresh,
            "sync_interval_seconds": 300,
            "public": False,
        }
        if args.export_native:
            body["settings"] = {"gdrive_export_native": True}
    else:
        body = {
            "name": f"smoke-{int(time.time())}",
            "description": "ADR-052 smoke run",
            "source_type": "git",
            "source_url": args.repo,
            "source_ref": args.ref,
            "sync_interval_seconds": 300,
            "public": False,
        }
    code, resp = _request("POST", f"{api}/create-live-url-dataset", body=body, **auth)
    if code != 200 or "dataset_id" not in resp:
        _fail("create", {"status": code, "response": resp})
    dataset_id = resp["dataset_id"]
    slug = resp["slug"]
    has_webhook = "webhook_secret" in resp
    print(f"      dataset_id={dataset_id} slug={slug!r} webhook={'yes' if has_webhook else 'no'}")

    # --- 2. Poll until processing completes ------------------------------
    print(f"[2/5] poll GET {api}/dataset/{dataset_id} (max {args.timeout}s)")
    deadline = time.monotonic() + args.timeout
    status = None
    while time.monotonic() < deadline:
        code, ds = _request("GET", f"{api}/dataset/{dataset_id}", **auth)
        if code != 200:
            _fail("poll", {"status": code, "response": ds})
        new_status = ds.get("status")
        if new_status != status:
            print(f"      status: {new_status}")
            status = new_status
        if status == "complete":
            break
        if status == "error":
            _fail("poll", {"status": "error", "dataset": ds})
        time.sleep(5)
    else:
        _fail("poll", f"timed out after {args.timeout}s; last status={status!r}")

    # --- 3. Source metadata populated ------------------------------------
    print(f"[3/5] GET {api}/dataset/{dataset_id}/source")
    code, src = _request("GET", f"{api}/dataset/{dataset_id}/source", **auth)
    if code != 200:
        _fail("source", {"status": code, "response": src})
    if src.get("source_type") != args.source or not src.get("source_url"):
        _fail("source", {"missing fields": src})
    if not src.get("last_synced_at") or not src.get("last_synced_sha"):
        _fail("source", {"expected last_synced_* populated": src})
    print(f"      last_synced_sha={src['last_synced_sha'][:12]} at {src['last_synced_at']}")
    if has_webhook and not src.get("webhook_path"):
        _fail("source", {"webhook_path missing on adapter that supports webhooks": src})

    # --- 4. Force resync queues a tick -----------------------------------
    print(f"[4/5] POST {api}/dataset/{dataset_id}/sync-now")
    code, sync = _request("POST", f"{api}/dataset/{dataset_id}/sync-now", **auth)
    if code != 200:
        _fail("sync-now", {"status": code, "response": sync})
    if sync.get("status") != "queued":
        _fail("sync-now", {"unexpected status": sync})
    print(f"      dispatched={sync.get('dispatched')} last_synced_at={sync.get('last_synced_at')}")

    # --- 5. Print the human URL ------------------------------------------
    # `api` includes the /api suffix; strip it for the public origin.
    public_origin = api[:-4] if api.endswith("/api") else api
    print(f"[5/5] map URL: {public_origin}/app/dataset/{slug}")

    # Optional cleanup.
    if args.cleanup:
        code, _ = _request("DELETE", f"{api}/dataset/{dataset_id}", **auth)
        print(f"      DELETE /dataset/{dataset_id} → {code}")

    print("\nOK — all steps green.")


if __name__ == "__main__":
    main()
