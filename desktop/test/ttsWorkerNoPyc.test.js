"use strict";

/**
 * P-240 尾账：本地 TTS worker 运行后**不许**在 `resources\workers` 里落 `.pyc`。
 *
 * 现场读数（候选运行后）：`resources\workers` 从 2902 文件涨到 3154、字节从
 * 4,596,019,923 涨到 4,600,223,147，多出的 252 个文件就是 Python 字节码缓存。
 * 根因：worker 的依赖就装在 `resources\workers\site-packages`，Python 默认会把
 * `__pycache__` 写在源文件旁边。修法：`buildTtsWorkerEnv` 固定
 * `PYTHONDONTWRITEBYTECODE=1`（不随父进程值漂移）。
 *
 * 本文件用**真 Python 进程**证明三件事：
 *   1. 控制组（去掉该键）导入会在 staging 副本里生成 `.pyc` —— 测试有牙；
 *   2. 修复后的 env 导入不再生成任何 `__pycache__/*.pyc`；
 *   3. 有 3.12 依赖时，真 `import server`（fastapi/uvicorn 链）同样零 pyc。
 *
 * 只碰 `%TEMP%` 下的 staging 副本；找不到 3.12 解释器时 skip。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { buildTtsWorkerEnv } = require("../backend.js");

const REPO_ROOT = path.resolve(__dirname, "..", "..", "..");
const WORKERS_SOURCE = path.join(REPO_ROOT, "workers");

const PYTHON_CANDIDATES = [
  process.env.STARDUST_TTS_WORKER_TEST_PYTHON,
  path.join("E:", "R2.3-0.1.3-20261022-fullpy", "python312", "python.exe"),
  path.join(
    "E:",
    "R3.1-0.3.0-20261024",
    "dist",
    "StardustCanvas-win32-x64",
    "resources",
    "python312",
    "python.exe",
  ),
].filter((candidate) => typeof candidate === "string" && candidate !== "");

const SITE_PACKAGES_CANDIDATES = [
  process.env.STARDUST_TTS_WORKER_TEST_SITE_PACKAGES,
  path.join(
    "E:",
    "R2.3-0.1.3-20261022-fullpy",
    "venv312",
    "Lib",
    "site-packages",
  ),
].filter((candidate) => typeof candidate === "string" && candidate !== "");

function findPython312() {
  for (const candidate of PYTHON_CANDIDATES) {
    if (!fs.existsSync(candidate)) continue;
    const probe = spawnSync(
      candidate,
      ["-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
      { encoding: "utf8", timeout: 30000 },
    );
    if (probe.status === 0 && String(probe.stdout).trim() === "3.12") {
      return candidate;
    }
  }
  return null;
}

function findSitePackages() {
  for (const candidate of SITE_PACKAGES_CANDIDATES) {
    if (fs.existsSync(path.join(candidate, "fastapi", "__init__.py"))) {
      return candidate;
    }
  }
  return null;
}

/** 收集 `__pycache__` 目录与 `.pyc` 文件（返回相对路径，便于断言报错可读）。 */
function findBytecode(root) {
  const found = [];
  const walk = (directory) => {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const fullPath = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === "__pycache__") {
          found.push(path.relative(root, fullPath));
          continue;
        }
        walk(fullPath);
      } else if (entry.name.endsWith(".pyc")) {
        found.push(path.relative(root, fullPath));
      }
    }
  };
  walk(root);
  return found;
}

/** 造一份 worker staging 副本：源与打包脚本复制的两件同源，不碰候选/安装目录。 */
function copyWorkerSources(stagingRoot) {
  fs.mkdirSync(path.join(stagingRoot, "tts_local"), { recursive: true });
  fs.copyFileSync(
    path.join(WORKERS_SOURCE, "local_worker_paths.py"),
    path.join(stagingRoot, "local_worker_paths.py"),
  );
  fs.copyFileSync(
    path.join(WORKERS_SOURCE, "tts_local", "server.py"),
    path.join(stagingRoot, "tts_local", "server.py"),
  );
}

function runImport({ python, stagingRoot, env, moduleName }) {
  const code =
    moduleName === "server"
      ? "import sys; sys.path.insert(0, sys.argv[1]); import server; print(server.app.title)"
      : // 同时 import 一个 site-packages 里的模块：依赖就在 resources\workers\site-packages，
        // 这条覆盖“第三方模块导入也不落 pyc”。
        "import sys; sys.path.insert(0, sys.argv[1]); import local_worker_paths; import fake_dependency; print('ok')";
  return spawnSync(python, ["-c", code, stagingRoot], {
    cwd: path.join(stagingRoot, "tts_local"),
    env,
    encoding: "utf8",
    timeout: 120000,
  });
}

const PYTHON = findPython312();
const SITE_PACKAGES = findSitePackages();

test(
  "worker env 固定 PYTHONDONTWRITEBYTECODE=1：真导入后 staging 不生成 __pycache__",
  { skip: PYTHON === null ? "本机没有 3.12 解释器（可用 STARDUST_TTS_WORKER_TEST_PYTHON 指定）" : false },
  () => {
    const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "p240-tts-nopyc-"));
    const controlStaging = path.join(tempRoot, "control-workers");
    const guardedStaging = path.join(tempRoot, "guarded-workers");
    const controlSitePackages = path.join(tempRoot, "control-site-packages");
    const guardedSitePackages = path.join(tempRoot, "guarded-site-packages");
    const writeFakeDependency = (sitePackages) => {
      fs.mkdirSync(sitePackages, { recursive: true });
      fs.writeFileSync(
        path.join(sitePackages, "fake_dependency.py"),
        "VALUE = 1\n",
        "utf8",
      );
    };
    try {
      copyWorkerSources(controlStaging);
      copyWorkerSources(guardedStaging);
      writeFakeDependency(controlSitePackages);
      writeFakeDependency(guardedSitePackages);

      const env = buildTtsWorkerEnv(
        {
          sitePackagesDir: guardedSitePackages,
          tempDir: path.resolve(os.tmpdir()),
          userProfile: os.homedir(),
        },
        process.env,
      );
      assert.equal(env.PYTHONDONTWRITEBYTECODE, "1");

      // 控制组：删掉这个键，证明“不设就会落 pyc”（测试有牙，不是永远绿）。
      const controlEnv = { ...env };
      delete controlEnv.PYTHONDONTWRITEBYTECODE;
      controlEnv.PYTHONPATH = controlSitePackages;
      const control = runImport({
        python: PYTHON,
        stagingRoot: controlStaging,
        env: controlEnv,
        moduleName: "local_worker_paths",
      });
      assert.equal(control.status, 0, control.stderr);
      assert.ok(
        findBytecode(controlStaging).length > 0,
        "控制组应在 worker 目录生成 __pycache__/*.pyc（否则本测试没有牙）",
      );
      assert.ok(
        findBytecode(controlSitePackages).length > 0,
        "控制组应在 site-packages 生成 __pycache__/*.pyc（依赖就在这个子树里）",
      );

      // 修复组：真实 buildTtsWorkerEnv 产物 → 两棵子树都零字节码。
      const guarded = runImport({
        python: PYTHON,
        stagingRoot: guardedStaging,
        env,
        moduleName: "local_worker_paths",
      });
      assert.equal(guarded.status, 0, guarded.stderr);
      assert.deepEqual(
        findBytecode(guardedStaging),
        [],
        "worker 导入后 worker 目录里不许出现 __pycache__/*.pyc",
      );
      assert.deepEqual(
        findBytecode(guardedSitePackages),
        [],
        "worker 导入后 site-packages 里不许出现 __pycache__/*.pyc",
      );
    } finally {
      fs.rmSync(tempRoot, { recursive: true, force: true });
    }
  },
);

test(
  "真 import server（含 fastapi/uvicorn 依赖）也不在 staging 生成 __pycache__",
  {
    skip:
      PYTHON === null || SITE_PACKAGES === null
        ? "本机没有 3.12 解释器或 3.12 site-packages（可用 STARDUST_TTS_WORKER_TEST_* 指定）"
        : false,
  },
  () => {
    const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "p240-tts-server-nopyc-"));
    const stagingRoot = path.join(tempRoot, "workers");
    try {
      copyWorkerSources(stagingRoot);
      const env = buildTtsWorkerEnv(
        {
          sitePackagesDir: SITE_PACKAGES,
          tempDir: path.resolve(os.tmpdir()),
          userProfile: os.homedir(),
        },
        process.env,
      );
      const result = runImport({
        python: PYTHON,
        stagingRoot,
        env,
        moduleName: "server",
      });
      assert.equal(result.status, 0, result.stderr);
      assert.match(result.stdout, /tts-local/);
      assert.deepEqual(
        findBytecode(stagingRoot),
        [],
        "真 server 导入后 staging 里不许出现 __pycache__/*.pyc",
      );
    } finally {
      fs.rmSync(tempRoot, { recursive: true, force: true });
    }
  },
);
