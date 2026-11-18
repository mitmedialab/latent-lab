/**
 * OCR parser readiness — the truth about whether the parser service is up.
 *
 * The parser is started in the background by main.js through
 * `ocr_parser_service/run_native.sh`. Spawning that script says nothing
 * about the service: the script may die on its first line, or spend 10+
 * minutes building its venv on a first run. This module watches the child
 * until its /health endpoint answers or it exits, and records the outcome
 * in `<data root>/parser-status.json`:
 *
 *   { "state": "starting" | "ready" | "failed" | "unavailable",
 *     "phase": "...", "detail": "...", "updated_at": "<ISO time>" }
 *
 * The Python servers read that file (env `OCR_PARSER_STATUS_FILE`,
 * `shared/parser_status.py`): `failed` / `unavailable` make them treat the
 * parser as off even though `.env` says `OCR_PARSING=true`; `starting` and
 * `ready` leave the flags as configured.
 *
 * Everything here takes its collaborators as arguments (child process,
 * probe, clock) so it is unit-testable without Electron or a real parser.
 */

const fs = require('fs');
const path = require('path');
const http = require('http');

const STATUS_FILE_NAME = 'parser-status.json';
const PHASE_MARKER = 'PARSER_SETUP_PHASE:';

// A first run downloads several GB; do not give up on it early. An exit is
// detected immediately regardless, so this only bounds a hung set-up.
const DEFAULT_TIMEOUT_MS = 90 * 60 * 1000;
const DEFAULT_INTERVAL_MS = 2000;

function statusFilePath(dataRoot) {
  return path.join(dataRoot, STATUS_FILE_NAME);
}

/** Write the status atomically (the servers may read at any moment). Never throws. */
function writeStatus(file, status) {
  try {
    const body = JSON.stringify({ ...status, updated_at: new Date().toISOString() });
    const tmp = `${file}.${process.pid}.tmp`;
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(tmp, body);
    fs.renameSync(tmp, file);
    return true;
  } catch (_) {
    return false;
  }
}

function readStatus(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch (_) {
    return null;
  }
}

/** The last set-up phase announced in a chunk of the script's output, or null. */
function parsePhase(text) {
  let phase = null;
  for (const line of String(text).split(/\r?\n/)) {
    const at = line.indexOf(PHASE_MARKER);
    if (at !== -1) {
      const value = line.slice(at + PHASE_MARKER.length).trim();
      if (value) phase = value;
    }
  }
  return phase;
}

/** Keeps the last `limit` non-empty output lines, for the failure message. */
function createTail(limit = 8) {
  const lines = [];
  return {
    push(text) {
      for (const line of String(text).split(/\r?\n/)) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        lines.push(trimmed);
        if (lines.length > limit) lines.shift();
      }
    },
    text() {
      return lines.join('\n');
    },
  };
}

/** Resolve true when GET `url` answers 200 within `timeoutMs`. Never rejects. */
function httpProbe(url, timeoutMs = 3000) {
  return new Promise((resolve) => {
    let settled = false;
    const done = (ok) => {
      if (!settled) {
        settled = true;
        resolve(ok);
      }
    };
    try {
      const req = http.get(url, (res) => {
        res.resume();
        done(res.statusCode === 200);
      });
      req.setTimeout(timeoutMs, () => {
        req.destroy();
        done(false);
      });
      req.on('error', () => done(false));
    } catch (_) {
      done(false);
    }
  });
}

/**
 * Wait until the parser answers its health probe, exits, or times out.
 *
 * @param {object} opts
 * @param {EventEmitter} opts.child  the spawned process ('exit' / 'error')
 * @param {() => Promise<boolean>} opts.probe  true once /health answers
 * @returns {Promise<{state: 'ready'|'exited'|'timeout', code?, signal?, error?, elapsedMs}>}
 */
function waitForParser({
  child,
  probe,
  intervalMs = DEFAULT_INTERVAL_MS,
  timeoutMs = DEFAULT_TIMEOUT_MS,
  now = Date.now,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
}) {
  return new Promise((resolve) => {
    const started = now();
    let finished = false;
    let timer = null;

    const finish = (result) => {
      if (finished) return;
      finished = true;
      if (timer) clearTimer(timer);
      child.removeListener('exit', onExit);
      child.removeListener('error', onError);
      resolve({ ...result, elapsedMs: now() - started });
    };
    const onExit = (code, signal) => finish({ state: 'exited', code, signal });
    const onError = (err) => finish({ state: 'exited', code: null, signal: null, error: err && err.message });

    child.once('exit', onExit);
    child.once('error', onError);

    const tick = async () => {
      if (finished) return;
      let ok = false;
      try {
        ok = await probe();
      } catch (_) {
        ok = false;
      }
      if (finished) return;
      if (ok) return finish({ state: 'ready' });
      if (now() - started >= timeoutMs) return finish({ state: 'timeout' });
      timer = setTimer(tick, intervalMs);
    };
    tick();
  });
}

/** One sentence for the log / status file about why the parser is not up. */
function describeFailure(result, tailText) {
  let what;
  if (result.state === 'timeout') {
    what = `did not answer its health check within ${Math.round(result.elapsedMs / 60000)} min`;
  } else if (result.error) {
    what = `could not be started (${result.error})`;
  } else if (result.code !== null && result.code !== undefined) {
    what = `exited with code ${result.code} before becoming healthy`;
  } else {
    what = `was killed by ${result.signal || 'a signal'} before becoming healthy`;
  }
  const last = tailText ? ` Last output:\n${tailText}` : '';
  return `OCR parser ${what}.${last}`;
}

/**
 * Watch a spawned parser: record 'starting' (with the set-up phase as the
 * script announces it), then 'ready' or 'failed', and 'failed' again if a
 * ready parser later dies. Resolves true only when the service is healthy.
 *
 * @param {object} opts
 * @param {ChildProcess} opts.child   stdout / stderr are read for phases and the failure tail
 * @param {string} opts.statusFile
 * @param {() => Promise<boolean>} opts.probe
 * @param {(msg: string) => void} opts.log
 * @param {(msg: string) => void} opts.logError
 * @param {(phase: string) => void} [opts.onPhase]
 */
async function superviseParser({
  child,
  statusFile,
  probe,
  log = () => {},
  logError = () => {},
  onPhase = () => {},
  ...waitOptions
}) {
  const tail = createTail();
  let phase = 'starting';
  let settled = false;
  writeStatus(statusFile, { state: 'starting', phase });

  const onOutput = (data) => {
    const text = data.toString();
    tail.push(text);
    const next = parsePhase(text);
    if (next && next !== phase) {
      phase = next;
      if (!settled) writeStatus(statusFile, { state: 'starting', phase });
      try { onPhase(phase); } catch (_) {}
    }
  };
  if (child.stdout) child.stdout.on('data', onOutput);
  if (child.stderr) child.stderr.on('data', onOutput);

  const result = await waitForParser({ child, probe, ...waitOptions });
  settled = true;

  if (result.state === 'ready') {
    writeStatus(statusFile, { state: 'ready' });
    log(`[PARSER] OCR parser service is healthy (after ${Math.round(result.elapsedMs / 1000)}s)`);
    child.once('exit', (code, signal) => {
      const detail = `OCR parser stopped after start-up (${code !== null ? `code ${code}` : `signal ${signal}`}).`;
      writeStatus(statusFile, { state: 'failed', detail });
      logError(`[PARSER] ${detail} Scanned PDFs, .doc/.ppt/.xls and local image embedding are unavailable until the app is restarted.`);
    });
    return true;
  }

  const detail = describeFailure(result, tail.text());
  writeStatus(statusFile, { state: 'failed', phase, detail });
  logError(`[PARSER] ${detail}`);
  logError('[PARSER] The servers now treat the parser as unavailable: scanned PDFs and .doc/.ppt/.xls files are skipped and images are not embedded by the local vision model. Text files are unaffected.');
  return false;
}

module.exports = {
  STATUS_FILE_NAME,
  PHASE_MARKER,
  DEFAULT_TIMEOUT_MS,
  statusFilePath,
  writeStatus,
  readStatus,
  parsePhase,
  createTail,
  httpProbe,
  waitForParser,
  describeFailure,
  superviseParser,
};
