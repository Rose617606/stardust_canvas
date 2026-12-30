"use strict";

/**
 * P-478 test-only 补牙：源文件不可读（B）＋随包已删除的旧工作流不删（C，设计边界）。
 *
 * 只新增本文件；不改 `desktop/main.js`、不改 design 的新测试。
 * A（STARDUST_WORKFLOW_SEED_FORCE 接线层）不可直接测：env→seedRuntimeBundle 那一行在
 * 未导出的 startApplication 启动链内，模块内闭包无法替换；本文件不写 N/A 格。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { seedRuntimeBundle } = require("../main.js");

const MANIFEST_NAME = "backend-bundle.json";

function makeRoot() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "p478-gate-"));
  const dataDir = path.join(root, "data");
  return {
    root,
    resourcesPath: path.join(root, "resources"),
    dataDir,
    workflowRootDir: dataDir,
    workflowDir: path.join(dataDir, "comfyui-workflows"),
    ledgerPath: path.join(dataDir, "comfyui", "runtime-workflows.seed.json"),
  };
}

function writeBundle(layout, workflows) {
  const bundleRoot = path.join(layout.resourcesPath, "runtime-bundle");
  const workflowsSource = path.join(bundleRoot, "comfyui-workflows");
  fs.rmSync(workflowsSource, { recursive: true, force: true });
  fs.mkdirSync(workflowsSource, { recursive: true });
  fs.writeFileSync(path.join(bundleRoot, MANIFEST_NAME), '{"targets":{}}');
  for (const [name, content] of Object.entries(workflows)) {
    fs.writeFileSync(path.join(workflowsSource, name), content);
  }
  return workflowsSource;
}

function makeLogger() {
  const calls = { info: [], warn: [], error: [] };
  return {
    calls,
    info: (message) => calls.info.push(message),
    warn: (message) => calls.warn.push(message),
    error: (message, error) => calls.error.push({ message, error }),
  };
}

function seed(layout, overrides = {}) {
  const logger = overrides.logger ?? makeLogger();
  const summary = seedRuntimeBundle({
    isPackaged: true,
    resourcesPath: layout.resourcesPath,
    dataDir: layout.dataDir,
    workflowRootDir: layout.workflowRootDir,
    bundleVersion: "0.3.7-p478-gate",
    logger,
    ...overrides,
  });
  return { summary, logger };
}

function fsWithSourceReadFailure(sourcePath) {
  return {
    existsSync: fs.existsSync,
    mkdirSync: fs.mkdirSync,
    copyFileSync: fs.copyFileSync,
    readdirSync: fs.readdirSync,
    readFileSync: (filePath, ...args) => {
      if (path.resolve(String(filePath)) === path.resolve(sourcePath)) {
        throw new Error("EACCES source unreadable");
      }
      return fs.readFileSync(filePath, ...args);
    },
    writeFileSync: fs.writeFileSync,
    renameSync: fs.renameSync,
    unlinkSync: fs.unlinkSync,
  };
}

test("B 源文件不可读：failed 可见、不落盘、不抛出", () => {
  const layout = makeRoot();
  const workflowsSource = writeBundle(layout, { "a.json": '{"v":1}' });
  const sourcePath = path.join(workflowsSource, "a.json");
  const targetPath = path.join(layout.workflowDir, "a.json");

  let summary = null;
  assert.doesNotThrow(() => {
    summary = seed(layout, { fsImpl: fsWithSourceReadFailure(sourcePath) }).summary;
  });

  assert.ok(
    summary.failed.some(
      (item) => item.label === "a.json" && item.message.includes("随包工作流不可读"),
    ),
    `failed 必须点名源文件不可读：${JSON.stringify(summary.failed)}`,
  );
  assert.equal(fs.existsSync(targetPath), false, "源不可读时不许落目标文件");
});

test("C 随包已删除的旧工作流：本笔不删除目标（设计边界，不是缺陷）", () => {
  const layout = makeRoot();
  writeBundle(layout, { "a.json": '{"v":1}', "old.json": '{"v":1}' });
  seed(layout);

  const oldTarget = path.join(layout.workflowDir, "old.json");
  assert.equal(fs.readFileSync(oldTarget, "utf8"), '{"v":1}');

  // 新版随包只剩 a.json：旧件不在源列表里。
  writeBundle(layout, { "a.json": '{"v":2}' });
  const { summary } = seed(layout);

  assert.equal(
    fs.readFileSync(oldTarget, "utf8"),
    '{"v":1}',
    "本笔只遍历源文件，不删除随包已移除的旧工作流（设计边界）",
  );
  assert.deepEqual(summary.failed, [], "不删除旧件不应报失败");
});
