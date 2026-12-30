const { app, BrowserWindow, dialog, ipcMain, shell } = require('electron');
const path = require('path');
const fs = require('fs');
const { spawn } = require('child_process');
const net = require('net');

const native = require('./native');
const portRegistry = require('./native/port-registry');
const parserReadiness = require('./native/parser-readiness');
const { checkPortAvailable, killProcessesOnPort, waitForHttp, withPathedEnv } = require('./native/process-utils');
const windowPolicy = require('./native/window-policy');

let mainWindow;
let splashWindow;
// The packaged brand (ADR-074): null on a plain `electron .` dev run.
const packagedBrand = native.packageBrand();
const brandName = native.presentationFor(packagedBrand).name;
// A packaged brand keeps its data in its own directory (native/data-root.js).
// This must stay ahead of every `userData` read — the log directory below,
// `paths.init` — and of the `ready` event; an unbranded build is unchanged.
const dataRoots = native.applyDataRoot(app, packagedBrand);
// One running copy per data root. A second launch (a double-click while the
// first is still starting, or anything that executes the app binary again)
// would start a second set of services on the same Postgres data directory.
// The lock is keyed on userData, so it must follow applyDataRoot: filescape
// and Latent Lab each hold their own and still run side by side.
const hasInstanceLock = app.requestSingleInstanceLock();
if (!hasInstanceLock) {
  // exit, not quit: quit runs the shutdown handlers below, whose service
  // sweep is keyed on the data root and would stop the FIRST copy's services.
  app.exit(0);
} else {
  app.on('second-instance', () => {
    const win = mainWindow || setupWindow || splashWindow;
    if (win && !win.isDestroyed()) {
      if (win.isMinimized()) win.restore();
      win.show();
      win.focus();
    }
  });
}
let setupWindow;
let lastRuntimeDir = null;
let logStream = null;
let parserProcess = null;

// ============================================
// Logging
// ============================================

function initLogging() {
  const logDir = path.join(app.getPath('userData'), 'logs');
  try { fs.mkdirSync(logDir, { recursive: true }); } catch (_) {}
  const logFile = path.join(logDir, `latentlab-${Date.now()}.log`);
  logStream = fs.createWriteStream(logFile, { flags: 'a' });
  console.log(`Logging to: ${logFile}`);
  logStream.write(`\n${'='.repeat(80)}\n${brandName} Started: ${new Date().toISOString()}\n${'='.repeat(80)}\n`);
  return logFile;
}

function log(...args) {
  const msg = args.join(' ');
  console.log(msg);
  if (logStream) {
    logStream.write(`[${new Date().toISOString()}] ${msg}\n`);
  }
}

function logError(...args) {
  const msg = args.join(' ');
  console.error(msg);
  if (logStream) {
    logStream.write(`[${new Date().toISOString()}] ERROR: ${msg}\n`);
  }
}

// ============================================
// Window Management
// ============================================

// The roots a path from the renderer must lie under before the OS opens or
// reveals it: the folders the servers may map (LATENTLAB_LOCAL_FOLDER_ROOTS
// — filescape defaults it to the home folder, python-manager.applyAppIdentity
// — and DATASETS_PATH, both from .env), the app's own data root and the
// Mail store. Read per call: the user may edit .env while the app runs.
function allowedLocalRoots() {
  let env = {};
  try { env = require('./native/setup').readEnvFile(); } catch (_) {}
  try { require('./native/python-manager').applyAppIdentity(env, packagedBrand); } catch (_) {}
  let dataRoot = null;
  try { dataRoot = native.paths.dataRoot(); } catch (_) {}
  return windowPolicy.allowedRootsFromEnv(env, { dataRoot, home: require('os').homedir() });
}

/**
 * Resolve a renderer-supplied path (or file: URL) to a file under one of the
 * allowed roots, then open it or reveal it in Finder. The path comes from a
 * dataset — the user's own files, but also whatever a CSV column or a live
 * source said — so nothing reaches shell.openPath / showItemInFolder
 * unchecked.
 */
async function openLocalPath(input, action) {
  const tag = action === 'reveal' ? 'REVEAL' : 'OPEN-FILE';
  const resolved = windowPolicy.resolveAllowedLocalPath(input, allowedLocalRoots());
  if (resolved.error) {
    logError(`[${tag}] Refused ${JSON.stringify(String(input)).slice(0, 300)}: ${resolved.error}`);
    return { success: false, error: resolved.error };
  }
  if (action === 'reveal') {
    shell.showItemInFolder(resolved.path);
    log(`[${tag}] Revealed in Finder: ${resolved.path}`);
    return { success: true };
  }
  const failure = await shell.openPath(resolved.path);
  if (failure) {
    logError(`[${tag}] Failed to open ${resolved.path}: ${failure}`);
    return { success: false, error: failure };
  }
  log(`[${tag}] Opened: ${resolved.path}`);
  return { success: true };
}

/**
 * A URL the page tried to leave the window for (a target=_blank link, a
 * window.open, a navigation away from the client): http(s) goes to the
 * system browser, a file: URL through the same allowlist as the open-file
 * IPC, everything else is dropped. Never opens a second window.
 */
function openUrlOutsideWindow(url, origins) {
  const verdict = windowPolicy.classifyNavigation(url, origins);
  if (verdict === 'external') {
    shell.openExternal(url).catch((e) => logError(`[WINDOW] Could not open ${url} externally: ${e.message}`));
  } else if (verdict === 'local-file') {
    openLocalPath(url, 'open').catch((e) => logError(`[WINDOW] Could not open ${url}: ${e.message}`));
  } else {
    logError(`[WINDOW] Blocked navigation to ${JSON.stringify(String(url)).slice(0, 300)}`);
  }
}

function createMainWindow(clientPort) {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true,
      // The window shows the local client, which talks to the app server
      // and the object store cross-origin exactly as a browser does (the
      // app server's CORS allowlist names the client origin; runtime-urls.js
      // adds a shifted port). Nothing needs the same-origin policy off.
      webSecurity: true,
      // preload.js uses contextBridge/ipcRenderer/webUtils only, all of
      // which the sandboxed preload offers.
      sandbox: true,
    },
  });

  const origins = windowPolicy.clientOrigins(clientPort);
  // target=_blank links and window.open: never a second BrowserWindow.
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    openUrlOutsideWindow(url, origins);
    return { action: 'deny' };
  });
  // Navigation stays on the local client; anything else leaves the window.
  // The URL is read off the event: Electron 45 deprecates the listener's
  // separate `url` argument (`Event<WebContentsWillNavigateEventParams>`).
  mainWindow.webContents.on('will-navigate', (event) => {
    const url = event.url;
    if (windowPolicy.classifyNavigation(url, origins) === 'allow') return;
    event.preventDefault();
    openUrlOutsideWindow(url, origins);
  });
}

function createSplashWindow() {
  splashWindow = new BrowserWindow({
    width: 560,
    height: 220,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    frame: false,
    transparent: true,
    hasShadow: false,
    alwaysOnTop: true,
    show: false,
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
    },
    acceptFirstMouse: true,
  });

  const splashPath = path.join(__dirname, 'static', 'splash.html');
  splashWindow
    .loadFile(splashPath, { query: native.brandPageQuery(packagedBrand, 'splash') })
    .catch(() => {});

  splashWindow.once('ready-to-show', () => {
    splashWindow.show();
    splashWindow.focus();
  });
}

function createSetupWindow() {
  setupWindow = new BrowserWindow({
    width: 560,
    height: 470,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    frame: false,
    transparent: true,
    hasShadow: false,
    alwaysOnTop: true,
    show: false,
    webPreferences: {
      contextIsolation: true,
      sandbox: true,
    },
    acceptFirstMouse: true,
  });

  const setupPath = path.join(__dirname, 'static', 'setup.html');
  setupWindow
    .loadFile(setupPath, { query: native.brandPageQuery(packagedBrand, 'setup') })
    .catch(() => {});

  setupWindow.once('ready-to-show', () => {
    setupWindow.show();
    setupWindow.focus();
  });
}

// These push cosmetic status/progress text into the splash & setup windows.
// They are deliberately FIRE-AND-FORGET: a wedged renderer's
// executeJavaScript promise can hang indefinitely, and if startApp ever
// `await`s that, the whole startup stalls after "All services running" and
// the main window never opens. Never let the renderer block the main flow.
function setSplashStatus(text) {
  if (!splashWindow || splashWindow.isDestroyed()) return;
  splashWindow.webContents
    .executeJavaScript(`window.updateStatus(${JSON.stringify(text)})`)
    .catch(() => {});
}

function setSplashProgress(percent, text) {
  if (!splashWindow || splashWindow.isDestroyed()) return;
  splashWindow.webContents
    .executeJavaScript(`window.updateProgress(${percent}, ${JSON.stringify(text)})`)
    .catch(() => {});
}

function setSetupProgress(percent, text) {
  if (!setupWindow || setupWindow.isDestroyed()) return;
  setupWindow.webContents
    .executeJavaScript(`window.updateProgress(${percent}, ${JSON.stringify(text)})`)
    .catch(() => {});
}

function setSetupError(message) {
  if (!setupWindow || setupWindow.isDestroyed()) return;
  setupWindow.webContents
    .executeJavaScript(`window.showError(${JSON.stringify(message)})`)
    .catch(() => {});
}

// ============================================
// OCR Parser Service Management
// (Preserved from original — runs natively via run_native.sh)
// ============================================

function parserStatusFile() {
  return parserReadiness.statusFilePath(native.paths.dataRoot());
}

/** Record that no parser will run this session, so the servers stop expecting one. */
function markParserUnavailable(detail) {
  parserReadiness.writeStatus(parserStatusFile(), { state: 'unavailable', detail });
}

/**
 * Start the parser and resolve true only once its /health endpoint answers.
 * A first run builds a multi-GB venv, so this can take many minutes; it is
 * never awaited on the path to opening the window. The outcome is written
 * to parser-status.json for the Python servers (native/parser-readiness.js).
 */
async function startParser(runtimeDir) {
  if (parserProcess) {
    log('[PARSER] Parser already running');
    return true;
  }

  // Prefer the uv-managed backend venv's Python (installed during setup,
  // works on Macs with no system Python); fall back to system Python.
  const parserPython = require('./native/python-manager').parserPython();
  if (!parserPython) {
    log('[PARSER] No managed or system Python available, skipping OCR parser startup');
    markParserUnavailable('No Python interpreter is available to run the OCR parser.');
    return false;
  }

  log(`[PARSER] Starting OCR parser service with Python at ${parserPython}...`);

  const parserDir = path.join(runtimeDir, 'ocr_parser_service');
  const runScript = path.join(parserDir, 'run_native.sh');

  if (!fs.existsSync(parserDir)) {
    log(`[PARSER] Parser directory not found at ${parserDir}, skipping`);
    markParserUnavailable('The OCR parser is not part of this build.');
    return false;
  }

  if (!fs.existsSync(runScript)) {
    log(`[PARSER] run_native.sh not found at ${runScript}, skipping`);
    markParserUnavailable('The OCR parser is not part of this build.');
    return false;
  }

  try {
    try { fs.chmodSync(runScript, '755'); } catch (_) {}

    const parserPort = portRegistry.get('parser');
    const ollamaPort = portRegistry.get('ollama');
    killProcessesOnPort(parserPort);

    const env = withPathedEnv(process.env);
    env.PARSER_PYTHON = parserPython;
    // Keep the parser's venv outside the app bundle: Resources is read-only
    // when running from a mounted DMG, and writing into the .app would
    // invalidate its signature. Also survives app updates.
    env.PARSER_VENV_DIR = path.join(native.paths.dataRoot(), 'parser-venv');
    env.PARSER_EMBEDS = env.PARSER_EMBEDS || 'false';
    env.PDF_BATCH_WORKERS = env.PDF_BATCH_WORKERS || '4';
    env.PORT = String(parserPort);
    env.OLLAMA_BASE_URL = `http://localhost:${ollamaPort}`;
    env.OLLAMA_EMBEDDING_MODEL = env.OLLAMA_EMBEDDING_MODEL || 'nomic-embed-text';
    env.OLLAMA_TIMEOUT = env.OLLAMA_TIMEOUT || '120';
    env.IMAGE_CAPTIONING = env.IMAGE_CAPTIONING || 'true';
    env.IMAGE_VLM_REPO = env.IMAGE_VLM_REPO || 'mlx-community/SmolVLM-256M-Instruct-8bit';

    parserProcess = spawn('/bin/bash', [runScript], {
      cwd: parserDir,
      env,
      detached: true,
      stdio: ['ignore', 'pipe', 'pipe']
    });
    parserProcess.unref();
    const child = parserProcess;

    child.stdout.on('data', (data) => log('[PARSER OUT]', data.toString().trim()));
    child.stderr.on('data', (data) => logError('[PARSER ERR]', data.toString().trim()));
    child.on('error', (err) => {
      logError('[PARSER] Process error:', err.message);
      if (parserProcess === child) parserProcess = null;
    });
    child.on('exit', (code, signal) => {
      if (code !== null) log(`[PARSER] Process exited with code ${code}`);
      else if (signal !== null) log(`[PARSER] Process killed with signal ${signal}`);
      if (parserProcess === child) parserProcess = null;
    });

    // Spawned is not started: the script may die at once, or spend a long
    // first run installing. Report what actually happens.
    log('[PARSER] OCR parser process spawned; waiting for its health check (a first run installs several GB and can take 10+ minutes)');
    return await parserReadiness.superviseParser({
      child,
      statusFile: parserStatusFile(),
      probe: () => parserReadiness.httpProbe(`http://127.0.0.1:${parserPort}/health`),
      log,
      logError,
      onPhase: (phase) => log(`[PARSER] Set-up: ${phase}`),
    });
  } catch (err) {
    logError('[PARSER] Failed to start parser:', err.message);
    markParserUnavailable(`The OCR parser could not be started (${err.message}).`);
    parserProcess = null;
    return false;
  }
}

function stopParser() {
  let parserPort;
  try { parserPort = portRegistry.get('parser'); } catch (_) { parserPort = 8085; }

  if (!parserProcess) {
    log('[PARSER] No parser process to stop');
    killProcessesOnPort(parserPort);
    return;
  }

  const pid = parserProcess.pid;
  try {
    log(`[PARSER] Stopping OCR parser service (pid ${pid})...`);
    try { process.kill(-pid, 'SIGTERM'); } catch (_) {
      try { parserProcess.kill('SIGTERM'); } catch (_2) {}
    }
    const proc = parserProcess;
    parserProcess = null;
    // A deliberate stop is not a parser failure: drop the exit reporting.
    proc.removeAllListeners('exit');
    setTimeout(() => {
      try { process.kill(-pid, 'SIGKILL'); } catch (_) {}
      try { if (proc && !proc.killed) proc.kill('SIGKILL'); } catch (_) {}
      killProcessesOnPort(parserPort);
    }, 3000);
    log('[PARSER] OCR parser service stopped');
  } catch (err) {
    logError('[PARSER] Error stopping parser:', err.message);
    parserProcess = null;
    killProcessesOnPort(parserPort);
  }
}

// ============================================
// Application Startup
// ============================================

async function startApp() {
  const logFile = initLogging();
  log(`===== Starting ${brandName} (Native Mode) =====`);
  log(`App packaged: ${app.isPackaged}`);
  log(`App path: ${app.getAppPath()}`);
  log(`Resources path: ${process.resourcesPath}`);
  log(`User data: ${app.getPath('userData')}`);

  // Initialize native service management
  native.init(app, log);
  lastRuntimeDir = native.paths.appSourceRoot();

  // Fail fast if a required bundled/system binary is missing — otherwise a
  // missing binary surfaces as a raw spawn error halfway through setup.
  const prereq = native.checkPrerequisites();
  if (!prereq.ok) {
    const details = prereq.issues
      .filter((i) => i.critical)
      .map((i) => `${i.name}:\n${i.message}`)
      .join('\n\n');
    logError('Missing prerequisites:\n' + details);
    dialog.showErrorBox(
      `${brandName} cannot start`,
      `Missing required components:\n\n${details}\n\nLog file: ${logFile}`
    );
    app.quit();
    return;
  }

  // A branded build used to share the unbranded app's data directory. It now
  // starts from its own, so say once where the earlier data is — it is left
  // exactly as it was (the other app may own it).
  if (native.sharedDataNoticeNeeded(dataRoots)) {
    log(`[DATA-ROOT] Earlier builds kept ${brandName} data in ${dataRoots.sharedRoot}; ` +
      `this build uses ${dataRoots.dataRoot} and leaves the old folder untouched`);
    try {
      await dialog.showMessageBox({
        type: 'info',
        buttons: ['Continue'],
        message: `${brandName} now keeps its data in its own folder`,
        detail:
          `Earlier builds shared a data folder with Latent Lab. This build sets itself up ` +
          `from scratch in:\n${dataRoots.dataRoot}\n\n` +
          `Anything you created before is still in:\n${dataRoots.sharedRoot}\n` +
          `That folder has not been changed, and Latent Lab still opens it. ` +
          `You will create a new account here, and set-up takes a few minutes.`,
      });
      native.markSharedDataNoticeShown(dataRoots);
    } catch (e) {
      logError('[DATA-ROOT] Could not show the data folder notice:', e.message);
    }
  }

  // Check if first-time setup is needed
  const setupNeeded = !require('./native/setup').isSetupComplete();

  if (setupNeeded) {
    log('First-time setup required');
    createSetupWindow();

    try {
      await native.ensureSetup((step, message, percent) => {
        setSetupProgress(percent, message);
      });

      if (setupWindow && !setupWindow.isDestroyed()) setupWindow.close();
      setupWindow = null;
    } catch (e) {
      logError('Setup failed:', e.message, e.stack);
      await setSetupError(`${e.message}\n\nLog file: ${logFile}`);
      // Don't close setup window — let user see the error
      return;
    }
  } else {
    // Even when setup is complete, ensure .env exists (may have been deleted)
    require('./native/setup').ensureEnvFile();
  }

  // Show splash for normal startup
  createSplashWindow();
  await setSplashStatus('Starting services...');

  // The servers read the parser's state from this file; clear whatever the
  // previous session left before they start.
  parserReadiness.writeStatus(parserStatusFile(), { state: 'starting', phase: 'starting' });

  try {
    await native.startAll((message, percent) => {
      setSplashProgress(percent, message);
    });
  } catch (e) {
    logError('Failed to start services:', e.message, e.stack);
    if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close();
    dialog.showErrorBox('Failed to start services', `${e.message}\n\nLog file: ${logFile}`);
    return;
  }

  log('All services started — proceeding to open main window');

  // Start OCR Parser Service in the background. It's optional (image OCR /
  // captioning) and its first-run venv build can take minutes, so it must
  // NEVER sit on the critical path to opening the window. Fire-and-forget.
  setSplashStatus('Starting OCR parser service...');
  Promise.resolve()
    .then(() => startParser(native.paths.appSourceRoot()))
    .then((started) => log(started
      ? 'OCR parser service is running'
      : 'OCR parser service is NOT running (see the [PARSER] lines above); the app works without it for text files'))
    .catch((e) => logError('Failed to start parser (non-critical):', e.message));

  // Client readiness was already confirmed inside client.start() (it waits on
  // /app before resolving), so this is a fast re-check, not the gate.
  const clientPort = portRegistry.get('client');
  const clientUrl = `http://localhost:${clientPort}/app`;
  try {
    log(`Waiting for HTTP server at ${clientUrl}...`);
    setSplashStatus('Waiting for the app to become available...');
    await waitForHttp(clientUrl);
    log('HTTP server is ready!');
  } catch (e) {
    // Non-fatal: the client already passed its own health check during
    // startup. Log and open the window anyway rather than dead-ending.
    logError('Client re-check failed (opening window anyway):', e.message);
  }

  log('Opening main window');
  if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close();
  createMainWindow(clientPort);
  try {
    await mainWindow.loadURL(clientUrl);
    log('Main window loaded');
  } catch (e) {
    logError('Main window failed to load:', e.message);
    dialog.showErrorBox('Failed to load app', `${e.message}\n\nLog file: ${logFile}`);
  }
}

// ============================================
// Application Lifecycle
// ============================================

if (hasInstanceLock) app.whenReady().then(startApp);

app.on('window-all-closed', async () => {
  stopParser();
  try { await native.stopAll(); } catch (_) {}
  app.quit();
});

app.on('activate', () => {
  if (BrowserWindow.getAllWindows().length === 0) startApp();
});

app.on('before-quit', () => {
  stopParser();
  native.stopAll().catch(() => {});
});

// ============================================
// IPC Handlers
// ============================================

// Reveal a file in Finder, selected (ADR-074: the inspector's "Reveal in
// Finder"). The path must name an existing file under an allowed root
// (native/window-policy.js). showItemInFolder is fire-and-forget in Electron.
ipcMain.handle('reveal-in-finder', async (event, filePath) => {
  try {
    return await openLocalPath(filePath, 'reveal');
  } catch (error) {
    logError(`[REVEAL] Error revealing: ${filePath}`, error);
    return { success: false, error: String(error && error.message ? error.message : error) };
  }
});

// Native folder picker for "Choose Folder…" (ADR-074). Returns the chosen
// absolute path, or null when cancelled.
ipcMain.handle('choose-folder', async () => {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ['openDirectory', 'createDirectory'],
  });
  if (result.canceled || !result.filePaths || !result.filePaths.length) return null;
  return result.filePaths[0];
});

// Apple Mail door (ADR-082). macOS lets an app list ~/Library/Mail only
// with Full Disk Access; the renderer asks before it offers to map mail,
// and can send the user to the right Settings pane.
ipcMain.handle('mail-access', async () => {
  const { checkMailAccess } = require('./native/mail-access');
  const result = checkMailAccess({ fs: require('fs'), home: require('os').homedir() });
  log(`[MAIL] access check: ${result.status}`);
  return result;
});

ipcMain.handle('open-full-disk-access-settings', async () => {
  const { FULL_DISK_ACCESS_URL } = require('./native/mail-access');
  try {
    await shell.openExternal(FULL_DISK_ACCESS_URL);
    return { success: true };
  } catch (error) {
    logError('[MAIL] could not open Privacy settings', error);
    return { success: false, error: String(error && error.message ? error.message : error) };
  }
});

// "Open in Mail" for the items of an Apple Mail landscape (ADR-082): the
// message opens in Apple Mail (by Message-ID, else the .emlx file) instead
// of being revealed in Finder. Only .emlx files under ~/Library/Mail.
ipcMain.handle('open-mail-message', async (event, filePath) => {
  const { openMailMessage } = require('./native/mail-open');
  try {
    const result = await openMailMessage({
      fs: require('fs'),
      shell,
      home: require('os').homedir(),
      filePath,
    });
    log(`[MAIL] open message: ${result.success ? `opened (${result.via})` : `failed: ${result.error}`}`);
    return result;
  } catch (error) {
    logError('[MAIL] could not open the message', error);
    return { success: false, error: String(error && error.message ? error.message : error) };
  }
});

// Open a dataset item's file with its default application. The path must
// name an existing file under an allowed root (native/window-policy.js):
// a dataset link is data, and shell.openPath launches whatever it names.
ipcMain.handle('open-file', async (event, filePath) => {
  try {
    return await openLocalPath(filePath, 'open');
  } catch (error) {
    logError(`[OPEN-FILE] Error opening file: ${filePath}`, error);
    return { success: false, error: error.message };
  }
});
