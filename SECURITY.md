# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately, by either route:

- **GitHub private vulnerability reporting** — on this repository, open the
  *Security* tab and choose *Report a vulnerability*.
- **Email** — **viral-grads@media.mit.edu**

Include what you found, how to reproduce it, the affected version or commit,
and the impact you expect. If you have a fix in mind, say so, but please do
not send a public pull request for an unfixed vulnerability.

We aim to acknowledge a report within a few working days, and to tell you
whether we can reproduce it and what happens next. Please give us a
reasonable time to release a fix before disclosing the details publicly; we
will credit you in the release notes unless you prefer otherwise.

## Scope

In scope: the code in this repository — the app server, processing server,
generate worker, OCR parser service, web client, desktop app and the `latentlab`
Python package — in its default configuration.

Out of scope: vulnerabilities in third-party dependencies with no Latent
Lab-specific impact (report those upstream), and findings that depend on a
deployment's own misconfiguration.

## Things worth knowing when you deploy

These are design properties, not vulnerabilities, but they matter for a
safe deployment:

- **Set `LATENTLAB_ENCRYPTION_KEYS`.** Secrets at rest (provider API keys,
  tenant HMAC secrets, source tokens) are encrypted with it. Without it, a
  development fallback key that is public in this repository is used, and
  non-development deployments refuse to start: a deployment is
  non-development when `DB_LOCAL` is not `true` (cloud database) or when
  `LATENTLAB_ENV=production` is set, which the self-hosted production
  compose stacks do.
- **Set a strong `AUTH_SECRET`** (`openssl rand -hex 32`) and keep it identical
  in the app server and the client.
- **Never commit `.env` files or credentials.** The repository's `.gitignore`
  excludes them; keep it that way.
- **Uploaded content is sent to the AI provider you configure.** Use a local
  provider (Ollama) if the data must not leave the host.
- **Set `AUTH_SECRET` identically on the app server, the client and the
  processing server.** Besides signing sessions, it derives the
  service-to-service token the Next.js server presents to the app server's
  user-directory routes and the app server presents to the processing
  server's control routes (`shared/auth/internal_token.py`).
- **Register the first administrator before exposing the deployment.**
  `BOOTSTRAP_ADMIN_EMAIL` promotes whoever first signs up with that
  address.
- **Close self-registration when the deployment is not meant for the
  public:** `LATENTLAB_ALLOW_REGISTRATION=false`.
- **Publish only what browsers need.** The compose files bind PostgreSQL,
  the processing server's control API and the object store's port to
  `127.0.0.1`. Browsers never read the store: the bucket is private
  (ADR-083, `shared/storage/bootstrap.py` removes the anonymous-read policy an
  older release left) and the app server serves tiles, atlases and uploaded
  files under each dataset's access rules. On GCS, keep `allUsers` off the
  bucket.
- **Keep `pull_request` CI off self-hosted runners.** The workflows route
  fork pull requests to GitHub-hosted runners; keep that gate when editing
  `runs-on`.
