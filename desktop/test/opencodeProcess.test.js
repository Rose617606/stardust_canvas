"use strict";

/**
 * 随箱脑（opencode）单件契约：`desktop/backend.js` 的 `OpenCodeProcess` 与三件纯函数。
 *
 * 契约条目见 `tests/server/CONTRACT-opencode-brain.md` §4（DS-01…DS-08、DS-12）；
 * 覆盖面（主进程编排契约；判据名与形状保留）：
 *   - 二进制名/解析、体积闸、argv、env 凭据＋PATH 前置、随机凭据；
 *   - 健康判据（形状 `healthy===true && version:string`）与超时/间隔。
 *
 * 全部假件注入（spawn / fetch / statSync / execFile），**不 spawn 真进程、不联网**。
 * DS-12（重复 start）的幂等守卫已实现，用例钉住它。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const path = require("node:path");

const {
  ENV_OPENCODE_URL,
  OPENCODE_BINARY_NAME,
  OPENCODE_DEFAULT_PORT,
  OPENCODE_ENV_ASSISTANT_API_KEY,
  OPENCODE_EXE_ENV_OVERRIDE,
  OPENCODE_HEALTH_PATH,
  OPENCODE_MIN_BINARY_BYTES,
  OpenCodeProcess,
  buildBackendEnv,
  buildOpenCodeEnv,
  generateOpenCodeCredentials,
  resolveOpenCodeBinaryCandidates,
} = require("../backend.js");

// ---------- 假件 ----------

const DESKTOP_DIR = path.resolve(__dirname, "..");
const PACKAGED_RESOURCES = path.join("C:", "app", "resources");
const HEALTHY_BODY = { healthy: true, version: "1.2.3" };

function makeFakeChild({ pid = 5151 } = {}) {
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

function jsonResponse({
  status = 200,
  statusText = "OK",
  body = HEALTHY_BODY,
  jsonThrows = false,
} = {}) {
  return {
    status,
    statusText,
    ok: status >= 200 && status < 300,
    async json() {
      if (jsonThrows) {
        throw new SyntaxError("Unexpected token < in JSON");
      }
      return body;
    },
  };
}

function makeOpenCode({
  child = makeFakeChild(),
  fetchImpl = async () => jsonResponse(),
  execFileImpl,
  statSyncImpl = () => ({ size: OPENCODE_MIN_BINARY_BYTES + 1 }),
  platform = "win32",
  onExit = null,
  port = OPENCODE_DEFAULT_PORT,
} = {}) {
  const spawnCalls = [];
  const execFileCalls = [];
  const instance = new OpenCodeProcess({
    spawnImpl: (execPath, args, options) => {
      spawnCalls.push({ execPath, args, options });
      return child;
    },
    execFileImpl:
      execFileImpl ??
      ((cmd, args, options, done) => {
        execFileCalls.push({ cmd, args, options });
        if (typeof done === "function") {
          done(null);
        }
      }),
    fetchImpl,
    statSyncImpl,
    logger: { info: () => {}, warn: () => {}, error: () => {} },
    platform,
    host: "127.0.0.1",
    port,
    execPath: path.join(DESKTOP_DIR, "packaging", "opencode", OPENCODE_BINARY_NAME),
    env: { OPENCODE_SERVER_USERNAME: "u", OPENCODE_SERVER_PASSWORD: "p" },
    authHeader: "Basic dTpw",
    onExit,
  });
  return { instance, spawnCalls, execFileCalls, child };
}

async function settle(times = 4) {
  for (let index = 0; index < times; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

function sleep(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

// ══════════════════════════════════════════════════════════════════════
// DS-01 凭据
// ══════════════════════════════════════════════════════════════════════

test("凭据：两枚互不相同的非空 UUID（`crypto.randomUUID` 产物）", () => {
  const credentials = generateOpenCodeCredentials();
  assert.equal(typeof credentials.username, "string");
  assert.equal(typeof credentials.password, "string");
  assert.ok(credentials.username.length > 0);
  assert.ok(credentials.password.length > 0);
  assert.notEqual(credentials.username, credentials.password);
  assert.match(credentials.username, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
});

// ══════════════════════════════════════════════════════════════════════
// DS-02 二进制候选顺序
// ══════════════════════════════════════════════════════════════════════

test("二进制候选顺序：显式覆盖 > 安装包 > 构建产物 > 打包源", () => {
  const override = path.join("D:", "debug", "opencode.exe");
  const packaged = resolveOpenCodeBinaryCandidates({
    isPackaged: true,
    resourcesPath: PACKAGED_RESOURCES,
    desktopDir: DESKTOP_DIR,
    env: { [OPENCODE_EXE_ENV_OVERRIDE]: override },
  });
  assert.deepEqual(packaged, [
    override,
    path.join(PACKAGED_RESOURCES, "opencode", OPENCODE_BINARY_NAME),
  ]);

  const dev = resolveOpenCodeBinaryCandidates({
    isPackaged: false,
    resourcesPath: PACKAGED_RESOURCES,
    desktopDir: DESKTOP_DIR,
    env: {},
  });
  assert.deepEqual(dev, [
    path.join(DESKTOP_DIR, "..", "packaging", "out", "opencode", OPENCODE_BINARY_NAME),
    path.join(DESKTOP_DIR, "..", "packaging", "opencode", OPENCODE_BINARY_NAME),
  ]);
});

// ══════════════════════════════════════════════════════════════════════
// DS-03 子进程 env
// ══════════════════════════════════════════════════════════════════════

test("子进程 env：凭据＋USERPROFILE＋PATH 前置＋OS 基线，白名单外不转发", () => {
  const binaryPath = path.join("C:", "app", "resources", "opencode", OPENCODE_BINARY_NAME);
  const baseEnv = {
    PATH: "C:\\Windows\\system32;C:\\Tools",
    USERPROFILE: "C:\\Users\\tester",
    SYSTEMROOT: "C:\\Windows",
    TEMP: "C:\\Temp",
    HOME: "C:\\Users\\tester",
    NODE_ENV: "production",
    [OPENCODE_EXE_ENV_OVERRIDE]: "D:\\debug\\opencode.exe",
  };
  const env = buildOpenCodeEnv(
    { username: "u", password: "p", binaryPath, userProfile: "C:\\Users\\tester" },
    baseEnv,
  );

  assert.equal(env.OPENCODE_SERVER_USERNAME, "u");
  assert.equal(env.OPENCODE_SERVER_PASSWORD, "p");
  assert.equal(env.USERPROFILE, "C:\\Users\\tester");
  const binaryDir = path.dirname(binaryPath);
  assert.equal(env.PATH, `${binaryDir}${path.delimiter}${baseEnv.PATH}`);
  assert.equal(env.SYSTEMROOT, "C:\\Windows");
  assert.equal(env.TEMP, "C:\\Temp");
  assert.equal(env.HOME, "C:\\Users\\tester");
  assert.equal("NODE_ENV" in env, false, "白名单外变量不许漏进子进程");
  assert.equal(
    OPENCODE_EXE_ENV_OVERRIDE in env,
    false,
    "调试逃生门只给父进程用，不许进子进程",
  );
});

// P-226 Stage 1：产品 agent 配置注入。configPath 非空才写 OPENCODE_CONFIG；
// 缺省/空串**键不存在**（保住旧用例的精确集合），非字符串一律拒绝（不静默吞配置）。
test("子进程 env：configPath 非空注入 OPENCODE_CONFIG，缺省/空串不出现", () => {
  const binaryPath = path.join("C:", "app", "opencode.exe");
  const configPath = path.join("C:", "app", "resources", "opencode", "assistant.json");
  const baseEnv = { USERPROFILE: "C:\\Users\\tester", PATH: "C:\\Windows" };
  const request = { username: "u", password: "p", binaryPath, userProfile: "C:\\Users\\tester" };

  const withConfig = buildOpenCodeEnv({ ...request, configPath }, baseEnv);
  assert.equal(withConfig.OPENCODE_CONFIG, configPath);

  for (const absent of [undefined, null, "", "   "]) {
    const env = buildOpenCodeEnv({ ...request, configPath: absent }, baseEnv);
    assert.equal(
      "OPENCODE_CONFIG" in env,
      false,
      `configPath=${JSON.stringify(absent)} 时不许出现 OPENCODE_CONFIG`,
    );
  }
  assert.throws(() => buildOpenCodeEnv({ ...request, configPath: 42 }, baseEnv), TypeError);
});

// P-412 lane 1：助手 API key 只在调用方传入解密后的值时注入；默认不出现、
// 父环境里的同名变量也不许透传（白名单外）。测试只用假 key。
test("子进程 env：assistantApiKey 默认不出现、父环境同名变量不透传，传入才写", () => {
  const binaryPath = path.join("C:", "app", "opencode.exe");
  const baseEnv = {
    USERPROFILE: "C:\\Users\\tester",
    PATH: "C:\\Windows",
    [OPENCODE_ENV_ASSISTANT_API_KEY]: "sk-test-from-parent-env",
  };
  const request = { username: "u", password: "p", binaryPath, userProfile: "C:\\Users\\tester" };

  const withoutKey = buildOpenCodeEnv(request, baseEnv);
  assert.equal(
    OPENCODE_ENV_ASSISTANT_API_KEY in withoutKey,
    false,
    "默认不许出现助手 key（也不许从父环境透传）",
  );

  for (const absent of [undefined, null, "", "   "]) {
    const env = buildOpenCodeEnv({ ...request, assistantApiKey: absent }, baseEnv);
    assert.equal(
      OPENCODE_ENV_ASSISTANT_API_KEY in env,
      false,
      `assistantApiKey=${JSON.stringify(absent)} 时不许出现该键`,
    );
  }

  const withKey = buildOpenCodeEnv(
    { ...request, assistantApiKey: "sk-test-assistant-0123456789" },
    baseEnv,
  );
  assert.equal(withKey[OPENCODE_ENV_ASSISTANT_API_KEY], "sk-test-assistant-0123456789");
  assert.equal(OPENCODE_ENV_ASSISTANT_API_KEY, "STARDUST_ASSISTANT_API_KEY");
  assert.throws(
    () => buildOpenCodeEnv({ ...request, assistantApiKey: 42 }, baseEnv),
    TypeError,
  );
});

test("子进程 env：空凭据/空二进制/空 profile 一律拒绝（不静默无认证）", () => {
  const binaryPath = path.join("C:", "app", "opencode.exe");
  const baseEnv = { USERPROFILE: "C:\\Users\\tester", PATH: "C:\\Windows" };
  assert.throws(
    () =>
      buildOpenCodeEnv(
        { username: "", password: "p", binaryPath, userProfile: "C:\\Users\\tester" },
        baseEnv,
      ),
    TypeError,
  );
  assert.throws(
    () =>
      buildOpenCodeEnv(
        { username: "u", password: " ", binaryPath, userProfile: "C:\\Users\\tester" },
        baseEnv,
      ),
    TypeError,
  );
  assert.throws(
    () =>
      buildOpenCodeEnv(
        { username: "u", password: "p", binaryPath: "", userProfile: "C:\\Users\\tester" },
        baseEnv,
      ),
    TypeError,
  );
  assert.throws(
    () =>
      buildOpenCodeEnv(
        { username: "u", password: "p", binaryPath, userProfile: "" },
        { PATH: "C:\\Windows" },
      ),
    TypeError,
  );
});

// ══════════════════════════════════════════════════════════════════════
// DS-04 后端 env：OPENCODE_URL 注入
// ══════════════════════════════════════════════════════════════════════

test("后端 env：opencodeUrl 注入 OPENCODE_URL，缺省不出现，空串拒绝", () => {
  const base = {
    webDistDir: "C:/app/web/dist",
    logDir: "C:/app/logs",
    projectsDir: "C:/app/projects",
    dataDir: "C:/app/cache",
    nonce: "nonce-1",
    userProfile: "C:/Users/test",
  };
  const baseEnv = { SYSTEMROOT: "C:\\Windows" };

  const withUrl = buildBackendEnv(
    { ...base, opencodeUrl: "http://127.0.0.1:4096" },
    baseEnv,
  );
  assert.equal(withUrl[ENV_OPENCODE_URL], "http://127.0.0.1:4096");

  for (const absent of [undefined, null]) {
    const env = buildBackendEnv({ ...base, opencodeUrl: absent }, baseEnv);
    assert.equal(ENV_OPENCODE_URL in env, false, `opencodeUrl=${absent} 时不许出现该键`);
  }

  assert.throws(
    () => buildBackendEnv({ ...base, opencodeUrl: "" }, baseEnv),
    TypeError,
  );
  assert.throws(
    () => buildBackendEnv({ ...base, opencodeUrl: 42 }, baseEnv),
    TypeError,
  );
});

// ══════════════════════════════════════════════════════════════════════
// DS-05 start：体积闸 / argv / options
// ══════════════════════════════════════════════════════════════════════

test("start：体积闸拦下半截二进制（<1e6 不 spawn）", () => {
  const { instance, spawnCalls } = makeOpenCode({
    statSyncImpl: () => ({ size: OPENCODE_MIN_BINARY_BYTES - 1 }),
  });
  const result = instance.start();
  assert.equal(result.ok, false);
  assert.equal(result.kind, "binary-invalid");
  assert.equal(spawnCalls.length, 0);
});

test("start：stat 抛错 → binary-invalid（不 spawn、不抛）", () => {
  const { instance, spawnCalls } = makeOpenCode({
    statSyncImpl: () => {
      throw new Error("ENOENT");
    },
  });
  const result = instance.start();
  assert.equal(result.ok, false);
  assert.equal(result.kind, "binary-invalid");
  assert.match(result.message, /ENOENT/);
  assert.equal(spawnCalls.length, 0);
});

test("start：argv 逐字（serve --hostname --port）、stdio、windowsHide、detached", () => {
  const { instance, spawnCalls } = makeOpenCode({ port: 4096 });
  const result = instance.start();

  assert.deepEqual(result, { ok: true, pid: 5151 });
  assert.equal(spawnCalls.length, 1);
  const call = spawnCalls[0];
  assert.deepEqual(call.args, ["serve", "--hostname", "127.0.0.1", "--port", "4096"]);
  assert.equal(call.options.windowsHide, true);
  assert.deepEqual(call.options.stdio, ["ignore", "pipe", "pipe"]);
  assert.equal(call.options.detached, false, "win32 不开 detached（taskkill /T 收树）");
  assert.equal(call.options.env.OPENCODE_SERVER_USERNAME, "u");

  const posix = makeOpenCode({ platform: "linux" });
  posix.instance.start();
  assert.equal(posix.spawnCalls[0].options.detached, true, "POSIX 开 detached 收进程组");
});

test("start：spawn 抛错 → spawn-error（不冒泡）", () => {
  const { instance } = makeOpenCode();
  instance.spawnImpl = () => {
    throw new Error("EACCES");
  };
  const result = instance.start();
  assert.equal(result.ok, false);
  assert.equal(result.kind, "spawn-error");
  assert.match(result.message, /EACCES/);
});

// ══════════════════════════════════════════════════════════════════════
// DS-06 waitForReady
// ══════════════════════════════════════════════════════════════════════

test("waitForReady：200 + {healthy:true,version:string} 才算就绪（带 Basic 头）", async () => {
  const calls = [];
  const { instance } = makeOpenCode({
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      return jsonResponse();
    },
  });
  instance.start();
  const ready = await instance.waitForReady({ timeoutMs: 500, intervalMs: 5 });

  assert.deepEqual(ready, { kind: "healthy", url: "http://127.0.0.1:4096" });
  assert.equal(calls[0].url, `http://127.0.0.1:4096${OPENCODE_HEALTH_PATH}`);
  assert.equal(calls[0].options.headers.Authorization, "Basic dTpw");
});

test("waitForReady：非 200 / 坏 JSON / healthy 非 true / version 非字符串 → 继续探测，超时回 timeout", async () => {
  const badResponses = [
    jsonResponse({ status: 503, statusText: "Service Unavailable" }),
    jsonResponse({ jsonThrows: true }),
    jsonResponse({ body: { healthy: false, version: "1.0.0" } }),
    jsonResponse({ body: { healthy: true, version: 7 } }),
  ];
  for (const response of badResponses) {
    const { instance } = makeOpenCode({ fetchImpl: async () => response });
    instance.start();
    const ready = await instance.waitForReady({ timeoutMs: 40, intervalMs: 5 });
    assert.equal(ready.kind, "timeout", JSON.stringify(response));
    assert.equal(typeof ready.lastProbeDetail, "string");
    assert.ok(ready.lastProbeDetail.length > 0);
  }
});

test("waitForReady：轮询期间子进程退出 → 立刻 exited（code/signal/stderrTail）", async () => {
  const child = makeFakeChild();
  const { instance } = makeOpenCode({
    child,
    fetchImpl: async () => jsonResponse({ status: 503 }),
  });
  instance.start();
  child.stderr.emit("data", Buffer.from("opencode: boom\n"));
  setTimeout(() => child.emit("exit", 7, null), 30);

  const ready = await instance.waitForReady({ timeoutMs: 2000, intervalMs: 10 });
  assert.equal(ready.kind, "exited", "子进程退出要立刻返回，不许干等超时");
  assert.equal(ready.code, 7);
  assert.equal(ready.signal, null);
  assert.match(ready.stderrTail, /opencode: boom/);
});

// ══════════════════════════════════════════════════════════════════════
// DS-07 stop
// ══════════════════════════════════════════════════════════════════════

test("stop：win32 用 taskkill /PID <pid> /T /F，等退出后 forced=true", async () => {
  const child = makeFakeChild({ pid: 5151 });
  const calls = [];
  const { instance } = makeOpenCode({
    child,
    execFileImpl: (cmd, args, options, done) => {
      calls.push({ cmd, args });
      setTimeout(() => child.emit("exit", 0, null), 10);
      if (typeof done === "function") {
        done(null);
      }
    },
  });
  instance.start();
  const result = await instance.stop();

  assert.deepEqual(result, { ok: true, forced: true, alreadyStopped: false });
  assert.deepEqual(calls, [{ cmd: "taskkill", args: ["/PID", "5151", "/T", "/F"] }]);
});

test("stop：幂等（两次调用同一 promise，只杀一次）", async () => {
  const child = makeFakeChild({ pid: 5151 });
  const calls = [];
  const { instance } = makeOpenCode({
    child,
    execFileImpl: (cmd, args, options, done) => {
      calls.push({ cmd, args });
      setTimeout(() => child.emit("exit", 0, null), 30);
      if (typeof done === "function") {
        done(null);
      }
    },
  });
  instance.start();
  const first = instance.stop();
  const second = instance.stop();
  assert.equal(first, second, "并发 stop 必须复用同一 promise");
  await first;
  await sleep(40);
  assert.equal(calls.length, 1, "只许杀一次");
});

test("stop：已经退出 → alreadyStopped，不调 taskkill", async () => {
  const child = makeFakeChild({ pid: 5151 });
  const { instance, execFileCalls } = makeOpenCode({ child });
  instance.start();
  child.emit("exit", 0, null);
  const result = await instance.stop();
  assert.deepEqual(result, { ok: true, alreadyStopped: true });
  assert.equal(execFileCalls.length, 0);
});

test("stop：POSIX 先 SIGTERM，超时后 SIGKILL", async () => {
  const child = makeFakeChild({ pid: 5151 });
  child.kill = (signal) => {
    child.killCalls.push(signal);
    if (signal === "SIGKILL") {
      setTimeout(() => child.emit("exit", null, "SIGKILL"), 10);
    }
  };
  const { instance } = makeOpenCode({ child, platform: "linux" });
  instance.start();
  const result = await instance.stop();

  assert.deepEqual(child.killCalls, [undefined, "SIGKILL"]);
  assert.deepEqual(result, { ok: true, forced: true, alreadyStopped: false });
});

// ══════════════════════════════════════════════════════════════════════
// DS-08 退出记录
// ══════════════════════════════════════════════════════════════════════

test("退出记录：error 与 exit 都到也只回调一次，code/signal 各记一次", async () => {
  const child = makeFakeChild({ pid: 5151 });
  const exits = [];
  const { instance } = makeOpenCode({ child, onExit: (info) => exits.push(info) });
  instance.start();

  const spawnError = new Error("spawn ENOENT");
  child.emit("error", spawnError);
  child.emit("exit", 3, "SIGTERM");
  await settle();

  assert.equal(exits.length, 1, "onExit 只许调一次");
  assert.equal(instance.exitInfo.code, 3);
  assert.equal(instance.exitInfo.signal, "SIGTERM");
  assert.equal(instance.exitInfo.spawnError, spawnError);
  assert.equal(await instance.exitWait(), true);
});

// ══════════════════════════════════════════════════════════════════════
// DS-12 重复 start（契约 §4；幂等守卫已实现）
// ══════════════════════════════════════════════════════════════════════

test("重复 start：不得再 spawn 第二个子进程", () => {
  const { instance, spawnCalls } = makeOpenCode();
  const first = instance.start();
  assert.equal(first.ok, true);
  const second = instance.start();

  assert.equal(
    spawnCalls.length,
    1,
    `重复 start 又 spawn 了一个子进程（pid=${second.pid ?? "?"}）——契约 DS-12：已启动时不得新增子进程`,
  );
});
