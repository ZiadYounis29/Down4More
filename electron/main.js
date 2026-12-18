const { app, BrowserWindow, dialog, shell } = require('electron');
const { execFile, spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');

const LOG_FILE = path.join(os.tmpdir(), 'down4more-electron.log');
function logLine(line) {
  try {
    fs.appendFileSync(LOG_FILE, `[${new Date().toISOString()}] ${line}\n`);
  } catch {
    // Ignore log write errors
  }
}

const HOST = '127.0.0.1';
const DEFAULT_PORT = 8000;
const HEALTH_TIMEOUT_MS = 20000;

// Allow the trim preview to start without a fresh user gesture.
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');
// Disable the Chromium/AudioService sandbox so audio output works reliably
// in packaged Linux AppImages and Windows builds without needing --no-sandbox.
// Keep AudioServiceOutOfProcess enabled (disabling it breaks Linux audio).
app.commandLine.appendSwitch('no-sandbox');
app.commandLine.appendSwitch('disable-features', 'AudioServiceSandbox');
if (process.platform === 'linux') {
  // Prevent oversaturated colors on Linux desktops (e.g. Cinnamon/X11) with wide-gamut/ICC profiles.
  app.commandLine.appendSwitch('force-color-profile', 'srgb');
}

let mainWindow = null;
let backendProc = null;
let backendPort = DEFAULT_PORT;
let desktopEventReq = null;
let pendingDeepLinkUrls = null;

function extractDeepLinkUrls(rawUrl) {
  if (!rawUrl || (!rawUrl.startsWith('downformore://') && !rawUrl.startsWith('down4more://'))) return null;
  try {
    const parsed = new URL(rawUrl);
    const urlsParam = parsed.searchParams.get('urls');
    const urlParam = parsed.searchParams.get('url');
    if (urlsParam) {
      return urlsParam.split(',').map((u) => u.trim()).filter(Boolean);
    }
    if (urlParam && urlParam.trim()) {
      return [urlParam.trim()];
    }
    return [];
  } catch {
    return null;
  }
}

function focusAndOpenUrls(urls) {
  if (!mainWindow) {
    if (backendProc !== null) {
      createWindow(backendPort, urls);
    } else {
      pendingDeepLinkUrls = urls;
    }
    return;
  }
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
  app.focus({ steal: true });
  if (process.platform === 'linux') {
    const focusLinuxWindow = () => {
      execFile('i3-msg', ['[title="Down4More"] focus'], (err, stdout, stderr) => {
        if (!err) {
          logLine(`[i3-msg] ${stdout.trim()}`);
          return;
        }
        logLine(`[i3-msg] err=${err.message} stderr=${(stderr || '').trim()}`);
        execFile('wmctrl', ['-a', 'Down4More'], (wmErr) => {
          if (wmErr) {
            logLine(`[wmctrl] err=${wmErr.message}`);
          }
        });
      });
    };
    focusLinuxWindow();
    setTimeout(focusLinuxWindow, 200);
  }
  if (Array.isArray(urls) && urls.length > 0) {
    const query =
      urls.length === 1
        ? `?url=${encodeURIComponent(urls[0])}`
        : `?urls=${urls.map((u) => encodeURIComponent(u)).join(',')}`;
    mainWindow.loadURL(`http://${HOST}:${backendPort}/${query}`);
  }
}

function registerLinuxAppImageProtocol() {
  if (process.platform !== 'linux' || !process.env.APPIMAGE) return;
  try {
    const appImagePath = process.env.APPIMAGE;
    const appsDir = path.join(os.homedir(), '.local', 'share', 'applications');
    fs.mkdirSync(appsDir, { recursive: true });
    const desktopPath = path.join(appsDir, 'down4more.desktop');
    const desktopContent = [
      '[Desktop Entry]',
      'Name=Down4More',
      `Exec="${appImagePath}" %u`,
      'Type=Application',
      'Terminal=false',
      'MimeType=x-scheme-handler/downformore;',
      'Categories=AudioVideo;',
      'StartupWMClass=Down4More',
      '',
    ].join('\n');
    fs.writeFileSync(desktopPath, desktopContent, 'utf8');
    execFile('xdg-mime', ['default', 'down4more.desktop', 'x-scheme-handler/downformore'], () => {
      execFile('update-desktop-database', [appsDir], () => {});
    });
  } catch (err) {
    logLine(`[protocol-reg] failed: ${err?.message || err}`);
  }
}

function startDesktopEventStream(port) {
  if (app.isQuitting) return;
  if (desktopEventReq) {
    try {
      desktopEventReq.destroy();
    } catch {
      // Ignore
    }
    desktopEventReq = null;
  }

  let buffer = '';
  const req = http.get(`http://${HOST}:${port}/api/desktop/events`, (res) => {
    res.setEncoding('utf8');
    res.on('data', (chunk) => {
      buffer += chunk;
      const frames = buffer.split('\n\n');
      buffer = frames.pop() || '';
      for (const frame of frames) {
        const dataLine = frame
          .split('\n')
          .find((l) => l.startsWith('data:'));
        if (!dataLine) continue;
        try {
          const payload = JSON.parse(dataLine.slice(5).trim());
          if (Array.isArray(payload.urls)) {
            focusAndOpenUrls(payload.urls);
          }
        } catch {
          // Ignore malformed SSE payload
        }
      }
    });
    res.on('end', () => {
      if (!app.isQuitting) {
        setTimeout(() => startDesktopEventStream(port), 1000).unref();
      }
    });
  });

  req.on('error', () => {
    if (!app.isQuitting) {
      setTimeout(() => startDesktopEventStream(port), 1000).unref();
    }
  });
  desktopEventReq = req;
}

function resolvePaths() {
  const repoRoot = path.resolve(__dirname, '..');
  if (app.isPackaged) {
    const res = process.resourcesPath;
    return {
      isPackaged: true,
      cwd: res,
      staticDir: path.join(res, 'web'),
      backendRoot: path.join(res, 'backend'),
      bundledBin: path.join(
        res,
        'backend-bin',
        process.platform === 'win32' ? 'down4more-backend.exe' : 'down4more-backend'
      ),
    };
  }
  return {
    isPackaged: false,
    cwd: repoRoot,
    staticDir: path.join(repoRoot, 'dist', 'Down4More', 'browser'),
    backendRoot: path.join(repoRoot, 'backend'),
    bundledBin: null,
  };
}

function findAvailablePort(preferred = DEFAULT_PORT) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.unref();
    server.on('error', () => {
      const fallback = net.createServer();
      fallback.unref();
      fallback.listen(0, HOST, () => {
        const { port } = fallback.address();
        fallback.close(() => resolve(port));
      });
    });
    server.listen(preferred, HOST, () => {
      server.close(() => resolve(preferred));
    });
  });
}

function resolvePythonCommand(backendRoot) {
  const venvUnix = path.join(backendRoot, '.venv', 'bin', 'python');
  const venvWin = path.join(backendRoot, '.venv', 'Scripts', 'python.exe');
  if (fs.existsSync(venvUnix)) return venvUnix;
  if (fs.existsSync(venvWin)) return venvWin;
  return process.platform === 'win32' ? 'python' : 'python3';
}

function startBackend(port) {
  const paths = resolvePaths();
  if (paths.isPackaged && !fs.existsSync(paths.bundledBin)) {
    throw new Error(
      `Bundled backend not found at:\n${paths.bundledBin}\n\n` +
        'This build was packaged without a backend binary for this platform.'
    );
  }
  const env = {
    ...process.env,
    DOWN4MORE_STATIC_DIR: paths.staticDir,
    DOWN4MORE_SHELL: 'electron',
  };

  if (paths.bundledBin && fs.existsSync(paths.bundledBin)) {
    backendProc = spawn(paths.bundledBin, ['--host', HOST, '--port', String(port)], {
      cwd: paths.cwd,
      env,
      stdio: 'pipe',
    });
  } else {
    const py = resolvePythonCommand(paths.backendRoot);
    const args = ['-m', 'uvicorn', 'backend.main:app', '--host', HOST, '--port', String(port)];
    backendProc = spawn(py, args, {
      cwd: paths.cwd,
      env,
      stdio: 'pipe',
    });
  }

  backendProc.stdout?.on('data', (chunk) => {
    logLine(`[backend:out] ${String(chunk).trimEnd()}`);
  });
  backendProc.stderr?.on('data', (chunk) => {
    logLine(`[backend] ${String(chunk).trimEnd()}`);
    if (!app.isPackaged) {
      process.stderr.write(`[backend] ${chunk}`);
    }
  });

  backendProc.on('error', (err) => {
    backendProc = null;
    if (app.isQuitting) return;
    dialog.showErrorBox(
      'Down4More Backend Failed',
      `Could not start the local backend:\n\n${err.message}\n\n` +
        `Expected binary: ${paths.bundledBin || resolvePythonCommand(paths.backendRoot)}`
    );
    app.quit();
  });

  backendProc.on('exit', (code) => {
    backendProc = null;
    if (!app.isQuitting && code !== 0 && code !== null) {
      dialog.showErrorBox(
        'Down4More Backend Stopped',
        `The local backend exited unexpectedly (code ${code}).`
      );
      app.quit();
    }
  });
}

function stopBackend() {
  if (!backendProc) return;
  const proc = backendProc;
  backendProc = null;
  try {
    proc.kill('SIGTERM');
    setTimeout(() => {
      try {
        if (!proc.killed) proc.kill('SIGKILL');
      } catch {
        // Already exited
      }
    }, 2000).unref();
  } catch {
    // Already exited
  }
}

function waitForHealth(port, timeoutMs = HEALTH_TIMEOUT_MS) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const probe = () => {
      const req = http.get(`http://${HOST}:${port}/api/health`, (res) => {
        res.resume();
        if (res.statusCode === 200) {
          resolve();
          return;
        }
        retry();
      });
      req.on('error', retry);
      req.setTimeout(1000, () => {
        req.destroy();
      });
    };

    const retry = () => {
      if (Date.now() >= deadline) {
        reject(new Error('Timed out waiting for Down4More backend to start.'));
        return;
      }
      setTimeout(probe, 200);
    };

    probe();
  });
}

function createWindow(port, initialUrls = null) {
  mainWindow = new BrowserWindow({
    width: 1200,
    height: 820,
    minWidth: 880,
    minHeight: 620,
    autoHideMenuBar: true,
    icon: path.join(__dirname, 'build', 'icon.png'),
    title: 'Down4More',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(`http://${HOST}:${port}`)) {
      return { action: 'allow' };
    }
    shell.openExternal(url);
    return { action: 'deny' };
  });

  mainWindow.webContents.on('console-message', (_event, level, message, line, sourceId) => {
    if (level >= 2) {
      logLine(`[renderer:${level}] ${message} (${sourceId}:${line})`);
    }
  });
  mainWindow.webContents.on('did-fail-load', (_event, errorCode, errorDescription, validatedURL) => {
    logLine(`[did-fail-load] ${errorCode} ${errorDescription} ${validatedURL}`);
  });
  mainWindow.webContents.on('render-process-gone', (_event, details) => {
    logLine(`[render-process-gone] ${JSON.stringify(details)}`);
  });

  mainWindow.webContents.setAudioMuted(false);
  const startQuery =
    Array.isArray(initialUrls) && initialUrls.length > 0
      ? initialUrls.length === 1
        ? `/?url=${encodeURIComponent(initialUrls[0])}`
        : `/?urls=${initialUrls.map((u) => encodeURIComponent(u)).join(',')}`
      : '';
  logLine(`[startup] loading http://${HOST}:${port}${startQuery} (packaged=${app.isPackaged})`);
  mainWindow.loadURL(`http://${HOST}:${port}${startQuery}`);
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  if (process.defaultApp && process.argv.length >= 2) {
    app.setAsDefaultProtocolClient('downformore', process.execPath, [path.resolve(process.argv[1])]);
  } else {
    app.setAsDefaultProtocolClient('downformore');
  }

  const initialDeepLink = process.argv.find(
    (arg) => arg.startsWith('downformore://') || arg.startsWith('down4more://')
  );
  if (initialDeepLink) {
    pendingDeepLinkUrls = extractDeepLinkUrls(initialDeepLink);
  }

  app.on('open-url', (event, url) => {
    event.preventDefault();
    const urls = extractDeepLinkUrls(url);
    if (urls !== null) {
      focusAndOpenUrls(urls);
    }
  });

  app.on('second-instance', (_event, argv) => {
    const deepLink = Array.isArray(argv)
      ? argv.find((arg) => arg.startsWith('downformore://') || arg.startsWith('down4more://'))
      : null;
    const urls = deepLink ? extractDeepLinkUrls(deepLink) : [];
    focusAndOpenUrls(urls || []);
  });

  app.whenReady().then(async () => {
    try {
      registerLinuxAppImageProtocol();
      backendPort = await findAvailablePort(DEFAULT_PORT);
      startBackend(backendPort);
      await waitForHealth(backendPort);
      startDesktopEventStream(backendPort);
      createWindow(backendPort, pendingDeepLinkUrls);
      pendingDeepLinkUrls = null;
    } catch (err) {
      dialog.showErrorBox('Down4More Startup Error', err.message || String(err));
      stopBackend();
      app.quit();
    }
  });

  app.on('before-quit', () => {
    app.isQuitting = true;
    if (desktopEventReq) {
      try {
        desktopEventReq.destroy();
      } catch {
        // Ignore
      }
      desktopEventReq = null;
    }
    stopBackend();
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') {
      app.quit();
    }
  });

  app.on('activate', () => {
    if (mainWindow === null && backendProc !== null) {
      createWindow(backendPort);
    }
  });
}
