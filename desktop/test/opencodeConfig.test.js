"use strict";

/**
 * 产品 agent 配置契约（P-226 Stage 2）：`opencode/assistant.json` + 运行时派生 MCP 配置。
 *
 * 这份配置决定随箱 opencode 的**实际身份**：`default_agent` 指向产品 agent，
 * 内置 build/plan/explore/general 必须禁用，agent 的 system prompt 不许出现
 * 底层运行时/开源组件/模型供应商的名字与自述（否则模型会自称 opencode）。
 *
 * 判据来源：P226 身份与调用链勘察（2026-10-24，不入本仓）§4.1 / §4.3 / §5.2。
 * `tools` 的**合并不是替换**（勘察 §2.5 实测）：只写几个工具的 false 会漏掉
 * glob/grep/websearch/skill，必须写 `"*": false` 一次关干净。
 *
 * P-357 边界变更（2026-10-29）：**唯一例外是 `skill: true`**——技能改由运行时
 * 自带的 `skill` 工具加载（它读 `skills.paths` 与系统提示里的技能清单），
 * 不再靠模型读 `SKILL.md`。⚠️ 键序承重：`"*"` 必须在前、`"skill"` 在后
 * （反了会被通配遮住，实测过）。
 *
 * 本文件分两层：
 *   1. 纯 JSON 契约（任何机器都能跑）；
 *   2. 真机探针（本机存在随箱 opencode.exe 时才跑）：`agent list` + `debug agent`
 *      证明这份配置被 1.18.18 **实际解析**（不存在则跳过，并在回执里写「未跑」）。
 */

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {
  STARDUST_ASSISTANT_API_KEY_ENV,
  OPENCODE_ASSISTANT_API_KEY_PLACEHOLDER,
  buildOpenCodeRuntimeConfig,
  writeOpenCodeRuntimeConfig,
} = require("../main.js");
const { buildOpenCodeEnv } = require("../backend.js");

// P-412 lane 1：助手 provider 的假凭据（测试只用 sk-test-...，不得出现真实凭据）。
const ASSISTANT_PROVIDER = Object.freeze({
  id: "acme",
  name: "Acme Cloud",
  protocol: "openai-compatible",
  baseUrl: "https://api.acme.test/v1/",
  models: ["acme-chat", "acme-fast"],
});
const ASSISTANT_DEFAULT_MODEL = "acme-chat";

const PROJECT_DIR = path.resolve(__dirname, "..", "..");
const CONFIG_PATH = path.join(PROJECT_DIR, "opencode", "assistant.json");
// P-473：MCP 工具侧长尾等待上限的**唯一真相**在 Python 源码里；桌面超时必须高于它。
const MCP_TOOLS_SOURCE_DIR = path.join(PROJECT_DIR, "src", "mcp_server", "tools");
// Why 60s 余量：超时若刚好压着工具侧上限，MCP 帧传输/序列化开销也会把成功判成失败。
const MCP_TOOL_TIMEOUT_MINIMUM_MARGIN_MS = 60000;
const OPENCODE_EXE = path.join(PROJECT_DIR, "packaging", "opencode", "opencode.exe");
// 探针用的开发态 MCP 命令：`python packaging/launcher.py --mcp` 走的是随包 exe
// `canvas-gateway.exe --mcp` 的**同一条早分流**（launcher.main 的 MCP_FLAG 分支）。
// 打包 exe 未构建时这是唯一能真跑起来的等价物。
const PROBE_PYTHON_EXE = path.join(PROJECT_DIR, ".venv312", "Scripts", "python.exe");
const PROBE_LAUNCHER_SCRIPT = path.join(PROJECT_DIR, "packaging", "launcher.py");
const PROBE_SRC_DIR = path.join(PROJECT_DIR, "src");
const PROBE_GATEWAY_BASE_URL = "http://127.0.0.1:8001";
// opencode 的 TUI 输出带 ANSI 色码；判据只看纯文本。
const ANSI_ESCAPE_PATTERN = /\x1b\[[0-9;]*m/g;

// 禁词（勘察 §4.3）：prompt 里连否定句也不写——负向提示会把禁词喂回模型。
const FORBIDDEN_PROMPT_PATTERNS = [
  /open\s*code/i,
  /coding agent/i,
  /\bCLI tool\b/i,
  /software engineering/i,
];
// 能力词：至少覆盖两项，证明「画布/项目/素材/生成」的边界写进了 prompt。
const CAPABILITY_KEYWORDS = ["画布", "项目", "素材", "生成"];
// Stage 2 已接 MCP：prompt 必须把「以工具返回为准」写进能力边界，并保留失败时的诚实退路。
const TOOL_BOUNDARY_PATTERNS = [/以工具返回为准/, /没有工具或工具调用失败/];

// P-226：`tools` 只关不启（内置工具全 false），MCP 工具改用 `permission` 逐项 allow。
// 工具 id 的拼法是 `<运行时 mcp 配置键>_<MCP 工具名>`；运行时键是 `canvas`
// （desktop/main.js 的 OPENCODE_MCP_SERVER_NAME），所以前缀是 `canvas_`，不是旧探针
// 那套以服务器名为前缀的写法。0.3.5 创作主链要求现有 36 件既有对应工具＋10 件自造创作工具全部可达，仍逐名放行。
const CANVAS_MCP_ALLOWED_TOOL_IDS = Object.freeze([
  "canvas_get_model_concurrency",
  "canvas_generate_image",
  "canvas_generate_video",
  "canvas_generate_audio_speech",
  "canvas_list_capabilities",
  "canvas_select_image_recipe",
  "canvas_audio_meta",
  "canvas_media_transcribe",
  "canvas_voice_prepare",
  "canvas_subtitle_format",
  "canvas_ffmpeg",
  "canvas_merge_videos",
  "canvas_image_remove_background",
  "canvas_canvas_list_nodes",
  "canvas_canvas_get_node",
  "canvas_canvas_grep_text",
  "canvas_canvas_read_text",
  "canvas_canvas_apply_text_edits",
  "canvas_canvas_group_nodes",
  "canvas_canvas_group_recent_outputs",
  "canvas_canvas_write_node",
  "canvas_canvas_ungroup_node",
  "canvas_memory",
  "canvas_list_comfyui_template",
  "canvas_list_comfyui_workflow",
  "canvas_get_comfyui_workflow",
  "canvas_run_comfyui_workflow",
  "canvas_edit_comfyui_workflow",
  "canvas_save_comfyui_workflow",
  "canvas_save_comfyui_run_as_workflow",
  "canvas_get_comfyui_run_status",
  "canvas_add_comfyui_workflow",
  "canvas_open_comfyui",
  "canvas_asset_center_search",
  "canvas_asset_center_use_entity",
  "canvas_web_media",
  "canvas_read_manual",
  "canvas_project",
  "canvas_asset_lineage",
  "canvas_asset_import",
  "canvas_node",
  "canvas_execution_snapshot",
  "canvas_plan",
  "canvas_workflow_preflight",
  "canvas_generation_record",
  "canvas_media_edit",
  "canvas_generation_history",
  "canvas_edit_history",
  "canvas_edit_undo",
  "canvas_model_directories",
  "canvas_model_directory_edit",
  "canvas_model_packs",
  "canvas_model_pack_edit",
  "canvas_comfyui_runtime",
  "canvas_comfyui_runtime_edit",
  "canvas_project_assets",
  "canvas_project_asset_edit",
  "canvas_workflow_delete",
  "canvas_workflow_metadata_edit",
  "canvas_project_archive",
]);

function readConfig() {
  return JSON.parse(fs.readFileSync(CONFIG_PATH, "utf8"));
}

/**
 * 从 Python 源码读一个 deadline 常量的秒数（形如 `NAME: Final = 3300.0`）。
 * Why 读源码而不是在测试里复制数字：数字一复制就有两份真相，工具侧调大而桌面没跟时
 * 测试仍绿——正是要防的漂移。
 */
function readPythonDeadlineSeconds(fileName, constantName) {
  const sourcePath = path.join(MCP_TOOLS_SOURCE_DIR, fileName);
  let source;
  try {
    source = fs.readFileSync(sourcePath, "utf8");
  } catch (error) {
    assert.fail(`读取工具侧等待上限失败：${sourcePath}（${error.message}）`);
  }
  const definitionPattern = new RegExp(
    `^${constantName}\\s*(?::\\s*[^=\\n]+)?=\\s*([0-9]+(?:\\.[0-9]+)?)`,
    "m",
  );
  const match = source.match(definitionPattern);
  assert.ok(match, `${fileName} 里找不到 ${constantName} 的数值定义（格式是否变了？）`);
  return Number(match[1]);
}

// ══════════════════════════════════════════════════════════════════════
// 1. 纯 JSON 契约
// ══════════════════════════════════════════════════════════════════════

test("产品配置：default_agent 指向 primary agent，内置四个 agent 全部禁用", () => {
  const config = readConfig();
  assert.equal(config.default_agent, "media-agent", "agent id 必须与网关常量一致");

  const agent = config.agent?.[config.default_agent];
  assert.ok(agent, `default_agent 在 agent 表里不存在：${config.default_agent}`);
  assert.equal(agent.mode, "primary");

  for (const builtin of ["build", "plan", "explore", "general"]) {
    assert.equal(
      config.agent?.[builtin]?.disable,
      true,
      `${builtin} 必须禁用（否则用户/模型还能落到内置 agent）`,
    );
  }
});

test("产品配置：prompt 是 Stardust 画布助手身份，不含运行时/供应商自述", () => {
  const config = readConfig();
  const prompt = config.agent?.[config.default_agent]?.prompt;
  assert.equal(typeof prompt, "string");
  assert.ok(prompt.trim().length > 0, "prompt 不能为空");

  assert.match(prompt, /Stardust/, "身份句必须出现产品名");
  assert.match(prompt, /画布助手/, "身份句必须写「画布助手」");

  const covered = CAPABILITY_KEYWORDS.filter((keyword) => prompt.includes(keyword));
  assert.ok(covered.length >= 2, `能力边界至少覆盖两项，实际：${covered.join("、")}`);

  for (const pattern of FORBIDDEN_PROMPT_PATTERNS) {
    assert.doesNotMatch(prompt, pattern, `prompt 不许出现禁词：${pattern}`);
  }

  assert.ok(
    TOOL_BOUNDARY_PATTERNS.some((pattern) => pattern.test(prompt)),
    "Stage 2 已接 MCP：prompt 必须写明以工具返回为准，并保留失败退路",
  );
});

test("产品配置：tools 用 \"*\": false 一次关干净，唯一例外是 skill", () => {
  const config = readConfig();
  const tools = config.agent?.[config.default_agent]?.tools;
  assert.ok(tools && typeof tools === "object", "tools 必须是对象");
  assert.equal(tools["*"], false, "必须用通配符一次关闭全部内置工具");
  // P-357 边界变更：只允许 skill 重开（它才是技能的加载通道）。
  const enabled = Object.entries(tools)
    .filter(([, value]) => value !== false)
    .map(([name]) => name);
  assert.deepEqual(enabled, ["skill"], `除 skill 外不许重开内置工具，实际：${enabled}`);
  // 键序承重：`"*"` 在前、`"skill"` 在后——反了 skill 会被通配遮住（实测过）。
  assert.deepEqual(Object.keys(tools), ["*", "skill"], "tools 键序必须是 \"*\" 在 \"skill\" 前");
});

test("产品配置：prompt 用 skill 工具加载技能，不再教读 SKILL.md/目录自找", () => {
  const config = readConfig();
  const prompt = config.agent?.[config.default_agent]?.prompt;
  assert.match(prompt, /`skill` 工具/, "必须明确写出用 `skill` 工具加载技能");
  assert.match(prompt, /技能是说明文件/, "保留「技能是说明文件」的定性");
  assert.doesNotMatch(prompt, /SKILL\.md/, "不再教模型自己去读 SKILL.md");
  assert.doesNotMatch(prompt, /Movies\/Hub\/skills/, "技能目录由运行时注入，不再写进 prompt");
});

test("产品配置：permission 逐名放行现有 60 个创作 MCP 工具，禁止通配 allow", () => {
  const config = readConfig();
  const permission = config.agent?.[config.default_agent]?.permission;
  assert.ok(
    permission && typeof permission === "object" && !Array.isArray(permission),
    "permission 必须是对象（MCP 工具放行写在 permission，不写进 tools）",
  );

  assert.deepEqual(
    Object.keys(permission).sort(),
    [...CANVAS_MCP_ALLOWED_TOOL_IDS].sort(),
    "permission 必须恰好放行 60 个创作 MCP 工具（工具 id = mcp 配置键 canvas + 工具名）",
  );
  for (const [toolId, action] of Object.entries(permission)) {
    assert.equal(action, "allow", `permission.${toolId} 必须是 allow`);
  }
  // Why 单独断言：`"*": "allow"` 会把 tools 的 `"*": false` 覆盖掉，重开 bash/read/write。
  assert.equal(
    "*" in permission,
    false,
    "禁止 permission 通配 allow（会覆盖 tools 的 \"*\": false，重开内置工具）",
  );
});

test("产品配置：静态配置不写 mcp（由运行时派生）", () => {
  const config = readConfig();
  assert.equal("mcp" in config, false, "静态件只保身份；MCP 命令/端口随机器变化，必须在运行时派生");
});

test("运行时配置：在静态配置上派生 mcp.canvas，且不改入参", () => {
  const base = readConfig();
  const runtime = buildOpenCodeRuntimeConfig(base, {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001/",
  });
  assert.equal(runtime.mcp.canvas.type, "local");
  assert.deepEqual(runtime.mcp.canvas.command, [
    "C:\\apps\\backend\\canvas-gateway.exe",
    "--mcp",
  ]);
  assert.equal(runtime.mcp.canvas.environment.STARDUST_CANVAS_BASE_URL, "http://127.0.0.1:8001");
  assert.equal(runtime.mcp.canvas.enabled, true);
  assert.equal(runtime.mcp.canvas.timeout, 3600000);
  assert.equal(runtime.agent["media-agent"].prompt, base.agent["media-agent"].prompt);
  assert.equal("mcp" in base, false, "派生配置不许改静态入参");
});

// P-473 根因（2026-11-07）：`mcp.canvas.timeout` 是 agent 等**一次工具调用**的总预算。
// Why 两侧一起钉：生成类工具在工具侧内部等长尾（3300s 上限），桌面侧若只有 30s，
// agent 会在工具还没到上限时先收到超时，吃一次假失败再重试。只改一边、或以后把
// 桌面超时调回小值、或工具侧上限调大到超过桌面超时，这条用例先红。
test("运行时配置：mcp.canvas.timeout 必须高于 MCP 工具侧长尾等待上限", () => {
  const runtime = buildOpenCodeRuntimeConfig(readConfig(), {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
  });
  const longestDeadlineMs =
    Math.max(
      readPythonDeadlineSeconds("comfyui.py", "RUN_WAIT_DEADLINE_SECONDS"),
      readPythonDeadlineSeconds("generation.py", "GENERATION_WAIT_DEADLINE_SECONDS"),
    ) * 1000;
  const toolTimeoutMs = runtime.mcp.canvas.timeout;
  assert.ok(
    toolTimeoutMs > longestDeadlineMs,
    `桌面 MCP 超时 ${toolTimeoutMs}ms 必须大于工具侧最长等待 ${longestDeadlineMs}ms：` +
      "否则 agent 会在工具到上限前先收到超时，吃一次假失败再重试",
  );
  assert.ok(
    toolTimeoutMs - longestDeadlineMs >= MCP_TOOL_TIMEOUT_MINIMUM_MARGIN_MS,
    `桌面 MCP 超时与工具侧上限至少留 ${MCP_TOOL_TIMEOUT_MINIMUM_MARGIN_MS}ms 余量，` +
      `当前只差 ${toolTimeoutMs - longestDeadlineMs}ms`,
  );
});

test("运行时配置：skills.paths 原样写（后端给派生目录单路径，不反序）", () => {
  const base = readConfig();
  // P-357 阶段 1b：后端 `GET /api/skills/paths` 回**单元素**数组——一个派生根，
  // 里面同名技能已按我方首见胜合并成一份。opencode 的 `concurrency:"unbounded"`
  // 因此没有同名可抢；顺序不再是语义，本层不重排、不反序。
  const skillsPaths = [
    "C:\\Users\\u\\AppData\\Local\\StardustCanvas\\cache\\resolved-skills\\skills-0123456789abcdef",
  ];
  const runtime = buildOpenCodeRuntimeConfig(base, {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
    skillsPaths,
  });
  assert.deepEqual(
    runtime.skills.paths,
    skillsPaths,
    "后端给的顺序（单路径）必须原样落进运行时配置",
  );
  for (const directory of runtime.skills.paths) {
    assert.equal(path.isAbsolute(directory), true, `skills.paths 必须是绝对路径：${directory}`);
  }
  assert.equal("skills" in base, false, "派生配置不许改静态入参");
});

test("运行时配置：skillsPaths 非法（非数组/相对路径）响亮失败", () => {
  const base = readConfig();
  const mcp = {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
  };
  for (const bad of ["C:\\one", [""], ["relative\\skills"], [42], null]) {
    assert.throws(
      () => buildOpenCodeRuntimeConfig(base, { ...mcp, skillsPaths: bad }),
      /skillsPaths/,
      `skillsPaths=${JSON.stringify(bad)} 必须被拒绝`,
    );
  }
});

// ══════════════════════════════════════════════════════════════════════
// P-412 lane 1：助手 provider 注入（key 只写 env 占位，不写明文）
// ══════════════════════════════════════════════════════════════════════

test("运行时配置：无 assistantProvider 时输出与今日逐字相同（回归）", () => {
  const base = readConfig();
  const runtime = buildOpenCodeRuntimeConfig(base, {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
  });
  const expected = {
    ...JSON.parse(JSON.stringify(base)),
    mcp: {
      canvas: {
        type: "local",
        command: ["C:\\apps\\backend\\canvas-gateway.exe", "--mcp"],
        environment: { STARDUST_CANVAS_BASE_URL: "http://127.0.0.1:8001" },
        enabled: true,
        timeout: 3600000,
      },
    },
    skills: { paths: [] },
  };
  assert.equal(
    JSON.stringify(runtime),
    JSON.stringify(expected),
    "未配置助手 provider 时，派生结果必须与改动前逐字相同（键序也算）",
  );
  assert.equal("provider" in runtime, false);
  assert.equal("model" in runtime, false);
});

test("运行时配置：assistantProvider 写成 opencode 形状，apiKey 逐字 env 占位", () => {
  const base = readConfig();
  const runtime = buildOpenCodeRuntimeConfig(base, {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
    assistantProvider: ASSISTANT_PROVIDER,
    defaultModel: ASSISTANT_DEFAULT_MODEL,
  });

  assert.equal(runtime.model, "acme/acme-chat", "顶层 model 必须是 provider/model");
  const provider = runtime.provider.acme;
  assert.equal(provider.npm, "@ai-sdk/openai-compatible");
  assert.equal(provider.name, "Acme Cloud");
  assert.equal(provider.options.baseURL, "https://api.acme.test/v1", "baseUrl 去掉尾斜杠");
  assert.equal(
    provider.options.apiKey,
    "{env:STARDUST_ASSISTANT_API_KEY}",
    "apiKey 必须逐字写 env 占位，不写明文",
  );
  assert.equal(provider.options.apiKey, OPENCODE_ASSISTANT_API_KEY_PLACEHOLDER);
  assert.equal(STARDUST_ASSISTANT_API_KEY_ENV, "STARDUST_ASSISTANT_API_KEY");
  assert.deepEqual(Object.keys(provider.models), ["acme-chat", "acme-fast"]);
  assert.equal(provider.models["acme-chat"].name, "acme-chat");
  assert.equal("apiKey" in provider, false, "apiKey 只许出现在 options 里");
  // 派生件里不得出现任何真 key 的痕迹（本用例根本没传 key）。
  assert.doesNotMatch(JSON.stringify(runtime), /sk-(test|live|proj)-/);
});

test("运行时配置：anthropic 协议映射 @ai-sdk/anthropic，保留已存在的 provider", () => {
  const base = {
    ...readConfig(),
    provider: { existing: { npm: "@ai-sdk/openai", name: "Existing" } },
    model: "existing/legacy",
  };
  const runtime = buildOpenCodeRuntimeConfig(base, {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
    assistantProvider: { ...ASSISTANT_PROVIDER, protocol: "anthropic" },
    defaultModel: ASSISTANT_DEFAULT_MODEL,
  });
  assert.equal(runtime.provider.acme.npm, "@ai-sdk/anthropic");
  assert.deepEqual(runtime.provider.existing, {
    npm: "@ai-sdk/openai",
    name: "Existing",
  });
  assert.equal(runtime.model, "acme/acme-chat");
  assert.equal(base.model, "existing/legacy", "派生配置不许改静态入参");
});

test("运行时配置：assistantProvider/defaultModel 非法组合响亮失败", () => {
  const base = readConfig();
  const mcp = {
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
  };
  const cases = [
    { assistantProvider: ASSISTANT_PROVIDER },
    { defaultModel: ASSISTANT_DEFAULT_MODEL },
    { assistantProvider: null, defaultModel: ASSISTANT_DEFAULT_MODEL },
    { assistantProvider: ASSISTANT_PROVIDER, defaultModel: "" },
    { assistantProvider: ASSISTANT_PROVIDER, defaultModel: "missing-model" },
    { assistantProvider: { ...ASSISTANT_PROVIDER, protocol: "openai" }, defaultModel: "acme-chat" },
    { assistantProvider: { ...ASSISTANT_PROVIDER, baseUrl: "http://remote.example.com" }, defaultModel: "acme-chat" },
    { assistantProvider: { ...ASSISTANT_PROVIDER, models: [] }, defaultModel: "acme-chat" },
    { assistantProvider: { ...ASSISTANT_PROVIDER, id: "" }, defaultModel: "acme-chat" },
    { assistantProvider: "acme", defaultModel: "acme-chat" },
  ];
  for (const options of cases) {
    assert.throws(
      () => buildOpenCodeRuntimeConfig(base, { ...mcp, ...options }),
      /assistantProvider|defaultModel/,
      `必须拒绝：${JSON.stringify(options)}`,
    );
  }
});

test("运行时配置：写盘保留 assistant provider 与顶层 model，文件不含明文 key", () => {
  const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-opencode-provider-"));
  const runtimePath = path.join(tempDir, "opencode-runtime.json");
  try {
    const result = writeOpenCodeRuntimeConfig({
      baseConfigPath: CONFIG_PATH,
      runtimeConfigPath: runtimePath,
      mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
      gatewayBaseUrl: "http://127.0.0.1:8001",
      assistantProvider: ASSISTANT_PROVIDER,
      defaultModel: ASSISTANT_DEFAULT_MODEL,
    });
    assert.equal(result.ok, true, result.message);
    const raw = fs.readFileSync(runtimePath, "utf8");
    const written = JSON.parse(raw);
    assert.equal(written.model, "acme/acme-chat");
    assert.equal(written.provider.acme.options.apiKey, "{env:STARDUST_ASSISTANT_API_KEY}");
    assert.doesNotMatch(raw, /sk-(test|live|proj)-/);
  } finally {
    fs.rmSync(tempDir, { recursive: true, force: true });
  }
});

test("子进程 env：固定 OPENCODE_DISABLE_EXTERNAL_SKILLS=1（父环境改不动）", () => {
  const env = buildOpenCodeEnv(
    {
      username: "u",
      password: "p",
      binaryPath: "C:\\app\\opencode.exe",
      userProfile: "C:\\Users\\u",
    },
    {
      USERPROFILE: "C:\\Users\\u",
      PATH: "C:\\Windows",
      // 父环境里的值不许透传——外部技能开关是产品决定，不是用户输入。
      OPENCODE_DISABLE_EXTERNAL_SKILLS: "0",
    },
  );
  assert.equal(env.OPENCODE_DISABLE_EXTERNAL_SKILLS, "1");
});

test("运行时配置：写盘成功且保留产品 agent 身份；非法输入响亮失败", () => {
  const base = readConfig();
  const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-opencode-runtime-"));
  const runtimePath = path.join(tempDir, "opencode-runtime.json");
  const result = writeOpenCodeRuntimeConfig({
    baseConfigPath: CONFIG_PATH,
    runtimeConfigPath: runtimePath,
    mcpExecutablePath: "C:\\apps\\backend\\canvas-gateway.exe",
    gatewayBaseUrl: "http://127.0.0.1:8001",
    skillsPaths: [
      "C:\\Users\\u\\AppData\\Local\\StardustCanvas\\cache\\resolved-skills\\skills-0123456789abcdef",
    ],
  });
  assert.equal(result.ok, true, result.message);
  const written = JSON.parse(fs.readFileSync(runtimePath, "utf8"));
  assert.equal(written.default_agent, base.default_agent);
  assert.equal(written.mcp.canvas.command[1], "--mcp");
  assert.deepEqual(written.skills.paths, [
    "C:\\Users\\u\\AppData\\Local\\StardustCanvas\\cache\\resolved-skills\\skills-0123456789abcdef",
  ]);
  assert.throws(
    () => buildOpenCodeRuntimeConfig(base, { mcpExecutablePath: "", gatewayBaseUrl: "http://127.0.0.1:8001" }),
    /MCP executable/,
  );
  assert.throws(
    () => buildOpenCodeRuntimeConfig(base, { mcpExecutablePath: "C:\\x.exe", gatewayBaseUrl: "not-a-url" }),
    /gatewayBaseUrl/,
  );
  fs.rmSync(tempDir, { recursive: true, force: true });
});

test("打包契约：⑧ 步拷贝 assistant.json，布局断言校验同一份文件", () => {
  const buildScript = fs.readFileSync(
    path.join(PROJECT_DIR, "packaging", "build_desktop.ps1"),
    "utf8",
  );
  assert.match(
    buildScript,
    /Copy-Item -LiteralPath \$OpenCodeConfigSource -Destination \$OpenCodeConfigTarget/,
    "build_desktop.ps1 必须把产品配置拷进 resources\\opencode",
  );

  const verifyScript = fs.readFileSync(
    path.join(PROJECT_DIR, "packaging", "verify_desktop_layout.ps1"),
    "utf8",
  );
  assert.match(
    verifyScript,
    /Test-OpenCodeAssistantConfig "resources\\opencode\\assistant\.json"/,
    "verify_desktop_layout.ps1 必须断言产品配置（存在/JSON 可解析/关键键）",
  );
  // 静态件不写 mcp：出现 mcp 通常意味着打包机绝对路径被带进客户机。
  assert.match(
    verifyScript,
    /mcp 不许出现在静态件/,
    "verify_desktop_layout.ps1 必须拒绝静态 assistant.json 里的 mcp 键",
  );
});

test("打包契约：后端 exe 的 --mcp 分流随包（launcher + Nuitka include）", () => {
  const launcher = fs.readFileSync(
    path.join(PROJECT_DIR, "packaging", "launcher.py"),
    "utf8",
  );
  assert.match(launcher, /MCP_FLAG = "--mcp"/, "launcher.py 必须有 --mcp 开关常量");
  assert.match(
    launcher,
    /from mcp_server\.__main__ import main as run_mcp_server/,
    "launcher.py 的 --mcp 必须转到 mcp_server 的 stdio 入口",
  );
  assert.match(
    launcher,
    /raw_argv = sys\.argv\[1:\] if argv is None else argv[\s\S]{0,200}MCP_FLAG in raw_argv/,
    "--mcp 必须在 require 工作区之前早分流（MCP 模式没有工作区参数）",
  );

  const buildScript = fs.readFileSync(
    path.join(PROJECT_DIR, "packaging", "build_backend.ps1"),
    "utf8",
  );
  // Why 显式 include：`_run_mcp` 是函数内 import，漏编的症状是 --mcp 启动即
  // ModuleNotFoundError，而网关模式照常工作（假绿）。
  assert.match(
    buildScript,
    /"--include-package=mcp_server"/,
    "build_backend.ps1 必须 include mcp_server（否则 exe 的 --mcp 模式缺包）",
  );
  assert.match(
    buildScript,
    /"--include-package=mcp"/,
    "build_backend.ps1 必须 include mcp SDK",
  );
  assert.match(
    buildScript,
    /import mcp_server\.server; import mcp\.server/,
    "build_backend.ps1 必须有 MCP 预检（缺 mcp extra 时早响，而不是等 Nuitka 的英文报错）",
  );
});

// ══════════════════════════════════════════════════════════════════════
// 2. 真机探针（本机有随箱 opencode 才跑）
// ══════════════════════════════════════════════════════════════════════

test(
  "真机探针：opencode 1.18.18 实际解析产品 agent（agent list + debug agent）",
  { skip: !fs.existsSync(OPENCODE_EXE) && "本机无随箱 opencode.exe（未跑）" },
  () => {
    const homeDir = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-opencode-config-"));
    const env = {
      ...process.env,
      USERPROFILE: homeDir,
      HOME: homeDir,
      XDG_CONFIG_HOME: path.join(homeDir, ".config"),
      OPENCODE_CONFIG: CONFIG_PATH,
    };
    try {
      const listOutput = execFileSync(OPENCODE_EXE, ["agent", "list"], {
        env,
        encoding: "utf8",
        timeout: 120000,
        windowsHide: true,
      });
      const listLines = listOutput.split(/\r?\n/);
      assert.ok(
        listLines.includes("media-agent (primary)"),
        `agent list 里必须有 media-agent (primary)：\n${listOutput.slice(0, 2000)}`,
      );
      for (const builtin of ["build", "plan", "explore", "general"]) {
        assert.equal(
          listLines.includes(`${builtin} (primary)`),
          false,
          `${builtin} 仍然出现在 agent list 里`,
        );
      }

      const debugOutput = execFileSync(OPENCODE_EXE, ["debug", "agent", "media-agent"], {
        env,
        encoding: "utf8",
        timeout: 120000,
        windowsHide: true,
      });
      const resolved = JSON.parse(debugOutput);
      assert.equal(resolved.mode, "primary");
      assert.match(resolved.prompt, /Stardust/);
      assert.ok(resolved.tools && typeof resolved.tools === "object");
      // P-357：唯一允许可用的是 skill；其余内置工具必须仍被 "*": false 关死。
      const enabledTools = Object.entries(resolved.tools)
        .filter(([, enabled]) => enabled !== false)
        .map(([name]) => name);
      assert.deepEqual(
        enabledTools,
        ["skill"],
        `解析后的工具表只许 skill 可用，实际：${enabledTools.join(",")}`,
      );
    } finally {
      fs.rmSync(homeDir, { recursive: true, force: true });
    }
  },
);

test(
  "真机探针：运行时派生配置里的 canvas MCP 能 connected（opencode mcp list）",
  {
    skip:
      (!fs.existsSync(OPENCODE_EXE) && "本机无随箱 opencode.exe（未跑）") ||
      (!fs.existsSync(PROBE_PYTHON_EXE) && "本机无 .venv312（未跑）") ||
      (!fs.existsSync(PROBE_LAUNCHER_SCRIPT) && "缺 packaging/launcher.py（未跑）"),
  },
  () => {
    const workDir = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-opencode-mcp-"));
    const runtimePath = path.join(workDir, "opencode-runtime.json");
    // 配置的每个键都由生产函数给出（type/command/environment/enabled/timeout 同形）；
    // 唯一差异是可执行文件——打包 exe 未构建时用 launcher.py 的 `--mcp` 早分流代跑。
    const runtimeConfig = buildOpenCodeRuntimeConfig(readConfig(), {
      mcpExecutablePath: PROBE_PYTHON_EXE,
      gatewayBaseUrl: PROBE_GATEWAY_BASE_URL,
    });
    runtimeConfig.mcp.canvas.command = [
      PROBE_PYTHON_EXE,
      PROBE_LAUNCHER_SCRIPT,
      "--mcp",
    ];
    runtimeConfig.mcp.canvas.environment.PYTHONPATH = PROBE_SRC_DIR;
    fs.writeFileSync(runtimePath, `${JSON.stringify(runtimeConfig, null, 2)}\n`, "utf8");

    const homeDir = fs.mkdtempSync(path.join(os.tmpdir(), "stardust-opencode-mcp-home-"));
    const env = {
      ...process.env,
      USERPROFILE: homeDir,
      HOME: homeDir,
      XDG_CONFIG_HOME: path.join(homeDir, ".config"),
      OPENCODE_CONFIG: runtimePath,
    };
    try {
      const output = execFileSync(OPENCODE_EXE, ["mcp", "list"], {
        env,
        encoding: "utf8",
        timeout: 120000,
        windowsHide: true,
      });
      const plain = output.replace(ANSI_ESCAPE_PATTERN, "");
      assert.match(
        plain,
        /canvas\s+connected/,
        `mcp list 必须显示 canvas connected（配置未被接受或 MCP 起不来）：\n${plain.slice(0, 2000)}`,
      );
    } finally {
      fs.rmSync(homeDir, { recursive: true, force: true });
      fs.rmSync(workDir, { recursive: true, force: true });
    }
  },
);
