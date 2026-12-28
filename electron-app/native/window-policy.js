/**
 * What the desktop app's window may navigate to, open, or hand to the OS.
 *
 * The window renders the local Next.js client and nothing else. A link in
 * a dataset is data the user uploaded, a live source produced or a model
 * wrote, and it reaches the window as an `href`, a `window.open` or one of
 * the `open-file` / `reveal-in-finder` IPCs — so the main process, not the
 * page, decides what happens to it:
 *
 *   - navigation inside the window: the local client origin only
 *     (`http://localhost:<port>` / `http://127.0.0.1:<port>`);
 *   - `http:` / `https:` anywhere else: the system browser (`shell.openExternal`);
 *   - `file:` URLs and the two IPCs: a file that exists under one of the
 *     allowed roots — the folders the servers may map (LATENTLAB_LOCAL_FOLDER_ROOTS,
 *     DATASETS_PATH), the app's own data root, and the Mail store — resolved
 *     through symlinks, else refused;
 *   - every other scheme (`javascript:`, `data:`, custom handlers …): denied.
 *
 * Pure: `fs` is injected so the unit tests need no real files. The Electron
 * wiring (setWindowOpenHandler, will-navigate, the IPC handlers) is in main.js.
 */

const path = require('path');
const nodeFs = require('fs');
const { fileURLToPath } = require('url');
const { mailRoot } = require('./mail-access');

/** The two spellings of the local client origin the window may stay on. */
function clientOrigins(clientPort) {
  const port = Number(clientPort);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error(`window-policy: not a port: ${clientPort}`);
  }
  return [`http://localhost:${port}`, `http://127.0.0.1:${port}`];
}

/**
 * @returns {'allow'|'external'|'local-file'|'deny'}
 *   allow       navigation to the local client origin, stays in the window
 *   external    an http(s) URL elsewhere: open in the system browser
 *   local-file  a file: URL: resolve through resolveAllowedLocalPath
 *   deny        anything else
 */
function classifyNavigation(url, origins) {
  let parsed;
  try {
    parsed = new URL(String(url));
  } catch (_) {
    return 'deny';
  }
  const web = parsed.protocol === 'http:' || parsed.protocol === 'https:';
  // Origin alone is not enough: a blob: URL inherits the origin of the
  // page that made it, so the scheme is checked too.
  if (web && Array.isArray(origins) && origins.includes(parsed.origin)) return 'allow';
  if (web) return 'external';
  if (parsed.protocol === 'file:') return 'local-file';
  return 'deny';
}

/**
 * The absolute path a renderer-supplied value names: a `file:` URL (decoded
 * by the URL parser) or a bare absolute path. Anything else — a relative
 * path, another URL scheme, an empty string, an embedded NUL — is null.
 */
function localPathFromInput(input) {
  if (typeof input !== 'string') return null;
  const value = input.trim();
  if (!value || value.includes('\0')) return null;
  if (/^file:/i.test(value)) {
    try {
      return fileURLToPath(value);
    } catch (_) {
      return null;
    }
  }
  if (/^[a-z][a-z0-9+.-]*:/i.test(value)) return null; // some other URL
  if (!path.isAbsolute(value)) return null;
  return value;
}

/** Candidate spellings of a bare path: as given, and percent-decoded if that differs. */
function pathCandidates(raw) {
  const out = [raw];
  if (raw.includes('%')) {
    try {
      const decoded = decodeURIComponent(raw);
      if (decoded !== raw && !decoded.includes('\0')) out.push(decoded);
    } catch (_) {}
  }
  return out;
}

function realpathOr(fs, p) {
  try {
    return fs.realpathSync(p);
  } catch (_) {
    return p;
  }
}

/** Whether `target` is `root` or inside it (both already resolved). */
function isWithin(root, target) {
  const rel = path.relative(root, target);
  if (rel === '') return true;
  return !rel.startsWith(`..${path.sep}`) && rel !== '..' && !path.isAbsolute(rel);
}

/**
 * The roots a path handed to the OS must lie under, from the servers'
 * environment: LATENTLAB_LOCAL_FOLDER_ROOTS (colon-separated, as the
 * Python side reads it), DATASETS_PATH, the app's data root (thumbnails,
 * working trees) and the Mail store. Pure.
 */
function allowedRootsFromEnv(env, { dataRoot, home } = {}) {
  const roots = [];
  const push = (value) => {
    if (typeof value !== 'string') return;
    const v = value.trim();
    if (v && path.isAbsolute(v)) roots.push(v);
  };
  for (const part of String((env && env.LATENTLAB_LOCAL_FOLDER_ROOTS) || '').split(':')) push(part);
  push(env && env.DATASETS_PATH);
  push(dataRoot);
  if (home) push(mailRoot(home));
  return [...new Set(roots.map((r) => path.resolve(r)))];
}

/**
 * Resolve a renderer-supplied path or `file:` URL to an EXISTING file or
 * folder inside one of `roots`, following symlinks on both sides so a link
 * cannot point out of a root. Nothing is opened here.
 *
 * @returns {{path: string}|{error: string}}
 */
function resolveAllowedLocalPath(input, roots, { fs = nodeFs } = {}) {
  const raw = localPathFromInput(input);
  if (!raw) return { error: 'Not a local file path.' };
  const allowed = (Array.isArray(roots) ? roots : [])
    .filter((r) => typeof r === 'string' && r.trim())
    .map((r) => realpathOr(fs, path.resolve(r.trim())));
  if (allowed.length === 0) return { error: 'No folders are allowed to be opened.' };

  for (const candidate of pathCandidates(raw)) {
    const resolved = path.resolve(candidate);
    if (!fs.existsSync(resolved)) continue;
    const real = realpathOr(fs, resolved);
    if (allowed.some((root) => isWithin(root, real))) return { path: real };
    return { error: `Not inside an allowed folder: ${resolved}` };
  }
  return { error: `No such file: ${raw}` };
}

module.exports = {
  clientOrigins,
  classifyNavigation,
  localPathFromInput,
  allowedRootsFromEnv,
  resolveAllowedLocalPath,
  isWithin,
};
