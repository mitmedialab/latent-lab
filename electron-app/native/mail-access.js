/**
 * Apple Mail access for the "Map your Mail" door (ADR-082).
 *
 * macOS protects ~/Library/Mail: a process may list it only when its app
 * holds Full Disk Access (System Settings → Privacy & Security). Nothing
 * can grant that programmatically, and the grant is read at launch — so
 * the door asks first, and when the answer is "denied" the UI sends the
 * user to the right pane and tells them to reopen the app.
 *
 * Pure: `fs` and `home` are injected so the unit tests need no Mail store.
 */

const path = require('path');

const FULL_DISK_ACCESS_URL =
  'x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles';

function mailRoot(home) {
  return path.join(home || '', 'Library', 'Mail');
}

/**
 * @returns {{status: 'granted'|'denied'|'missing'|'unsupported', path: string, store?: string}}
 *   granted     the store is readable (`store` = the newest V<n> directory)
 *   denied      macOS refused the listing: Full Disk Access is off
 *   missing     no ~/Library/Mail, or no V<n> store in it (Mail never set up)
 *   unsupported not macOS
 */
function checkMailAccess({ fs, home, platform = process.platform }) {
  const root = mailRoot(home);
  if (platform !== 'darwin') return { status: 'unsupported', path: root };
  let names;
  try {
    names = fs.readdirSync(root);
  } catch (error) {
    const code = error && error.code;
    if (code === 'EPERM' || code === 'EACCES') return { status: 'denied', path: root };
    return { status: 'missing', path: root };
  }
  const versions = names
    .map((name) => /^V(\d+)$/.exec(name))
    .filter(Boolean)
    .sort((a, b) => Number(b[1]) - Number(a[1]));
  if (!versions.length) return { status: 'missing', path: root };
  const store = path.join(root, versions[0][0]);
  try {
    fs.readdirSync(store);
  } catch (error) {
    const code = error && error.code;
    if (code === 'EPERM' || code === 'EACCES') return { status: 'denied', path: root };
    return { status: 'missing', path: root };
  }
  return { status: 'granted', path: root, store };
}

module.exports = { FULL_DISK_ACCESS_URL, mailRoot, checkMailAccess };
