/**
 * Relocation of the bundled PostgreSQL's compiled-in directories (ADR-083).
 *
 * PostgreSQL compiles the directories it needs at run time into its binaries
 * (`pg_config_paths.h`): PGSHAREDIR (timezone data, the extension control
 * files, `postgres.bki` for initdb), PKGLIBDIR (what `$libdir` expands to
 * when an extension module such as `vector.dylib` is loaded), LOCALEDIR and
 * PGBINDIR. It also knows how to RELOCATE them: `make_relative_path`
 * (src/port/path.c) takes the common prefix of PGBINDIR and the wanted
 * directory and, when the running executable's directory ends with what is
 * left of PGBINDIR after that prefix, resolves the wanted directory relative
 * to the executable instead of using the compiled-in string. A build
 * configured with `--prefix=/x` (bin `/x/bin`, share `/x/share`) can be
 * moved anywhere and keeps working.
 *
 * The Homebrew bottle we bundle is not such a build. Its PGBINDIR is the
 * Cellar keg (`/opt/homebrew/Cellar/postgresql@16/<version>/bin`) while
 * share and pkglib are `opt` paths (`/opt/homebrew/opt/postgresql@16/...`):
 * the common prefix is `/opt/homebrew/`, the tail
 * `Cellar/postgresql@16/<version>/bin` never matches the bundle's
 * `.../pgsql/bin`, and PostgreSQL falls back to the literal strings. That is
 * why an earlier download-binaries.sh byte-patched share and pkglib to
 * `/tmp/.latentlab-pg-share` and `/tmp/.latentlab-pg-lib`, and
 * postgres-manager.js created those symlinks at start-up. /tmp is
 * world-writable: another local user who planted `/tmp/.latentlab-pg-lib`
 * first had their `vector.dylib` loaded by `CREATE EXTENSION vector` under
 * the victim's account (the manager only warned when it could not replace a
 * link it did not own).
 *
 * Now the build patches ALL of PGBINDIR, PGSHAREDIR, PKGLIBDIR and LOCALEDIR
 * to one synthetic prefix, `/latentlab-pgsql/{bin, share/postgresql@16,
 * lib/postgresql, share/locale}` — the bundle's own layout under bin/pgsql/.
 * With the common prefix `/latentlab-pgsql/` and the tail `bin`,
 * PostgreSQL's own relocation resolves every directory relative to the
 * running binary: `<bundle>/pgsql/bin/postgres` reads
 * `<bundle>/pgsql/share/postgresql@16` and loads from
 * `<bundle>/pgsql/lib/postgresql`. No symlink, no path outside the bundle,
 * no run-time configuration, nothing for another user to plant. Should the
 * relocation ever not apply (a binary copied out of a directory named
 * `bin`), the fallback is a path at the root of the sealed system volume,
 * which nobody can create.
 *
 * Each patch replaces a whole C string (the original followed by its NUL)
 * with the shorter synthetic path, NUL-padded to the original's length, so
 * no byte offset in the binary moves. download-binaries.sh re-signs the
 * binaries afterwards.
 *
 * This module is the one source of truth for those strings: the build
 * script applies them (`node native/pg-relocation.js patch <pgsql dir>
 * <Cellar version>`), CI and postgres-manager.js check that a bundle carries
 * them (`verify` / `verifyBundle`), and the manager compares the directories
 * the running server reports through `pg_config()` with the bundle's
 * (`relocationMismatches`). Pure Node, no Electron import: it runs under
 * plain `node` at build time and in `npm test`.
 */

'use strict';

const fs = require('fs');
const path = require('path');

const PG_MAJOR = '16';
const FORMULA = `postgresql@${PG_MAJOR}`;

/** Homebrew's prefix on Apple Silicon, where the pinned bottles were built. */
const HOMEBREW_PREFIX = '/opt/homebrew';

/** The synthetic prefix every compiled-in directory is rewritten under. */
const RELOCATED_PREFIX = '/latentlab-pgsql';

/** Compiled-in directories after patching, keyed by their pg_config name. */
const RELOCATED = Object.freeze({
  BINDIR: `${RELOCATED_PREFIX}/bin`,
  SHAREDIR: `${RELOCATED_PREFIX}/share/${FORMULA}`,
  PKGLIBDIR: `${RELOCATED_PREFIX}/lib/postgresql`,
  LOCALEDIR: `${RELOCATED_PREFIX}/share/locale`,
});

/**
 * The three directories relocation is read for; `bin/postgres` must carry
 * all of them. LOCALEDIR is patched wherever it occurs but not required
 * (messages fall back to English without it).
 */
const REQUIRED = Object.freeze(['BINDIR', 'SHAREDIR', 'PKGLIBDIR']);

/** The paths an earlier build pointed the binaries at: symlink targets under /tmp. */
const LEGACY_TMP_PATHS = Object.freeze(['/tmp/.latentlab-pg-share', '/tmp/.latentlab-pg-lib']);

/**
 * What the running server answers with, as one JSON object, e.g.
 * `{"BINDIR": "...", "SHAREDIR": "...", "PKGLIBDIR": "..."}`. pg_config()
 * reports the directories as the server RESOLVED them (src/common/config_info.c
 * calls get_share_path / get_pkglib_path), not the compiled-in strings. The
 * function is superuser-only; the app connects as the bootstrap superuser.
 */
const PG_CONFIG_SQL =
  "SELECT coalesce(json_object_agg(name, setting), '{}')::text " +
  "FROM pg_catalog.pg_config() WHERE name IN ('BINDIR', 'SHAREDIR', 'PKGLIBDIR')";

/** The directories relocation must land on for a bundle at `pgsqlDir` (bin/pgsql). */
function bundleDirs(pgsqlDir) {
  return {
    BINDIR: path.join(pgsqlDir, 'bin'),
    SHAREDIR: path.join(pgsqlDir, 'share', FORMULA),
    PKGLIBDIR: path.join(pgsqlDir, 'lib', 'postgresql'),
    LOCALEDIR: path.join(pgsqlDir, 'share', 'locale'),
  };
}

/**
 * The strings the Homebrew bottle compiled in. The formula configures with
 * `--prefix=<Cellar keg>` (bindir and localedir follow it) and
 * `--datadir=<opt>/share/postgresql@16`, and builds with
 * `pkglibdir=<opt>/lib/postgresql`; `cellarVersion` is the keg's directory
 * name (e.g. `16.13`), which download-binaries.sh reads off the extracted
 * bottle.
 */
function homebrewDirs(cellarVersion) {
  if (typeof cellarVersion !== 'string' || !/^[0-9][0-9A-Za-z._-]*$/.test(cellarVersion)) {
    throw new Error(`invalid Cellar version "${cellarVersion}" (expected the keg directory name, e.g. 16.13)`);
  }
  const keg = `${HOMEBREW_PREFIX}/Cellar/${FORMULA}/${cellarVersion}`;
  const opt = `${HOMEBREW_PREFIX}/opt/${FORMULA}`;
  return {
    BINDIR: `${keg}/bin`,
    SHAREDIR: `${opt}/share/${FORMULA}`,
    PKGLIBDIR: `${opt}/lib/postgresql`,
    LOCALEDIR: `${keg}/share/locale`,
  };
}

/** Does `buf` hold `str` as a whole C string (followed by its NUL terminator)? */
function hasCString(buf, str) {
  return buf.includes(Buffer.from(`${str}\0`, 'latin1'));
}

/**
 * Replace every whole C string `original` in `buf` (in place) with
 * `replacement`, NUL-padded to the original's length so nothing else in the
 * binary moves. An occurrence that is merely the prefix of a longer string
 * (PostgreSQL's CONFIGURE line names the same directories inside one long
 * string) is left alone. Returns how many strings were replaced.
 */
function replaceCString(buf, original, replacement) {
  const originalLength = Buffer.byteLength(original, 'latin1');
  const replacementLength = Buffer.byteLength(replacement, 'latin1');
  if (replacementLength > originalLength) {
    throw new Error(
      `replacement "${replacement}" (${replacementLength} bytes) is longer than "${original}" ` +
      `(${originalLength} bytes); a compiled-in string can only be shortened in place`,
    );
  }
  const needle = Buffer.from(`${original}\0`, 'latin1');
  const patch = Buffer.alloc(needle.length); // zero-filled: the padding and the terminator
  patch.write(replacement, 0, 'latin1');
  let count = 0;
  let at = buf.indexOf(needle);
  while (at !== -1) {
    patch.copy(buf, at);
    count += 1;
    at = buf.indexOf(needle, at + needle.length);
  }
  return count;
}

/**
 * Patch one binary's buffer in place: every compiled-in Homebrew directory
 * becomes its relocated form. Returns the replacement count per directory.
 */
function relocateBuffer(buf, cellarVersion) {
  const from = homebrewDirs(cellarVersion);
  const counts = {};
  for (const key of Object.keys(RELOCATED)) {
    counts[key] = replaceCString(buf, from[key], RELOCATED[key]);
  }
  return counts;
}

/**
 * The NUL-terminated strings in `buf` that start with `prefix` (at most
 * `maxLength` bytes each). Diagnostics: what a binary still names under
 * /opt/homebrew, which Cellar bin directory it was built with.
 */
function cStringsWithPrefix(buf, prefix, maxLength = 512) {
  const needle = Buffer.from(prefix, 'latin1');
  const found = [];
  let at = buf.indexOf(needle);
  while (at !== -1) {
    const limit = Math.min(buf.length, at + maxLength);
    let end = at;
    while (end < limit && buf[end] !== 0) end += 1;
    if (end < limit) found.push(buf.toString('latin1', at, end));
    at = buf.indexOf(needle, end);
  }
  return found;
}

const CELLAR_BIN_PATTERN = new RegExp(`^${HOMEBREW_PREFIX}/Cellar/${FORMULA}/[^/\\s'"]+/bin$`);

/**
 * Is this the buffer of a `postgres` binary whose directories relocate into
 * the bundle? `{ ok, problems }`: every relocated marker must be present as
 * a whole C string, and none of the strings the relocation replaces may
 * remain — neither the /tmp symlink targets of the earlier build nor the
 * Homebrew directories of an unpatched bottle.
 */
function verifyRelocatableBuffer(buf) {
  const problems = [];
  const missing = REQUIRED.filter((key) => !hasCString(buf, RELOCATED[key]));
  if (missing.length) {
    problems.push(
      `is not relocated: ${missing.map((key) => `${key} (no "${RELOCATED[key]}" string)`).join(', ')}`,
    );
  }
  for (const legacy of LEGACY_TMP_PATHS) {
    if (buf.includes(Buffer.from(legacy, 'latin1'))) {
      problems.push(`refers to ${legacy} (built by an older download-binaries.sh that relied on symlinks under /tmp)`);
    }
  }
  const versionless = homebrewDirs('0');
  const leftovers = ['SHAREDIR', 'PKGLIBDIR']
    .filter((key) => hasCString(buf, versionless[key]))
    .map((key) => versionless[key])
    .concat(cStringsWithPrefix(buf, `${HOMEBREW_PREFIX}/Cellar/${FORMULA}/`).filter((s) => CELLAR_BIN_PATTERN.test(s)));
  if (leftovers.length) {
    problems.push(`still names its Homebrew directories: ${[...new Set(leftovers)].join(', ')}`);
  }
  return { ok: problems.length === 0, problems };
}

/**
 * Verify a bundle on disk: `bin/postgres` relocates, and no program in
 * `bin/` names the old /tmp symlink targets. `{ ok, problems }`, every
 * problem prefixed with the file it concerns.
 */
function verifyBundle(pgsqlDir) {
  const binDir = path.join(pgsqlDir, 'bin');
  const postgres = path.join(binDir, 'postgres');
  if (!fs.existsSync(postgres)) {
    return { ok: false, problems: [`${postgres} is missing`] };
  }
  const problems = verifyRelocatableBuffer(fs.readFileSync(postgres)).problems.map((p) => `bin/postgres ${p}`);
  for (const name of fs.readdirSync(binDir).sort()) {
    if (name === 'postgres') continue;
    const file = path.join(binDir, name);
    if (!fs.statSync(file).isFile()) continue;
    const buf = fs.readFileSync(file);
    for (const legacy of LEGACY_TMP_PATHS) {
      if (buf.includes(Buffer.from(legacy, 'latin1'))) problems.push(`bin/${name} refers to ${legacy}`);
    }
  }
  return { ok: problems.length === 0, problems };
}

/**
 * Patch every program under `<pgsqlDir>/bin` and check the result. Returns
 * the per-file replacement counts; throws, with what it found, when
 * `bin/postgres` does not come out relocatable (a bottle laid out
 * differently, or the wrong Cellar version).
 */
function relocateBundle(pgsqlDir, cellarVersion, log = () => {}) {
  const binDir = path.join(pgsqlDir, 'bin');
  const from = homebrewDirs(cellarVersion);
  const report = {};
  for (const name of fs.readdirSync(binDir).sort()) {
    const file = path.join(binDir, name);
    if (!fs.statSync(file).isFile()) continue;
    const buf = fs.readFileSync(file);
    const counts = relocateBuffer(buf, cellarVersion);
    const replaced = Object.entries(counts).filter(([, n]) => n > 0);
    if (replaced.length) {
      fs.writeFileSync(file, buf);
      log(`  patched ${name}: ${replaced.map(([key, n]) => `${key} x${n}`).join(', ')}`);
    } else {
      log(`  ${name}: no compiled-in Homebrew directories`);
    }
    report[name] = counts;
  }
  const postgres = path.join(binDir, 'postgres');
  if (!fs.existsSync(postgres)) {
    throw new Error(`${postgres} is missing; nothing to relocate`);
  }
  const buf = fs.readFileSync(postgres);
  const check = verifyRelocatableBuffer(buf);
  if (!check.ok) {
    const seen = cStringsWithPrefix(buf, `${HOMEBREW_PREFIX}/`)
      .filter((s) => s.length < 200 && /^\/[^\s'"]+$/.test(s));
    throw new Error(
      `bin/postgres is not relocatable after patching: ${check.problems.join('; ')}. ` +
      `Expected the bottle's PGBINDIR to be "${from.BINDIR}" (Cellar version "${cellarVersion}"); ` +
      `plain /opt/homebrew strings in the binary: ${[...new Set(seen)].join(', ') || 'none'}.`,
    );
  }
  return report;
}

/**
 * A directory as it compares: symlinks resolved when it exists, otherwise
 * absolute with trailing separators dropped. `realpath` is injectable for
 * tests.
 */
function canonicalDir(dir, realpath = fs.realpathSync.native) {
  const absolute = path.resolve(dir);
  try {
    return realpath(absolute);
  } catch (_) {
    return absolute;
  }
}

/**
 * Compare the directories a running server reports (`resolved`, the parsed
 * pg_config() object) with the bundle's. `[]` when SHAREDIR, PKGLIBDIR and
 * BINDIR are all the bundle's own directories, else one
 * `{ name, expected, actual }` per mismatch (`actual` null when the server
 * did not report that directory).
 */
function relocationMismatches(resolved, pgsqlDir, realpath) {
  const expected = bundleDirs(pgsqlDir);
  const mismatches = [];
  for (const key of REQUIRED) {
    const actual = resolved && typeof resolved[key] === 'string' && resolved[key] ? resolved[key] : null;
    const want = canonicalDir(expected[key], realpath);
    const got = actual === null ? null : canonicalDir(actual, realpath);
    if (got !== want) mismatches.push({ name: key, expected: expected[key], actual });
  }
  return mismatches;
}

/** Parse what psql prints for PG_CONFIG_SQL (one JSON object) into `{ name: setting }`. */
function parsePgConfigJson(stdout) {
  const text = String(stdout == null ? '' : stdout).trim();
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (_) {
    throw new Error(`unexpected pg_config() output: ${JSON.stringify(text.slice(0, 200))}`);
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error(`unexpected pg_config() output: ${JSON.stringify(text.slice(0, 200))}`);
  }
  return parsed;
}

function usage() {
  process.stderr.write(
    'usage: node native/pg-relocation.js patch <pgsql dir> <Cellar version>   # rewrite the compiled-in directories\n' +
    '       node native/pg-relocation.js verify <pgsql dir>                   # check a bundle relocates (exit 1 if not)\n',
  );
  process.exit(2);
}

function main(argv) {
  const [command, pgsqlDir, cellarVersion] = argv;
  if (command === 'patch') {
    if (!pgsqlDir || !cellarVersion) usage();
    relocateBundle(pgsqlDir, cellarVersion, (line) => console.log(line));
    console.log(`  bin/postgres resolves share and lib relative to itself (compiled-in prefix ${RELOCATED_PREFIX}; no /tmp)`);
    return;
  }
  if (command === 'verify') {
    if (!pgsqlDir) usage();
    const result = verifyBundle(pgsqlDir);
    if (!result.ok) {
      console.error(`ERROR: the PostgreSQL bundle at ${pgsqlDir} is not relocatable:`);
      for (const problem of result.problems) console.error(`  - ${problem}`);
      console.error('Rebuild it with `bash scripts/download-binaries.sh pgsql`.');
      process.exit(1);
    }
    console.log(`  ${pgsqlDir}: relocatable (compiled-in directories under ${RELOCATED_PREFIX}; no /tmp symlink targets)`);
    return;
  }
  usage();
}

if (require.main === module) {
  try {
    main(process.argv.slice(2));
  } catch (err) {
    console.error(`ERROR: ${err.message}`);
    process.exit(1);
  }
}

module.exports = {
  PG_MAJOR,
  FORMULA,
  HOMEBREW_PREFIX,
  RELOCATED_PREFIX,
  RELOCATED,
  REQUIRED,
  LEGACY_TMP_PATHS,
  PG_CONFIG_SQL,
  bundleDirs,
  homebrewDirs,
  hasCString,
  replaceCString,
  relocateBuffer,
  cStringsWithPrefix,
  verifyRelocatableBuffer,
  verifyBundle,
  relocateBundle,
  canonicalDir,
  relocationMismatches,
  parsePgConfigJson,
};
