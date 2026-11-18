/**
 * Shell behaviour of ocr_parser_service/run_native.sh with a STUB python:
 * a venv path containing a space (the desktop app's data root is under
 * "~/Library/Application Support"), and a venv left incomplete by an
 * interrupted set-up. Nothing is installed and no service starts — the stub
 * records how it was invoked. The real multi-GB install is not exercised.
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const { spawnSync } = require('node:child_process');

const SCRIPT_SRC = path.join(__dirname, '..', '..', 'ocr_parser_service', 'run_native.sh');
const hasBash = fs.existsSync('/bin/bash');

// The stub stands in for both the base interpreter and the venv's python.
// `-m venv` copies it into <venv>/bin/python; "dependencies installed" is a
// marker file beside the venv's bin/, which the readiness check consults.
const STUB = `#!/bin/sh
echo "$0|$*" >> "$STUB_LOG"
here="$(cd "$(dirname "$0")" && pwd)"
case "$1" in
  --version) echo "Python 3.12.0" ;;
  -m)
    case "$2" in
      venv)
        for last; do :; done
        case " $* " in *" --clear "*) rm -rf "$last" ;; esac
        mkdir -p "$last/bin"
        cp "$0" "$last/bin/python"
        : > "$last/bin/activate"
        ;;
      pip)
        case "$*" in *requirements-native.txt*) : > "$here/../.deps-installed" ;; esac
        ;;
      uvicorn) echo "STUB UVICORN STARTED" ;;
    esac
    ;;
  -c)
    case "$2" in
      *find_spec*) [ -f "$here/../.deps-installed" ] || exit 1 ;;
    esac
    ;;
esac
exit 0
`;

function sandbox() {
  // Spaces in BOTH the script directory and the venv path.
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'Application Support '));
  const scriptDir = path.join(root, 'app bundle', 'ocr_parser_service');
  fs.mkdirSync(scriptDir, { recursive: true });
  fs.copyFileSync(SCRIPT_SRC, path.join(scriptDir, 'run_native.sh'));
  fs.writeFileSync(path.join(scriptDir, 'requirements-native.txt'), '');
  const stub = path.join(root, 'base python', 'python3');
  fs.mkdirSync(path.dirname(stub), { recursive: true });
  fs.writeFileSync(stub, STUB, { mode: 0o755 });
  const venv = path.join(root, 'data root', 'parser-venv');
  const logFile = path.join(root, 'stub.log');
  const run = () => {
    const res = spawnSync('/bin/bash', [path.join(scriptDir, 'run_native.sh')], {
      encoding: 'utf8',
      timeout: 60000,
      env: {
        PATH: '/usr/bin:/bin',
        HOME: root,
        PARSER_PYTHON: stub,
        PARSER_VENV_DIR: venv,
        STUB_LOG: logFile,
        PORT: '1',
        OLLAMA_BASE_URL: 'http://127.0.0.1:1',
      },
    });
    const calls = fs.existsSync(logFile)
      ? fs.readFileSync(logFile, 'utf8').trim().split('\n')
      : [];
    return { ...res, calls };
  };
  const reset = () => fs.rmSync(logFile, { force: true });
  return { root, venv, stub, run, reset, cleanup: () => fs.rmSync(root, { recursive: true, force: true }) };
}

const venvPy = (sb) => path.join(sb.venv, 'bin', 'python');
const called = (calls, exe, re) => calls.some((c) => c.startsWith(`${exe}|`) && re.test(c));

test('no $PYTHON use is left unquoted in run_native.sh', () => {
  const lines = fs.readFileSync(SCRIPT_SRC, 'utf8').split('\n');
  const offenders = lines.filter((line) => {
    if (/^\s*#/.test(line) || /^\s*echo /.test(line)) return false;
    return /(^|[^"{])\$(PYTHON|SYS_PYTHON)\b/.test(line);
  });
  assert.deepEqual(offenders, []);
});

test('first run with a space in the venv path: sets up, then starts uvicorn', { skip: !hasBash }, () => {
  const sb = sandbox();
  try {
    const res = sb.run();
    assert.equal(res.status, 0, res.stderr);
    assert.doesNotMatch(res.stderr, /No such file or directory/);
    assert.ok(called(res.calls, sb.stub, /-m venv --clear /), 'venv created with the base python');
    assert.ok(called(res.calls, venvPy(sb), /-m pip install -r requirements-native\.txt/));
    assert.ok(called(res.calls, venvPy(sb), /-m pip install \.\/custom_docling/), 'managed venv: non-editable');
    assert.ok(called(res.calls, venvPy(sb), /-m uvicorn main:app .*--port 1/));
    assert.match(res.stdout, /STUB UVICORN STARTED/);
    assert.match(res.stdout, /PARSER_SETUP_PHASE: downloading and installing dependencies/);
    assert.match(res.stdout, /PARSER_SETUP_PHASE: starting the service/);
  } finally {
    sb.cleanup();
  }
});

test('a complete venv is reused: no set-up on the second run', { skip: !hasBash }, () => {
  const sb = sandbox();
  try {
    assert.equal(sb.run().status, 0);
    sb.reset();
    const res = sb.run();
    assert.equal(res.status, 0, res.stderr);
    assert.ok(!res.calls.some((c) => / -m venv /.test(` ${c.split('|')[1]}`)), 'no venv rebuild');
    assert.ok(!res.calls.some((c) => /requirements-native/.test(c)), 'no reinstall');
    assert.ok(called(res.calls, venvPy(sb), /-m uvicorn/));
  } finally {
    sb.cleanup();
  }
});

test('an incomplete venv (set-up died half way) is rebuilt, not trusted', { skip: !hasBash }, () => {
  const sb = sandbox();
  try {
    // What an interrupted first run leaves: interpreter + activate, no deps.
    fs.mkdirSync(path.join(sb.venv, 'bin'), { recursive: true });
    fs.copyFileSync(sb.stub, venvPy(sb));
    fs.chmodSync(venvPy(sb), 0o755);
    fs.writeFileSync(path.join(sb.venv, 'bin', 'activate'), '');

    const res = sb.run();
    assert.equal(res.status, 0, res.stderr);
    assert.match(res.stdout, /is incomplete/);
    assert.ok(called(res.calls, sb.stub, /-m venv --clear /));
    assert.ok(called(res.calls, venvPy(sb), /-m pip install -r requirements-native\.txt/));
    assert.ok(called(res.calls, venvPy(sb), /-m uvicorn/));
  } finally {
    sb.cleanup();
  }
});

test('a bare directory with no interpreter is rebuilt too', { skip: !hasBash }, () => {
  const sb = sandbox();
  try {
    fs.mkdirSync(sb.venv, { recursive: true });
    const res = sb.run();
    assert.equal(res.status, 0, res.stderr);
    assert.ok(called(res.calls, sb.stub, /-m venv --clear /));
    assert.ok(called(res.calls, venvPy(sb), /-m uvicorn/));
  } finally {
    sb.cleanup();
  }
});

test('a failed install exits non-zero and leaves the venv incomplete for the next start', { skip: !hasBash }, () => {
  const sb = sandbox();
  try {
    // Base python whose venv python fails `pip install -r`.
    const failing = STUB.replace(
      'case "$*" in *requirements-native.txt*) : > "$here/../.deps-installed" ;; esac',
      'case "$*" in *requirements-native.txt*) echo "ERROR: No space left on device" >&2; exit 1 ;; esac'
    );
    fs.writeFileSync(sb.stub, failing, { mode: 0o755 });
    const res = sb.run();
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /No space left on device/);
    assert.ok(!res.calls.some((c) => /-m uvicorn/.test(c)), 'the service must not start');

    // Next start, with a working installer: detected and rebuilt.
    fs.writeFileSync(sb.stub, STUB, { mode: 0o755 });
    sb.reset();
    const again = sb.run();
    assert.equal(again.status, 0, again.stderr);
    assert.match(again.stdout, /is incomplete/);
    assert.ok(called(again.calls, venvPy(sb), /-m uvicorn/));
  } finally {
    sb.cleanup();
  }
});
