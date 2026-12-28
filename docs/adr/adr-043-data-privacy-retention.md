# ADR-043: Data Privacy & Retention

## Status
Proposed

## Date
2026-02-19


> **Status note (December 2026).** This ADR is a point-in-time audit snapshot
> of 2026-02-19 and is kept as written. Since then: `DELETE /v1/auth/me` lets a
> signed-in user delete their own account (sessions, OAuth accounts and the
> user row; owned datasets are not deleted with it), password reset (ADR-063)
> revokes the user's database sessions, secret settings, tenant credentials and
> per-dataset source tokens are encrypted at rest (ADR-057), and uploads are
> private unless an administrator publishes them (ADR-077). Still as described:
> the OAuth `access_token` / `refresh_token` columns are plaintext, JWTs expire
> after 30 days with no revocation list, and there is no audit logging,
> retention TTL or PII detection.

## Context
LatentLab processes user-uploaded data that may contain personally identifiable information (PII). Users expect the ability to delete their data and accounts. Regulatory frameworks (GDPR, CCPA) require data minimization, right to erasure, and transparent data handling.

## Decision
**This decision is pending.** Current state:

### User Data
- `User` model stores: email, hashed_password, username, full_name, image, email_verified, timestamps, is_active
- `UserRepository.delete_user()` exists and performs hard delete with CASCADE to sessions and accounts
- **No API endpoint exposes user deletion** — only callable programmatically
- User deletion does NOT cascade to owned datasets — orphaned datasets remain

### Tokens & Credentials
- OAuth `Account` records store `access_token` and `refresh_token` in plaintext database columns
- Passwords are properly bcrypt-hashed via `shared/auth/services/password_service.py`
- JWT tokens have 30-day expiry with no revocation mechanism

### Data Handling
- Embeddings (derived from user content) stored as JSON in PostgreSQL — opaque but derived from PII if source content contains PII
- `Object` model captures filesystem metadata (`userID`, `groupID`, `timeLastAccessed`, `timeLastModified`) from live folder files
- No PII detection or redaction in uploaded content
- No data classification or sensitivity tagging

### What Is Absent
- No GDPR right-to-erasure API endpoint
- No user self-deletion capability
- No data retention policies or TTL mechanisms
- No audit logging of data access
- No anonymization utilities
- No cookie consent or privacy banner
- No data processing agreements
- No data residency controls

### Recommended Approach
1. Expose user deletion as an API endpoint with full cascade (user → datasets → objects → storage)
2. Add audit logging for data access and deletion events
3. Encrypt sensitive OAuth tokens at rest
4. Implement data retention TTLs for inactive accounts/datasets
5. Add PII detection or at minimum a data classification field

## Consequences

### Positive
- Passwords are properly hashed (current state)
- User delete with CASCADE exists internally
- Auth tokens have expiry dates

### Negative
- No user-facing deletion capability
- No audit logging
- Plaintext OAuth tokens in database
- No retention policy
- No PII handling

### Risks
- Regulatory non-compliance (GDPR, CCPA) for deployments handling EU/California user data
- No ability for users to exercise their right to erasure

## Related ADRs
- [ADR-017](adr-017-shared-jwt-authentication.md) — authentication
- [ADR-037](adr-037-secrets-container-security.md) — secrets management
- [ADR-042](adr-042-data-backup-export-lifecycle.md) — data lifecycle
