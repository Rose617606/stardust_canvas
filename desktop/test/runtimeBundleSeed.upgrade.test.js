"use strict";

/**
 * P-248 脏机升级：随包 seed 必须让旧 runtime 退场（node:test，零依赖）。
 *
 * ## 现场（d8 2026-10-25，L20 脏机）
 *
 * `%LOCALAPPDATA%\StardustCanvas\cache\comfyui`（= `<dataDir>/comfyui`）里已有旧安装：
 * `backend/current.json` 指向 0.1.11 的版本目录（现场路径 `bdEJUdw`）、该目录有
 * `.ready`、日志名 `backend-0.1.11.log`。起候选 app（清单
 * `0.1.12-p217b-candidate`）后 `POST /api/runtime/comfyui/start` 202 → failed
 * `后端在就绪前退出（exit 1）`——真正被拉起的仍是 **0.1.11**；没有 6006/18188。
 *
 * ## 被测真函数
 *
 * `desktop/main.js` 的 `seedRuntimeBundle`（P-217b）。夹具全部是真临时目录、
 * 真 gzip+ustar tar、真清单 JSON；不 mock seed 逻辑。
 *
 * ## 判定口径：为什么「清单换了」不等于「升级成功」
 *
 * 运行时管家判「已安装」只看两样：`backend/current.json` 可解析 **且** 指针目录里
 * 有 `.ready`（`src/comfyui_backend/manager.py` 的 `_read_current_pointer` /
 * `_is_installed`）。它**不比**清单 identity。所以脏机上只换
 * `<dataDir>/comfyui/backend-bundle.json` 不会改变启动目标：
 * `_default_start_impl` 仍按旧指针拉起 0.1.11。
 *
 * 升级过关的判据 = **旧 0.1.11 不再是 active runtime**，两种收场都算：
 *   1. 指针消失（管家判未安装 → 前端按新清单走 install）；
 *   2. 指针改指 0.1.12（version 与目录都不是旧的）。
 * 历史版本目录 / venv 是删、是隔离备份，本测试不预设（实现可自选），但**不能再被
 * 指针选中**。这条口径按真实现象写，不是按某个修法写。
 *
 * ★ 红先行：第 ① 格按现行实现会红——seed 只换清单，`current.json` 与旧
 *   `bdEJUdw/.ready` 原样留着。这就是 P-248 的复现证据；不要放宽断言、不要在
 *   测试里替产品做升级。
 *
 * 覆盖缺口（本文件测不到，见交付回执）：Electron 真启动、真 `%LOCALAPPDATA%`
 * 路径、真 venv/pip 安装、GPU 探测；这些属于 Python 安装链与真机验收。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const zlib = require("node:zlib");
const { pathToFileURL } = require("node:url");

const { seedRuntimeBundle } = require("../main.js");

// ---------- 现场口径常量 ----------

const NEW_RUNTIME_VERSION = "0.1.12-p217b-candidate";
const NEW_RUNTIME_BUILD_ID = "p217b-cu126-20261024";
const OLD_RUNTIME_VERSION = "0.1.11";
const OLD_RUNTIME_BUILD_ID = "build-20260904043839";
// 现场路径（`current.json.directory`）。manager 明确允许指针目录名不等于当前
// 哈希算法的产物（`_read_current_pointer`：「夹具/历史版本可以带自己的目录名」），
// 所以这里照现场值钉住，不拿算法重算。
const OLD_RUNTIME_DIRECTORY = "bdEJUdw";

const TARGET_KEY = "win32-x64-nvidia-cuda12";
const TARGET_RUNTIME = "cuda12";
// P-249 前：清单/指针都带 `--enable-manager`；P-249 后随包清单已去掉。
const OLD_LAUNCH_ARGS = ["--enable-manager"];
const NEW_LAUNCH_ARGS = [];

const MANIFEST_NAME = "backend-bundle.json";
const ARCHIVE_FILE_NAME = "comfyui-backend-candidate.tar.gz";
const READY_MARKER_NAME = ".ready";
const CURRENT_POINTER_NAME = "current.json";
const INSTALL_STATE_NAME = "install-state.json";
const STAGING_SUFFIX = ".tmp";
const STAGING_CLAIM_SUFFIX = ".tmp.lock";
const STARDUST_C_DIR_NAME = ".stardust-c";
const COMFYUI_RUNTIME_DIR_NAME = "comfyui";
const BACKEND_DIR_NAME = "backend";
const LOGS_DIR_NAME = "logs";
const OLD_LOG_FILE_NAME = `backend-${OLD_RUNTIME_VERSION}.log`;

const CDN_DOMESTIC = "https://cdn.example.invalid/domestic.tar.gz";
const CDN_OVERSEAS = "https://cdn.example.invalid/overseas.tar.gz";

const WORKFLOW_FILES = {
  "h3_lipsync.json": '{"id":"h3_lipsync"}',
  "h3_lipsync.manifest.json": '{"id":"h3_lipsync","files":[]}',
  "qwen_image_edit.json": '{"id":"qwen_image_edit"}',
};

const TAR_BLOCK_SIZE = 512;

// ---------- 夹具 ----------

function makeTempRoot() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "runtime-bundle-upgrade-"));
}

/**
 * 与 `startApplication` 的真实调用同形：`workflowRootDir` 就是 `dataDir`
 * （`desktop/main.js` 里 `seedRuntimeBundle({..., dataDir: roots.dataDir,
 * workflowRootDir: roots.dataDir})`）。`dataDir` 对应
 * `%LOCALAPPDATA%\StardustCanvas\cache`。
 */
function makeLayout(root) {
  const dataDir = path.join(root, "data");
  const comfyuiDir = path.join(dataDir, COMFYUI_RUNTIME_DIR_NAME);
  const backendDir = path.join(comfyuiDir, BACKEND_DIR_NAME);
  return {
    resourcesPath: path.join(root, "resources"),
    dataDir,
    homeDir: path.join(root, "home"),
    comfyuiDir,
    backendDir,
    logsDir: path.join(comfyuiDir, LOGS_DIR_NAME),
    manifestTarget: path.join(comfyuiDir, MANIFEST_NAME),
    workflowsTarget: path.join(dataDir, "comfyui-workflows"),
    pointerPath: path.join(backendDir, CURRENT_POINTER_NAME),
  };
}

function sha256Hex(bytes) {
  return crypto.createHash("sha256").update(bytes).digest("hex");
}

function tarOctal(value, width) {
  return `${value.toString(8).padStart(width - 1, "0")}\0`;
}

function buildTarHeader(name, sizeBytes) {
  const header = Buffer.alloc(TAR_BLOCK_SIZE, 0);
  header.write(name, 0, 100, "utf8");
  header.write(tarOctal(0o644, 8), 100, 8);
  header.write(tarOctal(0, 8), 108, 8);
  header.write(tarOctal(0, 8), 116, 8);
  header.write(tarOctal(sizeBytes, 12), 124, 12);
  header.write(tarOctal(0, 12), 136, 12);
  // 校验和先按「8 个空格」占位算，再回填 6 位八进制 + NUL + 空格（ustar 惯例）。
  header.write("        ", 148, 8);
  header.write("0", 156, 1);
  header.write("ustar\0", 257, 6);
  header.write("00", 263, 2);
  let checksum = 0;
  for (const byte of header) {
    checksum += byte;
  }
  header.write(`${checksum.toString(8).padStart(6, "0")}\0 `, 148, 8);
  return header;
}

function readTarField(header, offset, length) {
  return header
    .subarray(offset, offset + length)
    .toString("utf8")
    .replace(/\0.*$/s, "")
    .trim();
}

/**
 * 复核 tar：逐头校验 checksum/尺寸/内容，尾随两个全零块。夹具必须是**真 tar**，
 * 否则「真 tar/manifest」的取证就只剩文件名在撑场面。
 */
function verifyTarGz(archiveBytes, expectedEntries) {
  const tarBytes = zlib.gunzipSync(archiveBytes);
  let offset = 0;
  const parsed = [];
  while (offset + TAR_BLOCK_SIZE <= tarBytes.length) {
    const header = tarBytes.subarray(offset, offset + TAR_BLOCK_SIZE);
    if (header.every((byte) => byte === 0)) {
      break;
    }
    assert.equal(header.subarray(257, 262).toString("utf8"), "ustar", "tar 头不是 ustar");
    const name = readTarField(header, 0, 100);
    const size = Number.parseInt(readTarField(header, 124, 12), 8);
    const declaredChecksum = Number.parseInt(readTarField(header, 148, 8), 8);
    const checksumView = Buffer.from(header);
    checksumView.fill(0x20, 148, 156);
    let actualChecksum = 0;
    for (const byte of checksumView) {
      actualChecksum += byte;
    }
    assert.equal(actualChecksum, declaredChecksum, `tar 头 checksum 不符：${name}`);
    offset += TAR_BLOCK_SIZE;
    const body = tarBytes.subarray(offset, offset + size);
    parsed.push([name, body.toString("utf8")]);
    offset += size + ((TAR_BLOCK_SIZE - (size % TAR_BLOCK_SIZE)) % TAR_BLOCK_SIZE);
  }
  assert.deepEqual(parsed, expectedEntries, "tar 内容与夹具声明不符");
  assert.equal(
    tarBytes.subarray(offset, offset + TAR_BLOCK_SIZE * 2).every((byte) => byte === 0),
    true,
    "tar 结尾缺两个全零块",
  );
  return tarBytes;
}

/** 造真正的 gzip + ustar tar.gz（不是任意字节），返回 gzip 后的 Buffer。 */
function buildTarGz(entries) {
  const chunks = [];
  for (const [name, content] of entries) {
    const body = Buffer.from(content, "utf8");
    chunks.push(buildTarHeader(name, body.length));
    chunks.push(body);
    const padding = (TAR_BLOCK_SIZE - (body.length % TAR_BLOCK_SIZE)) % TAR_BLOCK_SIZE;
    chunks.push(Buffer.alloc(padding, 0));
  }
  // 归档结束 = 两个全零块。
  chunks.push(Buffer.alloc(TAR_BLOCK_SIZE * 2, 0));
  const archiveBytes = zlib.gzipSync(Buffer.concat(chunks));
  verifyTarGz(archiveBytes, entries);
  return archiveBytes;
}

function makeBundleManifest({
  version,
  buildId,
  fileName,
  sha256,
  sizeBytes,
  urls,
  launchArgs,
  targetKey = TARGET_KEY,
}) {
  return `${JSON.stringify(
    {
      schemaVersion: 3,
      version,
      frontendVersion: "0.3.1",
      targets: {
        [targetKey]: {
          status: "published",
          runtime: TARGET_RUNTIME,
          bundle: {
            schemaVersion: 3,
            target: targetKey,
            version,
            buildId,
            file: fileName,
            sha256,
            sizeBytes,
            installedBytes: sizeBytes,
            launchArgs,
            urls,
          },
        },
      },
    },
    null,
    2,
  )}\n`;
}

/** 随包新 bundle：真 tar + 真清单 + 工作流。 */
function writeNewBundle(layout) {
  const bundleRoot = path.join(layout.resourcesPath, "runtime-bundle");
  const workflowsSource = path.join(bundleRoot, "comfyui-workflows");
  fs.mkdirSync(workflowsSource, { recursive: true });

  const archiveBytes = buildTarGz([
    ["ComfyUI/main.py", "print('comfyui 0.1.12')\n"],
    ["ComfyUI/comfyui_version.py", "version = '0.1.12'\n"],
    ["requirements.txt", "torch==2.6.0\n"],
  ]);

  const archivePath = path.join(bundleRoot, ARCHIVE_FILE_NAME);
  fs.writeFileSync(archivePath, archiveBytes);

  const manifestText = makeBundleManifest({
    version: NEW_RUNTIME_VERSION,
    buildId: NEW_RUNTIME_BUILD_ID,
    fileName: ARCHIVE_FILE_NAME,
    sha256: sha256Hex(archiveBytes),
    sizeBytes: archiveBytes.length,
    urls: { domestic: CDN_DOMESTIC, overseas: CDN_OVERSEAS },
    launchArgs: NEW_LAUNCH_ARGS,
  });
  fs.writeFileSync(path.join(bundleRoot, MANIFEST_NAME), manifestText);
  for (const [name, content] of Object.entries(WORKFLOW_FILES)) {
    fs.writeFileSync(path.join(workflowsSource, name), content);
  }
  return { archivePath, archiveBytes, manifestText };
}

/** 旧机清单：0.1.11 × CDN URL（现场候选安装之前留下的形态）。 */
function writeOldManifest(layout) {
  const manifestText = makeBundleManifest({
    version: OLD_RUNTIME_VERSION,
    buildId: OLD_RUNTIME_BUILD_ID,
    fileName: "comfyui-backend-old-cdn.tar.gz",
    sha256: "b".repeat(64),
    sizeBytes: 3305551891,
    urls: { domestic: CDN_DOMESTIC, overseas: CDN_OVERSEAS },
    launchArgs: OLD_LAUNCH_ARGS,
  });
  fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
  fs.writeFileSync(layout.manifestTarget, manifestText);
  return manifestText;
}

/**
 * 只写随包清单（无本地 tar）的 CDN 夹具，供多 target / 指针键对齐用。
 * entries: Array<{targetKey, version, buildId, launchArgs}>。
 */
function writeCdnBundleSource(layout, entries) {
  const bundleRoot = path.join(layout.resourcesPath, "runtime-bundle");
  const workflowsSource = path.join(bundleRoot, "comfyui-workflows");
  fs.mkdirSync(workflowsSource, { recursive: true });
  const targets = {};
  for (const entry of entries) {
    targets[entry.targetKey] = {
      status: "published",
      runtime: TARGET_RUNTIME,
      bundle: {
        schemaVersion: 3,
        target: entry.targetKey,
        version: entry.version,
        buildId: entry.buildId,
        file: `${entry.targetKey}.tar.gz`,
        sha256: "d".repeat(64),
        sizeBytes: 1024,
        installedBytes: 1024,
        launchArgs: entry.launchArgs,
        urls: { domestic: CDN_DOMESTIC, overseas: CDN_OVERSEAS },
      },
    };
  }
  const manifestText = `${JSON.stringify(
    {
      schemaVersion: 3,
      version: entries[0].version,
      frontendVersion: "0.3.1",
      targets,
    },
    null,
    2,
  )}\n`;
  fs.writeFileSync(path.join(bundleRoot, MANIFEST_NAME), manifestText);
  for (const [name, content] of Object.entries(WORKFLOW_FILES)) {
    fs.writeFileSync(path.join(workflowsSource, name), content);
  }
  return manifestText;
}

/**
 * 照 `installer.bundle_directory` 的算法造一个忠实的版本目录名（仅用于夹具：
 * 让「0.1.12 已装好」的形状和真安装一致）。
 */
function bundleDirectory(version, buildId, target) {
  const identity = Buffer.from(`${version}\0${buildId}\0${target}`, "utf8");
  const digest = crypto.createHash("sha256").update(identity).digest();
  return `b${digest.subarray(0, 4).toString("base64url")}`;
}

/**
 * 造一套已安装 runtime（`installer.write_current_pointer` +
 * `write_install_state` + `.ready` 的落盘形状）。
 */
function writeInstalledRuntime(
  layout,
  {
    version,
    buildId,
    directory,
    launchArgs = OLD_LAUNCH_ARGS,
    ready = true,
    writePointer = true,
    phase = "ready",
  },
) {
  const versionDir = path.join(layout.backendDir, directory);
  fs.mkdirSync(path.join(versionDir, "ComfyUI"), { recursive: true });
  fs.writeFileSync(
    path.join(versionDir, "ComfyUI", "main.py"),
    `print('comfyui ${version}')\n`,
  );
  if (ready) {
    fs.writeFileSync(path.join(versionDir, READY_MARKER_NAME), "1700000000.0");
  }
  fs.writeFileSync(
    path.join(layout.backendDir, INSTALL_STATE_NAME),
    JSON.stringify({
      version,
      buildId,
      target: TARGET_KEY,
      phase,
      code: ready ? "" : "install-failed",
      message: ready ? "" : "夹具：旧安装未完成",
      updatedAt: 1700000000.0,
      archiveSha256: "c".repeat(64),
    }),
  );
  if (writePointer) {
    fs.writeFileSync(
      layout.pointerPath,
      JSON.stringify({
        version,
        target: TARGET_KEY,
        buildId,
        directory,
        launchArgs,
      }),
    );
  }
  return { versionDir };
}

/** 现场旧日志名：`logs/backend-<version>.log`。 */
function writeOldRuntimeLog(layout) {
  fs.mkdirSync(layout.logsDir, { recursive: true });
  const logPath = path.join(layout.logsDir, OLD_LOG_FILE_NAME);
  fs.writeFileSync(logPath, "旧运行时启动失败：后端在就绪前退出（exit 1）\n");
  return logPath;
}

/** 崩溃/半装残留：staging 目录 + 所有权锁 + Windows venv home（`.stardust-c`）。 */
function writeStagingResidue(layout, directory) {
  const stagingDir = path.join(layout.backendDir, `${directory}${STAGING_SUFFIX}`);
  fs.mkdirSync(path.join(stagingDir, "ComfyUI"), { recursive: true });
  fs.writeFileSync(path.join(stagingDir, "ComfyUI", "main.py"), "# 半解压残留\n");
  const claimPath = path.join(
    layout.backendDir,
    `${directory}${STAGING_SUFFIX}${STAGING_CLAIM_SUFFIX}`,
  );
  fs.writeFileSync(claimPath, "999999\n");
  const hubDirectory = path.join(layout.homeDir, STARDUST_C_DIR_NAME, directory);
  fs.mkdirSync(path.join(hubDirectory, "Scripts"), { recursive: true });
  fs.writeFileSync(path.join(hubDirectory, "Scripts", "python.exe"), "half-venv");
  return { stagingDir, claimPath, hubDirectory };
}

/**
 * 读「应用真正会启动哪个 runtime」——照 `manager._read_current_pointer` +
 * `_is_installed` 的判据（指针可解析 且 指针目录里有 `.ready`），不是重抄 seed。
 */
function readInstalledRuntime(layout) {
  if (!fs.existsSync(layout.pointerPath)) {
    return { exists: false, pointer: null, installed: false, ready: false, versionDir: null };
  }
  let pointer = null;
  try {
    pointer = JSON.parse(fs.readFileSync(layout.pointerPath, "utf8"));
  } catch {
    return { exists: true, pointer: null, installed: false, ready: false, versionDir: null };
  }
  const versionDir = path.join(layout.backendDir, String(pointer.directory ?? ""));
  const ready = fs.existsSync(path.join(versionDir, READY_MARKER_NAME));
  return {
    exists: true,
    pointer,
    installed: ready && fs.existsSync(versionDir),
    ready,
    versionDir,
  };
}

/** 目录树的相对路径 → sha256；用于证明 seed「一个字节都没动」。 */
function hashTree(root) {
  const result = {};
  if (!fs.existsSync(root)) {
    return result;
  }
  const walk = (directory, prefix) => {
    const entries = fs
      .readdirSync(directory, { withFileTypes: true })
      .sort((left, right) => left.name.localeCompare(right.name));
    for (const entry of entries) {
      const relative = prefix === "" ? entry.name : `${prefix}/${entry.name}`;
      const absolute = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        result[relative] = "dir";
        walk(absolute, relative);
      } else {
        result[relative] = sha256Hex(fs.readFileSync(absolute));
      }
    }
  };
  walk(root, "");
  return result;
}

function makeFakeLogger() {
  const calls = { info: [], warn: [], error: [] };
  return {
    calls,
    info: (message) => calls.info.push(message),
    warn: (message) => calls.warn.push(message),
    error: (message, error) => calls.error.push({ message, error }),
  };
}

function seedOnce(layout, overrides = {}) {
  const logger = makeFakeLogger();
  const summary = seedRuntimeBundle({
    isPackaged: true,
    resourcesPath: layout.resourcesPath,
    dataDir: layout.dataDir,
    workflowRootDir: layout.dataDir,
    logger,
    ...overrides,
  });
  return { summary, logger };
}

function readManifestBundle(layout) {
  const manifest = JSON.parse(fs.readFileSync(layout.manifestTarget, "utf8"));
  return manifest.targets[TARGET_KEY].bundle;
}

// ---------- ① 脏机升级：P-248 现场（本格应红） ----------

test("① 脏机升级：旧 0.1.11 已装 + 新 bundle 0.1.12 → 旧 runtime 必须退场（P-248 现场）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    writeInstalledRuntime(layout, {
      version: OLD_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
      ready: true,
    });
    const oldLogPath = writeOldRuntimeLog(layout);
    const { archivePath } = writeNewBundle(layout);

    // 前置：脏机状态确实是「旧 CDN 清单 + 旧指针 + 旧 .ready + backend-0.1.11.log」。
    assert.equal(readManifestBundle(layout).version, OLD_RUNTIME_VERSION);
    const before = readInstalledRuntime(layout);
    assert.equal(before.pointer.version, OLD_RUNTIME_VERSION);
    assert.equal(before.installed, true);
    assert.equal(fs.existsSync(oldLogPath), true);

    const { summary } = seedOnce(layout);

    // seed 的现行职责（这部分今天已绿）：清单换成 0.1.12 的本地 tar 指向。
    const bundle = readManifestBundle(layout);
    assert.equal(bundle.version, NEW_RUNTIME_VERSION);
    assert.equal(summary.manifestReplaced, true);
    const expectedUrl = pathToFileURL(archivePath).href;
    assert.equal(bundle.urls.domestic, expectedUrl, "domestic 未指向随包 tar");
    assert.equal(bundle.urls.overseas, expectedUrl, "overseas 未指向随包 tar");

    // P-248 判据：seed 之后，旧 0.1.11 不能再是 active runtime。
    const runtime = readInstalledRuntime(layout);
    const oldVersionDir = path.join(layout.backendDir, OLD_RUNTIME_DIRECTORY);
    const oldRuntimeRetired =
      runtime.exists === false ||
      (runtime.pointer !== null &&
        runtime.pointer.version === NEW_RUNTIME_VERSION &&
        path.basename(runtime.versionDir) !== OLD_RUNTIME_DIRECTORY);

    const diagnosis = [
      "P-248 复现：seed 只升级了清单，旧 runtime 仍是 active。",
      `清单已到 ${bundle.version}${summary.manifestReplaced ? "（manifestReplaced=true）" : ""}；`,
      `但 current.json=${runtime.exists ? JSON.stringify(runtime.pointer) : "（缺失）"}，`,
      `历史版本目录 ${OLD_RUNTIME_DIRECTORY} ${fs.existsSync(oldVersionDir) ? "仍在盘上" : "不在盘上"}，`,
      `.ready=${runtime.ready}。`,
      "manager._read_current_pointer/_is_installed 只认「指针 + .ready」，不比清单 identity，",
      "因此 /api/runtime/comfyui/start 仍会拉起 0.1.11，",
      `日志就是 ${OLD_LOG_FILE_NAME}（现场 exit 1，无 6006/18188）。`,
      "升级要求：指针消失（判未安装→按新清单重装），或改指 0.1.12 且目录不是旧的。",
    ].join("");

    assert.ok(oldRuntimeRetired, diagnosis);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ② 同 identity：跳过，不得重写/不得使旧安装失效 ----------

test("② 同 identity：目标已是 0.1.12 + 指针就位 → seed 跳过，安装树与指针字节不变", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeNewBundle(layout);
    // 首跑：清单 URL 改写为指向本机随包 tar；随后模拟「0.1.12 已安装完成」。
    seedOnce(layout);
    const newDirectory = bundleDirectory(
      NEW_RUNTIME_VERSION,
      NEW_RUNTIME_BUILD_ID,
      TARGET_KEY,
    );
    writeInstalledRuntime(layout, {
      version: NEW_RUNTIME_VERSION,
      buildId: NEW_RUNTIME_BUILD_ID,
      directory: newDirectory,
      launchArgs: NEW_LAUNCH_ARGS,
      ready: true,
    });

    const manifestBefore = fs.readFileSync(layout.manifestTarget, "utf8");
    const pointerBefore = fs.readFileSync(layout.pointerPath);
    const backendBefore = hashTree(layout.backendDir);

    const { summary } = seedOnce(layout);

    assert.equal(summary.manifestReplaced, false, "同 identity 不得算替换");
    assert.equal(summary.manifestRewritten, false, "同 identity 不得重写清单");
    assert.equal(summary.copied.length, 0, "同 identity 不应再复制任何件");
    assert.ok(
      summary.skippedExisting.includes(MANIFEST_NAME),
      `清单应进 skippedExisting；实际：${JSON.stringify(summary.skippedExisting)}`,
    );
    assert.equal(
      summary.skippedExisting.length,
      1 + Object.keys(WORKFLOW_FILES).length,
      "清单 + 全部工作流都应跳过",
    );
    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), manifestBefore);
    assert.deepEqual(
      fs.readFileSync(layout.pointerPath),
      pointerBefore,
      "同 identity 时 seed 不得动 current.json（否则已装好的机器会被无故要求重装）",
    );
    assert.deepEqual(hashTree(layout.backendDir), backendBefore, "同 identity 不得改安装树字节");
    assert.equal(summary.pointerInvalidated, false, "同 identity 不得判指针失效");
    assert.equal(summary.pointerInvalidatedFrom, null);
    assert.equal(summary.pointerLaunchArgsRewritten, false);
    assert.equal(summary.pointerLaunchArgsFrom, null);

    const runtime = readInstalledRuntime(layout);
    assert.equal(runtime.pointer.version, NEW_RUNTIME_VERSION);
    assert.equal(runtime.installed, true);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ③ 旧 runtime 不完整 + staging/.stardust-c 残留 ----------

test("③ 旧 runtime 不完整 + staging/.stardust-c 残留：seed 不抛、不碰 installer 所有的树", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    // 旧安装没写完：无 .ready、无 current.json，只留下半解压的方向。
    writeInstalledRuntime(layout, {
      version: OLD_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
      ready: false,
      writePointer: false,
      phase: "failed",
    });
    const residue = writeStagingResidue(layout, OLD_RUNTIME_DIRECTORY);
    const oldLogPath = writeOldRuntimeLog(layout);
    writeNewBundle(layout);

    const backendBefore = hashTree(layout.backendDir);
    const hubBefore = hashTree(path.join(layout.homeDir, STARDUST_C_DIR_NAME));

    // seed 不拥有安装树（归属见 `installer._claim_staging` / `_reconcile_target`），
    // 不得因为 staging/半装残留抛错或擅自清理。
    let summary = null;
    assert.doesNotThrow(() => {
      ({ summary } = seedOnce(layout));
    }, "seed 不得因旧安装/staging 残留抛错");

    assert.deepEqual(summary.failed, [], `seed 不应有失败项：${JSON.stringify(summary.failed)}`);
    const bundle = readManifestBundle(layout);
    assert.equal(bundle.version, NEW_RUNTIME_VERSION);
    assert.equal(summary.manifestReplaced, true);
    assert.deepEqual(
      hashTree(layout.backendDir),
      backendBefore,
      "seed 不得改写/清理 backend 安装树（staging 归属 installer，P-221 H2）",
    );
    assert.deepEqual(
      hashTree(path.join(layout.homeDir, STARDUST_C_DIR_NAME)),
      hubBefore,
      "seed 不得碰 .stardust-c venv 残留",
    );
    assert.equal(fs.existsSync(residue.stagingDir), true, "staging 目录被擅自动了");
    assert.equal(fs.existsSync(residue.claimPath), true, "staging 所有权锁被擅自动了");
    assert.equal(fs.existsSync(oldLogPath), true, "旧日志被删了（应保留现场证据）");
    assert.equal(
      readInstalledRuntime(layout).exists,
      false,
      "无 current.json → manager 判未安装，前端才会按新清单重装",
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ④ 干净目标：对照组，证明本文件的断言不是「永远红」 ----------

test("④ 干净目标（无旧 runtime）：seed 正常落 0.1.12 清单与工作流，不建 installer 目录", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const { archivePath } = writeNewBundle(layout);

    const { summary } = seedOnce(layout);

    assert.equal(summary.failed.length, 0);
    assert.equal(summary.copied.length, 1 + Object.keys(WORKFLOW_FILES).length);
    assert.equal(summary.skippedExisting.length, 0);

    const bundle = readManifestBundle(layout);
    const expectedUrl = pathToFileURL(archivePath).href;
    assert.equal(bundle.version, NEW_RUNTIME_VERSION);
    assert.equal(bundle.buildId, NEW_RUNTIME_BUILD_ID);
    assert.equal(bundle.urls.domestic, expectedUrl);
    assert.equal(bundle.urls.overseas, expectedUrl);
    assert.equal(summary.manifestRewritten, true);
    assert.equal(summary.localArchive, archivePath);

    for (const [name, content] of Object.entries(WORKFLOW_FILES)) {
      assert.equal(
        fs.readFileSync(path.join(layout.workflowsTarget, name), "utf8"),
        content,
        `工作流未落位或内容不符：${name}`,
      );
    }
    assert.equal(
      fs.existsSync(layout.backendDir),
      false,
      "首启 seed 不得新建 installer 专属的 backend/ 目录",
    );
    assert.equal(readInstalledRuntime(layout).exists, false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑤ identity 变化：指针失效 → manager 判未安装（重装），旧数据原地保留 ----------

test("⑤ identity 变化：指针 0.1.11 → seed 删除指针，manager 判未安装走重装；旧目录/日志不删", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    writeInstalledRuntime(layout, {
      version: OLD_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
      ready: true,
    });
    const oldLogPath = writeOldRuntimeLog(layout);
    const oldMainPy = path.join(
      layout.backendDir,
      OLD_RUNTIME_DIRECTORY,
      "ComfyUI",
      "main.py",
    );
    writeNewBundle(layout);

    const { summary, logger } = seedOnce(layout);

    assert.equal(summary.manifestReplaced, true);
    assert.equal(summary.pointerInvalidated, true, "identity 变了却仍保留旧指针，manager 会拉起旧 runtime");
    assert.equal(
      summary.pointerInvalidatedFrom,
      `${OLD_RUNTIME_VERSION}/${OLD_RUNTIME_BUILD_ID}`,
    );
    assert.deepEqual(summary.failed, [], `seed 不应有失败项：${JSON.stringify(summary.failed)}`);
    assert.equal(fs.existsSync(layout.pointerPath), false, "旧 current.json 必须失效");

    // 照 manager._is_installed 的判据：无指针 = 未安装 → 前端按新清单走 install。
    const runtime = readInstalledRuntime(layout);
    assert.equal(runtime.exists, false);
    assert.equal(runtime.installed, false, "manager 应判未安装（走重装），不得继续拉起 0.1.11");

    // 「指针失效」不等于「删用户数据」：历史版本目录、.ready、旧日志都留在盘上。
    assert.equal(fs.existsSync(oldMainPy), true, "旧 runtime 目录被擅自杀掉了");
    assert.equal(
      fs.existsSync(path.join(layout.backendDir, OLD_RUNTIME_DIRECTORY, READY_MARKER_NAME)),
      true,
      "旧 .ready 被擅自杀掉了",
    );
    assert.equal(fs.existsSync(oldLogPath), true, "旧日志被删了（应保留现场证据）");

    assert.ok(
      logger.calls.warn.some((line) => line.includes("旧 runtime 指针已失效")),
      `warn 未点名指针失效；实际：${JSON.stringify(logger.calls.warn)}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑥ 清单旧但指针已是新 identity：不得误杀好指针 ----------

test("⑥ 清单仍是旧的、指针已指向 0.1.12：seed 换清单，但保留指针（不误判失效）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    writeNewBundle(layout);
    const newDirectory = bundleDirectory(
      NEW_RUNTIME_VERSION,
      NEW_RUNTIME_BUILD_ID,
      TARGET_KEY,
    );
    // 用户已装好 0.1.12、清单还没跟上：这种情况重装是白费。
    writeInstalledRuntime(layout, {
      version: NEW_RUNTIME_VERSION,
      buildId: NEW_RUNTIME_BUILD_ID,
      directory: newDirectory,
      launchArgs: NEW_LAUNCH_ARGS,
      ready: true,
    });
    const pointerBefore = fs.readFileSync(layout.pointerPath);

    const { summary } = seedOnce(layout);

    assert.equal(summary.manifestReplaced, true);
    assert.equal(summary.pointerInvalidated, false);
    assert.deepEqual(summary.failed, []);
    assert.deepEqual(
      fs.readFileSync(layout.pointerPath),
      pointerBefore,
      "指针已是随包 identity，seed 不得动它",
    );
    const runtime = readInstalledRuntime(layout);
    assert.equal(runtime.pointer.version, NEW_RUNTIME_VERSION);
    assert.equal(runtime.installed, true);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑦ 没有 current.json：正常收场，不凭空建 backend/ ----------

test("⑦ 没有 current.json：seed 换清单正常结束（无 failed、不建 backend/）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    writeNewBundle(layout);

    const { summary, logger } = seedOnce(layout);

    assert.equal(summary.manifestReplaced, true);
    assert.deepEqual(summary.failed, []);
    assert.equal(summary.pointerInvalidated, false);
    assert.equal(summary.pointerInvalidatedFrom, null);
    assert.equal(fs.existsSync(layout.backendDir), false, "无指针不等于要建 installer 的目录");
    assert.equal(logger.calls.error.length, 0);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑧ current.json 坏 JSON：明确 failed、保留目标文件（不覆盖） ----------

test("⑧ current.json 坏 JSON：failed 点名指针、保留原字节；manager 仍判未安装", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    writeNewBundle(layout);
    fs.mkdirSync(layout.backendDir, { recursive: true });
    const brokenBytes = Buffer.from('{"version": "0.1.11", ', "utf8");
    fs.writeFileSync(layout.pointerPath, brokenBytes);

    const { summary, logger } = seedOnce(layout);

    assert.equal(summary.manifestReplaced, true, "指针坏不应挡住清单升级");
    assert.equal(summary.pointerInvalidated, false);
    const pointerFailure = summary.failed.find(
      (item) => item.label === CURRENT_POINTER_NAME,
    );
    assert.ok(
      pointerFailure,
      `failed 未点名 current.json：${JSON.stringify(summary.failed)}`,
    );
    assert.match(pointerFailure.message, /不可解析/);
    assert.deepEqual(
      fs.readFileSync(layout.pointerPath),
      brokenBytes,
      "坏指针必须原样保留，seed 不得覆盖/删除它",
    );
    assert.ok(
      logger.calls.error.some((line) => line.message.includes("版本指针不可解析")),
      `error 未点名坏指针；实际：${JSON.stringify(logger.calls.error)}`,
    );

    // manager._read_current_pointer 对坏 JSON 抛 current-pointer-invalid → 未安装。
    const runtime = readInstalledRuntime(layout);
    assert.equal(runtime.exists, true);
    assert.equal(runtime.pointer, null);
    assert.equal(runtime.installed, false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑨ 删除指针失败：明确 failed，不静默吞错 ----------

test("⑨ unlinkSync 失败：failed 点名 current.json、error 留证，指针原样保留", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    writeInstalledRuntime(layout, {
      version: OLD_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
      ready: true,
    });
    writeNewBundle(layout);
    const pointerBefore = fs.readFileSync(layout.pointerPath);
    const failingFs = {
      ...fs,
      unlinkSync() {
        throw new Error("EACCES: injected unlink failure");
      },
    };

    const { summary, logger } = seedOnce(layout, { fsImpl: failingFs });

    assert.equal(summary.manifestReplaced, true);
    assert.equal(summary.pointerInvalidated, false, "没删掉就不能谎称已失效");
    const pointerFailure = summary.failed.find(
      (item) => item.label === CURRENT_POINTER_NAME,
    );
    assert.ok(
      pointerFailure,
      `failed 未点名 current.json：${JSON.stringify(summary.failed)}`,
    );
    assert.match(pointerFailure.message, /删除过期 current\.json 失败/);
    assert.deepEqual(
      fs.readFileSync(layout.pointerPath),
      pointerBefore,
      "删除失败时指针必须原样保留",
    );
    assert.ok(
      logger.calls.error.some((line) =>
        line.message.includes("删除过期版本指针失败"),
      ),
      `error 未点名删除失败；实际：${JSON.stringify(logger.calls.error)}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑩ 同 identity + 旧 launchArgs：原子改写，不重装 ----------

test("⑩ 同 identity＋指针旧 launchArgs：原子改写为清单值，version/buildId/directory 不变", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeNewBundle(layout);
    // 首跑落清单（随包 launchArgs=[]），再模拟 P-249 前装好的同 identity 运行时。
    seedOnce(layout);
    const newDirectory = bundleDirectory(
      NEW_RUNTIME_VERSION,
      NEW_RUNTIME_BUILD_ID,
      TARGET_KEY,
    );
    writeInstalledRuntime(layout, {
      version: NEW_RUNTIME_VERSION,
      buildId: NEW_RUNTIME_BUILD_ID,
      directory: newDirectory,
      launchArgs: OLD_LAUNCH_ARGS,
      ready: true,
    });
    const pointerBefore = JSON.parse(fs.readFileSync(layout.pointerPath, "utf8"));

    const { summary, logger } = seedOnce(layout);

    assert.equal(summary.pointerInvalidated, false, "同 identity 不得删指针");
    assert.equal(summary.pointerLaunchArgsRewritten, true);
    assert.deepEqual(summary.pointerLaunchArgsFrom, OLD_LAUNCH_ARGS);
    assert.deepEqual(summary.failed, []);

    const pointerAfter = JSON.parse(fs.readFileSync(layout.pointerPath, "utf8"));
    assert.deepEqual(pointerAfter.launchArgs, NEW_LAUNCH_ARGS, "旧 flag 必须被清单值覆盖");
    assert.equal(pointerAfter.version, pointerBefore.version);
    assert.equal(pointerAfter.buildId, pointerBefore.buildId);
    assert.equal(pointerAfter.directory, pointerBefore.directory);
    assert.equal(pointerAfter.target, pointerBefore.target);
    assert.equal(
      fs.existsSync(`${layout.pointerPath}.tmp`),
      false,
      "原子改写不得留 .tmp",
    );
    assert.equal(readInstalledRuntime(layout).installed, true);
    assert.ok(
      logger.calls.info.some((line) => line.includes("launchArgs 已同步")),
      `info 未点名 launchArgs 同步；实际：${JSON.stringify(logger.calls.info)}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑪ 同 version、不同 buildId：仍是不同 identity ----------

test("⑪ version 同、buildId 不同：指针必须失效（identity 不是只看 version）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    writeNewBundle(layout);
    writeInstalledRuntime(layout, {
      version: NEW_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
      launchArgs: OLD_LAUNCH_ARGS,
      ready: true,
    });

    const { summary } = seedOnce(layout);

    assert.equal(summary.manifestReplaced, true);
    assert.equal(summary.pointerInvalidated, true, "buildId 不同却把旧 runtime 留下了");
    assert.equal(
      summary.pointerInvalidatedFrom,
      `${NEW_RUNTIME_VERSION}/${OLD_RUNTIME_BUILD_ID}`,
    );
    assert.equal(summary.pointerLaunchArgsRewritten, false);
    assert.equal(fs.existsSync(layout.pointerPath), false);
    assert.deepEqual(summary.failed, []);
    assert.equal(readInstalledRuntime(layout).installed, false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑫ 多 target：按 pointer.target 对齐，不按清单首键 ----------

test("⑫ 多 target：pointer.target=cuda13、清单首键 cuda12 → 按 cuda13 比对，不误删", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeOldManifest(layout);
    const cuda13Key = "win32-x64-nvidia-cuda13";
    writeCdnBundleSource(layout, [
      {
        targetKey: TARGET_KEY,
        version: "9.9.9-other-target",
        buildId: "other-target-build",
        launchArgs: [],
      },
      {
        targetKey: cuda13Key,
        version: NEW_RUNTIME_VERSION,
        buildId: NEW_RUNTIME_BUILD_ID,
        launchArgs: NEW_LAUNCH_ARGS,
      },
    ]);
    fs.mkdirSync(layout.backendDir, { recursive: true });
    const versionDir = path.join(layout.backendDir, "c13dir");
    fs.mkdirSync(versionDir, { recursive: true });
    fs.writeFileSync(path.join(versionDir, READY_MARKER_NAME), "1700000000.0");
    fs.writeFileSync(
      layout.pointerPath,
      JSON.stringify({
        version: NEW_RUNTIME_VERSION,
        target: cuda13Key,
        buildId: NEW_RUNTIME_BUILD_ID,
        directory: "c13dir",
        launchArgs: NEW_LAUNCH_ARGS,
      }),
    );
    const pointerBefore = fs.readFileSync(layout.pointerPath);

    const { summary } = seedOnce(layout);

    // 首键 cuda12 identity 不同 → 清单被替换；但指针对的是 cuda13，identity 相同。
    assert.equal(summary.manifestReplaced, true);
    assert.equal(
      summary.pointerInvalidated,
      false,
      "按首键 cuda12 比会误删 cuda13 的好指针",
    );
    assert.deepEqual(summary.failed, []);
    assert.deepEqual(fs.readFileSync(layout.pointerPath), pointerBefore);
    assert.equal(readInstalledRuntime(layout).installed, true);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑬ skip 分支：清单已同 identity，指针旧 → 仍要 reconcile ----------

test("⑬ skip 分支（清单已是同 identity）+ 指针旧：reconcile 仍执行并失效", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeNewBundle(layout);
    // 首跑把清单 + URL 落成随包 identity（此时无指针）。
    seedOnce(layout);
    writeInstalledRuntime(layout, {
      version: OLD_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
      ready: true,
    });

    const { summary } = seedOnce(layout);

    assert.equal(summary.manifestReplaced, false);
    assert.ok(
      summary.skippedExisting.includes(MANIFEST_NAME),
      `应走清单 skip 分支；实际：${JSON.stringify(summary.skippedExisting)}`,
    );
    assert.equal(
      summary.pointerInvalidated,
      true,
      "清单 skip 不等于指针可以跳过——上次升级可能停在半路",
    );
    assert.equal(fs.existsSync(layout.pointerPath), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑭ 首次落清单（目标清单不存在）+ 指针在：仍要 reconcile ----------

test("⑭ 首次落清单（目标清单不存在、指针在）：写清单后 reconcile 执行", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeNewBundle(layout);
    writeInstalledRuntime(layout, {
      version: OLD_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
      ready: true,
    });
    assert.equal(fs.existsSync(layout.manifestTarget), false, "前置：目标清单不存在");

    const { summary } = seedOnce(layout);

    assert.ok(summary.copied.includes(MANIFEST_NAME));
    assert.equal(summary.manifestReplaced, false);
    assert.equal(summary.pointerInvalidated, true);
    assert.equal(fs.existsSync(layout.pointerPath), false);
    assert.equal(readInstalledRuntime(layout).installed, false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑮ 指针 target 不在新清单：旧 runtime 没有清单依据 → 删指针 ----------

test("⑮ 指针 target 不在新清单：删指针（该 runtime 已无清单依据）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeNewBundle(layout);
    fs.mkdirSync(layout.backendDir, { recursive: true });
    const orphanDir = path.join(layout.backendDir, "orphan-target-dir");
    fs.mkdirSync(orphanDir, { recursive: true });
    fs.writeFileSync(path.join(orphanDir, READY_MARKER_NAME), "1700000000.0");
    fs.writeFileSync(
      layout.pointerPath,
      JSON.stringify({
        version: NEW_RUNTIME_VERSION,
        target: "win32-x64-nvidia-cuda99",
        buildId: NEW_RUNTIME_BUILD_ID,
        directory: "orphan-target-dir",
        launchArgs: NEW_LAUNCH_ARGS,
      }),
    );

    const { summary } = seedOnce(layout);

    assert.equal(summary.pointerInvalidated, true);
    assert.equal(fs.existsSync(layout.pointerPath), false);
    assert.equal(summary.pointerLaunchArgsRewritten, false);
    assert.deepEqual(summary.failed, []);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑯ 字段不全/非法：failed＋不覆盖（manager 必检字段全覆盖） ----------

test("⑯ 指针字段不全/非法：failed 点名 current.json、原字节不覆盖", () => {
  const validPointer = () => ({
    version: NEW_RUNTIME_VERSION,
    target: TARGET_KEY,
    buildId: NEW_RUNTIME_BUILD_ID,
    directory: "some-installed-dir",
    launchArgs: NEW_LAUNCH_ARGS,
  });
  // 缺 launchArgs 不列入坏指针：manager._read_current_pointer 对缺字段按 [] 读，
  // seed 必须同形（P-248 残余：旧指针缺这枚字段时仍要能失效/保留，见 ⑰⑱）。
  const brokenPointers = [
    ["缺 version", (pointer) => { delete pointer.version; return pointer; }],
    ["缺 buildId", (pointer) => { delete pointer.buildId; return pointer; }],
    ["缺 target", (pointer) => { delete pointer.target; return pointer; }],
    ["缺 directory", (pointer) => { delete pointer.directory; return pointer; }],
    ["launchArgs 不是数组", (pointer) => { pointer.launchArgs = "--enable-manager"; return pointer; }],
    ["launchArgs 是 null", (pointer) => { pointer.launchArgs = null; return pointer; }],
    ["launchArgs 含非字符串", (pointer) => { pointer.launchArgs = ["ok", 1]; return pointer; }],
    ["directory 不是裸目录名", (pointer) => { pointer.directory = "a/b"; return pointer; }],
    ["顶层不是对象", () => []],
  ];

  for (const [label, mutate] of brokenPointers) {
    const root = makeTempRoot();
    try {
      const layout = makeLayout(root);
      writeNewBundle(layout);
      fs.mkdirSync(layout.backendDir, { recursive: true });
      const pointer = mutate(validPointer());
      fs.writeFileSync(layout.pointerPath, JSON.stringify(pointer));
      const pointerBefore = fs.readFileSync(layout.pointerPath);

      const { summary } = seedOnce(layout);

      const pointerFailure = summary.failed.find(
        (item) => item.label === CURRENT_POINTER_NAME,
      );
      assert.ok(
        pointerFailure,
        `${label}：failed 未点名 current.json；实际：${JSON.stringify(summary.failed)}`,
      );
      assert.match(pointerFailure.message, /current\.json/);
      assert.deepEqual(
        fs.readFileSync(layout.pointerPath),
        pointerBefore,
        `${label}：字段非法时不得覆盖/删除指针`,
      );
      assert.equal(summary.pointerInvalidated, false, label);
      assert.equal(summary.pointerLaunchArgsRewritten, false, label);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  }
});

// ---------- ⑰ 旧指针缺 launchArgs：manager 宽容，seed 不能判坏 ----------

test("⑰ 旧指针缺 launchArgs：identity 不同仍须失效（manager 按 [] 读，不许判坏保留）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeNewBundle(layout);
    writeInstalledRuntime(layout, {
      version: OLD_RUNTIME_VERSION,
      buildId: OLD_RUNTIME_BUILD_ID,
      directory: OLD_RUNTIME_DIRECTORY,
    });
    // 旧安装器/旧清单留下的指针可能没有 launchArgs；manager 读它时按 [] 兜底，
    // 所以这台机器在 manager 眼里是「已装 0.1.11」。seed 若把它判成坏指针保留，
    // 升级后仍会启动旧 runtime（P-248 在缺字段形状上的残余）。
    const pointer = JSON.parse(fs.readFileSync(layout.pointerPath, "utf8"));
    delete pointer.launchArgs;
    fs.writeFileSync(layout.pointerPath, JSON.stringify(pointer));
    assert.equal(
      readInstalledRuntime(layout).installed,
      true,
      "夹具前提：manager 会把缺 launchArgs 的旧指针判为已安装",
    );

    const { summary } = seedOnce(layout);

    assert.deepEqual(
      summary.failed,
      [],
      `缺 launchArgs 不是坏指针（manager 宽容），不得报 failed：${JSON.stringify(summary.failed)}`,
    );
    assert.equal(summary.pointerInvalidated, true, "identity 不同必须让旧指针失效");
    assert.equal(fs.existsSync(layout.pointerPath), false, "旧 current.json 必须被删除");
    assert.equal(
      readInstalledRuntime(layout).installed,
      false,
      "seed 后 manager 必须判未安装，升级才会装到 0.1.12",
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑱ 同 identity 缺 launchArgs：按 [] 视为匹配，不误报 ----------

test("⑱ 同 identity 指针缺 launchArgs：按 [] 视为匹配，不报坏、不动字节", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeNewBundle(layout);
    seedOnce(layout);
    const newDirectory = bundleDirectory(
      NEW_RUNTIME_VERSION,
      NEW_RUNTIME_BUILD_ID,
      TARGET_KEY,
    );
    writeInstalledRuntime(layout, {
      version: NEW_RUNTIME_VERSION,
      buildId: NEW_RUNTIME_BUILD_ID,
      directory: newDirectory,
      launchArgs: NEW_LAUNCH_ARGS,
    });
    const pointer = JSON.parse(fs.readFileSync(layout.pointerPath, "utf8"));
    delete pointer.launchArgs;
    fs.writeFileSync(layout.pointerPath, JSON.stringify(pointer));
    const pointerBefore = fs.readFileSync(layout.pointerPath);

    const { summary } = seedOnce(layout);

    assert.deepEqual(
      summary.failed,
      [],
      `缺 launchArgs 不是坏指针：${JSON.stringify(summary.failed)}`,
    );
    assert.equal(summary.pointerInvalidated, false, "同 identity 不得删指针");
    assert.equal(
      summary.pointerLaunchArgsRewritten,
      false,
      "清单 launchArgs 为空时，缺字段与 [] 等价，不必改写",
    );
    assert.deepEqual(
      fs.readFileSync(layout.pointerPath),
      pointerBefore,
      "无字段差异时不得动指针字节",
    );
    assert.equal(
      readInstalledRuntime(layout).installed,
      true,
      "manager 默认 [] ⇒ 仍判已安装，seed 不能白让人重装",
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
