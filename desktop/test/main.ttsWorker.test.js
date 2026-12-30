"use strict";

/**
 * 主进程编排契约（P-240 A1）：本地 TTS worker 的**启动 / 降级 / 退出顺序**。
 *
 * 钉住的行为：
 *   - worker 在 backend spawn **之前**拉起（它不依赖后端），失败只日志、不弹失败页；
 *   - 固定 7862；env：PYTHONPATH=<site-packages>、LOCAL_WORKER_ALLOWED_ROOT=%TEMP%；
 *   - 7862 已有自家 worker（/health 健康）→ 复用、不再 spawn；
 *   - 7862 被外来服务占 → 不 spawn、不阻断界面；
 *   - 未就绪 → 收进程树（不留下孤儿），界面照常加载后端地址；
 *   - before-quit 顺序：opencode → tts worker → backend。
 *
 * 全部假件注入：不 spawn 真进程、不占真端口、不联网。
 */

const { test, after } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { startApplication } = require("../main.js");

const DESKTOP_DIR = path.resolve(__dirname, "..");
// P-238：logger 落盘到临时目录，不摸用户真实 %APPDATA%。
const TEST_LOG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-desktop-tts-"));
after(() => {
  fs.rmSync(TEST_LOG_DIR, { recursive: true, force: true });
});
const WEB_DIST_DIR = path.resolve(DESKTOP_DIR, "..", "web", "dist");
const DEV_BACKEND_EXE = path.join(
  DESKTOP_DIR,
  "..",
  "packaging",
  "out",
  "launcher.dist",
  "canvas-gateway.exe",
);
const DEV_OPENCODE_EXE = path.join(
  DESKTOP_DIR,
  "..",
  "packaging",
  "out",
  "opencode",
  "opencode.exe",
);
const WORKER_PYTHON = path.join("C:", "repo", ".venv312", "Scripts", "python.exe");
const WORKER_SCRIPT = path.join("C:", "repo", "workers", "tts_local", "server.py");
const WORKER_SITE_PACKAGES = path.join("C:", "repo", "workers", "site-packages");
const WORKER_TEMP = "C:\\Temp";

const WORKER_PID = 6161;
const BACKEND_PID = 4242;
const OPENCODE_PID = 5151;
const BACKEND_PORT = 8001;
const OPENCODE_PORT = 4096;
const TTS_WORKER_PORT = 7862;
const HEALTH_LIVE_PATH = "/api/health/live";
const OPENCODE_HEALTH_PATH = "/global/health";
const TTS_HEALTH_PATH = "/health";
const NOTIFY_PATH = "/api/runtime/opencode-url";

// ---------- 假件 ----------

function makeFakeChild({ pid }) {
  const child = new EventEmitter();
  child.pid = pid;
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.killCalls = [];
  child.kill = (signal) => {
    child.killCalls.push(signal);
  };
  return child;
}

function makeFakeWebContents() {
  return {
    loaded: [],
    on() {},
    getURL() {
      return this.loaded.length > 0 ? this.loaded[this.loaded.length - 1] : "";
    },
    async loadURL(url) {
      this.loaded.push(url);
    },
    setWindowOpenHandler() {},
  };
}

function makeFakeElectron({ hasLock = true, isPackaged = false } = {}) {
  const windows = [];
  const app = {
    hasLock,
    handlers: {},
    quitCalls: 0,
    isPackaged,
    paths: {
      appData: "C:\\Users\\tester\\AppData\\Roaming",
      documents: "C:\\Users\\tester\\Documents",
    },
    requestSingleInstanceLock() {
      return this.hasLock;
    },
    whenReady() {
      return Promise.resolve();
    },
    on(event, handler) {
      (this.handlers[event] ??= []).push(handler);
    },
    emit(event, ...args) {
      for (const handler of this.handlers[event] ?? []) {
        handler(...args);
      }
    },
    getPath(name) {
      return this.paths[name] ?? "";
    },
    quit() {
      this.quitCalls += 1;
    },
  };
  class FakeBrowserWindow {
    constructor(options) {
      this.options = options;
      this.webContents = makeFakeWebContents();
      windows.push(this);
    }
    once() {}
    on() {}
    show() {}
    focus() {}
    restore() {}
    isDestroyed() {
      return false;
    }
    isMinimized() {
      return false;
    }
  }
  const protocol = {
    registered: null,
    handled: [],
    registerSchemesAsPrivileged(list) {
      this.registered = list;
    },
    handle(scheme, handler) {
      this.handled.push({ scheme, handler });
    },
  };
  return {
    electronModule: {
      app,
      BrowserWindow: FakeBrowserWindow,
      dialog: { showErrorBox() {} },
      net: { fetch: async () => ({ status: 200 }) },
      protocol,
      shell: { openExternal: async () => {} },
    },
    app,
    windows,
    protocol,
  };
}

function makePortServer(behavior = () => "ok") {
  return () => {
    const server = new EventEmitter();
    server.listen = (options) => {
      const port = typeof options === "number" ? options : options.port;
      setImmediate(() => {
        const outcome = behavior(port);
        if (outcome === "ok") {
          server.emit("listening");
        } else if (outcome === "busy") {
          server.emit(
            "error",
            Object.assign(new Error("address already in use"), { code: "EADDRINUSE" }),
          );
        } else {
          server.emit("error", new Error(outcome));
        }
      });
    };
    server.close = (callback) => {
      if (typeof callback === "function") callback();
    };
    return server;
  };
}

function refusedError() {
  throw Object.assign(new Error("fetch failed"), { cause: { code: "ECONNREFUSED" } });
}

function healthyTtsResponse({ available = true } = {}) {
  return {
    status: 200,
    statusText: "OK",
    ok: true,
    async json() {
      return { status: "ok", engine: "windows-sapi", available };
    },
  };
}

function healthyJson() {
  return {
    status: 200,
    statusText: "OK",
    ok: true,
    async json() {
      return { healthy: true, version: "1.2.3" };
    },
  };
}

function backendLiveResponse(spawnCalls) {
  const backendCall = spawnCalls.find((call) => call.execPath === DEV_BACKEND_EXE);
  const nonce = backendCall?.options?.env?.GATEWAY_NONCE ?? null;
  return {
    status: 200,
    statusText: "OK",
    ok: true,
    headers: {
      get: (name) => (name === "X-Gateway-Nonce" ? nonce : null),
    },
  };
}

function acceptedResponse(body = { ok: true }) {
  return {
    status: 201,
    statusText: "Created",
    ok: true,
    async json() {
      return body;
    },
  };
}

/**
 * 组一套可观测 io。
 * `ttsHealthResponses` 按顺序消费 `/health` 的两次调用：
 *   第 1 次＝端口预检（absent/healthy/foreign），第 2 次＝就绪后的单次健康探测。
 */
function makeIo({
  existing,
  children,
  ttsHealthResponses = [refusedError, () => healthyTtsResponse()],
  readinessTimeoutMs = 200,
  ttsWorkerReadinessTimeoutMs = 200,
  env = {
    LOCALAPPDATA: "C:\\Users\\tester\\AppData\\Local",
    STARDUST_TTS_WORKER_PYTHON: WORKER_PYTHON,
    STARDUST_TTS_WORKER_SCRIPT: WORKER_SCRIPT,
    STARDUST_TTS_WORKER_SITE_PACKAGES: WORKER_SITE_PACKAGES,
  },
} = {}) {
  const spawnCalls = [];
  const execFileCalls = [];
  const fetchCalls = [];
  let spawnIndex = 0;
  let ttsHealthIndex = 0;

  return {
    io: {
      env,
      argv: [],
      platform: "win32",
      resourcesPath: "C:\\app\\resources",
      tempDir: WORKER_TEMP,
      logDir: TEST_LOG_DIR,
      existsSync: (filePath) => existing.has(filePath),
      statSync: () => ({ size: 1_100_000 }),
      spawn: (execPath, args, options) => {
        const child = children[spawnIndex];
        spawnIndex += 1;
        spawnCalls.push({ execPath, args, options, child });
        return child;
      },
      execFile: (command, args, options, done) => {
        execFileCalls.push({ command, args, options });
        const pid = Number(args[1]);
        const target = children.find((child) => child.pid === pid);
        if (target) {
          setImmediate(() => target.emit("exit", 0, null));
        }
        if (typeof done === "function") done(null);
      },
      fetch: (url, options) => {
        fetchCalls.push({ url, options });
        if (url.endsWith(TTS_HEALTH_PATH)) {
          const item =
            ttsHealthResponses[Math.min(ttsHealthIndex, ttsHealthResponses.length - 1)];
          ttsHealthIndex += 1;
          if (typeof item === "function") return item();
          throw item;
        }
        if (url.endsWith(HEALTH_LIVE_PATH)) return backendLiveResponse(spawnCalls);
        if (url.endsWith(OPENCODE_HEALTH_PATH)) return healthyJson();
        if (url.endsWith(NOTIFY_PATH)) return acceptedResponse();
        throw new Error(`未预期的请求：${url}`);
      },
      probeTtsWorkerPort: async () => true,
      // P-226 Stage 2：运行时 MCP 配置走内存替身（假 LOCALAPPDATA 不可写，测试不摸真盘）。
      writeFileSync: () => {},
      mkdirSync: () => {},
      createServer: makePortServer(),
      readinessTimeoutMs,
      readinessIntervalMs: 5,
      ttsWorkerReadinessTimeoutMs,
      ttsWorkerReadinessIntervalMs: 5,
      opencodeReadinessTimeoutMs: 500,
      opencodeReadinessIntervalMs: 5,
    },
    spawnCalls,
    execFileCalls,
    fetchCalls,
  };
}

function baseExisting({ withWorker = true, withOpencode = false } = {}) {
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_BACKEND_EXE]);
  if (withWorker) {
    existing.add(WORKER_PYTHON);
    existing.add(WORKER_SCRIPT);
    existing.add(WORKER_SITE_PACKAGES);
  }
  if (withOpencode) existing.add(DEV_OPENCODE_EXE);
  return existing;
}

async function settle(delayMs = 120) {
  for (let index = 0; index < 20; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}

function workerSpawn(spawnCalls) {
  return spawnCalls.find((call) => call.execPath === WORKER_PYTHON);
}

function ttsHealthCalls(fetchCalls) {
  return fetchCalls.filter((call) => call.url.endsWith(TTS_HEALTH_PATH));
}

// ══════════════════════════════════════════════════════════════════════
// 启动
// ══════════════════════════════════════════════════════════════════════

test("启动：TTS worker 先于后端 spawn，argv/env/cwd/固定端口逐项", async () => {
  const fakes = makeFakeElectron();
  const workerChild = makeFakeChild({ pid: WORKER_PID });
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const { io, spawnCalls, fetchCalls } = makeIo({
    existing: baseExisting(),
    children: [workerChild, backendChild],
  });

  startApplication(fakes.electronModule, io);
  await settle(200);

  assert.equal(spawnCalls.length, 2, spawnCalls.map((call) => call.execPath));
  assert.equal(spawnCalls[0].execPath, WORKER_PYTHON, "worker 必须先于后端拉起");
  assert.equal(spawnCalls[1].execPath, DEV_BACKEND_EXE);

  const call = workerSpawn(spawnCalls);
  assert.deepEqual(call.args, [WORKER_SCRIPT]);
  assert.equal(call.options.cwd, path.dirname(WORKER_SCRIPT));
  assert.equal(call.options.env.PYTHONPATH, WORKER_SITE_PACKAGES);
  assert.equal(call.options.env.LOCAL_WORKER_ALLOWED_ROOT, WORKER_TEMP);
  assert.equal(call.options.env.TEMP, WORKER_TEMP);
  assert.equal(call.options.env.PYTHONUTF8, "1");
  assert.equal(call.options.env.PYTHONIOENCODING, "utf-8");
  assert.equal(
    call.options.env.PYTHONDONTWRITEBYTECODE,
    "1",
    "worker 依赖在 resources\\workers 里：必须关掉 .pyc 落盘",
  );
  assert.equal(
    "STARDUST_TTS_WORKER_PYTHON" in call.options.env,
    false,
    "调试逃生门只给父进程用",
  );
  assert.equal(TTS_WORKER_PORT, 7862, "A1 固定 7862（网关缺省指向它）");

  // 预检一次（absent）＋ 就绪一次（healthy），合计两次 /health。
  assert.equal(ttsHealthCalls(fetchCalls).length, 2);

  // 界面照常加载后端地址（worker 只是可选能力）。
  assert.equal(fakes.windows[0].webContents.loaded[0], `http://127.0.0.1:${BACKEND_PORT}/`);
});

test("worker 缺件：只记日志、不 spawn、不阻断界面", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const { io, spawnCalls } = makeIo({
    existing: baseExisting({ withWorker: false }),
    children: [backendChild],
    env: { LOCALAPPDATA: "C:\\Users\\tester\\AppData\\Local" },
  });

  const captured = [];
  const originalWarn = console.warn;
  console.warn = (...args) => captured.push(args.map(String).join(" "));
  try {
    startApplication(fakes.electronModule, io);
    await settle(200);
  } finally {
    console.warn = originalWarn;
  }

  assert.equal(spawnCalls.length, 1, spawnCalls.map((call) => call.execPath));
  assert.equal(spawnCalls[0].execPath, DEV_BACKEND_EXE);
  assert.equal(fakes.windows[0].webContents.loaded[0], `http://127.0.0.1:${BACKEND_PORT}/`);
  assert.match(captured.join("\n"), /TTS worker/);
});

test("7862 已有自家 worker：复用、不再 spawn，界面照常", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const { io, spawnCalls } = makeIo({
    existing: baseExisting(),
    children: [backendChild],
    ttsHealthResponses: [() => healthyTtsResponse()],
  });

  startApplication(fakes.electronModule, io);
  await settle(200);

  assert.equal(workerSpawn(spawnCalls), undefined, "已有健康 worker 时不许重复拉起");
  assert.equal(spawnCalls.length, 1);
  assert.equal(spawnCalls[0].execPath, DEV_BACKEND_EXE);
  assert.equal(fakes.windows[0].webContents.loaded[0], `http://127.0.0.1:${BACKEND_PORT}/`);
});

test("7862 被外来服务占：不 spawn、不阻断界面", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const { io, spawnCalls } = makeIo({
    existing: baseExisting(),
    children: [backendChild],
    ttsHealthResponses: [
      () => ({
        status: 404,
        statusText: "Not Found",
        ok: false,
        async json() {
          return {};
        },
      }),
    ],
  });

  startApplication(fakes.electronModule, io);
  await settle(200);

  assert.equal(workerSpawn(spawnCalls), undefined);
  assert.equal(spawnCalls.length, 1);
  assert.equal(fakes.windows[0].webContents.loaded[0], `http://127.0.0.1:${BACKEND_PORT}/`);
});

test("worker 未就绪：收进程树（不留孤儿），界面照常加载", async () => {
  const fakes = makeFakeElectron();
  const workerChild = makeFakeChild({ pid: WORKER_PID });
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const { io, spawnCalls, execFileCalls } = makeIo({
    existing: baseExisting(),
    children: [workerChild, backendChild],
    ttsHealthResponses: [
      refusedError,
      () => ({
        status: 503,
        statusText: "Service Unavailable",
        ok: false,
        async json() {
          return {};
        },
      }),
    ],
    ttsWorkerReadinessTimeoutMs: 60,
  });

  startApplication(fakes.electronModule, io);
  await settle(400);

  assert.equal(workerSpawn(spawnCalls) !== undefined, true, "前置：worker 确实拉起过");
  assert.equal(
    execFileCalls.some((call) => call.args[1] === String(WORKER_PID)),
    true,
    "worker 未就绪后必须收进程树（taskkill /PID /T /F）",
  );
  assert.equal(fakes.windows[0].webContents.loaded[0], `http://127.0.0.1:${BACKEND_PORT}/`);
});

// ══════════════════════════════════════════════════════════════════════
// 退出顺序
// ══════════════════════════════════════════════════════════════════════

test("before-quit：opencode → tts worker → backend，二次进入不再杀", async () => {
  const fakes = makeFakeElectron();
  const workerChild = makeFakeChild({ pid: WORKER_PID });
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const { io, execFileCalls } = makeIo({
    existing: baseExisting({ withOpencode: true }),
    children: [workerChild, backendChild, opencodeChild],
  });

  startApplication(fakes.electronModule, io);
  await settle(250);
  assert.equal(fakes.windows[0].webContents.loaded[0], `http://127.0.0.1:${BACKEND_PORT}/`);
  execFileCalls.length = 0;

  let prevented = 0;
  fakes.app.emit("before-quit", {
    preventDefault() {
      prevented += 1;
    },
  });
  await settle(150);

  assert.equal(prevented, 1);
  assert.deepEqual(
    execFileCalls.map((call) => call.args[1]),
    [String(OPENCODE_PID), String(WORKER_PID), String(BACKEND_PID)],
    "退出顺序必须是先停脑、再停 TTS worker、最后停后端",
  );
  assert.equal(fakes.app.quitCalls, 1);

  fakes.app.emit("before-quit", { preventDefault() {} });
  await settle(50);
  assert.equal(execFileCalls.length, 3, "二次 before-quit 不许重复杀");
  assert.equal(fakes.app.quitCalls, 1);
});
