/**
 * Detects and kills orphaned Latent Lab service processes from a previous run.
 *
 * The Electron app spawns its services (Postgres, the object store, Ollama, app-server,
 * processing-server, client, parser) as detached children that survive a crash
 * or force-quit of the main process. Without cleanup, the next launch's port
 * registry routes around the orphans and they keep running indefinitely —
 * leaking memory, locking the Postgres data dir, or even continuing a hung
 * dataset processing job.
 *
 * Identification uses two signals (any match is sufficient):
 *   1. Tag: env var LATENTLAB_INSTANCE=<dataRoot>, set on the parent process
 *      so every spawned child inherits it. Visible via `ps -E`. This is the
 *      precise signal — it's literally our marker, scoped to this install.
 *   2. Path fingerprint: command line references our dataRoot, appSourceRoot,
 *      or binDir. Catches orphans from versions before this fix shipped (which
 *      lack the tag) and acts as a sanity backup.
 *
 * The current Electron process and its full ancestor chain are excluded, so
 * we never signal ourselves or our launcher. Third-party processes (e.g. a
 * user's Ollama.app) never match either signal and are left alone.
 */

const paths = require('./paths');
const {
  getAncestorPids,
  listAllProcessesWithEnv,
} = require('./process-utils');

const LATENTLAB_INSTANCE_VAR = 'LATENTLAB_INSTANCE';

let _log = console.log;

function setLogger(logger) {
  _log = logger;
}

/**
 * Set LATENTLAB_INSTANCE on the current process so all subsequent spawns
 * inherit it. Call once during startup, before any service is launched.
 */
function tagCurrentProcess() {
  try {
    process.env[LATENTLAB_INSTANCE_VAR] = paths.dataRoot();
  } catch (_) {
    // paths not initialised yet — caller bug; bail without tagging
  }
}

/** Build the list of substrings that uniquely identify our processes. */
function buildFingerprints() {
  const fragments = [];
  try {
    fragments.push(`${LATENTLAB_INSTANCE_VAR}=${paths.dataRoot()}`);
  } catch (_) {}
  for (const fn of [paths.dataRoot, paths.appSourceRoot, paths.binDir]) {
    try {
      const v = fn();
      if (v) fragments.push(v);
    } catch (_) {}
  }
  return [...new Set(fragments)];
}

/**
 * Pure selection: given a process listing, fingerprints, and the set of pids
 * to exclude, return the rows that look like Latent Lab orphans.
 *
 * Exposed for unit testing — kept free of any I/O.
 */
function selectOrphans(procs, fingerprints, excludedPids) {
  if (!Array.isArray(procs) || !Array.isArray(fingerprints) || fingerprints.length === 0) {
    return [];
  }
  const exclude = excludedPids instanceof Set ? excludedPids : new Set(excludedPids || []);
  const out = [];
  for (const row of procs) {
    if (!row || typeof row.pid !== 'number' || typeof row.command !== 'string') continue;
    if (exclude.has(row.pid)) continue;
    if (!fingerprints.some((f) => f && row.command.includes(f))) continue;
    out.push(row);
  }
  return out;
}

function _isAlive(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (_) {
    return false;
  }
}

function _signalGroup(pid, signal) {
  // Detached spawns become their own process group leader (PGID == PID), so
  // signalling -pid hits the leader plus all descendants. Fall back to a
  // direct signal when the negative-PID form isn't valid (no group).
  try {
    process.kill(-pid, signal);
    return;
  } catch (_) {}
  try {
    process.kill(pid, signal);
  } catch (_) {}
}

function _sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

/**
 * Find every orphan from a previous run and kill it.
 *
 * @param {object} [opts]
 * @param {string} [opts.tag]    Log prefix tag (default 'ORPHANS').
 *                                Use 'LEAKS' when called from stopAll().
 * @returns {Promise<{killed:number, kept:number}>}
 */
async function killOrphans(opts = {}) {
  const tag = opts.tag || 'ORPHANS';
  const fingerprints = buildFingerprints();
  if (fingerprints.length === 0) {
    _log(`[${tag}] No fingerprints available — skipping cleanup`);
    return { killed: 0, kept: 0 };
  }

  const ancestors = getAncestorPids(process.pid);
  ancestors.add(process.pid);
  const procs = listAllProcessesWithEnv();
  if (procs.length === 0) {
    _log(`[${tag}] Could not enumerate processes — skipping cleanup`);
    return { killed: 0, kept: 0 };
  }

  const candidates = selectOrphans(procs, fingerprints, ancestors);

  if (candidates.length === 0) {
    _log(`[${tag}] No orphan processes found`);
    return { killed: 0, kept: 0 };
  }

  for (const { pid, command } of candidates) {
    _log(`[${tag}] SIGTERM pid ${pid}: ${command.slice(0, 200)}`);
    _signalGroup(pid, 'SIGTERM');
  }

  await _sleep(1500);

  for (const { pid } of candidates) {
    if (_isAlive(pid)) {
      _log(`[${tag}] pid ${pid} survived SIGTERM — sending SIGKILL`);
      _signalGroup(pid, 'SIGKILL');
    }
  }

  await _sleep(500);

  let killed = 0;
  let kept = 0;
  for (const { pid } of candidates) {
    if (_isAlive(pid)) kept++;
    else killed++;
  }

  _log(`[${tag}] Killed ${killed} orphan process(es); ${kept} could not be killed`);
  return { killed, kept };
}

module.exports = {
  LATENTLAB_INSTANCE_VAR,
  setLogger,
  tagCurrentProcess,
  killOrphans,
  // Exposed for unit testing — pure helpers, no I/O:
  buildFingerprints,
  selectOrphans,
};
