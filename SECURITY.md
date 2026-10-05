# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for a security problem.

Report it privately, by either route:

- **GitHub private vulnerability reporting** — on this repository, open the
  *Security* tab and choose *Report a vulnerability*.
- **Email** — **security@example.com** (placeholder — the maintainers will
  replace this address before the public release).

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
  non-development deployments refuse to start.
- **Set a strong `AUTH_SECRET`** (`openssl rand -hex 32`) and keep it identical
  in the app server and the client.
- **Never commit `.env` files or credentials.** The repository's `.gitignore`
  excludes them; keep it that way.
- **Uploaded content is sent to the AI provider you configure.** Use a local
  provider (Ollama) if the data must not leave the host.
