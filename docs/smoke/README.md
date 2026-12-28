# Smoke tests

End-to-end happy-path scripts that drive a real deployment over HTTP.
These intentionally don't live in `tests/` — pytest's lightweight test
suite is hermetic (no network, no DB), while these need a running
deployment + a personal API key.

## url_live_folder_smoke.py — ADR-052 "living map" test case

Drives the full URL-sourced live-folder happy path against a deploy:
create → wait for initial ingest → assert sync metadata → force resync.

```bash
export LATENTLAB_API_KEY=lk_live_...       # or: read -rs LATENTLAB_API_KEY && export LATENTLAB_API_KEY
python docs/smoke/url_live_folder_smoke.py \
    --api-url https://your-deploy/api \
    --api-key "$LATENTLAB_API_KEY"
```

The script reads its credentials from command-line arguments only (plus
`GDRIVE_REFRESH_TOKEN` for the Drive variant), so pass them from variables
rather than typing the values into the command: a literal key ends up in
your shell history, and arguments are visible to other users of the machine
while the script runs.

By default the script follows `mitmedialab/latent-lab#main`, so a
green run is the literal "living map of this repo" check described in
ADR-052. Override `--repo` / `--ref` to point at any other public git
URL. (A private repository would need its access token passed as the
dataset's `auth_token`, which the script has no option for; the server
reads no deployment-wide `GITHUB_TOKEN`.)

#### Google Drive variant (ADR-060)

The same script exercises the Google Drive source with `--source
gdrive`:

```bash
python docs/smoke/url_live_folder_smoke.py \
    --api-url https://your-deploy/api \
    --api-key "$LATENTLAB_API_KEY" \
    --source gdrive \
    --folder-url 'https://drive.google.com/drive/folders/<id>' \
    --gdrive-refresh-token "$GDRIVE_REFRESH_TOKEN" \
    --export-native    # optional: ingest native Docs/Sheets/Slides
```

Drive auth is per-user OAuth and can't be done headlessly, so the
refresh token must be obtained out-of-band and passed via
`--gdrive-refresh-token` (or the `GDRIVE_REFRESH_TOKEN` env var): click
**Connect Google Drive** in the upload modal and copy the token the
callback posts, or use the [Google OAuth Playground](https://developers.google.com/oauthplayground/)
with the deployment's OAuth client id/secret and the `drive.readonly`
scope. The deploy must have the `GOOGLE_OAUTH_*` env vars set. Steps
2–5 (poll → assert source metadata → force resync → print URL) are
identical to the git path.

Exit code is non-zero on the first failed step, with a short detail.

Re-runs create fresh datasets to avoid state contamination; pass
`--cleanup` to delete at the end.

### What it does not cover

- Webhook delivery (requires a public-facing deploy + a real push).
  Verify manually by configuring the webhook URL/secret printed at
  creation, pushing a commit, and watching `last_synced_sha` change.
- Tenant push (ADR-053). HMAC-signed backend-to-backend; covered by
  `tests/test_push_adapter.py` and a partner's own integration tests.
- The iframe SSO chrome suppression — manual browser check: POST to
  `/embed` with a valid `tenant_jwt`, confirm `/app` renders without
  login/upload tiles and shows the tenant badge.
