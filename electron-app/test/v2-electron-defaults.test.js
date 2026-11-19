/**
 * Unit tests for the Electron v2-engine enablement (ADR-068 in the DMG).
 *
 * Two pure pieces are covered: the single-node job-worker default applied to
 * the service env, and the bundled-PostgreSQL extension preflight that turns
 * the v2 migration's opaque CREATE EXTENSION failure into an actionable
 * message. The pgvector compile itself is macOS-only (PGXS + Xcode CLT) and
 * is exercised by `bash scripts/download-binaries.sh pgsql`.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');

const {
  applyJobWorkerDefault,
  applyElectronSurface,
  applyAppIdentity,
  applyLocalStatePaths,
  applyBrandToEnvContent,
  applyBrandChatModel,
} = require('../native/python-manager');
const { verifyBundledExtensions } = require('../native/postgres-manager');

test('applyAppIdentity is a no-op for an unbranded dev run', () => {
  const env = applyAppIdentity({ LATENTLAB_APP: 'platform' }, null, '/Users/x');
  assert.equal(env.LATENTLAB_APP, 'platform');
  assert.equal(env.LATENTLAB_LOCAL_FOLDER_ROOTS, undefined);
});

test('applyAppIdentity pins the packaged brand over .env', () => {
  const env = applyAppIdentity({ LATENTLAB_APP: 'platform' }, 'filescape', '/Users/x');
  assert.equal(env.LATENTLAB_APP, 'filescape');
});

test('applyAppIdentity opens the home folder for filescape unless .env pins roots', () => {
  assert.equal(applyAppIdentity({}, 'filescape', '/Users/x').LATENTLAB_LOCAL_FOLDER_ROOTS, '/Users/x');
  assert.equal(
    applyAppIdentity({ LATENTLAB_LOCAL_FOLDER_ROOTS: '/data' }, 'filescape', '/Users/x').LATENTLAB_LOCAL_FOLDER_ROOTS,
    '/data',
  );
  // Only filescape gets the home-folder default.
  assert.equal(applyAppIdentity({}, 'platform', '/Users/x').LATENTLAB_LOCAL_FOLDER_ROOTS, undefined);
});

test('applyLocalStatePaths keeps adapter state inside the data root', () => {
  const env = applyLocalStatePaths({}, '/Users/x/Library/Application Support/filescape');
  assert.equal(env.LIVE_SOURCES_PATH, '/Users/x/Library/Application Support/filescape/live-sources');
  assert.equal(env.GIT_REPOS_PATH, '/Users/x/Library/Application Support/filescape/repos');
  assert.equal(env.TELEMETRY_EVENTS_PATH, '/Users/x/Library/Application Support/filescape/telemetry-events');
  // Nothing may fall back to the Docker volume paths a Mac user cannot create.
  for (const value of Object.values(env)) assert.ok(!value.startsWith('/var/lib'));
});

test('applyLocalStatePaths keeps a value pinned in .env and fills a blank one', () => {
  const env = applyLocalStatePaths({ GIT_REPOS_PATH: '/data/repos', LIVE_SOURCES_PATH: ' ' }, '/root');
  assert.equal(env.GIT_REPOS_PATH, '/data/repos');
  assert.equal(env.LIVE_SOURCES_PATH, '/root/live-sources');
  assert.deepEqual(applyLocalStatePaths({}, ''), {});
});

test('applyBrandToEnvContent rewrites the LATENTLAB_APP line in place', () => {
  const out = applyBrandToEnvContent('A=1\nLATENTLAB_APP=platform\nB=2\n', 'filescape');
  assert.equal(out, 'A=1\nLATENTLAB_APP=filescape\nB=2\n');
});

test('applyBrandToEnvContent appends the line when absent and no-ops without a brand', () => {
  assert.equal(applyBrandToEnvContent('A=1\n', 'filescape'), 'A=1\nLATENTLAB_APP=filescape\n');
  assert.equal(applyBrandToEnvContent('A=1\n', null), 'A=1\n');
});

test('applyElectronSurface always pins LATENTLAB_SURFACE=electron', () => {
  assert.equal(applyElectronSurface({}).LATENTLAB_SURFACE, 'electron');
  // A .env value must not be able to turn the DMG into a web surface.
  assert.equal(applyElectronSurface({ LATENTLAB_SURFACE: 'web' }).LATENTLAB_SURFACE, 'electron');
});

test('applyElectronSurface leaves the app selection alone', () => {
  const env = applyElectronSurface({ LATENTLAB_APP: 'filescape' });
  assert.equal(env.LATENTLAB_APP, 'filescape');
});

test('applyJobWorkerDefault sets 1 worker when unset', () => {
  const env = applyJobWorkerDefault({});
  assert.equal(env.LATENTLAB_JOB_WORKERS, '1');
});

test('applyJobWorkerDefault treats an empty value as unset', () => {
  const env = applyJobWorkerDefault({ LATENTLAB_JOB_WORKERS: '  ' });
  assert.equal(env.LATENTLAB_JOB_WORKERS, '1');
});

test('applyJobWorkerDefault keeps an explicit 0 (legacy-only opt-out)', () => {
  const env = applyJobWorkerDefault({ LATENTLAB_JOB_WORKERS: '0' });
  assert.equal(env.LATENTLAB_JOB_WORKERS, '0');
});

test('applyJobWorkerDefault keeps a pinned value', () => {
  const env = applyJobWorkerDefault({ LATENTLAB_JOB_WORKERS: '3' });
  assert.equal(env.LATENTLAB_JOB_WORKERS, '3');
});

function makeBundle(withVector, moduleSuffix = 'dylib') {
  const binDir = fs.mkdtempSync(path.join(os.tmpdir(), 'latentlab-pgsql-test-'));
  const pgsql = path.join(binDir, 'pgsql');
  fs.mkdirSync(path.join(pgsql, 'bin'), { recursive: true });
  fs.writeFileSync(path.join(pgsql, 'bin', 'postgres'), '');
  if (withVector) {
    const ext = path.join(pgsql, 'share', 'postgresql@16', 'extension');
    const lib = path.join(pgsql, 'lib', 'postgresql');
    fs.mkdirSync(ext, { recursive: true });
    fs.mkdirSync(lib, { recursive: true });
    fs.writeFileSync(path.join(ext, 'vector.control'), "comment = 'vector'\n");
    fs.writeFileSync(path.join(lib, `vector.${moduleSuffix}`), '');
  }
  return binDir;
}

test('verifyBundledExtensions is a no-op without a bundled server', () => {
  const binDir = fs.mkdtempSync(path.join(os.tmpdir(), 'latentlab-nobundle-test-'));
  assert.deepEqual(verifyBundledExtensions(binDir), { bundled: false, missing: [] });
});

test('verifyBundledExtensions passes when pgvector control + module are present', () => {
  assert.deepEqual(verifyBundledExtensions(makeBundle(true)), { bundled: true, missing: [] });
});

test('verifyBundledExtensions accepts a .so module as well as .dylib', () => {
  assert.deepEqual(verifyBundledExtensions(makeBundle(true, 'so')), { bundled: true, missing: [] });
});

test('verifyBundledExtensions names the missing extension and the fix', () => {
  assert.throws(
    () => verifyBundledExtensions(makeBundle(false)),
    (err) =>
      err instanceof Error &&
      /missing required extension\(s\): vector/.test(err.message) &&
      /download-binaries\.sh pgsql/.test(err.message),
  );
});

test('applyBrandChatModel gives filescape gemma3:4b in place of the template llama3', () => {
  const out = applyBrandChatModel('AI_PROVIDER=ollama\nCHAT_MODEL=llama3\nEMBEDDING_MODEL=nomic-embed-text\n', 'filescape');
  assert.match(out, /^CHAT_MODEL=gemma3:4b$/m);
  assert.doesNotMatch(out, /^CHAT_MODEL=llama3$/m);
  assert.match(out, /^EMBEDDING_MODEL=nomic-embed-text$/m);
});

test('applyBrandChatModel runs once: a llama3 set back by hand is kept', () => {
  const first = applyBrandChatModel('CHAT_MODEL=llama3\n', 'filescape');
  const reverted = first.replace('CHAT_MODEL=gemma3:4b', 'CHAT_MODEL=llama3');
  assert.equal(applyBrandChatModel(reverted, 'filescape'), reverted);
  assert.equal(applyBrandChatModel(first, 'filescape'), first);
});

test('applyBrandChatModel leaves other models, commented lines and other brands alone', () => {
  for (const content of ['CHAT_MODEL=gpt-4o-mini\n', '# CHAT_MODEL=llama3\n', 'CHAT_MODEL=llama3.1:8b\n', 'A=1\n']) {
    assert.equal(applyBrandChatModel(content, 'filescape'), content);
  }
  assert.equal(applyBrandChatModel('CHAT_MODEL=llama3\n', null), 'CHAT_MODEL=llama3\n');
  assert.equal(applyBrandChatModel('CHAT_MODEL=llama3\n', 'platform'), 'CHAT_MODEL=llama3\n');
});

test('the real env template carries the line applyBrandChatModel replaces', () => {
  const template = require('fs').readFileSync(require('path').join(__dirname, '..', '..', 'env.electron.template'), 'utf8');
  assert.match(applyBrandChatModel(template, 'filescape'), /^CHAT_MODEL=gemma3:4b$/m);
});
