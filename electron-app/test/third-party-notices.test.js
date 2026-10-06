'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const script = fs.readFileSync(path.join(root, 'scripts', 'download-binaries.sh'), 'utf8');
const notices = fs.readFileSync(path.join(root, 'THIRD-PARTY-NOTICES.md'), 'utf8');
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));

/** The value a `${NAME:-default}` or `NAME="value"` line pins in the script. */
function pin(name) {
  const m =
    script.match(new RegExp(`${name}:-([^}"\\s]+)`)) ||
    script.match(new RegExp(`${name}="([^"$]+)"`));
  assert.ok(m, `download-binaries.sh no longer pins ${name}`);
  return m[1];
}

// THIRD-PARTY-NOTICES.md is derived from download-binaries.sh. These tests
// fail when the script bundles something the notices do not name, so the two
// cannot drift apart silently.

test('notices name every Homebrew bottle the script bundles', () => {
  const formulas = [...script.matchAll(/fetch_bottle "([^"]+)"/g)].map((m) => m[1]);
  assert.ok(formulas.length >= 8, 'expected the PostgreSQL bottle and its dependencies');
  for (const formula of formulas) {
    assert.ok(notices.includes(`\`${formula}\``), `THIRD-PARTY-NOTICES.md does not list the ${formula} bottle`);
  }
});

test('notices carry the pinned versions', () => {
  assert.ok(notices.includes(pin('OLLAMA_VERSION')), 'Ollama version is out of date in the notices');
  assert.ok(notices.includes(pin('UV_VERSION')), 'uv version is out of date in the notices');
  assert.ok(notices.includes(pin('PGVECTOR_VERSION')), 'pgvector version is out of date in the notices');
  assert.ok(notices.includes(`postgresql@${pin('PG_VERSION')}`), 'PostgreSQL version is out of date in the notices');
});

test('notices name every dylib the script copies', () => {
  const libs = [...script.matchAll(/copy_lib "[^"]+"\s+"(lib[a-z0-9_]+)\./g)].map((m) => m[1]);
  assert.ok(libs.length >= 10);
  for (const lib of libs) {
    assert.ok(notices.includes(`\`${lib}\``), `THIRD-PARTY-NOTICES.md does not name ${lib}`);
  }
});

test('notices cover the object store at its pinned version, and state the copyleft source locations', () => {
  assert.match(script, /github\.com\/versity\/versitygw\/releases\/download/);
  assert.match(script, /shasum -a 256 -c/, 'the object store download is not checksum-verified');
  const version = pin('VGW_VERSION');
  assert.ok(notices.includes(version), `Versity Gateway ${version} is out of date in the notices`);
  assert.match(notices, /Versity Gateway.*Apache-2\.0/);
  assert.doesNotMatch(notices, /MinIO server/, 'MinIO is no longer bundled');
  assert.match(notices, /## Source code for the copyleft components/);
  for (const url of ['https://github.com/versity/versitygw', 'https://ftp.gnu.org/gnu/readline/', 'https://ftp.gnu.org/gnu/gettext/']) {
    assert.ok(notices.includes(url), `missing source location ${url}`);
  }
});

test('the notices and licences ship inside the bundle', () => {
  assert.ok(pkg.build.files.includes('THIRD-PARTY-NOTICES.md'));
  const repoFiles = pkg.build.files.find((f) => typeof f === 'object' && f.from === '../');
  assert.ok(repoFiles.filter.includes('LICENSE'));
  assert.ok(repoFiles.filter.includes('NOTICE'));
});
