# ADR-034: Security Headers & CORS Policy

## Status
Accepted

## Date
2026-02-19


> **Status note (December 2026).** This ADR is a point-in-time audit snapshot
> of 2026-02-19 and is kept as written. Since then: `client/src/middleware.ts`
> sets a `Content-Security-Policy: frame-ancestors` header on every response
> (`'none'` by default; the `EMBED_FRAME_ANCESTORS` allowlist on `/app` and
> `/embed` for iframe SSO, ADR-053), and `client/next.config.js` sets
> `X-Content-Type-Options: nosniff` and
> `Referrer-Policy: strict-origin-when-cross-origin` on every route and drops
> the `X-Powered-By` header (open-source hardening change). Still as
> described: CORS `allow_methods` / `allow_headers` are `["*"]`, the OCR
> parser answers `allow_origins=["*"]` (an internal service), the nginx
> examples set no security headers, and the
> processing server's WebSocket is plaintext inside the stack — a deployment
> terminates TLS, and so WSS, at the host proxy's `/ws` location
> (`nginx/example.host.conf` still ships its `ssl_*` lines commented;
> `nginx/example.mirror.conf` ships them active). MinIO is gone (Versity
> Gateway, ADR-076); `STORAGE_SSL_MODE=false` is still the local default.

## Context
Web applications need security headers to protect against common attacks (clickjacking, MIME sniffing, XSS, protocol downgrade). CORS must be configured to allow legitimate cross-origin requests while blocking unauthorized origins.

## Decision
Current state:

### CORS (App Server)
- Explicit origin whitelist: the local and Docker-internal addresses (`localhost:3000`, `127.0.0.1:3000`, `localhost:8000`, `client:3000`, `0.0.0.0:3000`) are always allowed; a deployment adds its public origin(s) with the comma-separated `CORS_ORIGINS` environment variable
- `allow_methods=["*"]` and `allow_headers=["*"]` — overly permissive
- `allow_credentials=True`

### CORS (OCR Parser)
- `allow_origins=["*"]` — full wildcard (intended as internal-only service)

### Security Headers
None at any layer:
- No `Content-Security-Policy` on Next.js or FastAPI
- No `X-Frame-Options` (clickjacking protection)
- No `X-Content-Type-Options: nosniff`
- No `Strict-Transport-Security` (HSTS)
- No `Referrer-Policy`
- No `Permissions-Policy`
- No security headers in nginx configuration

### TLS
- nginx example config has SSL configuration commented out
- WebSocket (port 8765) runs plaintext (no WSS)
- MinIO configured with `STORAGE_SSL_MODE=false` in non-cloud profiles

## Consequences

### Positive
- CORS origin whitelist exists on the App Server (not a full wildcard)
- Explicit list of allowed production domains

### Negative
- No security headers at any layer
- CORS methods/headers overly permissive (`["*"]`)
- OCR parser is wide open to any origin
- No HTTPS enforcement
- No WSS for WebSocket

### Risks
- Clickjacking attacks possible without `X-Frame-Options`
- MIME sniffing attacks possible without `X-Content-Type-Options`
- No HSTS means protocol downgrade attacks are possible

## Related ADRs
- [ADR-017](adr-017-shared-jwt-authentication.md) — authentication layer
- [ADR-037](adr-037-secrets-container-security.md) — container security
