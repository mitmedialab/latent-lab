/**
 * Unit tests for the run-time service URLs the launcher hands the packaged
 * client (native/runtime-urls.js).
 *
 * The client bundle is built with the preferred ports; these pin that a
 * launcher whose ports shifted (a second desktop app is open) passes the
 * SHIFTED ones under the names the Next server reads at run time, and that
 * client-manager.js actually goes through this module.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const { clientUrlEnv, applyClientCorsOrigin } = require('../native/runtime-urls');

test('default ports produce the URLs the client was built with', () => {
  const env = clientUrlEnv({ appServer: 8000, processingServerWs: 8765, client: 3000 });
  assert.equal(env.LATENTLAB_RUNTIME_API_URL, 'http://localhost:8000');
  assert.equal(env.LATENTLAB_RUNTIME_WEBSOCKET_URL, 'ws://localhost:8765');
  assert.equal(env.NEXTAUTH_URL, 'http://localhost:3000');
});

test('shifted ports reach every run-time name', () => {
  const env = clientUrlEnv({ appServer: 8001, processingServerWs: 8767, client: 3001 });
  assert.deepEqual(env, {
    LATENTLAB_RUNTIME_API_URL: 'http://localhost:8001',
    LATENTLAB_RUNTIME_WEBSOCKET_URL: 'ws://localhost:8767',
    INTERNAL_API_URL: 'http://localhost:8001',
    NEXT_PUBLIC_API_URL: 'http://localhost:8001',
    NEXT_PUBLIC_WEBSOCKET_URL: 'ws://localhost:8767',
    NEXTAUTH_URL: 'http://localhost:3001',
  });
  for (const value of Object.values(env)) {
    assert.ok(!/:(8000|8765|3000)\b/.test(value), `default port leaked: ${value}`);
  }
});

test('a missing or bogus port is an error, never a silent default', () => {
  assert.throws(() => clientUrlEnv({ appServer: undefined, processingServerWs: 8765, client: 3000 }));
  assert.throws(() => clientUrlEnv({ appServer: 8000, processingServerWs: '8765', client: 3000 }));
  assert.throws(() => clientUrlEnv({ appServer: 8000, processingServerWs: 8765, client: 0 }));
});

test('the preferred client port needs no extra CORS origin', () => {
  assert.equal(applyClientCorsOrigin({}, 3000).CORS_ORIGINS, undefined);
  assert.equal(applyClientCorsOrigin({ CORS_ORIGINS: 'https://x.test' }, 3000).CORS_ORIGINS, 'https://x.test');
});

test('a shifted client port is added to CORS_ORIGINS, keeping what .env set', () => {
  assert.equal(
    applyClientCorsOrigin({}, 3001).CORS_ORIGINS,
    'http://localhost:3001,http://127.0.0.1:3001',
  );
  const env = applyClientCorsOrigin({ CORS_ORIGINS: 'https://x.test, http://localhost:3001' }, 3001);
  assert.equal(env.CORS_ORIGINS, 'https://x.test,http://localhost:3001,http://127.0.0.1:3001');
});

test('the managers go through runtime-urls (wiring)', () => {
  const read = (f) => fs.readFileSync(path.join(__dirname, '..', 'native', f), 'utf8');
  const client = read('client-manager.js');
  assert.match(client, /Object\.assign\(env, clientUrlEnv\(/);
  assert.match(client, /portRegistry\.get\('appServer'\)/);
  assert.match(client, /portRegistry\.get\('processingServerWs'\)/);
  assert.match(read('python-manager.js'), /applyClientCorsOrigin\(env, clientPort\)/);
});

test('the build still bakes the preferred ports the registry starts from', () => {
  // If these drift apart, an app on its default ports would be the one
  // relying on the run-time path; keep the baked fallback correct.
  const { DEFAULTS } = require('../native/port-registry');
  const script = fs.readFileSync(path.join(__dirname, '..', 'scripts', 'build-client.sh'), 'utf8');
  assert.ok(script.includes(`NEXT_PUBLIC_API_URL="http://localhost:${DEFAULTS.appServer}"`));
  assert.ok(script.includes(`NEXT_PUBLIC_WEBSOCKET_URL="ws://localhost:${DEFAULTS.processingServerWs}"`));
});
