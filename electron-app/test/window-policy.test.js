/**
 * Unit tests for native/window-policy.js: what the window may navigate to,
 * and which local paths the open-file / reveal-in-finder IPCs may hand to
 * the OS. Pure — the filesystem is a stub.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const {
  clientOrigins,
  classifyNavigation,
  localPathFromInput,
  allowedRootsFromEnv,
  resolveAllowedLocalPath,
} = require('../native/window-policy');

const ORIGINS = clientOrigins(3000);

test('clientOrigins names both spellings of the local client and rejects a non-port', () => {
  assert.deepEqual(ORIGINS, ['http://localhost:3000', 'http://127.0.0.1:3000']);
  assert.deepEqual(clientOrigins(3007), ['http://localhost:3007', 'http://127.0.0.1:3007']);
  assert.throws(() => clientOrigins('abc'));
  assert.throws(() => clientOrigins(70000));
});

test('classifyNavigation keeps the window on the local client only', () => {
  assert.equal(classifyNavigation('http://localhost:3000/app', ORIGINS), 'allow');
  assert.equal(classifyNavigation('http://127.0.0.1:3000/dataset/x?y=1', ORIGINS), 'allow');
  // Another port is another program.
  assert.equal(classifyNavigation('http://localhost:8000/docs', ORIGINS), 'external');
  assert.equal(classifyNavigation('https://example.com/article', ORIGINS), 'external');
  // Lookalikes of the client origin leave the window (or are unparseable).
  assert.equal(classifyNavigation('http://localhost.evil.com:3000/', ORIGINS), 'external');
  assert.equal(classifyNavigation('http://evil.com/http://localhost:3000/', ORIGINS), 'external');
  assert.equal(classifyNavigation('http://localhost:3000.evil.com/', ORIGINS), 'deny');
  // A blob: URL inherits the page's origin — it is still not the client.
  assert.equal(classifyNavigation('blob:http://localhost:3000/abc', ORIGINS), 'deny');
});

test('classifyNavigation routes file: URLs to the local-path check and denies every other scheme', () => {
  assert.equal(classifyNavigation('file:///Users/me/Documents/a.pdf', ORIGINS), 'local-file');
  for (const bad of [
    'javascript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    'vbscript:x',
    'blob:http://localhost:3000/abc',
    'ms-word:ofe|u|https://x',
    'about:blank',
    'not a url',
    '',
    undefined,
    null,
  ]) {
    assert.equal(classifyNavigation(bad, ORIGINS), 'deny', String(bad));
  }
});

test('localPathFromInput accepts file: URLs and absolute paths only', () => {
  assert.equal(localPathFromInput('file:///Users/me/My%20Docs/a.pdf'), '/Users/me/My Docs/a.pdf');
  assert.equal(localPathFromInput('/Users/me/a.pdf'), '/Users/me/a.pdf');
  assert.equal(localPathFromInput('  /Users/me/a.pdf  '), '/Users/me/a.pdf');
  assert.equal(localPathFromInput('Users/me/a.pdf'), null);
  assert.equal(localPathFromInput('https://example.com/a.pdf'), null);
  assert.equal(localPathFromInput('javascript:alert(1)'), null);
  assert.equal(localPathFromInput('file://host/share/a.pdf'), null); // a remote host is not a local file
  assert.equal(localPathFromInput('/Users/me/a.pdf\0.txt'), null);
  assert.equal(localPathFromInput(''), null);
  assert.equal(localPathFromInput(42), null);
});

test('allowedRootsFromEnv mirrors the servers\' allowlist and adds the data root and the Mail store', () => {
  const roots = allowedRootsFromEnv(
    { LATENTLAB_LOCAL_FOLDER_ROOTS: '/data/shared:/mnt/corpus: ', DATASETS_PATH: '/Users/me/Desktop' },
    { dataRoot: '/Users/me/Library/Application Support/filescape-desktop', home: '/Users/me' },
  );
  assert.deepEqual(roots, [
    '/data/shared',
    '/mnt/corpus',
    '/Users/me/Desktop',
    '/Users/me/Library/Application Support/filescape-desktop',
    '/Users/me/Library/Mail',
  ]);
  // Relative entries and duplicates are dropped; nothing is invented.
  assert.deepEqual(allowedRootsFromEnv({ LATENTLAB_LOCAL_FOLDER_ROOTS: 'relative:/a:/a' }), ['/a']);
  assert.deepEqual(allowedRootsFromEnv({}), []);
});

/**
 * A filesystem stub: `files` exist (at their real paths); `links` map a
 * symlink path to its real target, and a path under a link resolves
 * through it, as the real fs does for both existsSync and realpathSync.
 */
function fakeFs(files, links = {}) {
  const real = new Set(files);
  const through = (p) => {
    for (const [link, target] of Object.entries(links)) {
      if (p === link) return target;
      if (p.startsWith(`${link}/`)) return target + p.slice(link.length);
    }
    return p;
  };
  const present = (p) => real.has(p) || [...real].some((f) => f.startsWith(`${p}/`));
  return {
    existsSync: (p) => present(through(p)) || Object.keys(links).includes(p),
    realpathSync: (p) => {
      const resolved = through(p);
      if (!present(resolved)) {
        const err = new Error('ENOENT');
        err.code = 'ENOENT';
        throw err;
      }
      return resolved;
    },
  };
}

const ROOTS = ['/Users/me/Desktop', '/Users/me/Library/Mail'];

test('resolveAllowedLocalPath opens an existing file under a root, from a path or a file: URL', () => {
  const fs = fakeFs(['/Users/me/Desktop/corpus/a b.pdf', '/Users/me/Library/Mail/V10/x.emlx']);
  assert.deepEqual(resolveAllowedLocalPath('/Users/me/Desktop/corpus/a b.pdf', ROOTS, { fs }), {
    path: '/Users/me/Desktop/corpus/a b.pdf',
  });
  assert.deepEqual(resolveAllowedLocalPath('file:///Users/me/Desktop/corpus/a%20b.pdf', ROOTS, { fs }), {
    path: '/Users/me/Desktop/corpus/a b.pdf',
  });
  // The renderer strips "file://" and sends the still-encoded path.
  assert.deepEqual(resolveAllowedLocalPath('/Users/me/Desktop/corpus/a%20b.pdf', ROOTS, { fs }), {
    path: '/Users/me/Desktop/corpus/a b.pdf',
  });
  assert.deepEqual(resolveAllowedLocalPath('/Users/me/Library/Mail/V10/x.emlx', ROOTS, { fs }), {
    path: '/Users/me/Library/Mail/V10/x.emlx',
  });
});

test('resolveAllowedLocalPath refuses paths outside the roots, traversal, symlinks out, and missing files', () => {
  const fs = fakeFs(
    ['/Users/me/Desktop/a.pdf', '/etc/passwd', '/Applications/Calculator.app', '/Users/me/Desktop/sub/x'],
    { '/Users/me/Desktop/escape': '/etc' },
  );
  assert.ok('error' in resolveAllowedLocalPath('/etc/passwd', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('/Applications/Calculator.app', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('/Users/me/Desktop/../.ssh/id_rsa', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('/Users/me/Desktop/escape/passwd', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('/Users/me/Desktopx/a.pdf', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('/Users/me/Desktop/missing.pdf', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('https://example.com/a.pdf', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('javascript:alert(1)', ROOTS, { fs }));
  assert.ok('error' in resolveAllowedLocalPath('/Users/me/Desktop/a.pdf', [], { fs }));
  assert.ok('error' in resolveAllowedLocalPath(undefined, ROOTS, { fs }));
});

test('resolveAllowedLocalPath follows a root that is itself a symlink', () => {
  // iCloud Desktop: ~/Desktop -> ~/Library/Mobile Documents/.../Desktop
  const real = '/Users/me/Library/Mobile Documents/com~apple~CloudDocs/Desktop';
  const fs = fakeFs([`${real}/a.pdf`], { '/Users/me/Desktop': real });
  assert.deepEqual(resolveAllowedLocalPath('/Users/me/Desktop/a.pdf', ['/Users/me/Desktop'], { fs }), {
    path: `${real}/a.pdf`,
  });
  assert.equal(path.isAbsolute(real), true);
});
