"use strict";

/**
 * backend.js 的单元测试（node:test，零依赖）。
 *
 * 钉住的行为契约：
 *   1. spawn 参数与 env 白名单（五枚键、无 NODE_ENV、空值拒绝）；
 *   2. 就绪状态机（200 / nonce 不符 / 超时 / 退出码 3 工作区被占 / 崩溃）；
 *   3. 端口探测（跳过被占端口、上限、非 EADDRINUSE 直报）；
 *   4. stop 幂等（child 已退空操作、并发只杀一次、taskkill 兜底参数）。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");

const {
  BackendProcess,
  MINIMAX_ENV_KEYS,
  buildBackendEnv,
  classifyExitFailure,
  findFreePort,
  firstExistingFile,
  generateNonce,
  EXIT_CODE_WORKSPACE_BUSY,
} = require("../backend.js");

// ---------- 假件 ----------

function makeFakeChild() {
  const child = new EventEmitter();
  child.pid = 4242;
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.killCalls = [];
  child.kill = (signal) => {
    child.killCalls.push(signal);
  };
  return child;
}

function makeFetch(sequence) {
  const calls = [];
  let index = 0;
  const fetchImpl = async () => {
    calls.push(index);
    const item = sequence[Math.min(index, sequence.length - 1)];
    index += 1;
    if (typeof item === "function") {
      return item();
    }
    return item;
  };
  fetchImpl.calls = calls;
  return fetchImpl;
}

function responseWith({ status = 200, nonce = null, statusText = "OK" } = {}) {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    headers: { get: (name) => (name === "X-Gateway-Nonce" ? nonce : null) },
  };
}

function makeFakeServer(behavior) {
  // behavior(port) -> "ok" | "busy"(EADDRINUSE) | "denied"(EACCES) | 其他字符串(error message)
  return () => {
    const server = new EventEmitter();
    server.listen = (options) => {
      const port = typeof options === "number" ? options : options.port;
      setImmediate(() => {
        const outcome = behavior(port);
        if (outcome === "ok") {
          server.emit("listening");
        } else if (outcome === "busy") {
          server.emit("error", Object.assign(new Error("address already in use"), { code: "EADDRINUSE" }));
        } else if (outcome === "denied") {
          server.emit("error", Object.assign(new Error("permission denied"), { code: "EACCES" }));
        } else {
          server.emit("error", new Error(outcome));
        }
      });
    };
    server.close = (callback) => {
      if (typeof callback === "function") {
        callback();
      }
    };
    return server;
  };
}

function makeBackend({ child, fetchImpl, execFileImpl, onExit, platform = "win32" } = {}) {
  const env = buildBackendEnv(
    {
      webDistDir: "C:/app/web/dist",
      logDir: "C:/app/logs",
      projectsDir: "C:/app/projects",
      dataDir: "C:/app/cache",
      nonce: "nonce-1",
      userProfile: "C:/Users/test",
    },
    { SYSTEMROOT: "C:\\Windows", TEMP: "C:\\Temp" },
  );
  return new BackendProcess({
    spawnImpl: () => child,
    execFileImpl: execFileImpl ?? (async () => {}),
    fetchImpl: fetchImpl ?? makeFetch([responseWith({ nonce: "nonce-1" })]),
    logger: { info: () => {}, warn: () => {}, error: () => {} },
    platform,
    host: "127.0.0.1",
    port: 8001,
    execPath: "C:/exe/canvas-gateway.exe",
    workspaceDir: "C:/ws",
    env,
    nonce: "nonce-1",
    onExit,
  });
}

// ---------- nonce ----------

test("generateNonce：32 位十六进制，两次不同", () => {
  const first = generateNonce();
  const second = generateNonce();
  assert.match(first, /^[0-9a-f]{32}$/);
  assert.notEqual(first, second);
});

// ---------- env 白名单 ----------

test("buildBackendEnv：五枚产品键＋OS 基线＋USERPROFILE，其余不转发", () => {
  const baseEnv = {
    HOMEDRIVE: "C:",
    HOMEPATH: "\\Users\\test",
    APPDATA: "C:\\Users\\test\\AppData\\Roaming",
    LOCALAPPDATA: "C:\\Users\\test\\AppData\\Local",
    TEMP: "C:\\Temp",
    TMP: "C:\\Temp",
    SYSTEMROOT: "C:\\Windows",
    WINDIR: "C:\\Windows",
    COMSPEC: "C:\\Windows\\System32\\cmd.exe",
    PATHEXT: ".COM;.EXE;.BAT",
    NUMBER_OF_PROCESSORS: "8",
    PROCESSOR_ARCHITECTURE: "AMD64",
    ProgramFiles: "C:\\Program Files",
    "ProgramFiles(x86)": "C:\\Program Files (x86)",
    ProgramW6432: "C:\\Program Files",
    CommonProgramFiles: "C:\\Program Files\\Common Files",
    COMFYUI_BASE_URL: "http://127.0.0.1:8188",
    // P-357：技能目录的显式入口——用户拍了「关自动外部、保留显式入口」，
    // 这两个变量必须能穿过桌面壳的白名单到达后端 `all_skills_dirs()`。
    EXTRA_SKILLS_DIRS: "D:\\cloud\\技能包",
    STARDUST_SKILLS_DIR: "D:\\custom-hub\\skills",
    USERPROFILE: "C:\\Users\\fallback",
    NODE_ENV: "production",
    SECRET_SHOULD_NOT_LEAK: "x",
  };
  const env = buildBackendEnv(
    {
      webDistDir: "C:/a/web/dist",
      logDir: "C:/a/logs",
      projectsDir: "C:/a/projects",
      dataDir: "C:/a/cache",
      nonce: "abc",
      userProfile: "C:/Users/test",
    },
    baseEnv,
  );
  assert.deepEqual(Object.keys(env).sort(), [
    "APPDATA",
    "COMFYUI_BASE_URL",
    "COMSPEC",
    "CommonProgramFiles",
    "EXTRA_SKILLS_DIRS",
    "GATEWAY_NONCE",
    "STARDUST_SKILLS_DIR",
    "STARDUST_DATA_DIR",
    "STARDUST_LOG_DIR",
    "STARDUST_PROJECTS_DIR",
    "STARDUST_WEB_DIST_DIR",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "NUMBER_OF_PROCESSORS",
    "PATHEXT",
    "PROCESSOR_ARCHITECTURE",
    "ProgramFiles",
    "ProgramFiles(x86)",
    "ProgramW6432",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "WINDIR",
  ].sort());
  assert.equal(env.STARDUST_WEB_DIST_DIR, "C:/a/web/dist");
  assert.equal(env.STARDUST_LOG_DIR, "C:/a/logs");
  assert.equal(env.STARDUST_PROJECTS_DIR, "C:/a/projects");
  assert.equal(env.STARDUST_DATA_DIR, "C:/a/cache");
  assert.equal(env.GATEWAY_NONCE, "abc");
  assert.equal(env.USERPROFILE, "C:/Users/test");
  assert.equal(env.SYSTEMROOT, "C:\\Windows");
  assert.equal(env.NODE_ENV, undefined);
  assert.equal(env.SECRET_SHOULD_NOT_LEAK, undefined);
});

test("buildBackendEnv：ProgramFiles 四键从 baseEnv 原样转发", () => {
  const baseEnv = {
    ProgramFiles: "C:\\PF-main",
    "ProgramFiles(x86)": "C:\\PF-x86",
    ProgramW6432: "C:\\PF-w6432",
    CommonProgramFiles: "C:\\PF-common",
  };
  const env = buildBackendEnv(
    {
      webDistDir: "C:/a/web/dist",
      logDir: "C:/a/logs",
      projectsDir: "C:/a/projects",
      dataDir: "C:/a/cache",
      nonce: "abc",
      userProfile: "C:/Users/test",
    },
    baseEnv,
  );
  assert.equal(env.ProgramFiles, baseEnv.ProgramFiles);
  assert.equal(env["ProgramFiles(x86)"], baseEnv["ProgramFiles(x86)"]);
  assert.equal(env.ProgramW6432, baseEnv.ProgramW6432);
  assert.equal(env.CommonProgramFiles, baseEnv.CommonProgramFiles);
});

test("buildBackendEnv：COMFYUI_BASE_URL 非空字符串原样转发，缺省/空串/非字符串不出现", () => {
  const options = {
    webDistDir: "C:/a/web/dist",
    logDir: "C:/a/logs",
    projectsDir: "C:/a/projects",
    dataDir: "C:/a/cache",
    nonce: "abc",
    userProfile: "C:/Users/test",
  };
  const url = "http://127.0.0.1:8188";
  const carried = buildBackendEnv(options, { COMFYUI_BASE_URL: url });
  assert.equal(carried.COMFYUI_BASE_URL, url);

  const padded = "  http://127.0.0.1:8188  ";
  assert.equal(
    buildBackendEnv(options, { COMFYUI_BASE_URL: padded }).COMFYUI_BASE_URL,
    padded,
  );

  for (const baseEnv of [
    {},
    { COMFYUI_BASE_URL: "" },
    { COMFYUI_BASE_URL: "   " },
    { COMFYUI_BASE_URL: 123 },
    { COMFYUI_BASE_URL: null },
  ]) {
    const env = buildBackendEnv(options, baseEnv);
    assert.equal(
      "COMFYUI_BASE_URL" in env,
      false,
      `不应转发 COMFYUI_BASE_URL=${JSON.stringify(baseEnv.COMFYUI_BASE_URL)}`,
    );
  }
});

test("buildBackendEnv：EXTRA_SKILLS_DIRS/STARDUST_SKILLS_DIR 非空原样转发，空值不出现", () => {
  const options = {
    webDistDir: "C:/a/web/dist",
    logDir: "C:/a/logs",
    projectsDir: "C:/a/projects",
    dataDir: "C:/a/cache",
    nonce: "abc",
    userProfile: "C:/Users/test",
  };
  // 值逐字保留（包括逗号分隔与前后空格）：白名单只负责放行，不改用户输入。
  const extras = " D:\\cloud\\技能包 ,~/dav/skills ";
  const hubSkills = "D:\\custom-hub\\skills";
  const carried = buildBackendEnv(options, {
    EXTRA_SKILLS_DIRS: extras,
    STARDUST_SKILLS_DIR: hubSkills,
  });
  assert.equal(carried.EXTRA_SKILLS_DIRS, extras);
  assert.equal(carried.STARDUST_SKILLS_DIR, hubSkills);

  for (const key of ["EXTRA_SKILLS_DIRS", "STARDUST_SKILLS_DIR"]) {
    for (const value of ["", "   ", 123, null, undefined]) {
      const env = buildBackendEnv(options, { [key]: value });
      assert.equal(
        key in env,
        false,
        `不应转发 ${key}=${JSON.stringify(value)}（非空字符串才放行）`,
      );
    }
  }
});

// ══════════════════════════════════════════════════════════════════════
// P-357：随包技能目录的优先级（用户显式设置永远优先；开发态不注入）
// ══════════════════════════════════════════════════════════════════════

const SKILLS_ENV_TEST_OPTIONS = Object.freeze({
  webDistDir: "C:/a/web/dist",
  logDir: "C:/a/logs",
  projectsDir: "C:/a/projects",
  dataDir: "C:/a/cache",
  nonce: "abc",
  userProfile: "C:/Users/test",
});
const PACKAGED_SKILLS_DIR = "C:\\Program Files\\Stardust\\resources\\skills";

test("buildBackendEnv：用户已设 STARDUST_SKILLS_DIR 时，随包技能目录不覆盖用户值", () => {
  const userDir = "D:\\custom-hub\\skills";
  const env = buildBackendEnv(
    { ...SKILLS_ENV_TEST_OPTIONS, packagedSkillsDir: PACKAGED_SKILLS_DIR },
    { STARDUST_SKILLS_DIR: userDir },
  );
  assert.equal(env.STARDUST_SKILLS_DIR, userDir);
});

test("buildBackendEnv：用户未设 STARDUST_SKILLS_DIR 时，打包态注入随包技能目录", () => {
  const env = buildBackendEnv(
    { ...SKILLS_ENV_TEST_OPTIONS, packagedSkillsDir: PACKAGED_SKILLS_DIR },
    {},
  );
  assert.equal(env.STARDUST_SKILLS_DIR, PACKAGED_SKILLS_DIR);
});

test("buildBackendEnv：开发态（不传 packagedSkillsDir）不注入 STARDUST_SKILLS_DIR", () => {
  const env = buildBackendEnv(SKILLS_ENV_TEST_OPTIONS, {});
  assert.equal("STARDUST_SKILLS_DIR" in env, false);
});

// ══════════════════════════════════════════════════════════════════════
// P-412 lane 1：MiniMax 凭据注入（只在显式传入 credentials 时写五枚键）
// ══════════════════════════════════════════════════════════════════════

const CREDENTIAL_TEST_OPTIONS = Object.freeze({
  webDistDir: "C:/a/web/dist",
  logDir: "C:/a/logs",
  projectsDir: "C:/a/projects",
  dataDir: "C:/a/cache",
  nonce: "abc",
  userProfile: "C:/Users/test",
});
const FAKE_MINIMAX_KEY = "sk-test-minimax-9876543210";

test("buildBackendEnv：默认不出现 MiniMax 五枚键，父环境同名变量也不透传", () => {
  const baseEnv = {
    SYSTEMROOT: "C:\\Windows",
    [MINIMAX_ENV_KEYS.apiKey]: FAKE_MINIMAX_KEY,
    [MINIMAX_ENV_KEYS.asrProvider]: "platform",
    [MINIMAX_ENV_KEYS.baseUrl]: "https://api.minimax.cn",
  };
  const env = buildBackendEnv(CREDENTIAL_TEST_OPTIONS, baseEnv);
  for (const key of Object.values(MINIMAX_ENV_KEYS)) {
    assert.equal(key in env, false, `默认不许出现 ${key}（凭据只能显式传入）`);
  }
});

test("buildBackendEnv：传 credentials 才多出五枚键，值与入参一致", () => {
  const credentials = {
    apiKey: FAKE_MINIMAX_KEY,
    baseUrl: "https://api.minimax.cn/",
    asrProvider: "platform",
    ttsProvider: "cloud",
    mediaEditProvider: "cloud",
  };
  const baseline = buildBackendEnv(CREDENTIAL_TEST_OPTIONS, {});
  const env = buildBackendEnv({ ...CREDENTIAL_TEST_OPTIONS, credentials }, {});

  const extraKeys = Object.keys(env)
    .filter((key) => !(key in baseline))
    .sort();
  assert.deepEqual(extraKeys, Object.values(MINIMAX_ENV_KEYS).sort());
  assert.equal(env[MINIMAX_ENV_KEYS.apiKey], FAKE_MINIMAX_KEY);
  assert.equal(env[MINIMAX_ENV_KEYS.baseUrl], "https://api.minimax.cn");
  assert.equal(env[MINIMAX_ENV_KEYS.asrProvider], "platform");
  assert.equal(env[MINIMAX_ENV_KEYS.ttsProvider], "cloud");
  assert.equal(env[MINIMAX_ENV_KEYS.mediaEditProvider], "cloud");
});

test("buildBackendEnv：credentials 只给 apiKey 时只多一枚键（默认仍本地轨）", () => {
  const baseline = buildBackendEnv(CREDENTIAL_TEST_OPTIONS, {});
  const env = buildBackendEnv(
    { ...CREDENTIAL_TEST_OPTIONS, credentials: { apiKey: FAKE_MINIMAX_KEY } },
    {},
  );
  const extraKeys = Object.keys(env)
    .filter((key) => !(key in baseline))
    .sort();
  assert.deepEqual(extraKeys, [MINIMAX_ENV_KEYS.apiKey]);
  assert.equal(env[MINIMAX_ENV_KEYS.apiKey], FAKE_MINIMAX_KEY);
  assert.equal(MINIMAX_ENV_KEYS.asrProvider in env, false);
  assert.equal(MINIMAX_ENV_KEYS.ttsProvider in env, false);
  assert.equal(MINIMAX_ENV_KEYS.mediaEditProvider in env, false);
});

test("buildBackendEnv：credentials 空值/非字符串/未知轨名一律拒绝，错误文案不含密钥", () => {
  const badCredentials = [
    { apiKey: "" },
    { apiKey: "   " },
    { apiKey: 42 },
    { apiKey: FAKE_MINIMAX_KEY, baseUrl: "" },
    { apiKey: FAKE_MINIMAX_KEY, baseUrl: "http://remote.example.com" },
    { apiKey: FAKE_MINIMAX_KEY, baseUrl: 42 },
    { apiKey: FAKE_MINIMAX_KEY, asrProvider: "" },
    { apiKey: FAKE_MINIMAX_KEY, asrProvider: "bogus" },
    { apiKey: FAKE_MINIMAX_KEY, ttsProvider: 42 },
    { apiKey: FAKE_MINIMAX_KEY, mediaEditProvider: "remote" },
    "sk-test-not-an-object",
  ];
  for (const credentials of badCredentials) {
    assert.throws(
      () => buildBackendEnv({ ...CREDENTIAL_TEST_OPTIONS, credentials }, {}),
      (error) => {
        assert.ok(error instanceof TypeError);
        assert.equal(
          error.message.includes(FAKE_MINIMAX_KEY),
          false,
          "错误文案不许回声密钥",
        );
        return /MINIMAX_API_KEY|MINIMAX_CLOUD_BASE_URL|ASR_PROVIDER|TTS_PROVIDER|MEDIA_EDIT_PROVIDER|credentials/.test(
          error.message,
        );
      },
      `必须拒绝 credentials=${JSON.stringify(credentials)}`,
    );
  }
});

test("buildBackendEnv：白名单键不许带空值（空字符串抛错）", () => {
  assert.throws(
    () =>
      buildBackendEnv({
        webDistDir: "",
        logDir: "x",
        projectsDir: "x",
        dataDir: "x",
        nonce: "x",
        userProfile: "C:/Users/test",
      }),
    TypeError,
  );
  assert.throws(
    () =>
      buildBackendEnv({
        webDistDir: "x",
        logDir: "x",
        projectsDir: "x",
        dataDir: "x",
        nonce: "   ",
        userProfile: "C:/Users/test",
      }),
    TypeError,
  );
});

// ---------- 随包基础 Python（2026-10-22，c594362a） ----------

test("buildBackendEnv：传 basePython 时注入 STARDUST_COMFYUI_BASE_PYTHON 且等于传入值", () => {
  const env = buildBackendEnv(
    {
      webDistDir: "C:/a/web/dist",
      logDir: "C:/a/logs",
      projectsDir: "C:/a/projects",
      dataDir: "C:/a/cache",
      nonce: "abc",
      userProfile: "C:/Users/test",
      basePython: "C:/app/resources/python312/python.exe",
    },
    {},
  );
  assert.equal(
    env.STARDUST_COMFYUI_BASE_PYTHON,
    "C:/app/resources/python312/python.exe",
  );
});

test("buildBackendEnv：不传或传 null 时不出现 STARDUST_COMFYUI_BASE_PYTHON 键", () => {
  const base = {
    webDistDir: "C:/a/web/dist",
    logDir: "C:/a/logs",
    projectsDir: "C:/a/projects",
    dataDir: "C:/a/cache",
    nonce: "abc",
    userProfile: "C:/Users/test",
  };
  const omitted = buildBackendEnv(base, {});
  assert.equal("STARDUST_COMFYUI_BASE_PYTHON" in omitted, false, "开发态不注入");
  const explicitNull = buildBackendEnv({ ...base, basePython: null }, {});
  assert.equal("STARDUST_COMFYUI_BASE_PYTHON" in explicitNull, false, "null = 不注入");
});

test("buildBackendEnv：basePython 空串/纯空白/非字符串抛 TypeError", () => {
  const base = {
    webDistDir: "C:/a/web/dist",
    logDir: "C:/a/logs",
    projectsDir: "C:/a/projects",
    dataDir: "C:/a/cache",
    nonce: "abc",
    userProfile: "C:/Users/test",
  };
  for (const bad of ["", "   ", 42]) {
    assert.throws(
      () => buildBackendEnv({ ...base, basePython: bad }, {}),
      TypeError,
      `basePython=${JSON.stringify(bad)} 必须响亮报错，不能静默当没设`,
    );
  }
});

// ---------- yt-dlp runner 的 Python（P-519） ----------

test("buildBackendEnv：传 basePython 时注入 STARDUST_PYTHON 且与 STARDUST_COMFYUI_BASE_PYTHON 同值", () => {
  const env = buildBackendEnv(
    {
      webDistDir: "C:/a/web/dist",
      logDir: "C:/a/logs",
      projectsDir: "C:/a/projects",
      dataDir: "C:/a/cache",
      nonce: "abc",
      userProfile: "C:/Users/test",
      basePython: "C:/app/resources/python312/python.exe",
    },
    {},
  );
  assert.equal(env.STARDUST_PYTHON, "C:/app/resources/python312/python.exe");
  assert.equal(
    env.STARDUST_PYTHON,
    env.STARDUST_COMFYUI_BASE_PYTHON,
    "两个键必须指向同一只随包 CPython",
  );
});

test("buildBackendEnv：不传或传 null 时不出现 STARDUST_PYTHON 键", () => {
  const base = {
    webDistDir: "C:/a/web/dist",
    logDir: "C:/a/logs",
    projectsDir: "C:/a/projects",
    dataDir: "C:/a/cache",
    nonce: "abc",
    userProfile: "C:/Users/test",
  };
  const omitted = buildBackendEnv(base, {});
  assert.equal("STARDUST_PYTHON" in omitted, false, "开发态不注入");
  const explicitNull = buildBackendEnv({ ...base, basePython: null }, {});
  assert.equal("STARDUST_PYTHON" in explicitNull, false, "null = 不注入");
});

test("buildBackendEnv：curatedNodesDir 注入策展节点源，缺省不造键", () => {
  const base = {
    webDistDir: "C:/a/web/dist",
    logDir: "C:/a/logs",
    projectsDir: "C:/a/projects",
    dataDir: "C:/a/cache",
    nonce: "abc",
    userProfile: "C:/Users/test",
  };
  const env = buildBackendEnv(
    { ...base, curatedNodesDir: "C:/app/resources/runtime-bundle/custom_nodes" },
    {},
  );
  assert.equal(
    env.STARDUST_COMFYUI_CURATED_NODES,
    "C:/app/resources/runtime-bundle/custom_nodes",
  );
  assert.equal("STARDUST_COMFYUI_CURATED_NODES" in buildBackendEnv(base, {}), false);
});

// ---------- 端口探测 ----------

test("findFreePort：前两个被占，第三个可用 → 回第三个", async () => {
  const port = await findFreePort({
    host: "127.0.0.1",
    startPort: 8001,
    maxTries: 5,
    createServerImpl: makeFakeServer((port) => (port <= 8002 ? "busy" : "ok")),
  });
  assert.equal(port, 8003);
});

test("findFreePort：EACCES 与 EADDRINUSE 同样跳过", async () => {
  const port = await findFreePort({
    host: "127.0.0.1",
    startPort: 8001,
    maxTries: 5,
    createServerImpl: makeFakeServer((port) => (port === 8002 ? "denied" : port === 8003 ? "ok" : "busy")),
  });
  assert.equal(port, 8003);
});

test("findFreePort：上限内全被占 → 拒绝并说明范围", async () => {
  await assert.rejects(
    findFreePort({
      host: "127.0.0.1",
      startPort: 8001,
      maxTries: 3,
      createServerImpl: makeFakeServer(() => "busy"),
    }),
    /no free port.*3 tries.*8001/i,
  );
});

test("findFreePort：非端口占用错误立即拒绝，不换端口重试", async () => {
  await assert.rejects(
    findFreePort({
      host: "127.0.0.1",
      startPort: 8001,
      maxTries: 3,
      createServerImpl: makeFakeServer(() => "boom"),
    }),
    /boom/,
  );
});

// ---------- 路径候选 ----------

test("firstExistingFile：按顺序取第一个存在的，全缺回 null", () => {
  const existsSync = (filePath) => filePath.endsWith("b.exe");
  assert.equal(firstExistingFile(["C:/a.exe", "C:/b.exe"], existsSync), "C:/b.exe");
  assert.equal(firstExistingFile(["C:/a.exe", "C:/c.exe"], existsSync), null);
});

// ---------- spawn ----------

test("start：spawn 参数与选项逐项钉死", () => {
  const child = makeFakeChild();
  const spawnCalls = [];
  const backend = makeBackend({ child });
  backend.spawnImpl = (execPath, args, options) => {
    spawnCalls.push({ execPath, args, options });
    return child;
  };
  const result = backend.start();
  assert.equal(result.ok, true);
  assert.equal(result.pid, 4242);
  assert.equal(spawnCalls.length, 1);
  const call = spawnCalls[0];
  assert.equal(call.execPath, "C:/exe/canvas-gateway.exe");
  assert.deepEqual(call.args, ["C:/ws", "--host", "127.0.0.1", "--port", "8001"]);
  assert.equal(call.options.windowsHide, true);
  assert.deepEqual(call.options.stdio, ["ignore", "pipe", "pipe"]);
  assert.equal(call.options.env, backend.env);
  // Windows 不脱离进程组（同口径）
  assert.equal(call.options.detached, false);
});

test("start：spawn 同步抛错 → 失败结果带 spawn-error 与消息", () => {
  const backend = makeBackend({ child: makeFakeChild() });
  backend.spawnImpl = () => {
    throw new Error("spawn boom");
  };
  const result = backend.start();
  assert.equal(result.ok, false);
  assert.equal(result.kind, "spawn-error");
  assert.match(result.message, /spawn boom/);
});

// ---------- 就绪状态机 ----------

test("waitForReady：先非 200 后 200+正确 nonce → healthy", async () => {
  const fetchImpl = makeFetch([responseWith({ status: 503, statusText: "Service Unavailable" }), responseWith({ nonce: "nonce-1" })]);
  const backend = makeBackend({ child: makeFakeChild(), fetchImpl });
  backend.start();
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.equal(result.kind, "healthy");
  assert.equal(result.url, "http://127.0.0.1:8001");
  assert.ok(fetchImpl.calls.length >= 2, "轮询至少两次");
});

test("waitForReady：nonce 不符（残留网关）不算就绪，轮询到正确 nonce → healthy", async () => {
  const fetchImpl = makeFetch([responseWith({ nonce: "stale-nonce" }), responseWith({ nonce: "nonce-1" })]);
  const backend = makeBackend({ child: makeFakeChild(), fetchImpl });
  backend.start();
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.equal(result.kind, "healthy");
});

test("waitForReady：nonce 一直不符 → 超时，明细点名 nonce", async () => {
  const fetchImpl = makeFetch([responseWith({ nonce: "stale-nonce" })]);
  const backend = makeBackend({ child: makeFakeChild(), fetchImpl });
  backend.start();
  const result = await backend.waitForReady({ timeoutMs: 80, intervalMs: 5 });
  assert.equal(result.kind, "timeout");
  assert.match(result.lastProbeDetail, /nonce/);
  // ★ 错误页会带出 lastProbeDetail：本轮注入的 nonce 不许出现在明细里（只报"不一致"）。
  assert.equal(result.lastProbeDetail.includes("nonce-1"), false, "不打印本轮注入的 nonce");
});

test("waitForReady：探测持续失败 → 超时，明细带最后一条探测", async () => {
  const fetchImpl = makeFetch([
    () => {
      throw new Error("ECONNREFUSED");
    },
  ]);
  const backend = makeBackend({ child: makeFakeChild(), fetchImpl });
  backend.start();
  const result = await backend.waitForReady({ timeoutMs: 80, intervalMs: 5 });
  assert.equal(result.kind, "timeout");
  assert.match(result.lastProbeDetail, /ECONNREFUSED/);
});

test("waitForReady：fetch 失败时带出底层 cause.code（ECONNREFUSED）", async () => {
  const fetchImpl = makeFetch([
    () => {
      const error = new Error("fetch failed");
      error.cause = { code: "ECONNREFUSED" };
      throw error;
    },
  ]);
  const backend = makeBackend({ child: makeFakeChild(), fetchImpl });
  backend.start();
  const result = await backend.waitForReady({ timeoutMs: 80, intervalMs: 5 });
  assert.equal(result.kind, "timeout");
  assert.match(result.lastProbeDetail, /ECONNREFUSED/);
});

test("waitForReady：轮询中退出码 3（工作区被占）→ workspace-busy", async () => {
  const child = makeFakeChild();
  const backend = makeBackend({ child, fetchImpl: makeFetch([responseWith({ status: 503 })]) });
  backend.start();
  setTimeout(() => child.emit("exit", EXIT_CODE_WORKSPACE_BUSY, null), 10);
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.equal(result.kind, "workspace-busy");
});

test("waitForReady：轮询中退出码 0（就绪前正常退出）→ exited-before-ready", async () => {
  const child = makeFakeChild();
  const backend = makeBackend({ child, fetchImpl: makeFetch([responseWith({ status: 503 })]) });
  backend.start();
  setTimeout(() => child.emit("exit", 0, null), 10);
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.equal(result.kind, "exited-before-ready");
  assert.equal(result.code, 0);
});

test("waitForReady：轮询中非零退出（崩溃）→ unexpected-exit 带退出码", async () => {
  const child = makeFakeChild();
  const backend = makeBackend({ child, fetchImpl: makeFetch([responseWith({ status: 503 })]) });
  backend.start();
  setTimeout(() => child.emit("exit", 7, null), 10);
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.equal(result.kind, "unexpected-exit");
  assert.equal(result.code, 7);
});

test("waitForReady：spawn 失败（error 事件 ENOENT）→ spawn-error", async () => {
  const child = makeFakeChild();
  const backend = makeBackend({ child, fetchImpl: makeFetch([responseWith({ status: 503 })]) });
  backend.start();
  setTimeout(() => child.emit("error", Object.assign(new Error("ENOENT: no such file"), { code: "ENOENT" })), 10);
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.equal(result.kind, "spawn-error");
  assert.match(result.message, /ENOENT/);
});

test("waitForReady：stderr 尾巴随失败结果带出", async () => {
  const child = makeFakeChild();
  const backend = makeBackend({ child, fetchImpl: makeFetch([responseWith({ status: 503 })]) });
  backend.start();
  child.stderr.emit("data", Buffer.from("traceback line 1\ntraceback line 2\n"));
  setTimeout(() => child.emit("exit", 7, null), 10);
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.match(result.stderrTail, /traceback line 2/);
});

test("waitForReady：GBK 编码的 stderr 尾巴按 GBK 兜底解码（中文可读）", async () => {
  const child = makeFakeChild();
  const backend = makeBackend({ child, fetchImpl: makeFetch([responseWith({ status: 503 })]) });
  backend.start();
  // GBK 字节：工作区（控制台代码页 936 下 Python stderr 的真实形状）
  child.stderr.emit("data", Buffer.from([0xb9, 0xa4, 0xd7, 0xf7, 0xc7, 0xf8, 0x0a]));
  setTimeout(() => child.emit("exit", 7, null), 10);
  const result = await backend.waitForReady({ timeoutMs: 500, intervalMs: 5 });
  assert.match(result.stderrTail, /工作区/);
});

// ---------- classifyExitFailure ----------

test("classifyExitFailure：按退出码/错误分类", () => {
  assert.equal(classifyExitFailure({ code: EXIT_CODE_WORKSPACE_BUSY, signal: null, spawnError: null }).kind, "workspace-busy");
  assert.equal(classifyExitFailure({ code: 0, signal: null, spawnError: null }).kind, "exited-before-ready");
  assert.equal(classifyExitFailure({ code: 9, signal: null, spawnError: null }).kind, "unexpected-exit");
  assert.equal(
    classifyExitFailure({ code: null, signal: null, spawnError: new Error("ENOENT") }).kind,
    "spawn-error",
  );
});

// ---------- stop ----------

test("stop：child 已退 → 空操作（不 kill、不 taskkill）", async () => {
  const child = makeFakeChild();
  const execFileCalls = [];
  const backend = makeBackend({ child, execFileImpl: async (cmd, args) => execFileCalls.push({ cmd, args }) });
  backend.start();
  child.emit("exit", 0, null);
  const result = await backend.stop({ graceMs: 10 });
  assert.equal(result.ok, true);
  assert.equal(result.alreadyStopped, true);
  assert.equal(child.killCalls.length, 0);
  assert.equal(execFileCalls.length, 0);
});

test("stop：未起过进程 → 空操作", async () => {
  const backend = makeBackend({ child: makeFakeChild() });
  const result = await backend.stop({ graceMs: 10 });
  assert.equal(result.ok, true);
  assert.equal(result.alreadyStopped, true);
});

test("stop：Windows POST 202 + 子进程 5s 内退出 → 优雅停，无 taskkill", async () => {
  const child = makeFakeChild();
  const fetchCalls = [];
  const execFileCalls = [];
  const backend = makeBackend({
    child,
    fetchImpl: async (url, options) => {
      fetchCalls.push({ url, options });
      setImmediate(() => child.emit("exit", 0, null));
      return responseWith({ status: 202, statusText: "Accepted" });
    },
    execFileImpl: async (cmd, args) => {
      execFileCalls.push({ cmd, args });
    },
  });
  backend.start();
  const result = await backend.stop({ killWaitMs: 50 });
  // 产品回体没有 literal `graceful` 字段：优雅＝forced:false ＋ 无 taskkill。
  assert.equal(result.ok, true);
  assert.equal(result.forced, false);
  assert.equal(result.alreadyStopped, false);
  assert.equal(fetchCalls.length, 1);
  assert.equal(fetchCalls[0].url, "http://127.0.0.1:8001/api/internal/shutdown");
  assert.equal(fetchCalls[0].options.method, "POST");
  assert.equal(fetchCalls[0].options.headers["X-Gateway-Nonce"], "nonce-1");
  assert.deepEqual(child.killCalls, []);
  assert.deepEqual(execFileCalls, []);
});

test("stop：Windows POST 关闭口后 5s 未退 → taskkill 一次，参数 /PID <pid> /T /F", async () => {
  const child = makeFakeChild();
  const fetchCalls = [];
  const execFileCalls = [];
  const backend = makeBackend({
    child,
    fetchImpl: async (url, options) => {
      fetchCalls.push({ url, options });
      return responseWith({ status: 202, statusText: "Accepted" });
    },
    execFileImpl: async (cmd, args) => {
      execFileCalls.push({ cmd, args });
      child.emit("exit", 1, null);
    },
  });
  backend.start();
  const started = Date.now();
  const result = await backend.stop({ graceMs: 10, killWaitMs: 50 });
  assert.equal(result.ok, true);
  assert.equal(result.forced, true);
  assert.ok(Date.now() - started >= 4500, "应等满 SHUTDOWN_SIGNAL_GRACE_MS（5s）");
  assert.deepEqual(child.killCalls, []);
  assert.equal(fetchCalls.length, 1);
  assert.equal(fetchCalls[0].url, "http://127.0.0.1:8001/api/internal/shutdown");
  assert.equal(fetchCalls[0].options.method, "POST");
  assert.equal(fetchCalls[0].options.headers["X-Gateway-Nonce"], "nonce-1");
  assert.deepEqual(execFileCalls, [{ cmd: "taskkill", args: ["/PID", "4242", "/T", "/F"] }]);
});

test("stop：并发两次只 POST 一次、taskkill 一次（幂等）", async () => {
  const child = makeFakeChild();
  const fetchCalls = [];
  const execFileCalls = [];
  const backend = makeBackend({
    child,
    fetchImpl: async (url, options) => {
      fetchCalls.push({ url, options });
      return responseWith({ status: 202, statusText: "Accepted" });
    },
    execFileImpl: async (cmd, args) => {
      execFileCalls.push({ cmd, args });
      child.emit("exit", 1, null);
    },
  });
  backend.start();
  const [first, second] = await Promise.all([
    backend.stop({ graceMs: 10, killWaitMs: 50 }),
    backend.stop({ graceMs: 10, killWaitMs: 50 }),
  ]);
  assert.equal(first, second, "并发 stop 共用同一次执行");
  assert.deepEqual(child.killCalls, []);
  assert.equal(fetchCalls.length, 1);
  assert.equal(execFileCalls.length, 1);
});

test("onExit：进程退出时回调一次（error 与 exit 双事件不重复）", async () => {
  const child = makeFakeChild();
  const exitCalls = [];
  const backend = makeBackend({ child, onExit: (info) => exitCalls.push(info) });
  backend.start();
  child.emit("exit", 5, null);
  child.emit("error", new Error("late error"));
  assert.equal(exitCalls.length, 1);
  assert.equal(exitCalls[0].code, 5);
  await backend.stop({ graceMs: 10 });
  assert.equal(exitCalls.length, 1);
});

test("stop：关闭口被拒 → 直接 taskkill；二次调用不重复 POST/taskkill", async () => {
  const child = makeFakeChild();
  const fetchCalls = [];
  const execFileCalls = [];
  const backend = makeBackend({
    child,
    fetchImpl: async (url, options) => {
      fetchCalls.push({ url, options });
      return responseWith({ status: 500, statusText: "Internal Server Error" });
    },
    execFileImpl: async (cmd, args) => execFileCalls.push({ cmd, args }),
  });
  backend.start();
  const first = await backend.stop({ graceMs: 10, killWaitMs: 20 });
  const second = await backend.stop({ graceMs: 10, killWaitMs: 20 });
  assert.equal(first, second, "二次 stop 复用同一次执行");
  assert.equal(first.ok, false);
  assert.match(first.reason, /仍未退出/);
  assert.deepEqual(child.killCalls, [], "Windows 硬杀路径也不再 child.kill");
  assert.equal(fetchCalls.length, 1, "POST 只发一次");
  assert.equal(execFileCalls.length, 1, "taskkill 只调一次");
});
