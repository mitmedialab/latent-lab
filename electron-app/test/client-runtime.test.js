/**
 * The desktop app serves its client with its OWN executable in Node mode.
 *
 * Without ELECTRON_RUN_AS_NODE the executable is the app: on a Mac with no
 * Homebrew Node the launcher spawned `filescape server.js`, which opened a
 * second filescape, which opened a third. These tests pin the three things
 * that stop that: the env var, no dependence on a system Node, and the
 * single-instance lock in main.js.
 */
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const { spawnSync } = require('child_process');

const clientManager = require('../native/client-manager');

test('the client runs on the app executable, in Node mode', () => {
  const rt = clientManager.clientRuntime('/Applications/filescape.app/Contents/MacOS/filescape');
  assert.strictEqual(rt.bin, '/Applications/filescape.app/Contents/MacOS/filescape');
  assert.strictEqual(rt.env.ELECTRON_RUN_AS_NODE, '1');
});

test('defaults to this process and never to a system Node', () => {
  assert.strictEqual(clientManager.clientRuntime().bin, process.execPath);
  const src = fs.readFileSync(path.join(__dirname, '..', 'native', 'client-manager.js'), 'utf8');
  assert.doesNotMatch(src, /['"]\/opt\/homebrew\/bin\/node['"]|['"]\/usr\/local\/bin\/node['"]/);
});

test('the spawn env really carries the variable to the child', () => {
  // Node ignores ELECTRON_RUN_AS_NODE; this checks the merge order start() uses.
  const rt = clientManager.clientRuntime();
  const env = { ...process.env, ELECTRON_RUN_AS_NODE: '', ...rt.env };
  const out = spawnSync(rt.bin, ['-e', 'process.stdout.write(process.env.ELECTRON_RUN_AS_NODE)'], { env });
  assert.strictEqual(out.stdout.toString(), '1');
});

test('start() merges the runtime env into what it spawns', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'native', 'client-manager.js'), 'utf8');
  assert.match(src, /const env = \{ \.\.\.process\.env, \.\.\.runtime\.env \};/);
  assert.match(src, /const runtime = clientRuntime\(\);/);
});

test('main.js takes the single-instance lock after the data root and before starting', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  const root = src.indexOf('native.applyDataRoot(app, packagedBrand)');
  const lock = src.indexOf('app.requestSingleInstanceLock()');
  const start = src.indexOf('app.whenReady().then(startApp)');
  assert.ok(root > -1 && lock > root && start > lock);
  assert.match(src, /if \(hasInstanceLock\) app\.whenReady\(\)\.then\(startApp\);/);
  // A refused second copy must not run the shutdown sweep (app.quit would).
  assert.match(src, /if \(!hasInstanceLock\) \{[^}]*app\.exit\(0\);/s);
});
