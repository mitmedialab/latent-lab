/**
 * Python venv and backend service manager for native Electron deployment.
 *
 * Uses the bundled `uv` binary to install a managed Python 3.12 and create
 * a shared venv for app-server and processing-server, then spawns them as
 * managed child processes using the same code as Docker deployments.
 *
 * In dev mode (no bundled uv), falls back to system Python discovery.
 */

const path = require('path');
const fs = require('fs');
const paths = require('./paths');
const { spawnService, stopProcess, runWithTimeout, findPython, waitForHttp, waitForPort, waitForProcessOutput, isPortListening, withPathedEnv, checkPortAvailable, killProcessesOnPort } = require('./process-utils');
const portRegistry = require('./port-registry');
const storeCredentials = require('./store-credentials');

/** Target Python version installed by uv. */
const MANAGED_PYTHON_VERSION = '3.12';

let _appServerProcess = null;
let _processingServerProcess = null;
let _log = console.log;

function setLogger(logger) {
  _log = logger;
}

// ---------------------------------------------------------------------------
// uv binary resolution
// ---------------------------------------------------------------------------

/** Path to the bundled uv binary. Returns null if not found. */
function bundledUv() {
  const uvPath = path.join(paths.binDir(), 'uv');
  return fs.existsSync(uvPath) ? uvPath : null;
}

/** Check whether we can use bundled uv (packaged app or dev with downloaded uv). */
function hasBundledUv() {
  return bundledUv() !== null;
}

// ---------------------------------------------------------------------------
// venv helpers
// ---------------------------------------------------------------------------

/** Path to the python binary inside the venv. */
function venvPython() {
  return path.join(paths.backendVenvDir(), 'bin', 'python');
}

/** Path to pip inside the venv. */
function venvPip() {
  return path.join(paths.backendVenvDir(), 'bin', 'pip');
}

/**
 * Python interpreter for the OCR parser service.
 *
 * Prefers the uv-managed backend venv's interpreter — present after
 * first-run setup even on Macs with no system Python. run_native.sh uses
 * it to create the parser's own venv (`python -m venv` from inside a venv
 * re-links to the managed base interpreter, so the parser venv bootstraps
 * cleanly). Falls back to system Python for dev checkouts where the
 * backend venv doesn't exist yet. Returns null when neither is available
 * (the parser is skipped, non-fatal).
 */
function parserPython() {
  const py = venvPython();
  if (fs.existsSync(py)) return py;
  const sys = findPython();
  return sys ? sys.command : null;
}

/** Check if the backend venv exists and has correct version. */
function isVenvReady() {
  const venvDir = paths.backendVenvDir();
  const marker = path.join(venvDir, '.version');
  const pythonBin = venvPython();

  if (!fs.existsSync(pythonBin)) return false;
  if (!fs.existsSync(marker)) return false;

  // Check version matches current app version
  const currentVersion = getAppVersion();
  const installedVersion = fs.readFileSync(marker, 'utf8').trim();
  return installedVersion === currentVersion;
}

/** Get the current app version from electron-app/package.json. */
function getAppVersion() {
  try {
    const pkgPath = path.join(__dirname, '..', 'package.json');
    const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
    return pkg.version || '0.0.0';
  } catch (_) {
    return '0.0.0';
  }
}

/**
 * The branded app this packaged build IS (ADR-074), or null for a plain
 * `electron .` dev run. `build:mac:<brand>` bakes it via electron-builder's
 * `-c.extraMetadata.brand=<brand>`, which writes the field into the packaged
 * package.json — the same file the client bundle's NEXT_PUBLIC_LATENTLAB_APP
 * was baked from, so the two can't drift.
 */
function packageBrand() {
  try {
    const pkgPath = path.join(__dirname, '..', 'package.json');
    const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
    const brand = typeof pkg.brand === 'string' ? pkg.brand.trim().toLowerCase() : '';
    return brand || null;
  } catch (_) {
    return null;
  }
}

/**
 * Pin the branded app for a packaged build (ADR-074). Pure.
 *
 * A packaged brand always wins over .env — a filescape.app must stay
 * filescape, matching its baked client bundle, its appId and its data root.
 * Filescape's "Choose Folder…" may point at any folder under the user's
 * home, so its local-folder allowlist defaults to HOME (the v2 `folder`
 * source validates against LATENTLAB_LOCAL_FOLDER_ROOTS); an explicit value
 * in .env is kept. With no packaged brand (dev run) the env is untouched.
 */
function applyAppIdentity(env, brand, home = process.env.HOME || '') {
  if (!brand) return env;
  env.LATENTLAB_APP = brand;
  if (brand === 'filescape' && !env.LATENTLAB_LOCAL_FOLDER_ROOTS && home) {
    env.LATENTLAB_LOCAL_FOLDER_ROOTS = home;
  }
  return env;
}

/**
 * Rewrite the LATENTLAB_APP line of a freshly generated .env so the runtime
 * file documents the packaged brand instead of the template default. Pure;
 * a no-op without a brand. (buildServiceEnv pins the value regardless —
 * this keeps the file a user opens truthful.)
 */
function applyBrandToEnvContent(content, brand) {
  if (!brand) return content;
  const line = `LATENTLAB_APP=${brand}`;
  if (/^LATENTLAB_APP=.*$/m.test(content)) {
    return content.replace(/^LATENTLAB_APP=.*$/m, line);
  }
  return `${content.replace(/\s*$/, '')}\n${line}\n`;
}

/**
 * Local chat model a packaged brand ships with, where it differs from the
 * template's `llama3`. filescape labels hundreds of clusters per landscape
 * with the local model; gemma3:4b answers a labelling prompt in about half
 * the time of llama3 on Apple silicon and is a smaller download.
 */
const BRAND_CHAT_MODELS = {
  filescape: 'gemma3:4b',
};

/** The chat model the env template ships; only this value is ever replaced. */
const TEMPLATE_CHAT_MODEL = 'llama3';

/** Comment line recording that the brand's chat model was applied (once). */
const BRAND_CHAT_MODEL_MARKER = '# Brand default chat model applied';

/**
 * Give a packaged brand's `.env` its own default chat model. Pure. Only the
 * template's untouched `CHAT_MODEL=llama3` line is replaced, and only once:
 * the marker comment makes a later run a no-op, so a user who sets
 * `CHAT_MODEL=llama3` back by hand keeps it. A no-op without a brand, for a
 * brand with no model of its own, and when the file sets any other model.
 */
function applyBrandChatModel(content, brand) {
  const key = typeof brand === 'string' ? brand.trim().toLowerCase() : '';
  const model = Object.prototype.hasOwnProperty.call(BRAND_CHAT_MODELS, key)
    ? BRAND_CHAT_MODELS[key]
    : null;
  if (!model || content.includes(BRAND_CHAT_MODEL_MARKER)) return content;
  const line = new RegExp(`^CHAT_MODEL=${TEMPLATE_CHAT_MODEL}[ \\t]*$`, 'm');
  if (!line.test(content)) return content;
  return content.replace(line, `${BRAND_CHAT_MODEL_MARKER} (${key})\nCHAT_MODEL=${model}`);
}

// ---------------------------------------------------------------------------
// Environment for uv commands
// ---------------------------------------------------------------------------

/** Build env vars for uv commands (python install + venv + pip install). */
function uvEnv() {
  const pythonDir = paths.managedPythonDir();
  return {
    env: {
      ...withPathedEnv(process.env),
      VIRTUAL_ENV: paths.backendVenvDir(),
      // Tell uv where to install/find managed Python builds
      UV_PYTHON_INSTALL_DIR: pythonDir,
    },
  };
}

// ---------------------------------------------------------------------------
// Venv creation — two paths: bundled-uv (production) and fallback (dev)
// ---------------------------------------------------------------------------

/** Create (or recreate) the backend Python venv. */
async function createVenv(onProgress = null) {
  if (hasBundledUv()) {
    await createVenvWithBundledUv(onProgress);
  } else {
    await createVenvFallback(onProgress);
  }
}

/**
 * Production path: use bundled uv to install Python + create venv + install deps.
 * No system Python required.
 */
async function createVenvWithBundledUv(onProgress = null) {
  const report = (msg) => {
    _log(`[PYTHON] ${msg}`);
    if (onProgress) onProgress(msg);
  };

  const uv = bundledUv();
  const venvDir = paths.backendVenvDir();
  const sourceRoot = paths.appSourceRoot();
  const env = uvEnv();

  // Remove old venv if it exists
  if (fs.existsSync(venvDir)) {
    report('Removing old virtual environment...');
    fs.rmSync(venvDir, { recursive: true, force: true });
  }

  // Step 1: Install managed Python via uv
  report(`Installing Python ${MANAGED_PYTHON_VERSION} via uv...`);
  const pythonDir = paths.managedPythonDir();
  fs.mkdirSync(pythonDir, { recursive: true });
  await runWithTimeout(
    uv,
    ['python', 'install', MANAGED_PYTHON_VERSION, '--install-dir', pythonDir],
    { env: withPathedEnv(process.env) },
    300000, // 5 min — first download can be slow
    _log
  );

  // Step 2: Create venv using the managed Python
  report(`Creating virtual environment with Python ${MANAGED_PYTHON_VERSION}...`);
  fs.mkdirSync(venvDir, { recursive: true });
  await runWithTimeout(
    uv,
    ['venv', '--python', MANAGED_PYTHON_VERSION, venvDir],
    { env: { ...withPathedEnv(process.env), UV_PYTHON_INSTALL_DIR: pythonDir } },
    120000,
    _log
  );

  // Step 3: Install dependencies (uv pip install — same as before, but using bundled uv)
  report('Installing shared library...');
  await runWithTimeout(
    uv, ['pip', 'install', '-e', path.join(sourceRoot, 'shared')],
    env,
    120000,
    _log
  );

  report('Installing app-server dependencies (this may take several minutes)...');
  await runWithTimeout(
    uv, ['pip', 'install', '-r', path.join(sourceRoot, 'app_server', 'pyproject.toml')],
    env,
    600000,
    _log
  );

  report('Installing processing-server dependencies (this may take several minutes)...');
  await runWithTimeout(
    uv, ['pip', 'install', '-r', path.join(sourceRoot, 'processing_server', 'pyproject.toml')],
    env,
    600000,
    _log
  );

  // Write version marker
  fs.writeFileSync(path.join(venvDir, '.version'), getAppVersion());
  report('Virtual environment ready');
}

/**
 * Dev-mode fallback: use system Python + pip-installed uv (original approach).
 * Kept so developers without the bundled uv binary can still run `npm start`.
 */
async function createVenvFallback(onProgress = null) {
  const report = (msg) => {
    _log(`[PYTHON] ${msg}`);
    if (onProgress) onProgress(msg);
  };

  const python = findPython();
  if (!python) {
    throw new Error(
      'No bundled uv binary found and no system Python 3.10–3.13 available.\n' +
      'For development: brew install python@3.12\n' +
      'For packaged builds: run scripts/download-binaries.sh uv'
    );
  }

  const venvDir = paths.backendVenvDir();
  const sourceRoot = paths.appSourceRoot();

  // Remove old venv if it exists
  if (fs.existsSync(venvDir)) {
    report('Removing old virtual environment...');
    fs.rmSync(venvDir, { recursive: true, force: true });
  }

  report(`Creating virtual environment with ${python.command} (${python.version})...`);
  fs.mkdirSync(venvDir, { recursive: true });

  await runWithTimeout(
    python.command, ['-m', 'venv', venvDir],
    { env: withPathedEnv(process.env) },
    60000,
    _log
  );

  const py = venvPython();

  // Upgrade pip and install uv
  report('Upgrading pip and installing uv...');
  await runWithTimeout(py, ['-m', 'pip', 'install', '--upgrade', 'pip', 'uv', 'setuptools'], {}, 120000, _log);

  const uv = path.join(paths.backendVenvDir(), 'bin', 'uv');
  const env = { env: { ...process.env, VIRTUAL_ENV: venvDir } };

  report('Installing shared library...');
  await runWithTimeout(
    uv, ['pip', 'install', '-e', path.join(sourceRoot, 'shared')],
    env,
    120000,
    _log
  );

  report('Installing app-server dependencies (this may take several minutes)...');
  await runWithTimeout(
    uv, ['pip', 'install', '-r', path.join(sourceRoot, 'app_server', 'pyproject.toml')],
    env,
    600000,
    _log
  );

  report('Installing processing-server dependencies (this may take several minutes)...');
  await runWithTimeout(
    uv, ['pip', 'install', '-r', path.join(sourceRoot, 'processing_server', 'pyproject.toml')],
    env,
    600000,
    _log
  );

  // Write version marker
  fs.writeFileSync(path.join(venvDir, '.version'), getAppVersion());
  report('Virtual environment ready');
}

// ---------------------------------------------------------------------------
// Service environment + lifecycle (unchanged from original)
// ---------------------------------------------------------------------------

/**
 * Default the v2 job-worker pool for a single-node deployment.
 *
 * The processing server starts the pool itself when LATENTLAB_JOB_WORKERS > 0
 * (ADR-068; jobs_worker.py: "Electron/single-node sets 1"). The bundled
 * PostgreSQL ships pgvector, so the v2 DAG is executable in the DMG. A value
 * pinned in .env — including an explicit "0" to stay legacy-only — wins.
 * Pure: takes and returns the env object, for unit testing.
 */
function applyJobWorkerDefault(env) {
  const current = env.LATENTLAB_JOB_WORKERS;
  if (current === undefined || String(current).trim() === '') {
    env.LATENTLAB_JOB_WORKERS = '1';
  }
  return env;
}

/**
 * Pin the deployment surface to Electron (ADR-074).
 *
 * `shared/app_registry.py` resolves allowed ingest doors per (app, surface).
 * The surface is a property of the launcher, not something a user should
 * be able to change in .env — filescape-on-web must never accept uploads,
 * filescape-in-Electron must accept local folders — so this is always
 * overridden, like DB_PORT. Pure: takes and returns the env object.
 */
function applyElectronSurface(env) {
  env.LATENTLAB_SURFACE = 'electron';
  return env;
}

/**
 * Keep the servers' working state inside the app's own data root.
 *
 * The live-source adapters keep their manifests and sync tokens under
 * LIVE_SOURCES_PATH, git / Drive working trees under GIT_REPOS_PATH and the
 * telemetry spool under TELEMETRY_EVENTS_PATH. Their built-in defaults are
 * the Docker volume mounts (/var/lib/latentlab/…), which a Mac user cannot
 * create: every folder or Mail sync failed with "[Errno 13] Permission
 * denied: '/var/lib/latentlab'". A value pinned in .env wins. Pure.
 */
function applyLocalStatePaths(env, dataRoot) {
  if (!dataRoot) return env;
  const defaults = {
    LIVE_SOURCES_PATH: path.join(dataRoot, 'live-sources'),
    GIT_REPOS_PATH: path.join(dataRoot, 'repos'),
    TELEMETRY_EVENTS_PATH: path.join(dataRoot, 'telemetry-events'),
  };
  for (const [key, value] of Object.entries(defaults)) {
    if (env[key] === undefined || String(env[key]).trim() === '') env[key] = value;
  }
  return env;
}

/** Build the environment variables for the backend services. */
function buildServiceEnv() {
  // Read .env file from runtime dir and merge with process.env
  const envFile = paths.envFilePath();
  const env = { ...process.env };

  let envFileFound = false;
  if (fs.existsSync(envFile)) {
    envFileFound = true;
    const lines = fs.readFileSync(envFile, 'utf8').split('\n');
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith('#')) continue;
      const eq = trimmed.indexOf('=');
      if (eq === -1) continue;
      const key = trimmed.slice(0, eq).trim();
      let val = trimmed.slice(eq + 1).trim().replace(/^['"]|['"]$/g, '');
      // Expand $HOME and ~ references in env values
      val = val.replace(/\$HOME/g, process.env.HOME || '');
      if (val.startsWith('~/')) val = (process.env.HOME || '') + val.slice(1);
      env[key] = val;
    }
  }

  // Electron always uses local PostgreSQL and the bundled object store — ensure these critical
  // vars are set even if the .env file is missing or incomplete.
  // Use resolved ports from the port registry (dynamic port allocation).
  const postgres = require('./postgres-manager');
  const objectStore = require('./object-store-manager');
  const ollama = require('./ollama-manager');
  const client = require('./client-manager');

  const pgPort = postgres.getPort();
  const storePort = objectStore.getPort();
  const ollamaPort = ollama.getPort();
  const clientPort = client.getPort();
  let appServerPort, procWsPort, procHttpPort, parserPort;
  try {
    appServerPort = portRegistry.get('appServer');
    procWsPort = portRegistry.get('processingServerWs');
    procHttpPort = portRegistry.get('processingServerHttp');
    parserPort = portRegistry.get('parser');
  } catch (_) {
    appServerPort = 8000;
    procWsPort = 8765;
    procHttpPort = 8766;
    parserPort = 8085;
  }

  // Database
  if (!env.DB_LOCAL) env.DB_LOCAL = 'true';
  if (!env.DB_HOST) env.DB_HOST = 'localhost';
  env.DB_PORT = String(pgPort);  // Always override — resolved port takes precedence
  if (!env.DB_USER) env.DB_USER = postgres.PG_USER;
  if (!env.DB_PASSWORD) env.DB_PASSWORD = postgres.PG_USER;
  if (!env.DB_NAME) env.DB_NAME = postgres.PG_DB;

  // Storage
  if (!env.OBJECT_STORAGE_TYPE) env.OBJECT_STORAGE_TYPE = 'minio';
  env.STORAGE_HOST = `localhost:${storePort}`;  // Always override
  // The pair the store was started with (.env; the historical defaults
  // only when .env sets neither — logged once). See store-credentials.js.
  const storeCreds = storeCredentials.storageCredentialsFromEnv(env, { log: _log });
  env.STORAGE_USER = storeCreds.user;
  env.STORAGE_PASSWORD = storeCreds.password;
  if (!env.STORAGE_NAME) env.STORAGE_NAME = objectStore.BUCKET_NAME;
  // The servers create the bucket themselves; give a store that is still
  // starting up to a minute before giving up.
  if (!env.LATENTLAB_OBJECT_STORE_WAIT) env.LATENTLAB_OBJECT_STORE_WAIT = '60';

  // Ollama
  env.OLLAMA_BASE_URL = `http://localhost:${ollamaPort}`;

  // v2 engine job workers (single node → 1 unless .env pins a value)
  applyJobWorkerDefault(env);

  // Branded-app surface: this launcher IS the Electron surface (always
  // override). The app itself comes from the packaged brand when this is a
  // `build:mac:<brand>` build, else from .env (default: platform).
  applyElectronSurface(env);
  applyAppIdentity(env, packageBrand());

  // Adapter state, working trees and the telemetry spool live in the data
  // root (their defaults are Docker volume paths under /var/lib).
  applyLocalStatePaths(env, paths.dataRoot());

  // Processing server URL for app-server → processing-server communication
  // Docker uses "processing-server" hostname; native/Electron always uses localhost
  env.PROCESSING_SERVER_URL = `http://localhost:${procHttpPort}`;

  // WebSocket port (read by app-server for health checks)
  env.WEBSOCKET_SERVER_PORT = String(procWsPort);

  // OCR Parser
  env.OCR_PARSER_URL = `http://localhost:${parserPort}`;
  // Where the launcher records whether the parser actually came up
  // (native/parser-readiness.js); shared/parser_status.py reads it so a
  // dead parser is treated as off instead of assumed up.
  env.OCR_PARSER_STATUS_FILE = path.join(paths.dataRoot(), 'parser-status.json');

  // Client URLs — so Python services know how to reference the frontend
  env.NEXT_PUBLIC_API_URL = `http://localhost:${appServerPort}`;
  env.NEXT_PUBLIC_WEBSOCKET_URL = `ws://localhost:${procWsPort}`;
  env.NEXTAUTH_URL = `http://localhost:${clientPort}`;
  // A client on a shifted port is a different browser origin.
  require('./runtime-urls').applyClientCorsOrigin(env, clientPort);

  _log(`[PYTHON] buildServiceEnv: envFile=${envFile} found=${envFileFound} DB_LOCAL=${env.DB_LOCAL} DB_HOST=${env.DB_HOST}`);

  // Ensure PYTHONPATH includes shared and the source root
  const sourceRoot = paths.appSourceRoot();
  const pythonPath = [
    path.join(sourceRoot, 'app_server'),
    path.join(sourceRoot, 'processing_server'),
    sourceRoot,
    path.join(sourceRoot, 'shared'),
  ].join(':');
  env.PYTHONPATH = pythonPath;

  return env;
}

/** Start the FastAPI app-server. */
async function startAppServer() {
  if (_appServerProcess) {
    _log('[APP-SERVER] Already running');
    return;
  }

  const py = venvPython();
  if (!fs.existsSync(py)) {
    throw new Error('Backend venv not found. Run setup first.');
  }

  const sourceRoot = paths.appSourceRoot();
  const env = buildServiceEnv();

  const appPort = portRegistry.get('appServer');

  // Aggressively ensure port is free using lsof (more reliable than bind-test on macOS)
  if (isPortListening(appPort)) {
    _log(`[APP-SERVER] Port ${appPort} in use (lsof) — killing stale process`);
    killProcessesOnPort(appPort);
    await new Promise(r => setTimeout(r, 1500));
    if (isPortListening(appPort)) {
      throw new Error(`Port ${appPort} still in use after cleanup. Cannot start app server.`);
    }
    _log(`[APP-SERVER] Port ${appPort} freed`);
  }

  _log(`[APP-SERVER] Starting FastAPI server on port ${appPort}...`);
  _appServerProcess = spawnService(
    py,
    ['-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', String(appPort)],
    { cwd: path.join(sourceRoot, 'app_server'), env },
    _log
  );

  // Wait for uvicorn to actually print that it's running (not HTTP polling which
  // can be fooled by stale processes). This is the definitive signal that OUR
  // server has bound the port and is ready.
  await waitForProcessOutput(_appServerProcess, 'Uvicorn running on', 180000);

  // Register exit handler AFTER successful startup
  _appServerProcess.on('exit', (code) => {
    _log(`[APP-SERVER] Exited with code ${code}`);
    _appServerProcess = null;
  });

  _log('[APP-SERVER] Running');
}

/** Start the WebSocket processing-server. */
async function startProcessingServer() {
  if (_processingServerProcess) {
    _log('[PROCESSING-SERVER] Already running');
    return;
  }

  const py = venvPython();
  if (!fs.existsSync(py)) {
    throw new Error('Backend venv not found. Run setup first.');
  }

  const sourceRoot = paths.appSourceRoot();
  const env = buildServiceEnv();
  const wsPort = portRegistry.get('processingServerWs');
  const httpPort = portRegistry.get('processingServerHttp');
  // Loopback only: the desktop app's own window and app server are the only
  // clients, so neither the WebSocket nor the HTTP side listens on the LAN.
  // (The Docker stacks keep 0.0.0.0 — there the container boundary does it.)
  env.WEBSOCKET_SERVER_HOST = '127.0.0.1';
  env.PROCESSING_SERVER_HTTP_HOST = '127.0.0.1';
  env.WEBSOCKET_SERVER_PORT = String(wsPort);
  env.HTTP_PORT = String(httpPort);

  // Ensure WebSocket port is free
  if (isPortListening(wsPort)) {
    _log(`[PROCESSING-SERVER] Port ${wsPort} in use (lsof) — killing stale process`);
    killProcessesOnPort(wsPort);
    await new Promise(r => setTimeout(r, 1500));
  }

  _log(`[PROCESSING-SERVER] Starting WebSocket server on port ${wsPort}...`);
  _processingServerProcess = spawnService(
    py,
    ['main.py'],
    { cwd: path.join(sourceRoot, 'processing_server'), env },
    _log
  );

  // Wait for the WebSocket server to print its ready message
  await waitForProcessOutput(_processingServerProcess, 'WebSocket server started on', 180000);

  // Register exit handler AFTER successful startup
  _processingServerProcess.on('exit', (code) => {
    _log(`[PROCESSING-SERVER] Exited with code ${code}`);
    _processingServerProcess = null;
  });

  _log('[PROCESSING-SERVER] Running');
}

/** Run database migrations using the venv's Python. */
async function runMigrations() {
  const py = venvPython();
  const sourceRoot = paths.appSourceRoot();
  const env = buildServiceEnv();

  _log('[MIGRATIONS] Running database migrations...');
  await runWithTimeout(
    py,
    [path.join(sourceRoot, 'sql', 'scripts', 'manage_db.py'), 'migrate'],
    { cwd: path.join(sourceRoot, 'sql'), env },
    120000,
    _log
  );
  _log('[MIGRATIONS] Complete');
}

/** Stop the app-server. */
async function stopAppServer() {
  if (_appServerProcess) {
    await stopProcess(_appServerProcess, 'app-server', 5000, _log);
    _appServerProcess = null;
  }
}

/** Stop the processing-server. */
async function stopProcessingServer() {
  if (_processingServerProcess) {
    await stopProcess(_processingServerProcess, 'processing-server', 5000, _log);
    _processingServerProcess = null;
  }
}

module.exports = {
  setLogger,
  isVenvReady,
  createVenv,
  venvPython,
  parserPython,
  applyJobWorkerDefault,
  applyElectronSurface,
  applyAppIdentity,
  applyLocalStatePaths,
  applyBrandToEnvContent,
  applyBrandChatModel,
  BRAND_CHAT_MODELS,
  packageBrand,
  buildServiceEnv,
  startAppServer,
  startProcessingServer,
  runMigrations,
  stopAppServer,
  stopProcessingServer,
  hasBundledUv,
};
