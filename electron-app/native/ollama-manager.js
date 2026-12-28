/**
 * Ollama lifecycle manager for native Electron deployment.
 *
 * Detects a user-installed or bundled Ollama binary, starts the server as a
 * managed child process, waits for readiness, and auto-pulls the models
 * configured in .env — mirroring Docker's ollama/startup.sh behaviour.
 */

const path = require('path');
const fs = require('fs');
const http = require('http');
const paths = require('./paths');
const { spawnService, stopProcess, findCommand, withPathedEnv, runWithTimeout } = require('./process-utils');

const portRegistry = require('./port-registry');

const DEFAULT_OLLAMA_PORT = 11434;
const DEFAULT_CHAT_MODEL = 'llama3';
const DEFAULT_EMBEDDING_MODEL = 'nomic-embed-text';

/** Return the active port (resolved dynamically, or the default). */
function getPort() {
  try { return portRegistry.get('ollama'); } catch (_) { return DEFAULT_OLLAMA_PORT; }
}

/**
 * The browser origins Ollama answers (OLLAMA_ORIGINS): the local client
 * only. The Python services call Ollama without an Origin header, which
 * Ollama always allows; the wildcard this used to set let any web page
 * open in any browser on the Mac drive the local model server. Pure.
 */
function ollamaOrigins(clientPort) {
  const port = Number(clientPort);
  const p = Number.isInteger(port) && port > 0 && port < 65536 ? port : 3000;
  return `http://localhost:${p},http://127.0.0.1:${p}`;
}

let _process = null;
let _log = console.log;
let _externalInstance = false; // true if we detected an already-running server we didn't start

function setLogger(logger) {
  _log = logger;
}

// ============================================
// Binary resolution
// ============================================

/** Resolve path to the Ollama binary. */
function findOllamaBinary() {
  // 1. Bundled inside the .app (ollama-dist/ contains binary + shared libs)
  const bundledDist = path.join(paths.binDir(), 'ollama-dist', 'ollama');
  if (fs.existsSync(bundledDist)) {
    try { fs.chmodSync(bundledDist, '755'); } catch (_) {}
    return bundledDist;
  }

  // 1b. Legacy: single binary at bin/ollama
  const bundled = path.join(paths.binDir(), 'ollama');
  if (fs.existsSync(bundled)) {
    try { fs.chmodSync(bundled, '755'); } catch (_) {}
    return bundled;
  }

  // 2. Ollama.app CLI shim (standard macOS install)
  const ollamaApp = '/usr/local/bin/ollama';
  if (fs.existsSync(ollamaApp)) return ollamaApp;

  // 3. Homebrew
  const candidates = [
    '/opt/homebrew/bin/ollama',
    '/usr/local/bin/ollama',
  ];
  for (const p of candidates) {
    if (fs.existsSync(p)) return p;
  }

  // 4. Anywhere on PATH
  return findCommand('ollama');
}

/** Check if Ollama binary is available. */
function isAvailable() {
  return findOllamaBinary() !== null;
}

// ============================================
// Health / readiness
// ============================================

/** Check if Ollama is already running (regardless of who started it). */
function isRunning() {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${getPort()}/api/tags`, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.setTimeout(2000, () => { req.destroy(); resolve(false); });
  });
}

/** Wait for Ollama to respond on its HTTP port. */
function waitForReady(timeoutMs = 60000, intervalMs = 1500) {
  return new Promise((resolve, reject) => {
    const start = Date.now();
    const tryOnce = () => {
      const req = http.get(`http://127.0.0.1:${getPort()}/api/tags`, (res) => {
        res.resume();
        if (res.statusCode === 200) resolve();
        else if (Date.now() - start > timeoutMs) reject(new Error('Ollama readiness timeout'));
        else setTimeout(tryOnce, intervalMs);
      });
      req.on('error', () => {
        if (Date.now() - start > timeoutMs) reject(new Error('Ollama readiness timeout'));
        else setTimeout(tryOnce, intervalMs);
      });
      req.setTimeout(2000, () => { req.destroy(); });
    };
    tryOnce();
  });
}

// ============================================
// Start / stop
// ============================================

/** Start the Ollama server (or adopt an already-running instance). */
async function start() {
  // If already running (e.g. Ollama.app is open), just adopt it
  if (await isRunning()) {
    _log('[OLLAMA] Server already running (external instance)');
    _externalInstance = true;
    return;
  }

  const bin = findOllamaBinary();
  if (!bin) {
    throw new Error(
      'Ollama not found. Install Ollama.app from https://ollama.com or via Homebrew: brew install ollama'
    );
  }

  // Run from the binary's directory so shared libs (dylibs) are found via @executable_path
  const binDir = path.dirname(bin);
  _log(`[OLLAMA] Starting server (binary: ${bin}, cwd: ${binDir})...`);

  const env = {
    ...withPathedEnv(process.env),
    OLLAMA_HOST: `127.0.0.1:${getPort()}`,
    OLLAMA_ORIGINS: ollamaOrigins(require('./client-manager').getPort()),
    OLLAMA_NUM_PARALLEL: process.env.OLLAMA_NUM_PARALLEL || '1',
    OLLAMA_MAX_LOADED_MODELS: '1',
  };

  _process = spawnService(bin, ['serve'], { env, cwd: binDir }, _log);

  _process.on('exit', (code) => {
    _log(`[OLLAMA] Process exited with code ${code}`);
    _process = null;
  });

  await waitForReady(60000);
  _log(`[OLLAMA] Server running on port ${getPort()}`);
}

/** Stop the Ollama server (only if we started it). */
async function stop() {
  if (_externalInstance) {
    _log('[OLLAMA] External instance — not stopping');
    _externalInstance = false;
    return;
  }
  if (!_process) {
    _log('[OLLAMA] Not running');
    return;
  }
  await stopProcess(_process, 'Ollama', 5000, _log);
  _process = null;
}

// ============================================
// Model management
// ============================================

/** Check if a model is already pulled. */
function hasModel(modelName) {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${getPort()}/api/tags`, (res) => {
      let body = '';
      res.on('data', (d) => (body += d));
      res.on('end', () => {
        try {
          const data = JSON.parse(body);
          const models = (data.models || []).map((m) => m.name);
          // Match both "llama3" and "llama3:latest"
          const found = models.some(
            (m) => m === modelName || m.startsWith(`${modelName}:`)
          );
          resolve(found);
        } catch (_) {
          resolve(false);
        }
      });
    });
    req.on('error', () => resolve(false));
    req.setTimeout(5000, () => { req.destroy(); resolve(false); });
  });
}

/** Pull a model if not already present. */
async function ensureModel(modelName, onProgress = null) {
  if (await hasModel(modelName)) {
    _log(`[OLLAMA] Model '${modelName}' already available`);
    return;
  }

  _log(`[OLLAMA] Pulling model '${modelName}' (this may take a while)...`);
  if (onProgress) onProgress(`Pulling model: ${modelName}...`);

  // Use the Ollama CLI for pull (shows progress in logs)
  const bin = findOllamaBinary();
  if (!bin) throw new Error('Ollama binary not found');

  const binDir = path.dirname(bin);

  await runWithTimeout(
    bin,
    ['pull', modelName],
    { env: withPathedEnv(process.env), cwd: binDir },
    3600000, // 60 minutes — llama3 is ~4.7 GB, slow networks need more time
    _log
  );

  _log(`[OLLAMA] Model '${modelName}' ready`);
}

/**
 * Ensure all configured models are pulled.
 * Reads CHAT_MODEL and EMBEDDING_MODEL from .env (or uses defaults).
 */
async function ensureModels(envVars = {}, onProgress = null) {
  const aiProvider = envVars.AI_PROVIDER || 'ollama';
  if (aiProvider !== 'ollama') {
    _log(`[OLLAMA] AI_PROVIDER=${aiProvider}, skipping model pulls`);
    return;
  }

  const chatModel = envVars.CHAT_MODEL || DEFAULT_CHAT_MODEL;
  const embeddingModel = envVars.EMBEDDING_MODEL || DEFAULT_EMBEDDING_MODEL;
  const visionModel = envVars.VISION_EMBEDDING_MODEL || null;

  await ensureModel(chatModel, onProgress);
  await ensureModel(embeddingModel, onProgress);

  if (visionModel) {
    await ensureModel(visionModel, onProgress);
  }
}

// ============================================
// Exports
// ============================================

module.exports = {
  ollamaOrigins,
  OLLAMA_PORT: DEFAULT_OLLAMA_PORT,  // Preferred default — use getPort() for resolved port
  getPort,
  setLogger,
  isAvailable,
  isRunning,
  start,
  stop,
  ensureModel,
  ensureModels,
};
