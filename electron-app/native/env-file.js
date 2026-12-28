/**
 * The desktop app's `.env` — one parser for every module that reads it.
 *
 * The file is `KEY=value` lines; `#` comments and blank lines are skipped,
 * surrounding quotes are dropped, and `$HOME` / a leading `~/` expand to
 * the home directory (the template writes `DATASETS_PATH=$HOME/Desktop`).
 * Pure apart from `readEnvFile`, which reads the given path.
 */

const fs = require('fs');

/** Parse `.env` content into a plain object. */
function parseEnv(content, { home = process.env.HOME || '' } = {}) {
  const vars = {};
  for (const line of String(content || '').split('\n')) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const eq = trimmed.indexOf('=');
    if (eq <= 0) continue;
    let val = trimmed.slice(eq + 1).trim().replace(/^['"]|['"]$/g, '');
    val = val.replace(/\$HOME/g, home);
    if (val.startsWith('~/')) val = home + val.slice(1);
    vars[trimmed.slice(0, eq).trim()] = val;
  }
  return vars;
}

/** Read and parse a `.env` file; a missing or unreadable file is `{}`. */
function readEnvFile(file, opts) {
  try {
    if (!file || !fs.existsSync(file)) return {};
    return parseEnv(fs.readFileSync(file, 'utf8'), opts);
  } catch (_) {
    return {};
  }
}

module.exports = { parseEnv, readEnvFile };
