/**
 * Unit tests for python-manager.parserPython()
 *
 * The OCR parser must start on Macs with no system Python by reusing the
 * uv-managed backend venv's interpreter. These tests cover the resolution
 * order (managed venv first, system fallback) with a temp dataRoot; the
 * actual venv creation + uvicorn launch is macOS-specific and exercised
 * via `make run electron-dev`.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');

const tmpDataRoot = fs.mkdtempSync(path.join(os.tmpdir(), 'latentlab-parser-test-'));

const fakeElectronApp = {
  isPackaged: false,
  getPath(_name) {
    return tmpDataRoot;
  },
};

const paths = require('../native/paths');
paths.init(fakeElectronApp);

const pythonManager = require('../native/python-manager');
const { findPython } = require('../native/process-utils');

test.after(() => {
  fs.rmSync(tmpDataRoot, { recursive: true, force: true });
});

test('parserPython prefers the managed backend venv interpreter', () => {
  const venvBin = path.join(paths.backendVenvDir(), 'bin');
  fs.mkdirSync(venvBin, { recursive: true });
  const venvPy = path.join(venvBin, 'python');
  fs.writeFileSync(venvPy, '#!/bin/sh\n');
  try {
    assert.equal(pythonManager.parserPython(), venvPy);
  } finally {
    fs.rmSync(paths.backendVenvDir(), { recursive: true, force: true });
  }
});

test('parserPython falls back to system Python when no venv exists', () => {
  assert.ok(!fs.existsSync(pythonManager.venvPython()), 'precondition: no venv');
  const sys = findPython();
  const expected = sys ? sys.command : null;
  assert.equal(pythonManager.parserPython(), expected);
});
