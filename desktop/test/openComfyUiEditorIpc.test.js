"use strict";

/**
 * P-465 打开 ComfyUI 编辑器的系统浏览器 IPC（node:test，零依赖，假 electron 注入）。
 *
 * 现场：壳里 `webContents.setWindowOpenHandler` 对新窗口一律 deny（`main.js`
 * `createMainWindow`），页面原先「先开 about:blank 再 location.replace」的写法在
 * Electron 里拿到的就是 null ⇒ 上屏「浏览器拦住了新窗口」。
 *
 * 这一条桥的契约：
 *   1. 注册：一条频道 `stardust:open-comfyui-editor`；重复注册不抛、返回 false；
 *      缺 `ipcMain` / `shell` 时返回 false 并告警（页面保留裸链兜底）。
 *   2. 发送方校验：只服务主窗口；非主窗口/无主窗口/已销毁 → 抛稳定错误
 *      `打开 ComfyUI 编辑器失败`，且**不调用** `shell.openExternal`。
 *   3. 地址白名单：只放行 **http(s) ＋ 回环主机 ＋ 根路径**（与后端
 *      `comfyui_editor.safe_loopback_url` 的输出同形）；`file:` / `javascript:` /
 *      外站 / userinfo / 子路径 / query / hash 一律拒绝且记日志。
 *   4. 成功：把地址原样交给 `shell.openExternal`，返回 true。
 *   5. `shell.openExternal` 失败：记日志、返回 false（不静默；页面据此给可点裸链）。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");

const {
  OPEN_COMFYUI_EDITOR_CHANNEL,
  isAllowedComfyUiEditorUrl,
  registerOpenComfyUiEditorIpc,
} = require("../main.js");

const EXPECTED_CHANNEL = "stardust:open-comfyui-editor";
const EXPECTED_FAILURE_MESSAGE = "打开 ComfyUI 编辑器失败";
const LOOPBACK_URL = "http://127.0.0.1:18188";

/**
 * e1 复核（P-465）点名要的**四条绕过字面量**：必须逐字进自动化拒绝表
 * （此前只有手工实测 false，缺回归牙）。语义分别是：
 *   1. userinfo 仿冒——`127.0.0.1` 只是用户名，真实主机是 `evil.com`；
 *   2. 子域仿冒——`localhost` 只是前缀，真实主机是 `localhost.evil.com`；
 *   3. 回环主机但带子路径——后端只回 `scheme://host[:port]`；
 *   4. 非 http(s) 协议——`file:` 不在白名单里。
 */
const E1_BYPASS_LITERALS = [
  "http://127.0.0.1@evil.com",
  "http://localhost.evil.com",
  "http://127.0.0.1:8080/sub",
  "file:///",
];

// ---------- 假件 ----------

function makeFakeLogger() {
  return {
    errors: [],
    warnings: [],
    error(...args) {
      this.errors.push(args);
    },
    warn(...args) {
      this.warnings.push(args);
    },
  };
}

function makeFakeIpcMain() {
  const handlers = new Map();
  const registrations = [];
  return {
    handlers,
    registrations,
    handle(channel, handler) {
      if (handlers.has(channel)) {
        throw new Error(`Attempted to register a second handler for '${channel}'`);
      }
      handlers.set(channel, handler);
      registrations.push(channel);
    },
  };
}

function makeFakeShell({ error } = {}) {
  const calls = [];
  return {
    calls,
    async openExternal(url) {
      calls.push(url);
      if (error !== undefined) {
        throw error;
      }
    },
  };
}

function makeFakeMainWindow({ destroyed = false } = {}) {
  return {
    webContents: { id: "main-window-web-contents" },
    isDestroyed() {
      return destroyed;
    },
  };
}

function makeHarness({ mainWindow, electronModule, shellError } = {}) {
  const logger = makeFakeLogger();
  const ipcMain = makeFakeIpcMain();
  const shell = makeFakeShell({ error: shellError });
  const window = mainWindow === undefined ? makeFakeMainWindow() : mainWindow;
  const moduleUnderTest = electronModule ?? { ipcMain, shell };
  return {
    logger,
    ipcMain,
    shell,
    window,
    register: () => registerOpenComfyUiEditorIpc(moduleUnderTest, logger, () => window),
    getHandler: () => ipcMain.handlers.get(OPEN_COMFYUI_EDITOR_CHANNEL),
  };
}

function invokeAsMainWindow(handler, window, url) {
  return handler({ sender: window.webContents }, url);
}

/** 逐条断言「拒绝」：纯函数 false ＋ handler 回 false ＋ 不调 shell ＋ 记一条日志。 */
async function assertDeniedLiterals(denied) {
  for (const url of denied) {
    assert.equal(isAllowedComfyUiEditorUrl(url), false, String(url));
    const harness = makeHarness();
    harness.register();
    assert.equal(
      await invokeAsMainWindow(harness.getHandler(), harness.window, url),
      false,
      String(url),
    );
    assert.deepEqual(harness.shell.calls, [], String(url));
    assert.equal(harness.logger.errors.length, 1, String(url));
  }
}

// ---------- 1. 注册 ----------

test("注册：频道正确，一次调用只注册一条 handler", () => {
  const harness = makeHarness();

  assert.equal(harness.register(), true);
  assert.equal(OPEN_COMFYUI_EDITOR_CHANNEL, EXPECTED_CHANNEL);
  assert.deepEqual(harness.ipcMain.registrations, [EXPECTED_CHANNEL]);
  assert.equal(harness.ipcMain.handlers.size, 1);
  assert.equal(harness.logger.errors.length, 0);
});

test("重复注册：第二次返回 false、不抛，旧 handler 不被替换", () => {
  const harness = makeHarness();

  assert.equal(harness.register(), true);
  const firstHandler = harness.getHandler();
  assert.equal(harness.register(), false);
  assert.deepEqual(harness.ipcMain.registrations, [EXPECTED_CHANNEL]);
  assert.equal(harness.getHandler(), firstHandler);
  assert.equal(harness.logger.errors.length, 1);
});

test("缺 ipcMain / shell：返回 false、只告警不抛（页面保留裸链兜底）", () => {
  const logger = makeFakeLogger();

  assert.equal(registerOpenComfyUiEditorIpc({ shell: makeFakeShell() }, logger, () => null), false);
  assert.equal(registerOpenComfyUiEditorIpc({ ipcMain: makeFakeIpcMain() }, logger, () => null), false);
  assert.equal(registerOpenComfyUiEditorIpc({}, logger, () => null), false);
  assert.equal(logger.warnings.length, 3);
  assert.equal(logger.errors.length, 0);
});

test("logger 缺失：注册与失败路径都不因日志崩（可选链兜底）", async () => {
  const window = makeFakeMainWindow();
  const ipcMain = makeFakeIpcMain();
  const shell = makeFakeShell();

  assert.equal(registerOpenComfyUiEditorIpc({}, undefined, () => null), false);
  assert.equal(registerOpenComfyUiEditorIpc({ ipcMain, shell }, undefined, () => window), true);

  await assert.rejects(
    ipcMain.handlers.get(OPEN_COMFYUI_EDITOR_CHANNEL)({ sender: { id: "other" } }, LOOPBACK_URL),
    { message: EXPECTED_FAILURE_MESSAGE },
  );
});

// ---------- 2. 发送方校验 ----------

test("发送方校验：非主窗口发送 → 抛错、不调用 shell、记错误", async () => {
  const harness = makeHarness();
  harness.register();

  await assert.rejects(
    harness.getHandler()({ sender: { id: "other-web-contents" } }, LOOPBACK_URL),
    { message: EXPECTED_FAILURE_MESSAGE },
  );

  assert.deepEqual(harness.shell.calls, []);
  assert.equal(harness.logger.errors.length, 1);
});

test("发送方校验：主窗口不存在 / 已销毁 / 取窗函数缺失 → 抛错且不调用 shell", async () => {
  const scenarios = [
    ["主窗口为 null", null, () => null],
    ["主窗口已销毁", makeFakeMainWindow({ destroyed: true }), null],
    ["取窗函数缺失", makeFakeMainWindow(), "not-a-function"],
  ];

  for (const [name, mainWindow, getMainWindowOverride] of scenarios) {
    const logger = makeFakeLogger();
    const ipcMain = makeFakeIpcMain();
    const shell = makeFakeShell();
    const getMainWindow =
      getMainWindowOverride === null ? () => mainWindow : getMainWindowOverride;

    assert.equal(
      registerOpenComfyUiEditorIpc({ ipcMain, shell }, logger, getMainWindow),
      true,
      name,
    );
    const handler = ipcMain.handlers.get(OPEN_COMFYUI_EDITOR_CHANNEL);
    await assert.rejects(handler({ sender: mainWindow?.webContents }, LOOPBACK_URL), {
      message: EXPECTED_FAILURE_MESSAGE,
    });
    assert.deepEqual(shell.calls, [], name);
    assert.equal(logger.errors.length, 1, name);
  }
});

// ---------- 3. 地址白名单 ----------

test("放行：本机回环 http(s)（127.0.0.1 / localhost / [::1]，可带端口）", async () => {
  const allowed = [
    "http://127.0.0.1:18188",
    "http://127.0.0.1",
    "https://127.0.0.1:18188",
    "http://localhost:8188",
    "https://localhost",
    "http://LOCALHOST:8188",
    "http://[::1]:8188",
  ];

  for (const url of allowed) {
    assert.equal(isAllowedComfyUiEditorUrl(url), true, url);
    const harness = makeHarness();
    harness.register();
    assert.equal(await invokeAsMainWindow(harness.getHandler(), harness.window, url), true, url);
    assert.deepEqual(harness.shell.calls, [url], url);
  }
});

test("拒绝：file:// / javascript: / 外站 / 仿冒回环 / userinfo / 子路径 / query / hash（含 e1 四条绕过字面量）", async () => {
  await assertDeniedLiterals([
    ...E1_BYPASS_LITERALS,
    "file:///C:/Windows/notepad.exe",
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "about:blank",
    "about:config",
    "http://evil.example.com",
    "http://127.0.0.1.evil.com:18188",
    "http://user:pass@127.0.0.1:18188",
    "http://127.0.0.1:18188/admin",
    "http://127.0.0.1:18188/?x=1",
    "http://127.0.0.1:18188/#frag",
    "",
    "   ",
    42,
    null,
    undefined,
    { toString: () => LOOPBACK_URL },
  ]);
});

test("拒绝（e1 复核四条绕过字面量）：userinfo 仿冒 / 子域仿冒 / 子路径 / file:///", async () => {
  // 这四条此前只有手工实测 false；这里逐字点名，防白名单将来被放松。
  await assertDeniedLiterals(E1_BYPASS_LITERALS);
});

test("放行前收敛首尾空白；交给 shell 的是收敛后的地址", async () => {
  const harness = makeHarness();
  harness.register();

  assert.equal(
    await invokeAsMainWindow(harness.getHandler(), harness.window, `  ${LOOPBACK_URL}  `),
    true,
  );
  assert.deepEqual(harness.shell.calls, [LOOPBACK_URL]);
});

// ---------- 4. shell 失败 ----------

test("shell.openExternal 失败：返回 false 并记日志（不静默、不把异常漏给页面）", async () => {
  const harness = makeHarness({ shellError: new Error("no browser") });
  harness.register();

  assert.equal(await invokeAsMainWindow(harness.getHandler(), harness.window, LOOPBACK_URL), false);
  assert.deepEqual(harness.shell.calls, [LOOPBACK_URL]);
  assert.equal(harness.logger.errors.length, 1);
});

test("白名单是纯函数：不依赖 Electron、不抛异常", () => {
  assert.equal(isAllowedComfyUiEditorUrl(LOOPBACK_URL), true);
  assert.doesNotThrow(() => isAllowedComfyUiEditorUrl("::::"));
});
