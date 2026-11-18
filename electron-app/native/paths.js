/**
 * Centralized path resolution for native Latent Lab deployment.
 *
 * In development (app.isPackaged === false) paths resolve relative to the repo root.
 * In a packaged .app they resolve under Electron's `userData`:
 * ~/Library/Application Support/latentlab-desktop for Latent Lab.app, and the
 * brand's own directory (data-root.js, e.g. .../filescape-desktop) for a
 * branded build — main.js re-points `userData` before this module is used.
 */

const path = require('path');
const fs = require('fs');

let _appRef = null;

function init(electronApp) {
  _appRef = electronApp;
}

function isPackaged() {
  return _appRef ? _appRef.isPackaged : false;
}

/** The app's data directory (`userData`; per packaged brand, see data-root.js) */
function dataRoot() {
  if (!_appRef) throw new Error('paths.init(app) must be called first');
  return path.join(_appRef.getPath('userData'));
}

/** Root of bundled application source (repo root in dev, resources dir in packaged) */
function appSourceRoot() {
  if (!_appRef) throw new Error('paths.init(app) must be called first');
  if (!isPackaged()) {
    return path.resolve(__dirname, '..', '..');
  }
  const candidateA = path.join(process.resourcesPath, 'app', 'latentlab');
  const candidateB = path.join(process.resourcesPath, 'latentlab');
  if (fs.existsSync(candidateA)) return candidateA;
  if (fs.existsSync(candidateB)) return candidateB;
  // Fallback for dev-like layout in resources
  return path.resolve(__dirname, '..', '..');
}

/** Runtime directory where .env and working state live */
function runtimeDir() {
  if (!isPackaged()) return appSourceRoot();
  const dir = path.join(dataRoot(), 'latentlab-runtime');
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

/** PostgreSQL data directory */
function pgDataDir() {
  return path.join(dataRoot(), 'pgdata');
}

/** Object store data directory (Versity Gateway: <bucket>/<key> as plain files) */
function objectStoreDataDir() {
  return path.join(dataRoot(), 'object-store');
}

/** Python venv for backend services */
function backendVenvDir() {
  return path.join(dataRoot(), 'backend-venv');
}

/** Log directory */
function logDir() {
  const dir = path.join(dataRoot(), 'logs');
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

/** Directory where uv installs its managed Python builds */
function managedPythonDir() {
  return path.join(dataRoot(), 'uv-python');
}

/** Path to bundled binaries (versitygw, pgsql/) inside packaged app */
function binDir() {
  if (!isPackaged()) {
    // In dev, expect binaries in electron-app/bin/ (manually placed for testing)
    return path.join(__dirname, '..', 'bin');
  }
  const candidateA = path.join(process.resourcesPath, 'app', 'bin');
  const candidateB = path.join(process.resourcesPath, 'bin');
  if (fs.existsSync(candidateA)) return candidateA;
  if (fs.existsSync(candidateB)) return candidateB;
  return path.join(__dirname, '..', 'bin');
}

/** Pre-built Next.js standalone directory */
function clientStandaloneDir() {
  const src = appSourceRoot();
  // In packaged builds the standalone dir is at client-standalone/
  const standalone = path.join(src, 'client-standalone');
  if (fs.existsSync(standalone)) return standalone;
  // Fallback: built in-place
  return path.join(src, 'client', '.next', 'standalone');
}

/** Path to the env template for electron deployment */
function envTemplatePath() {
  return path.join(appSourceRoot(), 'env.electron.template');
}

/** Path to the .env file in the runtime directory */
function envFilePath() {
  return path.join(runtimeDir(), '.env');
}

/** Datasets path (user-configurable, defaults to Desktop) */
function defaultDatasetsPath() {
  const home = process.env.HOME || process.env.USERPROFILE || '';
  const desktop = path.join(home, 'Desktop');
  if (fs.existsSync(desktop)) return desktop;
  const fallback = path.join(dataRoot(), 'datasets');
  fs.mkdirSync(fallback, { recursive: true });
  return fallback;
}

module.exports = {
  init,
  isPackaged,
  dataRoot,
  appSourceRoot,
  runtimeDir,
  pgDataDir,
  objectStoreDataDir,
  backendVenvDir,
  managedPythonDir,
  logDir,
  binDir,
  clientStandaloneDir,
  envTemplatePath,
  envFilePath,
  defaultDatasetsPath,
};
