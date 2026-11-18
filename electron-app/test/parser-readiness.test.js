/**
 * Unit tests for native/parser-readiness.js — what the launcher reports
 * about the OCR parser, with a fake child process and a fake health probe.
 * No Electron, no parser install.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const { EventEmitter } = require('node:events');

const readiness = require('../native/parser-readiness');

// A data root with a space in it, like ~/Library/Application Support.
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'parser readiness '));
test.after(() => fs.rmSync(tmp, { recursive: true, force: true }));

function fakeChild() {
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  return child;
}

function collectLogs() {
  const out = [];
  const err = [];
  return { out, err, log: (m) => out.push(m), logError: (m) => err.push(m) };
}

let n = 0;
const statusFile = () => path.join(tmp, `status-${++n}`, 'parser-status.json');

test('status file lives in the data root and round-trips', () => {
  const file = readiness.statusFilePath(tmp);
  assert.equal(file, path.join(tmp, 'parser-status.json'));
  assert.equal(readiness.writeStatus(file, { state: 'starting', phase: 'x' }), true);
  const status = readiness.readStatus(file);
  assert.equal(status.state, 'starting');
  assert.equal(status.phase, 'x');
  assert.ok(!Number.isNaN(Date.parse(status.updated_at)));
  assert.deepEqual(fs.readdirSync(tmp).filter((f) => f.endsWith('.tmp')), []);
});

test('writeStatus never throws on an unwritable path', () => {
  const blocker = path.join(tmp, 'a-file');
  fs.writeFileSync(blocker, '');
  assert.equal(readiness.writeStatus(path.join(blocker, 'x', 'parser-status.json'), { state: 'ready' }), false);
});

test('parsePhase reads the last announced set-up phase', () => {
  assert.equal(readiness.parsePhase('noise\nPARSER_SETUP_PHASE: upgrading pip\n'), 'upgrading pip');
  assert.equal(
    readiness.parsePhase('PARSER_SETUP_PHASE: a\nmore\nPARSER_SETUP_PHASE: installing dependencies\n'),
    'installing dependencies'
  );
  assert.equal(readiness.parsePhase('Collecting torch'), null);
});

test('waitForParser: ready once the probe answers', async () => {
  const child = fakeChild();
  let calls = 0;
  const result = await readiness.waitForParser({
    child,
    probe: async () => ++calls >= 3,
    intervalMs: 1,
  });
  assert.equal(result.state, 'ready');
  assert.equal(calls, 3);
  assert.equal(child.listenerCount('exit'), 0);
});

test('waitForParser: an early exit wins over the probe', async () => {
  const child = fakeChild();
  const waiting = readiness.waitForParser({ child, probe: async () => false, intervalMs: 5 });
  setTimeout(() => child.emit('exit', 1, null), 10);
  const result = await waiting;
  assert.equal(result.state, 'exited');
  assert.equal(result.code, 1);
});

test('waitForParser: a spawn error is an exit', async () => {
  const child = fakeChild();
  const waiting = readiness.waitForParser({ child, probe: async () => false, intervalMs: 5 });
  setTimeout(() => child.emit('error', new Error('spawn /bin/bash ENOENT')), 5);
  const result = await waiting;
  assert.equal(result.state, 'exited');
  assert.match(result.error, /ENOENT/);
});

test('waitForParser: gives up at the timeout, and a throwing probe is "not yet"', async () => {
  const child = fakeChild();
  const result = await readiness.waitForParser({
    child,
    probe: async () => { throw new Error('boom'); },
    intervalMs: 1,
    timeoutMs: 15,
  });
  assert.equal(result.state, 'timeout');
});

test('superviseParser: the exact failure from the field is reported as a failure', async () => {
  const child = fakeChild();
  const file = statusFile();
  const logs = collectLogs();
  const supervising = readiness.superviseParser({
    child, statusFile: file, probe: async () => false, intervalMs: 5, ...logs,
  });
  assert.equal(readiness.readStatus(file).state, 'starting');
  child.stderr.emit('data', Buffer.from('run_native.sh: line 122: /Users/someone/Library/Application: No such file or directory\n'));
  child.emit('exit', 1, null);

  assert.equal(await supervising, false);
  const status = readiness.readStatus(file);
  assert.equal(status.state, 'failed');
  assert.match(status.detail, /exited with code 1 before becoming healthy/);
  assert.match(status.detail, /No such file or directory/);
  assert.ok(logs.err.some((m) => /exited with code 1/.test(m)));
  assert.ok(logs.err.some((m) => /treat the parser as unavailable/.test(m)));
  assert.ok(!logs.out.some((m) => /healthy|success/i.test(m)), 'must not claim success');
});

test('superviseParser: set-up phases are recorded while starting, then ready', async () => {
  const child = fakeChild();
  const file = statusFile();
  const logs = collectLogs();
  const phases = [];
  let healthy = false;
  const supervising = readiness.superviseParser({
    child, statusFile: file, probe: async () => healthy, intervalMs: 2,
    onPhase: (p) => phases.push(p), ...logs,
  });
  child.stdout.emit('data', Buffer.from('PARSER_SETUP_PHASE: downloading and installing dependencies (several GB)\n'));
  const mid = readiness.readStatus(file);
  assert.equal(mid.state, 'starting');
  assert.match(mid.phase, /several GB/);
  healthy = true;

  assert.equal(await supervising, true);
  assert.equal(readiness.readStatus(file).state, 'ready');
  assert.deepEqual(phases, ['downloading and installing dependencies (several GB)']);
  assert.ok(logs.out.some((m) => /is healthy/.test(m)));
  assert.equal(logs.err.length, 0);
});

test('superviseParser: a parser that dies after becoming ready flips to failed', async () => {
  const child = fakeChild();
  const file = statusFile();
  const logs = collectLogs();
  assert.equal(await readiness.superviseParser({
    child, statusFile: file, probe: async () => true, intervalMs: 1, ...logs,
  }), true);
  child.emit('exit', null, 'SIGKILL');
  const status = readiness.readStatus(file);
  assert.equal(status.state, 'failed');
  assert.match(status.detail, /stopped after start-up \(signal SIGKILL\)/);
  assert.equal(logs.err.length, 1);
});

test('superviseParser: a timeout is a failure', async () => {
  const child = fakeChild();
  const file = statusFile();
  const logs = collectLogs();
  assert.equal(await readiness.superviseParser({
    child, statusFile: file, probe: async () => false, intervalMs: 1, timeoutMs: 10, ...logs,
  }), false);
  const status = readiness.readStatus(file);
  assert.equal(status.state, 'failed');
  assert.match(status.detail, /did not answer its health check/);
});

test('httpProbe: false when nothing listens, true on a 200', async () => {
  const http = require('node:http');
  const server = http.createServer((req, res) => {
    res.statusCode = req.url === '/health' ? 200 : 503;
    res.end('{}');
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  try {
    assert.equal(await readiness.httpProbe(`http://127.0.0.1:${port}/health`), true);
    assert.equal(await readiness.httpProbe(`http://127.0.0.1:${port}/other`), false);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
  assert.equal(await readiness.httpProbe(`http://127.0.0.1:${port}/health`, 500), false);
});

test('the servers are told where the status file is', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'native', 'python-manager.js'), 'utf8');
  assert.match(src, /env\.OCR_PARSER_STATUS_FILE = path\.join\(paths\.dataRoot\(\), 'parser-status\.json'\)/);
  assert.equal(readiness.STATUS_FILE_NAME, 'parser-status.json');
});
