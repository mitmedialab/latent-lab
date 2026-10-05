/**
 * Next.js client lifecycle manager for native Electron deployment.
 *
 * Serves the pre-built Next.js standalone app using Node.js (from Electron's
 * bundled Node or system Node). Same build output as the Docker client service.
 */

const path = require('path');
const fs = require('fs');
const paths = require('./paths');
const { spawnService, stopProcess, waitForHttp, withPathedEnv } = require('./process-utils');

const portRegistry = require('./port-registry');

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

/** Find the Node.js binary to use for serving the client. */
function findNodeBinary() {
  // Prefer system Node if available, since Electron's Node may have
  // incompatible module paths. The standalone Next.js server is plain Node.
  const candidates = [
    '/opt/homebrew/bin/node',
    '/usr/local/bin/node',
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }

  // Fall back to Electron's own Node binary
  return process.execPath;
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

  const nodeBin = findNodeBinary();
  const port = getPort();
  _log(`[CLIENT] Starting Next.js standalone on port ${port} (node: ${nodeBin})...`);

  // Build environment for the client
  const env = { ...process.env };
  env.PORT = String(port);
  env.HOSTNAME = '0.0.0.0';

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

  // Override NEXT_PUBLIC_* with resolved ports from the port registry.
  // The .env file has preferred defaults, but at runtime the actual ports
  // may differ if the preferred ones were busy.
  try {
    const appServerPort = portRegistry.get('appServer');
    const wsPort = portRegistry.get('processingServerWs');
    env.NEXT_PUBLIC_API_URL = `http://localhost:${appServerPort}`;
    env.NEXT_PUBLIC_WEBSOCKET_URL = `ws://localhost:${wsPort}`;
    env.NEXTAUTH_URL = `http://localhost:${port}`;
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
  setLogger,
  isClientBuilt,
  start,
  stop,
};
