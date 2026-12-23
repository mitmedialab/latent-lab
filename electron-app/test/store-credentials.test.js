/**
 * Unit tests for native/store-credentials.js and native/env-file.js: the
 * object store's root credentials are generated per install, written to
 * .env, read back by the launcher, and fall back (once, logged) to the
 * historical constants only when .env says nothing.
 */

const test = require('node:test');
const assert = require('node:assert/strict');

const creds = require('../native/store-credentials');
const { parseEnv } = require('../native/env-file');

const TEMPLATE = `# Storage
OBJECT_STORAGE_TYPE=minio
STORAGE_NAME=latent-lab-dataset-bucket
STORAGE_HOST=localhost:9000
STORAGE_USER=minioadmin
STORAGE_PASSWORD=minioadmin

# Authentication
AUTH_SECRET=<generated-on-first-run>
`;

test('generateStorageCredentials makes a random, non-default pair', () => {
  const a = creds.generateStorageCredentials();
  const b = creds.generateStorageCredentials();
  assert.match(a.user, /^latentlab-[0-9a-f]{16}$/);
  assert.match(a.password, /^[0-9a-f]{48}$/);
  assert.notEqual(a.password, b.password);
  assert.notEqual(a.user, creds.DEFAULT_STORAGE_USER);
  // Deterministic with an injected source.
  const fixed = creds.generateStorageCredentials((n) => Buffer.alloc(n, 0xab));
  assert.equal(fixed.user, 'latentlab-abababababababab');
  assert.equal(fixed.password, 'ab'.repeat(24));
});

test('hasStorageCredentials / hasDefaultStorageCredentials read the two lines', () => {
  assert.equal(creds.hasStorageCredentials(TEMPLATE), true);
  assert.equal(creds.hasDefaultStorageCredentials(TEMPLATE), true);
  assert.equal(creds.hasStorageCredentials('STORAGE_USER=x\n'), false);
  assert.equal(creds.hasStorageCredentials('STORAGE_USER=\nSTORAGE_PASSWORD=\n'), false);
  assert.equal(creds.hasStorageCredentials(''), false);
  assert.equal(creds.hasDefaultStorageCredentials('STORAGE_USER=minioadmin\nSTORAGE_PASSWORD=other\n'), false);
});

test('applyStorageCredentials replaces the template lines in place and appends when absent', () => {
  const pair = { user: 'latentlab-0011223344556677', password: 'f'.repeat(48) };
  const replaced = creds.applyStorageCredentials(TEMPLATE, pair);
  assert.match(replaced, /^STORAGE_USER=latentlab-0011223344556677$/m);
  assert.match(replaced, /^STORAGE_PASSWORD=f{48}$/m);
  assert.doesNotMatch(replaced, /minioadmin/);
  // Everything else is untouched, in place.
  assert.equal(replaced.indexOf('STORAGE_HOST=localhost:9000') < replaced.indexOf('STORAGE_USER='), true);
  assert.match(replaced, /AUTH_SECRET=<generated-on-first-run>/);

  const appended = creds.applyStorageCredentials('DB_LOCAL=true\n', pair);
  assert.equal(appended, `DB_LOCAL=true\nSTORAGE_USER=${pair.user}\nSTORAGE_PASSWORD=${pair.password}\n`);
  assert.equal(parseEnv(appended).STORAGE_PASSWORD, pair.password);
});

test('storageCredentialsFromEnv prefers .env, falls back to the constants once and logs it', () => {
  creds._resetLogFlags();
  const lines = [];
  const log = (m) => lines.push(m);

  const own = creds.storageCredentialsFromEnv({ STORAGE_USER: 'u', STORAGE_PASSWORD: 'p' }, { log });
  assert.deepEqual(own, { user: 'u', password: 'p', source: 'env' });
  assert.equal(lines.length, 0);

  const fb1 = creds.storageCredentialsFromEnv({}, { log });
  const fb2 = creds.storageCredentialsFromEnv({ STORAGE_USER: 'only-user' }, { log });
  assert.deepEqual(fb1, { user: 'minioadmin', password: 'minioadmin', source: 'default' });
  assert.deepEqual(fb2, fb1);
  assert.equal(lines.length, 1, 'the fallback is logged once per process');
  assert.match(lines[0], /historical defaults/);
});

test('storageCredentialsFromEnv keeps an existing default pair but warns once', () => {
  creds._resetLogFlags();
  const lines = [];
  const log = (m) => lines.push(m);
  const env = { STORAGE_USER: 'minioadmin', STORAGE_PASSWORD: 'minioadmin' };
  assert.deepEqual(creds.storageCredentialsFromEnv(env, { log }), {
    user: 'minioadmin',
    password: 'minioadmin',
    source: 'env',
  });
  creds.storageCredentialsFromEnv(env, { log });
  assert.equal(lines.length, 1);
  assert.match(lines[0], /well-known default/);
});

test('parseEnv skips comments, strips quotes and expands $HOME and ~/', () => {
  const env = parseEnv(
    '# c\n\nA=1\nB="two"\nC=\'three\'\nDATASETS_PATH=$HOME/Desktop\nROOTS=~/Documents:/data\nbad line\n=novalue\n',
    { home: '/Users/me' },
  );
  assert.deepEqual(env, {
    A: '1',
    B: 'two',
    C: 'three',
    DATASETS_PATH: '/Users/me/Desktop',
    ROOTS: '/Users/me/Documents:/data',
  });
});
