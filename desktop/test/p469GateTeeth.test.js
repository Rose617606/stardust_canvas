"use strict";

/**
 * P-469 test-only 补牙（只新增本文件；不改 `desktop/main.js`、不改 design 的测试）。
 *
 * design 的 `p469PathGuard.test.js` 已覆盖选择层「全部候选空壳」，但解析层
 * `resolveDataRoots` 还有两格没有直接咬住：
 *
 *  A. 主候选与回退候选都是空壳 ⇒ `resolveDataRoots.dataDir` 必须仍返回主候选，
 *     并给出「候选全部为空壳/不可列、按空目录继续、未删除任何内容」的 warning；
 *     两棵空壳目录树必须原样留在盘上（守卫只读，不删/不搬）。
 *  B. `homeDir` 推导出的标准位置与 `LOCALAPPDATA` 同源时，回退候选必须为空——
 *     不能把主候选自己当成回退候选再探测一遍（否则 warning 会多出「回退候选」一条）。
 *
 * Why A 用「解析层」而不只重测选择层：`selectUsableProductDir` 返回 `null` 只是中间态，
 * 最终落点由 `resolveDataRoots` 映射；映射写错（例如直接把 null 当 dataDir）在
 * 选择层测试里看不见。
 * Why B 看 warning 条数：同源守卫的可见效果就是「不生成重复的回退候选」；去掉守卫后
 * 回退路径虽然仍是主候选，但会多探测一次并多一条「回退候选」warning。
 */

const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { resolveDataRoots } = require("../main.js");

const PRODUCT_DIR_NAME = "StardustCanvas";
const CACHE_DIR_NAME = "cache";

let tempRoot;

before(() => {
  // 短 ASCII 前缀：Windows 临时目录本身已很深，避免 MAX_PATH 干扰测试本体。
  tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "p469-gate-"));
});

after(() => {
  fs.rmSync(tempRoot, { recursive: true, force: true });
});

// ---------- 夹具 ----------

/** P-469 实测空壳形状：目录树在、0 文件。 */
function makeEmptyShellAt(dirPath) {
  fs.mkdirSync(
    path.join(dirPath, "comfyui", "userdata", "custom_nodes", "ComfyUI_FlashVSR", "deep"),
    { recursive: true },
  );
  return dirPath;
}

function makeFakeElectron(appDataDir, documentsDir) {
  return {
    getPath(name) {
      if (name === "appData") return appDataDir;
      if (name === "documents") return documentsDir;
      return "";
    },
  };
}

function makeCollectingLogger() {
  const warnings = [];
  return {
    warnings,
    logger: {
      info() {},
      warn(message) {
        warnings.push(String(message));
      },
      error() {},
    },
  };
}

/** 目录树的稳定快照（相对路径 + 目录尾斜杠），用于断言守卫没有写/删/搬。 */
function snapshotTree(root) {
  if (!fs.existsSync(root)) {
    return null;
  }
  const walk = (dir, prefix) => {
    const entries = fs
      .readdirSync(dir, { withFileTypes: true })
      .sort((left, right) => (left.name < right.name ? -1 : left.name > right.name ? 1 : 0));
    return entries.flatMap((entry) => {
      const relativePath = `${prefix}${entry.name}`;
      if (entry.isDirectory()) {
        return [`${relativePath}/`, ...walk(path.join(dir, entry.name), `${relativePath}/`)];
      }
      return [relativePath];
    });
  };
  return walk(root, "");
}

function resolveRoots(caseRoot, localAppDataDir, homeDir, logger) {
  return resolveDataRoots(
    makeFakeElectron(
      path.join(caseRoot, "roaming"),
      path.join(caseRoot, "documents"),
    ),
    { LOCALAPPDATA: localAppDataDir },
    { fsImpl: fs, logger, homeDir, platform: "win32" },
  );
}

// ---------- A：解析层全部候选空壳 ----------

test("A resolveDataRoots 全候选空壳：dataDir=主候选、显式 warning、两棵空壳原样", () => {
  const caseRoot = path.join(tempRoot, "a");
  const localAppDataDir = path.join(caseRoot, "localappdata");
  const homeDir = path.join(caseRoot, "home");
  const primaryDataDir = path.join(localAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME);
  const fallbackDataDir = path.join(
    homeDir,
    "AppData",
    "Local",
    PRODUCT_DIR_NAME,
    CACHE_DIR_NAME,
  );
  makeEmptyShellAt(primaryDataDir);
  makeEmptyShellAt(fallbackDataDir);

  const primaryBefore = snapshotTree(primaryDataDir);
  const fallbackBefore = snapshotTree(fallbackDataDir);
  const { warnings, logger } = makeCollectingLogger();
  const roots = resolveRoots(caseRoot, localAppDataDir, homeDir, logger);
  const warningText = warnings.join("\n");

  assert.equal(
    roots.dataDir,
    primaryDataDir,
    "全部候选空壳时 resolveDataRoots 仍须返回主候选（按空目录继续）",
  );
  assert.match(warningText, /候选全部为空壳\/不可列/, "必须显式告警全部候选不可用");
  assert.match(warningText, /按空目录继续/, "必须写明本次的继续策略");
  assert.match(warningText, /未删除任何内容/, "必须写明守卫没有删除用户数据");
  assert.ok(
    warnings.some((warning) => warning.includes(primaryDataDir)),
    "warning 必须点名被跳过的主候选",
  );
  assert.ok(
    warnings.some((warning) => warning.includes(fallbackDataDir)),
    "warning 必须点名被跳过的回退候选",
  );
  assert.deepEqual(snapshotTree(primaryDataDir), primaryBefore, "主候选空壳不得被删除/写入");
  assert.deepEqual(snapshotTree(fallbackDataDir), fallbackBefore, "回退候选空壳不得被删除/写入");
});

// ---------- B：homeDir 与 LOCALAPPDATA 同源 ----------

test("B homeDir 与 LOCALAPPDATA 同源：不生成回退候选（无重复探测 warning）", () => {
  const caseRoot = path.join(tempRoot, "c");
  const homeDir = path.join(caseRoot, "home");
  const localAppDataDir = path.join(homeDir, "AppData", "Local");
  const primaryDataDir = path.join(localAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME);
  makeEmptyShellAt(primaryDataDir);

  const { warnings, logger } = makeCollectingLogger();
  const roots = resolveRoots(caseRoot, localAppDataDir, homeDir, logger);

  assert.equal(roots.dataDir, primaryDataDir);
  assert.match(
    warnings.join("\n"),
    /候选全部为空壳\/不可列/,
    "主候选空壳仍须按 A 的口径显式告警",
  );
  assert.equal(
    warnings.length,
    2,
    `同源时应只有「主候选空壳」＋「全部候选不可用」两条 warning：${JSON.stringify(warnings)}`,
  );
  assert.ok(
    warnings.every((warning) => !warning.includes("回退候选")),
    "同源时不得把主候选自己当回退候选再探测一次",
  );
  assert.ok(
    warnings.every((warning) => !warning.includes("回退到真实目录")),
    "同源时不存在可回退的独立目录",
  );
});
