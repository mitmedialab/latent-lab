'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');

const {
  DATA_ROOT_NAMES,
  NOTICE_MARKER,
  dataRootNameFor,
  applyDataRoot,
  sharedDataNoticeNeeded,
  markSharedDataNoticeShown,
} = require('../native/data-root');
const { selectOrphans, LATENTLAB_INSTANCE_VAR } = require('../native/orphan-cleanup');

const APP_DATA = '/Users/someone/Library/Application Support';
const PKG = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8'));

/** A stand-in for Electron's `app`: userData derives from the package name. */
function fakeApp() {
  const paths = { appData: APP_DATA, userData: path.join(APP_DATA, PKG.name) };
  const calls = [];
  return {
    calls,
    getPath: (k) => paths[k],
    setPath: (k, v) => { calls.push([k, v]); paths[k] = v; },
  };
}

test('an unbranded build keeps the default data root exactly', () => {
  for (const brand of [null, undefined, '', '  ', 'platform', 'nope', 42]) {
    assert.equal(dataRootNameFor(brand), null, `brand ${String(brand)}`);
    const app = fakeApp();
    const roots = applyDataRoot(app, brand);
    assert.deepEqual(app.calls, [], 'setPath must not be called');
    assert.equal(app.getPath('userData'), path.join(APP_DATA, 'latentlab-desktop'));
    assert.deepEqual(roots, {
      dataRoot: path.join(APP_DATA, 'latentlab-desktop'),
      sharedRoot: path.join(APP_DATA, 'latentlab-desktop'),
      branded: false,
    });
  }
});

test('a packaged filescape build gets its own data root beside the default one', () => {
  assert.equal(dataRootNameFor('filescape'), 'filescape-desktop');
  assert.equal(dataRootNameFor(' FileScape '), 'filescape-desktop');
  const app = fakeApp();
  const roots = applyDataRoot(app, 'filescape');
  assert.deepEqual(app.calls, [['userData', path.join(APP_DATA, 'filescape-desktop')]]);
  assert.equal(app.getPath('userData'), path.join(APP_DATA, 'filescape-desktop'));
  assert.deepEqual(roots, {
    dataRoot: path.join(APP_DATA, 'filescape-desktop'),
    sharedRoot: path.join(APP_DATA, 'latentlab-desktop'),
    branded: true,
  });
});

test('object keys of the brand table are not mistaken for brands', () => {
  for (const brand of ['constructor', 'toString', '__proto__', 'hasOwnProperty']) {
    assert.equal(dataRootNameFor(brand), null, brand);
  }
});

test('no data root name contains another, or the unbranded one', () => {
  // Orphan cleanup matches the data root as a substring of a command line.
  const names = [PKG.name, ...Object.values(DATA_ROOT_NAMES)];
  assert.equal(new Set(names).size, names.length);
  for (const a of names) {
    for (const b of names) {
      if (a !== b) assert.ok(!a.includes(b), `${a} contains ${b}`);
    }
    assert.match(a, /^[a-z0-9-]+$/);
  }
});

test('each app\'s orphan cleanup leaves the other app\'s services alone', () => {
  const rootOf = (name) => path.join(APP_DATA, name);
  const bundle = (appName) => `/Applications/${appName}.app/Contents/Resources/app`;
  const fingerprintsFor = (name, appName) => [
    `${LATENTLAB_INSTANCE_VAR}=${rootOf(name)}`,
    rootOf(name),
    `${bundle(appName)}/latentlab`,
    `${bundle(appName)}/bin`,
  ];
  const servicesOf = (name, appName, basePid) => [
    { pid: basePid, command: `${bundle(appName)}/bin/pgsql/bin/postgres -D ${rootOf(name)}/pgdata -p 5433` },
    { pid: basePid + 1, command: `${rootOf(name)}/backend-venv/bin/python -m uvicorn main:app ${LATENTLAB_INSTANCE_VAR}=${rootOf(name)}` },
    { pid: basePid + 2, command: `node server.js ${LATENTLAB_INSTANCE_VAR}=${rootOf(name)}` },
  ];
  const platform = servicesOf('latentlab-desktop', 'Latent Lab', 100);
  const filescape = servicesOf('filescape-desktop', 'filescape', 200);
  const all = [...platform, ...filescape];

  assert.deepEqual(
    selectOrphans(all, fingerprintsFor('filescape-desktop', 'filescape'), new Set()),
    filescape
  );
  assert.deepEqual(
    selectOrphans(all, fingerprintsFor('latentlab-desktop', 'Latent Lab'), new Set()),
    platform
  );
  // The regression: with one shared root, filescape's sweep took Latent Lab's services.
  assert.equal(
    selectOrphans(platform, fingerprintsFor('latentlab-desktop', 'filescape'), new Set()).length,
    platform.length
  );
});

test('main.js re-points userData before anything reads it', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  const apply = src.indexOf('native.applyDataRoot(app, packagedBrand)');
  assert.ok(apply > 0, 'main.js must call native.applyDataRoot(app, packagedBrand)');
  for (const reader of ["getPath('userData')", 'native.init(', 'whenReady(', 'function initLogging']) {
    const at = src.indexOf(reader);
    assert.ok(at > apply, `${reader} must come after applyDataRoot`);
  }
  // Called at module load, not inside a function that runs after `ready`.
  const line = src.slice(src.lastIndexOf('\n', apply) + 1, apply);
  assert.equal(line, 'const dataRoots = ');
});

test('both DMGs are packaged from one package name; only the brand tells them apart', () => {
  assert.equal(PKG.name, 'latentlab-desktop');
  assert.equal(PKG.brand, undefined, 'the source package.json is unbranded');
  assert.match(PKG.scripts['build:mac:filescape'], /-c\.extraMetadata\.brand=filescape\b/);
  assert.doesNotMatch(PKG.scripts['build:mac'], /extraMetadata\.brand/);
});

test('the shared-folder notice shows once, and only to a branded build with earlier data', (t) => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'data-root-'));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const sharedRoot = path.join(tmp, 'latentlab-desktop');
  const dataRoot = path.join(tmp, 'filescape-desktop');
  const roots = { dataRoot, sharedRoot, branded: true };

  // Fresh machine: nothing anywhere.
  assert.equal(sharedDataNoticeNeeded(roots), false);

  // The shared folder was set up by an earlier build (of either app).
  fs.mkdirSync(sharedRoot, { recursive: true });
  fs.writeFileSync(path.join(sharedRoot, '.setup-complete'), '{}');
  const before = fs.readdirSync(sharedRoot);
  assert.equal(sharedDataNoticeNeeded(roots), true);

  // An unbranded build never shows it.
  assert.equal(sharedDataNoticeNeeded({ dataRoot: sharedRoot, sharedRoot, branded: false }), false);
  assert.equal(sharedDataNoticeNeeded(null), false);

  // Shown once; nothing is written to the shared folder.
  markSharedDataNoticeShown(roots);
  assert.ok(fs.existsSync(path.join(dataRoot, NOTICE_MARKER)));
  assert.equal(sharedDataNoticeNeeded(roots), false);
  assert.deepEqual(fs.readdirSync(sharedRoot), before);

  // A branded root that is already set up never shows it either.
  fs.rmSync(path.join(dataRoot, NOTICE_MARKER));
  fs.writeFileSync(path.join(dataRoot, '.setup-complete'), '{}');
  assert.equal(sharedDataNoticeNeeded(roots), false);
});
