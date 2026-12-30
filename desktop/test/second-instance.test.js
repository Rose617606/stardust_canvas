"use strict";

/**
 * P-149 红测：二次启动已有实例时，要把已有窗口带到前台并给用户一句反馈。
 *
 * ## 现场（B60 R4，d8 回执＋E 盘 650/651）
 *
 * 应用已在运行时再次启动：已有窗口**不前置到前台**、也**没有任何提示**；
 * 进程数保持 4/1、guard 43→43（单实例锁本身安全，缺的是 UX）。
 *
 * ## 本文件钉的两格
 *
 * 1. **前置动作**：`second-instance` 到达时，已有窗口被 `restore`（最小化时）
 *    → `show` → `focus`。★ HEAD 上这串调用**已经存在**（`focusMainWindow`），
 *    所以这一格是绿；它留在这里是契约，不是红证据。
 * 2. **用户反馈**：同一次事件里必须出现**用户可见**的反馈——渲染端收到一条消息、
 *    或弹一次系统对话框、或任务栏闪烁。HEAD 上三者都没有 ⇒ **红**。
 *
 * ## 口径说明（Why 反馈用"三选一"而不是押某个通道）
 *
 * P-149 的原话只要求"给一句反馈"，没有指定 in-app toast / 系统对话框 / 任务栏
 * 闪烁。测试钉"有没有反馈"，不替产品选实现；实现落地后若选的是"二次进程自己弹
 * 一句再退"，这条用例需要同步改成在无锁分支上断言——到时候由 e1 裁决，不在这
 * 里预判。
 *
 * ## 为什么不真起 Electron
 *
 * 走既有 `desktop/test` 的假件注入法（同 `main.test.js`）：`startApplication`
 * 接受注入的 electronModule 与 io。本文件只比 `main.test.js` 多记三样：
 * `window.show/focus/restore/flashFrame`、`webContents.send`、`dialog.showMessageBox`。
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
const TEST_LOG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-desktop-second-"));
after(() => {
  fs.rmSync(TEST_LOG_DIR, { recursive: true, force: true });
});
const WEB_DIST_DIR = path.resolve(DESKTOP_DIR, "..", "web", "dist");
const DEV_EXE_CANDIDATE = path.join(
  DESKTOP_DIR,
  "..",
  "packaging",
  "out",
  "launcher.dist",
  "canvas-gateway.exe",
);

function makeFakeChild() {
  const child = new EventEmitter();
  child.pid = 4242;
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
    sendCalls: [],
    on() {},
    getURL() {
      return this.loaded.length > 0 ? this.loaded[this.loaded.length - 1] : "";
    },
    async loadURL(url) {
      this.loaded.push(url);
    },
    send(...args) {
      this.sendCalls.push(args);
    },
    setWindowOpenHandler() {},
  };
}

function makeFakeElectron() {
  const windows = [];
  const dialogCalls = { showErrorBox: [], showMessageBox: [] };
  const app = {
    handlers: {},
    quitCalls: 0,
    isPackaged: false,
    paths: {
      appData: "C:\\Users\\tester\\AppData\\Roaming",
      documents: "C:\\Users\\tester\\Documents",
    },
    requestSingleInstanceLock() {
      return true;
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
      this.calls = [];
      this.minimized = false;
      windows.push(this);
    }
    record(method, ...args) {
      this.calls.push({ method, args });
    }
    once() {}
    on() {}
    show() {
      this.record("show");
    }
    focus() {
      this.record("focus");
    }
    restore() {
      this.record("restore");
    }
    flashFrame(flag) {
      this.record("flashFrame", flag);
    }
    isDestroyed() {
      return false;
    }
    isMinimized() {
      return this.minimized;
    }
    static getAllWindows() {
      return windows;
    }
  }

  const protocol = {
    registerSchemesAsPrivileged() {},
    handle() {},
  };

  return {
    electronModule: {
      app,
      BrowserWindow: FakeBrowserWindow,
      dialog: {
        showErrorBox(...args) {
          dialogCalls.showErrorBox.push(args);
        },
        async showMessageBox(...args) {
          dialogCalls.showMessageBox.push(args);
          return { response: 0 };
        },
      },
      net: { fetch: async () => ({ status: 200 }) },
      protocol,
      shell: { openExternal: async () => {} },
    },
    app,
    windows,
    dialogCalls,
  };
}

function makeHealthyIo() {
  const spawnCalls = [];
  return {
    io: {
      env: { LOCALAPPDATA: "C:\\Users\\tester\\AppData\\Local" },
      argv: [],
      platform: "win32",
      resourcesPath: "C:\\app\\resources",
      tempDir: "C:\\Temp",
      logDir: TEST_LOG_DIR,
      existsSync: (filePath) =>
        new Set([path.join(WEB_DIST_DIR, "index.html"), DEV_EXE_CANDIDATE]).has(filePath),
      spawn: (execPath, args, options) => {
        spawnCalls.push({ execPath, args, options });
        return makeFakeChild();
      },
      execFile: async () => {},
      fetch: async () => ({
        status: 200,
        headers: {
          get: (name) =>
            name === "X-Gateway-Nonce" ? spawnCalls[0].options.env.GATEWAY_NONCE : null,
        },
      }),
      createServer: () => {
        const server = new EventEmitter();
        server.listen = () => {
          setImmediate(() => server.emit("listening"));
        };
        server.close = (callback) => {
          if (typeof callback === "function") callback();
        };
        return server;
      },
      readinessTimeoutMs: 200,
      readinessIntervalMs: 5,
    },
    spawnCalls,
  };
}

async function settle(delayMs = 50) {
  for (let i = 0; i < 10; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}

/** 起一个已就绪的实例：窗口已建、后端已连接、事件处理器已注册。 */
async function startReadyApp() {
  const fakes = makeFakeElectron();
  const { io, spawnCalls } = makeHealthyIo();
  startApplication(fakes.electronModule, io);
  await settle();
  assert.equal(spawnCalls.length, 1, "前置：后端应当只 spawn 一次");
  assert.equal(fakes.windows.length, 1, "前置：主窗口应当已建出");
  return fakes;
}

/** 用户可见反馈的现役候选通道（见文件头"口径说明"）。 */
function feedbackSignals(fakes, window) {
  const signals = [];
  if (window.webContents.sendCalls.length > 0) {
    signals.push(`webContents.send x${window.webContents.sendCalls.length}`);
  }
  if (fakes.dialogCalls.showMessageBox.length > 0) {
    signals.push(`dialog.showMessageBox x${fakes.dialogCalls.showMessageBox.length}`);
  }
  const flashCalls = window.calls.filter((call) => call.method === "flashFrame");
  if (flashCalls.length > 0) {
    signals.push(`window.flashFrame x${flashCalls.length}`);
  }
  return signals;
}

test("二次启动：最小化的已有窗口先 restore，再 show + focus", async () => {
  const fakes = await startReadyApp();
  const window = fakes.windows[0];

  // 模拟用户把窗口最小化/藏到后台后再点一次应用图标。
  window.minimized = true;
  window.calls.length = 0;

  fakes.app.emit("second-instance");

  const methods = window.calls.map((call) => call.method);
  assert.ok(methods.includes("restore"), `最小化窗口没有被 restore：${methods.join(" → ")}`);
  assert.ok(methods.includes("show"), `已有窗口没有被 show：${methods.join(" → ")}`);
  assert.ok(methods.includes("focus"), `已有窗口没有被 focus：${methods.join(" → ")}`);
  assert.ok(
    methods.indexOf("restore") < methods.indexOf("show"),
    `顺序应为 restore → show：${methods.join(" → ")}`,
  );
  assert.ok(
    methods.indexOf("show") < methods.lastIndexOf("focus"),
    `顺序应为 show → focus：${methods.join(" → ")}`,
  );
});

test("二次启动：必须给用户一句可见反馈（当前三通道全无 ⇒ 红）", async () => {
  const fakes = await startReadyApp();
  const window = fakes.windows[0];

  const before = feedbackSignals(fakes, window);
  fakes.app.emit("second-instance");
  const after = feedbackSignals(fakes, window);

  assert.ok(
    after.length > before.length,
    "二次启动没有任何用户可见反馈：渲染端没收到消息、没弹系统对话框、任务栏也没闪。" +
      `事件前=[${before.join(" | ")}] 事件后=[${after.join(" | ")}]` +
      "（P-149：二次启动激活已有窗口并给一句反馈）",
  );
});

test("二次启动：窗口已在前台时也不许把窗口弄丢（show/focus 仍要发生）", async () => {
  const fakes = await startReadyApp();
  const window = fakes.windows[0];

  window.minimized = false;
  window.calls.length = 0;
  fakes.app.emit("second-instance");

  const methods = window.calls.map((call) => call.method);
  assert.ok(methods.includes("show"), methods.join(" → "));
  assert.ok(methods.includes("focus"), methods.join(" → "));
  assert.equal(methods.includes("restore"), false, "未最小化时不该调用 restore");
});
