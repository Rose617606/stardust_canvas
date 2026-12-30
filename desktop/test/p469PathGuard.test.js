"use strict";

/**
 * P-469 数据目录短期守卫的红先行测试（node:test，零依赖，真实临时目录）。
 *
 * ## 钉住的行为契约
 *
 * 1. **空壳在前、真目录在后**：候选按顺序给，空壳（可列但递归 0 文件）被跳过，
 *    选真目录，并给出 warning；
 * 2. **全部候选都空**：不选任何空壳当数据目录（`dirPath = null`），warning 点名全部；
 * 3. **可列/非空校验**：能列出来但只有空目录树也算空壳（P-469 实测形状）；
 *    列不出来（EACCES）同样不采用；
 * 4. **正常目录不误判**：有文件的目录直接选中，无 warning；
 * 5. **缺失目录行为不变**：不存在时仍返回主候选（首启照旧），且不因缺失告警；
 * 6. **不删除用户数据**：守卫只读；空壳原样留在盘上；
 * 7. 解析层 `resolveDataRoots`：主数据目录是空壳时回退标准位置并 warning；
 *    缺失/正常时输出与旧行为完全一致。
 *
 * Why 用真实临时目录而不是手搓 fs：本条的判据就是「文件系统上 0 文件但目录树在」，
 * 只有真 readdir 才测得出这个形状；不可列的那一格用最小 fs 替身模拟 EACCES。
 */

const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  probeProductDirectory,
  resolveDataRoots,
  selectUsableProductDir,
} = require("../main.js");

const PRODUCT_DIR_NAME = "StardustCanvas";
const CACHE_DIR_NAME = "cache";
const DIR_STATUS = Object.freeze({
  USABLE: "usable",
  EMPTY: "empty",
  UNLISTABLE: "unlistable",
  ABSENT: "absent",
});

let tempRoot;

before(() => {
  tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "p469-path-guard-"));
});

after(() => {
  fs.rmSync(tempRoot, { recursive: true, force: true });
});

// ---------- 夹具 ----------

function makeDir(...segments) {
  const dir = path.join(tempRoot, ...segments);
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

/** 复现 P-469 实测形状：目录树在、0 文件（`os.listdir` 可能是 []，也可能是空目录）。 */
function makeEmptyShell(...segments) {
  const dir = makeDir(...segments);
  fs.mkdirSync(
    path.join(dir, "comfyui", "userdata", "custom_nodes", "ComfyUI_FlashVSR", "deep"),
    { recursive: true },
  );
  return dir;
}

/** 绝对路径版本（resolveDataRoots 用例需要把空壳建在它算出的候选位置上）。 */
function makeEmptyShellAt(dirPath) {
  fs.mkdirSync(
    path.join(dirPath, "comfyui", "userdata", "custom_nodes", "ComfyUI_FlashVSR", "deep"),
    { recursive: true },
  );
  return dirPath;
}

function makeDataDirWithFile(...segments) {
  const dir = makeDir(...segments);
  fs.mkdirSync(path.join(dir, "comfyui"), { recursive: true });
  fs.writeFileSync(path.join(dir, "comfyui", "backend-bundle.json"), "{}", "utf8");
  return dir;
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

// ---------- 探测层：可列/非空 ----------

test("P-469 空壳（可列但递归 0 文件）判为 empty，不判 usable", () => {
  const shell = makeEmptyShell("probe", "empty-shell");
  const probe = probeProductDirectory(shell, { fsImpl: fs });
  assert.equal(probe.status, DIR_STATUS.EMPTY);
});

test("P-469 有文件的目录判为 usable", () => {
  const real = makeDataDirWithFile("probe", "real");
  const probe = probeProductDirectory(real, { fsImpl: fs });
  assert.equal(probe.status, DIR_STATUS.USABLE);
});

test("P-469 缺失目录判为 absent（首启正常格）", () => {
  const missing = path.join(tempRoot, "probe", "does-not-exist");
  const probe = probeProductDirectory(missing, { fsImpl: fs });
  assert.equal(probe.status, DIR_STATUS.ABSENT);
});

test("P-469 不可列（EACCES）判为 unlistable", () => {
  const blocked = makeEmptyShell("probe", "blocked");
  const denied = Object.assign(new Error("access denied"), { code: "EACCES" });
  const fsImpl = {
    readdirSync(target, options) {
      if (path.resolve(target) === path.resolve(blocked)) throw denied;
      return fs.readdirSync(target, options);
    },
  };
  const probe = probeProductDirectory(blocked, { fsImpl });
  assert.equal(probe.status, DIR_STATUS.UNLISTABLE);
  assert.equal(probe.errorCode, "EACCES");
});

// ---------- 选择层：候选顺序与回退 ----------

test("P-469 空壳在前、真目录在后：选真目录＋warning", () => {
  const shell = makeEmptyShell("select", "shell-first");
  const real = makeDataDirWithFile("select", "real-second");
  const result = selectUsableProductDir({
    primaryDir: shell,
    fallbackDirs: [real],
    fsImpl: fs,
    label: "数据目录",
  });
  assert.equal(result.dirPath, real);
  assert.equal(result.status, "fallback");
  assert.ok(
    result.warnings.some((warning) => warning.includes(shell)),
    "warning 必须点名被跳过的空壳路径",
  );
  assert.ok(
    result.warnings.some((warning) => warning.includes(real)),
    "warning 必须点名回退到的真实目录",
  );
  assert.ok(fs.existsSync(shell), "守卫不得删除空壳目录");
});

test("P-469 全部候选都是空壳：dirPath=null 且 warning 点名全部（不静默当数据目录）", () => {
  const first = makeEmptyShell("select", "all-empty-1");
  const second = makeEmptyShell("select", "all-empty-2");
  const result = selectUsableProductDir({
    primaryDir: first,
    fallbackDirs: [second],
    fsImpl: fs,
    label: "数据目录",
  });
  assert.equal(result.dirPath, null);
  assert.equal(result.status, "none");
  assert.equal(result.skipped.length, 2);
  assert.ok(result.warnings.some((warning) => warning.includes(first)));
  assert.ok(result.warnings.some((warning) => warning.includes(second)));
  assert.ok(
    result.warnings.some((warning) => warning.includes("未删除任何内容")),
    "全部空时必须给显式策略：按空目录继续、不删除",
  );
  assert.ok(fs.existsSync(first) && fs.existsSync(second), "守卫不得删除空壳目录");
});

test("P-469 主候选不可列：回退真目录＋warning 点名 EACCES", () => {
  const blocked = makeEmptyShell("select", "unlistable-primary");
  const real = makeDataDirWithFile("select", "unlistable-real");
  const denied = Object.assign(new Error("access denied"), { code: "EACCES" });
  const fsImpl = {
    readdirSync(target, options) {
      if (path.resolve(target) === path.resolve(blocked)) throw denied;
      return fs.readdirSync(target, options);
    },
  };
  const result = selectUsableProductDir({
    primaryDir: blocked,
    fallbackDirs: [real],
    fsImpl,
    label: "数据目录",
  });
  assert.equal(result.dirPath, real);
  assert.equal(result.status, "fallback");
  assert.ok(
    result.warnings.some(
      (warning) => warning.includes(blocked) && warning.includes("EACCES"),
    ),
    "warning 必须点名不可列的主候选与错误码",
  );
});

test("P-469 正常目录不误判：直接选中、无 warning", () => {
  const real = makeDataDirWithFile("select", "normal");
  const result = selectUsableProductDir({
    primaryDir: real,
    fallbackDirs: [],
    fsImpl: fs,
    label: "数据目录",
  });
  assert.equal(result.dirPath, real);
  assert.equal(result.status, "usable");
  assert.deepEqual(result.warnings, []);
});

test("P-469 缺失目录行为不变：仍返回主候选、不告警、不探测回退", () => {
  const missing = path.join(tempRoot, "select", "missing-primary");
  const fallback = makeDataDirWithFile("select", "missing-fallback");
  const result = selectUsableProductDir({
    primaryDir: missing,
    fallbackDirs: [fallback],
    fsImpl: fs,
    label: "数据目录",
  });
  assert.equal(result.dirPath, missing);
  assert.equal(result.status, "absent");
  assert.deepEqual(result.warnings, []);
});

// ---------- 只读：不删除 / 不写入 ----------

test("P-469 守卫只读：绝不调用删除/写入类 fs 方法", () => {
  const shell = makeEmptyShell("select", "read-only");
  const forbidden = [
    "mkdirSync",
    "writeFileSync",
    "copyFileSync",
    "renameSync",
    "unlinkSync",
    "rmdirSync",
    "rmSync",
    "truncateSync",
  ];
  const readOnlyFs = new Proxy(fs, {
    get(target, property) {
      if (forbidden.includes(String(property))) {
        throw new Error(`P-469 守卫不得调用 fs.${String(property)}`);
      }
      const value = target[property];
      return typeof value === "function" ? value.bind(target) : value;
    },
  });
  const result = selectUsableProductDir({
    primaryDir: shell,
    fallbackDirs: [],
    fsImpl: readOnlyFs,
    label: "数据目录",
  });
  assert.equal(result.dirPath, null);
  assert.ok(fs.existsSync(shell), "守卫跑完后空壳目录必须原样存在");
});

// ---------- 解析层：resolveDataRoots ----------

test("P-469 resolveDataRoots：主数据目录是空壳时回退标准位置并 warning", () => {
  const caseRoot = path.join(tempRoot, "resolve", "fallback");
  const localAppDataDir = path.join(caseRoot, "localappdata");
  const homeDir = path.join(caseRoot, "home");
  const primaryDataDir = path.join(localAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME);
  fs.mkdirSync(path.join(primaryDataDir, "comfyui", "userdata"), { recursive: true });
  const fallbackDataDir = path.join(
    homeDir,
    "AppData",
    "Local",
    PRODUCT_DIR_NAME,
    CACHE_DIR_NAME,
  );
  fs.mkdirSync(path.join(fallbackDataDir, "comfyui"), { recursive: true });
  fs.writeFileSync(
    path.join(fallbackDataDir, "comfyui", "backend-bundle.json"),
    "{}",
    "utf8",
  );
  const { warnings, logger } = makeCollectingLogger();
  const roots = resolveDataRoots(
    makeFakeElectron(
      path.join(caseRoot, "roaming"),
      path.join(caseRoot, "documents"),
    ),
    { LOCALAPPDATA: localAppDataDir },
    { fsImpl: fs, logger, homeDir, platform: "win32" },
  );
  assert.equal(roots.dataDir, fallbackDataDir);
  assert.ok(
    warnings.some((warning) => warning.includes(primaryDataDir)),
    "warning 必须点名被跳过的空壳主候选",
  );
});

test("P-469 resolveDataRoots：目录缺失时输出与旧行为一致（主候选、无 warning）", () => {
  const caseRoot = path.join(tempRoot, "resolve", "absent");
  const localAppDataDir = path.join(caseRoot, "localappdata");
  const homeDir = path.join(caseRoot, "home");
  const { warnings, logger } = makeCollectingLogger();
  const roots = resolveDataRoots(
    makeFakeElectron(
      path.join(caseRoot, "roaming"),
      path.join(caseRoot, "documents"),
    ),
    { LOCALAPPDATA: localAppDataDir },
    { fsImpl: fs, logger, homeDir, platform: "win32" },
  );
  assert.equal(
    roots.dataDir,
    path.join(localAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME),
  );
  assert.deepEqual(warnings, []);
});

test("P-469 resolveDataRoots：主候选缺失时不因回退目录有数据而搬家", () => {
  const caseRoot = path.join(tempRoot, "resolve", "absent-with-fallback");
  const localAppDataDir = path.join(caseRoot, "localappdata");
  const homeDir = path.join(caseRoot, "home");
  const fallbackDataDir = path.join(
    homeDir,
    "AppData",
    "Local",
    PRODUCT_DIR_NAME,
    CACHE_DIR_NAME,
  );
  fs.mkdirSync(path.join(fallbackDataDir, "comfyui"), { recursive: true });
  fs.writeFileSync(
    path.join(fallbackDataDir, "comfyui", "backend-bundle.json"),
    "{}",
    "utf8",
  );
  const { warnings, logger } = makeCollectingLogger();
  const roots = resolveDataRoots(
    makeFakeElectron(
      path.join(caseRoot, "roaming"),
      path.join(caseRoot, "documents"),
    ),
    { LOCALAPPDATA: localAppDataDir },
    { fsImpl: fs, logger, homeDir, platform: "win32" },
  );
  assert.equal(
    roots.dataDir,
    path.join(localAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME),
    "主候选缺失 = 首启正常格，不许把旧位置的数据根搬过来",
  );
  assert.deepEqual(warnings, []);
});

// ---------- 变异审计补格（K1 / K11 / K12 / K13a / K13b） ----------

test("P-469 K1 顶层 readdir=[]：判 empty，不许当 usable", () => {
  const empty = makeDir("probe", "totally-empty");
  const probe = probeProductDirectory(empty, { fsImpl: fs });
  assert.equal(
    probe.status,
    DIR_STATUS.EMPTY,
    "顶层 0 条目也是空壳；不能因为「没有任何子目录」就当成可用",
  );
});

test("P-469 K11 home 与 LOCALAPPDATA 同源：不生成回退候选", () => {
  const caseRoot = path.join(tempRoot, "resolve", "same-source");
  const homeDir = path.join(caseRoot, "home");
  const localAppDataDir = path.join(homeDir, "AppData", "Local");
  const primaryDataDir = path.join(localAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME);
  makeEmptyShellAt(primaryDataDir);

  const { warnings, logger } = makeCollectingLogger();
  const roots = resolveDataRoots(
    makeFakeElectron(
      path.join(caseRoot, "roaming"),
      path.join(caseRoot, "documents"),
    ),
    { LOCALAPPDATA: localAppDataDir },
    { fsImpl: fs, logger, homeDir, platform: "win32" },
  );

  assert.equal(roots.dataDir, primaryDataDir);
  assert.equal(
    warnings.length,
    2,
    `同源时应只有「主候选空壳」＋「全部不可用」两条 warning：${JSON.stringify(warnings)}`,
  );
  assert.ok(
    warnings.every((warning) => !warning.includes("回退")),
    "同源时不得把主候选自己当回退候选再探测",
  );
});

test("P-469 K12 resolveDataRoots 全候选空壳：dataDir 回主候选＋显式 warning", () => {
  const caseRoot = path.join(tempRoot, "resolve", "all-empty");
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

  const { warnings, logger } = makeCollectingLogger();
  const roots = resolveDataRoots(
    makeFakeElectron(
      path.join(caseRoot, "roaming"),
      path.join(caseRoot, "documents"),
    ),
    { LOCALAPPDATA: localAppDataDir },
    { fsImpl: fs, logger, homeDir, platform: "win32" },
  );
  const warningText = warnings.join("\n");

  assert.equal(
    roots.dataDir,
    primaryDataDir,
    "选择层返回 null 后，解析层必须回落到主候选（按空目录继续）",
  );
  assert.match(warningText, /候选全部为空壳\/不可列/);
  assert.match(warningText, /按空目录继续/);
  assert.match(warningText, /未删除任何内容/);
  assert.ok(
    warnings.some((warning) => warning.includes(primaryDataDir)),
    "warning 必须点名主候选",
  );
  assert.ok(
    warnings.some((warning) => warning.includes(fallbackDataDir)),
    "warning 必须点名回退候选",
  );
  assert.ok(fs.existsSync(primaryDataDir) && fs.existsSync(fallbackDataDir), "不得删除空壳");
});

test("P-469 K13a 扫描深度边界：第 6 层目录里的文件算有，第 7 层不算", () => {
  const depth6Root = makeDir("probe", "depth-6-root");
  let depth6Dir = depth6Root;
  for (let level = 1; level <= 6; level += 1) {
    depth6Dir = path.join(depth6Dir, `level-${level}`);
    fs.mkdirSync(depth6Dir);
  }
  fs.writeFileSync(path.join(depth6Dir, "far-file.txt"), "x", "utf8");
  assert.equal(
    probeProductDirectory(depth6Root, { fsImpl: fs }).status,
    DIR_STATUS.USABLE,
    "第 6 层目录里的文件仍应在扫描深度内",
  );

  const depth7Root = makeDir("probe", "depth-7-root");
  let depth7Dir = depth7Root;
  for (let level = 1; level <= 7; level += 1) {
    depth7Dir = path.join(depth7Dir, `level-${level}`);
    fs.mkdirSync(depth7Dir);
  }
  fs.writeFileSync(path.join(depth7Dir, "too-far-file.txt"), "x", "utf8");
  assert.equal(
    probeProductDirectory(depth7Root, { fsImpl: fs }).status,
    DIR_STATUS.EMPTY,
    "第 7 层目录里的文件超出深度预算，必须保守判空壳",
  );
});

test("P-469 K13b 条目预算 2000 边界：第 2000 条文件可见，第 2001 条不再扫描", () => {
  const fakeRoot = path.join(tempRoot, "probe", "budget-boundary");
  const makeDirent = (name, isFile) => ({
    name,
    isFile: () => isFile,
    isDirectory: () => !isFile,
  });
  const makeEntries = (count, fileIndex) =>
    Array.from({ length: count }, (_, index) =>
      makeDirent(`entry-${index}`, index === fileIndex - 1),
    );
  const makeListingFs = (entries) => ({
    readdirSync(target) {
      // 只有假根返回这层条目；子目录一律空（预算只数条目，不数递归层）。
      return path.resolve(target) === path.resolve(fakeRoot) ? entries : [];
    },
  });

  const fileAt2000 = probeProductDirectory(fakeRoot, {
    fsImpl: makeListingFs(makeEntries(2000, 2000)),
  });
  assert.equal(
    fileAt2000.status,
    DIR_STATUS.USABLE,
    "第 2000 条文件仍在预算内，必须判 usable",
  );

  const fileAt2001 = probeProductDirectory(fakeRoot, {
    fsImpl: makeListingFs(makeEntries(2001, 2001)),
  });
  assert.equal(
    fileAt2001.status,
    DIR_STATUS.EMPTY,
    "第 2001 条文件超出 2000 条目预算，必须保守判空壳",
  );
});
