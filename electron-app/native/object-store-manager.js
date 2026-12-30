/**
 * Object store lifecycle manager for the native Electron deployment.
 *
 * Runs the bundled Versity Gateway (versitygw) as a managed child process: an
 * S3-compatible server whose objects are plain files under the data
 * directory (<data>/<bucket>/<key>). The Python services talk to it through
 * the same OBJECT_STORAGE_TYPE=minio code path as the Docker stacks, and they
 * create the bucket (private — ADR-083) themselves at start-up
 * (shared/storage/bootstrap.py); ensureBucket() below runs that same module
 * early so first-run setup surfaces a storage problem before the servers do.
 */

const path = require('path');
const fs = require('fs');
const paths = require('./paths');
const { spawnService, stopProcess, waitForHttp, runWithTimeout, findCommand } = require('./process-utils');
const storeCredentials = require('./store-credentials');
const { readEnvFile } = require('./env-file');

const portRegistry = require('./port-registry');

const DEFAULT_PORT = 9000;
const HEALTH_PATH = '/health';
// Root credentials of the bundled store come from `.env` (STORAGE_USER /
// STORAGE_PASSWORD, a random pair written by first-run setup —
// native/store-credentials.js); python-manager passes the same pair to the
// services. These two are only the historical MinIO defaults a `.env` that
// sets neither falls back to.
const STORAGE_USER = storeCredentials.DEFAULT_STORAGE_USER;
const STORAGE_PASSWORD = storeCredentials.DEFAULT_STORAGE_PASSWORD;
// STORAGE_NAME wins when the launcher's environment sets it, so the bucket
// prepared here is the one the Python services are told to use.
const BUCKET_NAME = process.env.STORAGE_NAME || 'latent-lab-dataset-bucket';

/** Return the active API port (resolved dynamically, or the default). */
function getPort() {
  try { return portRegistry.get('objectStore'); } catch (_) { return DEFAULT_PORT; }
}

let _process = null;
let _log = console.log;

function setLogger(logger) {
  _log = logger;
}

/** Resolve the versitygw binary: bundled first, then Homebrew / PATH. */
function findBinary() {
  const bundled = path.join(paths.binDir(), 'versitygw');
  if (fs.existsSync(bundled)) {
    try { fs.chmodSync(bundled, '755'); } catch (_) {}
    return bundled;
  }
  for (const p of ['/opt/homebrew/bin/versitygw', '/usr/local/bin/versitygw']) {
    if (fs.existsSync(p)) return p;
  }
  return findCommand('versitygw');
}

/** Check if the object store binary is available. */
function isAvailable() {
  return findBinary() !== null;
}

function healthUrl() {
  return `http://127.0.0.1:${getPort()}${HEALTH_PATH}`;
}

/** Check if our object store instance is already running. */
async function isRunning() {
  try {
    await new Promise((resolve, reject) => {
      const req = require('http').get(healthUrl(), (res) => {
        res.resume();
        res.statusCode === 200 ? resolve() : reject(new Error(`status ${res.statusCode}`));
      });
      req.on('error', reject);
      req.setTimeout(2000, () => { req.destroy(); reject(new Error('timeout')); });
    });
    return true;
  } catch (_) {
    return false;
  }
}

/** Start the object store. */
async function start() {
  if (await isRunning()) {
    _log('[STORE] Already running');
    return;
  }

  const bin = findBinary();
  if (!bin) {
    throw new Error('versitygw binary not found. Ensure it is bundled in bin/ (scripts/download-binaries.sh object-store).');
  }

  const dataDir = paths.objectStoreDataDir();
  fs.mkdirSync(dataDir, { recursive: true });

  _log(`[STORE] Starting Versity Gateway (data: ${dataDir})...`);

  const creds = storeCredentials.storageCredentialsFromEnv(readEnvFile(paths.envFilePath()), { log: _log });
  const env = {
    ...process.env,
    ROOT_ACCESS_KEY: creds.user,
    ROOT_SECRET_KEY: creds.password,
  };

  // Loopback only: the store serves this Mac's own services and browser
  // (the Python services read it with credentials; browsers get every
  // object from the app server — ADR-083), never the LAN.
  _process = spawnService(
    bin,
    ['--port', `127.0.0.1:${getPort()}`, '--health', HEALTH_PATH, '--quiet', 'posix', dataDir],
    { env },
    _log
  );

  _process.on('exit', (code) => {
    _log(`[STORE] Process exited with code ${code}`);
    _process = null;
  });

  await waitForHttp(healthUrl(), 30000);
  _log(`[STORE] Versity Gateway running on port ${getPort()}`);
}

/**
 * Create the (private) bucket by running the services' own
 * bootstrap module in the backend venv. The servers repeat this at start-up,
 * so a missing venv (first run, before setup created it) is not an error.
 */
async function ensureBucket() {
  const python = require('./python-manager');
  if (!python.isVenvReady()) {
    _log('[STORE] Backend venv not ready yet — the servers will prepare the bucket at start-up');
    return;
  }
  const env = python.buildServiceEnv();
  await runWithTimeout(
    python.venvPython(),
    ['-m', 'shared.storage.bootstrap', '--wait', '30'],
    { cwd: paths.appSourceRoot(), env },
    60000,
    _log
  );
  _log(`[STORE] Bucket '${BUCKET_NAME}' ready`);
}

/** Stop the object store. */
async function stop() {
  if (!_process) {
    _log('[STORE] Not running');
    return;
  }
  await stopProcess(_process, 'Versity Gateway', 5000, _log);
  _process = null;
}

module.exports = {
  DEFAULT_PORT,
  getPort,
  STORAGE_USER,
  STORAGE_PASSWORD,
  BUCKET_NAME,
  setLogger,
  isAvailable,
  isRunning,
  start,
  ensureBucket,
  stop,
};
