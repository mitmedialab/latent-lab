'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const { ensureSigned } = require('../scripts/ensure-signed');

/** A fake codesign: `verifyResults` are consumed one per --verify call. */
function fakeExec(verifyResults) {
  const calls = [];
  const exec = (file, args) => {
    calls.push([file, ...args]);
    if (args[0] === '--verify') {
      const ok = verifyResults.shift();
      if (!ok) throw new Error('resource envelope invalid');
    }
  };
  return { exec, calls };
}

const ctx = (overrides = {}) => ({
  electronPlatformName: 'darwin',
  appOutDir: '/build/dist/mac-arm64',
  packager: { appInfo: { productFilename: 'filescape' } },
  ...overrides,
});

test('does nothing off macOS', async () => {
  const { exec, calls } = fakeExec([]);
  const r = await ensureSigned(ctx({ electronPlatformName: 'linux' }), exec);
  assert.equal(r.action, 'skip');
  assert.deepEqual(calls, []);
});

test('leaves a bundle that already verifies alone', async () => {
  const { exec, calls } = fakeExec([true]);
  const r = await ensureSigned(ctx(), exec);
  assert.equal(r.action, 'none');
  assert.equal(r.appPath, '/build/dist/mac-arm64/filescape.app');
  // Exactly one call, and it is a verify — never a sign.
  assert.deepEqual(calls, [
    ['codesign', '--verify', '--deep', '--strict', '/build/dist/mac-arm64/filescape.app'],
  ]);
});

test('ad-hoc signs a bundle electron-builder left with a broken seal, then re-verifies', async () => {
  const { exec, calls } = fakeExec([false, true]);
  const r = await ensureSigned(ctx(), exec);
  assert.equal(r.action, 'adhoc');
  assert.deepEqual(calls, [
    ['codesign', '--verify', '--deep', '--strict', '/build/dist/mac-arm64/filescape.app'],
    ['codesign', '--force', '--deep', '--sign', '-', '/build/dist/mac-arm64/filescape.app'],
    ['codesign', '--verify', '--deep', '--strict', '/build/dist/mac-arm64/filescape.app'],
  ]);
});

test('fails loudly if the bundle still does not verify after ad-hoc signing', async () => {
  const { exec } = fakeExec([false, false]);
  await assert.rejects(() => ensureSigned(ctx(), exec), /unverifiable/);
});

test('uses the packaged product name, so the filescape brand resolves its own bundle', async () => {
  const { exec, calls } = fakeExec([true]);
  await ensureSigned(ctx({ packager: { appInfo: { productFilename: 'Latent Lab' } } }), exec);
  assert.equal(calls[0].at(-1), '/build/dist/mac-arm64/Latent Lab.app');
});
