"use strict";

/**
 * P-478 升级时随包工作流不刷新：版本化合并＋备份（node:test，零依赖）。
 *
 * ## 现场
 *
 * `desktop/main.js` 的 `seedRuntimeBundle` 原先把 `comfyui-workflows/` 当「存在即
 * 跳过」处理：老安装升级后，随包新增/修正的工作流永远落不到用户机（E99 已用
 * 包内清单 sha 与机上生效 sha 不一致坐实）。反过来直接覆盖会丢用户自改的工作流。
 *
 * ## 08 已定口径（照做，不另设计）
 *
 * - 按**内容 hash 记账**：台账记录「上次我们 seed 出去的 hash」；
 * - 未改过的随包件 → 替换并备份；
 * - 用户改过 → 保留用户版 ＋ 新默认另存 ＋ 备份 ＋ 手动刷新出口；
 * - **禁止静默覆盖**；不做 JSON 三方合并。
 *
 * ## 本文件钉住什么
 *
 * 1. `planWorkflowSeedDecisions` 是纯函数：只吃 hash/台账，不摸盘——升级决策
 *    可以脱离完整安装器单独测（纯函数格）；
 * 2. `seedRuntimeBundle` 真临时目录集成：替换/保留/备份/另存/幂等；
 * 3. 失败路径：备份失败、替换失败、用户文件不可读、台账坏 JSON——目标字节
 *    不被覆盖、失败可见（failed＋error 日志）、有备份可回退；
 * 4. 台账落点不在 `comfyui-workflows/` 内（否则会被 `WorkflowLibrary` 当工作流扫）。
 *
 * ★ 红先行：本文件先于实现提交；`planWorkflowSeedDecisions` 未导出时纯函数格
 *   直接红，集成格按现实现（copy-if-missing）红在「升级后仍是旧字节」。
 *
 * 覆盖缺口（本文件测不到）：完整 Velopack 安装器、真 `%LOCALAPPDATA%`、真 Electron
 * 启动；这些不在本笔范围（任务明确不跑完整安装器/出包）。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  planWorkflowSeedDecisions,
  seedRuntimeBundle,
} = require("../main.js");

const MANIFEST_NAME = "backend-bundle.json";
const LEDGER_NAME = "runtime-workflows.seed.json";
const UPDATE_DIR_NAME = "workflow-updates";
const BACKUP_DIR_NAME = "workflow-backups";

// ---------- 纯函数夹具 ----------

function sha256Text(text) {
  return crypto.createHash("sha256").update(Buffer.from(text, "utf8")).digest("hex");
}

function source(name, content) {
  return { name, sha256: sha256Text(content) };
}

function target(name, content, { updateFileExists = false } = {}) {
  return {
    name,
    exists: true,
    sha256: sha256Text(content),
    readError: null,
    updateFileExists,
  };
}

function decideByName(input) {
  const decisions = planWorkflowSeedDecisions(input);
  return Object.fromEntries(decisions.map((decision) => [decision.name, decision]));
}

// ---------- 集成夹具 ----------

function makeRoot() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "p478-workflow-upgrade-"));
}

function makeLayout(root) {
  const dataDir = path.join(root, "data");
  const comfyuiDir = path.join(dataDir, "comfyui");
  return {
    root,
    resourcesPath: path.join(root, "resources"),
    dataDir,
    workflowRootDir: dataDir,
    comfyuiDir,
    workflowDir: path.join(dataDir, "comfyui-workflows"),
    ledgerPath: path.join(comfyuiDir, LEDGER_NAME),
  };
}

/** 造随包：manifest＋工作流源（每次覆盖，模拟新版安装包换掉 resources）。 */
function writeBundle(layout, workflows) {
  const bundleRoot = path.join(layout.resourcesPath, "runtime-bundle");
  const workflowsSource = path.join(bundleRoot, "comfyui-workflows");
  fs.rmSync(workflowsSource, { recursive: true, force: true });
  fs.mkdirSync(workflowsSource, { recursive: true });
  fs.writeFileSync(path.join(bundleRoot, MANIFEST_NAME), '{"targets":{}}');
  for (const [name, content] of Object.entries(workflows)) {
    fs.writeFileSync(path.join(workflowsSource, name), content);
  }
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

function seedOnce(layout, overrides = {}) {
  const logger = overrides.logger ?? makeLogger();
  const summary = seedRuntimeBundle({
    isPackaged: true,
    resourcesPath: layout.resourcesPath,
    dataDir: layout.dataDir,
    workflowRootDir: layout.workflowRootDir,
    bundleVersion: "0.3.7-test",
    logger,
    ...overrides,
  });
  return { summary, logger };
}

function readWorkflow(layout, name) {
  return fs.readFileSync(path.join(layout.workflowDir, name), "utf8");
}

function readLedger(layout) {
  return JSON.parse(fs.readFileSync(layout.ledgerPath, "utf8"));
}

function listRelativeFiles(directory) {
  if (!fs.existsSync(directory)) {
    return [];
  }
  return fs
    .readdirSync(directory, { withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => entry.name)
    .sort();
}

// =========================================================================
// 纯函数格：升级决策可以脱离完整安装器单独测
// =========================================================================

test("P-478 纯① 首次安装（目标缺失）：copy，不备份、不另存", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A1")],
    targetFiles: [],
    ledger: null,
  });
  assert.equal(decisions["a.json"].action, "copy");
  assert.equal(decisions["a.json"].backupRequired, false);
  assert.equal(decisions["a.json"].saveNewDefault, false);
  assert.equal(decisions["a.json"].ledgerEntry.seededSha256, sha256Text("A1"));
});

test("P-478 纯② 未改随包件（目标 hash == 台账 seeded）：replace＋备份", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A2")],
    targetFiles: [target("a.json", "A1")],
    ledger: {
      schemaVersion: 1,
      files: { "a.json": { seededSha256: sha256Text("A1"), offeredSha256: sha256Text("A1") } },
    },
  });
  assert.equal(decisions["a.json"].action, "replace");
  assert.equal(decisions["a.json"].reason, "untouched-bundled");
  assert.equal(decisions["a.json"].backupRequired, true);
  assert.equal(decisions["a.json"].saveNewDefault, false);
});

test("P-478 纯③ 用户改过（目标 hash != 台账 seeded）：保留＋新默认另存＋备份", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A2")],
    targetFiles: [target("a.json", "A-user")],
    ledger: {
      schemaVersion: 1,
      files: { "a.json": { seededSha256: sha256Text("A1"), offeredSha256: sha256Text("A1") } },
    },
  });
  assert.equal(decisions["a.json"].action, "keep-user");
  assert.equal(decisions["a.json"].reason, "user-modified");
  assert.equal(decisions["a.json"].saveNewDefault, true);
  assert.equal(decisions["a.json"].backupRequired, true);
  assert.equal(decisions["a.json"].ledgerEntry.seededSha256, sha256Text("A1"));
  assert.equal(decisions["a.json"].ledgerEntry.offeredSha256, sha256Text("A2"));
  assert.equal(decisions["a.json"].ledgerEntry.userModified, true);
});

test("P-478 纯④ 无台账的旧安装：目标不同也保守保留（不静默覆盖）", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A2")],
    targetFiles: [target("a.json", "A-old-bundled-or-user")],
    ledger: null,
  });
  assert.equal(decisions["a.json"].action, "keep-user");
  assert.equal(decisions["a.json"].saveNewDefault, true);
});

test("P-478 纯⑤ 目标与随包一致：unchanged，不写盘、记台账", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A1")],
    targetFiles: [target("a.json", "A1")],
    ledger: null,
  });
  assert.equal(decisions["a.json"].action, "unchanged");
  assert.equal(decisions["a.json"].backupRequired, false);
  assert.equal(decisions["a.json"].saveNewDefault, false);
});

test("P-478 纯⑥ 手动刷新出口 forceRefresh：用户改过也 replace（先备份）", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A2")],
    targetFiles: [target("a.json", "A-user")],
    ledger: {
      schemaVersion: 1,
      files: { "a.json": { seededSha256: sha256Text("A1"), offeredSha256: sha256Text("A1") } },
    },
    forceRefresh: true,
  });
  assert.equal(decisions["a.json"].action, "replace");
  assert.equal(decisions["a.json"].reason, "force-refresh");
  assert.equal(decisions["a.json"].backupRequired, true);
});

test("P-478 纯⑦ 目标不可读：keep-user（unreadable），不替换、仍另存新默认", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A2")],
    targetFiles: [
      { name: "a.json", exists: true, sha256: null, readError: "EACCES", updateFileExists: false },
    ],
    ledger: {
      schemaVersion: 1,
      files: { "a.json": { seededSha256: sha256Text("A1"), offeredSha256: sha256Text("A1") } },
    },
  });
  assert.equal(decisions["a.json"].action, "keep-user");
  assert.equal(decisions["a.json"].reason, "target-unreadable");
  assert.equal(decisions["a.json"].saveNewDefault, true);
  assert.equal(decisions["a.json"].backupRequired, false);
});

test("P-478 纯⑧ 同一 offer 的新默认已另存：重复启动不再写（幂等）", () => {
  const decisions = decideByName({
    sourceFiles: [source("a.json", "A2")],
    targetFiles: [target("a.json", "A-user", { updateFileExists: true })],
    ledger: {
      schemaVersion: 1,
      files: { "a.json": { seededSha256: sha256Text("A1"), offeredSha256: sha256Text("A2") } },
    },
  });
  assert.equal(decisions["a.json"].action, "keep-user");
  assert.equal(decisions["a.json"].saveNewDefault, false);
  assert.equal(decisions["a.json"].backupRequired, false);
});

test("P-478 纯⑨ 台账形状坏：视为空台账，不抛、不覆盖", () => {
  assert.doesNotThrow(() => {
    const decisions = decideByName({
      sourceFiles: [source("a.json", "A2")],
      targetFiles: [target("a.json", "A-old")],
      ledger: { files: "not-an-object" },
    });
    assert.equal(decisions["a.json"].action, "keep-user");
  });
});

// =========================================================================
// 集成格：真临时目录 + 真 seed
// =========================================================================

test("P-478 集成① 首次 seed：落工作流＋写台账；二次启动幂等（无替换/备份/另存）", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "a.json": "A1", "a.manifest.json": "AM1" });

    const first = seedOnce(layout);
    assert.deepEqual(listRelativeFiles(layout.workflowDir), ["a.json", "a.manifest.json"]);
    const ledger = readLedger(layout);
    assert.equal(ledger.files["a.json"].seededSha256, sha256Text("A1"));
    assert.equal(first.summary.workflowsReplaced.length, 0);
    assert.deepEqual(first.summary.workflowBackups, []);

    const second = seedOnce(layout);
    assert.equal(second.summary.copied.length, 0);
    assert.equal(second.summary.workflowsReplaced.length, 0);
    assert.equal(second.summary.workflowsDefaultsSaved.length, 0);
    assert.deepEqual(second.summary.workflowBackups, []);
    assert.equal(second.summary.workflowsLedgerWritten, false);
    assert.equal(readWorkflow(layout, "a.json"), "A1");
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成② 升级：未改件替换＋备份、新增件落位、未变件跳过、用户改件保留＋另存", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "a.json": "A1", "b.json": "B1", "d.json": "D1" });
    seedOnce(layout);

    // 用户改了 d；a/b 没动。
    fs.writeFileSync(path.join(layout.workflowDir, "d.json"), "D-user");

    // 新安装包：a 未变、b 随包修正、c 新增、d 随包修正。
    writeBundle(layout, { "a.json": "A1", "b.json": "B2", "c.json": "C1", "d.json": "D2" });
    const { summary, logger } = seedOnce(layout);

    assert.equal(readWorkflow(layout, "a.json"), "A1");
    assert.equal(readWorkflow(layout, "b.json"), "B2", "未改随包件必须刷新");
    assert.equal(readWorkflow(layout, "c.json"), "C1", "随包新增件必须落位");
    assert.equal(readWorkflow(layout, "d.json"), "D-user", "用户改过的件不得被静默覆盖");

    assert.deepEqual([...summary.workflowsReplaced].sort(), ["b.json"]);
    assert.deepEqual([...summary.workflowsKeptUserModified].sort(), ["d.json"]);
    assert.deepEqual([...summary.workflowsDefaultsSaved].sort(), ["d.json"]);

    assert.ok(summary.workflowBackupDir !== null, "升级替换必须生成备份目录");
    assert.deepEqual(listRelativeFiles(summary.workflowBackupDir), ["b.json", "d.json"]);
    assert.equal(
      fs.readFileSync(path.join(summary.workflowBackupDir, "b.json"), "utf8"),
      "B1",
      "替换前必须备份旧字节",
    );
    assert.equal(
      fs.readFileSync(path.join(summary.workflowBackupDir, "d.json"), "utf8"),
      "D-user",
      "用户改件也要有可回退副本",
    );
    assert.equal(
      fs.readFileSync(path.join(summary.workflowUpdateDir, "d.json"), "utf8"),
      "D2",
      "新默认必须另存给用户",
    );
    assert.ok(
      logger.calls.warn.some((line) => line.includes("用户改过") && line.includes("STARDUST_WORKFLOW_SEED_FORCE")),
      "必须给出可见的手动刷新出口",
    );

    const ledger = readLedger(layout);
    assert.equal(ledger.files["b.json"].seededSha256, sha256Text("B2"));
    assert.equal(ledger.files["d.json"].seededSha256, sha256Text("D1"));
    assert.equal(ledger.files["d.json"].offeredSha256, sha256Text("D2"));
    assert.equal(ledger.files["d.json"].userModified, true);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成③ 第三次启动（同一新版）：不再替换/备份/重复另存", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "b.json": "B1", "d.json": "D1" });
    seedOnce(layout);
    fs.writeFileSync(path.join(layout.workflowDir, "d.json"), "D-user");
    writeBundle(layout, { "b.json": "B2", "d.json": "D2" });
    const upgraded = seedOnce(layout);
    assert.deepEqual(upgraded.summary.workflowsReplaced, ["b.json"]);

    const third = seedOnce(layout);
    assert.equal(third.summary.workflowsReplaced.length, 0);
    assert.deepEqual(third.summary.workflowBackups, []);
    assert.deepEqual(third.summary.workflowsDefaultsSaved, []);
    assert.equal(third.summary.workflowsLedgerWritten, false);
    assert.equal(readWorkflow(layout, "d.json"), "D-user");
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成④ 手动刷新出口 forceRefresh：用户改件被替换，备份保留用户字节", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "d.json": "D1" });
    seedOnce(layout);
    fs.writeFileSync(path.join(layout.workflowDir, "d.json"), "D-user");
    writeBundle(layout, { "d.json": "D2" });

    const { summary } = seedOnce(layout, { forceRefresh: true });

    assert.equal(readWorkflow(layout, "d.json"), "D2");
    assert.deepEqual(summary.workflowsReplaced, ["d.json"]);
    assert.deepEqual(summary.workflowsKeptUserModified, []);
    assert.equal(
      fs.readFileSync(path.join(summary.workflowBackupDir, "d.json"), "utf8"),
      "D-user",
      "强制刷新前必须备份用户版",
    );
    assert.equal(readLedger(layout).files["d.json"].seededSha256, sha256Text("D2"));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成⑤ 备份失败：不覆盖目标、failed/error 可见、新默认仍另存", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "b.json": "B1" });
    seedOnce(layout);
    writeBundle(layout, { "b.json": "B2" });

    const failingFs = {
      ...fs,
      copyFileSync(sourceFile, targetFile) {
        if (String(targetFile).includes(BACKUP_DIR_NAME)) {
          throw new Error("EACCES: 注入备份失败");
        }
        return fs.copyFileSync(sourceFile, targetFile);
      },
    };
    const { summary, logger } = seedOnce(layout, { fsImpl: failingFs });

    assert.equal(readWorkflow(layout, "b.json"), "B1", "备份失败时不得覆盖目标");
    assert.ok(
      summary.failed.some(
        (entry) => entry.label === "b.json" && entry.message.startsWith("备份工作流失败"),
      ),
      `failed 必须点名备份失败：${JSON.stringify(summary.failed)}`,
    );
    assert.ok(
      logger.calls.error.some((entry) => entry.message.includes("备份")),
      "备份失败必须有 error 日志",
    );
    assert.equal(
      fs.readFileSync(path.join(summary.workflowUpdateDir, "b.json"), "utf8"),
      "B2",
      "替换失败也要把新默认留给用户",
    );
    assert.equal(
      readLedger(layout).files["b.json"].seededSha256,
      sha256Text("B1"),
      "替换没发生，台账不得谎报已 seed 新内容",
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成⑥ 替换失败：目标原字节保留、备份存在、failed/error 可见", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "b.json": "B1" });
    seedOnce(layout);
    writeBundle(layout, { "b.json": "B2" });

    const failingFs = {
      ...fs,
      copyFileSync(sourceFile, targetFile) {
        if (String(targetFile).includes(layout.workflowDir) && String(targetFile).endsWith(".seed-new")) {
          throw new Error("EACCES: 注入替换失败");
        }
        return fs.copyFileSync(sourceFile, targetFile);
      },
    };
    const { summary, logger } = seedOnce(layout, { fsImpl: failingFs });

    assert.equal(readWorkflow(layout, "b.json"), "B1", "替换失败不得留下半截目标");
    assert.ok(summary.workflowBackupDir !== null, "替换前备份应已生成");
    assert.equal(
      fs.readFileSync(path.join(summary.workflowBackupDir, "b.json"), "utf8"),
      "B1",
    );
    assert.ok(
      summary.failed.some(
        (entry) => entry.label === "b.json" && entry.message.startsWith("替换随包工作流失败"),
      ),
      `failed 必须点名替换失败：${JSON.stringify(summary.failed)}`,
    );
    assert.ok(logger.calls.error.some((entry) => entry.message.includes("替换")), "替换失败必须有 error 日志");
    assert.equal(readLedger(layout).files["b.json"].seededSha256, sha256Text("B1"));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成⑦ 用户文件不可读：不覆盖、failed 可见、新默认另存", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "b.json": "B1" });
    seedOnce(layout);
    writeBundle(layout, { "b.json": "B2" });

    const targetPath = path.join(layout.workflowDir, "b.json");
    const failingFs = {
      ...fs,
      readFileSync(filePath, ...rest) {
        if (path.resolve(String(filePath)) === path.resolve(targetPath)) {
          throw new Error("EACCES: 注入不可读");
        }
        return fs.readFileSync(filePath, ...rest);
      },
    };
    const { summary, logger } = seedOnce(layout, { fsImpl: failingFs });

    assert.equal(readWorkflow(layout, "b.json"), "B1");
    assert.ok(
      summary.failed.some((entry) => entry.label === "b.json" && entry.message.includes("不可读")),
      `failed 必须点名目标不可读：${JSON.stringify(summary.failed)}`,
    );
    assert.ok(logger.calls.error.some((entry) => entry.message.includes("不可读")), "不可读必须有 error 日志");
    assert.equal(
      fs.readFileSync(path.join(summary.workflowUpdateDir, "b.json"), "utf8"),
      "B2",
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成⑧ 台账坏 JSON：不抛、保守保留目标、失败可见、新默认另存", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "b.json": "B1" });
    seedOnce(layout);
    fs.writeFileSync(layout.ledgerPath, "{ 坏 JSON");
    writeBundle(layout, { "b.json": "B2" });

    let summary;
    let logger;
    assert.doesNotThrow(() => {
      ({ summary, logger } = seedOnce(layout));
    });
    assert.equal(readWorkflow(layout, "b.json"), "B1", "台账坏了不得猜成未改而覆盖");
    assert.ok(
      summary.failed.some((entry) => entry.label === LEDGER_NAME),
      `failed 必须点名台账：${JSON.stringify(summary.failed)}`,
    );
    assert.ok(logger.calls.error.some((entry) => entry.message.includes("台账")), "坏台账必须有 error 日志");
    assert.equal(
      fs.readFileSync(path.join(summary.workflowUpdateDir, "b.json"), "utf8"),
      "B2",
    );
    assert.doesNotThrow(() => readLedger(layout), "坏台账应被重写为合法 JSON");
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成⑨ 台账/新默认/备份都不落在 comfyui-workflows 内（防被当工作流扫）", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "a.json": "A1" });
    seedOnce(layout);
    fs.writeFileSync(path.join(layout.workflowDir, "a.json"), "A-user");
    writeBundle(layout, { "a.json": "A2" });
    const { summary } = seedOnce(layout);

    assert.equal(path.basename(layout.ledgerPath), LEDGER_NAME);
    assert.equal(path.dirname(layout.ledgerPath), layout.comfyuiDir);
    assert.equal(path.dirname(summary.workflowUpdateDir), layout.comfyuiDir);
    assert.equal(path.dirname(summary.workflowBackupDir), path.join(layout.comfyuiDir, BACKUP_DIR_NAME));
    assert.deepEqual(listRelativeFiles(layout.workflowDir), ["a.json"]);
    assert.notEqual(path.basename(summary.workflowUpdateDir), "comfyui-workflows");
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-478 集成⑩ 台账写失败：复制照常、failed/error 可见；下次启动自愈补台账", () => {
  const root = makeRoot();
  try {
    const layout = makeLayout(root);
    writeBundle(layout, { "a.json": "A1" });

    const failingFs = {
      ...fs,
      writeFileSync(filePath, ...rest) {
        if (String(filePath).includes(`${LEDGER_NAME}.tmp`)) {
          throw new Error("EACCES: 注入台账写失败");
        }
        return fs.writeFileSync(filePath, ...rest);
      },
    };
    const { summary, logger } = seedOnce(layout, { fsImpl: failingFs });

    assert.equal(readWorkflow(layout, "a.json"), "A1", "台账失败不应影响文件落位");
    assert.ok(
      summary.failed.some((entry) => entry.label === LEDGER_NAME),
      `failed 必须点名台账：${JSON.stringify(summary.failed)}`,
    );
    assert.ok(logger.calls.error.some((entry) => entry.message.includes("台账")), "台账写失败必须有 error 日志");
    assert.equal(fs.existsSync(layout.ledgerPath), false);

    // 下次启动（目标已一致）：unchanged 自愈，把台账补上。
    const second = seedOnce(layout);
    assert.equal(second.summary.failed.length, 0);
    assert.equal(second.summary.workflowsLedgerWritten, true);
    assert.equal(readLedger(layout).files["a.json"].seededSha256, sha256Text("A1"));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
