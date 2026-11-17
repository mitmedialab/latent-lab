'use strict';

// Apple Mail access check for the "Map your Mail" door (ADR-082).

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('path');

const { FULL_DISK_ACCESS_URL, mailRoot, checkMailAccess } = require('../native/mail-access');

const HOME = '/Users/someone';
const ROOT = path.join(HOME, 'Library', 'Mail');

function fakeFs(tree) {
  return {
    readdirSync(dir) {
      const entry = tree[dir];
      if (entry instanceof Error) throw entry;
      if (!entry) {
        const err = new Error('ENOENT');
        err.code = 'ENOENT';
        throw err;
      }
      return entry;
    },
  };
}

function denied() {
  const err = new Error('EPERM: operation not permitted, scandir');
  err.code = 'EPERM';
  return err;
}

test('the Mail root is ~/Library/Mail', () => {
  assert.equal(mailRoot(HOME), ROOT);
});

test('a readable store is granted, and the newest V<n> directory is the store', () => {
  const fs = fakeFs({
    [ROOT]: ['V9', 'V10', 'PersistenceInfo.plist'],
    [path.join(ROOT, 'V10')]: ['MailData'],
  });
  assert.deepEqual(checkMailAccess({ fs, home: HOME, platform: 'darwin' }), {
    status: 'granted',
    path: ROOT,
    store: path.join(ROOT, 'V10'),
  });
});

test('EPERM on the listing means Full Disk Access is off', () => {
  const fs = fakeFs({ [ROOT]: denied() });
  assert.deepEqual(checkMailAccess({ fs, home: HOME, platform: 'darwin' }), {
    status: 'denied',
    path: ROOT,
  });
});

test('EPERM on the store itself is denied too', () => {
  const fs = fakeFs({ [ROOT]: ['V10'], [path.join(ROOT, 'V10')]: denied() });
  assert.equal(checkMailAccess({ fs, home: HOME, platform: 'darwin' }).status, 'denied');
});

test('no Mail directory, or no V<n> store, is missing — not denied', () => {
  assert.equal(checkMailAccess({ fs: fakeFs({}), home: HOME, platform: 'darwin' }).status, 'missing');
  const fs = fakeFs({ [ROOT]: ['Bundles'] });
  assert.equal(checkMailAccess({ fs, home: HOME, platform: 'darwin' }).status, 'missing');
});

test('other platforms are unsupported without touching the disk', () => {
  const fs = { readdirSync() { throw new Error('must not be called'); } };
  assert.equal(checkMailAccess({ fs, home: HOME, platform: 'linux' }).status, 'unsupported');
});

test('the settings link opens the Full Disk Access pane', () => {
  assert.match(FULL_DISK_ACCESS_URL, /^x-apple\.systempreferences:.*Privacy_AllFiles$/);
});
