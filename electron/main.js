const { app, BrowserWindow, dialog, shell } = require('electron');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const http = require('node:http');
const net = require('node:net');
const path = require('node:path');

const HOST = '127.0.0.1';
const DEFAULT_PORT = 8000;
const HEALTH_TIMEOUT_MS = 20000;

app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');
if (process.platform === 'linux') {
  app.commandLine.appendSwitch(
    'disable-features',
    'AudioServiceOutOfProcess,AudioServiceSandbox'
  );
}

let mainWindow = null;
let backendProc = null;
let backendPort = DEFAULT_PORT;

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
  const env = {
    ...process.env,
    DOWN4MORE_STATIC_DIR: paths.staticDir,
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

  backendProc.stderr?.on('data', (chunk) => {
    if (!app.isPackaged) {
      process.stderr.write(`[backend] ${chunk}`);
    }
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

function createWindow(port) {
  mainWindow = new BrowserWindow({
    width: 1200,
    height: 820,
    minWidth: 880,
    minHeight: 620,
    autoHideMenuBar: true,
    title: 'Down4More',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith(`http://${HOST}:${port}`)) {
      return { action: 'allow' };
    }
    shell.openExternal(url);
    return { action: 'deny' };
  });

  mainWindow.webContents.setAudioMuted(false);
  mainWindow.loadURL(`http://${HOST}:${port}`);
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  if (process.defaultApp && process.argv.length >= 2) {
    app.setAsDefaultProtocolClient('down4more', process.execPath, [path.resolve(process.argv[1])]);
  } else {
    app.setAsDefaultProtocolClient('down4more');
  }

  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    try {
      backendPort = await findAvailablePort(DEFAULT_PORT);
      startBackend(backendPort);
      await waitForHealth(backendPort);
      createWindow(backendPort);
    } catch (err) {
      dialog.showErrorBox('Down4More Startup Error', err.message || String(err));
      stopBackend();
      app.quit();
    }
  });

  app.on('before-quit', () => {
    app.isQuitting = true;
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
