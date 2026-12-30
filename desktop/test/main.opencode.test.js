"use strict";

/**
 * 主进程编排契约：随箱脑（opencode）的**规划 → spawn → 告知网关 → 退出**。
 *
 * 契约条目见 `tests/server/CONTRACT-opencode-brain.md` §4（DS-09…DS-15）。
 * 全部假件注入（假 electron / 假 io / 假 child / 假 fetch / 假 execFile）：
 * **不 spawn 真进程、不占真端口、不联网**。
 *
 * DS-13「脑就绪失败后不得留下仍存活的子进程」：实现已按契约处理
 * （`ready.kind !== "healthy"` 分支收掉子进程），用例钉住它。
 *
 * 覆盖面（主进程编排契约；判据名保留）：
 *   - 二进制解析、argv、env 凭据/PATH、健康判据。
 */

const { test, after } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  loadOpenCodeConfig,
  resolveOpenCodeConfigPath,
  startApplication,
} = require("../main.js");

const DESKTOP_DIR = path.resolve(__dirname, "..");
// P-238：logger 落盘到临时目录，不摸用户真实 %APPDATA%。
const TEST_LOG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-desktop-opencode-"));
after(() => {
  fs.rmSync(TEST_LOG_DIR, { recursive: true, force: true });
});
const DEV_OPENCODE_CONFIG = path.join(DESKTOP_DIR, "..", "opencode", "assistant.json");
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
const BACKEND_PID = 4242;
const OPENCODE_PID = 5151;
const BACKEND_PORT = 8001;
const OPENCODE_PORT = 4096;
const NOTIFY_PATH = "/api/runtime/opencode-url";
const HEALTH_LIVE_PATH = "/api/health/live";
const OPENCODE_HEALTH_PATH = "/global/health";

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

/**
 * 组一套可观测 io：spawn 按序吐后端/opencode 两个假 child；fetch 按 URL 路由；
 * execFile 记录 taskkill 并让对应 child 发 `exit`（这样 stop() 的等待能结束）。
 *
 * 文件写（P-226 Stage 2 的运行时 MCP 配置）走**内存替身**：假 electron 的
 * appData/LOCALAPPDATA 是 `C:\Users\tester\...` 这类不可写路径，测试不该摸真盘，
 * 也不该因为"正好有权限"而掩盖真实失败分支。
 */
function makeIo({
  existing,
  children,
  fetchImpl,
  createServer = makePortServer(),
  readinessTimeoutMs = 200,
  opencodeReadinessTimeoutMs = 500,
  env = { LOCALAPPDATA: "C:\\Users\\tester\\AppData\\Local" },
  writeFileSyncImpl,
} = {}) {
  const spawnCalls = [];
  const execFileCalls = [];
  const fetchCalls = [];
  const writtenFiles = new Map();
  const mkdirCalls = [];
  let spawnIndex = 0;

  return {
    io: {
      env,
      argv: [],
      platform: "win32",
      resourcesPath: "C:\\app\\resources",
      tempDir: "C:\\Temp",
      logDir: TEST_LOG_DIR,
      existsSync: (filePath) => existing.has(filePath),
      statSync: () => ({ size: 1_100_000 }),
      writeFileSync:
        writeFileSyncImpl ??
        ((filePath, data, encoding) => {
          writtenFiles.set(filePath, { data: String(data), encoding });
        }),
      mkdirSync: (directory, options) => {
        mkdirCalls.push({ directory, options });
      },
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
        return fetchImpl(url, options, { spawnCalls });
      },
      createServer,
      readinessTimeoutMs,
      readinessIntervalMs: 5,
      opencodeReadinessTimeoutMs,
      opencodeReadinessIntervalMs: 5,
    },
    spawnCalls,
    execFileCalls,
    fetchCalls,
    writtenFiles,
    mkdirCalls,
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
  const nonce = spawnCalls[0]?.options?.env?.GATEWAY_NONCE ?? null;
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

async function settle(delayMs = 120) {
  for (let index = 0; index < 20; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}

function opencodeSpawn(spawnCalls) {
  return spawnCalls.find((call) => call.execPath === DEV_OPENCODE_EXE);
}

function notifyCalls(fetchCalls) {
  return fetchCalls.filter((call) => call.url.endsWith(NOTIFY_PATH));
}

// ══════════════════════════════════════════════════════════════════════
// DS-09 主进程编排
// ══════════════════════════════════════════════════════════════════════

test("主进程编排：后端就绪后 spawn 脑、argv/环境/告知网关逐项", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const { io, spawnCalls, fetchCalls, writtenFiles, mkdirCalls } = makeIo({
    existing,
    children: [backendChild, opencodeChild],
    fetchImpl: (url, options, context) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) {
        return backendLiveResponse(context.spawnCalls);
      }
      if (url.endsWith(OPENCODE_HEALTH_PATH)) {
        return healthyJson();
      }
      if (url.endsWith(NOTIFY_PATH)) {
        return acceptedResponse();
      }
      throw new Error(`未预期的请求：${url}`);
    },
  });

  startApplication(fakes.electronModule, io);
  await settle(200);

  // 顺序：后端先、脑后。
  assert.equal(spawnCalls.length, 2, spawnCalls.map((call) => call.execPath));
  assert.equal(spawnCalls[0].execPath, DEV_BACKEND_EXE);
  const opencodeCall = opencodeSpawn(spawnCalls);
  assert.ok(opencodeCall, "后端就绪后必须 spawn 随箱脑");

  // argv 逐字。
  assert.deepEqual(opencodeCall.args, [
    "serve",
    "--hostname",
    "127.0.0.1",
    "--port",
    String(OPENCODE_PORT),
  ]);
  assert.equal(opencodeCall.options.windowsHide, true);
  assert.deepEqual(opencodeCall.options.stdio, ["ignore", "pipe", "pipe"]);

  // 脑 env：凭据 + PATH 前置。
  const opencodeEnv = opencodeCall.options.env;
  assert.match(opencodeEnv.OPENCODE_SERVER_USERNAME, /^[0-9a-f-]{36}$/);
  assert.match(opencodeEnv.OPENCODE_SERVER_PASSWORD, /^[0-9a-f-]{36}$/);
  assert.notEqual(
    opencodeEnv.OPENCODE_SERVER_USERNAME,
    opencodeEnv.OPENCODE_SERVER_PASSWORD,
  );
  assert.equal(
    opencodeEnv.PATH.split(path.delimiter)[0],
    path.dirname(DEV_OPENCODE_EXE),
    "PATH 首段必须是二进制目录（随包 rg 同目录）",
  );

  // P-226 Stage 2：脑拿到的 OPENCODE_CONFIG 必须是**运行时派生件**（静态件只保身份，
  // MCP 命令要指向本次运行的 canvas-gateway.exe、地址要带当前网关端口）。
  const expectedRuntimeConfigPath = path.join(
    "C:\\Users\\tester\\AppData\\Local",
    "StardustCanvas",
    "cache",
    "opencode-runtime.json",
  );
  assert.equal(opencodeEnv.OPENCODE_CONFIG, expectedRuntimeConfigPath);
  const written = writtenFiles.get(expectedRuntimeConfigPath);
  assert.ok(written, `必须写出运行时配置：${[...writtenFiles.keys()].join(" | ")}`);
  const runtimeConfig = JSON.parse(written.data);
  assert.equal(runtimeConfig.default_agent, "media-agent", "身份必须原样继承静态件");
  assert.deepEqual(runtimeConfig.mcp.canvas.command, [DEV_BACKEND_EXE, "--mcp"]);
  assert.equal(
    runtimeConfig.mcp.canvas.environment.STARDUST_CANVAS_BASE_URL,
    `http://127.0.0.1:${BACKEND_PORT}`,
    "MCP 基址必须是本次网关的最终地址",
  );
  assert.equal(runtimeConfig.mcp.canvas.enabled, true);
  assert.equal(runtimeConfig.mcp.canvas.timeout, 3600000);
  // 首启时 dataDir 可能还不存在：写文件前必须先建目录（recursive）。
  assert.ok(
    mkdirCalls.some(
      (call) => call.directory === path.dirname(expectedRuntimeConfigPath),
    ),
    "写运行时配置前必须确保目录存在",
  );
  assert.equal("STARDUST_OPENCODE_CONFIG" in opencodeEnv, false, "调试逃生门只给父进程用，不许进子进程");

  // 后端 env：URL 赶在 spawn 之前注入。
  assert.equal(
    spawnCalls[0].options.env.OPENCODE_URL,
    `http://127.0.0.1:${OPENCODE_PORT}`,
  );

  // 健康探测带 Basic 认证（凭据与子进程 env 同源）。
  const healthProbe = fetchCalls.find((call) => call.url.endsWith(OPENCODE_HEALTH_PATH));
  assert.ok(healthProbe, "必须探测 /global/health");
  const expectedToken = Buffer.from(
    `${opencodeEnv.OPENCODE_SERVER_USERNAME}:${opencodeEnv.OPENCODE_SERVER_PASSWORD}`,
  ).toString("base64");
  assert.equal(healthProbe.options.headers.Authorization, `Basic ${expectedToken}`);

  // 告知网关：POST + 体 {url, username, password}，端口/凭据与 spawn 一致。
  const notifications = notifyCalls(fetchCalls);
  assert.equal(notifications.length, 1, fetchCalls.map((call) => call.url));
  const notify = notifications[0];
  assert.equal(notify.url, `http://127.0.0.1:${BACKEND_PORT}${NOTIFY_PATH}`);
  assert.equal(notify.options.method, "POST");
  assert.equal(notify.options.headers["Content-Type"], "application/json");
  const body = JSON.parse(notify.options.body);
  assert.deepEqual(body, {
    url: `http://127.0.0.1:${OPENCODE_PORT}`,
    username: opencodeEnv.OPENCODE_SERVER_USERNAME,
    password: opencodeEnv.OPENCODE_SERVER_PASSWORD,
  });

  // 界面照常加载后端地址。
  assert.equal(fakes.windows[0].webContents.loaded[0], `http://127.0.0.1:${BACKEND_PORT}/`);
});

// ══════════════════════════════════════════════════════════════════════
// DS-10 后端没就绪 ⇒ 不 spawn 脑
// ══════════════════════════════════════════════════════════════════════

test("后端没就绪：不 spawn 脑（后端起不来就不留孤儿）", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const { io, spawnCalls } = makeIo({
    existing,
    children: [backendChild, opencodeChild],
    readinessTimeoutMs: 80,
    fetchImpl: (url) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) {
        return {
          status: 503,
          statusText: "Service Unavailable",
          ok: false,
          headers: { get: () => null },
        };
      }
      if (url.endsWith(OPENCODE_HEALTH_PATH)) {
        return healthyJson();
      }
      return acceptedResponse();
    },
  });

  startApplication(fakes.electronModule, io);
  await settle(200);

  assert.equal(spawnCalls.length, 1, spawnCalls.map((call) => call.execPath));
  assert.equal(spawnCalls[0].execPath, DEV_BACKEND_EXE);
});

// ══════════════════════════════════════════════════════════════════════
// DS-10b 运行时 MCP 配置写失败 ⇒ 不拉脑（fail-closed，但不挡界面）
// ══════════════════════════════════════════════════════════════════════

test("运行时 MCP 配置写失败：不 spawn 脑，界面照常加载", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const { io, spawnCalls } = makeIo({
    existing,
    children: [backendChild, opencodeChild],
    // 模拟 Program Files / 只读盘：目录建不出来。
    writeFileSyncImpl: () => {
      throw Object.assign(new Error("EACCES: permission denied, open 'opencode-runtime.json'"), {
        code: "EACCES",
      });
    },
    fetchImpl: (url, options, context) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) {
        return backendLiveResponse(context.spawnCalls);
      }
      if (url.endsWith(OPENCODE_HEALTH_PATH)) {
        return healthyJson();
      }
      return acceptedResponse();
    },
  });

  startApplication(fakes.electronModule, io);
  await settle(200);

  // Why 硬拒绝而不是"无配置也起"：没有产品配置的 opencode 会回落到内置 build，
  // 模型自称底层产品（P-226 的原始 bug）；宁可聊天窗不可用，也不许身份跑偏。
  assert.equal(spawnCalls.length, 1, spawnCalls.map((call) => call.execPath));
  assert.equal(spawnCalls[0].execPath, DEV_BACKEND_EXE);
  assert.equal(
    fakes.windows[0].webContents.loaded[0],
    `http://127.0.0.1:${BACKEND_PORT}/`,
    "脑的失败不许拦住界面",
  );
});

// ══════════════════════════════════════════════════════════════════════
// DS-11 端口占用
// ══════════════════════════════════════════════════════════════════════

test("端口占用：跳过 4096 用 4097，告知网关也是 4097", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const createServer = makePortServer((port) => (port === OPENCODE_PORT ? "busy" : "ok"));
  const { io, spawnCalls, fetchCalls } = makeIo({
    existing,
    children: [backendChild, opencodeChild],
    createServer,
    fetchImpl: (url, options, context) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) return backendLiveResponse(context.spawnCalls);
      if (url.endsWith(OPENCODE_HEALTH_PATH)) return healthyJson();
      if (url.endsWith(NOTIFY_PATH)) return acceptedResponse();
      throw new Error(`未预期的请求：${url}`);
    },
  });

  startApplication(fakes.electronModule, io);
  await settle(200);

  const opencodeCall = opencodeSpawn(spawnCalls);
  assert.ok(opencodeCall, "必须 spawn 脑");
  assert.equal(opencodeCall.args[4], String(OPENCODE_PORT + 1));
  const notification = notifyCalls(fetchCalls)[0];
  assert.equal(
    JSON.parse(notification.options.body).url,
    `http://127.0.0.1:${OPENCODE_PORT + 1}`,
  );
});

// ══════════════════════════════════════════════════════════════════════
// DS-14 脑就绪后退出：不自动重启
// ══════════════════════════════════════════════════════════════════════

test("脑就绪后退出：记 error（code/signal）、不自动重启", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const { io, spawnCalls } = makeIo({
    existing,
    children: [backendChild, opencodeChild],
    fetchImpl: (url, options, context) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) return backendLiveResponse(context.spawnCalls);
      if (url.endsWith(OPENCODE_HEALTH_PATH)) return healthyJson();
      if (url.endsWith(NOTIFY_PATH)) return acceptedResponse();
      throw new Error(`未预期的请求：${url}`);
    },
  });

  const captured = [];
  const originalError = console.error;
  console.error = (...args) => {
    captured.push(args.map((value) => String(value)).join(" "));
  };
  try {
    startApplication(fakes.electronModule, io);
    await settle(200);
    assert.equal(spawnCalls.length, 2, "前置：脑已拉起");

    opencodeChild.emit("exit", 0, null);
    await settle(80);
  } finally {
    console.error = originalError;
  }

  assert.equal(spawnCalls.length, 2, "脑退出后不许自动重启（本包刻意不建）");
  const joined = captured.join("\n");
  assert.match(joined, /opencode 退出 code=0 signal=null spawnError=/, joined);
});

// ══════════════════════════════════════════════════════════════════════
// DS-13 就绪失败不留活进程（契约 §4；实现已按契约处理）
// ══════════════════════════════════════════════════════════════════════

test("脑未就绪（超时）：不得留下仍存活的子进程", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const { io, spawnCalls, execFileCalls } = makeIo({
    existing,
    children: [backendChild, opencodeChild],
    opencodeReadinessTimeoutMs: 60,
    fetchImpl: (url, options, context) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) return backendLiveResponse(context.spawnCalls);
      if (url.endsWith(OPENCODE_HEALTH_PATH)) {
        return {
          status: 503,
          statusText: "Service Unavailable",
          ok: false,
          headers: { get: () => null },
        };
      }
      if (url.endsWith(NOTIFY_PATH)) return acceptedResponse();
      throw new Error(`未预期的请求：${url}`);
    },
  });

  startApplication(fakes.electronModule, io);
  await settle(400);

  assert.equal(spawnCalls.length, 2, "前置：脑确实被拉起过");
  const killed =
    opencodeChild.killCalls.length > 0 ||
    execFileCalls.some((call) => call.args[1] === String(OPENCODE_PID));
  assert.equal(
    killed,
    true,
    "脑就绪失败后仍留着活着的子进程（契约 DS-13：无孤儿）",
  );
});

// ══════════════════════════════════════════════════════════════════════
// DS-15 before-quit
// ══════════════════════════════════════════════════════════════════════

test("before-quit：先停脑再停后端，最后 quit；二次进入不再杀", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const opencodeChild = makeFakeChild({ pid: OPENCODE_PID });
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const { io, execFileCalls } = makeIo({
    existing,
    children: [backendChild, opencodeChild],
    fetchImpl: (url, options, context) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) return backendLiveResponse(context.spawnCalls);
      if (url.endsWith(OPENCODE_HEALTH_PATH)) return healthyJson();
      if (url.endsWith(NOTIFY_PATH)) return acceptedResponse();
      throw new Error(`未预期的请求：${url}`);
    },
  });

  startApplication(fakes.electronModule, io);
  await settle(200);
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
    [String(OPENCODE_PID), String(BACKEND_PID)],
    "退出顺序必须是先停脑、再停后端",
  );
  assert.equal(fakes.app.quitCalls, 1);

  // 幂等：二次 before-quit 两个进程都已标停 ⇒ 不再杀、不再 quit。
  fakes.app.emit("before-quit", { preventDefault() {} });
  await settle(50);
  assert.equal(execFileCalls.length, 2, "二次 before-quit 不许重复杀");
  assert.equal(fakes.app.quitCalls, 1);
});

// ══════════════════════════════════════════════════════════════════════
// P-226 Stage 1 产品 agent 配置：路径解析 / 装载校验 / fail-closed
// ══════════════════════════════════════════════════════════════════════

test("产品配置路径：打包态 <resources>/opencode/assistant.json，开发态仓库内", () => {
  const packaged = resolveOpenCodeConfigPath({
    isPackaged: true,
    resourcesPath: "C:\\app\\resources",
    desktopDir: DESKTOP_DIR,
    env: {},
  });
  assert.equal(packaged, path.join("C:\\app\\resources", "opencode", "assistant.json"));

  const dev = resolveOpenCodeConfigPath({
    isPackaged: false,
    resourcesPath: "C:\\app\\resources",
    desktopDir: DESKTOP_DIR,
    env: {},
  });
  assert.equal(dev, DEV_OPENCODE_CONFIG);
});

test("产品配置路径：STARDUST_OPENCODE_CONFIG 独占覆盖，空值回落到默认布局", () => {
  const override = path.join("D:", "debug", "assistant.json");
  for (const isPackaged of [false, true]) {
    const resolved = resolveOpenCodeConfigPath({
      isPackaged,
      resourcesPath: "C:\\app\\resources",
      desktopDir: DESKTOP_DIR,
      env: { STARDUST_OPENCODE_CONFIG: override },
    });
    assert.equal(
      resolved,
      override,
      "覆盖项独占：指定文件缺失时必须失败，不许静默回落到默认配置",
    );
  }

  for (const blank of ["", "   "]) {
    const resolved = resolveOpenCodeConfigPath({
      isPackaged: false,
      resourcesPath: "C:\\app\\resources",
      desktopDir: DESKTOP_DIR,
      env: { STARDUST_OPENCODE_CONFIG: blank },
    });
    assert.equal(resolved, DEV_OPENCODE_CONFIG);
  }

  // 相对路径必须转绝对：脑子进程不继承本进程 cwd，相对路径会读不到。
  const relativeOverride = path.join("debug", "assistant.json");
  const resolvedRelative = resolveOpenCodeConfigPath({
    isPackaged: false,
    resourcesPath: "C:\\app\\resources",
    desktopDir: DESKTOP_DIR,
    env: { STARDUST_OPENCODE_CONFIG: relativeOverride },
  });
  assert.equal(resolvedRelative, path.resolve(relativeOverride));
});

test("产品配置装载：可读且 default_agent 指向 primary agent 才通过", () => {
  const result = loadOpenCodeConfig(DEV_OPENCODE_CONFIG);
  assert.equal(result.ok, true, JSON.stringify(result));
  assert.equal(result.config.default_agent, "media-agent");
});

test("产品配置装载：缺失/坏 JSON/缺关键键/非 primary → fail-closed（带种类与人话）", () => {
  const missing = loadOpenCodeConfig(
    path.join(DESKTOP_DIR, "..", "opencode", "definitely-missing-p226.json"),
  );
  assert.equal(missing.ok, false);
  assert.equal(missing.kind, "config-unreadable");

  const invalidJson = loadOpenCodeConfig("C:\\cfg\\assistant.json", () => "{ not json");
  assert.equal(invalidJson.ok, false);
  assert.equal(invalidJson.kind, "config-invalid-json");

  const invalidShape = loadOpenCodeConfig("C:\\cfg\\assistant.json", () => "{}");
  assert.equal(invalidShape.ok, false);
  assert.equal(invalidShape.kind, "config-invalid-shape");

  const invalidAgent = loadOpenCodeConfig(
    "C:\\cfg\\assistant.json",
    () => JSON.stringify({ default_agent: "media-agent", agent: { "media-agent": { mode: "subagent" } } }),
  );
  assert.equal(invalidAgent.ok, false);
  assert.equal(invalidAgent.kind, "config-agent-invalid");

  for (const result of [missing, invalidJson, invalidShape, invalidAgent]) {
    assert.equal(typeof result.message, "string");
    assert.ok(result.message.length > 0, "失败必须带可日志的说明");
  }
});

test("产品配置缺失：不 spawn 脑（fail-closed），日志点名配置路径", async () => {
  const fakes = makeFakeElectron();
  const backendChild = makeFakeChild({ pid: BACKEND_PID });
  const missingConfig = path.join(
    DESKTOP_DIR,
    "..",
    "opencode",
    "definitely-missing-p226.json",
  );
  const existing = new Set([
    path.join(WEB_DIST_DIR, "index.html"),
    DEV_BACKEND_EXE,
    DEV_OPENCODE_EXE,
  ]);
  const { io, spawnCalls } = makeIo({
    existing,
    children: [backendChild],
    env: {
      LOCALAPPDATA: "C:\\Users\\tester\\AppData\\Local",
      STARDUST_OPENCODE_CONFIG: missingConfig,
    },
    fetchImpl: (url, options, context) => {
      if (url.endsWith(HEALTH_LIVE_PATH)) return backendLiveResponse(context.spawnCalls);
      if (url.endsWith(NOTIFY_PATH)) return acceptedResponse();
      throw new Error(`未预期的请求：${url}`);
    },
  });

  const captured = [];
  const originalError = console.error;
  console.error = (...args) => {
    captured.push(args.map((value) => String(value)).join(" "));
  };
  try {
    startApplication(fakes.electronModule, io);
    await settle(200);
  } finally {
    console.error = originalError;
  }

  assert.equal(spawnCalls.length, 1, "配置缺失时只许 spawn 后端，不许把脑拉起来回落到 build");
  const joined = captured.join("\n");
  assert.match(joined, /产品 agent 配置不可用/, joined);
  assert.match(joined, /definitely-missing-p226/, joined);
});
