"use strict";

/**
 * 后端网关（canvas-gateway.exe）＋脑（opencode.exe）的生命周期件：拉起 / 就绪探测 / 停掉。
 *
 * 本件**不 import electron**、不写任何界面文案——main.js 负责拼路径与中文人话，
 * 本件只负责协议与状态机（端口探测 / 拉起 / 就绪轮询 / 进程树终止）。
 *
 * ★ 2026-10-23 起本件也承载**随箱 opencode**（「opencode 随箱 spawn ＋ 脑接线」）：
 * Why 不另开 `opencode.js`——打包脚本 `build_desktop.ps1` 按**固定文件清单**拷
 * `desktop/*.js`，新开一件就要同步改打包器与布局断言；两者都是"子进程生命周期"，
 * 放同一件既守住单一职责的边界（协议与状态机），又不扩打包面。
 *
 * 四块：
 *   1. 纯函数：generateNonce / generateOpenCodeCredentials / buildBackendEnv（env 白名单）
 *      / buildOpenCodeEnv / resolveOpenCodeBinaryCandidates / findFreePort / firstExistingFile；
 *   2. BackendProcess：spawn → 轮询 /api/health/live（nonce 校验）→ 限时停（Windows taskkill 兜底）；
 *   3. OpenCodeProcess：spawn `opencode serve` → 轮询 /global/health（Basic 认证）→ 停进程树；
 *   4. classifyExitFailure：退出码 → 结构化失败种类（人话由 main.js 翻译）。
 */

const crypto = require("node:crypto");
const net = require("node:net");
const path = require("node:path");
const { execFile: nodeExecFile } = require("node:child_process");
// URL 口径（https 或本机回环 http）：主进程各消费者共用这一份，不各写一份。
const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

function normalizeBaseUrl(raw) {
  if (typeof raw !== "string" || raw.trim() === "") return null;
  let url;
  try {
    url = new URL(raw.trim());
  } catch {
    return null;
  }
  if (url.username !== "" || url.password !== "") return null;
  if (url.protocol === "https:") {
    return url.toString().replace(/\/+$/, "");
  }
  if (url.protocol === "http:" && LOOPBACK_HOSTS.has(url.hostname)) {
    return url.toString().replace(/\/+$/, "");
  }
  return null;
}

// ---------- 常量（对位出处见逐条注释；同值的 Python 侧常量是唯一事实源，改处要两处同改） ----------

// 就绪轮询间隔：300 ms（任务口径 300–500）。
const READY_POLL_INTERVAL_MS = 300;
// 单次探测超时：2000 ms。
const HEALTH_REQUEST_TIMEOUT_MS = 2000;
// 就绪总超时：60 s（任务口径；win32 平台下限 120 s，本次按 60 s，偏离登记在 README）。
const READY_TOTAL_TIMEOUT_MS = 60000;
// 端口探测上限：100 次。
const PORT_SEARCH_MAX_TRIES = 100;
// 端口搜索起点＝`src/server/entry.py` 的 `DEFAULT_PORT`（8001）同值（桌面侧 import 不到 Python）。
const BACKEND_DEFAULT_PORT = 8001;
// 停后端宽限与硬杀后等待：各 1000 ms。
const STOP_GRACE_MS = 1000;
const KILL_WAIT_MS = 1000;
// 内部关闭口（与 `src/server/routers/internal_shutdown.py` 的 `INTERNAL_SHUTDOWN_ROUTE_PATH` 同值）。
const INTERNAL_SHUTDOWN_PATH = "/api/internal/shutdown";
// 请求优雅退出的等待上限：本机回环，1.5 s 足够；失败不重试，直接转 taskkill。
const SHUTDOWN_REQUEST_TIMEOUT_MS = 1500;
// 发出退出信号后等后端走完 finally（清扫 + clean-exit 标记）的宽限。
const SHUTDOWN_SIGNAL_GRACE_MS = 5000;
// 工作区被占的退出码＝`src/server/instance_guard.py` 的 `EXIT_CODE_WORKSPACE_BUSY`（3）同值。
const EXIT_CODE_WORKSPACE_BUSY = 3;
// 健康路由与 nonce：`src/server/routers/health_probe.py` 的 `HEALTH_LIVE_PATH`、
// `src/canvas/health_probe.py` 的 `GATEWAY_NONCE_HEADER_NAME` / `GATEWAY_NONCE_ENV_VAR` 同值。
const HEALTH_LIVE_PATH = "/api/health/live";
const GATEWAY_NONCE_HEADER = "X-Gateway-Nonce";
const GATEWAY_NONCE_ENV = "GATEWAY_NONCE";
// 失败人话里附的后端 stderr 尾巴上限（字节级截尾，排障不靠猜）。
const STDERR_TAIL_MAX_CHARS = 8192;

// 产品键五枚（buildBackendEnv 必填、必须非空；枚举防魔法字符串）。
const ENV_WEB_DIST_DIR = "STARDUST_WEB_DIST_DIR";
const ENV_LOG_DIR = "STARDUST_LOG_DIR";
const ENV_PROJECTS_DIR = "STARDUST_PROJECTS_DIR";
const ENV_DATA_DIR = "STARDUST_DATA_DIR";
// 可选基础 Python 注入键：与 `src/comfyui_backend/constants.py` 的
// `RUNTIME_BASE_PYTHON_ENV` 同值。打包态由 main.js 指向随包 CPython；
// 开发态不传，让后端按 `.venv312` 回退。
const ENV_COMFYUI_BASE_PYTHON = "STARDUST_COMFYUI_BASE_PYTHON";
// P-519：yt-dlp runner 的 Python 注入键——与 `src/canvas/misc_ops.py` 的
// `STARDUST_PYTHON_ENV_VAR` 同值；yt-dlp 的 runner（`WebMedia.resolve_python`
// → `resolve_hub_python`）读它。P-519 起打包态由 `buildBackendEnv` 写同一只随包
// CPython（与 ENV_COMFYUI_BASE_PYTHON 同值）；开发态不注入。
const ENV_PYTHON_RUNTIME = "STARDUST_PYTHON";
// 随包策展节点源：与 Python `RUNTIME_CURATED_NODES_ENV` 同值。
const ENV_COMFYUI_CURATED_NODES = "STARDUST_COMFYUI_CURATED_NODES";
// 技能目录的显式入口（P-357）：打包态缺省注入随包目录，用户显式设置时优先。
const ENV_STARDUST_SKILLS_DIR = "STARDUST_SKILLS_DIR";
const ENV_EXTRA_SKILLS_DIRS = "EXTRA_SKILLS_DIRS";
// 随包技能目录名（P-357）：落点 <resources>\skills，与
// packaging\build_desktop.ps1 的 $BundledSkillsResourceDirName 同值。
const PACKAGED_SKILLS_DIR_NAME = "skills";

// ── 脑（opencode）协议面（2026-10-23 随箱 spawn）──────────────────────────
//
// 协议事实（随箱 opencode 的 CLI/HTTP 契约）：
//   - 二进制：`path.join(resourcesPath, "opencode", "opencode.exe")`，
//     最小体积 `1e6`；
//   - argv：`["serve", "--hostname", hostname, "--port", String(port)]`；
//   - 健康：`GET /global/health`，判据 `{healthy: true, version: string}`；
//     `healthCheckTimeout 3e4` / `healthCheckInterval 500`；
//   - 认证：`OPENCODE_SERVER_USERNAME` / `OPENCODE_SERVER_PASSWORD`，
//     凭据默认是两枚随机 UUID。
const ENV_OPENCODE_URL = "OPENCODE_URL";
const OPENCODE_BINARY_NAME = "opencode.exe";
// 调试逃生门：指向任意 opencode.exe（**不传给子进程**，与 STARDUST_BACKEND_EXE 同形）。
const OPENCODE_EXE_ENV_OVERRIDE = "STARDUST_OPENCODE_EXE";
// 打包态落点：<resources>/opencode/opencode.exe。
const PACKAGED_OPENCODE_DIR_NAME = "opencode";
// 开发态候选：构建产物目录与打包源目录（`packaging/opencode` 是 build_desktop 的源）。
const DEV_OPENCODE_RELATIVE_DIRS = ["..", "packaging", "out", "opencode"];
const DEV_OPENCODE_SOURCE_RELATIVE_DIRS = ["..", "packaging", "opencode"];
const OPENCODE_HOST = "127.0.0.1";
// 网关缺省 `DEFAULT_OPENCODE_URL = "http://127.0.0.1:4096"`——
// 桌面壳选端口也从它起，保持与"没接脑时手起一个 opencode"同一条习惯路径。
const OPENCODE_DEFAULT_PORT = 4096;
const OPENCODE_HEALTH_PATH = "/global/health";
const OPENCODE_HEALTH_REQUEST_TIMEOUT_MS = 2000;
const OPENCODE_READY_POLL_INTERVAL_MS = 500;
const OPENCODE_READY_TOTAL_TIMEOUT_MS = 30000;
const OPENCODE_STOP_KILL_WAIT_MS = 1000;
// 体积下限 1 MB（`OPENCODE_MIN_BINARY_BYTES`）：防把半截下载/占位文件当二进制。
const OPENCODE_MIN_BINARY_BYTES = 1000000;
const OPENCODE_ENV_SERVER_USERNAME = "OPENCODE_SERVER_USERNAME";
const OPENCODE_ENV_SERVER_PASSWORD = "OPENCODE_SERVER_PASSWORD";
// 产品 agent 配置文件的路径键（P-226）：opencode 用它加载 default_agent / system prompt /
// 工具表。Why 用文件而不是 `OPENCODE_CONFIG_CONTENT`：内联配置会撑大 Windows 32 KB
// 环境块（勘察 §6 风险表），文件路径只占几十字节。
const OPENCODE_ENV_CONFIG = "OPENCODE_CONFIG";
// P-412 lane 1：助手 provider 的 apiKey 在运行时配置里写成 `{env:...}` 占位，
// 真值只在 spawn 时由主进程从凭据保险箱解出后注入本变量；缺省键不存在。
const OPENCODE_ENV_ASSISTANT_API_KEY = "STARDUST_ASSISTANT_API_KEY";
// P-357：关掉 opencode 自带的外部技能扫描（用户主目录下的历史技能目录）。
// Why 固定写死、不从父环境透传：产品技能只认页面可管的三个来源
// （`canvas.skills_service.all_skills_dirs`）；外部目录在页面里不可见也不可控，
// 混进来等于绕过开关。`EXTRA_SKILLS_DIRS` 指向的目录仍经运行时 `skills.paths` 生效。
const OPENCODE_ENV_DISABLE_EXTERNAL_SKILLS = "OPENCODE_DISABLE_EXTERNAL_SKILLS";
const OPENCODE_DISABLE_EXTERNAL_SKILLS_VALUE = "1";

// ── 本地 TTS worker（P-240 A1，2026-10-24）────────────────────────────────
//
// 坐标：本地 TTS worker 服务件（`DEFAULT_HOST/DEFAULT_PORT`、`/health`、
// `/voices`、`/tts`）与本地 worker 路径解析件（`ALLOWED_ROOT_ENV`）。
// 打包落点：`<resources>\workers\tts_local\server.py` ＋
// `<resources>\workers\site-packages`（依赖），解释器复用 `<resources>\python312`。
//
// ★ 固定 7862（A1，不做动态端口）：网关 `src/canvas/tts_local.py` 的
// `DEFAULT_TTS_LOCAL_BASE_URL` 就写死这个口；端口必须在 backend spawn 前定死。
const TTS_WORKER_HOST = "127.0.0.1";
const TTS_WORKER_DEFAULT_PORT = 7862;
const TTS_WORKER_HEALTH_PATH = "/health";
// 就绪总超时：10 s。轮询间隔 300 ms —— 但**只探 TCP 端口**；`/health` 会起
// PowerShell 列 SAPI 嗓音，每次都是真进程，绝不能每 300 ms 打一次。
const TTS_WORKER_READY_TOTAL_TIMEOUT_MS = 10000;
const TTS_WORKER_READY_POLL_INTERVAL_MS = 300;
// 单次 TCP 探测/健康请求超时。
const TTS_WORKER_PORT_PROBE_TIMEOUT_MS = 500;
const TTS_WORKER_HEALTH_REQUEST_TIMEOUT_MS = 10000;
// 停 worker 的等待上限（taskkill /T /F 收 Python＋PowerShell 子进程）。
const TTS_WORKER_STOP_KILL_WAIT_MS = 3000;
const TTS_WORKER_ENV_PYTHONPATH = "PYTHONPATH";
// 与本地 worker 路径解析件的 `ALLOWED_ROOT_ENV` 同值（契约：必须绝对路径）。
const TTS_WORKER_ENV_ALLOWED_ROOT = "LOCAL_WORKER_ALLOWED_ROOT";
const TTS_WORKER_ENV_PYTHONUTF8 = "PYTHONUTF8";
const TTS_WORKER_ENV_PYTHONIOENCODING = "PYTHONIOENCODING";
// ★ P-240 尾账：候选运行后 `resources\workers` 会多出 252 个 `.pyc`（装到
// Program Files 后还可能因只读而报错）。worker 的依赖就装在 resources 里，
// 必须关掉字节码落盘；这是**固定值**，不随父进程环境漂移。
const TTS_WORKER_ENV_DONT_WRITE_BYTECODE = "PYTHONDONTWRITEBYTECODE";
// 三个本机调试逃生门（**只给父进程读，不进子进程白名单**）。
const TTS_WORKER_PYTHON_ENV_OVERRIDE = "STARDUST_TTS_WORKER_PYTHON";
const TTS_WORKER_SCRIPT_ENV_OVERRIDE = "STARDUST_TTS_WORKER_SCRIPT";
const TTS_WORKER_SITE_PACKAGES_ENV_OVERRIDE = "STARDUST_TTS_WORKER_SITE_PACKAGES";
const PACKAGED_PYTHON_DIR_NAME = "python312";
const PACKAGED_PYTHON_EXE_NAME = "python.exe";
const WORKERS_DIR_NAME = "workers";
const TTS_WORKER_DIR_NAME = "tts_local";
const TTS_WORKER_SERVER_FILE_NAME = "server.py";
const WORKER_SITE_PACKAGES_DIR_NAME = "site-packages";
// 开发态从 desktop/ 向上两级到仓库根（desktop 在仓库根下）。
const DEV_REPO_ROOT_RELATIVE_DIRS = ["..", ".."];

// OS 基线键：从父进程环境**原样转发**（缺了就跳过），给 Python/venv/子进程
// 找系统目录用。Why 不是「继承整个 process.env」：白名单仍要窄；这十六枚是
// Windows 上 venv（ensurepip）、tempfile、subprocess 与系统工具链的最小集合。
// Program Files 四键（2026-10-24 用户裁定补入）：MSVC/Windows SDK/Common Files
// 的查找根都在这里；缺了它们，子进程只认 `C:\Program Files` 默认值，装到别的卷
// 或 x86 前缀的工具链就找不到。
const OS_BASELINE_ENV_KEYS = [
  "HOMEDRIVE",
  "HOMEPATH",
  "APPDATA",
  "LOCALAPPDATA",
  "TEMP",
  "TMP",
  "SYSTEMROOT",
  "WINDIR",
  "COMSPEC",
  "PATHEXT",
  "NUMBER_OF_PROCESSORS",
  "PROCESSOR_ARCHITECTURE",
  "ProgramFiles",
  "ProgramFiles(x86)",
  "ProgramW6432",
  "CommonProgramFiles",
];
// `USERPROFILE` 单独走参数：Electron 里 `process.env.USERPROFILE` 可能缺失或
// 与 `os.homedir()` 不一致；venv 落在 `%USERPROFILE%\.stardust-c`，必须以主进程
// 认定 home 为准（由 main.js 传 `os.homedir()`）。
const ENV_USERPROFILE = "USERPROFILE";

// 产品透传键（P-220）：用户对本产品实例的**配置覆盖**，不是 OS 基线。
// Why 单列一组、不并入 `OS_BASELINE_ENV_KEYS`：那一组是"系统目录/运行时环境"，
// 缺了就该跳过；这一组是"用户显式配了就应生效"的输入，语义与失效后果都不同。
// 转发判据比基线更严：**非空字符串**才写（缺省/空串/全空白/非字符串都不出现），
// 免得空串被下游当成"用户配了空地址"。
// ★ P-357（2026-10-29）：`EXTRA_SKILLS_DIRS` / `STARDUST_SKILLS_DIR` 必须一起放行。
// Why：这两个是技能目录的**显式入口**（用户拍了"关自动外部、保留显式入口"），
// 由后端 `canvas.skills_service.all_skills_dirs()` 读取；桌面壳不转发的话，
// 打包态用户设了也到不了后端 ⇒ 显式入口等于不存在。
const PRODUCT_ENV_KEYS = [
  "COMFYUI_BASE_URL",
  ENV_EXTRA_SKILLS_DIRS,
  ENV_STARDUST_SKILLS_DIR,
];

// MiniMax 云轨凭据（P-412）：五枚键**只由调用方显式传 credentials 时写入**，
// 不并入 `PRODUCT_ENV_KEYS`——那一组是"父进程透传的用户配置"，这一组是
// "主进程保险箱解密后的一次性注入"，两者来源与失效语义不同。
// Why 不因填了 key 就切云：轨名是独立开关，缺省仍本地轨（Python 侧 DEFAULT_TRACK=local）。
const MINIMAX_ENV_KEYS = Object.freeze({
  apiKey: "MINIMAX_API_KEY",
  baseUrl: "MINIMAX_CLOUD_BASE_URL",
  asrProvider: "ASR_PROVIDER",
  ttsProvider: "TTS_PROVIDER",
  mediaEditProvider: "MEDIA_EDIT_PROVIDER",
});
// 轨名取值域与 Python 侧同源（唯一事实源）：
//   - `canvas/asr_transcriber.py`：local / platform（cloud 是 legacy 同义，另一供应商值已撤）；
//   - `canvas/tts_synthesizer.py` VALID_TRACKS：local / cloud / cloud_worker；
//   - `canvas/media_editor.py`：local / cloud。
// Why 不收录 legacy 同义值：存档的每一个值都必须是产品决定，不把"老部署兼容"漏进设置面。
const MINIMAX_TRACK_VALUES = Object.freeze({
  asrProvider: Object.freeze(["local", "platform"]),
  ttsProvider: Object.freeze(["local", "cloud", "cloud_worker"]),
  mediaEditProvider: Object.freeze(["local", "cloud"]),
});

// opencode 的 Bun 运行时需要的 OS 面：在既有基线之外补 PATH（它要能找到 rg/git 等工具）
// 与 HOME（非 Windows 兜底；Windows 上 HOME 常缺，缺了就跳过）。
const OPENCODE_OS_ENV_KEYS = [...OS_BASELINE_ENV_KEYS, "PATH", "HOME"];

// ---------- 纯函数 ----------

function generateNonce(randomBytesImpl = crypto.randomBytes) {
  return randomBytesImpl(16).toString("hex");
}

/**
 * 脑服务的 Basic 认证凭据：两枚随机 UUID（`crypto.randomUUID()`）。
 * Why 要认证：opencode 监听回环端口，但本机任何进程都能访问；随机凭据把这个面
 * 关起来（只把凭据交给网关）。空凭据 = 静默无认证，必须避免。
 */
function generateOpenCodeCredentials(randomUUIDImpl = crypto.randomUUID) {
  return { username: randomUUIDImpl(), password: randomUUIDImpl() };
}

function requireNonEmptyString(value, name) {
  if (typeof value !== "string" || value.trim() === "") {
    throw new TypeError(`${name} 必须是非空字符串`);
  }
  return value;
}

/**
 * opencode 二进制候选路径。顺序固定：
 *   1. `STARDUST_OPENCODE_EXE`（仅本机调试逃生门；**不进入 buildOpenCodeEnv 白名单**）；
 *   2. 打包态 `<resources>/opencode/opencode.exe`（随包同目录）；
 *   3. 开发态 `<repo>/packaging/out/opencode/opencode.exe`（构建产物）；
 *   4. 开发态 `<repo>/packaging/opencode/opencode.exe`（build_desktop 的源目录）。
 * Why 顺序：显式覆盖 > 安装包自带布局 > 构建产物 > 打包源。
 */
function resolveOpenCodeBinaryCandidates({ isPackaged, resourcesPath, desktopDir, env }) {
  const candidates = [];
  const override = env?.[OPENCODE_EXE_ENV_OVERRIDE];
  if (typeof override === "string" && override.trim() !== "") {
    candidates.push(override.trim());
  }
  if (isPackaged) {
    candidates.push(
      path.join(
        requireNonEmptyString(resourcesPath, "resourcesPath"),
        PACKAGED_OPENCODE_DIR_NAME,
        OPENCODE_BINARY_NAME,
      ),
    );
  } else {
    candidates.push(
      path.join(desktopDir, ...DEV_OPENCODE_RELATIVE_DIRS, OPENCODE_BINARY_NAME),
      path.join(desktopDir, ...DEV_OPENCODE_SOURCE_RELATIVE_DIRS, OPENCODE_BINARY_NAME),
    );
  }
  return candidates;
}

/**
 * opencode 子进程的 env 白名单：**服务器凭据 + USERPROFILE + OS 基线 + PATH，
 * 以及可选的产品 agent 配置路径**。
 *
 * Why 不继承 process.env：与 `buildBackendEnv` 同一条理由（开发工具链变量不该漏进
 * 子进程），且白名单顺带绕开 Windows 32 KB 环境块上限。
 * Why PATH 要带上二进制目录：随包的 `rg.exe` 与 `opencode.exe` 同目录，
 * 不在 PATH 上时 opencode 会尝试运行期下载 ripgrep。
 *
 * ★ `configPath`（P-226，可选）：非空字符串才注入 `OPENCODE_CONFIG`；缺省/空串/
 *   全空白一律**键不存在**（与产品透传键"不写空值"同口径）。它是产品 agent 配置的
 *   唯一注入面——没有它，opencode 会回落到内置 `build`（system prompt 自称底层产品，
 *   这正是 P-226 要修的 bug）。main.js 负责解析路径并做 fail-closed 校验；本函数
 *   只负责放行，不猜路径、不读文件。
 * ★ `assistantApiKey`（P-412，可选）：**只在调用方传入解密后的 key 时**写
 *   `STARDUST_ASSISTANT_API_KEY`；缺省/空串/全空白一律键不存在。运行配置里的
 *   apiKey 是 `{env:STARDUST_ASSISTANT_API_KEY}` 占位，真值只能走这条注入。
 *   父环境里的同名变量**不进白名单**（本函数只认显式参数），避免开发机环境漏进子进程。
 */
function buildOpenCodeEnv(
  { username, password, binaryPath, userProfile, configPath, assistantApiKey },
  baseEnv = process.env,
) {
  const resolvedUsername = requireNonEmptyString(username, "opencode username");
  const resolvedPassword = requireNonEmptyString(password, "opencode password");
  const resolvedBinaryPath = requireNonEmptyString(binaryPath, "opencode binaryPath");
  const fallbackProfile =
    typeof baseEnv?.[ENV_USERPROFILE] === "string"
      ? baseEnv[ENV_USERPROFILE].trim()
      : "";
  const resolvedProfile =
    typeof userProfile === "string" && userProfile.trim() !== ""
      ? userProfile.trim()
      : fallbackProfile;
  if (resolvedProfile === "") {
    throw new TypeError("opencode env userProfile 必须是非空字符串");
  }
  const binaryDir = path.dirname(resolvedBinaryPath);
  const basePath =
    typeof baseEnv?.PATH === "string" && baseEnv.PATH.trim() !== "" ? baseEnv.PATH : "";
  const env = {
    [OPENCODE_ENV_SERVER_USERNAME]: resolvedUsername,
    [OPENCODE_ENV_SERVER_PASSWORD]: resolvedPassword,
    [ENV_USERPROFILE]: resolvedProfile,
    [OPENCODE_ENV_DISABLE_EXTERNAL_SKILLS]: OPENCODE_DISABLE_EXTERNAL_SKILLS_VALUE,
    PATH: basePath === "" ? binaryDir : `${binaryDir}${path.delimiter}${basePath}`,
  };
  // 可选键的三种"没给"：undefined / null / 空串（含全空白）⇒ 键不存在。
  // 非字符串（数字/对象）是调用方 bug，必须响亮拒绝——静默忽略等于把脑放回 build。
  if (configPath !== undefined && configPath !== null) {
    if (typeof configPath !== "string") {
      throw new TypeError("opencode configPath 必须是字符串");
    }
    if (configPath.trim() !== "") {
      env[OPENCODE_ENV_CONFIG] = configPath;
    }
  }
  if (assistantApiKey !== undefined && assistantApiKey !== null) {
    if (typeof assistantApiKey !== "string") {
      throw new TypeError("opencode assistantApiKey 必须是字符串");
    }
    const trimmedApiKey = assistantApiKey.trim();
    if (trimmedApiKey !== "") {
      env[OPENCODE_ENV_ASSISTANT_API_KEY] = trimmedApiKey;
    }
  }
  for (const key of OPENCODE_OS_ENV_KEYS) {
    if (key === "PATH") {
      continue; // 已按「二进制目录在前」拼过，不再原样覆盖。
    }
    const value = baseEnv?.[key];
    if (typeof value === "string" && value.trim() !== "") {
      env[key] = value;
    }
  }
  return env;
}

/**
 * 本地 TTS worker 的路径候选（A1 随包布局）。
 *
 * 顺序固定：
 *   1. `STARDUST_TTS_WORKER_PYTHON` / `STARDUST_TTS_WORKER_SCRIPT` / `STARDUST_TTS_WORKER_SITE_PACKAGES`
 *      （仅本机调试逃生门；**不进入 buildTtsWorkerEnv 白名单**）；
 *   2. 打包态：`<resources>\python312\python.exe`、
 *      `<resources>\workers\tts_local\server.py`、`<resources>\workers\site-packages`；
 *   3. 开发态：仓库根 `workers\...`；Python 依次找 `.venv312` → `.venv`（均在仓库根）。
 * Why 覆盖项转绝对：子进程 cwd＝worker 目录，相对路径会落到 worker 目录而不是父进程 cwd。
 */
function resolveTtsWorkerCandidates({ isPackaged, resourcesPath, desktopDir, env }) {
  const pythonCandidates = [];
  const scriptCandidates = [];
  let sitePackagesDir = null;

  const pythonOverride = env?.[TTS_WORKER_PYTHON_ENV_OVERRIDE];
  if (typeof pythonOverride === "string" && pythonOverride.trim() !== "") {
    pythonCandidates.push(path.resolve(pythonOverride.trim()));
  }
  const scriptOverride = env?.[TTS_WORKER_SCRIPT_ENV_OVERRIDE];
  if (typeof scriptOverride === "string" && scriptOverride.trim() !== "") {
    scriptCandidates.push(path.resolve(scriptOverride.trim()));
  }
  const sitePackagesOverride = env?.[TTS_WORKER_SITE_PACKAGES_ENV_OVERRIDE];
  if (typeof sitePackagesOverride === "string" && sitePackagesOverride.trim() !== "") {
    sitePackagesDir = path.resolve(sitePackagesOverride.trim());
  }

  if (isPackaged) {
    const resolvedResources = requireNonEmptyString(resourcesPath, "resourcesPath");
    pythonCandidates.push(
      path.join(
        resolvedResources,
        PACKAGED_PYTHON_DIR_NAME,
        PACKAGED_PYTHON_EXE_NAME,
      ),
    );
    scriptCandidates.push(
      path.join(
        resolvedResources,
        WORKERS_DIR_NAME,
        TTS_WORKER_DIR_NAME,
        TTS_WORKER_SERVER_FILE_NAME,
      ),
    );
    if (sitePackagesDir === null) {
      sitePackagesDir = path.join(
        resolvedResources,
        WORKERS_DIR_NAME,
        WORKER_SITE_PACKAGES_DIR_NAME,
      );
    }
  } else {
    const repoRoot = path.join(desktopDir, ...DEV_REPO_ROOT_RELATIVE_DIRS);
    pythonCandidates.push(
      path.join(repoRoot, ".venv312", "Scripts", "python.exe"),
      path.join(repoRoot, ".venv", "Scripts", "python.exe"),
    );
    scriptCandidates.push(
      path.join(repoRoot, WORKERS_DIR_NAME, TTS_WORKER_DIR_NAME, TTS_WORKER_SERVER_FILE_NAME),
    );
    if (sitePackagesDir === null) {
      sitePackagesDir = path.join(
        repoRoot,
        WORKERS_DIR_NAME,
        WORKER_SITE_PACKAGES_DIR_NAME,
      );
    }
  }
  return { pythonCandidates, scriptCandidates, sitePackagesDir };
}

/**
 * 本地 TTS worker 的 env 白名单。
 *
 * `PYTHONPATH` 指向随包依赖目录；`LOCAL_WORKER_ALLOWED_ROOT` 必须是**绝对路径**
 * （契约见本地 worker 路径解析件：空串/相对路径 ⇒ worker 启动期 exit 2）。
 * Why 同时写 `TEMP/TMP`：网关 `LocalTtsSynthesizer.synthesize` 在 `%TEMP%` 下
 * `mkdtemp` 再把这个路径交给 worker；两边必须指同一个临时目录，否则 P-71 路径闸 400。
 * Why PATH 前置 System32 与 WindowsPowerShell：worker 用 `powershell.exe` 调
 * `System.Speech`（Windows PowerShell 5.1，**不是** pwsh）。
 */
function buildTtsWorkerEnv({ sitePackagesDir, tempDir, userProfile }, baseEnv = process.env) {
  if (typeof tempDir !== "string" || tempDir.trim() === "") {
    throw new TypeError("TTS worker env tempDir 必须是非空字符串");
  }
  if (!path.isAbsolute(tempDir)) {
    throw new TypeError(`TTS worker env tempDir 必须是绝对路径：${tempDir}`);
  }
  const fallbackProfile =
    typeof baseEnv?.[ENV_USERPROFILE] === "string" ? baseEnv[ENV_USERPROFILE].trim() : "";
  const resolvedProfile =
    typeof userProfile === "string" && userProfile.trim() !== ""
      ? userProfile.trim()
      : fallbackProfile;
  if (resolvedProfile === "") {
    throw new TypeError("TTS worker env userProfile 必须是非空字符串");
  }

  let resolvedSitePackages = null;
  if (sitePackagesDir !== undefined && sitePackagesDir !== null) {
    if (typeof sitePackagesDir !== "string" || sitePackagesDir.trim() === "") {
      throw new TypeError("TTS worker env sitePackagesDir 必须是非空字符串");
    }
    if (!path.isAbsolute(sitePackagesDir)) {
      throw new TypeError(
        `TTS worker env sitePackagesDir 必须是绝对路径：${sitePackagesDir}`,
      );
    }
    resolvedSitePackages = sitePackagesDir;
  }

  const env = {
    [TTS_WORKER_ENV_ALLOWED_ROOT]: tempDir,
    TEMP: tempDir,
    TMP: tempDir,
    [TTS_WORKER_ENV_PYTHONUTF8]: "1",
    [TTS_WORKER_ENV_PYTHONIOENCODING]: "utf-8",
    [TTS_WORKER_ENV_DONT_WRITE_BYTECODE]: "1",
    [ENV_USERPROFILE]: resolvedProfile,
    PATH: buildTtsWorkerPath(baseEnv),
  };
  if (resolvedSitePackages !== null) {
    env[TTS_WORKER_ENV_PYTHONPATH] = resolvedSitePackages;
  }
  copyEnvKeysIfNonEmpty(env, baseEnv, OS_BASELINE_ENV_KEYS);
  // Why 在基线转发之后再钉 TEMP/TMP：OS 基线里也有这两枚，顺序反了会被旧值盖掉。
  env.TEMP = tempDir;
  env.TMP = tempDir;
  env[ENV_USERPROFILE] = resolvedProfile;
  return env;
}

/** worker 子进程的 PATH：系统目录在前（PowerShell/系统工具），基础 PATH 原样在后。 */
function buildTtsWorkerPath(baseEnv) {
  const basePath =
    typeof baseEnv?.PATH === "string" && baseEnv.PATH.trim() !== "" ? baseEnv.PATH : "";
  const systemRoot =
    (typeof baseEnv?.SYSTEMROOT === "string" && baseEnv.SYSTEMROOT.trim() !== ""
      ? baseEnv.SYSTEMROOT
      : null) ??
    (typeof baseEnv?.SystemRoot === "string" && baseEnv.SystemRoot.trim() !== ""
      ? baseEnv.SystemRoot
      : null);
  const parts = [];
  if (systemRoot !== null) {
    parts.push(path.join(systemRoot, "System32"));
    parts.push(path.join(systemRoot, "System32", "WindowsPowerShell", "v1.0"));
  }
  if (basePath !== "") {
    parts.push(basePath);
  }
  return parts.join(path.delimiter);
}

/**
 * 拼 spawn 用的 env 白名单——**五枚必填产品键 + 可选基础 Python + OS 基线键 + USERPROFILE**。
 *
 * Why 显式白名单而不继承 process.env："把开发机环境带进子进程"是要防的坑
 * （开发工具链变量会漏进去）；产品键固定五枚，OS 基线只放行上面那张小表，
 * 比"先继承再删"更窄，也顺带绕开 Windows 32 KB 环境块上限。
 * Why 补 OS 基线（2026-10-22）：gateway 子进程要用 venv/ensurepip 建 ComfyUI
 * 运行环境；没有 `USERPROFILE/TEMP/SYSTEMROOT` 时 venv 可能落到相对 `~`，
 * 系统工具（`where`/`taskkill`）也可能找不到。`USERPROFILE` 由 main.js 传
 * `os.homedir()`，其余从 `baseEnv`（缺省 `process.env`）原样转发。
 * Why 基础 Python 可选（2026-10-22）：干净机没有系统 Python，打包态必须用
 * `<resources>\python312\python.exe` 建 ComfyUI venv；开发态不传，让后端按
 * `.venv312` 回退——**不改变**开发态原有的解析优先级。
 * Why 不带 NODE_ENV：后端在 `NODE_ENV=production` 且缺 `STARDUST_MAIN_BRIDGE_*` 时会
 * **拒绝一切删除**——这是防误删的**安全支**，不是坑。
 * ★ `opencodeUrl`（2026-10-23）：给了才注入 `OPENCODE_URL`（脑地址），不给/传
 *   `null` 时**键不存在**——保住既有"五枚产品键"精确集合的契约与旧用例。
 * ★ `COMFYUI_BASE_URL`（2026-10-24，P-220）：**产品透传键**——`baseEnv` 里是
 *   非空字符串才原样转发；缺省/空串/全空白/非字符串一律**键不存在**（不写空值）。
 *   它与 OS 基线分开列（`PRODUCT_ENV_KEYS`）：语义是"用户配置覆盖"而非系统环境。
 * ★ `packagedSkillsDir`（P-357）：打包态由 main.js 传 `<resources>\skills`；只在
 *   `baseEnv` **没有**非空 `STARDUST_SKILLS_DIR` 时注入，用户显式设置永远优先。
 *   开发态传 `null` ⇒ 键不存在，行为与以前一致。
 * ★ 已登记的边界：白名单**不含** `STARDUST_MAIN_BRIDGE_URL`／`STARDUST_MAIN_BRIDGE_TOKEN`
 *   ⇒ 桥接删除走 `fs.rm` **永久删除**（不进回收站）。要恢复回收站语义需产品拍板扩白名单，
 *   或由后端提供带 nonce 的删除端点；R1 不改变这条边界。
 * ★ `credentials`（P-412，可选）：主进程从凭据保险箱解出的 MiniMax 配置。缺省/传
 *   `null` ⇒ 五枚键**全不出现**（本地轨）；只有显式传入才写 `MINIMAX_API_KEY` 与
 *   可选的 `MINIMAX_CLOUD_BASE_URL` / `ASR_PROVIDER` / `TTS_PROVIDER` /
 *   `MEDIA_EDIT_PROVIDER`。它与 `PRODUCT_ENV_KEYS` 不混：那一组从父环境透传，
 *   这一组只来自保险箱、且空值/未知轨名一律响亮拒绝（错误文案只报 env 名）。
 * ★ `STARDUST_PYTHON`（P-519）：yt-dlp runner（`src/canvas/misc_ops.py` 的
 *   `WebMedia.resolve_python` → `resolve_hub_python`）读的 Python 注入键。打包态
 *   （传了 `basePython`）与 `STARDUST_COMFYUI_BASE_PYTHON` 同值注入同一只随包
 *   CPython；开发态不注入（键不存在）。不进 `PRODUCT_ENV_KEYS`：用户换 Python 走
 *   既有 `STARDUST_COMFYUI_BASE_PYTHON` 门。
 */
/**
 * 从父进程环境原样转发一组键：**只看非空字符串**（缺省/空串/全空白/非字符串一律
 * 不出现）。Why 不 trim 后写入：白名单只负责"放行"，值必须逐字保留——路径/URL
 * 前后空格若被我们悄悄改掉，出问题就无从对账。
 */
function copyEnvKeysIfNonEmpty(env, baseEnv, keys) {
  for (const key of keys) {
    const value = baseEnv?.[key];
    if (typeof value === "string" && value.trim() !== "") {
      env[key] = value;
    }
  }
}

function buildBackendEnv(
  {
    webDistDir,
    logDir,
    projectsDir,
    dataDir,
    nonce,
    userProfile,
    basePython,
    curatedNodesDir,
    packagedSkillsDir,
    opencodeUrl,
    tempDir,
    credentials,
  },
  baseEnv = process.env,
) {
  const entries = { webDistDir, logDir, projectsDir, dataDir, nonce };
  for (const [name, value] of Object.entries(entries)) {
    if (typeof value !== "string" || value.trim() === "") {
      throw new TypeError(`backend env ${name} must be a non-empty string`);
    }
  }
  const fallbackProfile =
    typeof baseEnv?.[ENV_USERPROFILE] === "string"
      ? baseEnv[ENV_USERPROFILE].trim()
      : "";
  const resolvedProfile =
    typeof userProfile === "string" && userProfile.trim() !== ""
      ? userProfile.trim()
      : fallbackProfile;
  if (resolvedProfile === "") {
    throw new TypeError("backend env userProfile must be a non-empty string");
  }

  // Why 显式区分「没传」与「传了空值」：开发态 main.js 传 null（不注入）；
  // 传了空串是调用方 bug，必须响亮地报，不能静默当没设。
  let resolvedBasePython = null;
  if (basePython !== undefined && basePython !== null) {
    if (typeof basePython !== "string" || basePython.trim() === "") {
      throw new TypeError("backend env basePython must be a non-empty string");
    }
    resolvedBasePython = basePython.trim();
  }

  let resolvedCuratedNodesDir = null;
  if (curatedNodesDir !== undefined && curatedNodesDir !== null) {
    if (typeof curatedNodesDir !== "string" || curatedNodesDir.trim() === "") {
      throw new TypeError("backend env curatedNodesDir must be a non-empty string");
    }
    if (!path.isAbsolute(curatedNodesDir)) {
      throw new TypeError(`backend env curatedNodesDir must be an absolute path: ${curatedNodesDir}`);
    }
    resolvedCuratedNodesDir = curatedNodesDir.trim();
  }

  // 随包技能目录同理：`null` = 开发态（不注入）；空串/相对路径是调用方 bug。
  let resolvedPackagedSkillsDir = null;
  if (packagedSkillsDir !== undefined && packagedSkillsDir !== null) {
    if (
      typeof packagedSkillsDir !== "string" ||
      packagedSkillsDir.trim() === ""
    ) {
      throw new TypeError("backend env packagedSkillsDir must be a non-empty string");
    }
    if (!path.isAbsolute(packagedSkillsDir)) {
      throw new TypeError(
        `backend env packagedSkillsDir must be an absolute path: ${packagedSkillsDir}`,
      );
    }
    resolvedPackagedSkillsDir = packagedSkillsDir.trim();
  }

  // 脑地址同理：`null` = 本次没有随箱 opencode（不开这个键）；空串是调用方 bug。
  let resolvedOpenCodeUrl = null;
  if (opencodeUrl !== undefined && opencodeUrl !== null) {
    if (typeof opencodeUrl !== "string" || opencodeUrl.trim() === "") {
      throw new TypeError("backend env opencodeUrl must be a non-empty string");
    }
    resolvedOpenCodeUrl = opencodeUrl.trim();
  }

  const env = {
    [ENV_WEB_DIST_DIR]: webDistDir,
    [ENV_LOG_DIR]: logDir,
    [ENV_PROJECTS_DIR]: projectsDir,
    [ENV_DATA_DIR]: dataDir,
    [GATEWAY_NONCE_ENV]: nonce,
    [ENV_USERPROFILE]: resolvedProfile,
  };
  if (resolvedBasePython !== null) {
    env[ENV_COMFYUI_BASE_PYTHON] = resolvedBasePython;
    // P-519：yt-dlp runner 读 STARDUST_PYTHON，与基础 Python 同值同一只随包 CPython。
    env[ENV_PYTHON_RUNTIME] = resolvedBasePython;
  }
  if (resolvedCuratedNodesDir !== null) {
    env[ENV_COMFYUI_CURATED_NODES] = resolvedCuratedNodesDir;
  }
  if (resolvedOpenCodeUrl !== null) {
    env[ENV_OPENCODE_URL] = resolvedOpenCodeUrl;
  }
  // 可选：显式临时目录（P-240）。网关的 `tempfile.mkdtemp` 与 TTS worker 的
  // `LOCAL_WORKER_ALLOWED_ROOT` 必须同源；父进程缺 TEMP 时不能靠两边各自 fallback。
  let resolvedTempDir = null;
  if (tempDir !== undefined && tempDir !== null) {
    if (typeof tempDir !== "string" || tempDir.trim() === "") {
      throw new TypeError("backend env tempDir must be a non-empty string");
    }
    if (!path.isAbsolute(tempDir)) {
      throw new TypeError(`backend env tempDir must be an absolute path: ${tempDir}`);
    }
    resolvedTempDir = tempDir;
  }
  copyEnvKeysIfNonEmpty(env, baseEnv, OS_BASELINE_ENV_KEYS);
  copyEnvKeysIfNonEmpty(env, baseEnv, PRODUCT_ENV_KEYS);
  // P-357：用户没显式设置 STARDUST_SKILLS_DIR 时，打包态默认指向随包技能目录。
  // Why 放在透传之后：PRODUCT_ENV_KEYS 已把用户值逐字写进 env；这里只在缺键时补，
  // 保证「用户目录优先」且显式入口不会被随包默认值盖掉。
  if (
    resolvedPackagedSkillsDir !== null &&
    env[ENV_STARDUST_SKILLS_DIR] === undefined
  ) {
    env[ENV_STARDUST_SKILLS_DIR] = resolvedPackagedSkillsDir;
  }
  if (resolvedTempDir !== null) {
    env.TEMP = resolvedTempDir;
    env.TMP = resolvedTempDir;
  }
  const resolvedCredentials = resolveMinimaxCredentials(credentials);
  if (resolvedCredentials !== null) {
    Object.assign(env, resolvedCredentials);
  }
  return env;
}

// 凭据值的长度上限：超长值通常是粘贴事故/注入尝试，响亮拒绝而不是写进 env。
const MAX_CREDENTIAL_SECRET_LENGTH = 4096;

/**
 * 校验并展开 MiniMax 凭据为 env 键值；`undefined`/`null` ⇒ 不注入任何键。
 *
 * Why 逐项校验而不是原样 Object.assign：这些值来自渲染层表单，进的是后端子进程
 * env；空串会让 Python 把它当成"用户配了空值"，未知轨名会让 Python 在运行期才响。
 * 错误文案只报 env 名，**绝不回显值**（值就是密钥）。
 */
function resolveMinimaxCredentials(credentials) {
  if (credentials === undefined || credentials === null) return null;
  if (typeof credentials !== "object" || Array.isArray(credentials)) {
    throw new TypeError("backend env credentials must be an object");
  }
  const apiKey = credentials.apiKey;
  if (
    typeof apiKey !== "string" ||
    apiKey.trim() === "" ||
    apiKey.length > MAX_CREDENTIAL_SECRET_LENGTH ||
    /[\r\n]/.test(apiKey)
  ) {
    throw new TypeError("backend env MINIMAX_API_KEY must be a non-empty string");
  }
  const resolved = { [MINIMAX_ENV_KEYS.apiKey]: apiKey.trim() };

  const baseUrl = credentials.baseUrl;
  if (baseUrl !== undefined && baseUrl !== null) {
    if (typeof baseUrl !== "string" || baseUrl.trim() === "") {
      throw new TypeError("backend env MINIMAX_CLOUD_BASE_URL must be a non-empty string");
    }
    const normalizedBaseUrl = normalizeBaseUrl(baseUrl);
    if (normalizedBaseUrl === null) {
      throw new TypeError(
        "backend env MINIMAX_CLOUD_BASE_URL must be https or loopback http",
      );
    }
    resolved[MINIMAX_ENV_KEYS.baseUrl] = normalizedBaseUrl;
  }

  for (const field of Object.keys(MINIMAX_TRACK_VALUES)) {
    const rawValue = credentials[field];
    if (rawValue === undefined || rawValue === null) continue;
    if (typeof rawValue !== "string" || !MINIMAX_TRACK_VALUES[field].includes(rawValue)) {
      throw new TypeError(
        `backend env ${MINIMAX_ENV_KEYS[field]} must be one of the supported track names`,
      );
    }
    resolved[MINIMAX_ENV_KEYS[field]] = rawValue;
  }
  return resolved;
}

/**
 * 找一个空闲端口：逐个 listen 探测，成功即 close 后返回该端口。
 *
 * Why 先占后放而不是 `listen(0)`：spawn 参数里的 `--port` 必须在拉起**之前**定死。
 * 探测-释放之间理论上会被别人抢走；抢走的下场＝后端起不来，由就绪状态机兜底。
 */
function findFreePort({ host, startPort, maxTries, createServerImpl }) {
  const createServer = createServerImpl ?? ((onConnection) => net.createServer(onConnection));
  return new Promise((resolvePort, rejectPort) => {
    let attempts = 0;
    const tryPort = (port) => {
      if (attempts >= maxTries) {
        rejectPort(new Error(`no free port found after ${maxTries} tries starting at ${startPort}`));
        return;
      }
      attempts += 1;
      let server;
      try {
        server = createServer();
      } catch (error) {
        rejectPort(error);
        return;
      }
      const onError = (error) => {
        server.removeListener("listening", onListening);
        try {
          server.close();
        } catch {
          /* 未起过监听时 close 会抛——探测失败路径上无所谓 */
        }
        // Why 只对被占/无权限换端口重试：其他错误（如地址非法）重试一百次也不会好。
        if (error.code === "EADDRINUSE" || error.code === "EACCES") {
          tryPort(port + 1);
        } else {
          rejectPort(error);
        }
      };
      const onListening = () => {
        server.removeListener("error", onError);
        server.close(() => resolvePort(port));
      };
      server.once("error", onError);
      server.once("listening", onListening);
      server.listen({ port, host });
    };
    tryPort(startPort);
  });
}

/** 候选路径里第一个存在的；全缺回 null。 */
function firstExistingFile(candidates, existsSyncImpl) {
  for (const candidate of candidates) {
    if (existsSyncImpl(candidate)) {
      return candidate;
    }
  }
  return null;
}

function sleep(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

/**
 * 解码子进程（后端 / opencode）的一段输出。
 *
 * Why 需要兜底：`canvas-gateway.exe` 是 `--windows-console-mode=force` 的 Windows
 * 控制台程序，Python 的 stderr 按**控制台代码页**（本机 936＝GBK）写字节；Node 默认按
 * UTF-8 读，中文行会变成 `����`。先按 UTF-8 解，出现替换字符再按 GBK 重解——GBK 与
 * ASCII 兼容，英文行不受影响；错误页上的 stderr 尾巴因此可读。
 * Why 不改成给子进程加 `PYTHONIOENCODING`：那会突破任务定下的五枚 env 白名单；
 * 解码放在壳侧，不扩大子进程环境面。
 */
const UTF8_REPLACEMENT_CHARACTER = "�";
const WINDOWS_CONSOLE_ENCODING = "gbk";

function decodeOutputChunk(chunk) {
  if (typeof chunk === "string") {
    return chunk;
  }
  const utf8Text = chunk.toString("utf8");
  if (!utf8Text.includes(UTF8_REPLACEMENT_CHARACTER)) {
    return utf8Text;
  }
  try {
    return new TextDecoder(WINDOWS_CONSOLE_ENCODING).decode(chunk);
  } catch {
    // 运行环境没有 GBK 解码器（精简 ICU）：保留 UTF-8 结果，不静默丢内容。
    return utf8Text;
  }
}

// ---------- 子进程句柄共用件（BackendProcess / OpenCodeProcess） ----------
//
// 两个类的退出登记、stderr 尾巴、退出等待语义逐字相同（工程规范第 4 条：重复
// >3 行必须抽取）。这里按"操作句柄字段"的函数抽取，两个类只留薄委托——不引入
// 继承，免得把 BackendProcess 的既有行为卷进一次大改。

/** `error` / `exit` 两事件合并进同一份 exitInfo（首个字段优先），回调只触发一次。 */
function recordChildExit(handle, partial, label) {
  if (handle.exitInfo === null) {
    handle.exitInfo = {};
  }
  const info = handle.exitInfo;
  if (info.code === undefined && partial.code !== undefined) info.code = partial.code;
  if (info.signal === undefined && partial.signal !== undefined) info.signal = partial.signal;
  if (info.spawnError === undefined && partial.spawnError !== undefined) {
    info.spawnError = partial.spawnError;
  }
  for (const resolveWaiter of handle.exitWaiters.splice(0)) {
    resolveWaiter(true);
  }
  // Why 只回调一次：`error` 与 `exit` 两个事件都会进来（ENOENT 时两个都来），
  // 而消费方（main.js）只该收到一次"进程结束了"。
  if (handle.onExit !== null) {
    const callback = handle.onExit;
    handle.onExit = null;
    try {
      callback(handle.exitInfo);
    } catch (error) {
      handle.logger.error?.(`${label} onExit 回调抛错：${error?.message ?? error}`);
    }
  }
}

/** 只留 stderr 末尾（失败页上贴的是"最后几行"，不是整本小说）。 */
function appendStderrTail(handle, chunk) {
  const text = typeof chunk === "string" ? chunk : decodeOutputChunk(chunk);
  handle.stderrChunks.push(text);
  handle.stderrLength += text.length;
  while (
    handle.stderrLength > STDERR_TAIL_MAX_CHARS &&
    handle.stderrChunks.length > 0
  ) {
    handle.stderrLength -= handle.stderrChunks.shift().length;
  }
}

function readStderrTail(handle) {
  const joined = handle.stderrChunks.join("");
  return joined.length > STDERR_TAIL_MAX_CHARS
    ? joined.slice(-STDERR_TAIL_MAX_CHARS)
    : joined;
}

function waitForChildExit(handle) {
  if (handle.exitInfo !== null) {
    return Promise.resolve(true);
  }
  return new Promise((resolve) => handle.exitWaiters.push(resolve));
}

/** 退出信息 → 结构化失败种类（人话由 main.js 翻译成中文）。 */
function classifyExitFailure(exitInfo) {
  if (exitInfo.spawnError) {
    return {
      kind: "spawn-error",
      message: String(exitInfo.spawnError.message ?? exitInfo.spawnError),
    };
  }
  if (exitInfo.code === EXIT_CODE_WORKSPACE_BUSY) {
    return { kind: "workspace-busy" };
  }
  if (exitInfo.code === 0) {
    return { kind: "exited-before-ready", code: 0 };
  }
  return { kind: "unexpected-exit", code: exitInfo.code, signal: exitInfo.signal };
}

// ---------- BackendProcess ----------

class BackendProcess {
  /**
   * @param {object} options
   * @param {Function} options.spawnImpl       child_process.spawn 同形（测试注入）
   * @param {Function} options.execFileImpl    child_process.execFile 同形（taskkill 用）
   * @param {Function} options.fetchImpl       fetch 同形（就绪探测用）
   * @param {{info: Function, warn: Function, error: Function}} options.logger
   * @param {string} options.platform
   * @param {string} options.host
   * @param {number} options.port
   * @param {string} options.execPath
   * @param {string} options.workspaceDir
   * @param {object} options.env               buildBackendEnv 的产物
   * @param {string} options.nonce             本次启动的 GATEWAY_NONCE
   * @param {Function} [options.onExit]        child 退出时回调一次（main.js 用它做「就绪后崩溃」）
   */
  constructor({
    spawnImpl,
    execFileImpl = nodeExecFile,
    fetchImpl,
    logger,
    platform,
    host,
    port,
    execPath,
    workspaceDir,
    env,
    nonce,
    onExit = null,
  }) {
    if (typeof spawnImpl !== "function" || typeof fetchImpl !== "function") {
      throw new TypeError("BackendProcess requires spawnImpl and fetchImpl");
    }
    this.spawnImpl = spawnImpl;
    this.execFileImpl = execFileImpl;
    this.fetchImpl = fetchImpl;
    this.logger = logger;
    this.platform = platform;
    this.host = host;
    this.port = port;
    this.execPath = execPath;
    this.workspaceDir = workspaceDir;
    this.env = env;
    this.nonce = nonce;
    this.onExit = typeof onExit === "function" ? onExit : null;
    this.baseUrl = `http://${host}:${port}`;
    this.healthUrl = `${this.baseUrl}${HEALTH_LIVE_PATH}`;

    /** @type {import("node:child_process").ChildProcess | null} */
    this.child = null;
    this.pid = null;
    /** @type {{code: number|null|undefined, signal: string|null|undefined, spawnError: Error|null|undefined} | null} */
    this.exitInfo = null;
    this.exitWaiters = [];
    this.stderrChunks = [];
    this.stderrLength = 0;
    this.stopPromise = null;
  }

  start() {
    // DS-12 幂等守卫：重复 start 不许再 spawn 一个后端（多出来的进程没人收）。
    if (this.child !== null) {
      return { ok: true, pid: this.pid, alreadyStarted: true };
    }
    // launcher.py 的 argv 契约：`canvas-gateway.exe <工作区目录> [--host H] [--port P]`。
    const args = [this.workspaceDir, "--host", this.host, "--port", String(this.port)];
    const options = {
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
      env: this.env,
      // Windows 不脱离，靠 taskkill /T 收树；POSIX 进新进程组。
      detached: this.platform !== "win32",
    };
    let child;
    try {
      child = this.spawnImpl(this.execPath, args, options);
    } catch (error) {
      return {
        ok: false,
        kind: "spawn-error",
        message: String(error?.message ?? error),
      };
    }
    this.child = child;
    this.pid = child.pid ?? null;
    // 先登记 error 再登记 exit：ENOENT 时两个事件都会来，合并进同一份 exitInfo（首个字段优先）。
    child.on("error", (error) => this.recordExit({ spawnError: error }));
    child.on("exit", (code, signal) => this.recordExit({ code, signal }));
    child.stdout?.on("data", (chunk) =>
      this.logger.info(`[backend:out] ${toLogLine(decodeOutputChunk(chunk))}`),
    );
    child.stderr?.on("data", (chunk) => {
      const text = decodeOutputChunk(chunk);
      this.appendStderr(text);
      this.logger.info(`[backend:err] ${toLogLine(text)}`);
    });
    this.logger.info(`拉起后端 exec=${this.execPath} pid=${this.pid} url=${this.baseUrl}`);
    return { ok: true, pid: this.pid };
  }

  recordExit(partial) {
    recordChildExit(this, partial, "backend");
  }

  appendStderr(chunk) {
    appendStderrTail(this, chunk);
  }

  stderrTail() {
    return readStderrTail(this);
  }

  exitWait() {
    return waitForChildExit(this);
  }

  /**
   * 就绪轮询：GET /api/health/live 直到 200 且 `X-Gateway-Nonce` 等于本次注入值。
   *
   * Why 校验 nonce：端口是复用的，上一轮残留的网关可能还占着该端口并回 200，
   * 只有 nonce 与本轮注入值一致才证明那是本次拉起的进程。
   * nonce 不符/非 200 都只是"这次探测不算"，继续轮询到总超时。
   * 轮询中一旦子进程退出，立刻按退出码分类返回（不干等到超时）。
   */
  async waitForReady({
    timeoutMs = READY_TOTAL_TIMEOUT_MS,
    intervalMs = READY_POLL_INTERVAL_MS,
  } = {}) {
    const deadline = Date.now() + timeoutMs;
    let lastProbeDetail = "尚未探测";
    while (Date.now() < deadline) {
      if (this.exitInfo !== null) {
        return { ...classifyExitFailure(this.exitInfo), stderrTail: this.stderrTail() };
      }
      const probe = await this.probeOnce();
      if (probe.healthy) {
        this.logger.info(`后端就绪 ${this.baseUrl}`);
        return { kind: "healthy", url: this.baseUrl };
      }
      lastProbeDetail = probe.detail;
      await sleep(intervalMs);
    }
    // 超时瞬间退出的竞态：最后再查一次，退出码优先于"超时"。
    if (this.exitInfo !== null) {
      return { ...classifyExitFailure(this.exitInfo), stderrTail: this.stderrTail() };
    }
    return { kind: "timeout", lastProbeDetail, stderrTail: this.stderrTail() };
  }

  async probeOnce() {
    try {
      const response = await this.fetchImpl(this.healthUrl, {
        signal: AbortSignal.timeout(HEALTH_REQUEST_TIMEOUT_MS),
      });
      const responseNonce = response.headers.get(GATEWAY_NONCE_HEADER) ?? "";
      if (response.status === 200) {
        // 只有响应带 nonce 才比对；本次未注入 nonce 时（非桌面拉起）放行。
        if (!this.nonce || responseNonce === this.nonce) {
          return { healthy: true };
        }
        return {
          healthy: false,
          // ★ 不打印本次注入的 nonce（错误页/日志会带着这条 detail）：只说"不一致"
          // 与"收到的值"，足以排障；期望值属于密钥，留在进程内。
          detail: `nonce 不符（端口上可能是残留网关）：收到的值与本轮注入值不一致（收到 ${responseNonce || "（无）"}）`,
        };
      }
      return { healthy: false, detail: `HTTP ${response.status} ${response.statusText}`.trim() };
    } catch (error) {
      // Why 读 `cause.code`：Node 的 fetch 把底层错误包成 `TypeError: fetch failed`，
      // 真正有用的 ECONNREFUSED/ETIMEDOUT 在 cause 上；不读它，错误页只有一句 "fetch failed"。
      const causeCode = error?.cause?.code ? `（${error.cause.code}）` : "";
      return { healthy: false, detail: `探测失败：${error?.message ?? error}${causeCode}` };
    }
  }

  /**
   * 停后端（幂等）：
   *   child 未起/已退 → 空操作；
   *   Windows → 先 POST 内部关闭口（后端自己 raise 退出信号、走 finally 的清扫与
   *   clean-exit 标记），5 s 未退再 `taskkill /PID <pid> /T /F` 兜底收进程树；
   *   POSIX → `child.kill()`（SIGTERM，同一套退出处理器），限时未退再 SIGKILL。
   * Why Windows 不再先 `child.kill()`：那是 TerminateProcess，后端永远写不到
   * clean-exit 标记 ⇒ 下一轮必被 crash-watch 判成崩溃（P-129）。
   *
   * 「优雅退出」不另立字段：回体仍是 `{ok, forced, alreadyStopped}`——`forced === false`
   * 且本函数没有调用 `taskkill`，就是"后端自己走完了关闭"；`forced === true` 才表示
   * 走了硬杀兜底。`main.js` 的日志只打 `forced`，不再造第二个同义字段。
   */
  stop({ graceMs = STOP_GRACE_MS, killWaitMs = KILL_WAIT_MS } = {}) {
    if (this.stopPromise !== null) {
      return this.stopPromise;
    }
    this.stopPromise = this.performStop({ graceMs, killWaitMs });
    return this.stopPromise;
  }

  async performStop({ graceMs, killWaitMs }) {
    if (this.child === null || this.exitInfo !== null) {
      return { ok: true, alreadyStopped: true };
    }
    this.logger.info(`停后端 pid=${this.pid}`);
    if (this.platform === "win32") {
      return this.performWindowsStop({ killWaitMs });
    }
    let killError = null;
    try {
      this.child.kill();
    } catch (error) {
      killError = error;
    }
    if (killError !== null) {
      this.logger.warn(`kill 调用抛错（继续走退出流程）：${killError?.message ?? killError}`);
    }
    if (await this.waitForExitWithin(graceMs)) {
      return { ok: true, forced: false, alreadyStopped: false };
    }
    try {
      this.child.kill("SIGKILL");
    } catch (error) {
      this.logger.warn(`SIGKILL 调用抛错：${error?.message ?? error}`);
    }
    const exitedAfterSigkill = await this.waitForExitWithin(killWaitMs);
    return exitedAfterSigkill
      ? { ok: true, forced: true, alreadyStopped: false }
      : { ok: false, reason: `进程 ${this.pid} 在 SIGKILL 后仍未退出` };
  }

  /** Windows 停后端：先请求后端自退，超时再 taskkill 收树。 */
  async performWindowsStop({ killWaitMs }) {
    const requested = await this.requestGracefulShutdown();
    if (requested && (await this.waitForExitWithin(SHUTDOWN_SIGNAL_GRACE_MS))) {
      this.logger.info(`后端已优雅退出 pid=${this.pid}`);
      return { ok: true, forced: false, alreadyStopped: false };
    }
    if (requested) {
      this.logger.warn(
        `优雅退出宽限 ${SHUTDOWN_SIGNAL_GRACE_MS}ms 内未退出，taskkill 硬杀 pid=${this.pid}`,
      );
    } else {
      this.logger.warn(`优雅退出请求未受理，直接 taskkill 硬杀 pid=${this.pid}`);
    }
    await this.runTaskkill();
    const exitedAfterKill = await this.waitForExitWithin(killWaitMs);
    return exitedAfterKill
      ? { ok: true, forced: true, alreadyStopped: false }
      : { ok: false, reason: `进程 ${this.pid} 在 taskkill 后仍未退出` };
  }

  /** POST 内部关闭口：true＝已受理（2xx），false＝失败/被拒（调用方转 taskkill）。
   *  Why 不重试：1.5 s 的 POST 失败通常意味着后端不在服务（卡死/未起），
   *  再等只会拖慢退出，taskkill 才是兜底。 */
  async requestGracefulShutdown() {
    if (!this.nonce) {
      return false;
    }
    try {
      const response = await this.fetchImpl(`${this.baseUrl}${INTERNAL_SHUTDOWN_PATH}`, {
        method: "POST",
        headers: { [GATEWAY_NONCE_HEADER]: this.nonce },
        signal: AbortSignal.timeout(SHUTDOWN_REQUEST_TIMEOUT_MS),
      });
      if (!response.ok) {
        this.logger.warn(`优雅退出请求被拒（HTTP ${response.status}），转硬杀`);
        return false;
      }
      return true;
    } catch (error) {
      // 不打印 nonce 与请求头：日志只留失败原因。
      this.logger.warn(`优雅退出请求失败（${error?.message ?? error}），转硬杀`);
      return false;
    }
  }

  waitForExitWithin(milliseconds) {
    return Promise.race([this.exitWait(), sleep(milliseconds).then(() => false)]);
  }

  async runTaskkill() {
    await runTaskkill(this.execFileImpl, this.pid, this.logger);
  }
}

/**
 * `taskkill /PID <pid> /T /F`（Windows 收进程树）。
 *
 * Why 提到模块级：后端与 opencode 两个子进程都要收树（工程规范第 4 条，重复 >3 行
 * 必须抽取）。参数数组、不经 shell：PID 是数字转字符串，无注入面。
 * Why 兼容两种 execFile 形态：真实 execFile 是回调式，测试假件是 Promise 式。
 */
async function runTaskkill(execFileImpl, pid, logger) {
  const args = ["/PID", String(pid), "/T", "/F"];
  try {
    await new Promise((resolve, reject) => {
      let settled = false;
      const done = (error) => {
        if (settled) return;
        settled = true;
        if (error) reject(error);
        else resolve();
      };
      let maybePromise;
      try {
        maybePromise = execFileImpl("taskkill", args, { windowsHide: true }, done);
      } catch (error) {
        done(error);
        return;
      }
      if (maybePromise && typeof maybePromise.then === "function") {
        maybePromise.then(() => done(), done);
      }
    });
  } catch (error) {
    // taskkill 报"进程不存在"也算达成目的；只落日志，不打断退出流程。
    logger.warn(`taskkill 返回非零（按已杀处理）：${error?.message ?? error}`);
  }
}

// ---------- OpenCodeProcess（随箱脑） ----------

/**
 * 随箱 `opencode.exe serve` 的生命周期管理。
 *
 * 协议面：`serve --hostname <h> --port <p>`；
 * 就绪判据 `GET /global/health` → `{healthy:true, version:string}`。
 *
 * 本件**不做**（照实登记）：自动重启、DB schema 自愈、
 * 插件初始化标记、项目实例预热（`warmOpenCodeProjectInstance`）——它们属后续包；
 * 这里崩溃只记 error，让网关照常回 `error` 帧（不静默装没事）。
 */
class OpenCodeProcess {
  /**
   * @param {object} options
   * @param {Function} options.spawnImpl       child_process.spawn 同形（测试注入）
   * @param {Function} [options.execFileImpl]  child_process.execFile 同形（taskkill 用）
   * @param {Function} options.fetchImpl       fetch 同形（健康探测用）
   * @param {Function} options.statSyncImpl    fs.statSync 同形（二进制体积闸）
   * @param {{info: Function, warn: Function, error: Function}} options.logger
   * @param {string} options.platform
   * @param {string} options.host
   * @param {number} options.port
   * @param {string} options.execPath
   * @param {object} options.env               buildOpenCodeEnv 的产物
   * @param {string} options.authHeader        `Basic <base64>`（健康探测用，不出日志）
   * @param {Function} [options.onExit]        child 退出时回调一次
   */
  constructor({
    spawnImpl,
    execFileImpl = nodeExecFile,
    fetchImpl,
    statSyncImpl,
    logger,
    platform,
    host,
    port,
    execPath,
    env,
    authHeader,
    onExit = null,
  }) {
    if (
      typeof spawnImpl !== "function" ||
      typeof fetchImpl !== "function" ||
      typeof statSyncImpl !== "function"
    ) {
      throw new TypeError(
        "OpenCodeProcess requires spawnImpl, fetchImpl and statSyncImpl",
      );
    }
    if (typeof authHeader !== "string" || authHeader === "") {
      throw new TypeError("OpenCodeProcess requires authHeader");
    }
    this.spawnImpl = spawnImpl;
    this.execFileImpl = execFileImpl;
    this.fetchImpl = fetchImpl;
    this.statSyncImpl = statSyncImpl;
    this.logger = logger;
    this.platform = platform;
    this.host = host;
    this.port = port;
    this.execPath = execPath;
    this.env = env;
    this.authHeader = authHeader;
    this.onExit = typeof onExit === "function" ? onExit : null;
    this.baseUrl = `http://${host}:${port}`;
    this.healthUrl = `${this.baseUrl}${OPENCODE_HEALTH_PATH}`;
    this.child = null;
    this.pid = null;
    this.exitInfo = null;
    this.exitWaiters = [];
    this.stderrChunks = [];
    this.stderrLength = 0;
    this.stopPromise = null;
  }

  start() {
    // DS-12 幂等守卫：重复 start 不许再 spawn 一个脑（多出来的进程没人收）。
    // 返回首次的 pid，调用方可据此判定"已经在跑"。
    if (this.child !== null) {
      return { ok: true, pid: this.pid, alreadyStarted: true };
    }
    // 体积闸：半截下载/占位文件不该被当成可执行脑。
    let stats;
    try {
      stats = this.statSyncImpl(this.execPath);
    } catch (error) {
      return {
        ok: false,
        kind: "binary-invalid",
        message: `opencode 二进制不可读：${error?.message ?? error}`,
      };
    }
    if (
      stats === null ||
      typeof stats !== "object" ||
      typeof stats.size !== "number" ||
      stats.size < OPENCODE_MIN_BINARY_BYTES
    ) {
      return {
        ok: false,
        kind: "binary-invalid",
        message:
          `opencode 二进制体积异常（${stats?.size ?? "未知"} 字节；` +
          `至少 ${OPENCODE_MIN_BINARY_BYTES}）：${this.execPath}`,
      };
    }
    // argv：`serve --hostname <h> --port <p>`（CLI 契约）。
    const args = ["serve", "--hostname", this.host, "--port", String(this.port)];
    const options = {
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
      env: this.env,
      detached: this.platform !== "win32",
    };
    let child;
    try {
      child = this.spawnImpl(this.execPath, args, options);
    } catch (error) {
      return {
        ok: false,
        kind: "spawn-error",
        message: String(error?.message ?? error),
      };
    }
    this.child = child;
    this.pid = child.pid ?? null;
    child.on("error", (error) => this.recordExit({ spawnError: error }));
    child.on("exit", (code, signal) => this.recordExit({ code, signal }));
    child.stdout?.on("data", (chunk) =>
      this.logger.info(`[opencode:out] ${toLogLine(decodeOutputChunk(chunk))}`),
    );
    child.stderr?.on("data", (chunk) => {
      const text = decodeOutputChunk(chunk);
      this.appendStderr(text);
      this.logger.info(`[opencode:err] ${toLogLine(text)}`);
    });
    this.logger.info(
      `拉起 opencode exec=${this.execPath} pid=${this.pid} url=${this.baseUrl}`,
    );
    return { ok: true, pid: this.pid };
  }

  recordExit(partial) {
    recordChildExit(this, partial, "opencode");
  }

  appendStderr(chunk) {
    appendStderrTail(this, chunk);
  }

  stderrTail() {
    return readStderrTail(this);
  }

  exitWait() {
    return waitForChildExit(this);
  }

  /**
   * 健康轮询：`GET /global/health` 200 且体为 `{healthy:true, version:string}`。
   * 轮询中子进程退出立刻返回（不干等到超时）。
   */
  async waitForReady({
    timeoutMs = OPENCODE_READY_TOTAL_TIMEOUT_MS,
    intervalMs = OPENCODE_READY_POLL_INTERVAL_MS,
  } = {}) {
    const deadline = Date.now() + timeoutMs;
    let lastProbeDetail = "尚未探测";
    while (Date.now() < deadline) {
      if (this.exitInfo !== null) {
        return {
          kind: "exited",
          code: this.exitInfo.code,
          signal: this.exitInfo.signal,
          spawnError: this.exitInfo.spawnError,
          stderrTail: this.stderrTail(),
        };
      }
      const probe = await this.probeOnce();
      if (probe.healthy) {
        this.logger.info(`opencode 就绪 ${this.baseUrl}`);
        return { kind: "healthy", url: this.baseUrl };
      }
      lastProbeDetail = probe.detail;
      await sleep(intervalMs);
    }
    if (this.exitInfo !== null) {
      return {
        kind: "exited",
        code: this.exitInfo.code,
        signal: this.exitInfo.signal,
        spawnError: this.exitInfo.spawnError,
        stderrTail: this.stderrTail(),
      };
    }
    return { kind: "timeout", lastProbeDetail, stderrTail: this.stderrTail() };
  }

  async probeOnce() {
    try {
      const response = await this.fetchImpl(this.healthUrl, {
        headers: { Authorization: this.authHeader },
        signal: AbortSignal.timeout(OPENCODE_HEALTH_REQUEST_TIMEOUT_MS),
      });
      if (response.status !== 200) {
        return {
          healthy: false,
          detail: `HTTP ${response.status} ${response.statusText}`.trim(),
        };
      }
      let payload;
      try {
        payload = await response.json();
      } catch (error) {
        return {
          healthy: false,
          detail: `健康响应不是 JSON：${error?.message ?? error}`,
        };
      }
      // 健康响应判据：`healthy === true` 且 `version` 是字符串，两个字段都要。
      if (
        payload === null ||
        typeof payload !== "object" ||
        payload.healthy !== true ||
        typeof payload.version !== "string"
      ) {
        return { healthy: false, detail: "invalid /global/health response" };
      }
      return { healthy: true };
    } catch (error) {
      const causeCode = error?.cause?.code ? `（${error.cause.code}）` : "";
      return {
        healthy: false,
        detail: `探测失败：${error?.message ?? error}${causeCode}`,
      };
    }
  }

  /** 停子进程（幂等）。没有优雅退出口：Windows 直接 taskkill /T /F，POSIX SIGTERM→SIGKILL。 */
  stop() {
    if (this.stopPromise !== null) {
      return this.stopPromise;
    }
    this.stopPromise = this.performStop();
    return this.stopPromise;
  }

  async performStop() {
    if (this.child === null || this.exitInfo !== null) {
      return { ok: true, alreadyStopped: true };
    }
    this.logger.info(`停 opencode pid=${this.pid}`);
    if (this.platform === "win32") {
      await runTaskkill(this.execFileImpl, this.pid, this.logger);
      const exited = await this.waitForExitWithin(OPENCODE_STOP_KILL_WAIT_MS);
      return exited
        ? { ok: true, forced: true, alreadyStopped: false }
        : { ok: false, reason: `opencode pid ${this.pid} 在 taskkill 后仍未退出` };
    }
    try {
      this.child.kill();
    } catch (error) {
      this.logger.warn(`opencode kill 调用抛错：${error?.message ?? error}`);
    }
    if (await this.waitForExitWithin(OPENCODE_STOP_KILL_WAIT_MS)) {
      return { ok: true, forced: false, alreadyStopped: false };
    }
    try {
      this.child.kill("SIGKILL");
    } catch (error) {
      this.logger.warn(`opencode SIGKILL 调用抛错：${error?.message ?? error}`);
    }
    const exitedAfterSigkill = await this.waitForExitWithin(OPENCODE_STOP_KILL_WAIT_MS);
    return exitedAfterSigkill
      ? { ok: true, forced: true, alreadyStopped: false }
      : { ok: false, reason: `opencode pid ${this.pid} 在 SIGKILL 后仍未退出` };
  }

  waitForExitWithin(milliseconds) {
    return Promise.race([this.exitWait(), sleep(milliseconds).then(() => false)]);
  }
}

// ---------- TtsWorkerProcess（本地配音 worker，P-240 A1） ----------

/**
 * 启动前预检 7862：区分「没有监听（该我们拉起）」「自家 worker（可复用）」
 * 「外来服务（不枪占、不误杀）」。
 *
 * Why 用一次 `/health` 而不是 TCP：复用自家 worker 的唯一判据是健康形状
 * `{status:"ok", engine:string, available:boolean}`；只要端口通就 spawn 会白白多起一个。
 * 连接被拒（ECONNREFUSED）是「没有监听」；其它错误/超时/非 200/形状不符都按
 * 「端口被别的程序占着」处理——宁可降级（voices 503），也不误杀别人。
 */
async function probeTtsWorker({
  host,
  port,
  fetchImpl,
  timeoutMs = TTS_WORKER_HEALTH_REQUEST_TIMEOUT_MS,
}) {
  const url = `http://${host}:${port}${TTS_WORKER_HEALTH_PATH}`;
  let response;
  try {
    response = await fetchImpl(url, { signal: AbortSignal.timeout(timeoutMs) });
  } catch (error) {
    const code = error?.cause?.code ?? "";
    const absentCodes = ["ECONNREFUSED", "ECONNRESET", "EHOSTUNREACH", "ENOTFOUND"];
    if (absentCodes.includes(code)) {
      return { kind: "absent", detail: `端口 ${port} 无监听（${code}）` };
    }
    return {
      kind: "foreign",
      detail: `探测 ${url} 失败（${error?.message ?? error}）`,
    };
  }
  if (!response.ok) {
    return {
      kind: "foreign",
      detail: `${url} 不是本地 TTS worker（HTTP ${response.status}）`,
    };
  }
  let payload;
  try {
    payload = await response.json();
  } catch (error) {
    return { kind: "foreign", detail: `${url} 回体不是 JSON（${error?.message ?? error}）` };
  }
  if (
    payload === null ||
    typeof payload !== "object" ||
    payload.status !== "ok" ||
    typeof payload.engine !== "string" ||
    typeof payload.available !== "boolean"
  ) {
    return { kind: "foreign", detail: `${url} 健康形状不符（不是本地 TTS worker）` };
  }
  return {
    kind: "healthy",
    available: payload.available,
    engine: payload.engine,
    reason: typeof payload.reason === "string" ? payload.reason : null,
  };
}

/** TCP 端口探测：true＝有监听。仅用于就绪轮询（不打 /health）。 */
function probeTcpPort(host, port, timeoutMs) {
  return new Promise((resolve) => {
    let settled = false;
    const settle = (listening) => {
      if (settled) return;
      settled = true;
      socket.destroy();
      resolve(listening);
    };
    const socket = net.connect({ host, port });
    socket.setTimeout(timeoutMs);
    socket.once("connect", () => settle(true));
    socket.once("timeout", () => settle(false));
    socket.once("error", () => settle(false));
  });
}

/**
 * 本地 TTS worker 生命周期（`python312\python.exe server.py`，固定 7862）。
 *
 * 与 `BackendProcess`/`OpenCodeProcess` 同形，但就绪判据不同：
 *   1. 只轮询 **TCP 端口**（300 ms × 10 s）；
 *   2. 端口通后**只打一次** `/health`（它会起 PowerShell 列 SAPI 嗓音）；
 *   3. `available:false` 是「进程就绪、引擎降级」，**不算启动失败**。
 * 崩溃不自动重启（0.3.0）：只记日志，voices 走 503 降级。
 */
class TtsWorkerProcess {
  /**
   * @param {object} options
   * @param {Function} options.spawnImpl          child_process.spawn 同形（测试注入）
   * @param {Function} [options.execFileImpl]     child_process.execFile 同形（taskkill 用）
   * @param {Function} options.fetchImpl          fetch 同形（/health 用）
   * @param {Function} [options.probePortImpl]    (host, port, timeoutMs) => Promise<boolean>
   * @param {{info: Function, warn: Function, error: Function}} options.logger
   * @param {string} options.platform
   * @param {string} options.host
   * @param {number} options.port
   * @param {string} options.execPath             包内 python312\python.exe
   * @param {string} options.scriptPath           workers\tts_local\server.py
   * @param {object} options.env                  buildTtsWorkerEnv 的产物
   * @param {string} [options.cwd]                缺省＝scriptPath 所在目录
   * @param {Function} [options.onExit]           child 退出时回调一次
   */
  constructor({
    spawnImpl,
    execFileImpl = nodeExecFile,
    fetchImpl,
    probePortImpl = probeTcpPort,
    logger,
    platform,
    host,
    port,
    execPath,
    scriptPath,
    env,
    cwd,
    onExit = null,
  }) {
    if (
      typeof spawnImpl !== "function" ||
      typeof fetchImpl !== "function" ||
      typeof probePortImpl !== "function"
    ) {
      throw new TypeError(
        "TtsWorkerProcess requires spawnImpl, fetchImpl and probePortImpl",
      );
    }
    this.spawnImpl = spawnImpl;
    this.execFileImpl = execFileImpl;
    this.fetchImpl = fetchImpl;
    this.probePortImpl = probePortImpl;
    this.logger = logger;
    this.platform = platform;
    this.host = host;
    this.port = port;
    this.execPath = execPath;
    this.scriptPath = scriptPath;
    this.env = env;
    this.cwd =
      typeof cwd === "string" && cwd.trim() !== "" ? cwd : path.dirname(scriptPath);
    this.onExit = typeof onExit === "function" ? onExit : null;
    this.baseUrl = `http://${host}:${port}`;
    this.healthUrl = `${this.baseUrl}${TTS_WORKER_HEALTH_PATH}`;
    this.child = null;
    this.pid = null;
    this.exitInfo = null;
    this.exitWaiters = [];
    this.stderrChunks = [];
    this.stderrLength = 0;
    this.stopPromise = null;
  }

  start() {
    // 幂等守卫：重复 start 不许再 spawn 一个（多出来的进程没人收）。
    if (this.child !== null) {
      return { ok: true, pid: this.pid, alreadyStarted: true };
    }
    // server.py 无参数；端口是源码缺省值（7862），cwd 必须是 worker 目录
    // （server.py 靠 `__file__.parent.parent` 找 local_worker_paths.py）。
    const options = {
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
      env: this.env,
      cwd: this.cwd,
      // Windows 不脱离，靠 taskkill /T 收树；POSIX 进新进程组。
      detached: this.platform !== "win32",
    };
    let child;
    try {
      child = this.spawnImpl(this.execPath, [this.scriptPath], options);
    } catch (error) {
      return {
        ok: false,
        kind: "spawn-error",
        message: String(error?.message ?? error),
      };
    }
    this.child = child;
    this.pid = child.pid ?? null;
    child.on("error", (error) => this.recordExit({ spawnError: error }));
    child.on("exit", (code, signal) => this.recordExit({ code, signal }));
    child.stdout?.on("data", (chunk) =>
      this.logger.info(`[tts-worker:out] ${toLogLine(decodeOutputChunk(chunk))}`),
    );
    child.stderr?.on("data", (chunk) => {
      const text = decodeOutputChunk(chunk);
      this.appendStderr(text);
      this.logger.info(`[tts-worker:err] ${toLogLine(text)}`);
    });
    this.logger.info(
      `拉起 TTS worker exec=${this.execPath} pid=${this.pid} url=${this.baseUrl}`,
    );
    return { ok: true, pid: this.pid };
  }

  recordExit(partial) {
    recordChildExit(this, partial, "tts-worker");
  }

  appendStderr(chunk) {
    appendStderrTail(this, chunk);
  }

  stderrTail() {
    return readStderrTail(this);
  }

  exitWait() {
    return waitForChildExit(this);
  }

  /**
   * 就绪：先 TCP 等端口，端口通后单次 `/health`。
   * 轮询中子进程退出立刻返回（不干等到超时）。
   */
  async waitForReady({
    timeoutMs = TTS_WORKER_READY_TOTAL_TIMEOUT_MS,
    intervalMs = TTS_WORKER_READY_POLL_INTERVAL_MS,
    healthTimeoutMs = TTS_WORKER_HEALTH_REQUEST_TIMEOUT_MS,
  } = {}) {
    const deadline = Date.now() + timeoutMs;
    let lastProbeDetail = "端口尚未监听";
    let portListening = false;
    while (Date.now() < deadline) {
      if (this.exitInfo !== null) {
        return this.exitedResult();
      }
      try {
        portListening = await this.probePortImpl(
          this.host,
          this.port,
          TTS_WORKER_PORT_PROBE_TIMEOUT_MS,
        );
      } catch (error) {
        lastProbeDetail = `端口探测失败：${error?.message ?? error}`;
        portListening = false;
      }
      if (portListening) {
        break;
      }
      await sleep(intervalMs);
    }
    if (this.exitInfo !== null) {
      return this.exitedResult();
    }
    if (!portListening) {
      // 端口一直没开：不去打 /health（它必然失败，还会白起 PowerShell）。
      return { kind: "timeout", lastProbeDetail, stderrTail: this.stderrTail() };
    }
    let probeResult;
    try {
      probeResult = await this.probeHealthOnce(healthTimeoutMs);
    } catch (error) {
      probeResult = {
        healthy: false,
        detail: `探测失败：${error?.message ?? error}`,
      };
    }
    if (!probeResult.healthy) {
      const lastProbeDetailText = probeResult.detail ?? lastProbeDetail;
      if (this.exitInfo !== null) {
        return this.exitedResult();
      }
      return {
        kind: "health-invalid",
        lastProbeDetail: lastProbeDetailText,
        stderrTail: this.stderrTail(),
      };
    }
    this.logger.info(`TTS worker 就绪 ${this.baseUrl}`);
    return {
      kind: "healthy",
      url: this.baseUrl,
      available: probeResult.available,
      engine: probeResult.engine,
    };
  }

  exitedResult() {
    return {
      kind: "exited",
      code: this.exitInfo.code,
      signal: this.exitInfo.signal,
      spawnError: this.exitInfo.spawnError,
      stderrTail: this.stderrTail(),
    };
  }

  /** 单次 `/health`：200 且 `{status:"ok", engine:string, available:boolean}`。 */
  async probeHealthOnce(timeoutMs) {
    const response = await this.fetchImpl(this.healthUrl, {
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (response.status !== 200) {
      return {
        healthy: false,
        detail: `HTTP ${response.status} ${response.statusText}`.trim(),
      };
    }
    let payload;
    try {
      payload = await response.json();
    } catch (error) {
      return {
        healthy: false,
        detail: `健康响应不是 JSON：${error?.message ?? error}`,
      };
    }
    if (
      payload === null ||
      typeof payload !== "object" ||
      payload.status !== "ok" ||
      typeof payload.engine !== "string" ||
      typeof payload.available !== "boolean"
    ) {
      return { healthy: false, detail: "invalid /health response" };
    }
    return {
      healthy: true,
      available: payload.available,
      engine: payload.engine,
    };
  }

  /** 停 worker（幂等）。没有优雅退出口：Windows taskkill /T /F，POSIX SIGTERM→SIGKILL。 */
  stop() {
    if (this.stopPromise !== null) {
      return this.stopPromise;
    }
    this.stopPromise = this.performStop();
    return this.stopPromise;
  }

  async performStop() {
    if (this.child === null || this.exitInfo !== null) {
      return { ok: true, alreadyStopped: true };
    }
    this.logger.info(`停 TTS worker pid=${this.pid}`);
    if (this.platform === "win32") {
      await runTaskkill(this.execFileImpl, this.pid, this.logger);
      const exited = await this.waitForExitWithin(TTS_WORKER_STOP_KILL_WAIT_MS);
      return exited
        ? { ok: true, forced: true, alreadyStopped: false }
        : { ok: false, reason: `TTS worker pid ${this.pid} 在 taskkill 后仍未退出` };
    }
    try {
      this.child.kill();
    } catch (error) {
      this.logger.warn(`TTS worker kill 调用抛错：${error?.message ?? error}`);
    }
    if (await this.waitForExitWithin(TTS_WORKER_STOP_KILL_WAIT_MS)) {
      return { ok: true, forced: false, alreadyStopped: false };
    }
    try {
      this.child.kill("SIGKILL");
    } catch (error) {
      this.logger.warn(`TTS worker SIGKILL 调用抛错：${error?.message ?? error}`);
    }
    const exitedAfterSigkill = await this.waitForExitWithin(TTS_WORKER_STOP_KILL_WAIT_MS);
    return exitedAfterSigkill
      ? { ok: true, forced: true, alreadyStopped: false }
      : { ok: false, reason: `TTS worker pid ${this.pid} 在 SIGKILL 后仍未退出` };
  }

  waitForExitWithin(milliseconds) {
    return Promise.race([this.exitWait(), sleep(milliseconds).then(() => false)]);
  }
}

function toLogLine(chunk) {
  return String(chunk).replace(/\r?\n+$/, "");
}

module.exports = {
  BACKEND_DEFAULT_PORT,
  ENV_COMFYUI_BASE_PYTHON,
  ENV_OPENCODE_URL,
  ENV_PYTHON_RUNTIME,
  EXIT_CODE_WORKSPACE_BUSY,
  GATEWAY_NONCE_ENV,
  GATEWAY_NONCE_HEADER,
  HEALTH_LIVE_PATH,
  HEALTH_REQUEST_TIMEOUT_MS,
  INTERNAL_SHUTDOWN_PATH,
  KILL_WAIT_MS,
  MINIMAX_ENV_KEYS,
  MINIMAX_TRACK_VALUES,
  normalizeBaseUrl,
  OPENCODE_BINARY_NAME,
  OPENCODE_DEFAULT_PORT,
  OPENCODE_ENV_ASSISTANT_API_KEY,
  OPENCODE_ENV_CONFIG,
  OPENCODE_EXE_ENV_OVERRIDE,
  OPENCODE_HEALTH_PATH,
  OPENCODE_HEALTH_REQUEST_TIMEOUT_MS,
  OPENCODE_MIN_BINARY_BYTES,
  OPENCODE_READY_POLL_INTERVAL_MS,
  OPENCODE_READY_TOTAL_TIMEOUT_MS,
  OPENCODE_STOP_KILL_WAIT_MS,
  PACKAGED_SKILLS_DIR_NAME,
  PORT_SEARCH_MAX_TRIES,
  READY_POLL_INTERVAL_MS,
  READY_TOTAL_TIMEOUT_MS,
  SHUTDOWN_REQUEST_TIMEOUT_MS,
  SHUTDOWN_SIGNAL_GRACE_MS,
  STDERR_TAIL_MAX_CHARS,
  STOP_GRACE_MS,
  TTS_WORKER_DEFAULT_PORT,
  TTS_WORKER_ENV_ALLOWED_ROOT,
  TTS_WORKER_HEALTH_PATH,
  TTS_WORKER_HEALTH_REQUEST_TIMEOUT_MS,
  TTS_WORKER_HOST,
  TTS_WORKER_PORT_PROBE_TIMEOUT_MS,
  TTS_WORKER_READY_POLL_INTERVAL_MS,
  TTS_WORKER_READY_TOTAL_TIMEOUT_MS,
  TTS_WORKER_STOP_KILL_WAIT_MS,
  BackendProcess,
  OpenCodeProcess,
  TtsWorkerProcess,
  buildBackendEnv,
  buildOpenCodeEnv,
  buildTtsWorkerEnv,
  classifyExitFailure,
  findFreePort,
  firstExistingFile,
  generateNonce,
  generateOpenCodeCredentials,
  probeTtsWorker,
  resolveOpenCodeBinaryCandidates,
  resolveTtsWorkerCandidates,
};
