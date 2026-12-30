"use strict";

/**
 * main.js 的接线测试（node:test，零依赖，假 electron 注入）。
 *
 * 钉住的行为契约：
 *   1. 未拿单实例锁 → 直接退出，不 spawn、不建窗；
 *   2. 生产全流程 → 端口探测后 spawn（参数/env 白名单逐项）→ 就绪 → loadURL 后端地址；
 *   3. 就绪失败（退出码 3 / exe 缺失 / 超时）→ 中文错误页，不加载后端 URL；
 *   4. before-quit → 先停后端再退出，且幂等（二次进入不再杀）。
 */

const { test, after } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  startApplication,
  buildBackendFailureMessage,
  buildErrorPageHtml,
  resolveBackendExeCandidates,
  resolveComfyuiBasePython,
  resolveRunMode,
  resolveWebDistDir,
  runVelopackStartupHooks,
} = require("../main.js");

const DESKTOP_DIR = path.resolve(__dirname, "..");
const WEB_DIST_DIR = path.resolve(DESKTOP_DIR, "..", "web", "dist");
// P-238：logger 会落盘；单测统一给临时 logDir，绝不摸用户真实 %APPDATA%。
const TEST_LOG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-desktop-main-"));
after(() => {
  fs.rmSync(TEST_LOG_DIR, { recursive: true, force: true });
});
const DEV_EXE_CANDIDATE = path.join(DESKTOP_DIR, "..", "packaging", "out", "launcher.dist", "canvas-gateway.exe");
const ERROR_PAGE_PREFIX = "data:text/html;charset=utf-8,";
// buildBackendEnv 的 OS 基线键（与 `desktop/backend.js` 的白名单同源）。
// 哪些**实际**转发取决于进程环境——按下面的过滤规则逐条算，别写死本机读数。
const OS_BASELINE_ENV_KEYS = [
  "HOMEDRIVE",
  "HOMEPATH",
  "APPDATA",
  "LOCALAPPDATA",
  "TEMP",
  "TMP",
  "SYSTEMROOT",
  "WINDIR",
  "COMSPEC",
  "PATHEXT",
  "NUMBER_OF_PROCESSORS",
  "PROCESSOR_ARCHITECTURE",
  "ProgramFiles",
  "ProgramFiles(x86)",
  "ProgramW6432",
  "CommonProgramFiles",
];
const PRODUCT_ENV_KEYS = [
  "GATEWAY_NONCE",
  "STARDUST_DATA_DIR",
  "STARDUST_LOG_DIR",
  "STARDUST_PROJECTS_DIR",
  "STARDUST_WEB_DIST_DIR",
];
const ENV_COMFYUI_BASE_PYTHON = "STARDUST_COMFYUI_BASE_PYTHON";
const ENV_COMFYUI_BASE_URL = "COMFYUI_BASE_URL";

/** buildBackendEnv 在「不传 basePython」时应当产出的全部键（精确集合，不是「包含」）。 */
function expectedBackendEnvKeys(baseEnv = process.env) {
  const carried = OS_BASELINE_ENV_KEYS.filter((key) => {
    const value = baseEnv[key];
    return typeof value === "string" && value.trim() !== "";
  });
  // 产品透传键：只有非空字符串才转发；本机 env 没有就自然不加。
  const comfyuiBaseUrl =
    typeof baseEnv[ENV_COMFYUI_BASE_URL] === "string" &&
    baseEnv[ENV_COMFYUI_BASE_URL].trim() !== ""
      ? [ENV_COMFYUI_BASE_URL]
      : [];
  return [
    ...PRODUCT_ENV_KEYS,
    "USERPROFILE",
    ...carried,
    ...comfyuiBaseUrl,
  ].sort();
}

// ---------- 假件 ----------

function makeFakeChild({ exitOnKill = false } = {}) {
  const child = new EventEmitter();
  child.pid = 4242;
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.killCalls = [];
  child.kill = (signal) => {
    child.killCalls.push(signal);
    if (exitOnKill) {
      setImmediate(() => child.emit("exit", 1, null));
    }
  };
  return child;
}

function makeFakeWebContents() {
  return {
    loaded: [],
    handlers: {},
    on(event, handler) {
      (this.handlers[event] ??= []).push(handler);
    },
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
          server.emit("error", Object.assign(new Error("address already in use"), { code: "EADDRINUSE" }));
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

function makeIo({
  existing,
  fetchImpl,
  child,
  exitOnKill = false,
  env = { LOCALAPPDATA: "C:\\Users\\tester\\AppData\\Local" },
  createServer = makePortServer(),
  portSearchMaxTries,
} = {}) {
  const spawnCalls = [];
  const execFileCalls = [];
  return {
    io: {
      env,
      argv: [],
      platform: "win32",
      resourcesPath: "C:\\app\\resources",
      tempDir: "C:\\Temp",
      logDir: TEST_LOG_DIR,
      existsSync: (filePath) => existing.has(filePath),
      spawn: (execPath, args, options) => {
        spawnCalls.push({ execPath, args, options });
        return child ?? makeFakeChild({ exitOnKill });
      },
      execFile: async (cmd, args) => {
        execFileCalls.push({ cmd, args });
      },
      fetch: fetchImpl ?? (async () => ({ status: 200, headers: { get: () => null } })),
      createServer,
      portSearchMaxTries,
      readinessTimeoutMs: 200,
      readinessIntervalMs: 5,
    },
    spawnCalls,
    execFileCalls,
  };
}

async function settle(delayMs = 50) {
  for (let i = 0; i < 10; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}

function lastLoadedHtml(window) {
  const last = window.webContents.loaded[window.webContents.loaded.length - 1];
  if (!last.startsWith(ERROR_PAGE_PREFIX)) {
    return last;
  }
  return decodeURIComponent(last.slice(ERROR_PAGE_PREFIX.length));
}

// ---------- Velopack 启动钩子 ----------

test("Velopack 启动钩子：build().run() 被调用（顺序固定）", () => {
  const calls = [];
  const fakeVelopack = {
    VelopackApp: {
      build() {
        calls.push("build");
        return {
          run() {
            calls.push("run");
          },
        };
      },
    },
  };
  runVelopackStartupHooks(fakeVelopack);
  assert.deepEqual(calls, ["build", "run"]);
});

test("Velopack 启动钩子必须在单实例锁与 whenReady 之前（主进程第一句）", () => {
  const source = fs.readFileSync(path.join(DESKTOP_DIR, "main.js"), "utf8");
  const hookCall = 'runVelopackStartupHooks(require("velopack"))';
  const hookIndex = source.indexOf(hookCall);
  // Why 判据是 process.versions.electron：node --test 也加载本文件，测试进程里
  // 没有 Velopack 安装语境，不许把启动钩子带进单测（与文件末尾的真实入口判据同源）。
  const electronGuardIndex = source.indexOf('typeof process.versions.electron === "string"');
  const lockIndex = source.indexOf("requestSingleInstanceLock");
  const readyIndex = source.indexOf("whenReady()");

  assert.ok(hookIndex >= 0, "主进程必须有 Velopack 启动钩子");
  assert.ok(electronGuardIndex >= 0 && electronGuardIndex < hookIndex, "钩子必须由 Electron 判据守门");
  assert.ok(hookIndex < lockIndex, "钩子必须先于单实例锁");
  assert.ok(hookIndex < readyIndex, "钩子必须先于 whenReady");
});

// ---------- 单实例锁 ----------

test("未拿单实例锁：直接退出，不 spawn、不建窗", async () => {
  const fakes = makeFakeElectron({ hasLock: false });
  const { io, spawnCalls } = makeIo({ existing: new Set() });
  startApplication(fakes.electronModule, io);
  await settle();
  assert.equal(fakes.app.quitCalls, 1);
  assert.equal(spawnCalls.length, 0);
  assert.equal(fakes.windows.length, 0);
});

// ---------- 生产全流程 ----------

test("生产全流程：找端口 → spawn（参数/env 白名单）→ 就绪 → loadURL 后端地址", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const fetchCalls = [];
  const { io, spawnCalls } = makeIo({
    existing,
    fetchImpl: async (url) => {
      fetchCalls.push(url);
      const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
      return { status: 200, headers: { get: (name) => (name === "X-Gateway-Nonce" ? nonce : null) } };
    },
  });
  startApplication(fakes.electronModule, io);
  await settle();

  assert.equal(spawnCalls.length, 1);
  const call = spawnCalls[0];
  assert.equal(call.execPath, DEV_EXE_CANDIDATE);
  assert.equal(call.args[0], path.join("C:\\Users\\tester\\Documents", "StardustCanvas"));
  assert.deepEqual(call.args.slice(1), ["--host", "127.0.0.1", "--port", "8001"]);
  assert.equal(call.options.windowsHide, true);
  assert.deepEqual(call.options.stdio, ["ignore", "pipe", "pipe"]);
  assert.equal(call.options.detached, false);

  const env = call.options.env;
  assert.deepEqual(Object.keys(env).sort(), expectedBackendEnvKeys());
  assert.equal(env.STARDUST_WEB_DIST_DIR, WEB_DIST_DIR);
  assert.equal(env.STARDUST_LOG_DIR, path.join("C:\\Users\\tester\\AppData\\Roaming", "StardustCanvas", "logs"));
  assert.equal(env.STARDUST_PROJECTS_DIR, path.join("C:\\Users\\tester\\Documents", "StardustCanvas"));
  assert.equal(env.STARDUST_DATA_DIR, path.join("C:\\Users\\tester\\AppData\\Local", "StardustCanvas", "cache"));
  assert.match(env.GATEWAY_NONCE, /^[0-9a-f]{32}$/);
  assert.equal(env.USERPROFILE, os.homedir(), "USERPROFILE 以主进程 os.homedir() 为准");
  assert.equal(ENV_COMFYUI_BASE_PYTHON in env, false, "开发态不注入随包 Python");
  assert.equal("NODE_ENV" in env, false, "env 白名单不带 NODE_ENV");

  assert.equal(fetchCalls[0], "http://127.0.0.1:8001/api/health/live");
  const window = fakes.windows[0];
  // 窗口/任务栏图标（2026-10-28 logo 换新）：打包脚本把 desktop\icons 平拷到
  // resources\app\icons，__dirname 两侧同构 ⇒ 这一条路径在开发态与打包态同形。
  assert.equal(window.options.icon, path.join(DESKTOP_DIR, "icons", "stardust.ico"));
  assert.equal(window.webContents.loaded.length, 1);
  assert.equal(window.webContents.loaded[0], "http://127.0.0.1:8001/");
  assert.ok(fakes.protocol.handled.length >= 1, "stardust:// 协议仍注册（离线/降级通道）");
});

// ---------- 失败分支 ----------

test("错误页标题用 Stardust 品牌名（APP_TITLE）", () => {
  const html = buildErrorPageHtml({ heading: "错误", reason: "原因" });
  assert.match(html, /<title>Stardust · 启动失败<\/title>/);
});

test("就绪中退出码 3：中文错误页点名工作区被占，不加载后端 URL", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const child = makeFakeChild();
  const { io } = makeIo({
    existing,
    child,
    fetchImpl: async () => ({ status: 503, statusText: "Service Unavailable", headers: { get: () => null } }),
  });
  startApplication(fakes.electronModule, io);
  setTimeout(() => child.emit("exit", 3, null), 10);
  await settle();

  const window = fakes.windows[0];
  const html = lastLoadedHtml(window);
  assert.match(html, /工作区已被另一个程序占用/);
  assert.ok(window.webContents.loaded.every((url) => !url.startsWith("http://127.0.0.1")));
});

test("exe 缺失：中文错误页点名找不到后端程序，不 spawn", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html")]);
  const { io, spawnCalls } = makeIo({ existing });
  startApplication(fakes.electronModule, io);
  await settle();

  const html = lastLoadedHtml(fakes.windows[0]);
  assert.match(html, /找不到后端程序/);
  assert.equal(spawnCalls.length, 0);
});

test("就绪超时：中文错误页点名启动超时", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const { io } = makeIo({
    existing,
    fetchImpl: async () => {
      throw new Error("ECONNREFUSED");
    },
  });
  startApplication(fakes.electronModule, io);
  await settle(250);

  const html = lastLoadedHtml(fakes.windows[0]);
  assert.match(html, /启动超时/);
});

// ---------- before-quit ----------

test("before-quit：先 POST 关闭口优雅停后端再退出；二次进入不再杀（幂等）", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const child = makeFakeChild();
  let shutdownPosts = 0;
  const { io, spawnCalls, execFileCalls } = makeIo({
    existing,
    child,
    fetchImpl: async (url) => {
      if (String(url).includes("/api/internal/shutdown")) {
        shutdownPosts += 1;
        setImmediate(() => child.emit("exit", 0, null));
        return { ok: true, status: 202, statusText: "Accepted", headers: { get: () => null } };
      }
      const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
      return {
        ok: true,
        status: 200,
        headers: { get: (name) => (name === "X-Gateway-Nonce" ? nonce : null) },
      };
    },
  });
  startApplication(fakes.electronModule, io);
  await settle();

  const firstEvent = { prevented: false, preventDefault() { this.prevented = true; } };
  fakes.app.emit("before-quit", firstEvent);
  await settle(100);
  assert.equal(firstEvent.prevented, true, "第一次 before-quit 被拦下先停后端");
  assert.equal(shutdownPosts, 1, "Windows 先 POST 内部关闭口一次");
  assert.equal(child.killCalls.length, 0, "优雅停不走 child.kill");
  assert.equal(execFileCalls.length, 0, "优雅停不走 taskkill");
  assert.equal(fakes.app.quitCalls, 1, "停完自动续退");

  const secondEvent = { prevented: false, preventDefault() { this.prevented = true; } };
  fakes.app.emit("before-quit", secondEvent);
  await settle();
  assert.equal(secondEvent.prevented, false, "二次进入直接放行");
  assert.equal(shutdownPosts, 1, "关闭口只 POST 一次");
  assert.equal(child.killCalls.length, 0, "后端不再被 kill");
  assert.equal(execFileCalls.length, 0, "后端不再被 taskkill");
});

test("before-quit：未拉起过后端时不拦退出", async () => {
  const fakes = makeFakeElectron();
  const { io } = makeIo({ existing: new Set() });
  startApplication(fakes.electronModule, io);
  await settle();
  const event = { prevented: false, preventDefault() { this.prevented = true; } };
  fakes.app.emit("before-quit", event);
  assert.equal(event.prevented, false);
});

// ---------- 端口探测 / 打包布局 / 开发模式 ----------

test("端口探测：8001 被占 → spawn 与加载都用 8002", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const fetchCalls = [];
  const { io, spawnCalls } = makeIo({
    existing,
    createServer: makePortServer((port) => (port === 8001 ? "busy" : "ok")),
    fetchImpl: async (url) => {
      fetchCalls.push(url);
      const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
      return { status: 200, headers: { get: (name) => (name === "X-Gateway-Nonce" ? nonce : null) } };
    },
  });
  startApplication(fakes.electronModule, io);
  await settle();

  assert.deepEqual(spawnCalls[0].args.slice(1), ["--host", "127.0.0.1", "--port", "8002"]);
  assert.equal(fetchCalls[0], "http://127.0.0.1:8002/api/health/live");
  assert.equal(fakes.windows[0].webContents.loaded[0], "http://127.0.0.1:8002/");
});

test("端口耗尽：中文错误页，不 spawn", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const { io, spawnCalls } = makeIo({
    existing,
    createServer: makePortServer(() => "busy"),
    portSearchMaxTries: 3,
  });
  startApplication(fakes.electronModule, io);
  await settle();

  assert.match(lastLoadedHtml(fakes.windows[0]), /找不到可用端口/);
  assert.equal(spawnCalls.length, 0);
});

test("打包态：exe 与 web/dist 都从 resources 取", async () => {
  const fakes = makeFakeElectron({ isPackaged: true });
  const packagedExe = path.join("C:\\app\\resources", "backend", "canvas-gateway.exe");
  const packagedWeb = path.join("C:\\app\\resources", "web");
  const existing = new Set([path.join(packagedWeb, "index.html"), packagedExe]);
  const { io, spawnCalls } = makeIo({
    existing,
    fetchImpl: async () => {
      const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
      return { status: 200, headers: { get: (name) => (name === "X-Gateway-Nonce" ? nonce : null) } };
    },
  });
  startApplication(fakes.electronModule, io);
  await settle();

  assert.equal(spawnCalls[0].execPath, packagedExe);
  assert.equal(spawnCalls[0].options.env.STARDUST_WEB_DIST_DIR, packagedWeb);
  assert.equal(
    spawnCalls[0].options.env[ENV_COMFYUI_BASE_PYTHON],
    path.join("C:\\app\\resources", "python312", "python.exe"),
    "打包态把随包 CPython 传给网关",
  );
  assert.equal(
    spawnCalls[0].options.env.STARDUST_PYTHON,
    path.join("C:\\app\\resources", "python312", "python.exe"),
    "P-519：yt-dlp runner 也拿到同一只随包 CPython",
  );
  assert.equal(
    spawnCalls[0].options.env.STARDUST_COMFYUI_CURATED_NODES,
    path.join("C:\\app\\resources", "runtime-bundle", "custom_nodes"),
    "E96：随包策展节点源必须真正传到运行时管家",
  );
  assert.equal(fakes.windows[0].webContents.loaded[0], "http://127.0.0.1:8001/");
});

test("开发模式：仍拉起后端（固定 8001），就绪后加载 ELECTRON_START_URL", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const { io, spawnCalls } = makeIo({
    existing,
    env: {
      LOCALAPPDATA: "C:\\Users\\tester\\AppData\\Local",
      ELECTRON_START_URL: "http://127.0.0.1:5173",
    },
    fetchImpl: async () => {
      const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
      return { status: 200, headers: { get: (name) => (name === "X-Gateway-Nonce" ? nonce : null) } };
    },
  });
  startApplication(fakes.electronModule, io);
  await settle();

  assert.deepEqual(spawnCalls[0].args.slice(1), ["--host", "127.0.0.1", "--port", "8001"]);
  assert.equal(
    ENV_COMFYUI_BASE_PYTHON in spawnCalls[0].options.env,
    false,
    "开发态不注入随包 Python（后端按 .venv312 回退）",
  );
  assert.equal(
    "STARDUST_PYTHON" in spawnCalls[0].options.env,
    false,
    "P-519：开发态不注入 yt-dlp runner 的 Python",
  );
  assert.equal(fakes.windows[0].webContents.loaded[0], "http://127.0.0.1:5173");
});

test("resolveComfyuiBasePython：env 覆盖 > 打包随包 > 开发态 null", () => {
  assert.equal(
    resolveComfyuiBasePython({
      isPackaged: true,
      resourcesPath: "C:\\res",
      env: {},
    }),
    path.join("C:\\res", "python312", "python.exe"),
  );
  assert.equal(
    resolveComfyuiBasePython({
      isPackaged: true,
      resourcesPath: "C:\\res",
      env: { [ENV_COMFYUI_BASE_PYTHON]: "  D:\\py\\python.exe  " },
    }),
    "D:\\py\\python.exe",
    "显式 env（含首尾空白）最高优先",
  );
  assert.equal(
    resolveComfyuiBasePython({
      isPackaged: false,
      resourcesPath: "C:\\res",
      env: {},
    }),
    null,
    "开发态返回 null，交给后端 .venv312 回退",
  );
});

test("resolveBackendExeCandidates：覆盖 > 打包 > 开发（顺序与取值）", () => {
  const packaged = resolveBackendExeCandidates({
    isPackaged: true,
    resourcesPath: "C:\\res",
    desktopDir: "C:\\repo\\desktop",
    env: { STARDUST_BACKEND_EXE: "D:\\build\\canvas-gateway.exe" },
  });
  assert.deepEqual(packaged, [
    "D:\\build\\canvas-gateway.exe",
    path.join("C:\\res", "backend", "canvas-gateway.exe"),
  ]);
  const dev = resolveBackendExeCandidates({
    isPackaged: false,
    resourcesPath: "C:\\res",
    desktopDir: DESKTOP_DIR,
    env: {},
  });
  assert.deepEqual(dev, [DEV_EXE_CANDIDATE]);
  assert.equal(
    resolveWebDistDir({ isPackaged: true, resourcesPath: "C:\\res", desktopDir: DESKTOP_DIR }),
    path.join("C:\\res", "web"),
  );
  assert.equal(
    resolveRunMode({ ELECTRON_START_URL: "http://127.0.0.1:5173" }, []).kind,
    "dev",
  );
  assert.equal(
    resolveRunMode({ ELECTRON_START_URL: "http://127.0.0.1:5173" }, ["--production"]).kind,
    "production",
    "--production 是逃生门",
  );
});

// ---------- 就绪后崩溃 / 错误页脱敏 ----------

test("后端就绪后崩溃 → 中文错误页点名意外退出与退出码", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const child = makeFakeChild();
  const { io, spawnCalls } = makeIo({
    existing,
    child,
    fetchImpl: async () => {
      const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
      return { status: 200, headers: { get: (name) => (name === "X-Gateway-Nonce" ? nonce : null) } };
    },
  });
  startApplication(fakes.electronModule, io);
  await settle();
  assert.equal(fakes.windows[0].webContents.loaded[0], "http://127.0.0.1:8001/");

  child.emit("exit", 7, null);
  await settle();

  const html = lastLoadedHtml(fakes.windows[0]);
  assert.match(html, /后端意外退出（退出码 7）/);
});

test("错误页：stderr 尾巴进人话，但 nonce 被隐藏", async () => {
  const fakes = makeFakeElectron();
  const existing = new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]);
  const child = makeFakeChild();
  const { io, spawnCalls } = makeIo({
    existing,
    child,
    fetchImpl: async () => ({ status: 503, statusText: "Service Unavailable", headers: { get: () => null } }),
  });
  startApplication(fakes.electronModule, io);
  setTimeout(() => {
    const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
    child.stderr.emit("data", Buffer.from(`token=${nonce}\nboom-line\n`));
  }, 10);
  setTimeout(() => child.emit("exit", 7, null), 20);
  await settle();

  const html = lastLoadedHtml(fakes.windows[0]);
  const nonce = spawnCalls[0].options.env.GATEWAY_NONCE;
  assert.match(html, /boom-line/);
  assert.match(html, /【已隐藏】/);
  assert.equal(html.includes(nonce), false, "nonce 不许出现在错误页");
});

// ---------- 失败文案 ----------

test("buildBackendFailureMessage：timeout 的 lastProbeDetail 与原因都脱敏", () => {
  const nonce = "0123456789abcdef0123456789abcdef";
  const context = { workspaceDir: "C:\\ws", exeCandidates: ["C:\\a.exe"], logDir: "C:\\logs" };
  const timeoutMessage = buildBackendFailureMessage(
    { kind: "timeout", lastProbeDetail: `期望 ${nonce}，收到 stale-nonce` },
    context,
    { nonce },
  );
  assert.equal(timeoutMessage.includes(nonce), false, "timeout 明细不许出现 nonce");
  assert.match(timeoutMessage, /【已隐藏】/);

  const spawnMessage = buildBackendFailureMessage(
    { kind: "spawn-error", message: `boom ${nonce}` },
    context,
    { nonce },
  );
  assert.equal(spawnMessage.includes(nonce), false, "spawn 原因不许出现 nonce");
  assert.match(spawnMessage, /【已隐藏】/);
});

test("buildBackendFailureMessage：五种失败各有中文人话", () => {
  const context = { workspaceDir: "C:\\ws", exeCandidates: ["C:\\a.exe"], logDir: "C:\\logs" };
  assert.match(buildBackendFailureMessage({ kind: "exe-missing" }, context), /找不到后端程序/);
  assert.match(buildBackendFailureMessage({ kind: "port-exhausted" }, context), /找不到可用端口/);
  assert.match(buildBackendFailureMessage({ kind: "spawn-error", message: "ENOENT" }, context), /启动失败/);
  assert.match(buildBackendFailureMessage({ kind: "workspace-busy" }, context), /工作区已被另一个程序占用/);
  assert.match(buildBackendFailureMessage({ kind: "timeout", lastProbeDetail: "探测失败", stderrTail: "" }, context), /启动超时/);
  assert.match(
    buildBackendFailureMessage({ kind: "unexpected-exit", code: 7, stderrTail: "boom" }, context),
    /意外退出/,
  );
  assert.match(
    buildBackendFailureMessage({ kind: "unexpected-exit", code: 7, stderrTail: "boom" }, context),
    /boom/,
    "stderr 尾巴进人话",
  );
});
