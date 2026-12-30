"use strict";

/**
 * 本地 TTS worker 单件契约（P-240 A1）：路径解析 / env 白名单 / 进程生命周期。
 *
 * 契约面（本地 TTS worker 服务件 + 本地 worker 路径解析件）：
 *   - 打包态可执行＝<resources>\python312\python.exe，脚本＝<resources>\workers\tts_local\server.py；
 *   - 固定端口 7862（server.py 的 `DEFAULT_PORT`），只绑 127.0.0.1；
 *   - `PYTHONPATH=<resources>\workers\site-packages`；
 *   - `LOCAL_WORKER_ALLOWED_ROOT` 必须是绝对路径（%TEMP%），空串/相对路径 worker 会 exit 2；
 *   - 就绪判据：先 TCP 等端口（300 ms × 10 s），端口通后**只打一次** `/health`
 *     （`/health` 会起 PowerShell 列嗓音，不能当廉价轮询）；
 *   - 停：Windows `taskkill /PID <pid> /T /F`，幂等。
 *
 * 全部假件注入（spawn / fetch / TCP 探测 / execFile），**不 spawn 真进程、不占端口**。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const path = require("node:path");

const {
  TTS_WORKER_DEFAULT_PORT,
  TTS_WORKER_HEALTH_PATH,
  TtsWorkerProcess,
  buildBackendEnv,
  buildTtsWorkerEnv,
  probeTtsWorker,
  resolveTtsWorkerCandidates,
} = require("../backend.js");

// ---------- 假件 ----------

const DESKTOP_DIR = path.resolve(__dirname, "..");
const PACKAGED_RESOURCES = path.join("C:", "app", "resources");
const PACKAGED_PYTHON = path.join(PACKAGED_RESOURCES, "python312", "python.exe");
const PACKAGED_SERVER = path.join(
  PACKAGED_RESOURCES,
  "workers",
  "tts_local",
  "server.py",
);
const PACKAGED_SITE_PACKAGES = path.join(PACKAGED_RESOURCES, "workers", "site-packages");

function makeFakeChild({ pid = 6161 } = {}) {
  const child = new EventEmitter();
  child.pid = pid;
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.killCalls = [];
  child.kill = (signal) => {
    child.killCalls.push(signal);
  };
  return child;
}

function healthyResponse({ available = true } = {}) {
  return {
    status: 200,
    statusText: "OK",
    ok: true,
    async json() {
      return { status: "ok", engine: "windows-sapi", available };
    },
  };
}

function makeWorker({
  child = makeFakeChild(),
  fetchImpl = async () => healthyResponse(),
  execFileImpl,
  probePortImpl = async () => true,
  platform = "win32",
  onExit = null,
} = {}) {
  const spawnCalls = [];
  const worker = new TtsWorkerProcess({
    spawnImpl: (execPath, args, options) => {
      spawnCalls.push({ execPath, args, options });
      return child;
    },
    execFileImpl: execFileImpl ?? (async () => {}),
    fetchImpl,
    probePortImpl,
    logger: { info: () => {}, warn: () => {}, error: () => {} },
    platform,
    host: "127.0.0.1",
    port: TTS_WORKER_DEFAULT_PORT,
    execPath: PACKAGED_PYTHON,
    scriptPath: PACKAGED_SERVER,
    env: { PYTHONPATH: PACKAGED_SITE_PACKAGES },
    onExit,
  });
  return { worker, child, spawnCalls };
}

// ══════════════════════════════════════════════════════════════════════
// 路径解析
// ══════════════════════════════════════════════════════════════════════

test("路径解析：打包态只认 resources\\python312 与 resources\\workers", () => {
  const resolved = resolveTtsWorkerCandidates({
    isPackaged: true,
    resourcesPath: PACKAGED_RESOURCES,
    desktopDir: DESKTOP_DIR,
    env: {},
  });
  assert.deepEqual(resolved.pythonCandidates, [PACKAGED_PYTHON]);
  assert.deepEqual(resolved.scriptCandidates, [PACKAGED_SERVER]);
  assert.equal(resolved.sitePackagesDir, PACKAGED_SITE_PACKAGES);
});

test("路径解析：开发态从仓库根 workers\\ 找源，Python 候选含 .venv312", () => {
  const repoRoot = path.resolve(DESKTOP_DIR, "..", "..");
  const resolved = resolveTtsWorkerCandidates({
    isPackaged: false,
    resourcesPath: PACKAGED_RESOURCES,
    desktopDir: DESKTOP_DIR,
    env: {},
  });
  assert.deepEqual(resolved.scriptCandidates, [
    path.join(repoRoot, "workers", "tts_local", "server.py"),
  ]);
  assert.equal(
    resolved.pythonCandidates[0],
    path.join(repoRoot, ".venv312", "Scripts", "python.exe"),
  );
  assert.equal(resolved.sitePackagesDir, path.join(repoRoot, "workers", "site-packages"));
});

test("路径解析：三个调试覆盖项独占（且只给父进程读）", () => {
  const overrides = {
    STARDUST_TTS_WORKER_PYTHON: path.join("D:", "py312", "python.exe"),
    STARDUST_TTS_WORKER_SCRIPT: path.join("D:", "worker", "server.py"),
    STARDUST_TTS_WORKER_SITE_PACKAGES: path.join("D:", "worker", "site-packages"),
  };
  for (const isPackaged of [false, true]) {
    const resolved = resolveTtsWorkerCandidates({
      isPackaged,
      resourcesPath: PACKAGED_RESOURCES,
      desktopDir: DESKTOP_DIR,
      env: overrides,
    });
    assert.equal(resolved.pythonCandidates[0], overrides.STARDUST_TTS_WORKER_PYTHON);
    assert.equal(resolved.scriptCandidates[0], overrides.STARDUST_TTS_WORKER_SCRIPT);
    assert.equal(resolved.sitePackagesDir, overrides.STARDUST_TTS_WORKER_SITE_PACKAGES);
  }
});

// ══════════════════════════════════════════════════════════════════════
// env 白名单
// ══════════════════════════════════════════════════════════════════════

test("env：PYTHONPATH / 允许根 / TEMP 一致 / PATH 前置系统目录", () => {
  const env = buildTtsWorkerEnv(
    {
      sitePackagesDir: PACKAGED_SITE_PACKAGES,
      tempDir: "C:\\Temp",
      userProfile: "C:\\Users\\tester",
    },
    {
      SYSTEMROOT: "C:\\Windows",
      PATH: "C:\\tools",
      TEMP: "C:\\StaleTemp",
      SECRET_TOKEN: "must-not-leak",
      STARDUST_TTS_WORKER_PYTHON: "C:\\debug\\python.exe",
      // 父进程的值不许漂移进 worker：worker 必须固定不写字节码（P-240 尾账）。
      PYTHONDONTWRITEBYTECODE: "0",
    },
  );

  assert.equal(env.PYTHONPATH, PACKAGED_SITE_PACKAGES);
  assert.equal(env.LOCAL_WORKER_ALLOWED_ROOT, "C:\\Temp");
  assert.equal(env.TEMP, "C:\\Temp");
  assert.equal(env.TMP, "C:\\Temp");
  assert.equal(env.PYTHONUTF8, "1");
  assert.equal(env.PYTHONIOENCODING, "utf-8");
  assert.equal(
    env.PYTHONDONTWRITEBYTECODE,
    "1",
    "worker 的依赖在 resources 里：必须固定不写 .pyc（父进程的值不许漂移进来）",
  );
  assert.equal(env.USERPROFILE, "C:\\Users\\tester");
  const pathParts = env.PATH.split(path.delimiter);
  assert.equal(pathParts[0], path.join("C:\\Windows", "System32"));
  assert.equal(
    pathParts[1],
    path.join("C:\\Windows", "System32", "WindowsPowerShell", "v1.0"),
  );
  assert.ok(pathParts.includes("C:\\tools"), "基础 PATH 必须保留（PowerShell/ffmpeg 查找）");
  assert.equal("SECRET_TOKEN" in env, false, "白名单不许继承任意父进程变量");
  assert.equal(
    "STARDUST_TTS_WORKER_PYTHON" in env,
    false,
    "调试逃生门只给父进程用，不许进子进程",
  );
});

test("env：开发态没有 site-packages 时不写 PYTHONPATH（用 venv 自己的依赖）", () => {
  const env = buildTtsWorkerEnv(
    { sitePackagesDir: null, tempDir: "C:\\Temp", userProfile: "C:\\Users\\tester" },
    { SYSTEMROOT: "C:\\Windows" },
  );
  assert.equal("PYTHONPATH" in env, false);
  assert.equal(env.LOCAL_WORKER_ALLOWED_ROOT, "C:\\Temp");
  assert.equal(env.PYTHONDONTWRITEBYTECODE, "1");
});

test("env：允许根/依赖目录必须是绝对路径；userProfile 必填", () => {
  assert.throws(
    () =>
      buildTtsWorkerEnv(
        { sitePackagesDir: PACKAGED_SITE_PACKAGES, tempDir: "relative-temp", userProfile: "C:\\u" },
        {},
      ),
    /tempDir/,
  );
  assert.throws(
    () =>
      buildTtsWorkerEnv(
        { sitePackagesDir: "relative-site-packages", tempDir: "C:\\Temp", userProfile: "C:\\u" },
        {},
      ),
    /sitePackagesDir/,
  );
  assert.throws(
    () =>
      buildTtsWorkerEnv(
        { sitePackagesDir: null, tempDir: "C:\\Temp", userProfile: "" },
        {},
      ),
    /userProfile/,
  );
});

test("buildBackendEnv：给定 tempDir 时 TEMP/TMP 与 worker 同源（synthesize 的 %TEMP% 要一致）", () => {
  const env = buildBackendEnv(
    {
      webDistDir: "C:/app/web",
      logDir: "C:/logs",
      projectsDir: "C:/projects",
      dataDir: "C:/cache",
      nonce: "nonce-1",
      userProfile: "C:/Users/tester",
      tempDir: "C:\\Temp",
    },
    { TEMP: "C:\\Stale", TMP: "C:\\Stale", SYSTEMROOT: "C:\\Windows" },
  );
  assert.equal(env.TEMP, "C:\\Temp");
  assert.equal(env.TMP, "C:\\Temp");
});

// ══════════════════════════════════════════════════════════════════════
// 端口预检（复用 / 外来占用 / 没有监听）
// ══════════════════════════════════════════════════════════════════════

test("端口预检：自家 worker 健康 → healthy（可复用）", async () => {
  const result = await probeTtsWorker({
    host: "127.0.0.1",
    port: TTS_WORKER_DEFAULT_PORT,
    fetchImpl: async () => healthyResponse(),
  });
  assert.equal(result.kind, "healthy");
  assert.equal(result.available, true);
  assert.equal(result.engine, "windows-sapi");
});

test("端口预检：没有监听（ECONNREFUSED）→ absent", async () => {
  const result = await probeTtsWorker({
    host: "127.0.0.1",
    port: TTS_WORKER_DEFAULT_PORT,
    fetchImpl: async () => {
      throw Object.assign(new Error("fetch failed"), { cause: { code: "ECONNREFUSED" } });
    },
  });
  assert.equal(result.kind, "absent");
});

test("端口预检：有监听但不是我们的 worker → foreign（不 spawn、不误杀）", async () => {
  const result = await probeTtsWorker({
    host: "127.0.0.1",
    port: TTS_WORKER_DEFAULT_PORT,
    fetchImpl: async () => ({
      status: 404,
      statusText: "Not Found",
      ok: false,
      async json() {
        return {};
      },
    }),
  });
  assert.equal(result.kind, "foreign");
});

test("端口预检：超时/其它网络错误 → foreign（端口可能被别的程序占着）", async () => {
  const result = await probeTtsWorker({
    host: "127.0.0.1",
    port: TTS_WORKER_DEFAULT_PORT,
    fetchImpl: async () => {
      throw Object.assign(new Error("The operation was aborted"), { name: "TimeoutError" });
    },
  });
  assert.equal(result.kind, "foreign");
});

// ══════════════════════════════════════════════════════════════════════
// 生命周期
// ══════════════════════════════════════════════════════════════════════

test("start：argv=server.py、cwd=worker 目录、env 原样、幂等", () => {
  const { worker, spawnCalls } = makeWorker();
  const first = worker.start();
  assert.equal(first.ok, true);
  assert.equal(spawnCalls.length, 1);
  assert.equal(spawnCalls[0].execPath, PACKAGED_PYTHON);
  assert.deepEqual(spawnCalls[0].args, [PACKAGED_SERVER]);
  assert.equal(
    spawnCalls[0].options.cwd,
    path.dirname(PACKAGED_SERVER),
    "cwd 必须是 worker 目录（server.py 靠 __file__ 向上找 local_worker_paths.py）",
  );
  assert.equal(spawnCalls[0].options.windowsHide, true);
  assert.deepEqual(spawnCalls[0].options.stdio, ["ignore", "pipe", "pipe"]);
  assert.equal(spawnCalls[0].options.detached, false);

  const second = worker.start();
  assert.equal(second.ok, true);
  assert.equal(second.alreadyStarted, true);
  assert.equal(spawnCalls.length, 1, "重复 start 不许再 spawn 一个（多出来的进程没人收）");
});

test("start：spawn 抛错 → spawn-error，不冒泡", () => {
  const worker = new TtsWorkerProcess({
    spawnImpl: () => {
      throw new Error("spawn ENOENT");
    },
    fetchImpl: async () => healthyResponse(),
    probePortImpl: async () => true,
    logger: { info: () => {}, warn: () => {}, error: () => {} },
    platform: "win32",
    host: "127.0.0.1",
    port: TTS_WORKER_DEFAULT_PORT,
    execPath: PACKAGED_PYTHON,
    scriptPath: PACKAGED_SERVER,
    env: {},
  });
  const result = worker.start();
  assert.equal(result.ok, false);
  assert.equal(result.kind, "spawn-error");
  assert.match(result.message, /ENOENT/);
});

test("waitForReady：先 TCP 等端口，端口通后只打一次 /health", async () => {
  const probeResults = [false, false, true];
  let portProbes = 0;
  let healthCalls = 0;
  const { worker, child } = makeWorker({
    probePortImpl: async () => {
      const value = probeResults[Math.min(portProbes, probeResults.length - 1)];
      portProbes += 1;
      return value;
    },
    fetchImpl: async (url) => {
      healthCalls += 1;
      assert.ok(url.endsWith(TTS_WORKER_HEALTH_PATH), url);
      return healthyResponse({ available: true });
    },
  });
  worker.start();
  const ready = await worker.waitForReady({ timeoutMs: 200, intervalMs: 1 });
  assert.equal(ready.kind, "healthy");
  assert.equal(ready.available, true);
  assert.equal(ready.engine, "windows-sapi");
  assert.equal(portProbes, 3);
  assert.equal(healthCalls, 1, "端口通后只许打一次 /health（它会起 PowerShell）");
  assert.equal(child.listenerCount("exit") >= 1, true);
});

test("waitForReady：/health 200 但 available=false 仍算就绪（引擎降级不是启动失败）", async () => {
  const { worker } = makeWorker({
    fetchImpl: async () => healthyResponse({ available: false }),
  });
  worker.start();
  const ready = await worker.waitForReady({ timeoutMs: 100, intervalMs: 1 });
  assert.equal(ready.kind, "healthy");
  assert.equal(ready.available, false);
});

test("waitForReady：就绪前退出 → exited（不干等到超时）", async () => {
  const { worker, child } = makeWorker({ probePortImpl: async () => false });
  worker.start();
  setImmediate(() => child.emit("exit", 1, null));
  const ready = await worker.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.equal(ready.kind, "exited");
  assert.equal(ready.code, 1);
});

test("waitForReady：端口一直不开 → timeout（带最后探测说明）", async () => {
  const { worker } = makeWorker({ probePortImpl: async () => false });
  worker.start();
  const ready = await worker.waitForReady({ timeoutMs: 40, intervalMs: 5 });
  assert.equal(ready.kind, "timeout");
  assert.match(String(ready.lastProbeDetail), /端口/);
});

test("waitForReady：端口通但 /health 形状不对 → health-invalid", async () => {
  const { worker } = makeWorker({
    fetchImpl: async () => ({
      status: 500,
      statusText: "Internal Server Error",
      ok: false,
      async json() {
        return {};
      },
    }),
  });
  worker.start();
  const ready = await worker.waitForReady({ timeoutMs: 100, intervalMs: 1 });
  assert.equal(ready.kind, "health-invalid");
  assert.match(String(ready.lastProbeDetail), /HTTP 500/);
});

test("stop（Windows）：taskkill /PID /T /F，幂等，第二次不再杀", async () => {
  const calls = [];
  const child = makeFakeChild({ pid: 6161 });
  const { worker } = makeWorker({
    child,
    execFileImpl: (command, args, options, done) => {
      calls.push({ command, args });
      setImmediate(() => child.emit("exit", 0, null));
      if (typeof done === "function") done(null);
    },
  });
  worker.start();
  const first = await worker.stop();
  assert.equal(first.ok, true);
  assert.equal(first.forced, true);
  assert.deepEqual(calls, [{ command: "taskkill", args: ["/PID", "6161", "/T", "/F"] }]);

  // 与 BackendProcess/OpenCodeProcess 同口径：重复 stop 复用同一份结果（不再动作）。
  const second = await worker.stop();
  assert.equal(second.ok, true);
  assert.equal(calls.length, 1, "stop 必须幂等（二次 before-quit 不许重复杀）");
});

test("stop（POSIX）：先 SIGTERM，超时再 SIGKILL", async () => {
  const child = makeFakeChild({ pid: 6262 });
  const { worker } = makeWorker({ child, platform: "linux" });
  worker.start();
  const stopping = worker.stop();
  setImmediate(() => child.emit("exit", 0, null));
  const result = await stopping;
  assert.equal(result.ok, true);
  assert.deepEqual(child.killCalls, [undefined]);
});
