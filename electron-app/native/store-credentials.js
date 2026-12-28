/**
 * Root credentials of the bundled object store (Versity Gateway).
 *
 * They used to be the constant `minioadmin` / `minioadmin` — MinIO's
 * well-known defaults, so any process on the Mac that could reach the
 * store's port had every dataset object. First-run setup now generates a
 * random pair and writes it to `.env` (setup.js), the launcher starts the
 * store with it (object-store-manager.js) and passes the same pair to the
 * Python services (python-manager.js). An existing install keeps whatever
 * its `.env` already says; a `.env` that says nothing falls back to the
 * historical constants, logged once, so the store never silently changes
 * credentials under a user's own tooling.
 *
 * Pure except for the random bytes (injectable) and the one-time log flags.
 */

const crypto = require('crypto');

/** The historical MinIO defaults, kept only as the fallback. */
const DEFAULT_STORAGE_USER = 'minioadmin';
const DEFAULT_STORAGE_PASSWORD = 'minioadmin';

/** A fresh random pair. The access key is a plain word; the secret 48 hex chars. */
function generateStorageCredentials(random = crypto.randomBytes) {
  return {
    user: `latentlab-${random(8).toString('hex')}`,
    password: random(24).toString('hex'),
  };
}

const LINE = {
  user: /^STORAGE_USER=(.*)$/m,
  password: /^STORAGE_PASSWORD=(.*)$/m,
};

function valueOf(content, re) {
  const m = re.exec(String(content || ''));
  if (!m) return null;
  const v = m[1].trim().replace(/^['"]|['"]$/g, '');
  return v || null;
}

/** Whether the `.env` content sets both STORAGE_USER and STORAGE_PASSWORD. */
function hasStorageCredentials(content) {
  return valueOf(content, LINE.user) !== null && valueOf(content, LINE.password) !== null;
}

/** Whether the content carries the template's well-known default pair. */
function hasDefaultStorageCredentials(content) {
  return (
    valueOf(content, LINE.user) === DEFAULT_STORAGE_USER &&
    valueOf(content, LINE.password) === DEFAULT_STORAGE_PASSWORD
  );
}

/** Write a credential pair into `.env` content, replacing or appending the two lines. */
function applyStorageCredentials(content, creds) {
  let out = String(content || '');
  const set = (re, key, value) => {
    const line = `${key}=${value}`;
    if (re.test(out)) out = out.replace(re, line);
    else out = `${out.replace(/\s*$/, '')}\n${line}\n`;
  };
  set(LINE.user, 'STORAGE_USER', creds.user);
  set(LINE.password, 'STORAGE_PASSWORD', creds.password);
  return out;
}

let _loggedFallback = false;
let _warnedDefaults = false;

/** Unit tests only. */
function _resetLogFlags() {
  _loggedFallback = false;
  _warnedDefaults = false;
}

/**
 * The pair the store and the services use, from an environment object (the
 * parsed `.env`, merged or not). `source` is 'env' when the file set both,
 * else 'default' — logged once per process. A `.env` that still carries the
 * well-known defaults is warned about once, and kept.
 */
function storageCredentialsFromEnv(env, { log = console.log } = {}) {
  const user = env && typeof env.STORAGE_USER === 'string' ? env.STORAGE_USER.trim() : '';
  const password = env && typeof env.STORAGE_PASSWORD === 'string' ? env.STORAGE_PASSWORD.trim() : '';
  if (user && password) {
    if (user === DEFAULT_STORAGE_USER && password === DEFAULT_STORAGE_PASSWORD && !_warnedDefaults) {
      _warnedDefaults = true;
      log(
        '[STORE] .env uses the well-known default object-store credentials (minioadmin); ' +
          'set STORAGE_USER / STORAGE_PASSWORD in .env to any other values to rotate them ' +
          '(no stored data depends on them).',
      );
    }
    return { user, password, source: 'env' };
  }
  if (!_loggedFallback) {
    _loggedFallback = true;
    log(
      '[STORE] .env sets no STORAGE_USER / STORAGE_PASSWORD; using the historical defaults. ' +
        'Set-up writes a random pair into .env on its next run.',
    );
  }
  return { user: DEFAULT_STORAGE_USER, password: DEFAULT_STORAGE_PASSWORD, source: 'default' };
}

module.exports = {
  DEFAULT_STORAGE_USER,
  DEFAULT_STORAGE_PASSWORD,
  generateStorageCredentials,
  hasStorageCredentials,
  hasDefaultStorageCredentials,
  applyStorageCredentials,
  storageCredentialsFromEnv,
  _resetLogFlags,
};
