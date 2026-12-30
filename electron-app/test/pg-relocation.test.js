/**
 * Unit tests for native/pg-relocation.js (ADR-083): the in-place rewrite of
 * the directories compiled into the bundled PostgreSQL, the checks that a
 * bundle carries it, and the comparison with what a running server reports.
 * The real binaries are macOS-only (and the self-test that starts one is in
 * scripts/download-binaries.sh); a synthetic "binary" holding the same C
 * strings stands in here. A small model of PostgreSQL's make_relative_path
 * (src/port/path.c) pins WHY the synthetic prefix relocates where the
 * Homebrew strings never did.
 */

'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const reloc = require('../native/pg-relocation');

const ROOT = path.resolve(__dirname, '..');
const CELLAR_VERSION = '16.13';
const HB = reloc.homebrewDirs(CELLAR_VERSION);
const RL = reloc.RELOCATED;

/** A "binary": some code bytes, NUL-terminated strings back to back, more bytes. */
function fakeBinary(strings) {
  return Buffer.concat([
    Buffer.from([0x55, 0x48, 0x89, 0xe5, 0x00, 0x7f]),
    ...strings.map((s) => Buffer.from(`${s}\0`, 'latin1')),
    Buffer.from('tail data\0', 'latin1'),
  ]);
}

// Strings a Homebrew `postgres` carries: the four directories the patch
// rewrites, plus look-alikes that must survive it — SYSCONFDIR (another
// /opt/homebrew path), the CONFIGURE line that names the share directory
// inside a longer string, and a subdirectory of it.
const SYSCONFDIR = '/opt/homebrew/etc/postgresql@16';
const CONFIGURE_LINE = `'--datadir=${HB.SHAREDIR}' '--includedir=/opt/homebrew/opt/postgresql@16/include'`;
const SHARE_SUBDIR = `${HB.SHAREDIR}/extension`;

function homebrewPostgres() {
  return fakeBinary([HB.BINDIR, HB.SHAREDIR, HB.PKGLIBDIR, HB.LOCALEDIR, SYSCONFDIR, CONFIGURE_LINE, SHARE_SUBDIR]);
}

function relocatedPostgres() {
  const buf = homebrewPostgres();
  reloc.relocateBuffer(buf, CELLAR_VERSION);
  return buf;
}

/** What the earlier download-binaries.sh produced: share and lib pointed at /tmp symlinks. */
function tmpSymlinkPostgres() {
  return fakeBinary([HB.BINDIR, '/tmp/.latentlab-pg-share', '/tmp/.latentlab-pg-lib', HB.LOCALEDIR, SYSCONFDIR]);
}

/** PostgreSQL 16's make_relative_path (src/port/path.c), Unix separators only. */
function makeRelativePath(targetPath, binPath, myExecPath) {
  let prefixLen = 0;
  for (let i = 0; i < targetPath.length && i < binPath.length; i++) {
    if (targetPath[i] === '/' && binPath[i] === '/') prefixLen = i + 1;
    else if (targetPath[i] !== binPath[i]) break;
  }
  if (prefixLen === 0) return targetPath;
  const tailLen = binPath.length - prefixLen;
  const execDir = path.posix.normalize(path.posix.dirname(myExecPath));
  const tailStart = execDir.length - tailLen;
  if (tailStart > 0 && execDir[tailStart - 1] === '/' && execDir.slice(tailStart) === binPath.slice(prefixLen)) {
    const base = execDir.slice(0, tailStart).replace(/\/+$/, '');
    return path.posix.normalize(`${base}/${targetPath.slice(prefixLen)}`);
  }
  return targetPath;
}

function tempDir(prefix) {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

/** A fake bundle: bin/{postgres,initdb,pg_ctl} with the given postgres bytes, and the real directory layout. */
function fakeBundle(postgresBuffer) {
  const pgsqlDir = path.join(tempDir('latentlab-reloc-'), 'pgsql');
  fs.mkdirSync(path.join(pgsqlDir, 'bin'), { recursive: true });
  fs.mkdirSync(path.join(pgsqlDir, 'share', 'postgresql@16', 'extension'), { recursive: true });
  fs.mkdirSync(path.join(pgsqlDir, 'lib', 'postgresql'), { recursive: true });
  fs.writeFileSync(path.join(pgsqlDir, 'bin', 'postgres'), postgresBuffer);
  fs.writeFileSync(path.join(pgsqlDir, 'bin', 'initdb'), fakeBinary([HB.SHAREDIR, HB.LOCALEDIR, SYSCONFDIR]));
  fs.writeFileSync(path.join(pgsqlDir, 'bin', 'pg_ctl'), fakeBinary([HB.BINDIR]));
  return pgsqlDir;
}

test('the relocated directories are the bundle layout under one prefix, each no longer than the Homebrew string it replaces', () => {
  const shortest = reloc.homebrewDirs('16.0'); // the shortest Cellar version a bottle could carry
  for (const key of Object.keys(RL)) {
    assert.ok(RL[key].startsWith(`${reloc.RELOCATED_PREFIX}/`), `${key} is under the prefix`);
    assert.ok(RL[key].length <= shortest[key].length, `${key}: ${RL[key]} must fit in ${shortest[key]}`);
    // bundleDirs is the same layout rooted at the real bundle.
    assert.equal(reloc.bundleDirs('/b/pgsql')[key], `/b/pgsql${RL[key].slice(reloc.RELOCATED_PREFIX.length)}`);
  }
  // The tail PostgreSQL matches against the running binary's directory is `bin`, the bundle's own.
  assert.equal(RL.BINDIR, `${reloc.RELOCATED_PREFIX}/bin`);
  assert.deepEqual(reloc.REQUIRED, ['BINDIR', 'SHAREDIR', 'PKGLIBDIR']);
  assert.equal(RL.SHAREDIR, '/latentlab-pgsql/share/postgresql@16');
  assert.equal(RL.PKGLIBDIR, '/latentlab-pgsql/lib/postgresql');
});

test('PostgreSQL relocates the synthetic directories into the bundle, and never relocated the Homebrew ones', () => {
  for (const exec of [
    '/Applications/filescape.app/Contents/Resources/app/bin/pgsql/bin/postgres',
    '/Users/me/My Apps/latent-lab/electron-app/bin/pgsql/bin/postgres',
  ]) {
    const pgsql = path.posix.dirname(path.posix.dirname(exec));
    assert.equal(makeRelativePath(RL.SHAREDIR, RL.BINDIR, exec), `${pgsql}/share/postgresql@16`);
    assert.equal(makeRelativePath(RL.PKGLIBDIR, RL.BINDIR, exec), `${pgsql}/lib/postgresql`);
    assert.equal(makeRelativePath(RL.LOCALEDIR, RL.BINDIR, exec), `${pgsql}/share/locale`);
    // Homebrew's bin lives under Cellar/… while share and lib live under
    // opt/…: the tail after the common prefix is Cellar/postgresql@16/<v>/bin,
    // which the bundle's …/pgsql/bin never matches, so the compiled-in string
    // is used as-is — the reason the /tmp symlinks existed.
    assert.equal(makeRelativePath(HB.SHAREDIR, HB.BINDIR, exec), HB.SHAREDIR);
    assert.equal(makeRelativePath(HB.PKGLIBDIR, HB.BINDIR, exec), HB.PKGLIBDIR);
  }
  // Should the relocation ever not apply, the fallback is a path at the root of
  // the (sealed, root-owned) system volume, not anything a user can create.
  const fallback = makeRelativePath(RL.PKGLIBDIR, RL.BINDIR, '/somewhere/else/postgres');
  assert.equal(fallback, RL.PKGLIBDIR);
  assert.doesNotMatch(fallback, /^\/tmp\//);
});

test('relocateBuffer rewrites each whole C string in place, NUL-padded, and leaves longer strings alone', () => {
  const original = homebrewPostgres();
  const buf = Buffer.from(original);
  const counts = reloc.relocateBuffer(buf, CELLAR_VERSION);
  assert.deepEqual(counts, { BINDIR: 1, SHAREDIR: 1, PKGLIBDIR: 1, LOCALEDIR: 1 });
  assert.equal(buf.length, original.length, 'no byte offset moves');

  // Each replacement sits at the original's offset and is padded with NULs to its length.
  for (const key of Object.keys(RL)) {
    const at = original.indexOf(Buffer.from(`${HB[key]}\0`, 'latin1'));
    assert.ok(at > 0);
    const slot = buf.subarray(at, at + HB[key].length + 1);
    assert.equal(slot.toString('latin1', 0, RL[key].length), RL[key]);
    assert.ok(slot.subarray(RL[key].length).every((b) => b === 0), `${key} padded with NULs`);
  }
  // Strings that merely contain a directory stay intact; so does every other string.
  assert.ok(reloc.hasCString(buf, SYSCONFDIR));
  assert.ok(reloc.hasCString(buf, CONFIGURE_LINE));
  assert.ok(reloc.hasCString(buf, SHARE_SUBDIR));
  assert.ok(reloc.hasCString(buf, 'tail data'));
  assert.deepEqual(
    reloc.cStringsWithPrefix(buf, '/latentlab-pgsql/'),
    [RL.BINDIR, RL.SHAREDIR, RL.PKGLIBDIR, RL.LOCALEDIR],
  );
  // Idempotent: nothing left to replace, bytes unchanged.
  const again = Buffer.from(buf);
  assert.deepEqual(reloc.relocateBuffer(again, CELLAR_VERSION), { BINDIR: 0, SHAREDIR: 0, PKGLIBDIR: 0, LOCALEDIR: 0 });
  assert.ok(again.equals(buf));
});

test('replaceCString refuses a replacement that does not fit, and homebrewDirs a malformed version', () => {
  assert.throws(() => reloc.replaceCString(Buffer.alloc(0), '/short', '/much-longer-path'), /longer than/);
  assert.throws(() => reloc.homebrewDirs('../x'), /invalid Cellar version/);
  assert.throws(() => reloc.homebrewDirs(''), /invalid Cellar version/);
  assert.equal(reloc.homebrewDirs('16.13_1').BINDIR, '/opt/homebrew/Cellar/postgresql@16/16.13_1/bin');
});

test('verifyRelocatableBuffer accepts a patched server and names what is wrong with every other kind', () => {
  assert.deepEqual(reloc.verifyRelocatableBuffer(relocatedPostgres()), { ok: true, problems: [] });

  const unpatched = reloc.verifyRelocatableBuffer(homebrewPostgres());
  assert.equal(unpatched.ok, false);
  assert.match(unpatched.problems.join('\n'), /not relocated: BINDIR .*SHAREDIR .*PKGLIBDIR/);
  assert.match(unpatched.problems.join('\n'), /Homebrew directories: .*\/opt\/homebrew\/Cellar\/postgresql@16\/16\.13\/bin/);

  const tmp = reloc.verifyRelocatableBuffer(tmpSymlinkPostgres());
  assert.equal(tmp.ok, false);
  assert.match(tmp.problems.join('\n'), /refers to \/tmp\/\.latentlab-pg-share/);
  assert.match(tmp.problems.join('\n'), /refers to \/tmp\/\.latentlab-pg-lib/);
  assert.match(tmp.problems.join('\n'), /older download-binaries\.sh/);

  // A foreign server (Postgres.app) carries none of the markers.
  const foreign = reloc.verifyRelocatableBuffer(fakeBinary(['/Applications/Postgres.app/Contents/Versions/16/share/postgresql']));
  assert.equal(foreign.ok, false);
  assert.match(foreign.problems[0], /not relocated/);
});

test('relocateBundle patches every program in bin/, verifies postgres, and verifyBundle agrees', () => {
  const pgsqlDir = fakeBundle(homebrewPostgres());
  const lines = [];
  const report = reloc.relocateBundle(pgsqlDir, CELLAR_VERSION, (line) => lines.push(line));
  assert.deepEqual(report.postgres, { BINDIR: 1, SHAREDIR: 1, PKGLIBDIR: 1, LOCALEDIR: 1 });
  assert.deepEqual(report.initdb, { BINDIR: 0, SHAREDIR: 1, PKGLIBDIR: 0, LOCALEDIR: 1 });
  assert.deepEqual(report.pg_ctl, { BINDIR: 1, SHAREDIR: 0, PKGLIBDIR: 0, LOCALEDIR: 0 });
  assert.match(lines.join('\n'), /patched postgres: BINDIR x1, SHAREDIR x1, PKGLIBDIR x1, LOCALEDIR x1/);
  assert.ok(reloc.hasCString(fs.readFileSync(path.join(pgsqlDir, 'bin', 'initdb')), RL.SHAREDIR));
  assert.deepEqual(reloc.verifyBundle(pgsqlDir), { ok: true, problems: [] });
});

test('relocateBundle fails loudly when the Cellar version does not match the bottle', () => {
  const pgsqlDir = fakeBundle(homebrewPostgres());
  assert.throws(
    () => reloc.relocateBundle(pgsqlDir, '16.99'),
    (err) =>
      /not relocatable after patching/.test(err.message) &&
      /Cellar version "16\.99"/.test(err.message) &&
      err.message.includes(HB.BINDIR), // what the binary actually carries
  );
});

test('verifyBundle flags the old /tmp build in postgres and in any other program', () => {
  const pgsqlDir = fakeBundle(tmpSymlinkPostgres());
  const result = reloc.verifyBundle(pgsqlDir);
  assert.equal(result.ok, false);
  assert.match(result.problems[0], /^bin\/postgres /);
  assert.match(result.problems.join('\n'), /\/tmp\/\.latentlab-pg-lib/);

  const good = fakeBundle(relocatedPostgres());
  fs.writeFileSync(path.join(good, 'bin', 'initdb'), fakeBinary([RL.SHAREDIR, '/tmp/.latentlab-pg-share']));
  const stale = reloc.verifyBundle(good);
  assert.equal(stale.ok, false);
  assert.deepEqual(stale.problems, ['bin/initdb refers to /tmp/.latentlab-pg-share']);

  assert.equal(reloc.verifyBundle(path.join(tempDir('latentlab-nobundle-'), 'pgsql')).ok, false);
});

test('the CLI patches a bundle and verify exits non-zero on a bundle that is not relocatable', () => {
  const cli = path.join(ROOT, 'native', 'pg-relocation.js');
  const pgsqlDir = fakeBundle(homebrewPostgres());

  const patch = spawnSync(process.execPath, [cli, 'patch', pgsqlDir, CELLAR_VERSION], { encoding: 'utf8' });
  assert.equal(patch.status, 0, patch.stderr);
  assert.match(patch.stdout, /patched postgres/);
  assert.match(patch.stdout, /no \/tmp/);

  const verify = spawnSync(process.execPath, [cli, 'verify', pgsqlDir], { encoding: 'utf8' });
  assert.equal(verify.status, 0, verify.stderr);
  assert.match(verify.stdout, /relocatable/);

  const old = fakeBundle(tmpSymlinkPostgres());
  const refused = spawnSync(process.execPath, [cli, 'verify', old], { encoding: 'utf8' });
  assert.equal(refused.status, 1);
  assert.match(refused.stderr, /not relocatable/);
  assert.match(refused.stderr, /\/tmp\/\.latentlab-pg-share/);
  assert.match(refused.stderr, /download-binaries\.sh pgsql/);

  const wrongVersion = spawnSync(process.execPath, [cli, 'patch', fakeBundle(homebrewPostgres()), '16.99'], { encoding: 'utf8' });
  assert.equal(wrongVersion.status, 1);
  assert.match(wrongVersion.stderr, /not relocatable after patching/);

  assert.equal(spawnSync(process.execPath, [cli, 'patch'], { encoding: 'utf8' }).status, 2);
  assert.equal(spawnSync(process.execPath, [cli, 'frobnicate', pgsqlDir], { encoding: 'utf8' }).status, 2);
});

test('relocationMismatches compares what the server reports with the bundle, through realpath', () => {
  const realpath = (p) => p.replace(/^\/var\//, '/private/var/'); // what macOS does to os.tmpdir()
  const pgsqlDir = '/var/app/bin/pgsql';
  const ok = {
    BINDIR: '/private/var/app/bin/pgsql/bin',
    SHAREDIR: '/var/app/bin/pgsql/share/postgresql@16/',
    PKGLIBDIR: '/private/var/app/bin/pgsql/lib/postgresql',
  };
  assert.deepEqual(reloc.relocationMismatches(ok, pgsqlDir, realpath), []);

  const planted = { ...ok, PKGLIBDIR: '/tmp/.latentlab-pg-lib' };
  assert.deepEqual(reloc.relocationMismatches(planted, pgsqlDir, realpath), [
    { name: 'PKGLIBDIR', expected: '/var/app/bin/pgsql/lib/postgresql', actual: '/tmp/.latentlab-pg-lib' },
  ]);

  const partial = reloc.relocationMismatches({ BINDIR: ok.BINDIR }, pgsqlDir, realpath);
  assert.deepEqual(partial.map((m) => [m.name, m.actual]), [['SHAREDIR', null], ['PKGLIBDIR', null]]);

  // A server that answers with Homebrew's directories (an unpatched bottle) is a mismatch on both.
  const homebrew = { BINDIR: ok.BINDIR, SHAREDIR: HB.SHAREDIR, PKGLIBDIR: HB.PKGLIBDIR };
  assert.deepEqual(reloc.relocationMismatches(homebrew, pgsqlDir, realpath).map((m) => m.name), ['SHAREDIR', 'PKGLIBDIR']);
  assert.equal(reloc.relocationMismatches(null, pgsqlDir, realpath).length, 3);
});

test('parsePgConfigJson reads the one JSON object psql prints and rejects anything else', () => {
  assert.deepEqual(reloc.parsePgConfigJson(' {"SHAREDIR": "/x/share", "PKGLIBDIR": "/x/lib"}\n'), {
    SHAREDIR: '/x/share',
    PKGLIBDIR: '/x/lib',
  });
  assert.deepEqual(reloc.parsePgConfigJson('{}'), {});
  for (const bad of ['', 'psql: error: connection refused', '[1]', 'null', '"str"']) {
    assert.throws(() => reloc.parsePgConfigJson(bad), /unexpected pg_config\(\) output/);
  }
  assert.match(reloc.PG_CONFIG_SQL, /pg_catalog\.pg_config\(\)/);
  assert.match(reloc.PG_CONFIG_SQL, /'BINDIR', 'SHAREDIR', 'PKGLIBDIR'/);
});

// The build script, the start-up code and CI all go through this module, and
// none of them may reach for /tmp again.
test('download-binaries.sh relocates through the module and has no fixed /tmp path left', () => {
  const script = fs.readFileSync(path.join(ROOT, 'scripts', 'download-binaries.sh'), 'utf8');
  assert.match(script, /node "\$SCRIPT_DIR\/\.\.\/native\/pg-relocation\.js" patch "\$PGSQL_DIR" "\$PG_CELLAR_VERSION"/);
  assert.match(script, /PG_CELLAR_VERSION="\$\(basename "\$PG_VER_DIR"\)"/);
  assert.doesNotMatch(script, /\/tmp\//, 'the script names a path under /tmp');
  assert.doesNotMatch(script, /latentlab-pg-(share|lib)/);
  // The self-test runs after the binaries are re-signed (an unsigned patched
  // arm64 binary is killed on launch) and proves relocation and pgvector.
  const resign = script.indexOf('Re-signing binaries and libraries');
  const selftest = script.indexOf('selftest_pgsql_bundle "$PGSQL_DIR" "$PG_VERSION"');
  assert.ok(resign > 0 && selftest > resign, 'the self-test must follow the re-signing pass');
  assert.match(script, /PGSQL_BUNDLE_SELFTEST:-1/);
  assert.match(script, /pg_catalog\.pg_config\(\)/);
  assert.match(script, /CREATE EXTENSION vector/);
});

test('postgres-manager.js creates no symlinks and names no /tmp path', () => {
  const manager = fs.readFileSync(path.join(ROOT, 'native', 'postgres-manager.js'), 'utf8');
  assert.doesNotMatch(manager, /symlinkSync|readlinkSync|'\/tmp/);
  assert.match(manager, /require\('\.\/pg-relocation'\)/);
  assert.match(manager, /verifyBundledRelocation\(\)/);
  assert.match(manager, /verifyResolvedPaths\(/);
});

test('the module ships in the bundle and both DMG workflows verify the bundle with it', () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
  assert.ok(pkg.build.files.includes('native/**'), 'native/ must ship for the start-up check');
  for (const name of ['build-surfaces.yml', 'release-filescape.yml']) {
    const workflow = path.join(ROOT, '..', '.github', 'workflows', name);
    if (!fs.existsSync(workflow)) continue;
    assert.match(
      fs.readFileSync(workflow, 'utf8'),
      /node native\/pg-relocation\.js verify "\$res\/bin\/pgsql"/,
      `${name} does not verify the PostgreSQL bundle`,
    );
  }
});
