/**
 * PostgreSQL lifecycle manager for native Electron deployment.
 *
 * Uses bundled or system-installed PostgreSQL binaries to manage a private
 * PostgreSQL instance with its own data directory and port (5433 default).
 *
 * The bundled server (bin/pgsql, assembled by scripts/download-binaries.sh)
 * finds its share directory and its extension modules RELATIVE TO ITSELF:
 * the build rewrites the directories compiled into the binaries so that
 * PostgreSQL's own relocation resolves them inside the bundle
 * (native/pg-relocation.js, ADR-083). Nothing is created outside the app
 * for it — an earlier build pointed the binaries at symlinks under /tmp,
 * which any local user could plant first. This manager fails closed on
 * that: it refuses a bundle whose binaries do not carry the relocated
 * directories, and after starting the server it asks it (pg_config()) where
 * it actually resolved them and stops it unless both are the bundle's own.
 */

const path = require('path');
const fs = require('fs');
const paths = require('./paths');
const pgRelocation = require('./pg-relocation');
const { runCapture, runWithTimeout, waitForPort, findCommand, withPathedEnv } = require('./process-utils');

const portRegistry = require('./port-registry');

const DEFAULT_PG_PORT = 5433;
const PG_USER = 'latentlab';
const PG_DB = 'latentlab';

/** How often the post-start pg_config() check is retried before it counts as failed. */
const RESOLVED_PATHS_ATTEMPTS = 5;

/** Return the active port (resolved dynamically, or the default). */
function getPort() {
  try { return portRegistry.get('postgres'); } catch (_) { return DEFAULT_PG_PORT; }
}

let _log = console.log;

function setLogger(logger) {
  _log = logger;
}

/** The bundled PostgreSQL's directory (bin/pgsql) when a bundle is present, else null. */
function bundledPgsqlDir(binDir = paths.binDir()) {
  const pgsqlDir = path.join(binDir, 'pgsql');
  return fs.existsSync(path.join(pgsqlDir, 'bin', 'postgres')) ? pgsqlDir : null;
}

/**
 * Preflight, before any bundled binary runs: do its compiled-in directories
 * relocate into the bundle? A bundle built by an older download-binaries.sh
 * carries `/tmp/.latentlab-pg-share` / `/tmp/.latentlab-pg-lib` instead and
 * would read its extension modules from a world-writable directory; an
 * unpatched bottle would read them from /opt/homebrew. Either is refused
 * here, with the fix, rather than started. A no-op when no bundle is
 * present (dev machines fall through to Postgres.app / Homebrew, whose
 * compiled-in directories are their own real installs).
 *
 * @param {string} [binDir] override for testing (defaults to paths.binDir()).
 * @returns {{bundled: boolean, pgsqlDir?: string}}
 */
function verifyBundledRelocation(binDir = paths.binDir()) {
  const pgsqlDir = bundledPgsqlDir(binDir);
  if (!pgsqlDir) return { bundled: false };
  const result = pgRelocation.verifyBundle(pgsqlDir);
  if (!result.ok) {
    throw new Error(
      `Bundled PostgreSQL at ${pgsqlDir} would resolve its share or library directory outside the app bundle: ` +
      `${result.problems.join('; ')}. Refusing to start it: CREATE EXTENSION vector would load a module from a ` +
      'path that is not part of the app (an older build pointed it at symlinks under /tmp, which any local user ' +
      'can plant). Rebuild the bundle with `bash scripts/download-binaries.sh pgsql`.',
    );
  }
  return { bundled: true, pgsqlDir };
}

/**
 * Preflight: when running the BUNDLED PostgreSQL, make sure it carries the
 * extensions our migrations require. The v2 engine's p1 migration runs
 * CREATE EXTENSION vector; without pgvector that raises, manage_db.py exits 1
 * and first-run setup aborts with a message that tells the user to
 * `brew install pgvector` — wrong advice for a DMG. Fail earlier, and say
 * what to actually do. A no-op when no bundle is present (dev machines fall
 * through to Postgres.app / Homebrew, which manage their own extensions).
 *
 * @param {string} [binDir] override for testing (defaults to paths.binDir()).
 * @returns {{bundled: boolean, missing: string[]}}
 */
function verifyBundledExtensions(binDir = paths.binDir()) {
  const pgsqlDir = path.join(binDir, 'pgsql');
  if (!fs.existsSync(path.join(pgsqlDir, 'bin', 'postgres'))) {
    return { bundled: false, missing: [] };
  }
  const required = ['vector'];
  const missing = required.filter((ext) => {
    const control = path.join(pgsqlDir, 'share', 'postgresql@16', 'extension', `${ext}.control`);
    const module = ['dylib', 'so'].some((suffix) =>
      fs.existsSync(path.join(pgsqlDir, 'lib', 'postgresql', `${ext}.${suffix}`)),
    );
    return !(fs.existsSync(control) && module);
  });
  if (missing.length) {
    throw new Error(
      `Bundled PostgreSQL at ${pgsqlDir} is missing required extension(s): ${missing.join(', ')}. ` +
      'The bundle was built before pgvector was added — rebuild it with ' +
      '`bash scripts/download-binaries.sh pgsql` (this compiles pgvector into the bundle).',
    );
  }
  return { bundled: true, missing: [] };
}

/** Resolve path to a PostgreSQL binary (pg_ctl, initdb, etc.) */
function findPgBinary(name) {
  // 1. Check bundled binaries
  const bundled = path.join(paths.binDir(), 'pgsql', 'bin', name);
  if (fs.existsSync(bundled)) return bundled;

  // 2. Check Postgres.app
  const pgAppCandidates = [
    '/Applications/Postgres.app/Contents/Versions/latest/bin',
    '/Applications/Postgres.app/Contents/Versions/15/bin',
    '/Applications/Postgres.app/Contents/Versions/16/bin',
  ];
  for (const dir of pgAppCandidates) {
    const p = path.join(dir, name);
    if (fs.existsSync(p)) return p;
  }

  // 3. Homebrew
  const brewCandidates = [
    `/opt/homebrew/opt/postgresql@15/bin/${name}`,
    `/opt/homebrew/opt/postgresql@16/bin/${name}`,
    `/opt/homebrew/bin/${name}`,
    `/usr/local/opt/postgresql@15/bin/${name}`,
    `/usr/local/opt/postgresql@16/bin/${name}`,
    `/usr/local/bin/${name}`,
  ];
  for (const p of brewCandidates) {
    if (fs.existsSync(p)) return p;
  }

  // 4. Fall back to PATH
  return findCommand(name) || name;
}

/** Check if PostgreSQL binaries are available. */
async function isAvailable() {
  try {
    const pgCtl = findPgBinary('pg_ctl');
    await runCapture(pgCtl, ['--version']);
    return true;
  } catch (_) {
    return false;
  }
}

/** Check if our PostgreSQL instance is already running. */
async function isRunning() {
  const dataDir = paths.pgDataDir();
  if (!fs.existsSync(dataDir)) return false;

  try {
    const pgCtl = findPgBinary('pg_ctl');
    const { stdout } = await runCapture(pgCtl, ['status', '-D', dataDir]);
    return stdout.includes('server is running');
  } catch (_) {
    return false;
  }
}

/** Initialize a new PostgreSQL data directory if it doesn't exist. */
async function initDataDir() {
  const dataDir = paths.pgDataDir();
  if (fs.existsSync(path.join(dataDir, 'PG_VERSION'))) {
    _log('[POSTGRES] Data directory already initialized');
    return;
  }

  // initdb runs `postgres --boot` and `postgres --single`, which read the
  // timezone data from the share directory and load $libdir/plpgsql: the
  // bundle must relocate before either runs.
  verifyBundledRelocation();

  _log('[POSTGRES] Initializing data directory...');
  fs.mkdirSync(dataDir, { recursive: true });

  const initdb = findPgBinary('initdb');
  const args = ['-D', dataDir, '--auth=trust', `--username=${PG_USER}`, '--encoding=UTF8', '--locale=C'];
  // The relocated initdb finds this directory by itself; naming it keeps the
  // input files explicit in the log.
  const bundledShare = path.join(paths.binDir(), 'pgsql', 'share', 'postgresql@16');
  if (fs.existsSync(bundledShare)) {
    args.push('-L', bundledShare);
  }

  await runWithTimeout(
    initdb,
    args,
    {},
    60000,
    _log
  );

  // Configure postgresql.conf for our private port and bundled deployment
  const confPath = path.join(dataDir, 'postgresql.conf');
  let conf = fs.readFileSync(confPath, 'utf8');
  conf += `\n# Latent Lab Electron configuration\n`;
  conf += `port = ${getPort()}\n`;
  conf += `listen_addresses = 'localhost'\n`;
  conf += `unix_socket_directories = '${dataDir}'\n`;
  // Force C locale everywhere to prevent "postmaster became multithreaded during startup"
  // on macOS, which is triggered by locale loading in non-C locales.
  conf += `lc_messages = 'C'\n`;
  conf += `lc_monetary = 'C'\n`;
  conf += `lc_numeric = 'C'\n`;
  conf += `lc_time = 'C'\n`;
  fs.writeFileSync(confPath, conf);

  _log('[POSTGRES] Data directory initialized');
}

/** Create the latentlab database if it doesn't exist. */
async function createDatabase() {
  const createdb = findPgBinary('createdb');
  const psql = findPgBinary('psql');

  try {
    // Check if DB exists
    const { stdout } = await runCapture(psql, [
      '-h', 'localhost', '-p', String(getPort()), '-U', PG_USER,
      '-tAc', `SELECT 1 FROM pg_database WHERE datname='${PG_DB}'`,
      'postgres',
    ]);
    if (stdout.trim() === '1') {
      _log('[POSTGRES] Database already exists');
      return;
    }
  } catch (_) {
    // psql failed, DB probably doesn't exist yet
  }

  _log('[POSTGRES] Creating database...');
  await runWithTimeout(
    createdb,
    ['-h', 'localhost', '-p', String(getPort()), '-U', PG_USER, PG_DB],
    {},
    30000,
    _log
  );
  _log('[POSTGRES] Database created');
}

/** Ask the running server where it resolved BINDIR / SHAREDIR / PKGLIBDIR (one JSON object). */
async function _queryPgConfig() {
  const psql = findPgBinary('psql');
  const { stdout } = await runCapture(
    psql,
    ['-X', '-h', 'localhost', '-p', String(getPort()), '-U', PG_USER, '-tAc', pgRelocation.PG_CONFIG_SQL, 'postgres'],
    { env: { ...process.env, PGCONNECT_TIMEOUT: '10', LC_ALL: 'C', LANG: 'C' } },
  );
  return stdout;
}

/** Stop the server after a failed verification; a server we will not use must not keep running. */
async function _stopAfterFailedVerification() {
  const pgCtl = findPgBinary('pg_ctl');
  await runCapture(pgCtl, ['stop', '-D', paths.pgDataDir(), '-m', 'fast']);
}

/**
 * After the BUNDLED server is up: ask it, through pg_config(), where it
 * resolved its share and library directories, and refuse to go on unless
 * both are the bundle's own. pg_config() reports the directories as the
 * server resolved them at start-up — the relocation is proven on the running
 * process, not assumed from the bytes on disk. On any mismatch (or when the
 * answer cannot be read) the server is stopped and an error names the
 * directories, so a bundle that would load `vector.dylib` from anywhere
 * else never serves a connection.
 *
 * @param {string} pgsqlDir the bundle (bin/pgsql)
 * @param {{query?: () => Promise<string>, stopServer?: () => Promise<void>, retryDelayMs?: number}} [deps]
 *   test seams: the psql call, the stop, and the pause between retries (1 s)
 * @returns {Promise<object>} the parsed pg_config() directories
 */
async function verifyResolvedPaths(pgsqlDir, deps = {}) {
  const query = deps.query || _queryPgConfig;
  const stopServer = deps.stopServer || _stopAfterFailedVerification;
  const retryDelayMs = deps.retryDelayMs === undefined ? 1000 : deps.retryDelayMs;

  let stdout = null;
  let lastError = null;
  for (let attempt = 1; attempt <= RESOLVED_PATHS_ATTEMPTS; attempt++) {
    try {
      stdout = await query();
      lastError = null;
      break;
    } catch (err) {
      lastError = err;
      if (attempt < RESOLVED_PATHS_ATTEMPTS) await new Promise((resolve) => setTimeout(resolve, retryDelayMs));
    }
  }

  let problem = null;
  let resolved = null;
  if (lastError) {
    problem = `could not read pg_config() from the server: ${lastError.message}`;
  } else {
    try {
      resolved = pgRelocation.parsePgConfigJson(stdout);
    } catch (err) {
      problem = err.message;
    }
  }
  const mismatches = problem ? [] : pgRelocation.relocationMismatches(resolved, pgsqlDir);
  if (!problem && mismatches.length === 0) {
    _log(`[POSTGRES] Verified: share and library directories resolve inside the bundle (${resolved.SHAREDIR}; ${resolved.PKGLIBDIR})`);
    return resolved;
  }

  const detail = problem
    || mismatches.map((m) => `${m.name} is ${m.actual === null ? 'not reported' : m.actual}, expected ${m.expected}`).join('; ');
  _log(`[POSTGRES] Refusing to use the bundled server: ${detail}`);
  try {
    await stopServer();
  } catch (err) {
    _log(`[POSTGRES] Stop after failed verification: ${err.message}`);
  }
  throw new Error(
    `Bundled PostgreSQL resolved its directories outside the app bundle (${detail}). ` +
    'The server was stopped: extensions would otherwise load from a location that is not part of the app. ' +
    'Rebuild the bundle with `bash scripts/download-binaries.sh pgsql` (for an installed app: reinstall it).',
  );
}

/** Start the PostgreSQL server. */
async function start() {
  // Fail closed before any bundled binary runs.
  const bundle = verifyBundledRelocation();

  if (await isRunning()) {
    _log('[POSTGRES] Already running');
    if (bundle.bundled) await verifyResolvedPaths(bundle.pgsqlDir);
    return;
  }

  await initDataDir();

  const dataDir = paths.pgDataDir();
  const logFile = path.join(paths.logDir(), 'postgresql.log');
  const pgCtl = findPgBinary('pg_ctl');

  _log('[POSTGRES] Starting server...');
  // LC_ALL=C in both env and postgres options prevents
  // "postmaster became multithreaded during startup" on macOS.
  // pg_ctl start forks a daemon, so we pass locale via -o too.
  const pgEnv = { ...process.env, LC_ALL: 'C', LANG: 'C' };
  await runWithTimeout(
    pgCtl,
    ['start', '-D', dataDir, '-l', logFile, '-o',
     `-p ${getPort()} -c lc_messages=C -c lc_monetary=C -c lc_numeric=C -c lc_time=C`],
    { env: pgEnv },
    30000,
    _log
  );

  // Wait for the port to be ready
  await waitForPort(getPort(), '127.0.0.1', 15000);

  // The bundled server must have resolved its directories inside the bundle;
  // otherwise it is stopped here and nothing below (database, migrations,
  // CREATE EXTENSION vector) runs against it.
  if (bundle.bundled) await verifyResolvedPaths(bundle.pgsqlDir);
  _log(`[POSTGRES] Server running on port ${getPort()}`);

  // Ensure the database exists
  await createDatabase();
}

/** Stop the PostgreSQL server. */
async function stop() {
  const dataDir = paths.pgDataDir();
  if (!fs.existsSync(dataDir)) return;

  if (!(await isRunning())) {
    _log('[POSTGRES] Not running, nothing to stop');
    return;
  }

  const pgCtl = findPgBinary('pg_ctl');
  _log('[POSTGRES] Stopping server...');
  try {
    await runWithTimeout(
      pgCtl,
      ['stop', '-D', dataDir, '-m', 'fast'],
      {},
      15000,
      _log
    );
    _log('[POSTGRES] Server stopped');
  } catch (err) {
    _log(`[POSTGRES] Stop failed: ${err.message}`);
    // Force kill as last resort
    try {
      await runCapture(pgCtl, ['stop', '-D', dataDir, '-m', 'immediate']);
    } catch (_) {}
  }
}

module.exports = {
  PG_PORT: DEFAULT_PG_PORT,  // Preferred default — use getPort() for resolved port
  getPort,
  PG_USER,
  PG_DB,
  setLogger,
  isAvailable,
  isRunning,
  initDataDir,
  createDatabase,
  start,
  stop,
  findPgBinary,
  bundledPgsqlDir,
  verifyBundledRelocation,
  verifyBundledExtensions,
  verifyResolvedPaths,
};
