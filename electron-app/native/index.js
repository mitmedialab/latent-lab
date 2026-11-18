/**
 * Native service management — public API.
 *
 * Usage from main.js:
 *   const native = require('./native');
 *   native.init(app, logFn);
 *   await native.ensureSetup(onProgress);
 *   await native.startAll(onStatus);
 *   await native.stopAll();
 */

const paths = require('./paths');
const portRegistry = require('./port-registry');
const serviceManager = require('./service-manager');
const orphanCleanup = require('./orphan-cleanup');
const setup = require('./setup');
const brand = require('./brand');
const dataRootModule = require('./data-root');
const { packageBrand } = require('./python-manager');

function init(electronApp, logger) {
  paths.init(electronApp);
  // Tag this process so every spawned child inherits LATENTLAB_INSTANCE=<dataRoot>.
  // On the next launch, orphan-cleanup uses that tag (visible via `ps -E`) to
  // identify leftover services from a crashed run and kill them.
  orphanCleanup.tagCurrentProcess();
  if (logger) {
    serviceManager.setLogger(logger);
  }
}

module.exports = {
  init,
  paths,
  portRegistry,
  packageBrand,
  presentationFor: brand.presentationFor,
  brandPageQuery: brand.pageQuery,
  applyDataRoot: dataRootModule.applyDataRoot,
  sharedDataNoticeNeeded: dataRootModule.sharedDataNoticeNeeded,
  markSharedDataNoticeShown: dataRootModule.markSharedDataNoticeShown,
  checkPrerequisites: setup.checkPrerequisites,
  ensureSetup: serviceManager.ensureSetup,
  startAll: serviceManager.startAll,
  stopAll: serviceManager.stopAll,
};
