# ADR-063: Forgot-password recovery across deployments

**Status:** Accepted
**Date:** 2026-07-14
**Builds on:** ADR-054 (personal API keys — auth resolver layering),
ADR-055 (agent-friendly access — `PUBLIC_BASE_URL` convention)

## Context

Credentials-based users had no self-serve way back into their account
after losing a password. The backend shipped placeholder endpoints
(`POST /v1/auth/password/reset-request`, `POST /v1/auth/password/reset`)
that were never wired to email and — worse — returned the reset token in
the API response body with a "Remove this in production" comment. The
tokens were 6-digit codes shared with the email-verification mechanism,
stored in plaintext, and the redeem endpoint never checked expiry. The
client had no "Forgot password?" affordance at all.

Deployments differ in what email infrastructure exists: the hosted
deployments have a SendGrid account (already used by the processing
server for "dataset ready" notifications), self-hosted deployments may
only have a campus SMTP relay, and local dev / the Electron desktop app
usually have nothing.

## Decision

### Token model

Reuse the `verification_tokens` table (no migration) but namespace
password-reset rows under `identifier = "password-reset:{email}"` so
they can never satisfy an email-verification lookup or vice versa.
Store only the SHA-256 hash of a `secrets.token_urlsafe(32)` token —
a leaked DB row or backup cannot be redeemed. Tokens live 1 hour, are
single-use, and creating a new one invalidates the previous (one active
token per email). Redeeming a token also deletes the user's DB-backed
sessions. Logic lives in `AuthService.create_password_reset_token` /
`verify_password_reset_token` / `reset_password_with_token`.

The identifier keeps the email's exact case: the same string round-trips
through the emailed link, and exact matching prevents a token minted for
one case-variant address from redeeming against a different user row.

### Endpoints

`POST /v1/auth/password/reset-request` always answers the same generic
message — for known, unknown, and throttled emails alike — and sends the
email from a FastAPI `BackgroundTasks` hook so response timing doesn't
leak account existence either. A process-local throttle caps deliveries
at 3 per email per 15 minutes. `POST /v1/auth/password/reset` takes
`{email, token, new_password}` (min length 8, matching signup), returns
a single undifferentiated 400 for any invalid/expired/reused token.

### Email delivery (the "across deployments" part)

New `shared/email_tasks/sender.py`, import-safe everywhere (requests +
stdlib only; the package root no longer re-exports the legacy
SendGrid-SDK module, which only the processing server installs):

1. `SENDGRID_API_KEY` set → SendGrid HTTP API v3 (plain `requests`).
2. else `SMTP_HOST` set → stdlib `smtplib`; `SMTP_PORT`, `SMTP_USER`,
   `SMTP_PASSWORD`, `SMTP_SECURITY` = `starttls` (default) | `ssl` |
   `none`.
3. else → not sent; the endpoint logs the reset link to the app-server
   log at WARNING. Local dev reads it via `make logs dev`; Electron is
   single-user, so the operator *is* the user. Deployments with a
   configured provider never log the link.

Sender identity: `EMAIL_FROM` / `EMAIL_FROM_NAME`. The link base URL
follows the ADR-055 convention: `PUBLIC_BASE_URL` → `NEXTAUTH_URL` →
`http://localhost:3000`, pointing at the Next.js client's
`/reset-password` page.

All compose profiles pass the email + `PUBLIC_BASE_URL` vars to the
app-server (dev profiles in `docker-compose.yaml`, base/prod overlays
via `docker-compose.base.yaml`, cloud in `docker-compose.cloud.yaml`);
every env template documents them. Electron forwards the whole runtime
`.env`, so the same knobs work there unchanged.

### Client

`/forgot-password` (email form → generic confirmation) and
`/reset-password` (reads `?token=&email=`, new password + confirm)
pages, plus "Forgot password?" links in the login modal and `/login`
page. Both new routes are public under the existing middleware rules.

## Alternatives considered

- **Dedicated `password_reset_tokens` table.** Cleaner relational
  model, but needs an Alembic migration in every deployment (including
  packaged Electron installs) for a feature the existing NextAuth-shaped
  table already accommodates. Not worth it.
- **NextAuth email provider.** Would put delivery in the Next.js
  server, but password truth lives in FastAPI/Postgres, and the client
  container currently has no DB or email access. Rejected to keep the
  auth flow server-side and provider-agnostic.
- **Returning the token in dev responses only.** Rejected — an
  env-dependent response shape is exactly the footgun the old stub had;
  logging on the server keeps the token out of HTTP responses entirely.

## Consequences

- Reset emails require an operator to set 1–2 env vars in production;
  until then users see the generic message and links land in logs.
- The throttle is per-process; multi-replica deployments multiply the
  cap by the replica count. Acceptable for the current scale; a shared
  store can slot into `_reset_request_allowed` later.
- OAuth-only accounts can set a password via the flow (email ownership
  is proven), gaining credentials login alongside OAuth — same policy
  as most providers.
- Tests: `tests/test_password_reset_flow.py` (endpoint-level, real
  router on SQLite) and `tests/test_email_sender.py` (provider chain).
