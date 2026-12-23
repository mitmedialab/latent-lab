/**
 * Unit tests for the pure half of native/process-utils.js's port cleanup:
 * only processes orphan-cleanup recognises as ours may be killed for
 * holding one of our ports. The lsof / kill path is macOS I/O and is not
 * exercised here.
 */

const test = require('node:test');
const assert = require('node:assert/strict');

const paths = require('../native/paths');
paths.init({ isPackaged: false, getPath: () => '/tmp/latentlab-test-userdata' });

const { selectOwnedListeners } = require('../native/process-utils');
const { LATENTLAB_INSTANCE_VAR } = require('../native/orphan-cleanup');
const { ollamaOrigins } = require('../native/ollama-manager');

const tag = `${LATENTLAB_INSTANCE_VAR}=${paths.dataRoot()}`;
const FINGERPRINTS = [tag, paths.dataRoot(), paths.appSourceRoot(), paths.binDir()];

test('selectOwnedListeners keeps only listeners that carry a Latent Lab fingerprint', () => {
  const procs = [
    { pid: 101, command: `${paths.dataRoot()}/backend-venv/bin/python -m uvicorn main:app ${tag}` },
    { pid: 102, command: 'node /Users/me/projects/other-app/server.js PORT=3000' },
    { pid: 103, command: '/Applications/Ollama.app/Contents/Resources/ollama serve' },
    { pid: 104, command: `${paths.binDir()}/versitygw --port 127.0.0.1:9000 posix /data` },
  ];
  // All four hold a port of ours; only ours may die.
  const out = selectOwnedListeners(['101', '102', '103', '104'], procs, FINGERPRINTS, new Set());
  assert.deepEqual(out.map((r) => r.pid), [101, 104]);
});

test('selectOwnedListeners ignores fingerprinted processes that are not on the port', () => {
  const procs = [
    { pid: 201, command: `${paths.dataRoot()}/backend-venv/bin/python main.py ${tag}` },
    { pid: 202, command: `${paths.dataRoot()}/backend-venv/bin/python -m uvicorn ${tag}` },
  ];
  const out = selectOwnedListeners([202], procs, FINGERPRINTS, new Set());
  assert.deepEqual(out.map((r) => r.pid), [202]);
});

test('selectOwnedListeners never selects the excluded pids (ourselves, our ancestors)', () => {
  const procs = [{ pid: 301, command: `electron ${paths.appSourceRoot()}/main.js ${tag}` }];
  assert.deepEqual(selectOwnedListeners([301], procs, FINGERPRINTS, new Set([301])), []);
  assert.deepEqual(selectOwnedListeners([301], procs, FINGERPRINTS, [301]), []);
});

test('selectOwnedListeners is empty for no listeners, no fingerprints, or no listing', () => {
  const procs = [{ pid: 401, command: tag }];
  assert.deepEqual(selectOwnedListeners([], procs, FINGERPRINTS, new Set()), []);
  assert.deepEqual(selectOwnedListeners(['x', null], procs, FINGERPRINTS, new Set()), []);
  assert.deepEqual(selectOwnedListeners([401], procs, [], new Set()), []);
  assert.deepEqual(selectOwnedListeners([401], null, FINGERPRINTS, new Set()), []);
  assert.deepEqual(selectOwnedListeners([401], [], FINGERPRINTS, new Set()), []);
});

test('ollamaOrigins names the local client origins only, never a wildcard', () => {
  assert.equal(ollamaOrigins(3000), 'http://localhost:3000,http://127.0.0.1:3000');
  assert.equal(ollamaOrigins(3004), 'http://localhost:3004,http://127.0.0.1:3004');
  assert.equal(ollamaOrigins('nope'), 'http://localhost:3000,http://127.0.0.1:3000');
  assert.doesNotMatch(ollamaOrigins(3000), /\*/);
});
