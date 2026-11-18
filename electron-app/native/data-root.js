/**
 * Which directory a packaged build keeps its data in (ADR-074).
 *
 * Electron derives `userData` from the package `name`, and both DMGs are
 * packaged from the same package.json (`latentlab-desktop`) — electron-builder's
 * `-c.productName` / `-c.appId` rename the bundle, not the data directory. So
 * without this module a filescape.app reads and writes
 * `~/Library/Application Support/latentlab-desktop`: the same PostgreSQL
 * cluster, object store, accounts, `.env`, venvs and browser profile as
 * Latent Lab.app, and the same `LATENTLAB_INSTANCE` tag, so each app's orphan
 * cleanup would kill the other's services.
 *
 * A packaged brand therefore gets a directory of its own, a sibling of the
 * default one. `applyDataRoot` must run before anything reads `userData`
 * (main.js calls it at module load, ahead of the log directory and of
 * `paths.init`), and before the app's `ready` event, which is when Chromium
 * opens its profile there.
 *
 * An unbranded build (Latent Lab.app, or a plain `electron .` dev run) is left
 * exactly where Electron puts it. Pure apart from the calls on the `app`
 * object it is handed; no Electron import, so it unit-tests under plain Node.
 */

'use strict';

const fs = require('fs');
const path = require('path');

/**
 * Directory name under `appData`, per packaged brand. Follows the unbranded
 * build's `latentlab-desktop`. Neither name may contain the other: orphan
 * cleanup matches the data root as a substring of a process's command line.
 */
const DATA_ROOT_NAMES = {
  filescape: 'filescape-desktop',
};

/** Marker written once the "your data lives elsewhere now" notice was shown. */
const NOTICE_MARKER = '.data-root-notice';

/** Same marker name as setup.js; a root holding it has been set up. */
const SETUP_MARKER = '.setup-complete';

/** Directory name for a packaged brand, or null to keep Electron's default. */
function dataRootNameFor(brand) {
  const key = typeof brand === 'string' ? brand.trim().toLowerCase() : '';
  return Object.prototype.hasOwnProperty.call(DATA_ROOT_NAMES, key)
    ? DATA_ROOT_NAMES[key]
    : null;
}

/**
 * Point `userData` at the brand's own directory. Returns
 * `{ dataRoot, sharedRoot, branded }`: where the app now keeps its data, the
 * default directory it would otherwise have used (shared with the unbranded
 * app; never touched here), and whether anything was changed.
 */
function applyDataRoot(app, brand) {
  const sharedRoot = app.getPath('userData');
  const name = dataRootNameFor(brand);
  if (!name) return { dataRoot: sharedRoot, sharedRoot, branded: false };
  const dataRoot = path.join(app.getPath('appData'), name);
  app.setPath('userData', dataRoot);
  return { dataRoot, sharedRoot, branded: true };
}

/**
 * Should a branded build tell the user that earlier builds kept their data in
 * the shared directory? Only when this build has its own root, that root has
 * never been set up, the shared one has, and the notice was not shown before.
 * The shared directory is only ever read (one `existsSync`).
 */
function sharedDataNoticeNeeded(roots, exists = fs.existsSync) {
  if (!roots || !roots.branded) return false;
  if (exists(path.join(roots.dataRoot, NOTICE_MARKER))) return false;
  if (exists(path.join(roots.dataRoot, SETUP_MARKER))) return false;
  return exists(path.join(roots.sharedRoot, SETUP_MARKER));
}

/** Record that the notice was shown, so it appears once. */
function markSharedDataNoticeShown(roots) {
  fs.mkdirSync(roots.dataRoot, { recursive: true });
  fs.writeFileSync(
    path.join(roots.dataRoot, NOTICE_MARKER),
    JSON.stringify({ shownAt: new Date().toISOString(), sharedRoot: roots.sharedRoot }) + '\n'
  );
}

module.exports = {
  DATA_ROOT_NAMES,
  NOTICE_MARKER,
  dataRootNameFor,
  applyDataRoot,
  sharedDataNoticeNeeded,
  markSharedDataNoticeShown,
};
