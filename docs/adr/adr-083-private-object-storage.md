# ADR-083: Private Object Storage — Stored Objects Served under the Dataset's Access Rules

**Status:** Accepted
**Date:** 2026-12-30
**Builds on:** ADR-014 (object storage abstraction), ADR-076 (Versity
Gateway as the self-hosted store), ADR-077 (admin-only publishing), the
2026-02 pre-publication hardening (read gates on the dataset routes, the
signed capability on private atlas URLs)

## Context

Every deployment keeps a dataset's derived and uploaded objects in one
bucket: `data/<slug>/converted_data.csv` (the dataset itself, every row),
`data/<slug>/content/<filename>` (the files of a folder upload),
`thumbnails/<slug>/<id>.png` and `thumbnails/<slug>/atlas_N.png` (a
rendering of every item), `reducers/reducer_<id>.pkl` and `v2/raw/<id>/…`.
Since the first MinIO stack, and unchanged by ADR-076, every object in that
bucket was readable by anyone who knew its key: `shared/storage/bootstrap.py`
granted anonymous `s3:GetObject` on `<bucket>/*` at every service start, and a
GCS deployment had to make its bucket world-readable to match. The reason was
one function, `generate_public_url`, which gave the browser plain
`http://<STORAGE_HOST>/<bucket>/<key>` (or `https://storage.googleapis.com/…`)
links to open.

By 2026 only one browser-facing object still used such a link: the `link` of
every object of a folder dataset (`data/<slug>/content/<filename>`), which the
selection panel renders as the title's `href` and which
`GET /dataset/{id}/content/{object_id}` redirected to. Tiles and atlases were
already app-server routes (`/dataset/{slug}/thumbnail/{id}.png`,
`/dataset/{slug}/atlas/atlas_N.png`), the CSV, reducers and raw batches were
only ever read by the servers with credentials, and the thumbnail generator
read a folder dataset's files through the authenticated SDK by key. The
hardening pass before publication (PR #75) gated every API route that revealed
a slug, made slugs 50-bit random, and put a signed capability (`?sig=`) on a
private dataset's atlas URLs because deck.gl fetches them without cookies.
What it left open, and listed as a follow-up, was the bucket itself: anyone
holding a private dataset's slug — it is in every map URL, in shared links,
in logs — could download the CSV, every tile and every uploaded file straight
from the store, past every gate the API enforces.

Two designs were on the table:

1. Make the bucket private and serve every browser-visible object through the
   app server under the dataset's access rules.
2. Keep direct downloads but mint short-lived presigned URLs after the access
   check, and hand those to `<img>` tags and the atlas loader.

## Decision

**Option 1.** Nothing in the bucket is readable by plain URL; the app server
is the only reader a browser talks to, and it applies the dataset's access
rules first.

- **The bucket is private.** `shared/storage/bootstrap.py` creates
  `STORAGE_NAME` with no bucket policy and, on a bucket a previous release
  left with the anonymous-read policy, removes that policy at the next start
  (one WARNING line) — the upgrade needs no manual step. A policy that grants
  nobody anonymous access (an operator's own) is left alone;
  `grants_anonymous_access` recognises `Principal: "*"` in every spelling. A
  GCS bucket is the operator's: it must carry no `allUsers` /
  `allAuthenticatedUsers` binding (the deployment runbook says so), and
  nothing in the code assumes it does any more. `generate_public_url` is
  gone; the live suite asserts that an object's URL answers 403 anonymously
  while the SDK still reads it.
- **A stored file is linked by an app-server path.** The legacy ingest writes
  `object.link = /dataset/<slug>/files/<filename>` (percent-encoded name) for a
  folder dataset's files, and `GET /dataset/{slug}/files/{filename}` serves
  `data/<slug>/content/<filename>` under the same gate as the tiles
  (`_require_thumbnail_access`: public datasets to anyone, private ones to the
  owner, an admin, a personal API key, or the signed `?sig=` capability the
  gated `/atlas` route hands out). The link is same-site with the map in
  every stack (same origin behind the proxy; `localhost` ports in dev and the
  desktop app), so the session cookie travels with a top-level navigation, an
  `<iframe>` or an `<img>` without any change to how the client authenticates.
  `shared/storage/content_links.py` is the one module that knows the path,
  the legacy URL shape and the storage key behind both.
- **Existing links are rewritten.** Migration `c8d9e0f1a2b3` rewrites every
  `object.link` that is a URL into the bucket for the object's OWN dataset
  (joined on `dataset.slug`; any host, self-hosted or GCS) to the API path, in
  id-ordered batches of plain SQL. As a safety net, `GET /object/{id}`, the
  legacy QA `sources` and the chat agent's citations normalise a legacy link
  on its way out (`normalize_object_link`), so a deployment that has not
  migrated yet still opens its files.
- **`GET /dataset/{id}/content/{object_id}`** (the document overlay) serves a
  link that names one of the dataset's own stored files — either shape — from
  storage; a link into the bucket for some other dataset's file is data, not
  a file this dataset may serve (404), and only a genuinely external
  `http(s)` link is redirected. A bare storage key in a link is honoured only
  under the dataset's own `data/<slug>/content/` prefix.
- **Served uploads are inert.** The files now come from the app server's own
  origin (behind the proxy, the site's origin), so only types a browser
  renders without running anything are sent inline — PDF, plain text, CSV,
  Markdown, raster images, audio and video; HTML, SVG, XML and every unknown
  type come down as attachments, and every response carries
  `X-Content-Type-Options: nosniff`. `Cache-Control` is `private` for a
  private dataset's files and `public` for a public one's.
- **The client** resolves the path against the API base
  (`utils/safeHref.ts`: `datasetFileHref` / `datasetLinkHref`), ahead of the
  desktop app's local-file check — a path that starts with `/dataset/` names
  a file on the server, not on the Mac — and `openExternalLink` opens the
  resolved URL. `safeHref` itself is unchanged: only `http(s)` (and `file:`
  on the desktop) are links; the server-written path is the one relative link
  it is taught.
- **`scripts/transfer_dataset.py`** re-slugs stored-file paths
  (`/dataset/<src>/files/…` → `/dataset/<target>/files/…`) and rewrites a
  legacy bucket URL of the source dataset to the path on the target, where no
  bucket is readable by URL either.
- **The processing server and the Generate worker** read and write with the
  root credentials and are unaffected; the thumbnail generator already read
  folder files by storage key. The desktop app's store stays bound to
  `127.0.0.1`, and the Docker stacks now publish port 9000 on `127.0.0.1`
  only, like PostgreSQL: with no browser reading from the store, the one
  reason it was published on every interface is gone (the host-side tools —
  `scripts/transfer_dataset.py`, `scripts/migrate-object-store.py`, the live
  test — connect through `localhost`).

## Alternatives considered

- **Presigned URLs (option 2).** Rejected. On Docker `STORAGE_HOST` is the
  compose service name (`object-store:9000`), which no browser resolves, so a
  presigned URL would need the store published and proxied under a public
  host; on GCS signing needs a private key (`GOOGLE_APPLICATION_CREDENTIALS_JSON`
  has one, Application Default Credentials on a GCE host do not) or the IAM
  `signBlob` call per URL; a stored `object.link` would have to be minted
  afresh in every response that carries it, and every client that caches a
  link would hold an expiring one. Worst, the bucket policy would still be the
  only thing between a leaked or guessed key and the data, where option 1
  makes the store fail closed. The cost of option 1 — the bytes of a PDF or
  tile pass through the app server — is what the atlas and thumbnail routes
  already paid.
- **Keep anonymous reads and rely on unguessable slugs.** The status quo after
  PR #75. Rejected: a slug is visible to everyone a map URL is shared with,
  and `converted_data.csv` under it is the entire dataset.
- **Serving the files by object id only** (the existing
  `/dataset/{id}/content/{object_id}`). Rejected as the stored link: the ingest
  writes links before objects have ids, and the link must be one string that
  survives `/object/{id}`, the CSV export and the transfer script. The
  by-object-id route stays for the overlay.

## Consequences

- A private dataset's CSV, tiles, atlases and uploaded files are not
  retrievable without the dataset's access: anonymously they answer 403 at the
  store and 401 at the API; a stranger's session gets 403. Public datasets
  still render anonymously — their tiles, atlases and files pass the same
  gate with no session.
- **Upgrading.** The first start of any service after this release removes the
  anonymous-read policy from the bucket (self-hosted) and `alembic upgrade
  head` rewrites the stored links; nothing is re-ingested and no object is
  moved. A GCS operator removes the `allUsers` binding by hand, once. Until
  the migration has run, old links still open through the exit-point
  normalisation.
- The list view and the CSV export show a folder dataset's `link` as the
  relative API path; an SDK or MCP caller downloads such a file by prefixing
  the deployment's API base and sending its key as `Authorization: Bearer`.
- `STORAGE_HOST` never has to be reachable from a browser again, so the
  compose stacks bind 9000 to loopback; a deployment that depended on reading
  the store from another host sets its own binding.
- A folder dataset ingested before this change keeps its links until the
  migration runs; nothing is reprocessed.
- Tests: `tests/test_storage_bootstrap.py` (private bucket, policy removal,
  an operator's own policy kept), `tests/test_object_store_live.py` (a real
  Versity Gateway: anonymous GET / listing / PUT all 403, a bucket left public
  made private again), `tests/test_content_links.py` (both link shapes, the
  normaliser, the migration pinned to the shared helper), the stored-content
  section of `tests/test_app_server_security_fixes.py` (the file route's
  access matrix and capability, inline vs attachment, `/object/{id}` and the
  content route over both link shapes), `tests/test_transfer_dataset.py`
  (re-slugging, legacy rewrite), `client/src/utils/__tests__/safeHref.test.ts`.
  The viewer parity suites (`tests/test_v2_viewer_parity.py`,
  `tests/test_redesign_p2_doors.py`) run unchanged on pgvector Postgres.
