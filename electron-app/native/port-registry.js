/**
 * Dynamic port registry for native Electron deployment.
 *
 * Resolves available ports for all services at startup. If the preferred port
 * is already in use by an external process, finds the next available port.
 * All resolved ports are stored centrally so every service manager can read
 * the authoritative port for any service.
 *
 * This module is Electron-only — Docker deployments are unaffected.
 */

const { isPortListening } = require('./process-utils');

/**
 * Default (preferred) ports for each service.
 * These match the historically hardcoded values.
 */
const DEFAULTS = {
  postgres:             5433,
  minio:                9000,
  minioConsole:         9001,
  ollama:               11434,
  appServer:            8000,
  processingServerWs:   8765,
  processingServerHttp: 8766,
  client:               3000,
  parser:               8085,
};

/** Maximum number of ports to scan before giving up. */
const MAX_SCAN = 20;

/** Resolved ports — populated by resolveAll(). */
const _resolved = {};

let _log = console.log;

function setLogger(logger) {
  _log = logger;
}

/**
 * Find the first available port starting from `preferred`.
 * Skips ports that are already claimed in this resolution round.
 */
function findAvailable(preferred, claimed) {
  for (let offset = 0; offset < MAX_SCAN; offset++) {
    const candidate = preferred + offset;
    if (claimed.has(candidate)) continue;
    if (!isPortListening(candidate)) return candidate;
  }
  throw new Error(
    `No available port found in range ${preferred}–${preferred + MAX_SCAN - 1}`
  );
}

/**
 * Resolve ports for all services.
 *
 * For each service, tries the preferred port first. If it's occupied by an
 * external process, scans upward until a free port is found. Ensures no two
 * services are assigned the same port.
 *
 * Call this once during startup, before any service manager's start().
 */
function resolveAll() {
  const claimed = new Set();

  // Resolution order matters — resolve infrastructure first (postgres, minio,
  // ollama), then application services, so that if ports shift, the more
  // "visible" ports (client, app server) get priority for their defaults.
  const order = [
    'postgres',
    'minio',
    'minioConsole',
    'ollama',
    'appServer',
    'processingServerWs',
    'processingServerHttp',
    'client',
    'parser',
  ];

  for (const name of order) {
    const preferred = DEFAULTS[name];
    const resolved = findAvailable(preferred, claimed);
    _resolved[name] = resolved;
    claimed.add(resolved);

    if (resolved !== preferred) {
      _log(`[PORTS] ${name}: preferred ${preferred} in use → using ${resolved}`);
    } else {
      _log(`[PORTS] ${name}: ${resolved}`);
    }
  }

  return { ..._resolved };
}

/**
 * Get the resolved port for a service.
 * Throws if resolveAll() hasn't been called yet.
 */
function get(name) {
  if (!_resolved[name]) {
    throw new Error(
      `Port for '${name}' not resolved. Call resolveAll() first.`
    );
  }
  return _resolved[name];
}

/** Get all resolved ports as a plain object. */
function getAll() {
  return { ..._resolved };
}

module.exports = {
  DEFAULTS,
  setLogger,
  resolveAll,
  get,
  getAll,
};
