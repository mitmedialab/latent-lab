# ADR-083: The bundled PostgreSQL resolves its directories inside the app — no `/tmp` symlinks

**Status:** Accepted
**Date:** 2026-12-30
**Builds on:** ADR-024 (Electron desktop packaging), ADR-068 (pgvector in the
bundled PostgreSQL 16)

## Context

The desktop app bundles PostgreSQL 16 assembled from Homebrew bottles
(`electron-app/scripts/download-binaries.sh pgsql`). PostgreSQL compiles the
directories it needs at run time into its programs (`pg_config_paths.h`):
PGSHAREDIR (timezone data, extension control files, `postgres.bki` for
`initdb`), PKGLIBDIR (what `$libdir` expands to when `CREATE EXTENSION
vector` loads `vector.dylib`), LOCALEDIR and PGBINDIR. It can relocate them:
`make_relative_path` (`src/port/path.c`) takes the common prefix of PGBINDIR
and the wanted directory and, when the running executable's directory ends
with the rest of PGBINDIR, resolves the directory relative to the executable.
A build configured with `--prefix=/x` moves anywhere.

The Homebrew bottle is not such a build. Its PGBINDIR is the Cellar keg
(`/opt/homebrew/Cellar/postgresql@16/<version>/bin`) while share and pkglib
are `opt` paths (`/opt/homebrew/opt/postgresql@16/...`), so the common prefix
is `/opt/homebrew/` and the tail `Cellar/postgresql@16/<version>/bin` never
matches the bundle's `.../pgsql/bin`. The server fell back to the literal
strings. The build therefore byte-patched share and pkglib to
`/tmp/.latentlab-pg-share` and `/tmp/.latentlab-pg-lib`, and
`native/postgres-manager.js` created those symlinks at every start.

`/tmp` is world-writable with the sticky bit. A link created there by another
local user cannot be replaced by ours, and the manager only logged a warning
and went on, so whoever planted `/tmp/.latentlab-pg-lib` first chose which
`vector.dylib` the victim's server loaded on `CREATE EXTENSION vector`. The
`disable-library-validation` entitlement, which the Python venv's native
wheels need regardless, let that module load.

## Decision

Use PostgreSQL's own relocation instead of symlinks. The build
(`native/pg-relocation.js patch`, called by `download-binaries.sh`) rewrites
all four compiled-in directories to one synthetic prefix that mirrors the
bundle's layout:

| compiled in by Homebrew | now |
|---|---|
| `/opt/homebrew/Cellar/postgresql@16/<version>/bin` | `/latentlab-pgsql/bin` |
| `/opt/homebrew/opt/postgresql@16/share/postgresql@16` | `/latentlab-pgsql/share/postgresql@16` |
| `/opt/homebrew/opt/postgresql@16/lib/postgresql` | `/latentlab-pgsql/lib/postgresql` |
| `/opt/homebrew/Cellar/postgresql@16/<version>/share/locale` | `/latentlab-pgsql/share/locale` |

With the common prefix `/latentlab-pgsql/` and the tail `bin`, a server
running as `<bundle>/pgsql/bin/postgres` resolves
`<bundle>/pgsql/share/postgresql@16` and `<bundle>/pgsql/lib/postgresql` by
itself — `initdb` (which runs `postgres --boot` / `--single`), the timezone
data, `$libdir/plpgsql` and `$libdir/vector` all follow. Every replacement is
shorter than its original and replaces a whole C string (the original followed
by its NUL), NUL-padded to the same length, so no offset in the binary moves;
the build re-signs the programs afterwards as before. The Cellar version is
read off the extracted bottle, because PGBINDIR embeds it, and the patcher
refuses a bottle whose strings it does not find. Should the relocation ever
not apply, the fallback is a path at the root of the sealed system volume,
which nobody can create.

**Fail closed.** `postgres-manager.js` creates nothing outside the app and
checks twice: before `initdb` or `pg_ctl` run, it reads the bundled `postgres`
and refuses a bundle that lacks the relocated strings or still names the
`/tmp` targets or the Homebrew directories (`verifyBundledRelocation`, the
same `download-binaries.sh pgsql` advice as the pgvector preflight); after
`pg_ctl start`, it asks the server through `pg_config()` — which reports the
directories as the running process resolved them — for SHAREDIR and
PKGLIBDIR and stops it unless both are the bundle's own
(`verifyResolvedPaths`). A system PostgreSQL (Postgres.app, Homebrew on a dev
machine) is not checked: its compiled-in directories are its own install.

**Proven at build time.** `download-binaries.sh` starts the signed bundle
once in a scratch directory (`selftest_pgsql_bundle`): `initdb` without `-L`,
`pg_config()` answering with directories inside the bundle, `CREATE EXTENSION
vector`. A build fails there rather than ship a server that would read
extensions from elsewhere; `PGSQL_BUNDLE_SELFTEST=0` skips the start, never
the patch. Both DMG workflows run `node native/pg-relocation.js verify` on the
packaged bundle.

## Alternatives considered

- **Patch to a per-user path under the data root.** The replacement must fit
  in the original string (46–51 bytes); `~/Library/Application
  Support/<brand>-desktop/...` does not, and the path differs per user and
  brand while the bytes are fixed at build time.
- **Configure the directories at run time.** `dynamic_library_path` is a
  GUC, but the share directory (`timezone`, `extension/*.control`) has no
  run-time setting in PostgreSQL 16 — `PGSHAREDIR` is compile-time only.
- **Keep the symlinks under a private 0700 directory.** Works, but keeps a
  moving part outside the bundle that every start must create and verify,
  where relocation needs nothing at run time.

## Consequences

- No path under `/tmp` is used; nothing outside the `.app` is created for
  PostgreSQL. Moving or renaming the app keeps working (the directories are
  relative to the binary), as does an existing `pgdata` from an earlier
  build: its `postgresql.conf` carries no path the change touches.
- A `bin/pgsql` left by an older checkout is refused with the rebuild
  command; a packaged app always ships a bundle built by the same script.
- `download-binaries.sh` now needs `node` (electron-builder's host has it)
  and, unless skipped, runs the bundled server once as the build user.
- `disable-library-validation` stays in `build/entitlements.mac.plist`: the
  Python venv's native wheels and ad-hoc-signed builds need it; the fix is
  that the module directory can no longer be chosen by another user.
- Tests: `electron-app/test/pg-relocation.test.js` (the patch, the checks, a
  model of `make_relative_path` pinning why the prefix relocates where
  Homebrew's did not, the CLI, and pins on the script, the manager and the
  workflows); the relocation cases in
  `electron-app/test/v2-electron-defaults.test.js`.
