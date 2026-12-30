/**
 * main.js wires native/window-policy.js into the main window. The policy
 * itself is unit-tested in window-policy.test.js; these pins keep the wiring
 * on the Electron 45 API shapes:
 *
 *   - `will-navigate` reads the URL off the event (45 deprecated the
 *     listener's separate `url` argument) and blocks anything the policy
 *     does not `allow`;
 *   - `setWindowOpenHandler` always answers `deny` — a window.open or
 *     target=_blank link is routed through the same policy, never a second
 *     BrowserWindow.
 */
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');

const src = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');

test('will-navigate takes the URL from the event and routes it through the policy', () => {
  const m = src.match(/webContents\.on\('will-navigate', \(event\) => \{([\s\S]*?)\n  \}\);/);
  assert.ok(m, 'main.js registers a will-navigate listener with the event as its only argument');
  const body = m[1];
  assert.match(body, /const url = event\.url;/);
  assert.match(body, /classifyNavigation\(url, origins\) === 'allow'\) return;/);
  assert.match(body, /event\.preventDefault\(\);/);
  assert.match(body, /openUrlOutsideWindow\(url, origins\);/);
  // The deprecated second argument is not relied on anywhere.
  assert.doesNotMatch(src, /'will-navigate', \(event, url\)/);
});

test('window.open and target=_blank never open a second window', () => {
  const m = src.match(/setWindowOpenHandler\(\(\{ url \}\) => \{([\s\S]*?)\n  \}\);/);
  assert.ok(m, 'main.js installs a window open handler');
  assert.match(m[1], /openUrlOutsideWindow\(url, origins\);/);
  assert.match(m[1], /return \{ action: 'deny' \};/);
});

test('the main window keeps the hardened web preferences', () => {
  const m = src.match(/function createMainWindow\(clientPort\) \{([\s\S]*?)\n\}/);
  assert.ok(m);
  for (const pref of ['nodeIntegration: false', 'contextIsolation: true', 'webSecurity: true', 'sandbox: true']) {
    assert.ok(m[1].includes(pref), `createMainWindow sets ${pref}`);
  }
});
