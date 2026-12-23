/**
 * The service URLs a desktop app's own processes must use, derived from the
 * ports the launcher actually resolved (port-registry.js).
 *
 * The packaged client is built once with the preferred ports
 * (scripts/build-client.sh: 8000 / 8765), and `next build` inlines
 * `NEXT_PUBLIC_*` into the browser bundle and into server code alike, so
 * setting those two at spawn time changes nothing. When a preferred port is
 * taken (another desktop app, a dev stack) the client would call whoever
 * holds it. The launcher therefore also passes the resolved URLs under
 * names Next reads at run time:
 *
 *   LATENTLAB_RUNTIME_API_URL / LATENTLAB_RUNTIME_WEBSOCKET_URL
 *       served to the page by the client's /api/runtime-config script and
 *       read before the baked constants (client/src/lib/runtimeConfig.ts);
 *   INTERNAL_API_URL
 *       what the client's server-side fetches use.
 *
 * Pure: no Electron, no filesystem. Unit-tested in test/runtime-urls.test.js.
 */

const DEFAULT_CLIENT_PORT = 3000;

function assertPort(name, value) {
  if (!Number.isInteger(value) || value < 1 || value > 65535) {
    throw new Error(`runtime-urls: ${name} is not a port: ${value}`);
  }
}

/**
 * Environment for the Next.js standalone server.
 * @param {{appServer: number, processingServerWs: number, client: number}} ports
 */
function clientUrlEnv(ports) {
  assertPort('appServer', ports.appServer);
  assertPort('processingServerWs', ports.processingServerWs);
  assertPort('client', ports.client);
  const apiUrl = `http://localhost:${ports.appServer}`;
  const websocketUrl = `ws://localhost:${ports.processingServerWs}`;
  return {
    // Run-time names: these are the ones that take effect.
    LATENTLAB_RUNTIME_API_URL: apiUrl,
    LATENTLAB_RUNTIME_WEBSOCKET_URL: websocketUrl,
    INTERNAL_API_URL: apiUrl,
    // Baked at build time; kept in step for anything that reads the
    // environment dynamically.
    NEXT_PUBLIC_API_URL: apiUrl,
    NEXT_PUBLIC_WEBSOCKET_URL: websocketUrl,
    NEXTAUTH_URL: `http://localhost:${ports.client}`,
  };
}

/**
 * Let the app server accept the page's origin when the client is not on its
 * preferred port. The app's own window enforces the same-origin policy like
 * any browser (main.js: webSecurity on), the same pages are opened in an
 * ordinary browser too (device-code approval), and the server's built-in
 * allowlist names :3000 only.
 */
function applyClientCorsOrigin(env, clientPort) {
  assertPort('client', clientPort);
  if (clientPort === DEFAULT_CLIENT_PORT) return env;
  const wanted = [`http://localhost:${clientPort}`, `http://127.0.0.1:${clientPort}`];
  const have = (env.CORS_ORIGINS || '')
    .split(',')
    .map((o) => o.trim())
    .filter(Boolean);
  for (const origin of wanted) {
    if (!have.includes(origin)) have.push(origin);
  }
  env.CORS_ORIGINS = have.join(',');
  return env;
}

module.exports = { clientUrlEnv, applyClientCorsOrigin, DEFAULT_CLIENT_PORT };
