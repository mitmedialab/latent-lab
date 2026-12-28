/**
 * Shared process management utilities used by all service managers.
 */

const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const net = require('net');
const http = require('http');

/** Augment PATH with standard macOS binary locations. */
function withPathedEnv(env) {
  const home = env.HOME || process.env.HOME || '';
  const extra = [
    '/opt/homebrew/bin',
    '/opt/homebrew/sbin',
    '/usr/local/bin',
    '/usr/bin',
    '/bin',
    '/usr/sbin',
    '/sbin',
    `${home}/.local/bin`,
  ];
  const current = env.PATH || process.env.PATH || '';
  const parts = current.split(':');
  for (const dir of extra) {
    if (!parts.includes(dir)) parts.push(dir);
  }
  return { ...env, PATH: parts.join(':') };
}

/** Run a command and capture stdout/stderr. Rejects on non-zero exit. */
function runCapture(cmd, args, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(cmd, args, {
      stdio: ['ignore', 'pipe', 'pipe'],
      ...options,
      env: withPathedEnv(options.env || process.env),
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (d) => (stdout += d.toString()));
    child.stderr.on('data', (d) => (stderr += d.toString()));
    child.on('error', reject);
    child.on('exit', (code) => {
      if (code === 0) resolve({ stdout, stderr });
      else reject(new Error(`${cmd} exited with ${code}: ${stderr || stdout}`));
    });
  });
}

/** Run a command with a timeout. Rejects on non-zero exit or timeout. */
function runWithTimeout(cmd, args, options = {}, timeoutMs = 120000, logger = null) {
  return new Promise((resolve, reject) => {
    const log = logger || console.log;
    log(`[CMD] ${cmd} ${args.join(' ')}`);

    const child = spawn(cmd, args, {
      stdio: ['ignore', 'pipe', 'pipe'],
      ...options,
      env: withPathedEnv(options.env || process.env),
    });
    let finished = false;
    let stdout = '';
    let stderr = '';

    child.stdout.on('data', (d) => {
      stdout += d.toString();
      log(`[OUT] ${d.toString().trim()}`);
    });
    child.stderr.on('data', (d) => {
      stderr += d.toString();
      log(`[ERR] ${d.toString().trim()}`);
    });

    const timer = setTimeout(() => {
      if (finished) return;
      try { child.kill('SIGKILL'); } catch (_) {}
      reject(new Error(`Timeout after ${timeoutMs}ms: ${cmd} ${args.join(' ')}`));
    }, timeoutMs);

    child.on('error', (err) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      reject(err);
    });

    child.on('exit', (code) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      if (code === 0) resolve({ stdout, stderr });
      else reject(new Error(`${cmd} exited with ${code}: ${stderr || stdout}`));
    });
  });
}

/** Spawn a long-running service process. Returns the ChildProcess. */
function spawnService(cmd, args, options = {}, logger = null) {
  const log = logger || console.log;
  log(`[SPAWN] ${cmd} ${args.join(' ')}`);

  const child = spawn(cmd, args, {
    stdio: ['ignore', 'pipe', 'pipe'],
    detached: true,
    ...options,
    env: withPathedEnv(options.env || process.env),
  });

  child.stdout.on('data', (d) => log(`[OUT] ${d.toString().trim()}`));
  child.stderr.on('data', (d) => log(`[ERR] ${d.toString().trim()}`));
  child.on('error', (err) => log(`[PROC ERROR] ${err.message}`));
  child.unref();

  return child;
}

/** Check if a TCP port is available. */
function checkPortAvailable(port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.once('listening', () => {
      server.close(() => resolve(true));
    });
    server.listen(port, '0.0.0.0');
  });
}

/** Wait for an HTTP URL to respond with a success status (2xx). */
function waitForHttp(url, timeoutMs = 120000, intervalMs = 1500) {
  return new Promise((resolve, reject) => {
    const start = Date.now();
    const tryOnce = () => {
      const req = http.get(url, (res) => {
        res.resume();
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve();
        } else {
          // Got a response but not a healthy one — retry
          if (Date.now() - start > timeoutMs) reject(new Error(`Timeout waiting for ${url} (last status: ${res.statusCode})`));
          else setTimeout(tryOnce, intervalMs);
        }
      });
      req.on('error', () => {
        if (Date.now() - start > timeoutMs) reject(new Error(`Timeout waiting for ${url}`));
        else setTimeout(tryOnce, intervalMs);
      });
      req.setTimeout(5000, () => {
        req.destroy();
      });
    };
    tryOnce();
  });
}

/** Wait for a TCP port to accept connections. */
function waitForPort(port, host = '127.0.0.1', timeoutMs = 30000, intervalMs = 500) {
  return new Promise((resolve, reject) => {
    const start = Date.now();
    const tryOnce = () => {
      const sock = new net.Socket();
      sock.once('connect', () => {
        sock.destroy();
        resolve();
      });
      sock.once('error', () => {
        sock.destroy();
        if (Date.now() - start > timeoutMs) reject(new Error(`Timeout waiting for ${host}:${port}`));
        else setTimeout(tryOnce, intervalMs);
      });
      sock.connect(port, host);
    };
    tryOnce();
  });
}

/**
 * Wait for a child process to emit a specific string in stdout or stderr.
 * Returns a promise that resolves when the pattern is found.
 */
function waitForProcessOutput(child, pattern, timeoutMs = 180000) {
  return new Promise((resolve, reject) => {
    let resolved = false;
    const check = (data) => {
      if (resolved) return;
      const text = data.toString();
      if (text.includes(pattern)) {
        resolved = true;
        resolve();
      }
    };
    child.stdout.on('data', check);
    child.stderr.on('data', check);
    const timer = setTimeout(() => {
      if (!resolved) {
        resolved = true;
        reject(new Error(`Timeout waiting for process to output "${pattern}"`));
      }
    }, timeoutMs);
    child.on('exit', (code) => {
      if (!resolved) {
        resolved = true;
        clearTimeout(timer);
        reject(new Error(`Process exited with code ${code} before outputting "${pattern}"`));
      }
    });
  });
}

/**
 * Walk up the process tree from `pid` and return every ancestor's PID
 * (including `pid` itself). Used by orphan cleanup to avoid signalling
 * ourselves or any process in our own ancestor chain.
 */
function getAncestorPids(pid) {
  const result = new Set();
  let current = pid;
  let safety = 64;
  while (current && current !== 1 && safety-- > 0) {
    if (result.has(current)) break;
    result.add(current);
    try {
      const out = execSync(`ps -o ppid= -p ${current} 2>/dev/null`, {
        encoding: 'utf-8',
        timeout: 3000,
      }).trim();
      const ppid = parseInt(out, 10);
      if (!Number.isFinite(ppid) || ppid === current) break;
      current = ppid;
    } catch (_) {
      break;
    }
  }
  return result;
}

/**
 * List every process visible to the current user, with each row's command line
 * concatenated with its environment block (`ps -E`). macOS-only flag syntax.
 *
 * Returns [{ pid, command }, ...]. `command` is the full argv plus env, so a
 * caller can substring-match either argv tokens or env vars (e.g. tags).
 */
function listAllProcessesWithEnv() {
  try {
    const out = execSync('ps -E -ax -o pid=,command= 2>/dev/null', {
      encoding: 'utf-8',
      timeout: 10000,
      maxBuffer: 16 * 1024 * 1024,
    });
    const rows = [];
    for (const line of out.split('\n')) {
      const trimmed = line.replace(/^\s+/, '');
      if (!trimmed) continue;
      const sp = trimmed.indexOf(' ');
      if (sp === -1) continue;
      const pid = parseInt(trimmed.slice(0, sp), 10);
      if (!Number.isFinite(pid)) continue;
      rows.push({ pid, command: trimmed.slice(sp + 1) });
    }
    return rows;
  } catch (_) {
    return [];
  }
}

/**
 * Check if a port has a process listening on it using lsof.
 * More reliable than bind-testing on macOS.
 */
function isPortListening(port) {
  try {
    const result = execSync(
      `lsof -ti :${port} -sTCP:LISTEN 2>/dev/null`,
      { encoding: 'utf-8', timeout: 5000 }
    ).trim();
    return result.length > 0;
  } catch (_) {
    return false;
  }
}

/**
 * Of the processes listening on a port, the ones that are OURS: a row of the
 * `ps -E` listing (pid + argv + environment) whose pid is a listener and
 * that carries one of orphan-cleanup's fingerprints (the LATENTLAB_INSTANCE
 * tag, or a path under the data root / app source / bundled bin), minus the
 * excluded pids (ourselves and our ancestors). Pure; same selection rule as
 * orphan-cleanup.selectOrphans, so a third-party program that happens to
 * hold one of our preferred ports is never a candidate.
 */
function selectOwnedListeners(listenerPids, procs, fingerprints, excludedPids) {
  const wanted = new Set((listenerPids || []).map((p) => parseInt(p, 10)).filter(Number.isFinite));
  if (wanted.size === 0 || !Array.isArray(procs)) return [];
  // Lazy: orphan-cleanup requires this module.
  const { selectOrphans } = require('./orphan-cleanup');
  return selectOrphans(
    procs.filter((row) => row && wanted.has(row.pid)),
    fingerprints,
    excludedPids,
  );
}

/**
 * Kill the Latent Lab processes listening on a port (a stale server from a
 * crashed run). Only processes orphan-cleanup would recognise as ours are
 * signalled — this used to SIGKILL whatever held the port, which on a
 * shared default (3000, 8000, 9000, 11434) is as likely to be the user's
 * own dev server or Ollama.app. Returns the number killed.
 */
function killProcessesOnPort(port) {
  let pids = [];
  try {
    const result = execSync(
      `lsof -ti :${port} -sTCP:LISTEN 2>/dev/null`,
      { encoding: 'utf-8', timeout: 5000 }
    ).trim();
    pids = result ? result.split('\n').filter(Boolean) : [];
  } catch (_) {
    return 0;
  }
  if (pids.length === 0) return 0;

  let fingerprints = [];
  try { fingerprints = require('./orphan-cleanup').buildFingerprints(); } catch (_) {}
  if (fingerprints.length === 0) return 0;
  const procs = listAllProcessesWithEnv();
  if (procs.length === 0) return 0;
  const excluded = getAncestorPids(process.pid);
  excluded.add(process.pid);

  const ours = selectOwnedListeners(pids, procs, fingerprints, excluded);
  for (const { pid } of ours) {
    try { process.kill(pid, 'SIGKILL'); } catch (_) {}
  }
  return ours.length;
}

/** Gracefully stop a child process: SIGTERM then SIGKILL after timeout. */
function stopProcess(child, name = 'process', timeoutMs = 5000, logger = null) {
  const log = logger || console.log;
  if (!child || child.killed) return Promise.resolve();

  return new Promise((resolve) => {
    const pid = child.pid;
    log(`[STOP] Stopping ${name} (pid ${pid})...`);

    // Try killing the process group first (bash + children)
    try { process.kill(-pid, 'SIGTERM'); } catch (_) {
      try { child.kill('SIGTERM'); } catch (_2) {}
    }

    const timer = setTimeout(() => {
      try { process.kill(-pid, 'SIGKILL'); } catch (_) {}
      try { if (!child.killed) child.kill('SIGKILL'); } catch (_) {}
      log(`[STOP] Force-killed ${name}`);
      resolve();
    }, timeoutMs);

    child.once('exit', () => {
      clearTimeout(timer);
      log(`[STOP] ${name} stopped`);
      resolve();
    });
  });
}

/** Find a command on PATH, returning the full path or null. */
function findCommand(name) {
  try {
    const result = execSync(`which ${name} 2>/dev/null`, { encoding: 'utf-8' }).trim();
    return result || null;
  } catch (_) {
    return null;
  }
}

/** Find a Python 3.10+ interpreter. Returns { command, version } or null. */
function findPython() {
  // Prefer 3.12 (most tested), then 3.13, then down to 3.10; also check bare python3.
  const candidates = ['python3.12', 'python3.13', 'python3.11', 'python3.10', 'python3'];
  for (const cmd of candidates) {
    try {
      const { stdout } = require('child_process').spawnSync(cmd, ['--version'], {
        encoding: 'utf-8',
        env: withPathedEnv(process.env),
      });
      const match = (stdout || '').trim().match(/Python (\d+)\.(\d+)/);
      if (match) {
        const major = parseInt(match[1]);
        const minor = parseInt(match[2]);
        if (major === 3 && minor >= 10 && minor <= 13) {
          return { command: cmd, version: `${major}.${minor}` };
        }
      }
    } catch (_) {}
  }
  return null;
}

module.exports = {
  withPathedEnv,
  runCapture,
  runWithTimeout,
  spawnService,
  checkPortAvailable,
  waitForHttp,
  waitForPort,
  waitForProcessOutput,
  isPortListening,
  killProcessesOnPort,
  selectOwnedListeners,
  stopProcess,
  findCommand,
  findPython,
  getAncestorPids,
  listAllProcessesWithEnv,
};
