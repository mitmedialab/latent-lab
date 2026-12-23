/**
 * First-run setup orchestrator for native Electron deployment.
 *
 * Handles one-time initialization: venv creation, PostgreSQL init,
 * database migrations, and object-store bucket setup. Shows progress to user.
 */

const path = require('path');
const fs = require('fs');
const crypto = require('crypto');
const paths = require('./paths');
const postgres = require('./postgres-manager');
const objectStore = require('./object-store-manager');
const ollama = require('./ollama-manager');
const python = require('./python-manager');
const { findPython } = require('./process-utils');
const { hasBundledUv } = require('./python-manager');
const storeCredentials = require('./store-credentials');
const envFile_ = require('./env-file');

let _log = console.log;

function setLogger(logger) {
  _log = logger;
  postgres.setLogger(logger);
  objectStore.setLogger(logger);
  ollama.setLogger(logger);
  python.setLogger(logger);
}

/** Version marker file path. */
function markerPath() {
  return path.join(paths.dataRoot(), '.setup-complete');
}

/** Check if setup has been completed for the current app version. */
function isSetupComplete() {
  const marker = markerPath();
  if (!fs.existsSync(marker)) return false;

  try {
    const data = JSON.parse(fs.readFileSync(marker, 'utf8'));
    return data.version === getAppVersion();
  } catch (_) {
    return false;
  }
}

function getAppVersion() {
  try {
    const pkgPath = path.join(__dirname, '..', 'package.json');
    const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
    return pkg.version || '0.0.0';
  } catch (_) {
    return '0.0.0';
  }
}

/** Check what prerequisites are missing. */
function checkPrerequisites() {
  const issues = [];

  // Python / uv — bundled uv manages its own Python, so no system Python needed.
  // In dev mode (no bundled uv), fall back to requiring system Python.
  if (hasBundledUv()) {
    // Bundled uv will install Python automatically — no prerequisite needed
  } else {
    const pythonInfo = findPython();
    if (!pythonInfo) {
      issues.push({
        name: 'Python 3.10+',
        message: 'No bundled uv found and no system Python 3.10+ detected.\nInstall via: brew install python@3.12\nOr for packaged builds: run scripts/download-binaries.sh uv',
        critical: true,
      });
    }
  }

  // PostgreSQL (bundled in bin/pgsql/, fallback to system install)
  // Use synchronous check: see if the pg_ctl binary exists
  const pgCtlPath = postgres.findPgBinary('pg_ctl');
  const pgFound = pgCtlPath && fs.existsSync(pgCtlPath);
  if (!pgFound) {
    issues.push({
      name: 'PostgreSQL',
      message: 'Bundled PostgreSQL not found and no system install detected.\nRebuild with: scripts/download-binaries.sh pgsql',
      critical: true,
    });
  }

  // Object store (only critical if not bundled)
  if (!objectStore.isAvailable()) {
    issues.push({
      name: 'Object store',
      message: 'versitygw binary not found. It should be bundled with the app. If developing, run: bash scripts/download-binaries.sh object-store',
      critical: true,
    });
  }

  // Ollama (required — bundled with the app, needed for embeddings and topic extraction)
  if (!ollama.isAvailable()) {
    issues.push({
      name: 'Ollama',
      message: 'Ollama binary not found. It should be bundled with the app. If developing, run: ./scripts/download-binaries.sh ollama\nOr install from https://ollama.com or via: brew install ollama',
      critical: true,
    });
  }

  return { ok: issues.filter(i => i.critical).length === 0, issues };
}

/**
 * Write `.env` readable by the owner only: it carries AUTH_SECRET, the
 * object store's credentials and any API keys the user adds. Also used to
 * tighten a file an earlier version wrote with the default umask.
 */
function writeEnvFile(envFile, content) {
  fs.writeFileSync(envFile, content, { mode: 0o600 });
  try { fs.chmodSync(envFile, 0o600); } catch (_) {}
}

/** Ensure the .env file exists with correct defaults. */
function ensureEnvFile() {
  const envFile = paths.envFilePath();

  if (fs.existsSync(envFile)) {
    _log('[SETUP] .env file already exists');
    try { fs.chmodSync(envFile, 0o600); } catch (_) {}
    // Still ensure AUTH_SECRET is set
    ensureAuthSecret(envFile);
    // A file from before the store had per-install credentials: give it a
    // random pair rather than letting ensureMissingEnvKeys copy the
    // template's well-known defaults in. (Values it already has are kept.)
    ensureStorageCredentials(envFile, { fresh: false });
    // Add any new keys from the template that are missing
    ensureMissingEnvKeys(envFile);
    // A brand whose default chat model changed after this file was written
    // gets it once (python-manager.applyBrandChatModel).
    const existing = fs.readFileSync(envFile, 'utf8');
    const updated = python.applyBrandChatModel(existing, python.packageBrand());
    if (updated !== existing) {
      writeEnvFile(envFile, updated);
      _log('[SETUP] .env: brand default chat model applied');
    }
    return;
  }

  // Copy from template
  const template = paths.envTemplatePath();
  if (fs.existsSync(template)) {
    writeEnvFile(envFile, fs.readFileSync(template, 'utf8'));
    _log('[SETUP] Created .env from template');
    // A packaged brand (build:mac:<brand>) overrides the template's
    // LATENTLAB_APP so the file a user opens says what the app is.
    const brand = python.packageBrand();
    if (brand) {
      writeEnvFile(
        envFile,
        python.applyBrandChatModel(
          python.applyBrandToEnvContent(fs.readFileSync(envFile, 'utf8'), brand),
          brand,
        ),
      );
      _log(`[SETUP] .env pinned to branded app: ${brand}`);
    }
  } else {
    // Generate minimal .env
    _log('[SETUP] No template found, generating minimal .env');
    const content = generateMinimalEnv();
    writeEnvFile(envFile, content);
  }

  ensureAuthSecret(envFile);
  // The template ships MinIO's well-known defaults; a new install gets its
  // own random pair (the store is started with it, native/object-store-manager.js).
  ensureStorageCredentials(envFile, { fresh: true });
}

/**
 * Give `.env` object-store credentials of its own. A fresh file (just
 * copied from the template) always gets a random pair; an existing file
 * gets one only when it sets none, so an install that configured the store
 * by hand keeps working. The well-known defaults in an existing file are
 * kept and warned about when the services start (store-credentials.js).
 */
function ensureStorageCredentials(envFile, { fresh }) {
  const content = fs.readFileSync(envFile, 'utf8');
  const missing = !storeCredentials.hasStorageCredentials(content);
  const templateDefaults = fresh && storeCredentials.hasDefaultStorageCredentials(content);
  if (!missing && !templateDefaults) return;
  const pair = storeCredentials.generateStorageCredentials();
  writeEnvFile(envFile, storeCredentials.applyStorageCredentials(content, pair));
  _log(`[SETUP] Generated object-store credentials (${missing ? 'none were set' : 'replaced the template defaults'})`);
}

/** Ensure AUTH_SECRET has a real value (not a placeholder). */
function ensureAuthSecret(envFile) {
  let content = fs.readFileSync(envFile, 'utf8');
  const placeholder = '<generated-on-first-run>';
  if (content.includes(placeholder) || !content.includes('AUTH_SECRET=') || content.match(/AUTH_SECRET=\s*$/m)) {
    const secret = crypto.randomBytes(32).toString('hex');
    if (content.includes(placeholder)) {
      content = content.replace(placeholder, secret);
    } else if (content.match(/AUTH_SECRET=\s*$/m)) {
      content = content.replace(/AUTH_SECRET=\s*$/m, `AUTH_SECRET=${secret}`);
    } else {
      content += `\nAUTH_SECRET=${secret}\n`;
    }
    writeEnvFile(envFile, content);
    _log('[SETUP] Generated AUTH_SECRET');
  }
}

/** Add keys from the template that are missing in the existing .env file. */
function ensureMissingEnvKeys(envFile) {
  const template = paths.envTemplatePath();
  if (!fs.existsSync(template)) return;

  const envContent = fs.readFileSync(envFile, 'utf8');
  const templateContent = fs.readFileSync(template, 'utf8');

  // Parse existing keys
  const existingKeys = new Set();
  for (const line of envContent.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const eq = trimmed.indexOf('=');
    if (eq > 0) existingKeys.add(trimmed.slice(0, eq).trim());
  }

  // Find missing keys from template (only uncommented, non-placeholder lines)
  const missing = [];
  for (const line of templateContent.split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const eq = trimmed.indexOf('=');
    if (eq <= 0) continue;
    const key = trimmed.slice(0, eq).trim();
    const val = trimmed.slice(eq + 1).trim();
    if (val.startsWith('<') && val.endsWith('>')) continue; // skip placeholders
    if (!existingKeys.has(key)) {
      missing.push({ key, line: trimmed });
    }
  }

  if (missing.length > 0) {
    let append = '\n# --- Added by upgrade ---\n';
    for (const { line } of missing) {
      append += line + '\n';
    }
    fs.appendFileSync(envFile, append);
    _log(`[SETUP] Added ${missing.length} new env key(s): ${missing.map(m => m.key).join(', ')}`);
  }
}

/** Read .env file into a key-value object ($HOME / ~ expanded; native/env-file.js). */
function readEnvFile() {
  return envFile_.readEnvFile(paths.envFilePath());
}

function generateMinimalEnv() {
  // Use preferred default ports for the .env template.
  // At runtime, buildServiceEnv() in python-manager overrides these with
  // the dynamically resolved ports from the port registry.
  const portRegistry = require('./port-registry');
  const secret = crypto.randomBytes(32).toString('hex');
  const store = storeCredentials.generateStorageCredentials();
  return `# Latent Lab Electron (Native macOS) — Auto-generated
# Uses the SAME code paths as Docker deployments.
# Note: Ports listed here are preferred defaults. If a port is busy at
# startup, the app will automatically use the next available port.

# Database (local PostgreSQL on private port)
DB_LOCAL=true
DB_HOST=localhost
DB_PORT=${portRegistry.DEFAULTS.postgres}
DB_USER=${postgres.PG_USER}
DB_PASSWORD=${postgres.PG_USER}
DB_NAME=${postgres.PG_DB}

# Storage (bundled object store, Versity Gateway; the type names the S3 client path)
OBJECT_STORAGE_TYPE=minio
STORAGE_NAME=${objectStore.BUCKET_NAME}
STORAGE_HOST=localhost:${portRegistry.DEFAULTS.objectStore}
STORAGE_USER=${store.user}
STORAGE_PASSWORD=${store.password}

# Authentication
AUTH_SECRET=${secret}

# AI Provider (default to Ollama if available)
AI_PROVIDER=ollama
OLLAMA_BASE_URL=http://localhost:${portRegistry.DEFAULTS.ollama}
CHAT_MODEL=llama3
EMBEDDING_MODEL=nomic-embed-text

# URLs
NEXT_PUBLIC_API_URL=http://localhost:${portRegistry.DEFAULTS.appServer}
NEXT_PUBLIC_WEBSOCKET_URL=ws://localhost:${portRegistry.DEFAULTS.processingServerWs}
NEXTAUTH_URL=http://localhost:${portRegistry.DEFAULTS.client}

# Processing – top_down + hdbscan is much faster on local Ollama
# (O(k) LLM calls per cluster vs O(n) per item with bottom_up)
TOPIC_MODE=top_down
CLUSTERING_METHOD=hdbscan

# Images – include images and use direct vision embedding
# (nomic-embed-vision-v1.5 shares the same 768-dim space as nomic-embed-text)
INCLUDE_IMAGES=true
IMAGE_EMBEDDING_METHOD=vision
PARSER_VISION_EMBEDS=true
`;
}

/**
 * Run the full setup process.
 * @param {function} onProgress - callback(step, message, percent)
 */
async function runSetup(onProgress = null) {
  const report = (step, message, percent) => {
    _log(`[SETUP ${percent}%] ${step}: ${message}`);
    if (onProgress) onProgress(step, message, percent);
  };

  report('init', 'Starting setup...', 0);

  // Ensure data directories exist
  fs.mkdirSync(paths.dataRoot(), { recursive: true });

  // Resolve dynamic ports BEFORE starting any service. Without this, setup
  // used the hardcoded preferred ports (Postgres 5433, object store 9000, …), so
  // first-run setup hard-failed if one was occupied by another process
  // (a Docker object store, a prior instance, anything on :9000) — even though
  // normal startup already scans upward for a free port. This makes setup
  // use the exact same free-port logic as startAll().
  const portRegistry = require('./port-registry');
  try {
    const resolved = portRegistry.resolveAll();
    _log(`[SETUP] Resolved ports: ${JSON.stringify(resolved)}`);
  } catch (e) {
    _log(`[SETUP] Port resolution warning (non-fatal): ${e.message}`);
  }

  // Ensure .env
  report('env', 'Configuring environment...', 5);
  ensureEnvFile();

  // Ensure runtime dir has source files (for packaged app)
  if (paths.isPackaged()) {
    report('runtime', 'Preparing runtime files...', 10);
    await ensureRuntimeFiles();
  }

  // Create Python venv (if needed)
  if (!python.isVenvReady()) {
    report('venv', 'Creating Python virtual environment...', 15);
    await python.createVenv((msg) => report('venv', msg, 20));
  } else {
    report('venv', 'Python environment ready', 40);
  }

  // Initialize PostgreSQL
  report('postgres', 'Initializing PostgreSQL...', 45);
  await postgres.start();

  // Run migrations. Check the bundled server carries pgvector first: the v2
  // migration's CREATE EXTENSION vector otherwise fails with advice that only
  // applies to Homebrew installs, not the DMG.
  const ext = postgres.verifyBundledExtensions();
  _log(`[SETUP] PostgreSQL extensions: ${ext.bundled ? 'bundled server, pgvector present' : 'system server, skipped'}`);
  report('migrations', 'Running database migrations...', 55);
  await python.runMigrations();

  // Start and configure the object store (briefly, to create the bucket)
  report('object-store', 'Configuring storage...', 65);
  await objectStore.start();
  await objectStore.ensureBucket();
  // Stop it — it will be started again by the normal startup sequence
  await objectStore.stop();

  // Pre-pull Ollama models if Ollama is available and AI_PROVIDER=ollama
  if (ollama.isAvailable()) {
    report('ollama', 'Starting Ollama for model setup...', 75);
    await ollama.start();

    report('ollama', 'Pulling AI models (this may take several minutes)...', 80);
    const envVars = readEnvFile();
    await ollama.ensureModels(envVars, (msg) => report('ollama', msg, 85));

    await ollama.stop();
  } else {
    _log('[SETUP] Ollama not available — skipping model pull (set AI_PROVIDER=openai in .env if not using local models)');
  }

  // Stop PostgreSQL — it will be started again by the normal startup sequence
  await postgres.stop();

  // Write completion marker
  report('done', 'Setup complete!', 100);
  const marker = markerPath();
  fs.writeFileSync(marker, JSON.stringify({
    version: getAppVersion(),
    timestamp: new Date().toISOString(),
  }));
}

/** Copy bundled source files to the runtime directory (packaged app only). */
async function ensureRuntimeFiles() {
  const runtimeDir = paths.runtimeDir();
  const sourceRoot = paths.appSourceRoot();

  if (runtimeDir === sourceRoot) return; // Dev mode, nothing to do

  const fsp = require('fs').promises;
  const marker = path.join(runtimeDir, '.files-synced');
  const currentVersion = getAppVersion();

  // Check if already synced for this version
  if (fs.existsSync(marker)) {
    try {
      const data = fs.readFileSync(marker, 'utf8').trim();
      if (data === currentVersion) return;
    } catch (_) {}
  }

  _log('[SETUP] Syncing runtime files from bundle...');
  await fsp.cp(sourceRoot, runtimeDir, { recursive: true });
  fs.writeFileSync(marker, currentVersion);
  _log('[SETUP] Runtime files synced');
}

module.exports = {
  setLogger,
  isSetupComplete,
  checkPrerequisites,
  ensureEnvFile,
  readEnvFile,
  runSetup,
};
