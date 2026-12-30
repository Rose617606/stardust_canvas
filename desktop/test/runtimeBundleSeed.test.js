"use strict";

/**
 * P0 runtime-bundle 首启 seed 的红先行测试（node:test，零依赖）。
 *
 * ## 钉住的行为契约
 *
 * 打包态启动时，`seedRuntimeBundle` 把随包的运行时清单与本地工作流复制到网关
 * **实际读取**的位置：
 *  - 清单：`<dataDir>\comfyui\backend-bundle.json`
 *  - 工作流：`<cwd>\comfyui-workflows\`
 *
 * 1. 空目录首启：逐件落位，copied 计数正确、skipped=0；
 * 2. 二次启动：copied=0、skipped=全部、目标字节不变（幂等）；
 * 3. 目标已存在且内容不同：不覆盖（只补缺，尊重用户改动）；
 * 4. 源目录缺失：不抛、warn、启动继续（spawn 仍发生）；
 * 5. 复制抛错：error 日志、不抛、启动继续（spawn 仍发生）；
 * 6. 非打包态：no-op（不建目标目录、不复制）。
 *
 * ## 为什么两类用例并存
 *
 * ①②③⑥ 直接调 `seedRuntimeBundle` 拿落位计数与文件事实；
 * ④⑤ 走 `startApplication` 假件注入，判据是「日志 + spawn 仍发生」——
 * 「不阻断启动」只有在这一层才可观测，在纯函数层断言不到。
 *
 * ★ 本文件是**红先行**：产品未合入时 `seedRuntimeBundle` 不存在，①②③⑥ 以
 *   TypeError 变红，④⑤ 以「没有对应日志」变红。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { fileURLToPath, pathToFileURL } = require("node:url");

const {
  resolveDataRoots,
  seedRuntimeBundle,
  startApplication,
} = require("../main.js");

const MANIFEST_NAME = "backend-bundle.json";
const MANIFEST_BYTES = '{"targets":{}}';
const REGISTRY_SOURCE_NAME = "workflow-registry.json";
const REGISTRY_SEED_NAME = "workflow-registry.seed.json";
const REGISTRY_BYTES = JSON.stringify({
  schema_version: 1,
  workflows: [{ id: "MiniMax-H3", track: "cloud" }],
});
const WORKFLOW_FILES = {
  "h3_lipsync.json": '{"id":"h3_lipsync"}',
  "h3_lipsync.manifest.json": '{"id":"h3_lipsync","files":[]}',
  "qwen_image_edit.json": '{"id":"qwen_image_edit"}',
};
const EXPECTED_SEED_FILE_COUNT =
  1 + Object.keys(WORKFLOW_FILES).length;

// ---------- 夹具 ----------

function makeTempRoot() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "runtime-bundle-seed-"));
}

function makeLayout(root) {
  return {
    resourcesPath: path.join(root, "resources"),
    dataDir: path.join(root, "data"),
    workflowRootDir: path.join(root, "gateway-cwd"),
    manifestTarget: path.join(root, "data", "comfyui", MANIFEST_NAME),
    workflowsTarget: path.join(root, "gateway-cwd", "comfyui-workflows"),
    registrySeedTarget: path.join(root, "data", "comfyui", REGISTRY_SEED_NAME),
  };
}

/** 模拟随包目录：<resources>\runtime-bundle\<manifest> + <workflows>\*.json */
function writeBundleSource(resourcesPath, options = {}) {
  const manifestText = options.manifestText ?? MANIFEST_BYTES;
  const archiveName = options.archiveName ?? null;
  const archiveBytes = options.archiveBytes ?? null;
  const registryText = options.registryText ?? null;
  const bundleRoot = path.join(resourcesPath, "runtime-bundle");
  const workflowsSource = path.join(bundleRoot, "comfyui-workflows");
  fs.mkdirSync(workflowsSource, { recursive: true });
  fs.writeFileSync(path.join(bundleRoot, MANIFEST_NAME), manifestText);
  if (archiveName !== null) {
    fs.writeFileSync(path.join(bundleRoot, archiveName), archiveBytes ?? "fake-archive");
  }
  if (registryText !== null) {
    fs.writeFileSync(path.join(bundleRoot, REGISTRY_SOURCE_NAME), registryText);
  }
  for (const [name, content] of Object.entries(WORKFLOW_FILES)) {
    fs.writeFileSync(path.join(workflowsSource, name), content);
  }
  return bundleRoot;
}

function makeCandidateManifest({
  archiveName,
  archiveBytes,
  urls,
  version = "0.1.12-p217b-candidate",
  buildId = "p217b-cu126-20261024",
  sha256 = "a".repeat(64),
} = {}) {
  return JSON.stringify({
    schemaVersion: 3,
    version,
    targets: {
      "win32-x64-nvidia-cuda12": {
        status: "published",
        runtime: "cuda12",
        bundle: {
          schemaVersion: 3,
          target: "win32-x64-nvidia-cuda12",
          version,
          buildId,
          file: archiveName,
          sha256,
          sizeBytes: Buffer.byteLength(archiveBytes ?? "fake-archive"),
          urls: urls ?? {
            domestic: "https://cdn.example.invalid/domestic.tar.gz",
            overseas: "https://cdn.example.invalid/overseas.tar.gz",
          },
        },
      },
    },
  });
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
  return seedRuntimeBundle({
    isPackaged: true,
    resourcesPath: layout.resourcesPath,
    dataDir: layout.dataDir,
    workflowRootDir: layout.workflowRootDir,
    logger: makeFakeLogger(),
    ...overrides,
  });
}

function seedWithLogger(layout, overrides = {}) {
  const logger = makeFakeLogger();
  const summary = seedRuntimeBundle({
    isPackaged: true,
    resourcesPath: layout.resourcesPath,
    dataDir: layout.dataDir,
    workflowRootDir: layout.workflowRootDir,
    logger,
    ...overrides,
  });
  return { summary, logger };
}

// ---------- ① 空目录首启 ----------

test("① 打包态空目录首启：清单与工作流逐件落位，copied=4、skipped=0", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath);

    const summary = seedOnce(layout);

    assert.equal(summary.copied.length, EXPECTED_SEED_FILE_COUNT);
    assert.equal(summary.skippedExisting.length, 0);
    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), MANIFEST_BYTES);
    for (const [name, content] of Object.entries(WORKFLOW_FILES)) {
      assert.equal(
        fs.readFileSync(path.join(layout.workflowsTarget, name), "utf8"),
        content,
        `工作流未落位或内容不符：${name}`,
      );
    }
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ② 二次启动幂等 ----------

test("② 二次启动：copied=0、skipped=4、目标字节不变", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath);
    seedOnce(layout);
    const manifestBefore = fs.readFileSync(layout.manifestTarget);

    const second = seedOnce(layout);

    assert.equal(second.copied.length, 0);
    assert.equal(second.skippedExisting.length, EXPECTED_SEED_FILE_COUNT);
    assert.deepEqual(fs.readFileSync(layout.manifestTarget), manifestBefore);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ③ 已存在且不同：不覆盖 ----------

test("③ 目标已存在且内容不同：不覆盖用户文件（只补缺）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath);
    const userManifest = '{"targets":{"user":"edited"}}';
    const userWorkflow = '{"user":"edited"}';
    fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
    fs.writeFileSync(layout.manifestTarget, userManifest);
    fs.mkdirSync(layout.workflowsTarget, { recursive: true });
    fs.writeFileSync(path.join(layout.workflowsTarget, "h3_lipsync.json"), userWorkflow);

    const summary = seedOnce(layout);

    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), userManifest);
    assert.equal(fs.readFileSync(path.join(layout.workflowsTarget, "h3_lipsync.json"), "utf8"), userWorkflow);
    assert.equal(summary.skippedExisting.length, 2);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ④ 源缺失：warn + 启动继续 ----------

test("④ 源目录缺失：warn 点名缺件、不抛，后端 spawn 仍发生", async () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    fs.mkdirSync(path.join(layout.resourcesPath, "backend"), { recursive: true });
    fs.writeFileSync(path.join(layout.resourcesPath, "backend", "canvas-gateway.exe"), "fake");

    const captured = await captureConsole(async () => {
      const { electronModule } = makeFakeElectron({ isPackaged: true });
      const { io, spawnCalls } = makePackagedIo({ layout, fsImpl: fs });
      startApplication(electronModule, io);
      await settle();
      assert.equal(spawnCalls.length, 1, "源缺失不应阻断后端 spawn");
    });

    assert.ok(
      captured.warn.some((line) => line.includes("runtime-bundle")),
      `没有 warn 点名缺失的 runtime-bundle；实际：\n${captured.warn.join("\n")}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑤ 复制抛错：error 日志 + 启动继续 ----------

test("⑤ copyFileSync 抛错：error 日志、不抛，后端 spawn 仍发生", async () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath);
    fs.mkdirSync(path.join(layout.resourcesPath, "backend"), { recursive: true });
    fs.writeFileSync(path.join(layout.resourcesPath, "backend", "canvas-gateway.exe"), "fake");

    const failingFs = {
      ...fs,
      copyFileSync() {
        throw new Error("EACCES: injected copy failure");
      },
    };

    const captured = await captureConsole(async () => {
      const { electronModule } = makeFakeElectron({ isPackaged: true });
      const { io, spawnCalls } = makePackagedIo({ layout, fsImpl: failingFs });
      startApplication(electronModule, io);
      await settle();
      assert.equal(spawnCalls.length, 1, "复制失败不应阻断后端 spawn");
    });

    assert.ok(
      captured.error.some((line) => line.includes("复制运行时文件失败")),
      `没有 error 日志点名复制失败；实际：\n${captured.error.join("\n")}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑥ 非打包态 no-op ----------

test("⑥ 非打包态：no-op（不复制、不建目标目录）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath);

    const summary = seedOnce(layout, { isPackaged: false });

    assert.equal(summary.copied.length, 0);
    assert.equal(fs.existsSync(layout.manifestTarget), false);
    assert.equal(fs.existsSync(layout.workflowsTarget), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑧ 有随包 tar：URL 改写成 file:// 绝对路径（含空格/中文） ----------

test("⑧ 有随包 tar：manifest 两个 URL 均改写为指向该 tar 的 file:// 绝对路径", () => {
  const root = makeTempRoot();
  try {
    const base = path.join(root, "内部 候选 runtime");
    const layout = makeLayout(base);
    const archiveName = "comfyui-backend-candidate.tar.gz";
    const archiveBytes = "fake-tar-content";
    const buildMachineArchive =
      "E:\\R3.1-0.3.0-20261024\\p217b-probe\\vendor-bundle-cu126\\" + archiveName;
    writeBundleSource(layout.resourcesPath, {
      manifestText: makeCandidateManifest({
        archiveName,
        archiveBytes,
        urls: {
          domestic: pathToFileURL(buildMachineArchive).href,
          overseas: pathToFileURL(buildMachineArchive).href,
        },
      }),
      archiveName,
      archiveBytes,
    });

    const summary = seedOnce(layout);
    const manifest = JSON.parse(fs.readFileSync(layout.manifestTarget, "utf8"));
    const bundle = manifest.targets["win32-x64-nvidia-cuda12"].bundle;
    const expectedArchive = path.join(layout.resourcesPath, "runtime-bundle", archiveName);
    const targetPrefix = pathToFileURL(layout.resourcesPath).href;

    for (const key of ["domestic", "overseas"]) {
      assert.match(bundle.urls[key], /^file:\/\//, `${key} 不是 file:// URL`);
      assert.ok(
        bundle.urls[key].startsWith(targetPrefix),
        `${key} 不是目标机 resourcesPath 下的 URL：${bundle.urls[key]}`,
      );
      assert.notEqual(
        fileURLToPath(bundle.urls[key]),
        buildMachineArchive,
        `${key} 残留构建机路径`,
      );
      assert.equal(fileURLToPath(bundle.urls[key]), expectedArchive, `${key} 未指向随包 tar`);
      assert.equal(fs.existsSync(fileURLToPath(bundle.urls[key])), true, `${key} 指向的 tar 不存在`);
    }
    assert.equal(summary.manifestRewritten, true);
    assert.equal(summary.localArchive, expectedArchive);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑨ 无随包 tar：CDN URL 原样保留 ----------

test("⑨ 无随包 tar：manifest 原样复制，CDN URL 不变", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const manifestText = makeCandidateManifest({ archiveName: "not-present.tar.gz", archiveBytes: "x" });
    writeBundleSource(layout.resourcesPath, { manifestText });

    const summary = seedOnce(layout);

    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), manifestText);
    const bundle = JSON.parse(manifestText).targets["win32-x64-nvidia-cuda12"].bundle;
    assert.equal(bundle.urls.domestic, "https://cdn.example.invalid/domestic.tar.gz");
    assert.equal(bundle.urls.overseas, "https://cdn.example.invalid/overseas.tar.gz");
    assert.equal(summary.manifestRewritten, false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑩ 坏 manifest + tar：明确失败不静默 ----------

test("⑩ 坏 manifest + 随包 tar：failed 点名清单、error 日志、不写目标", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const archiveName = "comfyui-backend-candidate.tar.gz";
    writeBundleSource(layout.resourcesPath, {
      manifestText: "{not-json",
      archiveName,
      archiveBytes: "fake",
    });

    const { summary, logger } = seedWithLogger(layout);

    assert.ok(
      summary.failed.some((item) => item.label === MANIFEST_NAME),
      `failed 未点名清单：${JSON.stringify(summary.failed)}`,
    );
    assert.equal(fs.existsSync(layout.manifestTarget), false);
    assert.ok(
      logger.calls.error.some((entry) => String(entry.message).includes(MANIFEST_NAME)),
      `没有 error 日志点名清单；实际：\n${JSON.stringify(logger.calls.error)}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑪ manifest 指向 file:// 但 tar 缺失：明确失败 ----------

test("⑪ manifest 已是 file:// 但随包 tar 缺失：failed 点名本地包、不写目标", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const missing = path.join(layout.resourcesPath, "runtime-bundle", "missing.tar.gz");
    writeBundleSource(layout.resourcesPath, {
      manifestText: makeCandidateManifest({
        archiveName: "missing.tar.gz",
        archiveBytes: "x",
        urls: {
          domestic: pathToFileURL(missing).href,
          overseas: pathToFileURL(missing).href,
        },
      }),
    });

    const { summary, logger } = seedWithLogger(layout);

    assert.ok(
      summary.failed.some((item) => item.label === MANIFEST_NAME),
      `failed 未点名清单：${JSON.stringify(summary.failed)}`,
    );
    assert.equal(fs.existsSync(layout.manifestTarget), false);
    assert.ok(
      logger.calls.error.some((entry) =>
        String(entry.message).includes("本地") || String(entry.message).includes("tar"),
      ),
      `没有 error 日志点名本地 tar；实际：\n${JSON.stringify(logger.calls.error)}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑫ tar 存在但 manifest 未引用：明确失败 ----------

test("⑫ 随包 tar 存在但 manifest 未引用：failed 点名未匹配、不写目标", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath, {
      manifestText: makeCandidateManifest({ archiveName: "other.tar.gz", archiveBytes: "x" }),
      archiveName: "candidate.tar.gz",
      archiveBytes: "fake",
    });

    const { summary } = seedWithLogger(layout);

    assert.ok(
      summary.failed.some((item) => item.label === MANIFEST_NAME),
      `failed 未点名清单：${JSON.stringify(summary.failed)}`,
    );
    assert.equal(fs.existsSync(layout.manifestTarget), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑬ 升级：旧 CDN 清单 + 随包 tar → 替换为本地 file:// ----------

test("⑬ 旧 CDN 清单 + 随包 tar：版本/buildId/sha 不一致时替换为 file:// 本地清单", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const archiveName = "comfyui-backend-candidate.tar.gz";
    const archiveBytes = "fake-tar-upgrade";
    const sourceManifest = makeCandidateManifest({ archiveName, archiveBytes });
    writeBundleSource(layout.resourcesPath, {
      manifestText: sourceManifest,
      archiveName,
      archiveBytes,
    });
    const oldManifest = makeCandidateManifest({
      archiveName: "old-cdn.tar.gz",
      archiveBytes: "old",
      version: "0.1.11-653p-internal",
      buildId: "build-20260904043839",
      sha256: "b".repeat(64),
    });
    fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
    fs.writeFileSync(layout.manifestTarget, oldManifest);

    const summary = seedOnce(layout);
    const manifest = JSON.parse(fs.readFileSync(layout.manifestTarget, "utf8"));
    const bundle = manifest.targets["win32-x64-nvidia-cuda12"].bundle;
    const expectedArchive = path.join(layout.resourcesPath, "runtime-bundle", archiveName);

    assert.equal(bundle.version, "0.1.12-p217b-candidate");
    assert.equal(bundle.buildId, "p217b-cu126-20261024");
    for (const key of ["domestic", "overseas"]) {
      assert.ok(bundle.urls[key].startsWith(pathToFileURL(layout.resourcesPath).href));
      assert.equal(fileURLToPath(bundle.urls[key]), expectedArchive);
    }
    assert.equal(summary.manifestReplaced, true);
    assert.ok(summary.copied.includes(MANIFEST_NAME));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑭ 同版本 + 随包 tar + 目标已是本地 URL：skip，不覆盖 ----------

test("⑭ 同版本/buildId/sha + 目标 URL 已是本地 file://：二次 seed skip，不覆盖", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const archiveName = "comfyui-backend-candidate.tar.gz";
    const archiveBytes = "fake-tar-same";
    const sourceManifest = makeCandidateManifest({ archiveName, archiveBytes });
    writeBundleSource(layout.resourcesPath, {
      manifestText: sourceManifest,
      archiveName,
      archiveBytes,
    });

    // 首跑把 CDN URL 改写成目标机本地 file://；二跑 identity 与 URL 都是本地。
    seedOnce(layout);
    const manifestAfterFirstRun = fs.readFileSync(layout.manifestTarget, "utf8");

    const second = seedOnce(layout);

    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), manifestAfterFirstRun);
    assert.equal(second.manifestReplaced, false);
    assert.equal(second.manifestRewritten, false);
    assert.ok(second.skippedExisting.includes(MANIFEST_NAME));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑮ 同版本 + 随包 tar + 目标 URL 仍 CDN：必须改写，不得 skip ----------

test("⑮ 同版本/buildId/sha + 目标 URL 仍 CDN：改写为本地 file://，不 skip", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const archiveName = "comfyui-backend-candidate.tar.gz";
    const archiveBytes = "fake-tar-same-cdn-target";
    const sourceManifest = makeCandidateManifest({ archiveName, archiveBytes });
    writeBundleSource(layout.resourcesPath, {
      manifestText: sourceManifest,
      archiveName,
      archiveBytes,
    });
    // 目标 identity 与随包一致，但 URLs 仍是 CDN（旧 seed/旧包留下的形态）。
    fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
    fs.writeFileSync(layout.manifestTarget, sourceManifest);

    const summary = seedOnce(layout);
    const manifest = JSON.parse(fs.readFileSync(layout.manifestTarget, "utf8"));
    const bundle = manifest.targets["win32-x64-nvidia-cuda12"].bundle;
    const expectedArchive = path.join(layout.resourcesPath, "runtime-bundle", archiveName);
    const expectedUrl = pathToFileURL(expectedArchive).href;

    for (const key of ["domestic", "overseas"]) {
      assert.equal(bundle.urls[key], expectedUrl, `${key} 未改写为本地 tar`);
    }
    assert.equal(summary.manifestRewritten, true);
    assert.equal(summary.manifestReplaced, false);
    assert.ok(summary.copied.includes(MANIFEST_NAME));
    assert.equal(summary.skippedExisting.includes(MANIFEST_NAME), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑯ 无随包 tar + 旧 CDN identity 不一致：替换，不得因无 tar 跳过 ----------

test("⑯ 无随包 tar：旧 CDN 清单 version/buildId/sha 不一致时替换为新清单", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const sourceManifest = makeCandidateManifest({
      archiveName: "new-cdn.tar.gz",
      archiveBytes: "new",
    });
    writeBundleSource(layout.resourcesPath, { manifestText: sourceManifest });
    const oldManifest = makeCandidateManifest({
      archiveName: "old-cdn.tar.gz",
      archiveBytes: "old",
      version: "0.1.11-653p-internal",
      buildId: "build-20260904043839",
      sha256: "b".repeat(64),
    });
    fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
    fs.writeFileSync(layout.manifestTarget, oldManifest);

    const summary = seedOnce(layout);

    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), sourceManifest);
    assert.equal(summary.manifestReplaced, true);
    assert.equal(summary.manifestRewritten, false);
    assert.ok(summary.copied.includes(MANIFEST_NAME));
    assert.equal(summary.skippedExisting.includes(MANIFEST_NAME), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑰ 无随包 tar + 目标无可比 identity：按用户文件保留，不覆盖 ----------

test("⑰ 无随包 tar：目标清单无可比 bundle identity（用户手改）时 skip，不覆盖", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const sourceManifest = makeCandidateManifest({
      archiveName: "new-cdn.tar.gz",
      archiveBytes: "new",
    });
    writeBundleSource(layout.resourcesPath, { manifestText: sourceManifest });
    const userManifest = '{"targets":{"user":"edited"}}';
    fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
    fs.writeFileSync(layout.manifestTarget, userManifest);

    const summary = seedOnce(layout);

    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), userManifest);
    assert.equal(summary.manifestReplaced, false);
    assert.equal(summary.manifestRewritten, false);
    assert.ok(summary.skippedExisting.includes(MANIFEST_NAME));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑱ 同 identity + 目标 URL 一半本地一半 CDN：两条都必须改写 ----------

test("⑱ 同 identity + 目标 URL 混合（domestic/overseas 各有一侧仍 CDN）：两条都改写", () => {
  const cases = [
    {
      label: "domestic 本地 + overseas CDN",
      urls: (localUrl, cdnUrl) => ({ domestic: localUrl, overseas: cdnUrl }),
    },
    {
      label: "domestic CDN + overseas 本地",
      urls: (localUrl, cdnUrl) => ({ domestic: cdnUrl, overseas: localUrl }),
    },
  ];
  for (const { label, urls } of cases) {
    const root = makeTempRoot();
    try {
      const layout = makeLayout(root);
      const archiveName = "comfyui-backend-candidate.tar.gz";
      const archiveBytes = "fake-tar-mixed-state";
      const sourceManifest = makeCandidateManifest({ archiveName, archiveBytes });
      writeBundleSource(layout.resourcesPath, {
        manifestText: sourceManifest,
        archiveName,
        archiveBytes,
      });
      const expectedArchive = path.join(layout.resourcesPath, "runtime-bundle", archiveName);
      const expectedUrl = pathToFileURL(expectedArchive).href;
      const cdnUrl = "https://cdn.example.invalid/mixed-state.tar.gz";
      const targetManifest = makeCandidateManifest({
        archiveName,
        archiveBytes,
        urls: urls(expectedUrl, cdnUrl),
      });
      fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
      fs.writeFileSync(layout.manifestTarget, targetManifest);

      const summary = seedOnce(layout);
      const manifest = JSON.parse(fs.readFileSync(layout.manifestTarget, "utf8"));
      const bundle = manifest.targets["win32-x64-nvidia-cuda12"].bundle;

      assert.equal(bundle.urls.domestic, expectedUrl, `${label}：domestic 未改写为本地`);
      assert.equal(bundle.urls.overseas, expectedUrl, `${label}：overseas 未改写为本地`);
      assert.equal(summary.manifestRewritten, true, `${label}：manifestRewritten 应为 true`);
      assert.equal(summary.manifestReplaced, false, `${label}：identity 未变，不应算替换`);
      assert.equal(
        summary.skippedExisting.includes(MANIFEST_NAME),
        false,
        `${label}：不得 skip`,
      );
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  }
});

// ---------- ⑲ 多 target + 随包 tar：按匹配键比对，不得按首键 ----------

test("⑲ 随包清单两个 target：按 tar 匹配键（cuda13）比对，不用首键（cuda12）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const archiveName = "comfyui-backend-cuda13.tar.gz";
    const archiveBytes = "fake-tar-cuda13";
    const expectedArchive = path.join(layout.resourcesPath, "runtime-bundle", archiveName);
    const expectedUrl = pathToFileURL(expectedArchive).href;
    const sameCuda13Identity = {
      version: "0.1.12-p217b-candidate",
      buildId: "p217b-cu126-20261024",
      sha256: "a".repeat(64),
    };
    const cdnUrls = {
      domestic: "https://cdn.example.invalid/domestic.tar.gz",
      overseas: "https://cdn.example.invalid/overseas.tar.gz",
    };
    const sourceManifest = JSON.stringify({
      schemaVersion: 3,
      targets: {
        "win32-x64-nvidia-cuda12": {
          status: "published",
          runtime: "cuda12",
          bundle: {
            schemaVersion: 3,
            target: "win32-x64-nvidia-cuda12",
            version: "0.1.11-old-cuda12",
            buildId: "old-cuda12-build",
            sha256: "c".repeat(64),
            file: "cuda12-not-bundled.tar.gz",
            sizeBytes: 1,
            urls: cdnUrls,
          },
        },
        "win32-x64-nvidia-cuda13": {
          status: "published",
          runtime: "cuda13",
          bundle: {
            schemaVersion: 3,
            target: "win32-x64-nvidia-cuda13",
            ...sameCuda13Identity,
            file: archiveName,
            sizeBytes: Buffer.byteLength(archiveBytes),
            urls: cdnUrls,
          },
        },
      },
    });
    writeBundleSource(layout.resourcesPath, {
      manifestText: sourceManifest,
      archiveName,
      archiveBytes,
    });
    // 目标：首键 cuda12 的 identity 与随包不同；匹配键 cuda13 相同且 URL 已是本地。
    // 正确实现按 cuda13 比对 → skip；按首键比对的变异体会误判 different → 替换。
    const targetManifest = JSON.stringify({
      schemaVersion: 3,
      targets: {
        "win32-x64-nvidia-cuda12": {
          status: "published",
          runtime: "cuda12",
          bundle: {
            schemaVersion: 3,
            target: "win32-x64-nvidia-cuda12",
            version: "0.1.12-p217b-candidate",
            buildId: "p217b-cu126-20261024",
            sha256: "d".repeat(64),
            file: "cuda12-different.tar.gz",
            sizeBytes: 1,
            urls: cdnUrls,
          },
        },
        "win32-x64-nvidia-cuda13": {
          status: "published",
          runtime: "cuda13",
          bundle: {
            schemaVersion: 3,
            target: "win32-x64-nvidia-cuda13",
            ...sameCuda13Identity,
            file: archiveName,
            sizeBytes: Buffer.byteLength(archiveBytes),
            urls: { domestic: expectedUrl, overseas: expectedUrl },
          },
        },
      },
    });
    fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
    fs.writeFileSync(layout.manifestTarget, targetManifest);

    const summary = seedOnce(layout);

    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), targetManifest);
    assert.equal(summary.manifestReplaced, false);
    assert.equal(summary.manifestRewritten, false);
    assert.ok(summary.skippedExisting.includes(MANIFEST_NAME));
    assert.equal(summary.copied.includes(MANIFEST_NAME), false);
    assert.equal(summary.localArchive, expectedArchive);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑳ 无随包 tar + 目标清单坏 JSON：替换为随包清单并 warn ----------

test("⑳ 无随包 tar：目标清单坏 JSON 时替换为随包清单、warn（不 skip）", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    const sourceManifest = makeCandidateManifest({
      archiveName: "new-cdn.tar.gz",
      archiveBytes: "new",
    });
    writeBundleSource(layout.resourcesPath, { manifestText: sourceManifest });
    fs.mkdirSync(path.dirname(layout.manifestTarget), { recursive: true });
    fs.writeFileSync(layout.manifestTarget, "{not-json");

    const { summary, logger } = seedWithLogger(layout);

    assert.equal(fs.readFileSync(layout.manifestTarget, "utf8"), sourceManifest);
    assert.equal(summary.manifestReplaced, true);
    assert.equal(summary.manifestRewritten, false);
    assert.ok(summary.copied.includes(MANIFEST_NAME));
    assert.equal(summary.skippedExisting.includes(MANIFEST_NAME), false);
    assert.ok(
      logger.calls.warn.some((line) => line.includes("目标运行时清单不可解析")),
      `没有 warn 点名目标清单不可解析；实际：\n${logger.calls.warn.join("\n")}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- ⑦ P-198：工作流落点跟随数据根 ----------

test("⑦ 打包态首启：工作流落到 roots.dataDir/comfyui-workflows，不是进程 CWD", async () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath, { registryText: REGISTRY_BYTES });
    fs.mkdirSync(path.join(layout.resourcesPath, "backend"), { recursive: true });
    fs.writeFileSync(path.join(layout.resourcesPath, "backend", "canvas-gateway.exe"), "fake");

    const { electronModule } = makeFakeElectron({ isPackaged: true });
    const { io, spawnCalls } = makePackagedIo({ layout, fsImpl: fs });
    const state = startApplication(electronModule, io);
    await settle();

    // 派生值直接问产品函数，避免在测试里重抄一遍「文档\StardustCanvas」与缓存目录名。
    const expectedDataDir = resolveDataRoots(electronModule.app, io.env).dataDir;
    const expectedWorkflows = path.join(expectedDataDir, "comfyui-workflows");

    assert.equal(spawnCalls.length, 1, "应已 spawn 后端");
    assert.equal(
      spawnCalls[0].options.env.STARDUST_DATA_DIR,
      expectedDataDir,
      "子进程 STARDUST_DATA_DIR 必须与 seed 落点同源",
    );
    assert.equal(
      state.context.runtimeBundle.workflowsTarget,
      expectedWorkflows,
      "seed 的工作流落点必须是 <dataDir>/comfyui-workflows",
    );
    // A2 同源：注册表种子落点必须由**注入子进程的同一个 STARDUST_DATA_DIR** 拼出，
    // 不许桌面壳与后端各拼各的。
    const expectedRegistrySeed = path.join(
      spawnCalls[0].options.env.STARDUST_DATA_DIR,
      "comfyui",
      REGISTRY_SEED_NAME,
    );
    assert.equal(
      state.context.runtimeBundle.registrySeedTarget,
      expectedRegistrySeed,
      "注册表种子落点必须与注入子进程的 STARDUST_DATA_DIR 同源",
    );
    assert.equal(
      fs.readFileSync(expectedRegistrySeed, "utf8"),
      REGISTRY_BYTES,
      "注册表种子没有落到 STARDUST_DATA_DIR/comfyui",
    );
    for (const [name, content] of Object.entries(WORKFLOW_FILES)) {
      assert.equal(
        fs.readFileSync(path.join(expectedWorkflows, name), "utf8"),
        content,
        `工作流未落到数据根：${name}`,
      );
    }
    // 反证：io.cwd 指向的旧落点不再出现工作流目录（P-198 前的行为）。
    assert.equal(
      fs.existsSync(layout.workflowsTarget),
      false,
      "工作流不应再落到进程 CWD",
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- P-474：工作流统一注册表首启 seed ----------

test("P-474① 有随包注册表：落位到 <dataDir>/comfyui/workflow-registry.seed.json", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath, { registryText: REGISTRY_BYTES });

    const summary = seedOnce(layout);

    // A2 同源：落点必须是 `<dataDir>/comfyui/workflow-registry.seed.json` 这一个公式。
    assert.equal(
      summary.registrySeedTarget,
      path.join(layout.dataDir, "comfyui", REGISTRY_SEED_NAME),
    );
    assert.equal(summary.registrySeedTarget, layout.registrySeedTarget);
    assert.equal(
      fs.readFileSync(layout.registrySeedTarget, "utf8"),
      REGISTRY_BYTES,
      "注册表种子未落位或内容不符",
    );
    assert.ok(
      summary.copied.includes(REGISTRY_SEED_NAME),
      `copied 未点名注册表种子：${JSON.stringify(summary.copied)}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-474② 二次启动：注册表种子已存在 ⇒ skip，不覆盖", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath, { registryText: REGISTRY_BYTES });
    seedOnce(layout);

    // 用户/上一次留下的内容与随包不同：二次启动不得覆盖。
    const editedBytes = '{"schema_version":1,"workflows":[]}';
    fs.writeFileSync(layout.registrySeedTarget, editedBytes);
    const second = seedOnce(layout);

    assert.equal(fs.readFileSync(layout.registrySeedTarget, "utf8"), editedBytes);
    assert.ok(
      second.skippedExisting.includes(REGISTRY_SEED_NAME),
      `skippedExisting 未点名注册表种子：${JSON.stringify(second.skippedExisting)}`,
    );
    assert.equal(second.copied.includes(REGISTRY_SEED_NAME), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("P-474③ 随包缺注册表：不炸、warn、不建目标、不记 failed", () => {
  const root = makeTempRoot();
  try {
    const layout = makeLayout(root);
    writeBundleSource(layout.resourcesPath);

    const { summary, logger } = seedWithLogger(layout);

    assert.equal(fs.existsSync(layout.registrySeedTarget), false);
    assert.equal(
      summary.failed.some((item) => item.label === REGISTRY_SEED_NAME),
      false,
      `缺注册表不应记为失败：${JSON.stringify(summary.failed)}`,
    );
    assert.ok(
      logger.calls.warn.some((line) => line.includes(REGISTRY_SOURCE_NAME)),
      `没有 warn 点名缺失的注册表；实际：\n${logger.calls.warn.join("\n")}`,
    );
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------- startApplication 假件（同 main.test.js 的注入法） ----------

function makeFakeChild() {
  const child = new EventEmitter();
  child.pid = 4242;
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.kill = () => {};
  return child;
}

function makeFakeElectron({ isPackaged }) {
  const windows = [];
  const app = {
    isPackaged,
    handlers: {},
    quitCalls: 0,
    paths: {
      appData: "C:\\Users\\tester\\AppData\\Roaming",
      documents: "C:\\Users\\tester\\Documents",
    },
    requestSingleInstanceLock: () => true,
    whenReady: () => Promise.resolve(),
    on(event, handler) {
      (this.handlers[event] ??= []).push(handler);
    },
    getPath(name) {
      return this.paths[name] ?? "";
    },
    quit() {
      this.quitCalls += 1;
    },
  };
  class FakeBrowserWindow {
    constructor() {
      this.webContents = {
        loaded: [],
        on() {},
        getURL() {
          return this.loaded.length > 0 ? this.loaded[this.loaded.length - 1] : "";
        },
        async loadURL(url) {
          this.loaded.push(url);
        },
        setWindowOpenHandler() {},
      };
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
  const electronModule = {
    app,
    BrowserWindow: FakeBrowserWindow,
    dialog: { showErrorBox() {} },
    net: { fetch: async () => ({ status: 200 }) },
    protocol: { registerSchemesAsPrivileged() {}, handle() {} },
    shell: { openExternal: async () => {} },
  };
  return { electronModule, app, windows };
}

function makePortServer() {
  return () => {
    const server = new EventEmitter();
    server.listen = (options) => {
      const port = typeof options === "number" ? options : options.port;
      setImmediate(() => server.emit("listening", port));
    };
    server.close = (callback) => {
      if (typeof callback === "function") callback();
    };
    return server;
  };
}

function makePackagedIo({ layout, fsImpl }) {
  const spawnCalls = [];
  const io = {
    env: { LOCALAPPDATA: path.join(layout.dataDir, "..", "localappdata") },
    argv: [],
    platform: "win32",
    resourcesPath: layout.resourcesPath,
    tempDir: path.join(layout.dataDir, "..", "temp"),
    // P-238：logger 落盘也放在本用例的临时根下，不摸用户真实 %APPDATA%。
    logDir: path.join(layout.dataDir, "..", "logs"),
    // P-198 起 seed 不再读 CWD（落点跟随 roots.dataDir）。这里仍显式给一个**可辨认的**
    // 目录，供「不落到 CWD」那条反证用。
    cwd: layout.workflowRootDir,
    fsImpl,
    existsSync: (filePath) => fs.existsSync(filePath),
    spawn: (execPath, args, options) => {
      spawnCalls.push({ execPath, args, options });
      return makeFakeChild();
    },
    execFile: async () => {},
    fetch: async () => ({
      status: 200,
      headers: {
        get: (name) =>
          name === "X-Gateway-Nonce" ? spawnCalls[0]?.options?.env?.GATEWAY_NONCE : null,
      },
    }),
    createServer: makePortServer(),
    readinessTimeoutMs: 300,
    readinessIntervalMs: 5,
  };
  return { io, spawnCalls };
}

async function settle(delayMs = 50) {
  for (let index = 0; index < 10; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  await new Promise((resolve) => setTimeout(resolve, delayMs));
}

/** 捕获 createLogger 的 console 输出；结束时原样归还。 */
async function captureConsole(run) {
  const original = { log: console.log, warn: console.warn, error: console.error };
  const captured = { log: [], warn: [], error: [] };
  for (const level of Object.keys(captured)) {
    console[level] = (...args) => {
      captured[level].push(args.map((value) => String(value)).join(" "));
    };
  }
  try {
    await run();
  } finally {
    Object.assign(console, original);
  }
  return captured;
}
