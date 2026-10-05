/**
 * Unit tests for native/orphan-cleanup.js
 *
 * These tests cover the pure-logic pieces (`buildFingerprints`,
 * `selectOrphans`) that don't touch the OS, plus the env-var tagging side
 * effect of `tagCurrentProcess`. The actual ps-scanning + kill path is
 * I/O bound and macOS-specific (`ps -E` is BSD syntax) so it's exercised
 * end-to-end during `make run electron-dev`, not in this suite.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

// We need paths.init() before requiring orphan-cleanup, since buildFingerprints
// reads paths.dataRoot/appSourceRoot/binDir. Stub electron's `app` shape.
const fakeElectronApp = {
  isPackaged: false,
  getPath(_name) {
    return '/tmp/latentlab-test-userdata';
  },
};

const paths = require('../native/paths');
paths.init(fakeElectronApp);

const orphanCleanup = require('../native/orphan-cleanup');
const { buildFingerprints, selectOrphans, LATENTLAB_INSTANCE_VAR } = orphanCleanup;

test('LATENTLAB_INSTANCE_VAR is exported as expected', () => {
  assert.equal(LATENTLAB_INSTANCE_VAR, 'LATENTLAB_INSTANCE');
});

test('tagCurrentProcess writes LATENTLAB_INSTANCE=<dataRoot> on the parent env', () => {
  const before = process.env[LATENTLAB_INSTANCE_VAR];
  delete process.env[LATENTLAB_INSTANCE_VAR];
  try {
    orphanCleanup.tagCurrentProcess();
    assert.equal(process.env[LATENTLAB_INSTANCE_VAR], paths.dataRoot());
  } finally {
    if (before === undefined) delete process.env[LATENTLAB_INSTANCE_VAR];
    else process.env[LATENTLAB_INSTANCE_VAR] = before;
  }
});

test('buildFingerprints includes the tag, dataRoot, appSourceRoot, and binDir', () => {
  const fps = buildFingerprints();
  // tag with our instance root
  assert.ok(
    fps.includes(`${LATENTLAB_INSTANCE_VAR}=${paths.dataRoot()}`),
    'expected tag fingerprint with dataRoot',
  );
  // path-based fingerprints
  assert.ok(fps.includes(paths.dataRoot()), 'expected dataRoot fingerprint');
  assert.ok(fps.includes(paths.appSourceRoot()), 'expected appSourceRoot fingerprint');
  assert.ok(fps.includes(paths.binDir()), 'expected binDir fingerprint');
});

test('buildFingerprints deduplicates overlapping fragments', () => {
  const fps = buildFingerprints();
  assert.equal(new Set(fps).size, fps.length, 'fingerprints should be unique');
});

// ----- selectOrphans -----

const tag = `${LATENTLAB_INSTANCE_VAR}=${paths.dataRoot()}`;

const STD_FINGERPRINTS = [
  tag,
  paths.dataRoot(),
  paths.appSourceRoot(),
  paths.binDir(),
];

test('selectOrphans matches a process tagged with LATENTLAB_INSTANCE', () => {
  const procs = [
    { pid: 1001, command: `python -m uvicorn main:app PATH=/usr/bin ${tag}` },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set());
  assert.equal(out.length, 1);
  assert.equal(out[0].pid, 1001);
});

test('selectOrphans matches by dataRoot path even when tag is absent', () => {
  // simulates a pre-fix orphan whose env doesn't have the tag
  const procs = [
    {
      pid: 2002,
      command: `${paths.dataRoot()}/backend-venv/bin/python -m uvicorn main:app`,
    },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set());
  assert.equal(out.length, 1);
  assert.equal(out[0].pid, 2002);
});

test('selectOrphans matches postgres by data-dir path in -D flag', () => {
  const procs = [
    {
      pid: 3003,
      command: `/opt/homebrew/opt/postgresql@16/bin/postgres -D ${paths.dataRoot()}/pgdata -p 5433`,
    },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set());
  assert.equal(out.length, 1);
  assert.equal(out[0].pid, 3003);
});

test('selectOrphans leaves unrelated processes alone', () => {
  const procs = [
    { pid: 4001, command: '/Applications/Slack.app/Contents/MacOS/Slack' },
    { pid: 4002, command: 'node /opt/some-other-app/server.js PORT=3000' },
    { pid: 4003, command: '/Applications/Ollama.app/Contents/Resources/ollama serve' },
    { pid: 4004, command: 'postgres -D /Library/PostgreSQL/16/data -p 5432' },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set());
  assert.deepEqual(out, []);
});

test('selectOrphans excludes pids in the excludedPids set (own ancestor chain)', () => {
  const ours = { pid: 5005, command: `electron ${paths.appSourceRoot()}/main.js` };
  const procs = [
    ours,
    { pid: 5006, command: `${paths.dataRoot()}/backend-venv/bin/python main.py` },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set([5005]));
  assert.equal(out.length, 1);
  assert.equal(out[0].pid, 5006);
});

test('selectOrphans accepts an array of excludedPids in addition to Set', () => {
  const procs = [
    { pid: 6001, command: `node ${paths.appSourceRoot()}/foo.js` },
    { pid: 6002, command: `node ${paths.appSourceRoot()}/bar.js` },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, [6001]);
  assert.equal(out.length, 1);
  assert.equal(out[0].pid, 6002);
});

test('selectOrphans returns empty for empty/invalid inputs', () => {
  assert.deepEqual(selectOrphans([], STD_FINGERPRINTS, new Set()), []);
  assert.deepEqual(selectOrphans(null, STD_FINGERPRINTS, new Set()), []);
  assert.deepEqual(selectOrphans([{ pid: 1, command: tag }], [], new Set()), []);
  assert.deepEqual(selectOrphans([{ pid: 1, command: tag }], null, new Set()), []);
});

test('selectOrphans skips malformed rows', () => {
  const procs = [
    null,
    {},
    { pid: 'NaN', command: tag },
    { pid: 1, command: null },
    { pid: 2, command: tag }, // valid
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set());
  assert.equal(out.length, 1);
  assert.equal(out[0].pid, 2);
});

test('selectOrphans ignores empty-string fingerprints (does not match every command)', () => {
  const procs = [
    { pid: 7001, command: '/Applications/Slack.app/Contents/MacOS/Slack' },
  ];
  const out = selectOrphans(procs, ['', null, undefined], new Set());
  assert.deepEqual(out, []);
});

test('selectOrphans matches a packaged-app standalone Next.js client', () => {
  // simulates the client process in a packaged build
  const standalone = path.join(paths.appSourceRoot(), 'client-standalone', 'server.js');
  const procs = [
    { pid: 8001, command: `/opt/homebrew/bin/node ${standalone} ${tag}` },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set());
  assert.equal(out.length, 1);
});

test('selectOrphans matches the bash-launched parser script', () => {
  const procs = [
    {
      pid: 9001,
      command: `/bin/bash ${paths.appSourceRoot()}/ocr_parser_service/run_native.sh`,
    },
  ];
  const out = selectOrphans(procs, STD_FINGERPRINTS, new Set());
  assert.equal(out.length, 1);
});
