# ADR-077: Admin-only Publishing of Datasets

**Status:** Accepted
**Date:** 2026-10-14
**Builds on:** ADR-056 (minimal RBAC: `user` + `admin`)

## Context

`dataset.public` is one boolean that decides three things at once: who
may open a dataset, whether it is listed on every visitor's homescreen
(`GET /dataset` answers anonymous callers with every public row), and
whether its map opens without a session. Any signed-in user could set
it — on upload (the "Make this dataset public" checkbox / "Private map"
switch, or `public` in the API body) and later with
`PATCH /dataset/{id}/visibility`, which was owner-only.

On the hosted deployment that left the shared homescreen dominated by
test uploads (19 copies of `metadata_test`, chunking tests, personal
Algorithmic Mirror watch histories, user-study files). Nobody could
clean it up: only a dataset's owner could unpublish it, and admins had
no override. Separately, ownerless legacy rows (`owner_id` empty, from
manual uploads predating ownership) were listed for **every** signed-in
user, private or not, with a lock button that could only fail.

## Decision

Publishing is an admin action.

- **`PATCH /dataset/{id}/visibility`** — `public: true` requires the
  `admin` role (on any dataset, ownerless rows included); `public: false`
  is allowed for the dataset's owner or any admin. One predicate,
  `shared.auth.roles.can_set_dataset_visibility(user, dataset, public)`.
- **Every create path stores `public` only when an admin asked for it**
  (`shared.auth.roles.effective_public(requested, user)`): `/upload/sheet`
  (legacy and v2), `/upload/folder`, `/upload/folder_path`,
  `/create-live-dataset`, `/create-live-url-dataset`. A non-admin's
  `public: true` is not an error — the dataset is simply created private,
  so existing clients, the SDK and the MCP tools keep working. The Mirror
  door, tenant push and Generate already created private rows.
- **Ownerless legacy rows are admin-only** in `GET /dataset` and in the
  chat agent's `_can_view` (`app_server/agentic_qa.py`), so admins can
  curate them and other users no longer see them.
- **Client:** `useIsAdmin()` (`GET /v1/auth/me` → `role`). The public
  checkbox and "Private map" switch render for admins only and the forms
  default to private; the homescreen lock button shows on every tile for
  admins, and for owners only on their own public datasets (to unpublish).

ADR-056's role list is amended: `admin` additionally may publish and
unpublish any dataset.

## Consequences

- The homescreen becomes a curated surface: what is public is what an
  admin chose. Owners keep full control over keeping their work private.
- Pre-ADR-056 accounts were backfilled to `admin` (ADR-056 migration), so
  on older deployments many users can still publish. Deployments that
  want a small set of curators run `make user demote email=…` for the
  rest; new accounts are `user` by default.
- Single-user / Electron installs keep their ownerless legacy datasets
  only if that user is an admin (true for backfilled accounts and for
  `BOOTSTRAP_ADMIN_EMAIL`).
- Already-public datasets are untouched by this change; admins unpublish
  the ones that should not be on the homescreen.
- No schema change. A richer model (`unlisted` link-only visibility,
  sharing with specific users or groups, a publish-request queue) can
  build on the same predicates later.

## Tests

- `tests/test_dataset_visibility_admin.py` — the predicates (owner,
  admin, stranger, anonymous, ownerless; create-time visibility).
- `tests/test_app_server_auth.py` — through the real app on Postgres:
  `test_visibility_publish_is_admin_only`,
  `test_upload_is_private_unless_an_admin_publishes`, and the ownerless
  row in `test_dataset_list_is_public_for_anonymous_and_filters_by_owner`.
- `tests/test_qa_system_access.py` — the agent's ownerless rule.
