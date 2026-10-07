/**
 * Top-level service orchestrator for native Electron deployment.
 *
 * Coordinates startup and shutdown of all native services in the correct
 * dependency order. This replaces Docker Compose orchestration.
 *
 * Startup order:  PostgreSQL → object store → Ollama → migrations → app-server → processing-server → client → parser
 * Shutdown order: parser → client → processing-server → app-server → Ollama → object store → PostgreSQL
 */

const paths = require('./paths');
const portRegistry = require('./port-registry');
const postgres = require('./postgres-manager');
const objectStore = require('./object-store-manager');
const ollama = require('./ollama-manager');
const python = require('./python-manager');
const client = require('./client-manager');
const setup = require('./setup');
const orphanCleanup = require('./orphan-cleanup');
const { checkPortAvailable, isPortListening, killProcessesOnPort } = require('./process-utils');

let _log = console.log;
let _parserProcess = null;

function setLogger(logger) {
  _log = logger;
  portRegistry.setLogger(logger);
  postgres.setLogger(logger);
  objectStore.setLogger(logger);
  ollama.setLogger(logger);
  python.setLogger(logger);
  client.setLogger(logger);
  setup.setLogger(logger);
  orphanCleanup.setLogger(logger);
}

/**
 * Run first-time setup if needed.
 * @param {function} onProgress - callback(step, message, percent)
 * @returns {boolean} true if setup was run, false if already complete
 */
async function ensureSetup(onProgress = null) {
  if (setup.isSetupComplete()) {
    _log('[MANAGER] Setup already complete');
    // Still ensure .env exists
    setup.ensureEnvFile();
    return false;
  }

  _log('[MANAGER] Running first-time setup...');
  await setup.runSetup(onProgress);
  return true;
}

/**
 * Start all native services.
 * @param {function} onStatus - callback(message, percent) for splash screen updates
 */
async function startAll(onStatus = null) {
  const status = (msg, pct) => {
    _log(`[MANAGER ${pct}%] ${msg}`);
    if (onStatus) onStatus(msg, pct);
  };

  // Kill any orphan services left over from a previous run that crashed or
  // was force-quit before stopAll() finished. Without this, the port registry
  // would silently route around them and they'd keep running indefinitely
  // (e.g. a hung processing-server still chewing on a dataset).
  status('Cleaning up previous run...', 3);
  try {
    const { killed, kept } = await orphanCleanup.killOrphans();
    if (killed > 0) _log(`[MANAGER] Reclaimed ${killed} orphan process(es)`);
    if (kept > 0) _log(`[MANAGER] Warning: ${kept} orphan(s) could not be killed`);
  } catch (e) {
    _log(`[MANAGER] Orphan cleanup error (non-fatal): ${e.message}`);
  }

  // Resolve available ports for all services.
  // If a preferred port is occupied by an external (non-Latent Lab) process,
  // the registry automatically finds the next available port.
  status('Checking ports...', 5);
  const resolvedPorts = portRegistry.resolveAll();
  _log(`[MANAGER] Resolved ports: ${JSON.stringify(resolvedPorts)}`);

  // Start infrastructure
  status('Starting PostgreSQL...', 10);
  await postgres.start();

  status('Starting object store...', 20);
  await objectStore.start();
  await objectStore.ensureBucket();

  // Start Ollama — required when AI_PROVIDER=ollama (the default for Electron)
  const envVars = python.buildServiceEnv();
  const aiProvider = (envVars.AI_PROVIDER || 'ollama').toLowerCase();

  if (aiProvider === 'ollama') {
    status('Starting Ollama...', 28);
    await ollama.start();

    status('Checking AI models...', 32);
    await ollama.ensureModels(envVars, (msg) => status(msg, 35));
  } else {
    _log(`[MANAGER] AI_PROVIDER=${aiProvider}, skipping Ollama startup`);
  }

  // Run pending migrations (always, in case of updates)
  status('Running database migrations...', 40);
  await python.runMigrations();

  // Start application services
  status('Starting app server...', 50);
  await python.startAppServer();

  status('Starting processing server...', 65);
  await python.startProcessingServer();

  status('Starting client...', 80);
  await client.start();

  status('All services running', 95);
}

/**
 * Stop all native services in reverse dependency order.
 */
async function stopAll() {
  _log('[MANAGER] Stopping all services...');

  // Stop in reverse dependency order
  try { await client.stop(); } catch (e) { _log(`[MANAGER] Client stop error: ${e.message}`); }
  try { await python.stopProcessingServer(); } catch (e) { _log(`[MANAGER] Processing server stop error: ${e.message}`); }
  try { await python.stopAppServer(); } catch (e) { _log(`[MANAGER] App server stop error: ${e.message}`); }
  try { await ollama.stop(); } catch (e) { _log(`[MANAGER] Ollama stop error: ${e.message}`); }
  try { await objectStore.stop(); } catch (e) { _log(`[MANAGER] Object store stop error: ${e.message}`); }
  try { await postgres.stop(); } catch (e) { _log(`[MANAGER] PostgreSQL stop error: ${e.message}`); }

  // Force-kill anything still on our resolved ports (safety net for detached processes)
  const resolved = portRegistry.getAll();
  const portsToClean = [
    resolved.appServer,
    resolved.processingServerWs,
    resolved.client,
    resolved.objectStore,
  ].filter(Boolean);
  for (const port of portsToClean) {
    if (isPortListening(port)) {
      _log(`[MANAGER] Port ${port} still occupied after graceful stop — force killing`);
      killProcessesOnPort(port);
    }
  }

  // Final fingerprint sweep — catches grandchildren (e.g. python forked by
  // the parser's bash script) and any Latent Lab-tagged process that escaped
  // the resolved-port net. Same matching rules as startup orphan cleanup;
  // unrelated processes are left untouched.
  try {
    await orphanCleanup.killOrphans({ tag: 'LEAKS' });
  } catch (e) {
    _log(`[MANAGER] Final sweep error (non-fatal): ${e.message}`);
  }

  _log('[MANAGER] All services stopped');
}

module.exports = {
  setLogger,
  ensureSetup,
  startAll,
  stopAll,
};
