/**
 * MinIO lifecycle manager for native Electron deployment.
 *
 * Runs a bundled or system-installed MinIO binary as a managed child process.
 * Uses the same OBJECT_STORAGE_TYPE=minio code path as Docker deployments.
 */

const path = require('path');
const fs = require('fs');
const paths = require('./paths');
const { spawnService, stopProcess, waitForHttp, runCapture, findCommand, withPathedEnv } = require('./process-utils');

const portRegistry = require('./port-registry');

const DEFAULT_MINIO_PORT = 9000;
const DEFAULT_MINIO_CONSOLE_PORT = 9001;
const MINIO_USER = 'minioadmin';
const MINIO_PASSWORD = 'minioadmin';
// STORAGE_NAME wins when the launcher's environment sets it, so the bucket
// created here is the one the Python services are told to use.
const BUCKET_NAME = process.env.STORAGE_NAME || 'latent-lab-dataset-bucket';

/** Return the active API port (resolved dynamically, or the default). */
function getPort() {
  try { return portRegistry.get('minio'); } catch (_) { return DEFAULT_MINIO_PORT; }
}

/** Return the active console port (resolved dynamically, or the default). */
function getConsolePort() {
  try { return portRegistry.get('minioConsole'); } catch (_) { return DEFAULT_MINIO_CONSOLE_PORT; }
}

let _process = null;
let _log = console.log;

function setLogger(logger) {
  _log = logger;
}

/** Resolve path to the MinIO server binary. */
function findMinioBinary() {
  // 1. Bundled
  const bundled = path.join(paths.binDir(), 'minio');
  if (fs.existsSync(bundled)) {
    // Ensure executable
    try { fs.chmodSync(bundled, '755'); } catch (_) {}
    return bundled;
  }

  // 2. Homebrew / PATH
  const candidates = [
    '/opt/homebrew/bin/minio',
    '/usr/local/bin/minio',
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }

  return findCommand('minio');
}

/** Resolve path to the MinIO client (mc) binary. */
function findMcBinary() {
  const bundled = path.join(paths.binDir(), 'mc');
  if (fs.existsSync(bundled)) {
    try { fs.chmodSync(bundled, '755'); } catch (_) {}
    return bundled;
  }

  const candidates = [
    '/opt/homebrew/bin/mc',
    '/usr/local/bin/mc',
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }

  return findCommand('mc');
}

/** Check if MinIO binary is available. */
function isAvailable() {
  return findMinioBinary() !== null;
}

/** Check if our MinIO instance is already running. */
async function isRunning() {
  try {
    await new Promise((resolve, reject) => {
      const req = require('http').get(`http://127.0.0.1:${getPort()}/minio/health/live`, (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      });
      req.on('error', () => reject());
      req.setTimeout(2000, () => { req.destroy(); reject(); });
    });
    return true;
  } catch (_) {
    return false;
  }
}

/** Start MinIO server. */
async function start() {
  if (await isRunning()) {
    _log('[MINIO] Already running');
    return;
  }

  const minioBin = findMinioBinary();
  if (!minioBin) {
    throw new Error('MinIO binary not found. Ensure it is bundled in bin/ or installed via Homebrew.');
  }

  const dataDir = paths.minioDataDir();
  fs.mkdirSync(dataDir, { recursive: true });

  _log(`[MINIO] Starting server (data: ${dataDir})...`);

  const env = {
    ...process.env,
    MINIO_ROOT_USER: MINIO_USER,
    MINIO_ROOT_PASSWORD: MINIO_PASSWORD,
  };

  _process = spawnService(
    minioBin,
    ['server', dataDir, '--address', `:${getPort()}`, '--console-address', `:${getConsolePort()}`],
    { env },
    _log
  );

  _process.on('exit', (code) => {
    _log(`[MINIO] Process exited with code ${code}`);
    _process = null;
  });

  // Wait for MinIO to be ready
  await waitForHttp(`http://127.0.0.1:${getPort()}/minio/health/live`, 30000);
  _log(`[MINIO] Server running on port ${getPort()}`);
}

/** Ensure the default bucket exists. */
async function ensureBucket() {
  const mc = findMcBinary();
  if (!mc) {
    _log('[MINIO] mc binary not found, attempting bucket creation via MinIO API...');
    // Fall back to HTTP PUT to create bucket
    await createBucketViaHttp();
    return;
  }

  try {
    const env = withPathedEnv(process.env);

    // Set alias
    await runCapture(mc, [
      'alias', 'set', 'local',
      `http://localhost:${getPort()}`,
      MINIO_USER, MINIO_PASSWORD,
    ], { env });

    // Check if bucket exists
    try {
      await runCapture(mc, ['ls', `local/${BUCKET_NAME}`], { env });
      _log(`[MINIO] Bucket '${BUCKET_NAME}' already exists`);
      return;
    } catch (_) {
      // Bucket doesn't exist, create it
    }

    await runCapture(mc, ['mb', `local/${BUCKET_NAME}`], { env });
    _log(`[MINIO] Created bucket '${BUCKET_NAME}'`);

    // Set public read policy (same as Docker createbuckets service)
    await runCapture(mc, ['anonymous', 'set', 'download', `local/${BUCKET_NAME}`], { env });
    _log(`[MINIO] Set public download policy on '${BUCKET_NAME}'`);
  } catch (err) {
    _log(`[MINIO] mc bucket setup failed: ${err.message}, trying HTTP fallback...`);
    await createBucketViaHttp();
  }
}

/** Create bucket via HTTP PUT (fallback if mc is unavailable). */
function createBucketViaHttp() {
  return new Promise((resolve, reject) => {
    const http = require('http');
    const options = {
      hostname: '127.0.0.1',
      port: getPort(),
      path: `/${BUCKET_NAME}`,
      method: 'PUT',
      headers: {
        'Authorization': `Basic ${Buffer.from(`${MINIO_USER}:${MINIO_PASSWORD}`).toString('base64')}`,
      },
    };
    const req = http.request(options, (res) => {
      res.resume();
      if (res.statusCode === 200 || res.statusCode === 409) {
        _log(`[MINIO] Bucket ensured via HTTP (status: ${res.statusCode})`);
        resolve();
      } else {
        reject(new Error(`Bucket creation failed: HTTP ${res.statusCode}`));
      }
    });
    req.on('error', reject);
    req.end();
  });
}

/** Stop MinIO server. */
async function stop() {
  if (!_process) {
    _log('[MINIO] Not running');
    return;
  }
  await stopProcess(_process, 'MinIO', 5000, _log);
  _process = null;
}

module.exports = {
  MINIO_PORT: DEFAULT_MINIO_PORT,  // Preferred default — use getPort() for resolved port
  getPort,
  getConsolePort,
  MINIO_USER,
  MINIO_PASSWORD,
  BUCKET_NAME,
  setLogger,
  isAvailable,
  isRunning,
  start,
  ensureBucket,
  stop,
};
