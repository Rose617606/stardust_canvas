"use strict";

/**
 * Stardust 桌面外壳 —— 主进程。
 *
 * 本文件负责八件事：
 *   1. 单实例锁（第二次启动聚焦已有窗口；抢不到锁直接退出，不 spawn、不建窗）；
 *   2. 拉起后端网关（canvas-gateway.exe）：先探端口 → spawn ∈ whenReady、createMainWindow
 *      之前 → 轮询 `/api/health/live`（校验 X-Gateway-Nonce）→ 打开后端地址；
 *   2b. 拉起随箱脑（resources\opencode\opencode.exe serve，并以 OPENCODE_CONFIG 指向
 *       随包的产品 agent 配置 assistant.json）：后端就绪后 spawn →
 *      轮询 `/global/health` → `POST /api/runtime/opencode-url` 告知网关（2026-10-23）；
 *   3. 失败时给中文人话错误页（缺 exe／端口耗尽／工作区被占／就绪超时／后端崩）；
 *   4. 退出时先停脑、再停后端（限时 → Windows taskkill /T /F 兜底），stop 幂等，不留孤儿；
 *   5. 保留原有窗口安全默认与 stardust:// 私有协议（错误/离线通道）；
 *   6. 可测试入口：顶层不 import electron（测试可注入假件），真实入口按
 *      `process.versions.electron` 判定（**不是** `require.main === module`，实测见文件末尾）；
 *   7. Velopack 启动钩子：主进程第一件跑的事（安装/更新/卸载钩子由它接管）。
 *
 * ★ 更新 apply 的顺序（R2 首包**未接**更新 UI/IPC；接线时必须照这个顺序，别省掉停后端）：
 *     checkForUpdatesAsync → downloadUpdateAsync → await state.backend.stop()
 *     → waitExitThenApplyUpdate(updateInfo) → app.quit()
 *   Why 必须先停后端：Velopack 更新时 `current\` 整目录替换（标准：packaging-installer:23），
 *   运行中的 `current\resources\backend\canvas-gateway.exe` 会被 Windows 文件锁占住。
 *
 * 后端协议面（argv/env/端口/健康路径/退出码）的常量在 `backend.js`，那里逐条标了
 * Python 侧唯一事实源的符号名。
 */

// ---------- Velopack 启动钩子（主进程里必须最先跑） ----------

/**
 * Why：Velopack 要在主进程最早期接管 install/update/uninstall 钩子——它可能在启动时
 * 直接 quit/restart 进程；若拖到单实例锁之后才跑，卸载/更新期间会先走我们的正常
 * 启动链去 spawn 后端（典型现场：「卸载时画布网关突然起来」）。
 * 标准：Velopack 官方 getting-started-javascript 文档（官方文档本地副本）
 * （VelopackApp 必须是最先运行的代码）。
 *
 * Why 用 `process.versions.electron` 守门（不是 `require.main`）：`node --test` 也会加载
 * 本文件；测试进程没有 Velopack 安装语境，不许把启动钩子带进单测。真实入口判据
 * 与文件末尾同源。
 */
function runVelopackStartupHooks(velopackModule) {
  velopackModule.VelopackApp.build().run();
}

if (typeof process.versions.electron === "string") {
  runVelopackStartupHooks(require("velopack"));
}

const crypto = require("node:crypto");
const fs = require("node:fs");
const net = require("node:net");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { spawn: nodeSpawn, execFile: nodeExecFile } = require("node:child_process");

const {
  BACKEND_DEFAULT_PORT,
  ENV_COMFYUI_BASE_PYTHON,
  OPENCODE_DEFAULT_PORT,
  OPENCODE_READY_POLL_INTERVAL_MS,
  OPENCODE_READY_TOTAL_TIMEOUT_MS,
  PACKAGED_SKILLS_DIR_NAME,
  PORT_SEARCH_MAX_TRIES,
  READY_POLL_INTERVAL_MS,
  READY_TOTAL_TIMEOUT_MS,
  TTS_WORKER_DEFAULT_PORT,
  TTS_WORKER_HEALTH_REQUEST_TIMEOUT_MS,
  TTS_WORKER_HOST,
  TTS_WORKER_READY_POLL_INTERVAL_MS,
  TTS_WORKER_READY_TOTAL_TIMEOUT_MS,
  BackendProcess,
  OpenCodeProcess,
  TtsWorkerProcess,
  buildBackendEnv,
  buildOpenCodeEnv,
  buildTtsWorkerEnv,
  findFreePort,
  firstExistingFile,
  generateNonce,
  generateOpenCodeCredentials,
  normalizeBaseUrl,
  probeTtsWorker,
  resolveOpenCodeBinaryCandidates,
  resolveTtsWorkerCandidates,
} = require("./backend.js");

// 模型凭据保险箱（P-412）：解密只发生在主进程，供 spawn 时注入子进程 env。
const {
  ASSISTANT_PROVIDER_NPM_PACKAGES,
  createCredentialBroker,
  createCredentialVault,
  isValidProviderId,
  readAssistantCredentials,
  readMinimaxCredentials,
  registerCredentialBrokerIpc,
} = require("./credentialBroker.js");

// ---------- 常量（禁止散落魔法值） ----------

const APP_TITLE = "Stardust";
const APP_SCHEME = "stardust";
const APP_HOST = "local";
const INDEX_FILE_NAME = "index.html";
const PRODUCTION_FLAG = "--production";
const START_URL_ENV = "ELECTRON_START_URL";
const LOG_PREFIX = "[desktop/main]";

// 二次启动提示（P-149）：已有实例被激活时给用户一句人话，说明「为什么再点一次
// 却没有开新窗口」。
const SECOND_INSTANCE_NOTICE_MESSAGE = "Stardust 已经在运行";
const SECOND_INSTANCE_NOTICE_DETAIL = "已把已有的窗口切到前台，本次不会再启动新的实例。";
const SECOND_INSTANCE_NOTICE_BUTTON = "知道了";

// 路径点选的目录 IPC 频道（与 `desktop/preload.js` 的 `PICK_DIRECTORY_CHANNEL` 同值；
// sandbox 预加载不能 require 本文件，只能两处同值——改一处必须同时改另一处）。
const PICK_DIRECTORY_CHANNEL = "stardust:pick-directory";
// 导出归档的"保存到哪"频道（P-140b）：与 `picker` 分开，语义不同——
// 目录框选的是已存在的目录，保存框选的是要新建的 .zip 文件。
const PICK_SAVE_FILE_CHANNEL = "stardust:pick-save-file";
// 目录对话框失败时抛给 renderer 的稳定消息（页面只拿它当"失败"信号，展示文案在页面侧）。
const PICK_DIRECTORY_FAILED_MESSAGE = "目录选择失败";
// 保存对话框失败时的稳定消息（同上）。
const PICK_SAVE_FILE_FAILED_MESSAGE = "保存对话框失败";

// 打开 ComfyUI 编辑器的系统浏览器频道（P-465；与 `desktop/preload.js` 的
// `OPEN_COMFYUI_EDITOR_CHANNEL` 同值——sandbox 预加载不能 require 本文件）。
// Why 需要这条桥：`createMainWindow` 的 `setWindowOpenHandler` 对新窗口一律 deny，
// 前端原先「先开 about:blank，再 location.replace」在壳里拿到的就是 null。
const OPEN_COMFYUI_EDITOR_CHANNEL = "stardust:open-comfyui-editor";
// 打不开时抛给 renderer 的稳定消息（页面只拿它当"失败"信号，展示文案在页面侧）。
const OPEN_COMFYUI_EDITOR_FAILED_MESSAGE = "打开 ComfyUI 编辑器失败";
// 与后端 `comfyui_editor.safe_loopback_url` 的输出同形：只认回环主机（IPv6 带方括号）。
const OPEN_COMFYUI_EDITOR_LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]"]);
const OPEN_COMFYUI_EDITOR_SCHEMES = new Set(["http:", "https:"]);

// 导出归档保存框的默认文件名与过滤器（P-140b）。
// Why 默认文件名由主进程造：renderer 不传任意 filters/初始目录，IPC 面保持"只开框"。
const ARCHIVE_SAVE_DIALOG_TITLE = "导出项目归档";
const ARCHIVE_SAVE_FILTER_NAME = "Zip 归档";
const ARCHIVE_SAVE_FILE_EXTENSION = "zip";
const ARCHIVE_SAVE_FILE_SUGGESTED_PREFIX = "Stardust-项目归档-";

const WINDOW_DEFAULT_WIDTH = 1440;
const WINDOW_DEFAULT_HEIGHT = 900;
const WINDOW_MIN_WIDTH = 1024;
const WINDOW_MIN_HEIGHT = 700;
const WINDOW_BACKGROUND_COLOR = "#111111";

// 窗口/任务栏图标（2026-10-28 logo 换新）。Why 放 desktop\icons\ 且运行时用
// DESKTOP_DIR 拼：打包态模块闭包把 desktop 内容平拷进 <resources>\app，
// __dirname 两侧同构；图标文件由 build_desktop.ps1 显式拷贝（require 闭包不收 .ico）。
const WINDOW_ICON_DIR_NAME = "icons";
const WINDOW_ICON_FILE_NAME = "stardust.ico";

const URL_PROTOCOL_HTTP = "http:";
const URL_PROTOCOL_HTTPS = "https:";

const ERROR_PAGE_URL_PREFIX = "data:text/html;charset=utf-8,";
const ERROR_PAGE_HEADING = "无法启动画布";
const BACKEND_ERROR_PAGE_HEADING = "无法启动画布后端";
const BACKEND_ERROR_PAGE_HINT =
  "日志里有完整现场；如果反复出现，请把这条提示与日志一起发给支持人员。";

const DESKTOP_DIR = __dirname;

// 产品数据/日志/缓存目录名（ASCII）：数据「文档\\StardustCanvas」、
// 日志 %APPDATA%\\StardustCanvas、缓存 %LOCALAPPDATA%\\StardustCanvas。
const PRODUCT_DIR_NAME = "StardustCanvas";
const LOG_DIR_NAME = "logs";
const CACHE_DIR_NAME = "cache";
const WEB_DIR_NAME = "web";

// ---------- P-469 数据目录短期守卫（空壳目录） ----------
//
// 现场（2026-11-07 d8）：数据根出现「目录树在、0 文件」的空壳形态
// （可列、顶层 readdir 返回子目录名，但递归找不到任何文件），根因未完全定位；
// 本守卫只做**读取侧**的短期兜底：解析出数据目录后，校验它「可列且递归能找到至少一个文件」；
// 读到空壳就跳过并 warning，绝不删除/写入/迁移任何用户数据。
// Why 递归找文件而不是只看 readdir 长度：实测空壳是「目录树在、0 文件」，
// 顶层 readdir 会返回子目录名（看起来非空）；只看长度会把空壳误判成可用。
const PRODUCT_DIR_PROBE_STATUS = Object.freeze({
  USABLE: "usable",
  EMPTY: "empty",
  UNLISTABLE: "unlistable",
  ABSENT: "absent",
});
// 文件存在性扫描的边界：只回答「有没有至少一个文件」，找到即停。
// 2000 个条目足以覆盖正常数据根的浅层文件；预算内找不到文件 ⇒ 保守判空壳
// （宁可告警，也不把可疑目录当好数据根）。
const PRODUCT_DIR_SCAN_MAX_DEPTH = 6;
const PRODUCT_DIR_SCAN_MAX_ENTRIES = 2000;
const PRODUCT_DIR_GUARD_LOG_PREFIX = "P-469 数据目录守卫：";
const PRODUCT_DIR_GUARD_NO_DELETE_NOTE = "未删除任何内容";

// 随包 CPython（运行时管家用它建 ComfyUI venv）：
// build_desktop.ps1 把完整 3.12 复制到 <resources>/python312/python.exe。
const PACKAGED_PYTHON_DIR_NAME = "python312";
const PACKAGED_PYTHON_EXE_NAME = "python.exe";

// 随包运行时清单 + 本地工作流（首启由本壳复制到网关**实际读取**的位置）：
//  - 清单：<resources>/runtime-bundle/backend-bundle.json
//          → <dataDir>/comfyui/backend-bundle.json
//    （Python 侧 `runtime_paths.resolve_manifest_path` 的缺省候选）。
//  - 工作流：<resources>/runtime-bundle/comfyui-workflows
//            → <dataDir>/comfyui-workflows
//    （`workflow_library` 的 P-198 派生路径：没配 `COMFYUI_WORKFLOW_DIR` 时跟随
//    `STARDUST_DATA_DIR`；本壳注入的 `STARDUST_DATA_DIR` 就是 `dataDir`）。
//    `seedRuntimeBundle` 的 `workflowRootDir` 因此传 `roots.dataDir`——复制落点与
//    网关读取落点必须同源（改一处必须两处同改）。
const RUNTIME_BUNDLE_DIR_NAME = "runtime-bundle";
const RUNTIME_BUNDLE_MANIFEST_NAME = "backend-bundle.json";
const COMFYUI_RUNTIME_DIR_NAME = "comfyui";
const COMFYUI_WORKFLOWS_DIR_NAME = "comfyui-workflows";
// P-474 统一注册表首启 seed：<resources>/runtime-bundle/workflow-registry.json
//   → <dataDir>/comfyui/workflow-registry.seed.json
// Why 落 seed 名而不是直接写 plugin-data：plugin-data 在 `hub_root()`（~/.hub*），
// 本壳没有可靠锚点；`<dataDir>/comfyui` 正是后端注入的 `STARDUST_DATA_DIR/comfyui`，
// 后端在用户注册表不存在时读它并原子提拔到 plugin-data。
const WORKFLOW_REGISTRY_SOURCE_NAME = "workflow-registry.json";
const WORKFLOW_REGISTRY_SEED_NAME = "workflow-registry.seed.json";

// P-478 升级刷新（版本化合并＋备份，08 已定口径：按内容 hash 记账、禁止静默覆盖）：
//  - 台账：<dataDir>/comfyui/runtime-workflows.seed.json
//    —— 记录「上一次我们 seed 出去的内容 hash」；升级时用它判断用户有没有改过；
//  - 备份：<dataDir>/comfyui/workflow-backups/<version>-<timestamp>/
//    —— 替换前先备份旧字节；用户改过的件另存新默认时也备份用户版；
//  - 新默认：<dataDir>/comfyui/workflow-updates/
//    —— 用户改过的件不覆盖，把随包新默认另存到这里，作为手动刷新出口。
// Why 三个落点都在 <dataDir>/comfyui 下、**不进** comfyui-workflows：
// `WorkflowLibrary.list_workflows` 会把工作流目录下每个 `*.json`（除
// `*.manifest.json`）当一条工作流 load()；台账/备份/更新文件放进去会让整张
// 清单抛错（依据：`src/canvas/workflow_registry.py` 头注「绝不能放进
// comfyui-workflows/」）。
const RUNTIME_WORKFLOWS_LEDGER_NAME = "runtime-workflows.seed.json";
const RUNTIME_WORKFLOWS_LEDGER_SCHEMA_VERSION = 1;
const RUNTIME_WORKFLOWS_UPDATE_DIR_NAME = "workflow-updates";
const RUNTIME_WORKFLOWS_BACKUP_DIR_NAME = "workflow-backups";
// 手动刷新出口：用户明确知道要采用随包新默认时，设 1 重启一次；覆盖前照样备份。
const WORKFLOW_SEED_FORCE_REFRESH_ENV = "STARDUST_WORKFLOW_SEED_FORCE";
const WORKFLOW_SEED_TEMP_SUFFIX = ".seed-new";

// 升级决策的枚举值（纯函数返回；字符串常量集中在这里，禁止散落魔法值）。
const WORKFLOW_SEED_ACTION = Object.freeze({
  COPY: "copy",
  REPLACE: "replace",
  UNCHANGED: "unchanged",
  KEEP_USER: "keep-user",
});
const WORKFLOW_SEED_REASON = Object.freeze({
  TARGET_MISSING: "target-missing",
  UNTOUCHED_BUNDLED: "untouched-bundled",
  ALREADY_CURRENT: "already-current",
  USER_MODIFIED: "user-modified",
  TARGET_UNREADABLE: "target-unreadable",
  FORCE_REFRESH: "force-refresh",
});

/** P-478 台账的 files 归一：坏形状一律当空台账（保守处理，不覆盖用户版）。 */
function normalizeWorkflowSeedLedgerFiles(ledger) {
  return ledger?.files !== null &&
    typeof ledger?.files === "object" &&
    !Array.isArray(ledger?.files)
    ? ledger.files
    : {};
}
// 策展节点源不打进 models 侧载；由 Python 同步器按白名单复制进当前 runtime。
const COMFYUI_CUSTOM_NODES_DIR_NAME = "custom_nodes";
// 运行时管家（Python）的安装指针：<dataDir>/comfyui/backend/current.json。
// Why 桌面端要认识它（P-248）：管家判「已安装」只看「指针 + 指针目录里的 .ready」，
// 不比清单 identity；升级只换清单不改指针，start 仍会拉起旧 runtime。
const COMFYUI_BACKEND_DIR_NAME = "backend";
const RUNTIME_CURRENT_POINTER_NAME = "current.json";

// 后端程序与随包布局：
//  - 打包态（R2 Velopack）：<resources>/backend/canvas-gateway.exe（launcher.dist 内容平铺进来）；
//  - 开发态：<repo>/packaging/out/launcher.dist/canvas-gateway.exe（build_backend.ps1 的产物）；
//  - 逃生门：本机调试可用 STARDUST_BACKEND_EXE 指向任意构建产物（**不传给子进程**）。
const BACKEND_EXE_NAME = "canvas-gateway.exe";
const BACKEND_EXE_ENV_OVERRIDE = "STARDUST_BACKEND_EXE";
const PACKAGED_BACKEND_DIR_NAME = "backend";
const DEV_BACKEND_RELATIVE_DIRS = ["..", "packaging", "out", "launcher.dist"];

// 后端监听地址：与 `src/server/entry.py` 的 `DEFAULT_HOST` 同值。
const BACKEND_HOST = "127.0.0.1";

// ── 脑（opencode，2026-10-23）──────────────────────────────────────────
// 监听地址：`127.0.0.1`（回环）。
const OPENCODE_HOST = "127.0.0.1";
// 端口探测次数：从 4096 起连续试 20 个。
// `listen(0)` 能让系统现给一个；本件从 4096（网关缺省 `DEFAULT_OPENCODE_URL`）起逐个试，
// 好处是与"没接脑时手起一个 opencode"落在同一端口习惯上；探测-释放之间有被抢的窗口
// （由健康轮询兜底）。
const OPENCODE_PORT_SEARCH_MAX_TRIES = 20;
// 运行时告知路由：与 `src/server/routers/runtime.py` 的 `OPENCODE_URL_ROUTE_PATH` 同值。
const OPENCODE_URL_ROUTE_PATH = "/api/runtime/opencode-url";
const OPENCODE_URL_NOTIFY_TIMEOUT_MS = 5000;
// 缺件时给日志的一句人话（详细来源/许可证/放置路径见 packaging/README.md 与交付回执）。
const OPENCODE_MISSING_MESSAGE =
  "未找到随箱 opencode（脑）：聊天窗将无法发送消息；" +
  "需在打包步骤补 resources\\opencode\\opencode.exe";

// ── 产品 agent 配置（P-226 Stage 1）────────────────────────────────────
// Why 这份配置决定身份：opencode 无配置时 default_agent 回落到内置 build（system prompt
// 自称底层产品）。产品配置把 default_agent 指到 media-agent、禁用 build/plan/explore/general，
// 并由桌面壳以 OPENCODE_CONFIG 指向它。
//   - 打包态：<resources>\opencode\assistant.json（与 opencode.exe 同目录）；
//   - 开发态：仓库内 <repo>\opencode\assistant.json（build_desktop.ps1 的拷贝源）；
//   - 逃生门：STARDUST_OPENCODE_CONFIG（仅父进程读，**不传给子进程**）。
const PACKAGED_OPENCODE_DIR_NAME = "opencode";
const OPENCODE_CONFIG_FILE_NAME = "assistant.json";
const OPENCODE_CONFIG_ENV_OVERRIDE = "STARDUST_OPENCODE_CONFIG";
const DEV_OPENCODE_CONFIG_RELATIVE_DIRS = ["..", "opencode"];
// 运行时配置（P-226 Stage 2）：静态 assistant.json 是产品身份/提示词，运行时再写一份
// 带 `mcp.canvas` 的派生配置。Why 不把 mcp 写进静态件：MCP 命令要绝对指向当前机器
// 的 canvas-gateway.exe、地址要取当前网关端口；静态件做不到，硬写就会在客户机起不来。
const OPENCODE_RUNTIME_CONFIG_FILE_NAME = "opencode-runtime.json";
// P-412 lane 1：助手 provider 的 key 不进运行时配置，只写 env 占位；
// 真值在 spawn 时由 `buildOpenCodeEnv` 的 `assistantApiKey` 注入。
const STARDUST_ASSISTANT_API_KEY_ENV = "STARDUST_ASSISTANT_API_KEY";
const OPENCODE_ASSISTANT_API_KEY_PLACEHOLDER = `{env:${STARDUST_ASSISTANT_API_KEY_ENV}}`;
// 凭据保险箱落点目录（与授权保险箱同根，但文件与键前缀都分开）。
const CREDENTIAL_DIR_NAME = "credentials";
const CREDENTIAL_VAULT_FILE_NAME = "providers.bin";
const OPENCODE_MCP_FLAG = "--mcp";
const OPENCODE_MCP_SERVER_NAME = "canvas";
const OPENCODE_MCP_BASE_URL_ENV = "STARDUST_CANVAS_BASE_URL";
// Why 60 分钟：这个值写进 opencode 的 `mcp.canvas.timeout`（buildOpenCodeRuntimeConfig），
// 即 agent 等**一次工具调用**的总预算。生成类 MCP 工具内部等长尾的上限是 3300s
// （MCP 服务 comfyui 工具件的 RUN_WAIT_DEADLINE_SECONDS、
// generation 工具件的 GENERATION_WAIT_DEADLINE_SECONDS）；
// 桌面侧若只有 30s，会在工具还没到上限时先判超时 → agent 吃一次假失败再重试。
// 60 分钟 = 3300s 工具侧上限 + 300s 余量，**必须高于工具侧上限**（防漂移用例钉住）。
const OPENCODE_MCP_TOOL_TIMEOUT_MS = 3_600_000;
// P-357：技能目录的**单一真相**在 Python（`canvas.skills_service.all_skills_dirs`）；
// 桌面壳只从后端取回，不在 Node 里复制「用户/安装/额外」三套目录规则。
const OPENCODE_SKILL_PATHS_ROUTE_PATH = "/api/skills/paths";
const OPENCODE_SKILL_PATHS_TIMEOUT_MS = 5000;
// 缺配置/坏配置时的人话：fail-closed（聊天不可用），**不许**悄悄回落到 build。
const OPENCODE_CONFIG_INVALID_MESSAGE =
  "随箱 opencode 的产品 agent 配置不可用：聊天窗将无法发送消息；" +
  "需在打包步骤补 resources\\opencode\\assistant.json（缺失/不可读/配置无效）";

// ── 本地 TTS worker（P-240 A1，2026-10-24）──────────────────────────────
// 打包态：<resources>\python312\python.exe 跑 <resources>\workers\tts_local\server.py，
// PYTHONPATH=<resources>\workers\site-packages，固定 127.0.0.1:7862。
// 失败只降级（/api/speech/voices → 503 JSON），**不许**弹后端失败页、不许阻断首屏。
const TTS_WORKER_MISSING_MESSAGE =
  "未找到随包 TTS worker（本地配音不可用，音色接口将降级为 503）：" +
  "需在打包步骤补 resources\\workers\\tts_local\\server.py 与 resources\\workers\\site-packages";
// 后端就绪后给 worker 的提前量上限：不让可选能力拖住首屏。
const TTS_WORKER_START_WAIT_MS = 2000;
// 启动前预检 /health 的超时（判「没有监听 / 自家 worker / 外来服务」）。
const TTS_WORKER_PREFLIGHT_TIMEOUT_MS = TTS_WORKER_HEALTH_REQUEST_TIMEOUT_MS;

// 退出宽限（与 `backend.js` 的 STOP_GRACE_MS/KILL_WAIT_MS 同口径，由 BackendProcess 执行）。
// 这里只写进人话文案，不参与判定。

const STDERR_TAIL_IN_MESSAGE_MAX_CHARS = 4000;
const SECRET_REDACTION_TEXT = "【已隐藏】";

// ---------- 注入面（测试用；生产走 createSystemIo） ----------

/**
 * 生产 I/O。全部收在一个对象里，是为了让 `startApplication(fakeElectron, fakeIo)`
 * 在 node:test 里能整条跑通，不需要真的 electron、真的网络与真的子进程。
 */
function createSystemIo() {
  return {
    env: process.env,
    argv: process.argv,
    platform: process.platform,
    resourcesPath: process.resourcesPath,
    tempDir: os.tmpdir(),
    // P-469：数据目录回退候选的独立来源（`<home>/AppData/Local/StardustCanvas/cache`）。
    // Why 走独立键而不是在 resolveDataRoots 里直接 os.homedir()：测试注入缝里
    // 不出现它 ⇒ 单测不会探测/命中开发机的真实用户目录。
    homeDir: os.homedir(),
    // 首启复制运行时清单/工作流用：fs 可由测试注入（P-198 起落点跟随
    // `roots.dataDir`，不再读进程 CWD）。
    fsImpl: fs,
    existsSync: fs.existsSync,
    // opencode 二进制的体积闸用它。
    statSync: fs.statSync,
    // 产品 agent 配置的装载校验（P-226）：读出并解析 JSON，坏配置 fail-closed。
    readFileSync: fs.readFileSync,
    // 运行时 MCP 配置的落盘（P-226 Stage 2）：测试注入内存写，不摸真盘。
    writeFileSync: fs.writeFileSync,
    mkdirSync: fs.mkdirSync,
    spawn: nodeSpawn,
    execFile: nodeExecFile,
    // Electron 主进程与 Node 24 都提供全局 fetch；就绪探测用它。
    fetch: (...args) => globalThis.fetch(...args),
    createServer: net.createServer,
  };
}

function loadElectronModule() {
  const electronModule = require("electron");
  if (electronModule === null || typeof electronModule !== "object" || !electronModule.app) {
    throw new Error("desktop/main.js 必须在 Electron 主进程中运行");
  }
  return electronModule;
}

// ---------- 日志 ----------

// P-238：主进程日志必须落盘（此前只 console，退出/启动顺序不可审计）。
// 落点跟 `resolveDataRoots().logDir` 同源：<appData>\StardustCanvas\logs\main.log。
// Why 不引第三方日志库：本壳除 Electron/Velopack 外保持零依赖，需求只有「双写 + 大小轮转 +
// 脱敏」三件；自实现能钉死落点、复用现有 fs 注入，并能直接用 node:test 覆盖失败降级。
const MAIN_LOG_FILE_NAME = "main.log";
// Why 5 MiB × 3 份：主进程日志只记启动/退出/失败（正常一天几十行），5 MiB 足够数周现场；
// 保留 3 份 ⇒ 磁盘上限约 20 MiB，既能覆盖最近几次启动，又不会无限吃用户盘。
// Why 按大小而非按天：桌面端可能长期不退出，按天切会在同一天内长成单个巨文件。
const MAIN_LOG_MAX_BYTES = 5 * 1024 * 1024;
const MAIN_LOG_BACKUP_COUNT = 3;
const LOG_FILE_ENCODING = "utf8";
const LOG_LEVEL_INFO = "INFO";
const LOG_LEVEL_WARN = "WARN";
const LOG_LEVEL_ERROR = "ERROR";

// 敏感值脱敏：只遮「键=值」里的值，不删关键词本身。
// Why 不按关键词整词删除：日志里正常会出现「刷新 token 失败」这类线索，删词会把现场删没。
// Authorization 的值不一定是 Bearer（Basic 的 base64、Digest 的多段字段）——统一吃到
// 行尾：宁可多遮，也不能把凭据留在盘上。
const AUTHORIZATION_HEADER_PATTERN = /\b((?:proxy-)?authorization\s*[=:]\s*)[^\r\n]*/gi;
const BEARER_TOKEN_PATTERN = /\bbearer\s+[A-Za-z0-9._~+/=-]+/gi;
// Why 键名按 `_ . -` 分隔出的完整片段判：旧写法的子串匹配会把 secretary、
// tokenizer、passwordReset 当成敏感键；这里只认完整片段（refresh_token / x-api-key 命中）。
const SENSITIVE_KEY_SEGMENTS = new Set(["token", "password", "passwd", "secret"]);
const SENSITIVE_COMPOUND_KEY_PREFIXES = new Set(["api", "access", "private"]);
// camelCase 键没有 `_` 分隔，按完整键名识别；带额外后缀的（accessKeyNote）仍不误杀。
const SENSITIVE_WHOLE_KEY_NAMES = new Set([
  // JSON/字典形态：`{"authorization": "Basic ..."}` 不经过 Authorization 行首正则，
  // 必须靠整名键识别；`WWW-Authenticate` 不在此列（它不是凭据，别误遮）。
  "authorization",
  "proxy-authorization",
  "apikey",
  "accesskey",
  "privatekey",
  "secretkey",
  "clientsecret",
  "accesstoken",
  "refreshtoken",
  "authtoken",
  "idtoken",
]);
const LOG_KEY_CHAR_PATTERN = /[A-Za-z0-9_.-]/;
// 未加引号的值只到这些分隔符前：`?token=abc&user=bob` 不能把 user 一起吞掉。
const LOG_VALUE_TERMINATOR_PATTERN = /[\s,;}&#\]\)"']/;

/** 键名（如 refresh_token / x-api-key）是否敏感：按片段判，不做子串匹配。 */
function isSensitiveKey(keyName) {
  const normalizedKey = String(keyName).toLowerCase();
  if (SENSITIVE_WHOLE_KEY_NAMES.has(normalizedKey)) {
    return true;
  }
  const segments = normalizedKey.split(/[._-]+/);
  if (segments.some((segment) => SENSITIVE_KEY_SEGMENTS.has(segment))) {
    return true;
  }
  for (let index = 1; index < segments.length; index += 1) {
    if (segments[index] === "key" && SENSITIVE_COMPOUND_KEY_PREFIXES.has(segments[index - 1])) {
      return true;
    }
  }
  return false;
}

/**
 * 线性扫描 `键=值` / `键: 值`：只遮敏感键的值，非敏感键只跳过分隔符本身。
 *
 * Why 手写扫描而不是一条全局正则：一是旧写法在无分隔长串上会回溯成 O(n²)
 * （64 KB 后端 chunk 曾卡约 3 s）；二是 `Error: password=xxx` 这类嵌套文本里，
 * 非敏感键若把整段值吞掉，就再也扫不到里面的敏感键了。
 * 值支持引号包裹（JSON）与未加引号（查询串/赋值）；未加引号只吃到分隔符前。
 */
function redactKeyValuePairs(text) {
  const source = String(text);
  const parts = [];
  let emittedUntil = 0;
  let index = 0;

  while (index < source.length) {
    const current = source[index];
    if (current !== "=" && current !== ":") {
      index += 1;
      continue;
    }

    // 从分隔符往回读键名（允许 `"key": value` 这种引号+空白）。
    let cursor = index - 1;
    while (cursor >= 0 && (source[cursor] === " " || source[cursor] === "\t")) {
      cursor -= 1;
    }
    if (cursor >= 0 && (source[cursor] === '"' || source[cursor] === "'")) {
      cursor -= 1;
    }
    const keyEnd = cursor + 1;
    while (cursor >= 0 && LOG_KEY_CHAR_PATTERN.test(source[cursor])) {
      cursor -= 1;
    }
    const keyStart = cursor + 1;
    const keyName = source.slice(keyStart, keyEnd);
    if (keyName === "" || !isSensitiveKey(keyName)) {
      // 非敏感键：只跳过分隔符，值区继续扫描（可发现 `Error: password=...` 里的嵌套键）。
      index += 1;
      continue;
    }

    let valueStart = index + 1;
    while (valueStart < source.length && (source[valueStart] === " " || source[valueStart] === "\t")) {
      valueStart += 1;
    }
    if (valueStart >= source.length) {
      index += 1;
      continue;
    }

    let valueEnd;
    let replacement;
    const quote = source[valueStart];
    if (quote === '"' || quote === "'") {
      let scan = valueStart + 1;
      while (scan < source.length) {
        if (source[scan] === "\\") {
          scan += 2;
          continue;
        }
        if (source[scan] === quote) {
          break;
        }
        scan += 1;
      }
      const closed = scan < source.length && source[scan] === quote;
      valueEnd = closed ? scan + 1 : scan;
      replacement = closed
        ? `${quote}${SECRET_REDACTION_TEXT}${quote}`
        : `${quote}${SECRET_REDACTION_TEXT}`;
    } else {
      let scan = valueStart;
      while (scan < source.length && !LOG_VALUE_TERMINATOR_PATTERN.test(source[scan])) {
        scan += 1;
      }
      valueEnd = scan;
      replacement = SECRET_REDACTION_TEXT;
    }
    if (valueEnd <= valueStart) {
      index += 1;
      continue;
    }

    parts.push(source.slice(emittedUntil, valueStart), replacement);
    emittedUntil = valueEnd;
    index = valueEnd;
  }

  parts.push(source.slice(emittedUntil));
  return parts.join("");
}

/**
 * 把日志自由文本里的敏感值替换成占位符（落盘与 console 同一份文本）。
 * 顺序有讲究：Authorization 先吃到行尾（它的值可能是 Basic/Digest 多段），
 * 再用线性扫描处理普通键值对。
 */
function redactSensitiveText(text) {
  return redactKeyValuePairs(
    String(text)
      .replace(AUTHORIZATION_HEADER_PATTERN, `$1${SECRET_REDACTION_TEXT}`)
      .replace(BEARER_TOKEN_PATTERN, `Bearer ${SECRET_REDACTION_TEXT}`),
  );
}

/** 单行日志：把消息/堆栈里的真实换行转义，防止伪造 `[ERROR]` 行（日志注入）。 */
function escapeLogLineBreaks(text) {
  return String(text).replace(/\r/g, "\\r").replace(/\n/g, "\\n");
}

function formatLogErrorDetail(error) {
  if (error === undefined || error === null) {
    return "";
  }
  const detail = error instanceof Error ? (error.stack ?? error.message) : String(error);
  return `: ${detail}`;
}

/**
 * 大小轮转：当前文件 + 下一条会超过阈值时，把 `main.log` → `.1`、`.1` → `.2`……
 * 最旧的备份（第 N 份）先删，保证总数不超过 N 份。
 * Why 从最旧往前滚：Windows 的 rename 不覆盖已存在目标，必须先把第 N 份删掉再逐级改名。
 */
function rotateMainLogIfNeeded({ filePath, incomingBytes, fsImpl, maxBytes, backupCount }) {
  let currentSize;
  try {
    currentSize = fsImpl.statSync(filePath).size;
  } catch (error) {
    if (error?.code === "ENOENT") {
      return;
    }
    throw error;
  }
  // 边界：结果「恰好等于阈值」不轮转（<=），只有严格超过才轮转。
  if (currentSize + incomingBytes <= maxBytes) {
    return;
  }
  // Why 单条记录自身就超过阈值时不轮转：一条日志不能劈成两半（会丢上下文、产生半行）；
  // 完整写入，文件会短暂超过阈值，下一次写入前再把它滚成备份。
  if (currentSize === 0) {
    return;
  }
  for (let index = backupCount; index >= 1; index -= 1) {
    const source = index === 1 ? filePath : `${filePath}.${index - 1}`;
    const target = `${filePath}.${index}`;
    fsImpl.rmSync(target, { force: true });
    try {
      fsImpl.renameSync(source, target);
    } catch (error) {
      if (error?.code !== "ENOENT") {
        throw error;
      }
    }
  }
}

/**
 * 文件落盘这一侧。起不来/写不进去一律只降级到 console，**绝不抛**：
 * 日志坏了不能把应用启动/退出带崩。
 *
 * Why 用同步 fs：`before-quit` 之后进程随时消失，异步 append 可能还没落盘就丢了现场；
 * 主进程日志量很小，同步 syscall 的代价远低于「退出原因没记下来」。轮转同理按真实
 * 字节数逐行判断（不节流），保证阈值与「保留 N 份」是硬约束。
 */
function createMainLogSink({ logDir, fsImpl, consoleImpl, maxBytes, backupCount }) {
  const resolvedMaxBytes =
    Number.isFinite(maxBytes) && maxBytes > 0 ? Math.floor(maxBytes) : MAIN_LOG_MAX_BYTES;
  const resolvedBackupCount =
    Number.isInteger(backupCount) && backupCount >= 1 ? backupCount : MAIN_LOG_BACKUP_COUNT;

  let errorReported = false;
  // Why 首错只打一次：盘满/权限被收回会每行都抛，逐条打会把 console 刷满、盖住真现场。
  const reportFailureOnce = (message, error) => {
    if (errorReported) {
      return;
    }
    errorReported = true;
    consoleImpl.error(
      escapeLogLineBreaks(
        redactSensitiveText(
          `${LOG_PREFIX} ${new Date().toISOString()} [${LOG_LEVEL_ERROR}] ${message}` +
            formatLogErrorDetail(error),
        ),
      ),
    );
  };

  let filePath;
  try {
    const resolvedLogDir = requireNonEmptyString(logDir, "logDir");
    fsImpl.mkdirSync(resolvedLogDir, { recursive: true });
    filePath = path.join(resolvedLogDir, MAIN_LOG_FILE_NAME);
    // Why 初始化就 touch：启动期就证明「能写」，而不是等到第一条 error 才发现目录只读
    // （与后端 logging_setup 的「boot 要么证明能写，要么当场说不」同一口径）。
    fsImpl.appendFileSync(filePath, "", { encoding: LOG_FILE_ENCODING });
  } catch (error) {
    reportFailureOnce("主进程日志文件不可用（仅输出到控制台）", error);
    return null;
  }

  let writeDisabled = false;
  return {
    filePath,
    write(text) {
      if (writeDisabled) {
        return;
      }
      // 落盘记录必须带行尾；轮转判据按**含 `\n` 的真实字节**算，否则阈值会差 1 字节。
      const record = `${text}\n`;
      try {
        rotateMainLogIfNeeded({
          filePath,
          incomingBytes: Buffer.byteLength(record, LOG_FILE_ENCODING),
          fsImpl,
          maxBytes: resolvedMaxBytes,
          backupCount: resolvedBackupCount,
        });
        fsImpl.appendFileSync(filePath, record, { encoding: LOG_FILE_ENCODING });
      } catch (error) {
        // Why 一次失败就停写：继续逐行重试只会反复抛错刷屏；首错已留痕，console 继续可用。
        writeDisabled = true;
        reportFailureOnce("主进程日志写盘失败（后续仅输出到控制台）", error);
      }
    },
  };
}

/**
 * 主进程 logger：console + 文件双写。
 * `logDir` 为 null/undefined ⇒ 只 console（供失败降级与单测用），不偷偷写别处。
 */
function createLogger({
  logDir = null,
  fsImpl = fs,
  consoleImpl = console,
  maxBytes = MAIN_LOG_MAX_BYTES,
  backupCount = MAIN_LOG_BACKUP_COUNT,
} = {}) {
  const fileSink =
    logDir === null || logDir === undefined
      ? null
      : createMainLogSink({ logDir, fsImpl, consoleImpl, maxBytes, backupCount });

  const write = (level, consoleMethod, message, error) => {
    // 顺序：先脱敏（Authorization 需要看见真实行尾，才能吃到行尾），再转义换行
    // （一条日志必须是一个物理行，避免消息里的 `\n[ERROR]` 伪造级别）。
    const line = escapeLogLineBreaks(
      redactSensitiveText(
        `${LOG_PREFIX} ${new Date().toISOString()} [${level}] ${String(message)}` +
          formatLogErrorDetail(error),
      ),
    );
    consoleMethod(line);
    if (fileSink !== null) {
      fileSink.write(line);
    }
  };

  return {
    info(message) {
      write(LOG_LEVEL_INFO, (line) => consoleImpl.log(line), message);
    },
    warn(message, error) {
      write(LOG_LEVEL_WARN, (line) => consoleImpl.warn(line), message, error);
    },
    error(message, error) {
      write(LOG_LEVEL_ERROR, (line) => consoleImpl.error(line), message, error);
    },
  };
}

// ---------- 运行模式 ----------

function readStartUrl(env) {
  const rawValue = env[START_URL_ENV];
  if (typeof rawValue !== "string") {
    return null;
  }
  const trimmedValue = rawValue.trim();
  return trimmedValue === "" ? null : trimmedValue;
}

function isProductionForced(argv) {
  return Array.isArray(argv) && argv.includes(PRODUCTION_FLAG);
}

/**
 * Why：开发/生产只由「有没有 ELECTRON_START_URL」决定，`--production` 是显式逃生门，
 * 防止本机残留的开发 URL 环境变量把生产验证带偏。
 */
function resolveRunMode(env, argv) {
  const startUrl = readStartUrl(env);
  if (startUrl !== null && !isProductionForced(argv)) {
    return { kind: "dev", startUrl };
  }
  return { kind: "production", startUrl: null };
}

// ---------- 路径解析 ----------

function requireNonEmptyString(value, name) {
  if (typeof value !== "string" || value.trim() === "") {
    throw new TypeError(`${name} 必须是非空字符串`);
  }
  return value;
}

/** 打包态从 resources 取；开发态仍用仓库内 web/dist（与旧行为一致）。 */
function resolveWebDistDir({ isPackaged, resourcesPath, desktopDir }) {
  if (isPackaged) {
    return path.join(requireNonEmptyString(resourcesPath, "resourcesPath"), WEB_DIR_NAME);
  }
  return path.resolve(desktopDir, "..", WEB_DIR_NAME, "dist");
}

/**
 * 基础 Python（供运行时管家建 ComfyUI venv）：
 *   1. 用户显式设置的 `STARDUST_COMFYUI_BASE_PYTHON`（开发/排障逃生门）；
 *   2. 打包态 `<resources>\python312\python.exe`；
 *   3. 开发态不注入（返回 null），让后端按 `.venv312` 回退。
 *
 * Why 打包态不先检查文件是否存在：缺失应当由运行时管家在动作时回 `python-missing`
 * 并点名完整路径；若在这里静默跳过，网关会拿 Nuitka exe 当基座去建 venv，
 * 错误会变成更难懂的子进程失败。
 */
function resolveComfyuiBasePython({ isPackaged, resourcesPath, env }) {
  const override = env?.[ENV_COMFYUI_BASE_PYTHON];
  if (typeof override === "string" && override.trim() !== "") {
    return override.trim();
  }
  if (!isPackaged) {
    return null;
  }
  return path.join(
    requireNonEmptyString(resourcesPath, "resourcesPath"),
    PACKAGED_PYTHON_DIR_NAME,
    PACKAGED_PYTHON_EXE_NAME,
  );
}

/**
 * 后端程序候选路径。顺序固定：
 *   1. `STARDUST_BACKEND_EXE`（仅本机调试逃生门；**不进入 buildBackendEnv 白名单**）；
 *   2. 打包态 <resources>/backend/canvas-gateway.exe；
 *   3. 开发态 <repo>/packaging/out/launcher.dist/canvas-gateway.exe。
 * Why 顺序：显式覆盖 > 安装包自带的唯一布局 > 开发构建产物。
 */
function resolveBackendExeCandidates({ isPackaged, resourcesPath, desktopDir, env }) {
  const candidates = [];
  const override = env[BACKEND_EXE_ENV_OVERRIDE];
  if (typeof override === "string" && override.trim() !== "") {
    candidates.push(override.trim());
  }
  if (isPackaged) {
    candidates.push(
      path.join(
        requireNonEmptyString(resourcesPath, "resourcesPath"),
        PACKAGED_BACKEND_DIR_NAME,
        BACKEND_EXE_NAME,
      ),
    );
  } else {
    candidates.push(path.join(desktopDir, ...DEV_BACKEND_RELATIVE_DIRS, BACKEND_EXE_NAME));
  }
  return candidates;
}

/**
 * 日志落点：`%APPDATA%\StardustCanvas\logs`。
 * Why 单独抽出来：logger 在 `whenReady` 之前就要建（启动早期日志也得落盘），
 * 但落点必须与 `resolveDataRoots().logDir` 完全同源——不许另造第二套。
 */
function resolveLogDir(electronApp) {
  const appDataDir = requireNonEmptyString(electronApp.getPath("appData"), "appData 路径");
  return path.join(appDataDir, PRODUCT_DIR_NAME, LOG_DIR_NAME);
}

/** 目录判重键：Windows 盘符/大小写不敏感；其余平台按 resolve 后的原样。 */
function productDirComparisonKey(dirPath) {
  const resolved = path.resolve(dirPath);
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

/**
 * 在已列出的一层 entries 里找「至少一个文件」——P-469 的「非空」判据。
 * Why 有界递归：数据根下可能是几十万文件的缓存，守卫只回答有没有文件，
 * 找到第一个就返回；深度/条目预算防止病态目录树把启动拖慢。
 * Why 不跟符号链接/junction：避免目录环；真目录里的文件本身仍是普通文件。
 */
function directoryContainsFileWithin(dirPath, entries, fsImpl, remainingDepth, budget) {
  for (const entry of entries) {
    if (budget.remaining <= 0) {
      return false;
    }
    budget.remaining -= 1;
    if (typeof entry?.isFile !== "function") {
      // 注入实现不支持 Dirent（withFileTypes）⇒ 保守跳过；生产 fs 不会走到这里。
      continue;
    }
    if (entry.isFile()) {
      return true;
    }
    if (!entry.isDirectory() || remainingDepth <= 0) {
      continue;
    }
    const childPath = path.join(dirPath, entry.name);
    let childEntries;
    try {
      childEntries = fsImpl.readdirSync(childPath, { withFileTypes: true });
    } catch {
      // 子目录读不了：不阻断整体判定（可能只是某个缓存子目录权限异常）。
      // 不静默：若因此判成空壳，上层会用 warning 点名整个候选目录（见 describeProductDirProbe）。
      continue;
    }
    if (
      directoryContainsFileWithin(
        childPath,
        childEntries,
        fsImpl,
        remainingDepth - 1,
        budget,
      )
    ) {
      return true;
    }
  }
  return false;
}

/**
 * 探测一个候选数据目录是否可用（P-469，只读）。
 *
 * 返回 `{status, errorCode}`：
 *  - `usable`：可列，且递归能找到至少一个文件；
 *  - `empty`：可列，但递归 0 文件（实测乱码空壳的形状：目录树在、0 文件）；
 *  - `unlistable`：存在但列不出来（权限/损坏等）；
 *  - `absent`：不存在（首启正常格，调用方保持旧行为）。
 *
 * Why 不把「readdir 有子目录」当非空：P-469 实测空壳顶层就是一层空目录树，
 * 只看条目数会把空壳当有效数据目录——那正是本条要堵的静默。
 */
function probeProductDirectory(dirPath, options = {}) {
  const resolvedDirPath = requireNonEmptyString(dirPath, "dirPath");
  const fsImpl = options.fsImpl ?? fs;
  if (typeof fsImpl.readdirSync !== "function") {
    throw new TypeError("probeProductDirectory 需要 fsImpl.readdirSync");
  }
  let entries;
  try {
    entries = fsImpl.readdirSync(resolvedDirPath, { withFileTypes: true });
  } catch (error) {
    if (error?.code === "ENOENT") {
      return { status: PRODUCT_DIR_PROBE_STATUS.ABSENT, errorCode: "ENOENT" };
    }
    return {
      status: PRODUCT_DIR_PROBE_STATUS.UNLISTABLE,
      errorCode: typeof error?.code === "string" ? error.code : null,
    };
  }
  if (entries.length === 0) {
    return { status: PRODUCT_DIR_PROBE_STATUS.EMPTY, errorCode: null };
  }
  const budget = { remaining: PRODUCT_DIR_SCAN_MAX_ENTRIES };
  const containsFile = directoryContainsFileWithin(
    resolvedDirPath,
    entries,
    fsImpl,
    PRODUCT_DIR_SCAN_MAX_DEPTH,
    budget,
  );
  return {
    status: containsFile
      ? PRODUCT_DIR_PROBE_STATUS.USABLE
      : PRODUCT_DIR_PROBE_STATUS.EMPTY,
    errorCode: null,
  };
}

/** 探测结果的中文描述（warning 用；不把状态码直接甩给用户）。 */
function describeProductDirProbe(probe) {
  if (probe.status === PRODUCT_DIR_PROBE_STATUS.EMPTY) {
    return "可列但递归未发现任何文件（疑似空壳）";
  }
  if (probe.status === PRODUCT_DIR_PROBE_STATUS.UNLISTABLE) {
    return `存在但不可列（code=${probe.errorCode ?? "unknown"}）`;
  }
  return probe.status;
}

/** 候选列表校验：必须是字符串数组（防调用方把 undefined/标量塞进来）。 */
function normalizeProductDirList(value, name) {
  if (!Array.isArray(value)) {
    throw new TypeError(`${name} 必须是数组`);
  }
  return value.map((entry) => requireNonEmptyString(entry, `${name}[]`));
}

/**
 * 从候选里选一个可用数据目录（P-469 短期守卫；选择层只做只读探测）。
 *
 * 规则（按顺序）：
 *  1. 主候选 `usable` ⇒ 选它（正常路径，行为不变）；
 *  2. 主候选 `absent` ⇒ 仍返回主候选（首启照旧），**不**因回退目录有数据而搬家；
 *  3. 主候选 `empty`/`unlistable` ⇒ 才探测 `fallbackDirs`：首个 `usable` 胜出并 warning；
 *  4. 全部候选都是空壳/不可列 ⇒ `dirPath=null` ＋ warning（调用方必须显式决定，
 *     不许静默把空壳当数据目录）。
 *
 * 全程只读：不创建、不写入、不删除任何东西。
 *
 * @returns {{dirPath: string|null, status: "usable"|"absent"|"fallback"|"none",
 *   primaryStatus: string, skipped: Array<{path: string, status: string,
 *   errorCode: string|null}>, warnings: string[]}}
 */
function selectUsableProductDir({
  primaryDir,
  fallbackDirs = [],
  fsImpl = fs,
  label = "数据目录",
} = {}) {
  const primary = requireNonEmptyString(primaryDir, "primaryDir");
  const fallbacks = normalizeProductDirList(fallbackDirs, "fallbackDirs");
  const warnings = [];
  const skipped = [];

  const primaryProbe = probeProductDirectory(primary, { fsImpl });
  if (primaryProbe.status === PRODUCT_DIR_PROBE_STATUS.USABLE) {
    return {
      dirPath: primary,
      status: "usable",
      primaryStatus: primaryProbe.status,
      skipped,
      warnings,
    };
  }
  if (primaryProbe.status === PRODUCT_DIR_PROBE_STATUS.ABSENT) {
    return {
      dirPath: primary,
      status: "absent",
      primaryStatus: primaryProbe.status,
      skipped,
      warnings,
    };
  }

  warnings.push(
    `${PRODUCT_DIR_GUARD_LOG_PREFIX}${label}${describeProductDirProbe(primaryProbe)}，` +
      `已跳过：${primary}`,
  );
  skipped.push({
    path: primary,
    status: primaryProbe.status,
    errorCode: primaryProbe.errorCode,
  });

  for (const fallback of fallbacks) {
    const fallbackProbe = probeProductDirectory(fallback, { fsImpl });
    if (fallbackProbe.status === PRODUCT_DIR_PROBE_STATUS.USABLE) {
      warnings.push(
        `${PRODUCT_DIR_GUARD_LOG_PREFIX}${label}主候选不可用，回退到真实目录：${fallback}` +
          `（${PRODUCT_DIR_GUARD_NO_DELETE_NOTE}）`,
      );
      return {
        dirPath: fallback,
        status: "fallback",
        primaryStatus: primaryProbe.status,
        skipped,
        warnings,
      };
    }
    if (fallbackProbe.status !== PRODUCT_DIR_PROBE_STATUS.ABSENT) {
      warnings.push(
        `${PRODUCT_DIR_GUARD_LOG_PREFIX}${label}回退候选` +
          `${describeProductDirProbe(fallbackProbe)}，已跳过：${fallback}`,
      );
      skipped.push({
        path: fallback,
        status: fallbackProbe.status,
        errorCode: fallbackProbe.errorCode,
      });
    }
  }

  warnings.push(
    `${PRODUCT_DIR_GUARD_LOG_PREFIX}${label}候选全部为空壳/不可列，没有可用目录；` +
      `本次按空目录继续（主候选：${primary}），${PRODUCT_DIR_GUARD_NO_DELETE_NOTE}`,
  );
  return {
    dirPath: null,
    status: "none",
    primaryStatus: primaryProbe.status,
    skipped,
    warnings,
  };
}

/**
 * 回退数据目录候选：`<home>/AppData/Local/StardustCanvas/cache`（仅 Windows，且与主候选不同源）。
 * Why 用 home 独立推导：主候选依赖 `env.LOCALAPPDATA`；环境值被写坏时它是另一个来源。
 * Why 只在主候选「存在但不可用」时才用（见 selectUsableProductDir 规则 2）：首启缺失
 * 必须保持旧行为，不能因为别处有旧数据就搬根。
 */
function resolveDataDirFallbackCandidates({ localAppDataDir, homeDir, platform }) {
  if (platform !== "win32" || homeDir === null) {
    return [];
  }
  const standardLocalAppDataDir = path.join(homeDir, "AppData", "Local");
  if (
    productDirComparisonKey(standardLocalAppDataDir) ===
    productDirComparisonKey(localAppDataDir)
  ) {
    return [];
  }
  return [path.join(standardLocalAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME)];
}

/**
 * 四头落点（2026-10-16 用户定案）：
 *   数据 = 「文档\\StardustCanvas」；日志 = %APPDATA%\\StardustCanvas\\logs；
 *   缓存 = %LOCALAPPDATA%\\StardustCanvas\\cache。
 * Why 必须显式：后端自带缺省数据根目录，不覆盖就会与「StardustCanvas」串位。
 *
 * P-469 短期守卫：数据目录解析后先做「可列且递归有文件」校验；主候选是空壳/不可列时，
 * 才尝试独立来源的回退候选并 warning；全部不可用 ⇒ 明确告警后按空目录继续
 * （不删除任何用户数据）。正常/首启缺失的输出与旧行为完全一致。
 *
 * `options` 是系统 IO / 测试注入缝：`fsImpl`（默认真实 fs）、`logger`（warning 出口）、
 * `homeDir`（回退候选的独立来源；不传则不启用回退）、`platform`（默认 process.platform）。
 */
function resolveDataRoots(electronApp, env, options = {}) {
  const documentsDir = requireNonEmptyString(electronApp.getPath("documents"), "documents 路径");
  const appDataDir = requireNonEmptyString(electronApp.getPath("appData"), "appData 路径");
  const localAppDataDir =
    typeof env.LOCALAPPDATA === "string" && env.LOCALAPPDATA.trim() !== ""
      ? env.LOCALAPPDATA.trim()
      : path.join(appDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME);
  const workspaceDir = path.join(documentsDir, PRODUCT_DIR_NAME);
  const fsImpl = options.fsImpl ?? fs;
  const platform =
    typeof options.platform === "string" && options.platform.trim() !== ""
      ? options.platform.trim()
      : process.platform;
  const homeDir =
    typeof options.homeDir === "string" && options.homeDir.trim() !== ""
      ? options.homeDir.trim()
      : null;

  const primaryDataDir = path.join(localAppDataDir, PRODUCT_DIR_NAME, CACHE_DIR_NAME);
  const selection = selectUsableProductDir({
    primaryDir: primaryDataDir,
    fallbackDirs: resolveDataDirFallbackCandidates({
      localAppDataDir,
      homeDir,
      platform,
    }),
    fsImpl,
    label: "数据目录",
  });
  if (typeof options.logger?.warn === "function") {
    for (const warning of selection.warnings) {
      options.logger.warn(warning);
    }
  }
  return {
    workspaceDir,
    logDir: resolveLogDir(electronApp),
    dataDir: selection.dirPath ?? primaryDataDir,
  };
}

/** 凭据保险箱落点：`%APPDATA%\StardustCanvas\credentials\providers.bin`（P-412 lane 1）。 */
function resolveCredentialVaultPath(electronApp) {
  const appDataDir = requireNonEmptyString(electronApp.getPath("appData"), "appData 路径");
  return path.join(
    appDataDir,
    PRODUCT_DIR_NAME,
    CREDENTIAL_DIR_NAME,
    CREDENTIAL_VAULT_FILE_NAME,
  );
}

/**
 * 注册模型凭据保险箱 IPC（P-412 lane 1），并把保险箱句柄回传给主进程。
 *
 * Why 回传 vault：渲染层只配“存/清/问状态”，而 spawn 后端与 opencode 时主进程
 * 需要解密后的值注入 env。解密读取函数不在 broker 对象上，桥面因此拿不到。
 * 失败（缺 ipcMain/建箱异常）只记日志、不阻断启动：设置面不可用，聊天退回未配置。
 *
 * @returns {null|object} 同类注册助手一样返回布尔，但本件回传 vault。
 */
function registerCredentialBroker(
  electronModule,
  logger,
  electronApp,
  getMainWindow,
  fsImpl = fs,
) {
  const ipcMain = electronModule?.ipcMain;
  const safeStorage = electronModule?.safeStorage;
  if (ipcMain === undefined) {
    logger?.warn("Electron 主进程缺少 ipcMain：凭据保险箱未注册（设置面不可用）");
    return null;
  }
  if (safeStorage === undefined) {
    logger?.warn("Electron 主进程缺少 safeStorage：凭据保险箱降级为内存（不落盘）");
  }
  let vault;
  try {
    vault = createCredentialVault({
      filePath: resolveCredentialVaultPath(electronApp),
      // undefined ⇒ 只存内存、不写盘；绝不回退明文。
      safeStorage: safeStorage ?? null,
      fsImpl,
      logger,
    });
  } catch (error) {
    logger?.error("创建凭据保险箱失败（设置面不可用）", error);
    return null;
  }
  let broker;
  try {
    broker = createCredentialBroker({ vault, logger });
  } catch (error) {
    // 保险箱本身可用：设置面建不起来，但已有凭据仍要供本次启动注入。
    logger?.error("创建凭据 Broker 失败（设置面不可用）", error);
    return vault;
  }
  const registered = registerCredentialBrokerIpc({
    ipcMain,
    broker,
    logger,
    isTrustedSender: (event) => {
      const mainWindow = getMainWindow();
      return mainWindow !== null && event?.sender === mainWindow.webContents;
    },
  });
  if (!registered) {
    logger?.warn("凭据保险箱 IPC 未注册（设置面不可用，已有凭据仍可供本次启动读取）");
  }
  return vault;
}

/**
 * P-478 纯函数：根据「随包源 hash、目标现状、上次 seed 台账」决定每件随包文件
 * 这次启动该做什么。**不摸盘**，升级决策可以脱离完整安装器单独测。
 *
 * 口径（08 已定，不要放宽）：
 *  - 目标缺失 → `copy`；
 *  - 目标与随包一致 → `unchanged`（顺手补台账，自愈旧安装）；
 *  - 台账记着「上次我们 seed 的 hash」且目标仍等于它 → `replace`（用户没改过）；
 *  - 目标 hash 与台账不符（含无台账的旧安装）→ `keep-user`：
 *    保留用户版，把随包新默认另存；**绝不静默覆盖**；
 *  - `forceRefresh`（手动刷新出口）→ 用户改过也 `replace`，调用方必须先备份；
 *  - 目标不可读 → `keep-user`（unreadable），不替换、仍另存新默认。
 *
 * Why 不做 JSON 三方合并：工作流是语义对象（节点连线/参数落点），自动 merge
 * 出来的「合并版」没人能证明可执行；宁可保留用户版＋给新默认，也不产出半成品。
 *
 * @param {{
 *   sourceFiles: Array<{name: string, sha256: string}>,
 *   targetFiles: Array<{name: string, exists: boolean, sha256: string|null,
 *     readError: string|null, updateFileExists?: boolean}>,
 *   ledger: {files?: Record<string, {seededSha256?: string|null,
 *     offeredSha256?: string|null}>}|null,
 *   forceRefresh?: boolean,
 * }} input
 * @returns {Array<{name: string, action: string, reason: string,
 *   backupRequired: boolean, saveNewDefault: boolean,
 *   ledgerEntry: {seededSha256: string|null, offeredSha256: string,
 *     userModified: boolean}}>}
 */
function planWorkflowSeedDecisions({
  sourceFiles,
  targetFiles,
  ledger = null,
  forceRefresh = false,
} = {}) {
  if (!Array.isArray(sourceFiles)) {
    throw new TypeError("planWorkflowSeedDecisions 需要 sourceFiles 数组");
  }
  if (!Array.isArray(targetFiles)) {
    throw new TypeError("planWorkflowSeedDecisions 需要 targetFiles 数组");
  }
  if (
    ledger !== null &&
    ledger !== undefined &&
    (typeof ledger !== "object" || Array.isArray(ledger))
  ) {
    throw new TypeError("planWorkflowSeedDecisions 的 ledger 必须是对象或 null");
  }
  const ledgerFiles = normalizeWorkflowSeedLedgerFiles(ledger);

  const targetByName = new Map();
  for (const targetFile of targetFiles) {
    if (
      targetFile === null ||
      typeof targetFile !== "object" ||
      typeof targetFile.name !== "string" ||
      targetFile.name.trim() === ""
    ) {
      throw new TypeError("planWorkflowSeedDecisions 的 targetFiles 每项必须带非空 name");
    }
    if (typeof targetFile.exists !== "boolean") {
      throw new TypeError(`目标状态缺 exists 布尔值：${targetFile.name}`);
    }
    targetByName.set(targetFile.name, targetFile);
  }

  const decisions = [];
  for (const sourceFile of sourceFiles) {
    if (
      sourceFile === null ||
      typeof sourceFile !== "object" ||
      typeof sourceFile.name !== "string" ||
      sourceFile.name.trim() === ""
    ) {
      throw new TypeError("planWorkflowSeedDecisions 的 sourceFiles 每项必须带非空 name");
    }
    if (typeof sourceFile.sha256 !== "string" || sourceFile.sha256 === "") {
      throw new TypeError(`随包文件缺内容 hash：${sourceFile.name}`);
    }

    const prior = ledgerFiles[sourceFile.name];
    const priorSeededSha256 =
      typeof prior?.seededSha256 === "string" ? prior.seededSha256 : null;
    const priorOfferedSha256 =
      typeof prior?.offeredSha256 === "string" ? prior.offeredSha256 : null;
    const ledgerEntry = (seededSha256, userModified) => ({
      seededSha256,
      offeredSha256: sourceFile.sha256,
      userModified,
    });

    const targetFile = targetByName.get(sourceFile.name);
    if (targetFile === undefined || targetFile.exists !== true) {
      decisions.push({
        name: sourceFile.name,
        action: WORKFLOW_SEED_ACTION.COPY,
        reason: WORKFLOW_SEED_REASON.TARGET_MISSING,
        backupRequired: false,
        saveNewDefault: false,
        ledgerEntry: ledgerEntry(sourceFile.sha256, false),
      });
      continue;
    }

    const readError =
      typeof targetFile.readError === "string" && targetFile.readError !== ""
        ? targetFile.readError
        : typeof targetFile.sha256 !== "string"
          ? "目标内容 hash 缺失"
          : null;
    const updateFileExists = targetFile.updateFileExists === true;
    // 同一 offer 的新默认已经另存过就不重复写（否则每次启动都多一次 I/O）。
    const saveNewDefault =
      priorOfferedSha256 !== sourceFile.sha256 || updateFileExists !== true;

    if (readError !== null) {
      decisions.push({
        name: sourceFile.name,
        action: WORKFLOW_SEED_ACTION.KEEP_USER,
        reason: WORKFLOW_SEED_REASON.TARGET_UNREADABLE,
        backupRequired: false,
        saveNewDefault,
        ledgerEntry: ledgerEntry(priorSeededSha256, true),
      });
      continue;
    }

    if (targetFile.sha256 === sourceFile.sha256) {
      decisions.push({
        name: sourceFile.name,
        action: WORKFLOW_SEED_ACTION.UNCHANGED,
        reason: WORKFLOW_SEED_REASON.ALREADY_CURRENT,
        backupRequired: false,
        saveNewDefault: false,
        ledgerEntry: ledgerEntry(sourceFile.sha256, false),
      });
      continue;
    }

    if (forceRefresh === true) {
      decisions.push({
        name: sourceFile.name,
        action: WORKFLOW_SEED_ACTION.REPLACE,
        reason: WORKFLOW_SEED_REASON.FORCE_REFRESH,
        backupRequired: true,
        saveNewDefault: false,
        ledgerEntry: ledgerEntry(sourceFile.sha256, false),
      });
      continue;
    }

    if (priorSeededSha256 !== null && targetFile.sha256 === priorSeededSha256) {
      decisions.push({
        name: sourceFile.name,
        action: WORKFLOW_SEED_ACTION.REPLACE,
        reason: WORKFLOW_SEED_REASON.UNTOUCHED_BUNDLED,
        backupRequired: true,
        saveNewDefault: false,
        ledgerEntry: ledgerEntry(sourceFile.sha256, false),
      });
      continue;
    }

    decisions.push({
      name: sourceFile.name,
      action: WORKFLOW_SEED_ACTION.KEEP_USER,
      reason: WORKFLOW_SEED_REASON.USER_MODIFIED,
      backupRequired: saveNewDefault,
      saveNewDefault,
      ledgerEntry: ledgerEntry(priorSeededSha256, true),
    });
  }

  return decisions.sort((left, right) => left.name.localeCompare(right.name));
}

/**
 * 首启把随包运行时清单、本地工作流与工作流注册表种子复制到网关**实际读取**的位置。
 *
 * 落点（与 Python 侧同源，改一处必须两处同改）：
 *  - 清单：<dataDir>/comfyui/backend-bundle.json
 *    —— `runtime_paths.resolve_manifest_path` 的缺省候选；
 *  - 工作流：<workflowRootDir>/comfyui-workflows/
 *    —— `WorkflowLibrary` 的 P-198 派生路径（没配 `COMFYUI_WORKFLOW_DIR` 时跟随
 *    `STARDUST_DATA_DIR`）。调用方传 `roots.dataDir`，与注入子进程的 `STARDUST_DATA_DIR`
 *    同值；两处同源，首启复制才落得到网关真正读的目录。
 *  - 工作流统一注册表种子：<dataDir>/comfyui/workflow-registry.seed.json
 *    —— 后端 `workflow_registry_seed_file()` 读它，并在用户注册表不存在时原子提拔
 *    到 `<pluginDataDir>/comfyui/workflow-registry.json`（P-474）。同样只补缺。
 *
 * Why 工作流不再是「存在即跳过」（P-478）：用户机器上的旧副本会永远不刷新
 * （E99 已用包内清单 sha 与机上生效 sha 不一致坐实）。现在按内容 hash 记账：
 * 未改过的随包件替换＋备份；用户改过的件保留＋新默认另存＋手动刷新出口；
 * 台账/备份/新默认都在 <dataDir>/comfyui 下，不进被 WorkflowLibrary 扫描的目录。
 * 失败逐件记 failed＋error，不静默覆盖；幂等（同一包二次启动不写盘）。
 * Why 失败不抛：这是启动的旁路准备；复制失败只该记日志，不能让应用打不开。
 *
 * @returns {{skippedReason: string|null, manifestTarget: string|null,
 *   workflowsTarget: string|null, registrySeedTarget: string|null,
 *   manifestRewritten: boolean,
 *   manifestReplaced: boolean, localArchive: string|null, copied: string[],
 *   skippedExisting: string[], pointerInvalidated: boolean,
 *   pointerInvalidatedFrom: string|null, pointerLaunchArgsRewritten: boolean,
 *   pointerLaunchArgsFrom: string[]|null,
 *   workflowsLedgerTarget: string|null, workflowsLedgerWritten: boolean,
 *   workflowUpdateDir: string|null, workflowBackupRoot: string|null,
 *   workflowBackupDir: string|null, workflowsReplaced: string[],
 *   workflowsKeptUserModified: string[], workflowsDefaultsSaved: string[],
 *   workflowBackups: Array<{name: string, path: string}>,
 *   failed: Array<{label: string, message: string}>}}
 */
function seedRuntimeBundle({
  isPackaged,
  resourcesPath,
  dataDir,
  workflowRootDir,
  logger,
  fsImpl = fs,
  forceRefresh = false,
  bundleVersion = null,
}) {
  const loggerOk =
    typeof logger?.info === "function" &&
    typeof logger?.warn === "function" &&
    typeof logger?.error === "function";
  if (!loggerOk) {
    throw new TypeError("seedRuntimeBundle 需要 logger（info/warn/error）");
  }
  for (const name of [
    "existsSync",
    "mkdirSync",
    "copyFileSync",
    "readdirSync",
    "readFileSync",
    "writeFileSync",
    "renameSync",
    "unlinkSync",
  ]) {
    if (typeof fsImpl?.[name] !== "function") {
      throw new TypeError(`seedRuntimeBundle 需要 fsImpl.${name}`);
    }
  }

  const summary = {
    skippedReason: null,
    manifestTarget: null,
    workflowsTarget: null,
    registrySeedTarget: null,
    manifestRewritten: false,
    manifestReplaced: false,
    localArchive: null,
    copied: [],
    skippedExisting: [],
    pointerInvalidated: false,
    pointerInvalidatedFrom: null,
    pointerLaunchArgsRewritten: false,
    pointerLaunchArgsFrom: null,
    workflowsLedgerTarget: null,
    workflowsLedgerWritten: false,
    workflowUpdateDir: null,
    workflowBackupRoot: null,
    workflowBackupDir: null,
    workflowsReplaced: [],
    workflowsKeptUserModified: [],
    workflowsDefaultsSaved: [],
    workflowBackups: [],
    failed: [],
  };
  if (isPackaged !== true) {
    summary.skippedReason = "not-packaged";
    return summary;
  }

  const bundleRoot = path.join(
    requireNonEmptyString(resourcesPath, "resourcesPath"),
    RUNTIME_BUNDLE_DIR_NAME,
  );
  summary.manifestTarget = path.join(
    requireNonEmptyString(dataDir, "dataDir"),
    COMFYUI_RUNTIME_DIR_NAME,
    RUNTIME_BUNDLE_MANIFEST_NAME,
  );
  summary.workflowsTarget = path.join(
    requireNonEmptyString(workflowRootDir, "workflowRootDir"),
    COMFYUI_WORKFLOWS_DIR_NAME,
  );
  summary.registrySeedTarget = path.join(
    requireNonEmptyString(dataDir, "dataDir"),
    COMFYUI_RUNTIME_DIR_NAME,
    WORKFLOW_REGISTRY_SEED_NAME,
  );
  // P-478 三件套落点（都在 <dataDir>/comfyui 下；不进 comfyui-workflows）。
  summary.workflowsLedgerTarget = path.join(
    path.dirname(summary.manifestTarget),
    RUNTIME_WORKFLOWS_LEDGER_NAME,
  );
  summary.workflowUpdateDir = path.join(
    path.dirname(summary.manifestTarget),
    RUNTIME_WORKFLOWS_UPDATE_DIR_NAME,
  );
  summary.workflowBackupRoot = path.join(
    path.dirname(summary.manifestTarget),
    RUNTIME_WORKFLOWS_BACKUP_DIR_NAME,
  );

  // Why 源目录缺失只 warn：开发态/裁剪包可能没有；坏包由打包期布局闸拦。
  if (!fsImpl.existsSync(bundleRoot)) {
    summary.skippedReason = "source-missing";
    logger.warn(`未随包运行时清单目录，跳过首启复制：${bundleRoot}`);
    return summary;
  }

  const copyFileIfMissing = (sourceFile, targetFile, label) => {
    // 只用于注册表种子（P-474 明确「用户注册表存在时永远用户优先」）；工作流走
    // P-478 的 hash 记账决策，不再用「存在即跳过」。
    if (fsImpl.existsSync(targetFile)) {
      summary.skippedExisting.push(label);
      return;
    }
    try {
      fsImpl.copyFileSync(sourceFile, targetFile);
      summary.copied.push(label);
    } catch (error) {
      summary.failed.push({ label, message: String(error?.message ?? error) });
      logger.error(`复制运行时文件失败（不阻断启动）：${sourceFile} -> ${targetFile}`, error);
    }
  };

  const sha256File = (filePath) =>
    crypto.createHash("sha256").update(fsImpl.readFileSync(filePath)).digest("hex");

  /**
   * Why 临时文件＋rename：替换/写入不能留下半截目标。Windows 上 rename 覆盖已存在
   * 文件是原子的（MoveFileEx REPLACE_EXISTING），失败时目标仍是旧字节，备份可回退。
   */
  const writeFileViaSeedTemp = (sourceFile, targetFile) => {
    const temporaryFile = `${targetFile}${WORKFLOW_SEED_TEMP_SUFFIX}`;
    try {
      fsImpl.copyFileSync(sourceFile, temporaryFile);
      fsImpl.renameSync(temporaryFile, targetFile);
    } catch (error) {
      try {
        if (fsImpl.existsSync(temporaryFile)) {
          fsImpl.unlinkSync(temporaryFile);
        }
      } catch (cleanupError) {
        logger.error(`清理工作流临时文件失败：${temporaryFile}`, cleanupError);
      }
      throw error;
    }
  };

  const writeTextViaSeedTemp = (targetFile, text) => {
    const temporaryFile = `${targetFile}.tmp`;
    try {
      fsImpl.writeFileSync(temporaryFile, text, "utf8");
      fsImpl.renameSync(temporaryFile, targetFile);
    } catch (error) {
      try {
        if (fsImpl.existsSync(temporaryFile)) {
          fsImpl.unlinkSync(temporaryFile);
        }
      } catch (cleanupError) {
        logger.error(`清理台账临时文件失败：${temporaryFile}`, cleanupError);
      }
      throw error;
    }
  };

  /** 读 P-478 台账；坏 JSON/不可读都按「无台账」保守处理（宁可保留用户版）。 */
  const readWorkflowSeedLedger = () => {
    if (!fsImpl.existsSync(summary.workflowsLedgerTarget)) {
      return { ledger: null, text: null };
    }
    let text;
    try {
      text = fsImpl.readFileSync(summary.workflowsLedgerTarget, "utf8");
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_WORKFLOWS_LEDGER_NAME,
        message: `台账不可读：${String(error?.message ?? error)}`,
      });
      logger.error(
        `工作流 seed 台账不可读（按无台账保守处理，不覆盖用户文件）：` +
          `${summary.workflowsLedgerTarget}`,
        error,
      );
      return { ledger: null, text: null };
    }
    try {
      const parsed = JSON.parse(text);
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("不是对象");
      }
      return { ledger: parsed, text };
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_WORKFLOWS_LEDGER_NAME,
        message: `台账不是合法 JSON：${String(error?.message ?? error)}`,
      });
      logger.error(
        `工作流 seed 台账不是合法 JSON（按无台账保守处理，不覆盖用户文件）：` +
          `${summary.workflowsLedgerTarget}`,
        error,
      );
      return { ledger: null, text: null };
    }
  };

  const ensureWorkflowBackupDir = () => {
    if (summary.workflowBackupDir !== null) {
      return summary.workflowBackupDir;
    }
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    const versionTag =
      typeof bundleVersion === "string" && bundleVersion.trim() !== ""
        ? bundleVersion.trim().replace(/[^0-9A-Za-z._-]/g, "_")
        : "unknown-version";
    const directory = path.join(
      summary.workflowBackupRoot,
      `${versionTag}-${stamp}`,
    );
    fsImpl.mkdirSync(directory, { recursive: true });
    summary.workflowBackupDir = directory;
    return directory;
  };

  const backupExistingWorkflow = (name, targetFile) => {
    const backupPath = path.join(ensureWorkflowBackupDir(), name);
    fsImpl.copyFileSync(targetFile, backupPath);
    summary.workflowBackups.push({ name, path: backupPath });
    return backupPath;
  };

  const saveNewWorkflowDefault = (name, sourceFile) => {
    fsImpl.mkdirSync(summary.workflowUpdateDir, { recursive: true });
    const defaultFile = path.join(summary.workflowUpdateDir, name);
    writeFileViaSeedTemp(sourceFile, defaultFile);
    if (!summary.workflowsDefaultsSaved.includes(name)) {
      summary.workflowsDefaultsSaved.push(name);
    }
    logger.info(`随包工作流新默认已另存（用户版保留）：${defaultFile}`);
  };

  const trySaveNewWorkflowDefault = (name, sourceFile) => {
    try {
      saveNewWorkflowDefault(name, sourceFile);
    } catch (error) {
      summary.failed.push({
        label: name,
        message: `另存工作流新默认失败：${String(error?.message ?? error)}`,
      });
      logger.error(
        `另存工作流新默认失败：${sourceFile} -> ${summary.workflowUpdateDir}`,
        error,
      );
    }
  };

  const writeWorkflowSeedLedger = (files, previousText) => {
    const nextLedger = {
      schemaVersion: RUNTIME_WORKFLOWS_LEDGER_SCHEMA_VERSION,
      bundleVersion: typeof bundleVersion === "string" ? bundleVersion : null,
      files,
    };
    const text = `${JSON.stringify(nextLedger, null, 2)}\n`;
    if (previousText === text) {
      return;
    }
    try {
      fsImpl.mkdirSync(path.dirname(summary.workflowsLedgerTarget), {
        recursive: true,
      });
      writeTextViaSeedTemp(summary.workflowsLedgerTarget, text);
      summary.workflowsLedgerWritten = true;
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_WORKFLOWS_LEDGER_NAME,
        message: `写台账失败（下次启动按无台账保守处理）：${String(error?.message ?? error)}`,
      });
      logger.error(
        `写工作流 seed 台账失败（不阻断启动）：${summary.workflowsLedgerTarget}`,
        error,
      );
    }
  };

  /**
   * P-248：让指针与随包清单对齐 —— identity 不同则失效指针；同 identity 但
   * launchArgs 不同则原子同步参数（P-249 前装过、又同 identity 的老实例）。
   *
   * Why（现场）：`manager._is_installed` 只看 `backend/current.json` 可解析且
   * 指针目录里有 `.ready`，**不比清单 identity**。脏机上 seed 只换
   * `<dataDir>/comfyui/backend-bundle.json`，指针仍指 0.1.11；随后 start 拉起的
   * 还是 0.1.11（现场 exit 1，无 6006/18188）。
   *
   * 收场口径：
   *  - 指针缺失：正常（首启/上次已失效），不动 installer 的目录；
   *  - 指针 identity == 随包 identity：保留运行时；若 launchArgs 与清单不同，
   *    原子改写 current.json 的 launchArgs（version/buildId/directory 等原样），
   *    不重装（P-249 旧 flag 不能靠重装才自愈）；
   *  - 指针缺 launchArgs：按 [] 读（manager._read_current_pointer 同形；旧安装器
   *    可能没写这枚字段），不得判成坏指针而把旧 runtime 留在原地；
   *  - 指针 identity 不同（或新清单没有该 target）：删除指针 —— 管家判未安装，
   *    前端按新清单重装。只删指针这个安装元数据，**不碰历史版本目录/venv/日志**；
   *  - 指针坏 JSON/必填字段（version/target/buildId/directory）不全/删除或改写失败：
   *    明确记 failed + error，**目标文件不覆盖**（坏 JSON 管家本来就判
   *    `current-pointer-invalid` → 未安装）。
   */
  const reconcileCurrentPointer = (sourceManifest) => {
    const pointerPath = path.join(
      path.dirname(summary.manifestTarget),
      COMFYUI_BACKEND_DIR_NAME,
      RUNTIME_CURRENT_POINTER_NAME,
    );
    if (!fsImpl.existsSync(pointerPath)) {
      return;
    }

    let pointer;
    try {
      pointer = JSON.parse(fsImpl.readFileSync(pointerPath, "utf8"));
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_CURRENT_POINTER_NAME,
        message: `current.json 不可解析：${String(error?.message ?? error)}`,
      });
      logger.error(
        `版本指针不可解析（保留原文件，交运行时管家判未安装）：${pointerPath}`,
        error,
      );
      return;
    }

    // Why 按 manager._read_current_pointer 的必检项逐条校验：指针字段不合法时
    // 管家本来就会判 `current-pointer-invalid`（未安装）；seed 这时若擅自改写/
    // 删除，既掩盖现场又可能吞掉 installer 的半成品。只报 failed、目标文件不动。
    const pointerShapeProblem = (value) => {
      if (value === null || typeof value !== "object" || Array.isArray(value)) {
        return "不是对象";
      }
      for (const key of ["version", "target", "buildId", "directory"]) {
        if (typeof value[key] !== "string" || value[key].trim() === "") {
          return `缺 ${key} 或不是非空字符串`;
        }
      }
      if (
        value.directory === "." ||
        value.directory === ".." ||
        value.directory.includes("/") ||
        value.directory.includes("\\") ||
        value.directory.includes(":")
      ) {
        return `directory 不是裸目录名：${value.directory}`;
      }
      // 只有「字段缺失」按 [] 读（与 manager 的 raw.get("launchArgs", []) 同形）；
      // 显式 null/非数组仍是坏指针（manager 也判 current-pointer-invalid）。
      const launchArgs = value.launchArgs === undefined ? [] : value.launchArgs;
      if (
        !Array.isArray(launchArgs) ||
        !launchArgs.every((argument) => typeof argument === "string")
      ) {
        return "launchArgs 不是字符串数组";
      }
      return null;
    };
    const shapeProblem = pointerShapeProblem(pointer);
    if (shapeProblem !== null) {
      summary.failed.push({
        label: RUNTIME_CURRENT_POINTER_NAME,
        message: `current.json 字段不可用：${shapeProblem}（保留原文件）`,
      });
      logger.error(
        `版本指针字段不可用（保留原文件，交运行时管家判未安装）：` +
          `${pointerPath}；原因：${shapeProblem}`,
      );
      return;
    }

    const expectedBundle = sourceManifest?.targets?.[pointer.target]?.bundle;
    const identityMatches =
      expectedBundle !== null &&
      typeof expectedBundle === "object" &&
      pointer.version === expectedBundle.version &&
      pointer.buildId === expectedBundle.buildId;
    if (identityMatches) {
      // P-249：同 identity 的老实例可能还带 `--enable-manager`。manager 启动时
      // 直接读指针里的 launchArgs；不同步的话，旧 flag 永远不会自愈。
      const manifestLaunchArgs = expectedBundle.launchArgs;
      const manifestLaunchArgsUsable =
        manifestLaunchArgs === undefined ||
        (Array.isArray(manifestLaunchArgs) &&
          manifestLaunchArgs.every((argument) => typeof argument === "string"));
      if (!manifestLaunchArgsUsable) {
        logger.warn(
          `随包清单 launchArgs 非法（跳过指针同步，不在坏数据上改写）：${pointerPath}`,
        );
        return;
      }
      const targetLaunchArgs = manifestLaunchArgs ?? [];
      // Why 缺 launchArgs 按 []：manager._read_current_pointer 对缺字段默认 [],
      // seed 必须同形；否则一台 manager 认为「已装」的旧 runtime 会被判坏保留，
      // identity 不同也换不掉（P-248 在旧指针缺字段形状上的残余）。
      const pointerLaunchArgs =
        pointer.launchArgs === undefined ? [] : pointer.launchArgs;
      const launchArgsMatch =
        pointerLaunchArgs.length === targetLaunchArgs.length &&
        pointerLaunchArgs.every(
          (argument, index) => argument === targetLaunchArgs[index],
        );
      if (launchArgsMatch) {
        logger.info(
          `版本指针已是随包 identity 且 launchArgs 一致，保留：${pointerPath}`,
        );
        return;
      }

      const temporaryPointerPath = `${pointerPath}.tmp`;
      try {
        // Why 临时文件 + rename：原子替换。崩溃窗口里要么旧指针完整、要么新指针
        // 完整，不能留下半截 JSON（那会让 manager 判 invalid 而白重装）。
        fsImpl.writeFileSync(
          temporaryPointerPath,
          JSON.stringify({ ...pointer, launchArgs: [...targetLaunchArgs] }),
          "utf8",
        );
        fsImpl.renameSync(temporaryPointerPath, pointerPath);
      } catch (error) {
        try {
          if (fsImpl.existsSync(temporaryPointerPath)) {
            fsImpl.unlinkSync(temporaryPointerPath);
          }
        } catch (cleanupError) {
          logger.error(
            `清理版本指针临时文件失败：${temporaryPointerPath}`,
            cleanupError,
          );
        }
        summary.failed.push({
          label: RUNTIME_CURRENT_POINTER_NAME,
          message: `改写 current.json 的 launchArgs 失败：${
            String(error?.message ?? error)
          }`,
        });
        logger.error(
          `改写版本指针 launchArgs 失败（保留原指针）：${pointerPath}`,
          error,
        );
        return;
      }
      summary.pointerLaunchArgsRewritten = true;
      summary.pointerLaunchArgsFrom = [...pointerLaunchArgs];
      logger.info(
        `版本指针 launchArgs 已同步为清单值：` +
          `${JSON.stringify(summary.pointerLaunchArgsFrom)} → ` +
          `${JSON.stringify(targetLaunchArgs)}（指针：${pointerPath}）`,
      );
      return;
    }

    try {
      fsImpl.unlinkSync(pointerPath);
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_CURRENT_POINTER_NAME,
        message: `删除过期 current.json 失败：${String(error?.message ?? error)}`,
      });
      logger.error(
        `删除过期版本指针失败（旧 runtime 仍可能被启动）：${pointerPath}`,
        error,
      );
      return;
    }
    summary.pointerInvalidated = true;
    summary.pointerInvalidatedFrom = `${pointer.version}/${pointer.buildId}`;
    logger.warn(
      `旧 runtime 指针已失效：${summary.pointerInvalidatedFrom} → ` +
        `${expectedBundle?.version ?? "?"}/${expectedBundle?.buildId ?? "?"}；` +
        `运行时管家将判未安装并按新清单重装（指针：${pointerPath}）`,
    );
  };

  const copyManifest = () => {
    const manifestSource = path.join(bundleRoot, RUNTIME_BUNDLE_MANIFEST_NAME);
    if (!fsImpl.existsSync(manifestSource)) {
      summary.failed.push({ label: RUNTIME_BUNDLE_MANIFEST_NAME, message: "missing-in-bundle" });
      logger.error(`随包 runtime-bundle 缺清单：${manifestSource}`);
      return;
    }
    let manifestText;
    let manifestJson;
    try {
      manifestText = fsImpl.readFileSync(manifestSource, "utf8");
      manifestJson = JSON.parse(manifestText);
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_BUNDLE_MANIFEST_NAME,
        message: `清单不是合法 JSON：${String(error?.message ?? error)}`,
      });
      logger.error(`随包运行时清单不是合法 JSON（不静默复制）：${manifestSource}`, error);
      return;
    }

    // Why 以 tar 是否存在决定 CDN/本地模式：正常包只有清单（CDN 下载）；内部候选
    // 额外随包一个 backend tar，首启必须把 URLs 改成该 tar 的 file:// 绝对路径，
    // 否则安装仍会去外网。pathToFileURL 负责空格/中文的百分号编码。
    let localArchives = [];
    try {
      localArchives = fsImpl
        .readdirSync(bundleRoot, { withFileTypes: true })
        .map((entry) =>
          typeof entry === "string"
            ? { name: entry, isFile: () => true }
            : entry,
        )
        .filter((entry) => entry.isFile() && entry.name.endsWith(".tar.gz"))
        .map((entry) => entry.name);
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_BUNDLE_MANIFEST_NAME,
        message: `读随包 tar 目录失败：${String(error?.message ?? error)}`,
      });
      logger.error(`读随包 runtime-bundle 目录失败（不静默复制）：${bundleRoot}`, error);
      return;
    }

    const urlsUseFileScheme = (manifest) => {
      for (const entry of Object.values(manifest?.targets ?? {})) {
        const urls = entry?.bundle?.urls;
        if (urls === null || typeof urls !== "object") {
          continue;
        }
        for (const value of Object.values(urls)) {
          if (typeof value === "string" && value.startsWith("file://")) {
            return true;
          }
        }
      }
      return false;
    };

    let matchedArchive = null;
    let matchedTargetKey = null;
    if (localArchives.length > 0) {
      for (const [targetKey, entry] of Object.entries(manifestJson?.targets ?? {})) {
        const bundle = entry?.bundle;
        if (bundle === null || typeof bundle !== "object") {
          continue;
        }
        if (typeof bundle.file !== "string" || !localArchives.includes(bundle.file)) {
          continue;
        }
        const archivePath = path.join(bundleRoot, bundle.file);
        const fileUrl = pathToFileURL(archivePath).href;
        const existingUrls =
          bundle.urls !== null && typeof bundle.urls === "object" ? bundle.urls : {};
        bundle.urls = { ...existingUrls, domestic: fileUrl, overseas: fileUrl };
        matchedArchive = archivePath;
        matchedTargetKey = targetKey;
        summary.localArchive = archivePath;
      }
      if (matchedArchive === null) {
        summary.failed.push({
          label: RUNTIME_BUNDLE_MANIFEST_NAME,
          message: "随包目录存在 tar，但清单没有引用（未匹配）",
        });
        logger.error(
          `随包 runtime-bundle 有 tar 但清单未引用（不静默复制）：${manifestSource}`,
        );
        return;
      }
    } else if (urlsUseFileScheme(manifestJson)) {
      // 清单已是本地 file:// 但 tar 不在：明确失败，别把指向空气的清单 seed 出去。
      summary.failed.push({
        label: RUNTIME_BUNDLE_MANIFEST_NAME,
        message: "清单指向本地 tar，但随包目录里找不到（缺 tar）",
      });
      logger.error(
        `随包运行时清单指向本地 tar，但随包目录缺 tar（不静默复制）：${manifestSource}`,
      );
      return;
    }

    const bundleIdentity = (manifest, targetKey) => {
      const bundle = manifest?.targets?.[targetKey]?.bundle;
      if (bundle === null || typeof bundle !== "object") {
        return null;
      }
      return { version: bundle.version, buildId: bundle.buildId, sha256: bundle.sha256 };
    };
    const sameBundleIdentity = (left, right) =>
      Boolean(
        left &&
          right &&
          left.version === right.version &&
          left.buildId === right.buildId &&
          left.sha256 === right.sha256,
      );
    const rewrittenText =
      matchedArchive === null
        ? manifestText
        : `${JSON.stringify(manifestJson, null, 2)}\n`;

    // Why 精确比对两条 URL 到本机资源路径：同 identity 只说明 tar 内容一致；
    // 目标清单若仍指向 CDN（或构建机 file://），安装仍会出网/指向不存在的路径。
    const targetUsesMatchedArchive = (targetManifest) => {
      const urls = targetManifest?.targets?.[matchedTargetKey]?.bundle?.urls;
      if (urls === null || typeof urls !== "object") {
        return false;
      }
      const expectedUrl = pathToFileURL(matchedArchive).href;
      return urls.domestic === expectedUrl && urls.overseas === expectedUrl;
    };

    // 目标清单与随包清单的 identity 关系：
    //  - "same"：可比的 version/buildId/sha256 全等（无需升级）；
    //  - "different"：至少一个可比 target 不等，必须替换；
    //  - "unknown"：没有可比 target（用户手改/异构清单），保留目标不覆盖。
    // Why 无 tar 时也要比：旧 CDN 清单不能因"没有本地 tar"就永远跳过，否则升级用户
    // 会继续按旧 identity 下载旧运行时。
    const identityRelation = (targetManifest) => {
      if (matchedArchive !== null) {
        const sourceIdentity = bundleIdentity(manifestJson, matchedTargetKey);
        const targetIdentity = bundleIdentity(targetManifest, matchedTargetKey);
        return sameBundleIdentity(sourceIdentity, targetIdentity) ? "same" : "different";
      }
      let comparedTargetCount = 0;
      for (const targetKey of Object.keys(manifestJson?.targets ?? {})) {
        const sourceIdentity = bundleIdentity(manifestJson, targetKey);
        if (sourceIdentity === null) {
          continue;
        }
        const targetIdentity = bundleIdentity(targetManifest, targetKey);
        if (targetIdentity === null) {
          continue;
        }
        comparedTargetCount += 1;
        if (!sameBundleIdentity(sourceIdentity, targetIdentity)) {
          return "different";
        }
      }
      return comparedTargetCount > 0 ? "same" : "unknown";
    };

    const describeIdentity = (manifest) => {
      const identity =
        matchedTargetKey === null
          ? { version: manifest?.version, buildId: manifest?.buildId }
          : bundleIdentity(manifest, matchedTargetKey);
      return `${identity?.version ?? "?"}/${identity?.buildId ?? "?"}`;
    };

    try {
      fsImpl.mkdirSync(path.dirname(summary.manifestTarget), { recursive: true });
      if (fsImpl.existsSync(summary.manifestTarget)) {
        // 升级路径：目标 dataDir 里可能是旧 CDN 清单（0.1.11/0.34.1）。有随包 tar 时
        // 换成指向本地 tar 的清单；无 tar 时同样按 identity 换成新 CDN 清单。
        let targetManifest = null;
        try {
          targetManifest = JSON.parse(
            fsImpl.readFileSync(summary.manifestTarget, "utf8"),
          );
        } catch (error) {
          logger.warn(`目标运行时清单不可解析，按替换处理：${summary.manifestTarget}`);
        }
        const relation =
          targetManifest === null ? "different" : identityRelation(targetManifest);
        // 同 identity 仍要确认 URL 已指向本机 tar；仍是 CDN 就必须改写，
        // 否则"同 identity 直接 skip"会让安装继续走外网。
        const urlsAlreadyLocal =
          matchedArchive === null || targetUsesMatchedArchive(targetManifest);
        if (relation === "same" && urlsAlreadyLocal) {
          summary.skippedExisting.push(RUNTIME_BUNDLE_MANIFEST_NAME);
          // Why 清单没换也要核指针：上次升级可能停在「清单已换、指针未失效」
          // 中间（崩溃/历史版本逻辑），下次启动必须把这事收干净。
          reconcileCurrentPointer(manifestJson);
          return;
        }
        if (relation === "unknown") {
          // 没有可比 identity：无法证明是旧运行时清单，按用户文件保留。
          // Why 这里刻意**不** reconcile 指针（P-248 复核钉住）：unknown = 目标清单
          // 是用户手改/异构，seed 没替换它，也就没有「随包 identity 才是真相」的
          // 依据；此时删指针会误杀用户自己装好的 runtime。只有「我们写入了清单」
          // 或「已确证与随包同 identity」的路径才允许动指针。
          summary.skippedExisting.push(RUNTIME_BUNDLE_MANIFEST_NAME);
          return;
        }
        fsImpl.writeFileSync(summary.manifestTarget, rewrittenText, "utf8");
        summary.copied.push(RUNTIME_BUNDLE_MANIFEST_NAME);
        if (relation === "different") {
          summary.manifestReplaced = true;
        }
        summary.manifestRewritten = matchedArchive !== null;
        if (relation === "same") {
          logger.info(
            `运行时清单 URL 改写为随包 tar：${summary.manifestTarget}（identity 相同）`,
          );
        } else {
          logger.info(
            `运行时清单升级替换：${summary.manifestTarget}（旧 ` +
              `${describeIdentity(targetManifest)} → ${describeIdentity(manifestJson)}）`,
          );
        }
        reconcileCurrentPointer(manifestJson);
        return;
      }
      fsImpl.writeFileSync(summary.manifestTarget, rewrittenText, "utf8");
      summary.copied.push(RUNTIME_BUNDLE_MANIFEST_NAME);
      summary.manifestRewritten = matchedArchive !== null;
      // Why 首次落清单也核指针：manifest 被用户删过、installer 指针还在的脏机，
      // 不能因为「清单文件不存在」就跳过让旧 runtime 退场。
      reconcileCurrentPointer(manifestJson);
    } catch (error) {
      summary.failed.push({
        label: RUNTIME_BUNDLE_MANIFEST_NAME,
        message: String(error?.message ?? error),
      });
      logger.error(`准备运行时清单目录失败（不阻断启动）：${summary.manifestTarget}`, error);
    }
  };

  const copyWorkflows = () => {
    const workflowsSource = path.join(bundleRoot, COMFYUI_WORKFLOWS_DIR_NAME);
    if (!fsImpl.existsSync(workflowsSource)) {
      summary.failed.push({ label: COMFYUI_WORKFLOWS_DIR_NAME, message: "missing-in-bundle" });
      logger.error(`随包 runtime-bundle 缺工作流目录：${workflowsSource}`);
      return;
    }
    try {
      fsImpl.mkdirSync(summary.workflowsTarget, { recursive: true });
      const entries = fsImpl.readdirSync(workflowsSource, { withFileTypes: true });
      // Why 只认文件、不递归：工作流库是扁平目录（<id>.json ＋ <id>.manifest.json）。
      // Why 逐件同步读写：工作流只有十几对文件，Node 没有批量 hash/拷贝 API；
      // 这点启动旁路 I/O 远小于后端拉起时间，不构成瓶颈。
      const sourceFiles = [];
      for (const entry of entries) {
        const name = typeof entry === "string" ? entry : entry.name;
        const isFile = typeof entry === "string" ? true : entry.isFile();
        if (!isFile) {
          continue;
        }
        const filePath = path.join(workflowsSource, name);
        try {
          sourceFiles.push({ name, filePath, sha256: sha256File(filePath) });
        } catch (error) {
          summary.failed.push({
            label: name,
            message: `随包工作流不可读：${String(error?.message ?? error)}`,
          });
          logger.error(`随包工作流不可读（跳过该件）：${filePath}`, error);
        }
      }
      sourceFiles.sort((left, right) => left.name.localeCompare(right.name));

      const { ledger, text: ledgerText } = readWorkflowSeedLedger();
      const ledgerFiles = normalizeWorkflowSeedLedgerFiles(ledger);
      const targetFiles = sourceFiles.map((file) => {
        const targetFile = path.join(summary.workflowsTarget, file.name);
        const updateFileExists = fsImpl.existsSync(
          path.join(summary.workflowUpdateDir, file.name),
        );
        if (!fsImpl.existsSync(targetFile)) {
          return {
            name: file.name,
            exists: false,
            sha256: null,
            readError: null,
            updateFileExists,
          };
        }
        let targetSha256 = null;
        let readError = null;
        try {
          targetSha256 = sha256File(targetFile);
        } catch (error) {
          readError = String(error?.message ?? error);
          summary.failed.push({
            label: file.name,
            message: `目标工作流不可读：${readError}`,
          });
          logger.error(
            `目标工作流不可读（保留原文件、另存新默认）：${targetFile}`,
            error,
          );
        }
        return {
          name: file.name,
          exists: true,
          sha256: targetSha256,
          readError,
          updateFileExists,
        };
      });

      const decisions = planWorkflowSeedDecisions({
        sourceFiles,
        targetFiles,
        ledger,
        forceRefresh,
      });
      const sourceByName = new Map(sourceFiles.map((file) => [file.name, file]));
      const nextLedgerFiles = { ...ledgerFiles };

      for (const decision of decisions) {
        const sourceFile = sourceByName.get(decision.name);
        const targetFile = path.join(summary.workflowsTarget, decision.name);

        if (decision.action === WORKFLOW_SEED_ACTION.COPY) {
          try {
            writeFileViaSeedTemp(sourceFile.filePath, targetFile);
            summary.copied.push(decision.name);
            nextLedgerFiles[decision.name] = decision.ledgerEntry;
          } catch (error) {
            summary.failed.push({
              label: decision.name,
              message: String(error?.message ?? error),
            });
            logger.error(
              `复制运行时文件失败（不阻断启动）：${sourceFile.filePath} -> ${targetFile}`,
              error,
            );
          }
          continue;
        }

        if (decision.action === WORKFLOW_SEED_ACTION.UNCHANGED) {
          summary.skippedExisting.push(decision.name);
          nextLedgerFiles[decision.name] = decision.ledgerEntry;
          continue;
        }

        if (decision.action === WORKFLOW_SEED_ACTION.KEEP_USER) {
          summary.skippedExisting.push(decision.name);
          if (decision.reason === WORKFLOW_SEED_REASON.USER_MODIFIED) {
            summary.workflowsKeptUserModified.push(decision.name);
          }
          if (decision.backupRequired) {
            try {
              backupExistingWorkflow(decision.name, targetFile);
            } catch (error) {
              // Why 备份失败不阻断另存：用户版仍在原地，先保证新默认可见。
              summary.failed.push({
                label: decision.name,
                message: `备份用户工作流失败：${String(error?.message ?? error)}`,
              });
              logger.error(
                `备份用户工作流失败（用户版仍在原地，继续另存新默认）：${targetFile}`,
                error,
              );
            }
          }
          if (decision.saveNewDefault) {
            trySaveNewWorkflowDefault(decision.name, sourceFile.filePath);
          }
          nextLedgerFiles[decision.name] = decision.ledgerEntry;
          continue;
        }

        if (decision.action === WORKFLOW_SEED_ACTION.REPLACE) {
          let backupPath = null;
          try {
            backupPath = backupExistingWorkflow(decision.name, targetFile);
          } catch (error) {
            // Why 备份失败就停在原地：没有可回退副本时绝不替换（P-478 口径）。
            summary.failed.push({
              label: decision.name,
              message: `备份工作流失败（目标未覆盖）：${String(error?.message ?? error)}`,
            });
            logger.error(
              `备份工作流失败（目标未覆盖、未替换）：${targetFile}`,
              error,
            );
            trySaveNewWorkflowDefault(decision.name, sourceFile.filePath);
            continue;
          }
          try {
            writeFileViaSeedTemp(sourceFile.filePath, targetFile);
            summary.workflowsReplaced.push(decision.name);
            nextLedgerFiles[decision.name] = decision.ledgerEntry;
            logger.info(
              `随包工作流升级替换：${decision.name}（备份：${backupPath}）`,
            );
          } catch (error) {
            // Why 不更新台账：替换没发生，不能让台账谎报「已 seed 新内容」，
            // 否则下次启动会把旧目标误判成用户改过。
            summary.failed.push({
              label: decision.name,
              message: `替换随包工作流失败（目标未覆盖；备份：${backupPath}）：` +
                `${String(error?.message ?? error)}`,
            });
            logger.error(
              `替换随包工作流失败（目标未覆盖；备份：${backupPath}）：` +
                `${targetFile}`,
              error,
            );
            trySaveNewWorkflowDefault(decision.name, sourceFile.filePath);
          }
        }
      }

      if (summary.workflowsKeptUserModified.length > 0) {
        logger.warn(
          `随包工作流有 ${summary.workflowsKeptUserModified.length} 件未自动覆盖` +
            `（用户改过，或历史版本无 hash 台账、无法证明未改）；新默认在 ` +
            `${summary.workflowUpdateDir}。手动刷新：退出应用后把该目录文件复制到 ` +
            `${summary.workflowsTarget}（或设 ${WORKFLOW_SEED_FORCE_REFRESH_ENV}=1 ` +
            `重启一次，覆盖前会先备份到 ${summary.workflowBackupRoot}）。`,
        );
      }

      writeWorkflowSeedLedger(nextLedgerFiles, ledgerText);
    } catch (error) {
      summary.failed.push({
        label: COMFYUI_WORKFLOWS_DIR_NAME,
        message: String(error?.message ?? error),
      });
      logger.error(`准备工作流目录失败（不阻断启动）：${summary.workflowsTarget}`, error);
    }
  };

  const copyRegistrySeed = () => {
    const registrySource = path.join(bundleRoot, WORKFLOW_REGISTRY_SOURCE_NAME);
    if (!fsImpl.existsSync(registrySource)) {
      // Why 只 warn、不 failed：旧包/裁剪包可能没有注册表；缺它不是启动失败。
      // 后端会回落纯扫描（P-474 的可接受退化），坏包由打包期布局闸拦。
      logger.warn(`随包 runtime-bundle 缺工作流注册表，跳过首启复制：${registrySource}`);
      return;
    }
    try {
      fsImpl.mkdirSync(path.dirname(summary.registrySeedTarget), { recursive: true });
      copyFileIfMissing(
        registrySource,
        summary.registrySeedTarget,
        WORKFLOW_REGISTRY_SEED_NAME,
      );
    } catch (error) {
      summary.failed.push({
        label: WORKFLOW_REGISTRY_SEED_NAME,
        message: String(error?.message ?? error),
      });
      logger.error(
        `准备工作流注册表种子目录失败（不阻断启动）：${summary.registrySeedTarget}`,
        error,
      );
    }
  };

  copyManifest();
  copyWorkflows();
  copyRegistrySeed();
  logger.info(
    `运行时清单/工作流首启复制：复制 ${summary.copied.length}，已存在跳过 ` +
      `${summary.skippedExisting.length}，替换 ${summary.workflowsReplaced.length}，` +
      `用户改过保留 ${summary.workflowsKeptUserModified.length}，新默认另存 ` +
      `${summary.workflowsDefaultsSaved.length}，备份 ${summary.workflowBackups.length}，` +
      `失败 ${summary.failed.length}；清单=${summary.manifestTarget}；` +
      `工作流=${summary.workflowsTarget}；台账=${summary.workflowsLedgerTarget}；` +
      `注册表种子=${summary.registrySeedTarget}` +
      (summary.manifestRewritten
        ? `；已改写为随包 tar：${summary.localArchive}`
        : ""),
  );
  return summary;
}

// ---------- 生产页面协议（stardust:// 保留为错误/离线通道） ----------

/**
 * Why：web/dist 由 Vite 以默认 base（/assets/... 绝对路径）构建，直接用 file:// 打开时
 * 绝对路径会解析到盘符根目录，页面必然白屏。这里注册私有协议 stardust://local，
 * 把根相对路径映射回 web/dist。
 *
 * ★ R1 起生产主路径改为加载后端地址 `http://127.0.0.1:<port>/`（后端 install_web_serving
 *   已伺服 web/dist 并剥 `/canvas-api`）；本协议只在错误/离线兜底时还可能被用到。
 */
const APP_SCHEME_PRIVILEGES = [
  {
    scheme: APP_SCHEME,
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
];

function buildAppEntryUrl() {
  return `${APP_SCHEME}://${APP_HOST}/${INDEX_FILE_NAME}`;
}

function resolveRequestedFilePath(requestUrl, webDistDir) {
  const pathname = requestUrl.pathname === "/" ? `/${INDEX_FILE_NAME}` : requestUrl.pathname;
  let decodedPathname;
  try {
    decodedPathname = decodeURIComponent(pathname);
  } catch {
    return null;
  }
  const resolvedPath = path.normalize(path.join(webDistDir, decodedPathname));
  const relativeToRoot = path.relative(webDistDir, resolvedPath);
  const isInsideRoot =
    relativeToRoot === "" ||
    (!relativeToRoot.startsWith("..") && !path.isAbsolute(relativeToRoot));
  return isInsideRoot ? resolvedPath : null;
}

async function handleWebDistRequest(request, { webDistDir, electronNet, logger }) {
  let requestUrl;
  try {
    requestUrl = new URL(request.url);
  } catch (error) {
    logger.error(`无法解析请求 URL：${request.url}`, error);
    return new Response("Bad Request", { status: 400 });
  }

  if (requestUrl.host !== APP_HOST) {
    logger.error(`拒绝未知主机请求：host=${requestUrl.host}`);
    return new Response("Not Found", { status: 404 });
  }

  const resolvedPath = resolveRequestedFilePath(requestUrl, webDistDir);
  if (resolvedPath === null) {
    // Why：路径穿越必须显式拒绝并留日志，不能静默把 dist 外的文件交出去。
    logger.error(`拒绝越界路径请求：${requestUrl.pathname}`);
    return new Response("Forbidden", { status: 403 });
  }

  if (!fs.existsSync(resolvedPath)) {
    logger.error(`生产资源不存在：${resolvedPath}`);
    return new Response(`Not Found: ${path.basename(resolvedPath)}`, {
      status: 404,
      headers: { "content-type": "text/plain; charset=utf-8" },
    });
  }

  return electronNet.fetch(pathToFileURL(resolvedPath).toString());
}

// ---------- 错误页（不白屏） ----------

function escapeHtml(text) {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function buildErrorPageHtml({ heading, reason, hint }) {
  const escapedReason = escapeHtml(reason);
  const escapedTitle = escapeHtml(APP_TITLE);
  const escapedHeading = escapeHtml(heading);
  const escapedHint = hint === undefined || hint === null ? "" : `<p>${escapeHtml(hint)}</p>`;
  return `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>${escapedTitle} · 启动失败</title>
  <style>
    body { margin: 0; min-height: 100vh; display: grid; place-items: center;
           background: ${WINDOW_BACKGROUND_COLOR}; color: #f5f5f5;
           font-family: "Segoe UI", "Microsoft YaHei", sans-serif; }
    main { max-width: 760px; padding: 40px; }
    h1 { margin: 0 0 16px; font-size: 22px; }
    p { margin: 0 0 12px; line-height: 1.7; color: #c8c8c8; word-break: break-all;
        white-space: pre-wrap; }
    pre { margin: 0 0 12px; padding: 12px; max-height: 240px; overflow: auto;
          background: #1d1d1d; color: #ffb86b; font-size: 12px; line-height: 1.5;
          white-space: pre-wrap; word-break: break-all; }
    code { color: #ffb86b; }
  </style>
</head>
<body>
  <main>
    <h1>${escapedHeading}</h1>
    <p>${escapedReason}</p>
    ${escapedHint}
  </main>
</body>
</html>`;
}

function buildErrorPageUrl(html) {
  return `${ERROR_PAGE_URL_PREFIX}${encodeURIComponent(html)}`;
}

/** 把 `key: value` 明细拼成多行文本；HTML 转义在页面上统一做。 */
function formatDetails(details) {
  return details
    .filter(([, value]) => value !== undefined && value !== null && String(value).trim() !== "")
    .map(([key, value]) => `${key}：${value}`)
    .join("\n");
}

function redactSecret(text, secret) {
  if (typeof secret !== "string" || secret === "") {
    return text;
  }
  return text.split(secret).join(SECRET_REDACTION_TEXT);
}

function truncateText(text, maxChars) {
  if (text.length <= maxChars) {
    return text;
  }
  return `…（仅显示最后 ${maxChars} 字）\n${text.slice(-maxChars)}`;
}

/**
 * 失败种类 → 中文人话。
 *
 * 五类失败的人话逐条固定（缺 exe／端口耗尽／spawn 失败／工作区被占／就绪超时／
 * 后端意外退出）；stderr 尾巴只附在「后端自己说话了」的几类上，且限长、脱敏。
 */
function buildBackendFailureMessage(failure, context, options = {}) {
  const nonce = options.nonce ?? "";
  // ★ 错误页与日志会带出这些字段——**所有自由文本先过 redactSecret**。
  // 已知泄漏点：timeout 的 `lastProbeDetail` 曾可能含本次注入的 nonce（旧文案
  // "期望 <nonce>"）。backend.js 的 probeOnce 已不再产出期望值，这里再做一层兜底，
  // 保证任何来源的 failure 文本都不会把 nonce 送上屏。
  const exeCandidates = (Array.isArray(context?.exeCandidates) ? context.exeCandidates : []).map(
    (candidate) => redactSecret(String(candidate), nonce),
  );
  const workspaceDir = redactSecret(String(context?.workspaceDir ?? "（未知工作区）"), nonce);
  const logDir = redactSecret(String(context?.logDir ?? "（未知日志目录）"), nonce);
  const failureMessage = redactSecret(String(failure?.message ?? ""), nonce);
  const lastProbeDetail = redactSecret(String(failure?.lastProbeDetail ?? ""), nonce);

  const stderrTail = redactSecret(
    truncateText(String(failure?.stderrTail ?? ""), STDERR_TAIL_IN_MESSAGE_MAX_CHARS),
    nonce,
  );

  const rows = [];
  let headline;
  switch (failure?.kind) {
    case "exe-missing":
      headline = "找不到后端程序（canvas-gateway.exe），画布服务无法启动。";
      rows.push([
        "已查找",
        exeCandidates.length > 0 ? `\n  - ${exeCandidates.join("\n  - ")}` : "（没有候选路径）",
      ]);
      rows.push(["处理", "请重新安装 Stardust；开发机请先在 packaging 目录运行 build_backend.ps1。"]);
      break;
    case "port-exhausted":
      headline = `找不到可用端口（从 ${BACKEND_DEFAULT_PORT} 起连续尝试 ${context?.portSearchMaxTries ?? PORT_SEARCH_MAX_TRIES} 个都不可用）。`;
      rows.push(["处理", "请关闭占用这些端口的程序，或重启电脑后重试。"]);
      break;
    case "spawn-error":
      headline = "后端程序启动失败。";
      rows.push(["原因", failureMessage]);
      break;
    case "workspace-busy":
      headline = "工作区已被另一个程序占用（后端退出码 3）。";
      rows.push(["工作区", workspaceDir]);
      rows.push(["处理", "请先关闭另一个「Stardust」窗口；如果它刚退出，等几秒再试。"]);
      break;
    case "timeout": {
      const timeoutMs = context?.readinessTimeoutMs ?? READY_TOTAL_TIMEOUT_MS;
      const timeoutText = timeoutMs % 1000 === 0 ? `${timeoutMs / 1000} 秒` : `${timeoutMs} 毫秒`;
      headline = `后端启动超时（${timeoutText}内没有通过健康检查）。`;
      rows.push(["最后探测", lastProbeDetail]);
      break;
    }
    case "exited-before-ready":
      headline = "后端在就绪前退出（退出码 0）。";
      break;
    case "unexpected-exit":
      headline =
        failure.code === 0 || failure.code === undefined
          ? "后端意外退出。"
          : `后端意外退出（退出码 ${failure.code}）。`;
      break;
    default:
      headline = "后端启动失败。";
      rows.push(["原因", failureMessage !== "" ? failureMessage : String(failure?.kind ?? "未知")]);
      break;
  }
  if (stderrTail.trim() !== "") {
    rows.push(["后端错误输出（末尾）", `\n${stderrTail}`]);
  }
  rows.push(["日志", logDir]);

  const details = formatDetails(rows);
  return details === "" ? headline : `${headline}\n\n${details}`;
}

async function showErrorPage(window, { heading, reason, hint }, logger) {
  // Why：错误页自身加载失败时 did-fail-load 会再次触发，必须熔断，避免无限重载。
  if (window.webContents.getURL().startsWith(ERROR_PAGE_URL_PREFIX)) {
    logger.error(`错误页已显示，跳过重复加载：${reason}`);
    return;
  }
  logger.error(`进入错误页：${reason.split("\n")[0]}`);
  const html = buildErrorPageHtml({ heading, reason, hint });
  await window.webContents.loadURL(buildErrorPageUrl(html));
}

async function handleLoadFailure(state, window, reason) {
  if (state.hasHandledLoadFailure) {
    state.logger.info(`本次加载失败已处理，忽略重复触发：${reason.split("\n")[0]}`);
    return;
  }
  state.hasHandledLoadFailure = true;
  await showErrorPage(
    window,
    {
      heading: ERROR_PAGE_HEADING,
      reason,
      hint: "请确认页面地址可访问；开发模式请确认 Vite 开发服务器已启动。",
    },
    state.logger,
  );
}

async function showBackendFailurePage(state, failure) {
  state.failureShown = true;
  const message = buildBackendFailureMessage(failure, state.context, {
    nonce: state.backend?.nonce,
  });
  state.logger.error(`后端启动失败（${failure.kind}）：${message.split("\n")[0]}`);
  if (state.mainWindow === null || state.mainWindow.isDestroyed()) {
    return;
  }
  await showErrorPage(
    state.mainWindow,
    {
      heading: BACKEND_ERROR_PAGE_HEADING,
      reason: message,
      hint: BACKEND_ERROR_PAGE_HINT,
    },
    state.logger,
  );
}

// ---------- 路径点选（P-140b） ----------

/**
 * 取并校验对话框的宿主窗口。
 *
 * Why 失败要抛而不是回 null：`null` 已被「用户主动取消」占用（取消是正常结果，页面
 * 不报错）；把「发送方不对／窗口没了」也塞进 null，页面会把故障当成取消——0.2.0
 * 真机「点了没反应且无提示」就是这类静默路径。失败必须有可见去路。
 */
function requireDialogOwner(event, getMainWindow, logger, failureMessage, logMessage) {
  const mainWindow = typeof getMainWindow === "function" ? getMainWindow() : null;
  if (
    mainWindow === null ||
    mainWindow === undefined ||
    mainWindow.isDestroyed() ||
    event.sender !== mainWindow.webContents
  ) {
    logger?.error(logMessage);
    throw new Error(failureMessage);
  }
  return mainWindow;
}

/** 两位补零（导出归档默认文件名的日期段）。 */
function padTwoDigits(value) {
  return String(value).padStart(2, "0");
}

/** 保存框的默认文件名：`Stardust-项目归档-YYYYMMDD-HHmmss.zip`。 */
function buildDefaultArchiveFileName(now = new Date()) {
  const stamp =
    `${now.getFullYear()}${padTwoDigits(now.getMonth() + 1)}${padTwoDigits(now.getDate())}` +
    `-${padTwoDigits(now.getHours())}${padTwoDigits(now.getMinutes())}${padTwoDigits(now.getSeconds())}`;
  return `${ARCHIVE_SAVE_FILE_SUGGESTED_PREFIX}${stamp}.${ARCHIVE_SAVE_FILE_EXTENSION}`;
}

/** 收敛保存框回执：非空字符串且以 .zip 结尾；没写扩展名就补上。空/非串 → null。 */
function ensureArchiveSavePath(candidate) {
  if (typeof candidate !== "string") return null;
  const trimmed = candidate.trim();
  if (trimmed === "") return null;
  return trimmed.toLowerCase().endsWith(`.${ARCHIVE_SAVE_FILE_EXTENSION}`)
    ? trimmed
    : `${trimmed}.${ARCHIVE_SAVE_FILE_EXTENSION}`;
}

/**
 * 注册目录点选 IPC：renderer 只发「请开对话框」，**不传任何参数**。
 *
 * Why 放主进程：系统目录对话框是主进程能力；renderer 拿到的只有用户亲手选中的
 * 那一条绝对路径。不允许 renderer 指定初始目录、过滤器或命令，也不把任意路径
 * 从 renderer 交给主进程——IPC 面因此只有「开框」一件事。
 *
 * Why 把 mainWindow 作为父窗口传给 `showOpenDialog`：0.2.0 真机「解包到点击没反应」
 * 的一个真实边界是无父窗口的对话框可能落在主窗口后面。带父窗口＝系统级模态，
 * 框一定在主窗口前面。
 *
 * 返回 false 的两种情形（缺 ipcMain/dialog、频道重复注册）只记日志：目录点选是
 * 增强入口，缺了它页面仍保留既有原生 input 回退，不能连累整个壳启动。
 */
function registerPathPickIpc(electronModule, logger, getMainWindow) {
  const ipcMain = electronModule?.ipcMain;
  const dialog = electronModule?.dialog;
  if (ipcMain === undefined || dialog === undefined) {
    logger?.warn("Electron 主进程缺少 ipcMain/dialog：目录点选桥未注册（页面回退到原生 input）");
    return false;
  }
  try {
    ipcMain.handle(PICK_DIRECTORY_CHANNEL, async (event) => {
      // Why 校验发送方：目录对话框只服务主窗口；别的 webContents（将来若有）不许借它
      // 把「用户亲手选的路径」之类系统能力当成通用接口。
      const mainWindow = requireDialogOwner(
        event,
        getMainWindow,
        logger,
        PICK_DIRECTORY_FAILED_MESSAGE,
        "拒绝非主窗口发起的目录点选请求",
      );
      let result;
      try {
        result = await dialog.showOpenDialog(mainWindow, {
          title: "选择文件夹",
          properties: ["openDirectory"],
        });
      } catch (error) {
        logger?.error("打开目录选择对话框失败", error);
        // Why 抛而不是回 null：null 已被「用户取消」占用（取消是正常结果，页面不报错）；
        // 失败必须让 renderer 走 catch 显示可见提示，不能和取消一样静默。
        throw new Error(PICK_DIRECTORY_FAILED_MESSAGE);
      }
      if (result?.canceled === true) {
        return null;
      }
      const filePaths = Array.isArray(result?.filePaths) ? result.filePaths : [];
      const selected = filePaths[0];
      if (typeof selected !== "string" || selected.trim() === "") {
        logger?.error("目录选择对话框未返回路径（且未标记取消）");
        throw new Error(PICK_DIRECTORY_FAILED_MESSAGE);
      }
      return selected;
    });
    return true;
  } catch (error) {
    // 频道已被注册（同一进程重复调用）时 handle 会抛；不让它打断启动。
    logger?.error("注册目录点选 IPC 失败", error);
    return false;
  }
}

/**
 * 注册「导出归档保存到哪」的保存对话框 IPC（P-140b）——与目录点选分开一条频道：
 * 目录框选的是**已存在的目录**，保存框选的是**要新建的 .zip 文件**；0.2.0 把两者
 * 混成目录框，回填 `C:\B59` 后后端按「目标已存在」400。
 *
 * IPC 面同样只有「开框」：renderer 不传初始目录、文件名或过滤器；默认文件名与
 * `.zip` 过滤器由主进程固定。返回目标绝对路径；用户取消 → null；失败 → 抛稳定错误。
 */
function registerPathSaveIpc(electronModule, logger, getMainWindow) {
  const ipcMain = electronModule?.ipcMain;
  const dialog = electronModule?.dialog;
  if (ipcMain === undefined || dialog === undefined) {
    logger?.warn("Electron 主进程缺少 ipcMain/dialog：保存对话框桥未注册（页面保留手填）");
    return false;
  }
  try {
    ipcMain.handle(PICK_SAVE_FILE_CHANNEL, async (event) => {
      const mainWindow = requireDialogOwner(
        event,
        getMainWindow,
        logger,
        PICK_SAVE_FILE_FAILED_MESSAGE,
        "拒绝非主窗口发起的保存对话框请求",
      );
      let result;
      try {
        result = await dialog.showSaveDialog(mainWindow, {
          title: ARCHIVE_SAVE_DIALOG_TITLE,
          defaultPath: buildDefaultArchiveFileName(),
          filters: [
            { name: ARCHIVE_SAVE_FILTER_NAME, extensions: [ARCHIVE_SAVE_FILE_EXTENSION] },
          ],
        });
      } catch (error) {
        logger?.error("打开保存对话框失败", error);
        throw new Error(PICK_SAVE_FILE_FAILED_MESSAGE);
      }
      if (result?.canceled === true) {
        return null;
      }
      const selected = ensureArchiveSavePath(result?.filePath);
      if (selected === null) {
        logger?.error("保存对话框未返回路径（且未标记取消）");
        throw new Error(PICK_SAVE_FILE_FAILED_MESSAGE);
      }
      return selected;
    });
    return true;
  } catch (error) {
    logger?.error("注册保存对话框 IPC 失败", error);
    return false;
  }
}

/**
 * 候选地址 → 是否为本机 ComfyUI 前端（与后端 `comfyui_editor.safe_loopback_url` 同形）。
 *
 * Why 白名单而不是信任 renderer：IPC 对面是渲染层——页面一旦被注入，`shell.openExternal`
 * 就是「用系统浏览器打开任意 URL」的能力。这里只放行 **http(s) + 回环主机 + 根路径**；
 * `file:` / `javascript:` / 外站 / 带 userinfo / 带子路径或 query/hash 的一律拒绝。
 * 主机名按 WHATWG URL 口径：IPv6 带方括号（`[::1]`）。
 */
function isAllowedComfyUiEditorUrl(candidate) {
  if (typeof candidate !== "string") {
    return false;
  }
  const trimmed = candidate.trim();
  if (trimmed === "") {
    return false;
  }
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    return false;
  }
  if (!OPEN_COMFYUI_EDITOR_SCHEMES.has(parsed.protocol)) {
    return false;
  }
  if (!OPEN_COMFYUI_EDITOR_LOOPBACK_HOSTS.has(parsed.hostname.toLowerCase())) {
    return false;
  }
  if (parsed.username !== "" || parsed.password !== "") {
    return false;
  }
  if (parsed.pathname !== "/" || parsed.search !== "" || parsed.hash !== "") {
    return false;
  }
  return true;
}

/**
 * 注册「用系统默认浏览器打开 ComfyUI 编辑器」IPC（P-465）。
 *
 * Why 走主进程：壳的 `setWindowOpenHandler` 拒绝一切新窗口（设计如此），页面用
 * `window.open` 只能拿到 null；`shell.openExternal` 不依赖弹窗放行，是壳里唯一
 * 稳定可用的打开方式。渲染层只交一个地址，能力边界由本函数的白名单收口。
 *
 * 回执：成功 → true；地址不合格 / `shell.openExternal` 失败 → false（并记日志）。
 * 失败不抛稳定错误，让页面直接落到「可点裸链」兜底，而不是只给一句报错。
 */
function registerOpenComfyUiEditorIpc(electronModule, logger, getMainWindow) {
  const ipcMain = electronModule?.ipcMain;
  const shell = electronModule?.shell;
  if (ipcMain === undefined || shell === undefined) {
    logger?.warn("Electron 主进程缺少 ipcMain/shell：打开 ComfyUI 编辑器桥未注册（页面回退为可点链接）");
    return false;
  }
  try {
    ipcMain.handle(OPEN_COMFYUI_EDITOR_CHANNEL, async (event, candidate) => {
      // 与目录/保存对话框同一把尺子：只服务主窗口，别的 webContents 不许借这道能力。
      requireDialogOwner(
        event,
        getMainWindow,
        logger,
        OPEN_COMFYUI_EDITOR_FAILED_MESSAGE,
        "拒绝非主窗口发起的打开 ComfyUI 请求",
      );
      const url = typeof candidate === "string" ? candidate.trim() : candidate;
      if (!isAllowedComfyUiEditorUrl(url)) {
        logger?.error(`拒绝打开非本机 ComfyUI 地址：${String(candidate)}`);
        return false;
      }
      try {
        await shell.openExternal(url);
        return true;
      } catch (error) {
        logger?.error(`系统浏览器打开 ComfyUI 失败：${url}`, error);
        return false;
      }
    });
    return true;
  } catch (error) {
    // 频道已被注册（同一进程重复调用）时 handle 会抛；不让它打断启动。
    logger?.error("注册打开 ComfyUI 编辑器 IPC 失败", error);
    return false;
  }
}

// ---------- 窗口 ----------

function focusMainWindow(state) {
  const window = state.mainWindow;
  if (window === null || window.isDestroyed()) {
    state.logger.error("收到聚焦请求，但主窗口不存在");
    return;
  }
  if (window.isMinimized()) {
    window.restore();
  }
  window.show();
  window.focus();
}

/**
 * 二次启动的用户可见反馈（P-149）。
 *
 * Why 不把主窗口作为父窗口：Electron 只在传入 window 时把对话框变成模态——那会
 * 挡住用户操作主窗口。这里只是一句告知，必须保持非阻塞，所以用无父窗口的独立
 * 提示框（官方契约：不传 window 时「displayed as an independent window」）。
 * Why 不 await：showMessageBox 返回 Promise，等待会把 second-instance 处理器挂住；
 * 显示失败只记日志，不能连累已经完成的聚焦动作。
 */
function showSecondInstanceNotice(state) {
  if (state.mainWindow === null || state.mainWindow.isDestroyed()) {
    // 没有可聚焦的窗口时别弹「已切到前台」的假话。
    return;
  }
  const logFailure = (error) => {
    state.logger.error("二次启动提示框显示失败", error);
  };
  try {
    void Promise.resolve(
      state.electronModule.dialog.showMessageBox({
        type: "info",
        title: APP_TITLE,
        message: SECOND_INSTANCE_NOTICE_MESSAGE,
        detail: SECOND_INSTANCE_NOTICE_DETAIL,
        buttons: [SECOND_INSTANCE_NOTICE_BUTTON],
        noLink: true,
      }),
    ).catch(logFailure);
  } catch (error) {
    // 对话框不可用（例如没有图形会话）时只记日志；聚焦动作已经生效。
    logFailure(error);
  }
}

function createMainWindow(state) {
  const { BrowserWindow } = state.electronModule;
  const window = new BrowserWindow({
    title: APP_TITLE,
    width: WINDOW_DEFAULT_WIDTH,
    height: WINDOW_DEFAULT_HEIGHT,
    minWidth: WINDOW_MIN_WIDTH,
    minHeight: WINDOW_MIN_HEIGHT,
    backgroundColor: WINDOW_BACKGROUND_COLOR,
    icon: path.join(DESKTOP_DIR, WINDOW_ICON_DIR_NAME, WINDOW_ICON_FILE_NAME),
    show: false,
    webPreferences: {
      preload: path.join(DESKTOP_DIR, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });

  window.once("ready-to-show", () => {
    state.logger.info("ready-to-show：显示主窗口");
    window.show();
  });

  window.on("closed", () => {
    state.logger.info("主窗口已关闭");
    if (state.mainWindow === window) {
      state.mainWindow = null;
    }
  });

  window.webContents.on("did-finish-load", () => {
    state.logger.info(`did-finish-load url=${window.webContents.getURL()}`);
  });

  window.webContents.on(
    "did-fail-load",
    (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
      if (!isMainFrame) {
        state.logger.error(`子框架加载失败 code=${errorCode} desc=${errorDescription} url=${validatedURL}`);
        return;
      }
      const reason = `页面加载失败（code=${errorCode}）：${errorDescription}\n${validatedURL}`;
      state.logger.error(reason);
      void handleLoadFailure(state, window, reason).catch((error) => {
        state.logger.error("错误页加载失败", error);
      });
    },
  );

  window.webContents.on("render-process-gone", (_event, details) => {
    state.logger.error(`渲染进程退出：reason=${details.reason} exitCode=${details.exitCode}`);
  });

  window.webContents.setWindowOpenHandler(({ url }) => {
    // Why：壳内不开不受控的新窗口；HTTP(S) 外链交给系统浏览器。
    try {
      const targetUrl = new URL(url);
      if (targetUrl.protocol === URL_PROTOCOL_HTTP || targetUrl.protocol === URL_PROTOCOL_HTTPS) {
        void state.electronModule.shell.openExternal(url).catch((error) => {
          state.logger.error(`打开外部链接失败：${url}`, error);
        });
      } else {
        state.logger.error(`拒绝打开非 HTTP(S) 链接：${url}`);
      }
    } catch (error) {
      state.logger.error(`拒绝打开无法解析的链接：${url}`, error);
    }
    return { action: "deny" };
  });

  return window;
}

// ---------- 加载入口 ----------

function backendAppUrl(baseUrl) {
  return `${baseUrl}/`;
}

async function loadApplication(state) {
  state.hasHandledLoadFailure = false;
  const window = state.mainWindow;
  if (window === null || window.isDestroyed()) {
    return;
  }
  // Why：错误页一旦显示，就是本次启动的最终结论——activate/重载不许把它盖回一个
  // 已经失效的地址（后端崩了之后 backendUrl 还在，不能拿它再 load 一次）。
  if (state.failureShown) {
    return;
  }

  if (state.mode.kind === "dev") {
    state.logger.info(`运行模式=开发 加载 ELECTRON_START_URL=${state.mode.startUrl}`);
    try {
      await window.webContents.loadURL(state.mode.startUrl);
    } catch (error) {
      state.logger.error(`开发页面加载失败：${state.mode.startUrl}`, error);
      await handleLoadFailure(
        state,
        window,
        `开发页面加载失败：${state.mode.startUrl}\n请确认 Vite 开发服务器已启动。`,
      );
    }
    return;
  }

  if (state.backendUrl === null) {
    state.logger.error("生产模式没有可用的后端地址；不加载 stardust:// 静态页（那会白屏 API）");
    await showBackendFailurePage(state, state.failure ?? { kind: "spawn-error", message: "后端地址缺失" });
    return;
  }

  const url = backendAppUrl(state.backendUrl);
  state.logger.info(`运行模式=生产 加载后端地址 ${url}（webDist=${state.webDistDir}）`);
  try {
    await window.webContents.loadURL(url);
  } catch (error) {
    state.logger.error(`生产页面加载失败：${url}`, error);
    await handleLoadFailure(state, window, `生产页面加载失败：${url}`);
  }
}

// ---------- 应用生命周期 ----------

function registerProcessLifecycle(state) {
  const { app } = state.electronModule;

  app.on("second-instance", () => {
    state.logger.info("收到 second-instance 事件：聚焦已有窗口并提示用户");
    focusMainWindow(state);
    showSecondInstanceNotice(state);
  });

  // Why：产品是单窗口工具，关窗即退出（macOS 惯例保留驻留，activate 时重建）。
  app.on("window-all-closed", () => {
    state.logger.info("所有窗口已关闭");
    if (state.platform !== "darwin") {
      app.quit();
    }
  });

  app.on("activate", () => {
    if (state.electronModule.BrowserWindow.getAllWindows().length === 0) {
      state.logger.info("activate：重建主窗口");
      state.mainWindow = createMainWindow(state);
      void loadApplication(state).catch((error) => {
        state.logger.error("activate 重建窗口加载失败", error);
      });
    }
  });

  app.on("will-quit", () => {
    state.logger.info("will-quit：进程即将退出");
  });

  // Why before-quit 而不是 will-quit：will-quit 时窗口已销毁、事件循环进入收尾，
  // 异步停子进程的窗口太窄；before-quit 可以 preventDefault 再续退。
  // Why 限时：两个 stop 都自带宽限＋杀进程树，不会无限等。
  // Why 先停脑、再停后端：脑是后端的上游；先断上游，后端在收尾时就不会再尝试发消息
  // （dispose 顺序：OpenCode → Gateway）。
  app.on("before-quit", (event) => {
    state.quitting = true;
    const opencodePending = state.opencode !== null && !state.opencodeStopped;
    const ttsWorkerPending = state.ttsWorker !== null && !state.ttsWorkerStopped;
    const backendPending = state.backend !== null && !state.backendStopped;
    if (!opencodePending && !ttsWorkerPending && !backendPending) {
      return;
    }
    event.preventDefault();
    if (state.stopping) {
      return;
    }
    state.stopping = true;
    void (async () => {
      if (opencodePending) {
        state.logger.info(`退出前停 opencode pid=${state.opencode.pid}`);
        try {
          const result = await state.opencode.stop();
          if (!result.ok) {
            state.logger.error(`opencode 未能完全停止：${result.reason ?? "未知原因"}`);
          } else {
            state.logger.info(
              result.alreadyStopped
                ? "opencode 已停止（无需处理）"
                : `opencode 已停止（forced=${result.forced === true}）`,
            );
          }
        } catch (error) {
          state.logger.error("停 opencode 时抛错，继续退出", error);
        }
        state.opencodeStopped = true;
      }
      if (ttsWorkerPending) {
        state.logger.info(`退出前停 TTS worker pid=${state.ttsWorker.pid}`);
        try {
          const result = await state.ttsWorker.stop();
          if (!result.ok) {
            state.logger.error(`TTS worker 未能完全停止：${result.reason ?? "未知原因"}`);
          } else {
            state.logger.info(
              result.alreadyStopped
                ? "TTS worker 已停止（无需处理）"
                : `TTS worker 已停止（forced=${result.forced === true}）`,
            );
          }
          state.ttsWorkerStopped = result.ok === true;
        } catch (error) {
          state.logger.error("停 TTS worker 时抛错，继续退出", error);
        }
        // 没停掉时保持 false：留给第二次 before-quit 再收（别把孤儿当已停）。
      }
      if (backendPending) {
        state.logger.info(`退出前停后端 pid=${state.backend.pid}`);
        try {
          const result = await state.backend.stop();
          if (!result.ok) {
            state.logger.error(`后端未能完全停止：${result.reason ?? "未知原因"}`);
          } else {
            state.logger.info(
              result.alreadyStopped
                ? "后端已停止（无需处理）"
                : `后端已停止（forced=${result.forced === true}）`,
            );
          }
        } catch (error) {
          state.logger.error("停后端时抛错，继续退出", error);
        }
        state.backendStopped = true;
      }
      state.stopping = false;
      app.quit();
    })();
  });
}

/**
 * 后端在就绪之后退出（崩溃、被杀、自己退出）→ 中文错误页。
 *
 * Why 用 `state.backendUrl !== null` 判「已就绪」：就绪前的退出由 waitForReady 的
 * 退出码分类处理（那边会给出更准确的人话）；这里只兜「页面已经在用后端」之后的失效。
 */
function handleBackendExitAfterReady(state, exitInfo) {
  if (state.backendUrl === null || state.quitting || state.stopping || state.failureShown) {
    return;
  }
  state.logger.error(
    `后端在就绪后退出 code=${exitInfo.code} signal=${exitInfo.signal} spawnError=${exitInfo.spawnError}`,
  );
  void showBackendFailurePage(state, {
    kind: "unexpected-exit",
    code: exitInfo.code,
    signal: exitInfo.signal,
    stderrTail: state.backend?.stderrTail() ?? "",
  }).catch((error) => {
    state.logger.error("后端退出错误页加载失败", error);
  });
}

// ---------- 脑（opencode）----------

/**
 * 产品 agent 配置路径（纯路径解析，不读文件）。
 *
 * Why 覆盖项**独占**：`STARDUST_OPENCODE_CONFIG` 是调试/回滚开关。若指定文件缺失还回落到
 * 默认配置，"我以为在用探针配置，实际用的是另一份"就会静默发生——身份配置不容这种歧义。
 * Why 打包态与 exe 同目录：opencode 的资源目录只有一处（<resources>\opencode\），
 * 拷贝/断言/排障都在同一格，少一条会漂的路径。
 */
function resolveOpenCodeConfigPath({ isPackaged, resourcesPath, desktopDir, env }) {
  const override = env?.[OPENCODE_CONFIG_ENV_OVERRIDE];
  if (typeof override === "string" && override.trim() !== "") {
    // Why 转绝对：子进程不继承本进程 cwd（backend.js 的 spawn options 没有 cwd），
    // 相对路径会落到 opencode 自己的启动目录，配置就"看起来给了却读不到"。
    return path.resolve(override.trim());
  }
  if (isPackaged) {
    return path.join(
      requireNonEmptyString(resourcesPath, "resourcesPath"),
      PACKAGED_OPENCODE_DIR_NAME,
      OPENCODE_CONFIG_FILE_NAME,
    );
  }
  return path.join(
    desktopDir,
    ...DEV_OPENCODE_CONFIG_RELATIVE_DIRS,
    OPENCODE_CONFIG_FILE_NAME,
  );
}

/**
 * JSON 配置里的「普通对象」判据（排除 null 与数组）。
 * Why 抽一件：产品配置装载与运行时派生都按同一口径认对象，两处各写一份就会漂。
 */
function isPlainObject(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * 读取并校验产品 agent 配置；**任何失败都不抛**，返回结构化失败（调用方记日志并
 * fail-closed）。Why 不只查"文件存在"：坏 JSON / 缺 default_agent / default_agent
 * 指向不存在的 agent，opencode 都会回落到内置 build——那正是 P-226 的根因。
 * Why 就地校验 `mode === "primary"`：opencode schema 只接受 primary agent 作
 * default_agent（二进制字符串自述）；配置写错时要在启动期响，不在用户发消息时才露。
 *
 * @returns {{ok: true, config: object} |
 *   {ok: false, kind: string, message: string}}
 */
function loadOpenCodeConfig(configPath, readFileSyncImpl = fs.readFileSync) {
  let raw;
  try {
    raw = readFileSyncImpl(configPath, "utf8");
  } catch (error) {
    return {
      ok: false,
      kind: "config-unreadable",
      message: String(error?.message ?? error),
    };
  }

  let config;
  try {
    config = JSON.parse(raw);
  } catch (error) {
    return {
      ok: false,
      kind: "config-invalid-json",
      message: String(error?.message ?? error),
    };
  }

  if (!isPlainObject(config)) {
    return { ok: false, kind: "config-invalid-shape", message: "配置根必须是 JSON 对象" };
  }
  const agentName = config.default_agent;
  if (typeof agentName !== "string" || agentName.trim() === "") {
    return { ok: false, kind: "config-invalid-shape", message: "default_agent 缺失或不是字符串" };
  }
  const agents = config.agent;
  if (!isPlainObject(agents)) {
    return { ok: false, kind: "config-invalid-shape", message: "agent 表缺失或不是对象" };
  }
  const agentEntry = agents[agentName];
  if (!isPlainObject(agentEntry) || agentEntry.mode !== "primary") {
    return {
      ok: false,
      kind: "config-agent-invalid",
      message: `default_agent「${agentName}」不在 agent 表里或不是 primary（opencode 会回落到 build）`,
    };
  }
  return { ok: true, config };
}

/**
 * 在静态产品配置上派生一份「运行时配置」：只加 `mcp.canvas`，不改身份/提示词。
 *
 * Why 必须有这一跳（P-226 Stage 2）：
 * - `assistant.json` 是随包件、全机通用，不能写死在某台机器才成立的绝对路径；
 * - MCP 的 local 命令必须指向**本次运行的** canvas-gateway.exe，环境变量必须带
 *   **当前网关端口**（后端端口可能因占用而换）；
 * - 因此桌面壳在后端就绪后派生一份写到用户数据目录，再由 `OPENCODE_CONFIG`
 *   指向它。静态件保持 Stage 1 的纯身份配置，测试仍可独立校验。
 *
 * 防御：baseConfig 必须是对象；路径/地址必须是非空字符串；返回**新对象**，
 * 不改入参（与 attach 类读面同一原则）。
 */
function buildOpenCodeRuntimeConfig(
  baseConfig,
  {
    mcpExecutablePath,
    gatewayBaseUrl,
    skillsPaths = [],
    assistantProvider = null,
    defaultModel = null,
  } = {},
) {
  if (!isPlainObject(baseConfig)) {
    throw new TypeError("opencode baseConfig 必须是 JSON 对象");
  }
  if (typeof mcpExecutablePath !== "string" || mcpExecutablePath.trim() === "") {
    throw new TypeError("opencode MCP executable 必须是非空字符串");
  }
  if (typeof gatewayBaseUrl !== "string" || gatewayBaseUrl.trim() === "") {
    throw new TypeError("opencode MCP gatewayBaseUrl 必须是非空字符串");
  }
  const resolvedBaseUrl = gatewayBaseUrl.trim().replace(/\/+$/, "");
  if (!/^https?:\/\//i.test(resolvedBaseUrl)) {
    throw new TypeError("opencode MCP gatewayBaseUrl 必须是 http(s) 地址");
  }
  if (!Array.isArray(skillsPaths)) {
    throw new TypeError("opencode skillsPaths 必须是字符串数组");
  }
  const resolvedSkillPaths = skillsPaths.map((directory) => {
    if (typeof directory !== "string" || directory.trim() === "") {
      throw new TypeError("opencode skillsPaths 每一项都必须是非空字符串");
    }
    const trimmed = directory.trim();
    // opencode 会把相对路径按工作目录解析；产品要的是"后端说的那一个绝对目录"。
    if (!path.isAbsolute(trimmed)) {
      throw new TypeError(`opencode skillsPaths 必须是绝对路径：${trimmed}`);
    }
    return trimmed;
  });

  const runtimeConfig = JSON.parse(JSON.stringify(baseConfig));
  const existingMcp = isPlainObject(runtimeConfig.mcp) ? runtimeConfig.mcp : {};
  runtimeConfig.mcp = {
    ...existingMcp,
    [OPENCODE_MCP_SERVER_NAME]: {
      type: "local",
      command: [mcpExecutablePath.trim(), OPENCODE_MCP_FLAG],
      environment: {
        [OPENCODE_MCP_BASE_URL_ENV]: resolvedBaseUrl,
      },
      enabled: true,
      timeout: OPENCODE_MCP_TOOL_TIMEOUT_MS,
    },
  };
  // Why 原样写、不排序也不反序（P-357 阶段 1b）：后端现在只给**一个**派生目录
  // （`GET /api/skills/paths` 单元素），里面每个技能名只有一份、内容＝我方首见胜的那份。
  // opencode 的 `concurrency:"unbounded"` 因此没有同名可抢——顺序不再是语义。
  const existingSkills = isPlainObject(runtimeConfig.skills)
    ? runtimeConfig.skills
    : {};
  runtimeConfig.skills = {
    ...existingSkills,
    paths: [...resolvedSkillPaths],
  };
  // P-412 lane 1：配置了助手 provider 才写 `provider.<id>` 与顶层 `model`。
  // Why 写 `{env:...}` 而不是真 key：运行时配置是明文 JSON 落盘件，key 只能进
  // 子进程 env；opencode 会在读取 provider options 时展开 env 占位。
  const assistantConfig = resolveAssistantProviderConfig(assistantProvider, defaultModel);
  if (assistantConfig !== null) {
    const existingProviders = isPlainObject(runtimeConfig.provider)
      ? runtimeConfig.provider
      : {};
    runtimeConfig.provider = {
      ...existingProviders,
      [assistantConfig.providerId]: assistantConfig.providerEntry,
    };
    runtimeConfig.model = assistantConfig.modelRef;
  }
  return runtimeConfig;
}

/**
 * 把凭据保险箱里的 assistant provider 换算成 opencode 配置片段。
 *
 * 校验失败一律 throw（写配置的调用方 fail-closed）：坏 id/协议/地址/模型表若被
 * 静默跳过，用户会看到"设置保存成功但聊天没模型"的假象。
 * 返回 null 表示"没配置助手 provider"，此时派生结果与改动前逐字相同。
 */
function resolveAssistantProviderConfig(assistantProvider, defaultModel) {
  const hasProvider = assistantProvider !== undefined && assistantProvider !== null;
  const hasModel = defaultModel !== undefined && defaultModel !== null;
  if (!hasProvider && !hasModel) return null;
  if (!hasProvider || !hasModel) {
    throw new TypeError("assistantProvider 与 defaultModel 必须同时提供");
  }
  if (!isPlainObject(assistantProvider)) {
    throw new TypeError("assistantProvider 必须是 JSON 对象");
  }
  const rawId = assistantProvider.id;
  if (!isValidProviderId(rawId)) {
    throw new TypeError("assistantProvider.id 不合法");
  }
  const providerId = rawId.trim();
  const rawName = assistantProvider.name;
  if (typeof rawName !== "string" || rawName.trim() === "") {
    throw new TypeError("assistantProvider.name 必须是非空字符串");
  }
  const protocol = assistantProvider.protocol;
  const npmPackage =
    typeof protocol === "string"
      ? ASSISTANT_PROVIDER_NPM_PACKAGES[protocol]
      : undefined;
  if (typeof npmPackage !== "string") {
    throw new TypeError("assistantProvider.protocol 不受支持");
  }
  const baseUrl = normalizeBaseUrl(assistantProvider.baseUrl);
  if (baseUrl === null) {
    throw new TypeError(
      "assistantProvider.baseUrl 必须是 https 或本机回环 http 地址",
    );
  }
  const models = assistantProvider.models;
  if (!Array.isArray(models) || models.length === 0) {
    throw new TypeError("assistantProvider.models 必须是非空数组");
  }
  const normalizedModels = models.map((model) => {
    if (typeof model !== "string" || model.trim() === "") {
      throw new TypeError("assistantProvider.models 每一项都必须是非空字符串");
    }
    return model.trim();
  });
  if (new Set(normalizedModels).size !== normalizedModels.length) {
    throw new TypeError("assistantProvider.models 不许重复");
  }
  if (typeof defaultModel !== "string" || defaultModel.trim() === "") {
    throw new TypeError("defaultModel 必须是非空字符串");
  }
  const resolvedDefaultModel = defaultModel.trim();
  if (!normalizedModels.includes(resolvedDefaultModel)) {
    throw new TypeError("defaultModel 必须在 assistantProvider.models 里");
  }
  return {
    providerId,
    providerEntry: {
      npm: npmPackage,
      name: rawName.trim(),
      options: {
        baseURL: baseUrl,
        apiKey: OPENCODE_ASSISTANT_API_KEY_PLACEHOLDER,
      },
      models: Object.fromEntries(
        normalizedModels.map((model) => [model, { name: model }]),
      ),
    },
    modelRef: `${providerId}/${resolvedDefaultModel}`,
  };
}

/**
 * 读静态配置、派生运行时配置并落盘；任何失败都回结构化失败（调用方 fail-closed）。
 *
 * Why 不直接覆盖 static：static 是随包件，打包目录在 Program Files 下通常只读；
 * 用户数据目录才是每台机器可写的位置。
 */
function writeOpenCodeRuntimeConfig({
  baseConfigPath,
  runtimeConfigPath,
  mcpExecutablePath,
  gatewayBaseUrl,
  skillsPaths = [],
  assistantProvider = null,
  defaultModel = null,
  readFileSyncImpl = fs.readFileSync,
  writeFileSyncImpl = fs.writeFileSync,
  mkdirSyncImpl = fs.mkdirSync,
} = {}) {
  try {
    if (typeof baseConfigPath !== "string" || baseConfigPath.trim() === "") {
      throw new TypeError("baseConfigPath 必须是非空字符串");
    }
    if (typeof runtimeConfigPath !== "string" || runtimeConfigPath.trim() === "") {
      throw new TypeError("runtimeConfigPath 必须是非空字符串");
    }
    const baseConfig = JSON.parse(readFileSyncImpl(baseConfigPath, "utf8"));
    const runtimeConfig = buildOpenCodeRuntimeConfig(baseConfig, {
      mcpExecutablePath,
      gatewayBaseUrl,
      skillsPaths,
      assistantProvider,
      defaultModel,
    });
    const directory = path.dirname(runtimeConfigPath);
    mkdirSyncImpl(directory, { recursive: true });
    writeFileSyncImpl(
      runtimeConfigPath,
      `${JSON.stringify(runtimeConfig, null, 2)}\n`,
      "utf8",
    );
    return { ok: true, path: runtimeConfigPath };
  } catch (error) {
    return {
      ok: false,
      kind: "runtime-config-write-failed",
      message: String(error?.message ?? error),
    };
  }
}

/**
 * 规划随箱脑：选二进制、选端口、生成凭据——**只规划，不 spawn**。
 *
 * Why 先规划后 spawn：URL 要在 spawn 后端**之前**注入它的 env（任务口径），而
 * spawn 放到后端就绪之后——后端起不来时就不用清理一个已经拉起的脑进程。
 * 规划与 spawn 之间端口理论上有被抢的窗口（`findFreePort` 先占后放）；
 * 抢走的下场是健康轮询失败 + 一条 error 日志，不会静默。
 *
 * @returns {Promise<null|{exePath: string, configPath: string, port: number, url: string,
 *   credentials: {username: string, password: string}}>}
 */
async function planOpenCodeRuntime({ state, io, isPackaged }) {
  const candidates = resolveOpenCodeBinaryCandidates({
    isPackaged,
    resourcesPath: io.resourcesPath,
    desktopDir: DESKTOP_DIR,
    env: io.env,
  });
  const exePath = firstExistingFile(candidates, io.existsSync);
  if (exePath === null) {
    state.logger.warn(`${OPENCODE_MISSING_MESSAGE}（候选：${candidates.join(" | ")}）`);
    return null;
  }
  // 产品 agent 配置：缺失/不可读/无效 ⇒ 不拉脑（fail-closed）。Why 不"无配置也起"：
  // 无配置的 opencode 会回落到内置 build 并自称底层产品——这正是 P-226 要修的行为。
  const configPath = resolveOpenCodeConfigPath({
    isPackaged,
    resourcesPath: io.resourcesPath,
    desktopDir: DESKTOP_DIR,
    env: io.env,
  });
  const configResult = loadOpenCodeConfig(configPath, io.readFileSync ?? fs.readFileSync);
  if (!configResult.ok) {
    state.logger.error(
      `${OPENCODE_CONFIG_INVALID_MESSAGE}（${configResult.kind}：${configResult.message}）` +
        `路径：${configPath}`,
    );
    return null;
  }
  let port;
  try {
    port = await findFreePort({
      host: OPENCODE_HOST,
      startPort: OPENCODE_DEFAULT_PORT,
      maxTries: io.opencodePortSearchMaxTries ?? OPENCODE_PORT_SEARCH_MAX_TRIES,
      createServerImpl: io.createServer,
    });
  } catch (error) {
    state.logger.error(`opencode 找不到可用端口（不阻断界面）：${error?.message ?? error}`);
    return null;
  }
  return {
    exePath,
    configPath,
    port,
    url: `http://${OPENCODE_HOST}:${port}`,
    credentials: generateOpenCodeCredentials(),
  };
}

/**
 * 从后端取技能目录（P-357）——Python 侧是**唯一**的目录真相。
 *
 * 阶段 1b 起后端回**单元素数组**：一个派生根（后端已按首见胜把同名技能合并成一份）。
 * 本函数不重排、不去重（顺序已无语义），只校验形状。
 *
 * 失败时回 `null` 并记 error（调用方降级为空 `skills.paths`）：
 * Why 不 fail-closed：目录接口坏了只该让技能用不了，不该把整个聊天窗带走。
 */
async function fetchOpenCodeSkillPaths(state, io) {
  if (typeof state.backendUrl !== "string" || state.backendUrl.trim() === "") {
    state.logger.error("后端地址未知，无法取技能目录（技能将不可用）");
    return null;
  }
  const url = `${state.backendUrl}${OPENCODE_SKILL_PATHS_ROUTE_PATH}`;
  try {
    const response = await io.fetch(url, {
      signal: AbortSignal.timeout(OPENCODE_SKILL_PATHS_TIMEOUT_MS),
    });
    if (!response.ok) {
      state.logger.error(`取技能目录被拒：HTTP ${response.status} ${url}`);
      return null;
    }
    const payload = await response.json();
    if (!Array.isArray(payload)) {
      state.logger.error(`技能目录接口返回的不是数组：${url}`);
      return null;
    }
    return payload;
  } catch (error) {
    state.logger.error(`取技能目录失败：${error?.message ?? error}`);
    return null;
  }
}

/**
 * 拉起脑并告知网关（后端就绪之后调用；失败只记日志，不把界面带走）。
 *
 * 三步：
 *   1. `spawn opencode.exe serve --hostname 127.0.0.1 --port <p>`；
 *   2. 轮询 `/global/health`（带 Basic 认证）直到 `{healthy:true, version}`；
 *   3. `POST /api/runtime/opencode-url` 把 `{url, username, password}` 交给网关。
 */
async function launchOpenCode(state, io, plan) {
  // 退出竞态：规划之后、spawn 之前用户就按了退出 ⇒ 不再拉起（否则 before-quit
  // 已经跑过，这个进程就没人收了）。
  if (state.quitting) {
    return;
  }
  let opencodeEnv;
  let authHeader;
  try {
    // P-226 Stage 2：静态配置只保身份；MCP 命令/网关地址在**后端就绪后**派生。
    // Why 不在 plan 阶段：plan 早于后端 spawn，拿不到最终端口；写静态件又会把
    // 本机绝对路径带进随包配置。
    const runtimeConfigDir = state.context?.dataDir;
    if (typeof runtimeConfigDir !== "string" || runtimeConfigDir.trim() === "") {
      state.logger.error("opencode 运行时配置目录未知（聊天不启动）");
      return;
    }
    if (typeof state.backend?.execPath !== "string" || state.backend.execPath.trim() === "") {
      state.logger.error("opencode MCP 可执行文件未知（聊天不启动）");
      return;
    }
    if (typeof state.backendUrl !== "string" || state.backendUrl.trim() === "") {
      state.logger.error("opencode MCP 网关地址未知（聊天不启动）");
      return;
    }
    const runtimeConfigPath = path.join(
      runtimeConfigDir,
      OPENCODE_RUNTIME_CONFIG_FILE_NAME,
    );
    // P-357：技能目录只认后端（Python 单一真相）；取不到就降级空表（已记 error）。
    const skillsPaths = (await fetchOpenCodeSkillPaths(state, io)) ?? [];
    // P-412 lane 1：助手 provider 只在配置过时派生；key 只进 spawn env，不进配置文件。
    const assistantCredentials = state.credentialVault
      ? readAssistantCredentials(state.credentialVault, state.logger)
      : null;
    // 文件读写走 `io` 注入缝（与 seedRuntimeBundle 的 fsImpl 同一条纪律）：
    // 测试不摸真盘，生产缺省仍是 fs。
    const runtimeConfigResult = writeOpenCodeRuntimeConfig({
      baseConfigPath: plan.configPath,
      runtimeConfigPath,
      mcpExecutablePath: state.backend.execPath,
      gatewayBaseUrl: state.backendUrl,
      skillsPaths,
      assistantProvider: assistantCredentials?.provider ?? null,
      defaultModel: assistantCredentials?.defaultModel ?? null,
      readFileSyncImpl: io.readFileSync ?? fs.readFileSync,
      writeFileSyncImpl: io.writeFileSync ?? fs.writeFileSync,
      mkdirSyncImpl: io.mkdirSync ?? fs.mkdirSync,
    });
    if (!runtimeConfigResult.ok) {
      state.logger.error(
        `opencode 运行时 MCP 配置生成失败（${runtimeConfigResult.kind}）：` +
          `${runtimeConfigResult.message ?? ""}`,
      );
      return;
    }
    opencodeEnv = buildOpenCodeEnv(
      {
        username: plan.credentials.username,
        password: plan.credentials.password,
        binaryPath: plan.exePath,
        userProfile: os.homedir(),
        configPath: runtimeConfigResult.path,
        // 未配置助手 provider ⇒ undefined ⇒ 键不存在（opencode 用内置 provider 表）。
        assistantApiKey: assistantCredentials?.apiKey,
      },
      io.env,
    );
    const token = Buffer.from(
      `${plan.credentials.username}:${plan.credentials.password}`,
    ).toString("base64");
    authHeader = `Basic ${token}`;
  } catch (error) {
    state.logger.error("opencode 环境变量拼装失败（不阻断界面）", error);
    return;
  }
  const opencode = new OpenCodeProcess({
    spawnImpl: io.spawn,
    execFileImpl: io.execFile,
    fetchImpl: io.fetch,
    statSyncImpl: io.statSync,
    logger: state.logger,
    platform: io.platform,
    host: OPENCODE_HOST,
    port: plan.port,
    execPath: plan.exePath,
    env: opencodeEnv,
    authHeader,
    onExit: (exitInfo) => handleOpenCodeExitAfterReady(state, exitInfo),
  });
  state.opencode = opencode;
  const startResult = opencode.start();
  if (!startResult.ok) {
    state.logger.error(
      `opencode 启动失败（${startResult.kind}）：${startResult.message ?? ""}`,
    );
    state.opencode = null;
    return;
  }
  if (state.quitting) {
    // spawn 与退出同时发生：这里自己收，别留给已经走过的 before-quit。
    const stopResult = await opencode.stop();
    state.opencodeStopped = stopResult.ok === true;
    return;
  }
  const ready = await opencode.waitForReady({
    timeoutMs: io.opencodeReadinessTimeoutMs ?? OPENCODE_READY_TOTAL_TIMEOUT_MS,
    intervalMs: io.opencodeReadinessIntervalMs ?? OPENCODE_READY_POLL_INTERVAL_MS,
  });
  if (state.quitting) {
    return;
  }
  if (ready.kind !== "healthy") {
    state.logger.error(
      `opencode 未就绪（${ready.kind}）：` +
        `${ready.lastProbeDetail ?? `code=${ready.code} signal=${ready.signal}`}`,
    );
    // DS-13：未就绪超时/异常退出后，子进程不能留成孤儿（尤其 health 超时但进程还活着）。
    // stop 幂等；已经退出时返回 alreadyStopped。
    const stopResult = await opencode.stop();
    // 只有确实收干净才记"已停"；没停掉就留给 before-quit 再收一次（别把孤儿当已停）。
    state.opencodeStopped = stopResult.ok === true;
    if (!stopResult.ok) {
      state.logger.error(
        `opencode 未就绪后的清理未完全成功：${stopResult.reason ?? "未知原因"}`,
      );
    }
    return;
  }
  state.opencodeReady = true;
  await notifyOpenCodeUrl(state, io, plan);
}

/** `POST /api/runtime/opencode-url`：把脑地址与凭据告知网关（运行时告知）。 */
async function notifyOpenCodeUrl(state, io, plan) {
  if (state.backendUrl === null) {
    state.logger.error("后端地址未知，无法告知 opencode URL");
    return;
  }
  const url = `${state.backendUrl}${OPENCODE_URL_ROUTE_PATH}`;
  try {
    const response = await io.fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: plan.url,
        username: plan.credentials.username,
        password: plan.credentials.password,
      }),
      signal: AbortSignal.timeout(OPENCODE_URL_NOTIFY_TIMEOUT_MS),
    });
    if (!response.ok) {
      state.logger.error(
        `告知网关 opencode URL 被拒：HTTP ${response.status} ${url}`,
      );
      return;
    }
    state.logger.info(`已告知网关 opencode URL：${plan.url}`);
  } catch (error) {
    // 不打印凭据：日志只留失败原因。
    state.logger.error(`告知网关 opencode URL 失败：${error?.message ?? error}`);
  }
}

/**
 * 脑在就绪之后退出 → 记 error（**不自动重启**：重启回路未建，照实登记）。
 *
 * Why 不做自动重启：重启要处理"会话是否还活着/旧 runtime id 是否还有效"，
 * 没有这些就重启会让 UI 拿着旧 runtime id 打空。
 * 今天的选择是**响亮地坏**：网关的 SSE 会断，`message` 会回 error 帧。
 */
function handleOpenCodeExitAfterReady(state, exitInfo) {
  if (state.quitting || state.stopping) {
    return;
  }
  state.logger.error(
    `opencode 退出 code=${exitInfo.code} signal=${exitInfo.signal} ` +
      `spawnError=${exitInfo.spawnError}（不自动重启；聊天将不可用）`,
  );
}

// ---------- 本地 TTS worker（P-240 A1）----------

/** worker 与网关共用的临时目录：必须以同一个绝对路径喂给两边（见 buildTtsWorkerEnv 的 Why）。 */
function resolveTtsWorkerTempDir(io) {
  const candidate =
    typeof io.tempDir === "string" && io.tempDir.trim() !== "" ? io.tempDir : os.tmpdir();
  return path.resolve(candidate);
}

/** 最多等 `milliseconds`，不把可选能力的 10 s 就绪等成首屏延迟。 */
function waitAtMost(promise, milliseconds) {
  let timer = null;
  const timeout = new Promise((resolve) => {
    timer = setTimeout(resolve, milliseconds);
  });
  return Promise.race([promise, timeout]).finally(() => {
    if (timer !== null) {
      clearTimeout(timer);
    }
  });
}

/**
 * 拉起本地 TTS worker（不阻断界面）。
 *
 * 顺序：找件（缺了只日志）→ 预检 7862（自家健康则复用；外来占用则不枪占）→
 * spawn python312 → TCP 等端口 → 单次 /health。任何失败都只记日志；
 * 未就绪会 stop 收树，绝不留孤儿。
 */
async function launchTtsWorker(state, io, { isPackaged, tempDir }) {
  if (state.quitting) {
    return;
  }
  const candidates = resolveTtsWorkerCandidates({
    isPackaged,
    resourcesPath: io.resourcesPath,
    desktopDir: DESKTOP_DIR,
    env: io.env,
  });
  const pythonPath = firstExistingFile(candidates.pythonCandidates, io.existsSync);
  const scriptPath = firstExistingFile(candidates.scriptCandidates, io.existsSync);
  if (pythonPath === null || scriptPath === null) {
    state.logger.warn(
      `${TTS_WORKER_MISSING_MESSAGE}` +
        `（python 候选：${candidates.pythonCandidates.join(" | ")}；` +
        `脚本候选：${candidates.scriptCandidates.join(" | ")}）`,
    );
    return;
  }
  // 打包态缺 site-packages 就是包损坏（装进客户机也 import 不了）；开发态可省
  // （用 venv 自己的依赖）。
  const sitePackagesDir = io.existsSync(candidates.sitePackagesDir)
    ? candidates.sitePackagesDir
    : null;
  if (sitePackagesDir === null && isPackaged) {
    state.logger.error(
      `${TTS_WORKER_MISSING_MESSAGE}（缺依赖目录：${candidates.sitePackagesDir}）`,
    );
    return;
  }

  let existing;
  try {
    existing = await probeTtsWorker({
      host: TTS_WORKER_HOST,
      port: TTS_WORKER_DEFAULT_PORT,
      fetchImpl: io.fetch,
      timeoutMs: io.ttsWorkerPreflightTimeoutMs ?? TTS_WORKER_PREFLIGHT_TIMEOUT_MS,
    });
  } catch (error) {
    state.logger.warn(`TTS worker 端口预检失败（不阻断界面）：${error?.message ?? error}`);
    return;
  }
  if (existing.kind === "healthy") {
    // 0.3.0 建议只停自己 spawn 的：开发机手工 worker 不误杀。
    state.ttsWorkerReused = true;
    state.logger.info(
      `复用已在运行的 TTS worker ${TTS_WORKER_HOST}:${TTS_WORKER_DEFAULT_PORT}` +
        `（engine=${existing.engine} available=${existing.available}）`,
    );
    return;
  }
  if (existing.kind === "foreign") {
    state.logger.warn(
      `TTS worker 端口 ${TTS_WORKER_DEFAULT_PORT} 被其它程序占用：${existing.detail}` +
        "（不拉起 worker；音色接口可能返回上游错误）",
    );
    return;
  }
  if (state.quitting) {
    return;
  }

  let env;
  try {
    env = buildTtsWorkerEnv(
      { sitePackagesDir, tempDir, userProfile: os.homedir() },
      io.env,
    );
  } catch (error) {
    state.logger.error("TTS worker 环境变量拼装失败（不阻断界面）", error);
    return;
  }

  const worker = new TtsWorkerProcess({
    spawnImpl: io.spawn,
    execFileImpl: io.execFile,
    fetchImpl: io.fetch,
    probePortImpl: io.probeTtsWorkerPort,
    logger: state.logger,
    platform: io.platform,
    host: TTS_WORKER_HOST,
    port: TTS_WORKER_DEFAULT_PORT,
    execPath: pythonPath,
    scriptPath,
    env,
    onExit: (exitInfo) => handleTtsWorkerExitAfterReady(state, exitInfo),
  });
  state.ttsWorker = worker;
  const startResult = worker.start();
  if (!startResult.ok) {
    state.logger.error(
      `TTS worker 启动失败（${startResult.kind}）：${startResult.message ?? ""}`,
    );
    state.ttsWorker = null;
    return;
  }
  if (state.quitting) {
    // spawn 与退出同时发生：这里自己收，别留给已经走过的 before-quit。
    const stopResult = await worker.stop();
    state.ttsWorkerStopped = stopResult.ok === true;
    return;
  }
  let ready;
  try {
    ready = await worker.waitForReady({
      timeoutMs: io.ttsWorkerReadinessTimeoutMs ?? TTS_WORKER_READY_TOTAL_TIMEOUT_MS,
      intervalMs:
        io.ttsWorkerReadinessIntervalMs ?? TTS_WORKER_READY_POLL_INTERVAL_MS,
    });
  } catch (error) {
    state.logger.error("TTS worker 就绪探测抛错（不阻断界面）", error);
    const stopResult = await worker.stop();
    state.ttsWorkerStopped = stopResult.ok === true;
    return;
  }
  if (state.quitting) {
    return;
  }
  if (ready.kind !== "healthy") {
    state.logger.error(
      `TTS worker 未就绪（${ready.kind}）：` +
        `${ready.lastProbeDetail ?? `code=${ready.code} signal=${ready.signal}`}`,
    );
    // 未就绪（尤其 health 超时但进程还活着）不能留成孤儿；stop 幂等。
    const stopResult = await worker.stop();
    state.ttsWorkerStopped = stopResult.ok === true;
    if (!stopResult.ok) {
      state.logger.error(
        `TTS worker 未就绪后的清理未完全成功：${stopResult.reason ?? "未知原因"}`,
      );
    }
    return;
  }
  state.ttsWorkerReady = true;
  state.logger.info(
    `TTS worker 就绪 ${ready.url}（engine=${ready.engine} available=${ready.available}）`,
  );
  if (ready.available !== true) {
    state.logger.warn(
      "TTS worker 引擎不可用（Windows 没有可用的 SAPI 嗓音）：" +
        "/voices 将返回空列表；请在 Windows 设置里安装语音包",
    );
  }
}

/** worker 就绪之后退出 → 记 error（不自动重启；voices 走 503 降级）。 */
function handleTtsWorkerExitAfterReady(state, exitInfo) {
  if (state.quitting || state.stopping) {
    return;
  }
  state.logger.error(
    `TTS worker 退出 code=${exitInfo.code} signal=${exitInfo.signal} ` +
      `spawnError=${exitInfo.spawnError}（不自动重启；本地配音将不可用）`,
  );
}

async function runWhenReady(state) {
  const { app, protocol } = state.electronModule;
  const { io } = state;

  state.logger.info(
    `Electron ${process.versions.electron} / Chrome ${process.versions.chrome} / Node ${process.versions.node}`,
  );

  state.mode = resolveRunMode(io.env, io.argv);
  const isPackaged = app.isPackaged === true;
  state.webDistDir = resolveWebDistDir({
    isPackaged,
    resourcesPath: io.resourcesPath,
    desktopDir: DESKTOP_DIR,
  });
  const basePython = resolveComfyuiBasePython({
    isPackaged,
    resourcesPath: io.resourcesPath,
    env: io.env,
  });

  // ★ 脑（opencode）先规划（选二进制/端口/凭据），URL 要赶在 buildBackendEnv 之前
  //   注入后端 env；真正 spawn 放到后端就绪之后（后端起不来就不留孤儿）。
  let opencodePlan = null;
  try {
    opencodePlan = await planOpenCodeRuntime({ state, io, isPackaged });
  } catch (error) {
    state.logger.error("opencode 规划失败（不阻断界面）", error);
  }
  state.opencodeUrl = opencodePlan === null ? null : opencodePlan.url;

  protocol.handle(APP_SCHEME, (request) =>
    handleWebDistRequest(request, {
      webDistDir: state.webDistDir,
      electronNet: state.electronModule.net,
      logger: state.logger,
    }),
  );

  const roots = resolveDataRoots(app, io.env, {
    fsImpl: io.fsImpl ?? fs,
    logger: state.logger,
    homeDir: io.homeDir,
    platform: io.platform ?? process.platform,
  });
  // 模型凭据保险箱：同样在窗口之前注册；vault 留给下面的 env 注入用。
  state.credentialVault = registerCredentialBroker(
    state.electronModule,
    state.logger,
    app,
    () => state.mainWindow,
    io.fsImpl ?? fs,
  );
  const exeCandidates = resolveBackendExeCandidates({
    isPackaged,
    resourcesPath: io.resourcesPath,
    desktopDir: DESKTOP_DIR,
    env: io.env,
  });
  state.context = {
    workspaceDir: roots.workspaceDir,
    logDir: roots.logDir,
    dataDir: roots.dataDir,
    exeCandidates,
    portSearchMaxTries: io.portSearchMaxTries ?? PORT_SEARCH_MAX_TRIES,
    readinessTimeoutMs: io.readinessTimeoutMs ?? READY_TOTAL_TIMEOUT_MS,
  };

  // ① 缺 exe：不 spawn，直接错误页（窗口仍要建出来，否则用户只看到没反应）。
  const exePath = firstExistingFile(exeCandidates, io.existsSync);
  if (exePath === null) {
    state.logger.error(`找不到后端程序：${exeCandidates.join(" | ")}`);
    state.mainWindow = createMainWindow(state);
    await showBackendFailurePage(state, { kind: "exe-missing" });
    return;
  }

  // ①b 运行时清单 + 本地工作流：首启复制到网关实际读取的位置（spawn 之前）。
  // Why 必须在 spawn 前：网关一起来就可能读工作流库；复制先行。
  // Why 外层再兜一层：seedRuntimeBundle 内部已逐件兜底，这里是防参数/路径异常
  // 把启动链带断——它是旁路准备，任何失败都只记日志。
  try {
    state.context.runtimeBundle = seedRuntimeBundle({
      isPackaged,
      resourcesPath: io.resourcesPath,
      dataDir: roots.dataDir,
      workflowRootDir: roots.dataDir,
      logger: state.logger,
      fsImpl: io.fsImpl ?? fs,
      // P-478 手动刷新出口：普通升级只「替换未改件」；用户明确要采用新默认时
      // 设 STARDUST_WORKFLOW_SEED_FORCE=1 重启一次，用户改过的件也会先备份再替换。
      forceRefresh: (io.env ?? process.env)[WORKFLOW_SEED_FORCE_REFRESH_ENV] === "1",
      bundleVersion: typeof app.getVersion === "function" ? app.getVersion() : null,
    });
  } catch (error) {
    state.logger.error("运行时清单/工作流首启复制失败（不阻断启动）", error);
  }

  // ①c 本地 TTS worker（P-240 A1）：与后端**并行**拉起（它不依赖网关）。
  // Why 不 await：worker 是可选能力，失败只让 /api/speech/voices 降级；首屏不等它。
  const ttsWorkerTempDir = resolveTtsWorkerTempDir(io);
  const ttsWorkerLaunch = launchTtsWorker(state, io, {
    isPackaged,
    tempDir: ttsWorkerTempDir,
  }).catch((error) => {
    state.logger.error("TTS worker 启动失败（不阻断界面）", error);
  });

  // ② 端口：壳先探后传。开发模式固定 8001——Vite 代理写死了这个端口。
  let port;
  if (state.mode.kind === "dev") {
    port = BACKEND_DEFAULT_PORT;
  } else {
    try {
      port = await findFreePort({
        host: BACKEND_HOST,
        startPort: BACKEND_DEFAULT_PORT,
        maxTries: state.context.portSearchMaxTries,
        createServerImpl: io.createServer,
      });
    } catch (error) {
      state.logger.error(`找不到可用端口：${error?.message ?? error}`);
      state.mainWindow = createMainWindow(state);
      await showBackendFailurePage(state, {
        kind: "port-exhausted",
        message: String(error?.message ?? error),
      });
      return;
    }
  }

  // ③ env 白名单 + nonce：五枚产品键 + OS 基线 + USERPROFILE（第一版不设 NODE_ENV）。
  // `USERPROFILE` 用 `os.homedir()`：托管 ComfyUI 的 venv 落在 `%USERPROFILE%\.stardust-c`，
  // 不能依赖 Electron 进程里可能缺失的 `process.env.USERPROFILE`。
  const nonce = generateNonce();
  // 凭据只在这里解一次：没有配置 ⇒ null（五枚键都不出现，后端保持本地轨）。
  const minimaxCredentials = state.credentialVault
    ? readMinimaxCredentials(state.credentialVault, state.logger)
    : null;
  let backendEnv;
  try {
    backendEnv = buildBackendEnv({
      webDistDir: state.webDistDir,
      logDir: roots.logDir,
      projectsDir: roots.workspaceDir,
      dataDir: roots.dataDir,
      nonce,
      userProfile: os.homedir(),
      basePython,
      curatedNodesDir: isPackaged
        ? path.join(
            io.resourcesPath,
            RUNTIME_BUNDLE_DIR_NAME,
            COMFYUI_CUSTOM_NODES_DIR_NAME,
          )
        : null,
      // P-357：打包态把 <resources>/skills 交给 backend 做 STARDUST_SKILLS_DIR 缺省值；
      // 开发态传 null（不注入），用户显式设置时 backend 不覆盖。
      packagedSkillsDir: isPackaged
        ? path.join(io.resourcesPath, PACKAGED_SKILLS_DIR_NAME)
        : null,
      opencodeUrl: state.opencodeUrl,
      // 与 worker 的 LOCAL_WORKER_ALLOWED_ROOT 同源（网关 mkdtemp 的 WAV 要能过 P-71）。
      tempDir: ttsWorkerTempDir,
      credentials: minimaxCredentials,
    });
  } catch (error) {
    state.logger.error("后端环境变量拼装失败", error);
    state.mainWindow = createMainWindow(state);
    await showBackendFailurePage(state, {
      kind: "spawn-error",
      message: String(error?.message ?? error),
    });
    return;
  }

  // ④ spawn ∈ whenReady、createMainWindow 之前。
  const backend = new BackendProcess({
    spawnImpl: io.spawn,
    execFileImpl: io.execFile,
    fetchImpl: io.fetch,
    logger: state.logger,
    platform: io.platform,
    host: BACKEND_HOST,
    port,
    execPath: exePath,
    workspaceDir: roots.workspaceDir,
    env: backendEnv,
    nonce,
    onExit: (exitInfo) => handleBackendExitAfterReady(state, exitInfo),
  });
  state.backend = backend;
  const startResult = backend.start();

  // ⑤ 窗口先建（隐藏到 ready-to-show），就绪后 loadURL——避免 60 秒超时期间用户看不到任何反馈。
  state.mainWindow = createMainWindow(state);

  if (!startResult.ok) {
    await showBackendFailurePage(state, {
      kind: "spawn-error",
      message: startResult.message,
    });
    return;
  }

  // ⑥ 就绪轮询：/api/health/live + X-Gateway-Nonce（防残留网关占端口）。
  const readyResult = await backend.waitForReady({
    timeoutMs: state.context.readinessTimeoutMs,
    intervalMs: io.readinessIntervalMs ?? READY_POLL_INTERVAL_MS,
  });
  if (readyResult.kind !== "healthy") {
    state.failure = readyResult;
    await showBackendFailurePage(state, readyResult);
    return;
  }

  state.backendUrl = readyResult.url;
  // ★ worker 与后端并行：后端就绪后再给它最多 2 s 的提前量（不因 worker 拖首屏）。
  await waitAtMost(ttsWorkerLaunch, TTS_WORKER_START_WAIT_MS);
  // ★ 后端已就绪 ⇒ 拉起脑并告知它地址（与界面加载并行，不阻塞首屏）。
  if (opencodePlan !== null) {
    void launchOpenCode(state, io, opencodePlan).catch((error) => {
      state.logger.error("opencode 启动/告知失败（不阻断界面）", error);
    });
  }
  await loadApplication(state);
}

function startApplication(electronModule = loadElectronModule(), io = createSystemIo()) {
  // P-238：logger 要在拿单实例锁之前就落盘（启动/退出顺序都可审计）。
  // `io.logDir` 是测试注入缝；生产走 `resolveLogDir`（与 resolveDataRoots 同源）。
  let logDir = null;
  let logDirError = null;
  try {
    logDir =
      typeof io.logDir === "string" && io.logDir.trim() !== ""
        ? io.logDir.trim()
        : resolveLogDir(electronModule.app);
  } catch (error) {
    logDirError = error;
  }
  const logger = createLogger({ logDir, fsImpl: io.fsImpl ?? fs });
  if (logDirError !== null) {
    // Why 不静默：日志落点确定不了本身就是排障线索，必须在 console 说一次。
    logger.warn("无法确定主进程日志目录（日志仅输出到控制台）", logDirError);
  }

  const state = {
    electronModule,
    io,
    logger,
    platform: io.platform ?? process.platform,
    mainWindow: null,
    hasHandledLoadFailure: false,
    mode: null,
    webDistDir: null,
    backend: null,
    backendUrl: null,
    // 脑（opencode）：进程句柄 / 规划出的 URL / 是否就绪 / 是否已停（退出幂等用）。
    opencode: null,
    opencodeUrl: null,
    opencodeReady: false,
    opencodeStopped: false,
    // 模型凭据保险箱（P-412）：主进程句柄；渲染层只经 IPC status/save/clear。
    credentialVault: null,
    // 本地 TTS worker：进程句柄 / 是否就绪 / 是否已停（退出幂等）/ 是否复用了已在跑的。
    ttsWorker: null,
    ttsWorkerReady: false,
    ttsWorkerStopped: false,
    ttsWorkerReused: false,
    context: null,
    failure: null,
    failureShown: false,
    backendStopped: false,
    stopping: false,
    quitting: false,
  };

  const { app, protocol } = electronModule;

  // 私有协议必须在 ready 之前登记（Electron 的硬性时序）。
  protocol.registerSchemesAsPrivileged(APP_SCHEME_PRIVILEGES);

  const hasSingleInstanceLock = app.requestSingleInstanceLock();
  if (!hasSingleInstanceLock) {
    state.logger.info("已有实例在运行，本次启动直接退出");
    app.quit();
    return state;
  }

  registerProcessLifecycle(state);
  // Why 拿锁之后才注册：第二实例直接退出，不该在它进程里留 IPC 处理器。
  registerPathPickIpc(electronModule, state.logger, () => state.mainWindow);
  registerPathSaveIpc(electronModule, state.logger, () => state.mainWindow);
  registerOpenComfyUiEditorIpc(electronModule, state.logger, () => state.mainWindow);

  app
    .whenReady()
    .then(() => runWhenReady(state))
    .catch((error) => {
      state.logger.error("应用启动失败", error);
      electronModule.dialog.showErrorBox(
        `${APP_TITLE} 启动失败`,
        String(error instanceof Error ? error.message : error),
      );
      app.quit();
    });

  return state;
}

/**
 * 真实入口判据：**不是** `require.main === module`。
 *
 * ★ 2026-10-19 实测（Electron 44.9.0）：主进程入口脚本里 `require.main` 为 `undefined`、
 *   `module.parent` 为 `null`——若按 Node 的常规判据守门，应用会「启动了但什么都不做」
 *   （进程在、无窗口、无日志）。可靠判据是 `process.versions.electron`：Electron 里存在，
 *   `node --test` 里不存在。撤法：如果将来 Electron 改成标准主模块语义，这条仍成立。
 */
if (typeof process.versions.electron === "string") {
  startApplication();
}

module.exports = {
  STARDUST_ASSISTANT_API_KEY_ENV,
  MAIN_LOG_BACKUP_COUNT,
  MAIN_LOG_FILE_NAME,
  MAIN_LOG_MAX_BYTES,
  OPEN_COMFYUI_EDITOR_CHANNEL,
  OPENCODE_ASSISTANT_API_KEY_PLACEHOLDER,
  PICK_DIRECTORY_CHANNEL,
  PICK_SAVE_FILE_CHANNEL,
  buildBackendFailureMessage,
  buildDefaultArchiveFileName,
  buildErrorPageHtml,
  buildOpenCodeRuntimeConfig,
  createLogger,
  ensureArchiveSavePath,
  isAllowedComfyUiEditorUrl,
  loadOpenCodeConfig,
  planWorkflowSeedDecisions,
  probeProductDirectory,
  redactSensitiveText,
  registerCredentialBroker,
  registerOpenComfyUiEditorIpc,
  registerPathPickIpc,
  registerPathSaveIpc,
  resolveCredentialVaultPath,
  resolveBackendExeCandidates,
  resolveComfyuiBasePython,
  resolveDataRoots,
  resolveLogDir,
  resolveOpenCodeConfigPath,
  resolveRunMode,
  resolveWebDistDir,
  runVelopackStartupHooks,
  seedRuntimeBundle,
  selectUsableProductDir,
  startApplication,
  writeOpenCodeRuntimeConfig,
};
