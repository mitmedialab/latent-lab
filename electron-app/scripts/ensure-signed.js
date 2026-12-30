/**
 * electron-builder `afterPack` hook — runs once the bundle is assembled, BEFORE
 * electron-builder's own signing pass and before the DMG is built.
 *
 * It has to be `afterPack`, not `afterSign`: app-builder-lib 25 and 26 call
 * `afterSign` only when signing actually happened ("skipping afterSign hook
 * as no signing occurred, perhaps you intended afterPack?" —
 * platformPackager.js, doSignAfterPack), which is precisely the case this
 * hook exists for. electron-builder 26 resolves a bare relative hook path
 * against the directory it runs in and refuses a `./`-prefixed one that
 * leaves the project root (app-builder-lib util/resolve.js), so this file
 * stays under electron-app/ and the npm scripts run from there. Running
 * before the signing pass is harmless the other way round: when a Developer
 * ID identity is configured, electron-builder re-signs with `--force` over
 * the ad-hoc seal and notarizes as usual.
 *
 * When no signing identity is configured, electron-builder skips signing
 * entirely. But the Electron it packages arrives ad-hoc signed by the Electron
 * project, and renaming the bundle and adding our resources breaks that seal.
 * A bundle with a BROKEN seal, once a browser has stamped the quarantine flag
 * on the download, is what Gatekeeper reports as '"filescape.app" is damaged
 * and can't be opened' — Move to Trash is the only button; there is no
 * "Open Anyway". A bundle with a VALID ad-hoc seal gets the softer "Apple
 * could not verify…" dialog, which Privacy & Security → Open Anyway clears.
 *
 * So: if the freshly packed bundle does not verify, sign it ad-hoc here. A
 * bundle that already verifies is left untouched.
 */
'use strict';

const path = require('node:path');
const { execFileSync } = require('node:child_process');

function verifies(appPath, exec) {
  try {
    exec('codesign', ['--verify', '--deep', '--strict', appPath], { stdio: 'pipe' });
    return true;
  } catch {
    return false;
  }
}

/**
 * @param {object} context electron-builder's afterPack context
 * @param {(file: string, args: string[], opts?: object) => unknown} [exec]
 *   injectable for tests; defaults to child_process.execFileSync
 * @returns {Promise<{action: 'skip'|'none'|'adhoc', appPath?: string, reason?: string}>}
 */
async function ensureSigned(context, exec = execFileSync) {
  if (context.electronPlatformName !== 'darwin') {
    return { action: 'skip', reason: `platform ${context.electronPlatformName}` };
  }
  const appPath = path.join(
    context.appOutDir,
    `${context.packager.appInfo.productFilename}.app`
  );
  if (verifies(appPath, exec)) {
    console.log(`  • ensure-signed: ${path.basename(appPath)} verifies; leaving its signature alone`);
    return { action: 'none', appPath };
  }
  console.log(
    `  • ensure-signed: ${path.basename(appPath)} has no valid seal after packaging; ad-hoc sealing it so an unsigned build reads as "Open Anyway", not "damaged" (a configured Developer ID pass re-signs over this)`
  );
  exec('codesign', ['--force', '--deep', '--sign', '-', appPath], { stdio: 'inherit' });
  if (!verifies(appPath, exec)) {
    throw new Error(`ensure-signed: ad-hoc signing left ${appPath} unverifiable`);
  }
  return { action: 'adhoc', appPath };
}

module.exports = ensureSigned;
module.exports.default = ensureSigned;
module.exports.ensureSigned = ensureSigned;
