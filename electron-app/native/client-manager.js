/**
 * Next.js client lifecycle manager for native Electron deployment.
 *
 * Serves the pre-built Next.js standalone app using Node.js (the app's own
 * executable in Node mode — see clientRuntime). Same build output as the Docker client service.
 */

const path = require('path');
const fs = require('fs');
const paths = require('./paths');
const { spawnService, stopProcess, waitForHttp, withPathedEnv } = require('./process-utils');

const portRegistry = require('./port-registry');
const { clientUrlEnv } = require('./runtime-urls');

const DEFAULT_CLIENT_PORT = 3000;

/** Return the active port (resolved dynamically, or the default). */
function getPort() {
  try { return portRegistry.get('client'); } catch (_) { return DEFAULT_CLIENT_PORT; }
}

let _process = null;
let _log = console.log;

function setLogger(logger) {
  _log = logger;
}

/**
 * How to run the standalone Next.js server: the app's own executable in Node
 * mode. `ELECTRON_RUN_AS_NODE=1` is what makes it Node; WITHOUT it the
 * executable is the app, so spawning it with `server.js` opened a second
 * filescape, which opened a third, and so on until the machine gave up. That
 * was every Mac without a Homebrew Node — the launcher used to prefer
 * `/opt/homebrew/bin/node` / `/usr/local/bin/node` and only then fall back to
 * `process.execPath`, bare. One runtime for everyone now: the Node the app
 * ships (Electron 45 → Node 24), not whichever version a machine has. A new
 * Electron major brings a new Node: check what it is with
 * `ELECTRON_RUN_AS_NODE=1 node_modules/.bin/electron -p process.versions.node`
 * and that the standalone server and `sharp` (Node ≥ 20.9) still run on it
 * before bumping `electron` in package.json.
 */
function clientRuntime(execPath = process.execPath) {
  return { bin: execPath, env: { ELECTRON_RUN_AS_NODE: '1' } };
}

/** Check if the pre-built standalone client exists. */
function isClientBuilt() {
  const standaloneDir = paths.clientStandaloneDir();
  const serverJs = path.join(standaloneDir, 'server.js');
  return fs.existsSync(serverJs);
}

/** Start the Next.js standalone server. */
async function start() {
  if (_process) {
    _log('[CLIENT] Already running');
    return;
  }

  const standaloneDir = paths.clientStandaloneDir();
  const serverJs = path.join(standaloneDir, 'server.js');

  if (!fs.existsSync(serverJs)) {
    throw new Error(
      `Next.js standalone build not found at ${standaloneDir}. ` +
      `Run 'cd client && pnpm build' first, or ensure the client is pre-built in the packaged app.`
    );
  }

  const runtime = clientRuntime();
  const nodeBin = runtime.bin;
  const port = getPort();
  _log(`[CLIENT] Starting Next.js standalone on port ${port} (node: ${nodeBin})...`);

  // Build environment for the client
  const env = { ...process.env, ...runtime.env };
  env.PORT = String(port);
  // Loopback only: the app's own window is the one client of this server.
  // On 0.0.0.0 every device on the LAN could reach the signed-in session.
  env.HOSTNAME = '127.0.0.1';

  // Read .env for NEXT_PUBLIC_* and auth vars
  const envFile = paths.envFilePath();
  if (fs.existsSync(envFile)) {
    const lines = fs.readFileSync(envFile, 'utf8').split('\n');
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith('#')) continue;
      const eq = trimmed.indexOf('=');
      if (eq === -1) continue;
      const key = trimmed.slice(0, eq).trim();
      const val = trimmed.slice(eq + 1).trim().replace(/^['"]|['"]$/g, '');
      // Pass through relevant env vars
      if (key.startsWith('NEXT') || key.startsWith('AUTH') || key === 'NODE_ENV') {
        env[key] = val;
      }
    }
  }

  // Hand the client the ports that were actually resolved. The .env file
  // and the build carry the preferred defaults; see runtime-urls.js for why
  // the NEXT_PUBLIC_* names alone are not enough.
  try {
    Object.assign(env, clientUrlEnv({
      appServer: portRegistry.get('appServer'),
      processingServerWs: portRegistry.get('processingServerWs'),
      client: port,
    }));
  } catch (_) {
    // Port registry not resolved yet (shouldn't happen during normal startup)
  }

  _process = spawnService(
    nodeBin,
    [serverJs],
    { cwd: standaloneDir, env },
    _log
  );

  _process.on('exit', (code) => {
    _log(`[CLIENT] Exited with code ${code}`);
    _process = null;
  });

  await waitForHttp(`http://127.0.0.1:${port}/app`, 60000, 1500);
  _log('[CLIENT] Running');
}

/** Stop the Next.js server. */
async function stop() {
  if (!_process) {
    _log('[CLIENT] Not running');
    return;
  }
  await stopProcess(_process, 'client', 5000, _log);
  _process = null;
}

module.exports = {
  CLIENT_PORT: DEFAULT_CLIENT_PORT,  // Preferred default — use getPort() for resolved port
  getPort,
  clientRuntime,
  setLogger,
  isClientBuilt,
  start,
  stop,
};
