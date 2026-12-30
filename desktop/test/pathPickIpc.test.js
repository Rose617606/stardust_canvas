"use strict";

/**
 * P-140b 路径点选 IPC 的接线测试（node:test，零依赖，假 electron 注入）。
 *
 * 直接调用 `main.js` 导出的 `registerPathPickIpc` / `registerPathSaveIpc`，注入假
 * `ipcMain` / `dialog` / 取窗函数——不真起 Electron（`main.js` 末尾用
 * `process.versions.electron` 守门，`node --test` 下不会执行 `startApplication()`）。
 *
 * 钉住的契约：
 *   目录档 `stardust:pick-directory`
 *   1. 注册：一次调用只注册一条；重复注册不抛、返回 false；缺 `ipcMain` / `dialog`
 *      时返回 false 并告警（页面有原生 input 回退，不能连累启动）。
 *   2. 发送方校验：非主窗口发送、主窗口不存在、主窗口已销毁、取窗函数缺失 →
 *      **抛稳定错误 `目录选择失败`**（0.2.0 起不再回 null——null 已表示"用户取消"，
 *      混用会让故障静默），且**不打开**系统对话框（系统能力不外借）。
 *   3. 成功：把用户亲手选中的第一条绝对路径原样交回（含中文与空格，不做任何加工）；
 *      对话框以**主窗口为父窗口**打开（系统级模态，框一定在主窗口前面）。
 *   4. 取消：`canceled === true` → null，且不算错误（用户主动取消是正常结果）。
 *   5. 空回执（空表 / 空串 / 纯空白 / 非字符串 / 无 filePaths）→ 抛稳定错误并记日志。
 *   6. 对话框抛错 → 转成同一稳定错误并记日志（原始错误进日志，不静默、不漏给 renderer）。
 *
 *   保存档 `stardust:pick-save-file`（P-140b 新增）
 *   7. 与目录档**分频道**：保存框选的是"要新建的 .zip 文件"，目录框选的是"已存在的目录"。
 *   8. 成功：返回目标绝对路径；没写扩展名时补 `.zip`；主进程固定标题/默认文件名/过滤器，
 *      renderer 不传初始目录或过滤器。
 *   9. 取消 → null；空/非串回执 → 抛稳定错误 `保存对话框失败`；对话框抛错同上。
 *  10. 发送方校验与目录档同口径（非主窗口 → 抛错、不打开对话框、记日志）。
 *
 * ★ renderer 侧口径（`path-pick-button.tsx`）：null=取消、非字符串=可见提示、catch=可见提示。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");

const {
  PICK_DIRECTORY_CHANNEL,
  PICK_SAVE_FILE_CHANNEL,
  buildDefaultArchiveFileName,
  ensureArchiveSavePath,
  registerPathPickIpc,
  registerPathSaveIpc,
} = require("../main.js");

/** 与 `main.js` 内的稳定消息常量同值（未导出，故在此钉住）。 */
const EXPECTED_DIRECTORY_FAILURE_MESSAGE = "目录选择失败";
const EXPECTED_SAVE_FAILURE_MESSAGE = "保存对话框失败";
const EXPECTED_DIRECTORY_CHANNEL = "stardust:pick-directory";
const EXPECTED_SAVE_CHANNEL = "stardust:pick-save-file";
const EXPECTED_DIRECTORY_OPTIONS = { title: "选择文件夹", properties: ["openDirectory"] };
const EXPECTED_SAVE_TITLE = "导出项目归档";
const EXPECTED_SAVE_FILTER_NAME = "Zip 归档";
const EXPECTED_SAVE_DEFAULT_NAME_PATTERN = /^Stardust-项目归档-\d{8}-\d{6}\.zip$/;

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

/**
 * 假 ipcMain：按 Electron 语义在**重复注册同一频道时抛错**，
 * 用来验证两个注册器的 try/catch 兜底确实生效。
 */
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

function makeFakeMainWindow({ destroyed = false } = {}) {
  return {
    webContents: { id: "main-window-web-contents" },
    isDestroyed() {
      return destroyed;
    },
  };
}

function makeFakeDialog({ openResult, openError, saveResult, saveError } = {}) {
  const openCalls = [];
  const saveCalls = [];
  return {
    openCalls,
    saveCalls,
    async showOpenDialog(...args) {
      openCalls.push(args);
      if (openError !== undefined) {
        throw openError;
      }
      return openResult;
    },
    async showSaveDialog(...args) {
      saveCalls.push(args);
      if (saveError !== undefined) {
        throw saveError;
      }
      return saveResult;
    },
  };
}

/**
 * 一套假件 + 注册动作。
 * `mainWindow` 传 `undefined` 表示「没有主窗口」；`electronModule` 可整块替换以测缺件分支。
 */
function makeHarness({ dialogResult, dialogError, mainWindow, electronModule } = {}) {
  const logger = makeFakeLogger();
  const ipcMain = makeFakeIpcMain();
  const dialog = makeFakeDialog({ openResult: dialogResult, openError: dialogError });
  const window = mainWindow === undefined ? makeFakeMainWindow() : mainWindow;
  const moduleUnderTest = electronModule ?? { ipcMain, dialog };
  return {
    logger,
    ipcMain,
    dialog,
    window,
    register: () => registerPathPickIpc(moduleUnderTest, logger, () => window),
    getHandler: () => ipcMain.handlers.get(PICK_DIRECTORY_CHANNEL),
  };
}

function makeSaveHarness({ dialogResult, dialogError, mainWindow, electronModule } = {}) {
  const logger = makeFakeLogger();
  const ipcMain = makeFakeIpcMain();
  const dialog = makeFakeDialog({ saveResult: dialogResult, saveError: dialogError });
  const window = mainWindow === undefined ? makeFakeMainWindow() : mainWindow;
  const moduleUnderTest = electronModule ?? { ipcMain, dialog };
  return {
    logger,
    ipcMain,
    dialog,
    window,
    register: () => registerPathSaveIpc(moduleUnderTest, logger, () => window),
    getHandler: () => ipcMain.handlers.get(PICK_SAVE_FILE_CHANNEL),
  };
}

/** 以主窗口身份调用已注册的 handler。 */
function invokeAsMainWindow(handler, window) {
  return handler({ sender: window.webContents });
}

// ══════════════════════════════════════════════════════════════════════
// 目录档：stardust:pick-directory
// ══════════════════════════════════════════════════════════════════════

// ---------- 1. 注册 ----------

test("目录档注册：频道正确，且一次调用只注册一条 handler", () => {
  const harness = makeHarness();

  assert.equal(harness.register(), true);
  assert.equal(PICK_DIRECTORY_CHANNEL, EXPECTED_DIRECTORY_CHANNEL);
  assert.deepEqual(harness.ipcMain.registrations, [EXPECTED_DIRECTORY_CHANNEL]);
  assert.equal(harness.ipcMain.handlers.size, 1);
  assert.equal(harness.logger.errors.length, 0);
});

test("目录档重复注册：第二次返回 false、不抛，旧 handler 不被替换，日志有记录", () => {
  const harness = makeHarness();

  assert.equal(harness.register(), true);
  const firstHandler = harness.getHandler();

  assert.equal(harness.register(), false);
  assert.deepEqual(harness.ipcMain.registrations, [EXPECTED_DIRECTORY_CHANNEL]);
  assert.equal(harness.getHandler(), firstHandler);
  assert.equal(harness.logger.errors.length, 1);
});

test("目录档 logger 缺失：注册与失败路径都不因日志崩掉（可选链兜底）", async () => {
  const window = makeFakeMainWindow();
  const ipcMain = makeFakeIpcMain();
  const dialog = makeFakeDialog({ openResult: { canceled: false, filePaths: [""] } });

  assert.equal(registerPathPickIpc({}, undefined, () => null), false);
  assert.equal(registerPathPickIpc({ ipcMain, dialog }, undefined, () => window), true);

  await assert.rejects(
    ipcMain.handlers.get(PICK_DIRECTORY_CHANNEL)({ sender: window.webContents }),
    { message: EXPECTED_DIRECTORY_FAILURE_MESSAGE },
  );
});

test("目录档缺 ipcMain / dialog：返回 false、只告警不抛（页面保留原生 input 回退）", () => {
  const logger = makeFakeLogger();
  const dialog = makeFakeDialog({ openResult: { canceled: true } });

  assert.equal(registerPathPickIpc({ dialog }, logger, () => null), false);
  assert.equal(registerPathPickIpc({ ipcMain: makeFakeIpcMain() }, logger, () => null), false);
  assert.equal(registerPathPickIpc({}, logger, () => null), false);
  assert.equal(logger.warnings.length, 3);
  assert.equal(logger.errors.length, 0);
});

// ---------- 2. 发送方校验 ----------

test("目录档发送方校验：非主窗口发送 → 抛「目录选择失败」、不打开对话框、记错误", async () => {
  const harness = makeHarness({ dialogResult: { canceled: false, filePaths: ["D:\\x"] } });
  harness.register();

  await assert.rejects(
    harness.getHandler()({ sender: { id: "other-web-contents" } }),
    { message: EXPECTED_DIRECTORY_FAILURE_MESSAGE },
  );

  assert.equal(harness.dialog.openCalls.length, 0);
  assert.equal(harness.logger.errors.length, 1);
});

test("目录档发送方校验：主窗口不存在 / 已销毁 / 取窗函数缺失 → 抛错且不打开对话框", async () => {
  const scenarios = [
    {
      name: "主窗口为 null",
      mainWindow: null,
      getMainWindow: () => null,
    },
    {
      name: "主窗口已销毁",
      mainWindow: makeFakeMainWindow({ destroyed: true }),
      getMainWindow: null, // 下面按 mainWindow 自动取
    },
    {
      name: "取窗函数缺失",
      mainWindow: makeFakeMainWindow(),
      getMainWindow: "not-a-function",
    },
  ];

  for (const scenario of scenarios) {
    const logger = makeFakeLogger();
    const ipcMain = makeFakeIpcMain();
    const dialog = makeFakeDialog({
      openResult: { canceled: false, filePaths: ["D:\\x"] },
    });
    const getMainWindow =
      scenario.getMainWindow === null ? () => scenario.mainWindow : scenario.getMainWindow;

    assert.equal(registerPathPickIpc({ ipcMain, dialog }, logger, getMainWindow), true);
    const handler = ipcMain.handlers.get(PICK_DIRECTORY_CHANNEL);
    const sender = scenario.mainWindow?.webContents ?? { id: "any" };

    await assert.rejects(
      handler({ sender }),
      { message: EXPECTED_DIRECTORY_FAILURE_MESSAGE },
      scenario.name,
    );
    assert.equal(dialog.openCalls.length, 0, scenario.name);
    assert.equal(logger.errors.length, 1, scenario.name);
  }
});

// ---------- 3. 成功 ----------

test("目录档成功：原样返回用户选中的绝对路径（中文与空格不加工），并以主窗口为父窗口只要求目录框", async () => {
  const selected = "D:\\我的 视频\\素材";
  const harness = makeHarness({ dialogResult: { canceled: false, filePaths: [selected] } });
  harness.register();

  const result = await invokeAsMainWindow(harness.getHandler(), harness.window);

  assert.equal(result, selected);
  assert.equal(harness.dialog.openCalls.length, 1);
  const [parentWindow, options] = harness.dialog.openCalls[0];
  assert.equal(parentWindow, harness.window, "对话框必须以主窗口为父窗口（系统级模态）");
  assert.deepEqual(options, EXPECTED_DIRECTORY_OPTIONS);
  assert.equal(harness.logger.errors.length, 0);
});

test("目录档成功：多路径回执只交回第一条", async () => {
  const harness = makeHarness({
    dialogResult: { canceled: false, filePaths: ["D:\\first", "D:\\second"] },
  });
  harness.register();

  const result = await invokeAsMainWindow(harness.getHandler(), harness.window);

  assert.equal(result, "D:\\first");
});

// ---------- 4. 取消 ----------

test("目录档取消：canceled === true → null，且不记错误（取消是正常结果）", async () => {
  const harness = makeHarness({ dialogResult: { canceled: true } });
  harness.register();

  const result = await invokeAsMainWindow(harness.getHandler(), harness.window);

  assert.equal(result, null);
  assert.equal(harness.dialog.openCalls.length, 1);
  assert.equal(harness.logger.errors.length, 0);
});

// ---------- 5. 空 / 非法回执 ----------

test("目录档空回执：空表 / 空串 / 纯空白 / 非字符串 / 无 filePaths → 抛可见失败错误并记日志", async () => {
  const invalidResults = [
    { name: "空表", value: { canceled: false, filePaths: [] } },
    { name: "空串", value: { canceled: false, filePaths: [""] } },
    { name: "纯空白", value: { canceled: false, filePaths: ["   "] } },
    { name: "非字符串", value: { canceled: false, filePaths: [123] } },
    { name: "无 filePaths", value: { canceled: false } },
    { name: "无回执", value: undefined },
  ];

  for (const { name, value } of invalidResults) {
    const harness = makeHarness({ dialogResult: value });
    harness.register();

    await assert.rejects(
      invokeAsMainWindow(harness.getHandler(), harness.window),
      (error) => {
        assert.equal(error instanceof Error, true, name);
        assert.equal(error.message, EXPECTED_DIRECTORY_FAILURE_MESSAGE, name);
        return true;
      },
      name,
    );
    assert.equal(harness.logger.errors.length, 1, name);
  }
});

// ---------- 6. 对话框异常 ----------

test("目录档对话框抛错：转成稳定失败错误交给 renderer，原始错误进日志（不静默）", async () => {
  const dialogFailure = new Error("dialog exploded");
  const harness = makeHarness({ dialogError: dialogFailure });
  harness.register();

  await assert.rejects(
    invokeAsMainWindow(harness.getHandler(), harness.window),
    (error) => {
      assert.equal(error instanceof Error, true);
      // renderer 只认稳定消息；原始失败细节留在主进程日志里。
      assert.equal(error.message, EXPECTED_DIRECTORY_FAILURE_MESSAGE);
      assert.notEqual(error, dialogFailure);
      return true;
    },
  );

  assert.equal(harness.logger.errors.length, 1);
  assert.equal(harness.logger.errors[0][1], dialogFailure);
});

// ══════════════════════════════════════════════════════════════════════
// 保存档：stardust:pick-save-file（P-140b 新增）
// ══════════════════════════════════════════════════════════════════════

// ---------- 7. 注册 ----------

test("保存档注册：频道与目录档分开，且一次调用只注册一条 handler", () => {
  const harness = makeSaveHarness();

  assert.equal(harness.register(), true);
  assert.equal(PICK_SAVE_FILE_CHANNEL, EXPECTED_SAVE_CHANNEL);
  assert.notEqual(PICK_SAVE_FILE_CHANNEL, PICK_DIRECTORY_CHANNEL);
  assert.deepEqual(harness.ipcMain.registrations, [EXPECTED_SAVE_CHANNEL]);
  assert.equal(harness.ipcMain.handlers.size, 1);
  assert.equal(harness.logger.errors.length, 0);
});

test("保存档重复注册：第二次返回 false、不抛，旧 handler 不被替换，日志有记录", () => {
  const harness = makeSaveHarness();

  assert.equal(harness.register(), true);
  const firstHandler = harness.getHandler();

  assert.equal(harness.register(), false);
  assert.deepEqual(harness.ipcMain.registrations, [EXPECTED_SAVE_CHANNEL]);
  assert.equal(harness.getHandler(), firstHandler);
  assert.equal(harness.logger.errors.length, 1);
});

test("保存档缺 ipcMain / dialog：返回 false、只告警不抛（页面保留手填入口）", () => {
  const logger = makeFakeLogger();
  const dialog = makeFakeDialog({ saveResult: { canceled: true } });

  assert.equal(registerPathSaveIpc({ dialog }, logger, () => null), false);
  assert.equal(registerPathSaveIpc({ ipcMain: makeFakeIpcMain() }, logger, () => null), false);
  assert.equal(registerPathSaveIpc({}, logger, () => null), false);
  assert.equal(logger.warnings.length, 3);
  assert.equal(logger.errors.length, 0);
});

// ---------- 8. 发送方校验 ----------

test("保存档发送方校验：非主窗口发送 → 抛「保存对话框失败」、不打开对话框、记错误", async () => {
  const harness = makeSaveHarness({ dialogResult: { canceled: false, filePath: "D:\\x.zip" } });
  harness.register();

  await assert.rejects(
    harness.getHandler()({ sender: { id: "other-web-contents" } }),
    { message: EXPECTED_SAVE_FAILURE_MESSAGE },
  );

  assert.equal(harness.dialog.saveCalls.length, 0);
  assert.equal(harness.logger.errors.length, 1);
});

test("保存档发送方校验：主窗口不存在 / 已销毁 / 取窗函数缺失 → 抛错且不打开对话框", async () => {
  const scenarios = [
    { name: "主窗口为 null", mainWindow: null, getMainWindow: () => null },
    {
      name: "主窗口已销毁",
      mainWindow: makeFakeMainWindow({ destroyed: true }),
      getMainWindow: null,
    },
    {
      name: "取窗函数缺失",
      mainWindow: makeFakeMainWindow(),
      getMainWindow: "not-a-function",
    },
  ];

  for (const scenario of scenarios) {
    const logger = makeFakeLogger();
    const ipcMain = makeFakeIpcMain();
    const dialog = makeFakeDialog({ saveResult: { canceled: false, filePath: "D:\\x.zip" } });
    const getMainWindow =
      scenario.getMainWindow === null ? () => scenario.mainWindow : scenario.getMainWindow;

    assert.equal(registerPathSaveIpc({ ipcMain, dialog }, logger, getMainWindow), true);
    const handler = ipcMain.handlers.get(PICK_SAVE_FILE_CHANNEL);
    const sender = scenario.mainWindow?.webContents ?? { id: "any" };

    await assert.rejects(
      handler({ sender }),
      { message: EXPECTED_SAVE_FAILURE_MESSAGE },
      scenario.name,
    );
    assert.equal(dialog.saveCalls.length, 0, scenario.name);
    assert.equal(logger.errors.length, 1, scenario.name);
  }
});

// ---------- 9. 成功 ----------

test("保存档成功：返回目标绝对路径；以主窗口为父窗口，标题/默认名/过滤器由主进程固定", async () => {
  const selected = "D:\\我的 备份\\项目.zip";
  const harness = makeSaveHarness({
    dialogResult: { canceled: false, filePath: selected },
  });
  harness.register();

  const result = await invokeAsMainWindow(harness.getHandler(), harness.window);

  assert.equal(result, selected);
  assert.equal(harness.dialog.saveCalls.length, 1);
  const [parentWindow, options] = harness.dialog.saveCalls[0];
  assert.equal(parentWindow, harness.window, "对话框必须以主窗口为父窗口（系统级模态）");
  assert.equal(options.title, EXPECTED_SAVE_TITLE);
  assert.match(options.defaultPath, EXPECTED_SAVE_DEFAULT_NAME_PATTERN);
  assert.deepEqual(options.filters, [
    { name: EXPECTED_SAVE_FILTER_NAME, extensions: ["zip"] },
  ]);
  assert.equal(harness.logger.errors.length, 0);
});

test("保存档成功：没写扩展名就补 .zip；大写 .ZIP 原样保留（不改用户输入）", async () => {
  const cases = [
    { input: "D:\\out\\proj", expected: "D:\\out\\proj.zip" },
    { input: "D:\\out\\proj.ZIP", expected: "D:\\out\\proj.ZIP" },
  ];

  for (const { input, expected } of cases) {
    const harness = makeSaveHarness({
      dialogResult: { canceled: false, filePath: input },
    });
    harness.register();

    const result = await invokeAsMainWindow(harness.getHandler(), harness.window);
    assert.equal(result, expected, input);
  }
});

// ---------- 10. 取消 / 非法回执 / 异常 ----------

test("保存档取消：canceled === true → null，且不记错误（取消是正常结果）", async () => {
  const harness = makeSaveHarness({ dialogResult: { canceled: true } });
  harness.register();

  const result = await invokeAsMainWindow(harness.getHandler(), harness.window);

  assert.equal(result, null);
  assert.equal(harness.dialog.saveCalls.length, 1);
  assert.equal(harness.logger.errors.length, 0);
});

test("保存档非法回执：无回执 / 空路径 / 非字符串 / 无 filePath → 抛「保存对话框失败」并记日志", async () => {
  const invalidResults = [
    { name: "无回执", value: undefined },
    { name: "空路径", value: { canceled: false, filePath: "" } },
    { name: "纯空白", value: { canceled: false, filePath: "   " } },
    { name: "非字符串", value: { canceled: false, filePath: 123 } },
    { name: "无 filePath", value: { canceled: false } },
  ];

  for (const { name, value } of invalidResults) {
    const harness = makeSaveHarness({ dialogResult: value });
    harness.register();

    await assert.rejects(
      invokeAsMainWindow(harness.getHandler(), harness.window),
      (error) => {
        assert.equal(error instanceof Error, true, name);
        assert.equal(error.message, EXPECTED_SAVE_FAILURE_MESSAGE, name);
        return true;
      },
      name,
    );
    assert.equal(harness.logger.errors.length, 1, name);
  }
});

test("保存档对话框抛错：转成稳定失败错误交给 renderer，原始错误进日志（不静默）", async () => {
  const dialogFailure = new Error("save dialog exploded");
  const harness = makeSaveHarness({ dialogError: dialogFailure });
  harness.register();

  await assert.rejects(
    invokeAsMainWindow(harness.getHandler(), harness.window),
    (error) => {
      assert.equal(error instanceof Error, true);
      assert.equal(error.message, EXPECTED_SAVE_FAILURE_MESSAGE);
      assert.notEqual(error, dialogFailure);
      return true;
    },
  );

  assert.equal(harness.logger.errors.length, 1);
  assert.equal(harness.logger.errors[0][1], dialogFailure);
});

// ══════════════════════════════════════════════════════════════════════
// 纯函数：默认文件名 / 保存路径收敛
// ══════════════════════════════════════════════════════════════════════

test("buildDefaultArchiveFileName：Stardust-项目归档-YYYYMMDD-HHmmss.zip（两位补零）", () => {
  const fixed = new Date(2026, 0, 2, 3, 4, 5); // 本地时间 2026-01-02 03:04:05
  assert.equal(buildDefaultArchiveFileName(fixed), "Stardust-项目归档-20260102-030405.zip");
});

test("ensureArchiveSavePath：非串/空串/纯空白 → null；缺扩展名补 .zip；已有大小写扩展名原样", () => {
  assert.equal(ensureArchiveSavePath(undefined), null);
  assert.equal(ensureArchiveSavePath(null), null);
  assert.equal(ensureArchiveSavePath(123), null);
  assert.equal(ensureArchiveSavePath(""), null);
  assert.equal(ensureArchiveSavePath("   "), null);
  assert.equal(ensureArchiveSavePath("  D:\\out\\proj  "), "D:\\out\\proj.zip");
  assert.equal(ensureArchiveSavePath("D:\\out\\proj.zip"), "D:\\out\\proj.zip");
  assert.equal(ensureArchiveSavePath("D:\\out\\proj.ZIP"), "D:\\out\\proj.ZIP");
});
