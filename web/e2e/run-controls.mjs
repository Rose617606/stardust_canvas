#!/usr/bin/env node
/**
 * 批次 13 一键起栈/跑控件 e2e（A/B 栈）——只动自己起的进程，透传退出码。
 * 依据：`W4-B13-CONTROL-TEST-DISPATCH-SPEC.md` §6 ＋ F7（2c 评审）。
 * 用法：`node e2e/run-controls.mjs --stack A [--runs 2] [--grep "@b13"]`（在 web/ 下）。
 * F7：`--runs N` 每轮新隔离根＋重启整套栈；上一轮收尾并确认端口释放后才起下一轮。
 * 缺省 `--grep "@b13"`；`--grep ""` 放开。收尾只杀自己起的进程树，不写死密钥/绝对路径。
 */
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
const HERE = path.dirname(fileURLToPath(import.meta.url));
const WEB_DIR = path.resolve(HERE, "..");
const REPO_DIR = path.resolve(WEB_DIR, "..");
const VITE_ENTRY = path.join(WEB_DIR, "node_modules", "vite", "bin", "vite.js");
const PLAYWRIGHT_ENTRY = path.join(WEB_DIR, "node_modules", "@playwright", "test", "cli.js");
const FAKE_COMFY_ENTRY = path.join(HERE, "support", "fake-comfy", "server.mjs");
const DEFAULT_SPECS = [
  "controls/canvas-run-gate.spec.ts",
  "controls/canvas-doc-merge.spec.ts",
  "controls/p346-blank-card.spec.ts",
  "canvas-bottom-toolbar.spec.ts",
  "controls/global-search.spec.ts",
  "controls/canvas-params-versions.spec.ts",
  "controls/editor-versions.spec.ts",
];
const READY_TIMEOUT_MS = 90_000;
const STACK_DOWN_TIMEOUT_MS = 20_000;
const POLL_INTERVAL_MS = 500;
function fail(message) {
  console.error(`[run-controls] ${message}`);
  process.exit(1);
}
function parseArgs(argv) {
  const options = {
    stack: "A",
    specs: DEFAULT_SPECS,
    grep: "@b13",
    runs: 1,
    gatewayPort: Number.parseInt(process.env.E2E_GATEWAY_PORT ?? "8897", 10),
    vitePort: Number.parseInt(process.env.E2E_VITE_PORT ?? "5247", 10),
    fakeComfyPort: Number.parseInt(process.env.E2E_FAKE_COMFY_PORT ?? "8870", 10),
    verbose: false,
  };
  const readValue = (index, flag) => {
    if (index + 1 >= argv.length) fail(`${flag} 缺值`);
    return argv[index + 1];
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    switch (arg) {
      case "--stack":
        options.stack = readValue(index, arg).toUpperCase();
        index += 1;
        break;
      case "--specs":
        options.specs = readValue(index, arg)
          .split(",")
          .map((item) => item.trim())
          .filter((item) => item !== "");
        index += 1;
        break;
      case "--grep":
        options.grep = readValue(index, arg);
        index += 1;
        break;
      case "--runs":
        options.runs = Number.parseInt(readValue(index, arg), 10);
        index += 1;
        break;
      case "--gateway-port":
        options.gatewayPort = Number.parseInt(readValue(index, arg), 10);
        index += 1;
        break;
      case "--vite-port":
        options.vitePort = Number.parseInt(readValue(index, arg), 10);
        index += 1;
        break;
      case "--fake-comfy-port":
        options.fakeComfyPort = Number.parseInt(readValue(index, arg), 10);
        index += 1;
        break;
      case "--verbose":
        options.verbose = true;
        break;
      case "--help":
        console.log(
          "用法: node e2e/run-controls.mjs [--stack A|B] [--specs a,b] [--grep 文本] " +
            "[--runs n] [--gateway-port n] [--vite-port n] [--fake-comfy-port n] [--verbose]\n" +
            '  缺省 --grep "@b13"（本单 13 条）；--grep "" 显式放开跑整文件。',
        );
        process.exit(0);
        break;
      default:
        fail(`未知参数：${arg}`);
    }
  }
  if (options.stack !== "A" && options.stack !== "B") fail(`--stack 只收 A/B，收到 ${options.stack}`);
  for (const [label, value] of [
    ["gateway-port", options.gatewayPort],
    ["vite-port", options.vitePort],
    ["fake-comfy-port", options.fakeComfyPort],
    ["runs", options.runs],
  ]) {
    if (!Number.isInteger(value) || value <= 0 || value > 65_535) fail(`${label} 非法：${value}`);
  }
  return options;
}
/** 解析 Python：`E2E_PYTHON` 优先，其次仓内 venv，最后 PATH 的 `python`。 */
function resolvePython() {
  const explicit = (process.env.E2E_PYTHON ?? "").trim();
  if (explicit !== "") return explicit;
  for (const candidate of [
    path.join(REPO_DIR, ".venv312", "Scripts", "python.exe"),
    path.join(REPO_DIR, ".venv", "Scripts", "python.exe"),
    path.join(REPO_DIR, ".venv312", "bin", "python"),
    path.join(REPO_DIR, ".venv", "bin", "python"),
  ]) {
    if (fs.existsSync(candidate)) return candidate;
  }
  return "python";
}
function logSink(filePath, prefix, verbose) {
  fs.writeFileSync(filePath, "", "utf8");
  return { filePath, prefix, verbose };
}
function attachLogs(child, target) {
  const write = (chunk) => {
    const text = chunk.toString();
    fs.appendFileSync(target.filePath, text, "utf8");
    if (target.verbose) process.stdout.write(`[${target.prefix}] ${text}`);
  };
  child.stdout?.on("data", write);
  child.stderr?.on("data", write);
}
function startProcess(label, command, args, options) {
  const child = spawn(command, args, {
    cwd: options.cwd,
    env: options.env,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
  });
  child.on("error", (error) => console.error(`[run-controls] ${label} 启动失败：${error.message}`));
  attachLogs(child, options.log);
  return child;
}
async function waitForHttp(url, accept, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (accept(response)) return response;
      lastError = new Error(`HTTP ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, POLL_INTERVAL_MS));
  }
  throw new Error(`等待 ${label} 就绪超时（${url}）：${lastError?.message ?? "unknown"}`);
}
/** 上一轮收尾后确认所有监听都已关闭（F7：同端口复用前必须等旧栈真死透）。 */
async function waitForStackDown(urls, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const up = await Promise.all(
      urls.map(async (url) => {
        try {
          await fetch(url, { signal: AbortSignal.timeout(1_000) });
          return true;
        } catch {
          return false;
        }
      }),
    );
    if (!up.some(Boolean)) return;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`上一轮栈在收尾后仍占用端口：${urls.join(" / ")}`);
}
function killTree(child) {
  if (child === null || child.exitCode !== null) return;
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
    return;
  }
  try {
    child.kill("SIGTERM");
  } catch {
    // 已经退出：无需处理。
  }
}
function normalizeSpecs(specs) {
  return specs.map((spec) => {
    const posix = spec.replace(/\\/g, "/");
    return posix.startsWith("e2e/") ? posix : `e2e/${posix}`;
  });
}
function runPlaywright(specs, grep, env, logPath, verbose, registerChild) {
  const args = [PLAYWRIGHT_ENTRY, "test", ...normalizeSpecs(specs), "--reporter=list"];
  if (grep !== "") args.push("--grep", grep);
  console.log(`[run-controls] playwright: ${args.slice(1).join(" ")}`);
  const child = spawn(process.execPath, args, {
    cwd: WEB_DIR,
    env,
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
  });
  registerChild(child);
  attachLogs(child, logSink(logPath, "playwright", verbose));
  return new Promise((resolve) => {
    child.on("close", (code) => resolve(code ?? 1));
  });
}
/** 每轮一套全新目录：ws/data/projects/logs/evidence 全不复用（F7）。 */
function createRunPaths(baseRoot, run) {
  const root = path.join(baseRoot, `run-${run}`);
  const paths = {
    root,
    workspaceDir: path.join(root, "ws"),
    canvasJson: path.join(root, "ws", "canvas.json"),
    logsDir: path.join(root, "logs"),
    evidenceDir: path.join(root, "evidence"),
  };
  fs.mkdirSync(paths.workspaceDir, { recursive: true });
  fs.mkdirSync(paths.logsDir, { recursive: true });
  fs.mkdirSync(paths.evidenceDir, { recursive: true });
  fs.writeFileSync(
    paths.canvasJson,
    JSON.stringify({ version: 1, mode: "workflow", nodes: [], edges: [] }, null, 2),
    "utf8",
  );
  return paths;
}
function buildGatewayEnv(paths, options) {
  const env = {
    ...process.env,
    PYTHONPATH: path.join(REPO_DIR, "src"),
    STARDUST_DATA_DIR: path.join(paths.root, "data"),
    STARDUST_LOG_DIR: paths.logsDir,
    STARDUST_PROJECTS_DIR: path.join(paths.root, "projects"),
    COMFYUI_WORKFLOW_DIR: path.join(paths.root, "comfyui-workflows"),
    COMFYUI_WORKSPACE_DIR: paths.workspaceDir,
    STARDUST_PLUGIN_DATA_DIR: path.join(paths.root, "plugin-data"),
    STARDUST_LICENSE_BASE_PATH: "/api",
  };
  // 两个写者栅栏身份变量必须不存在（空串会被网关判成半配而拒启）。
  delete env.STARDUST_WORKSPACE_INSTANCE_ID;
  delete env.STARDUST_WORKSPACE_GENERATION;
  if (options.stack === "B") env.COMFYUI_BASE_URL = `http://127.0.0.1:${options.fakeComfyPort}`;
  return env;
}
function buildE2eEnv(paths, options) {
  const env = {
    ...process.env,
    E2E_BASE_URL: `http://localhost:${options.vitePort}`,
    E2E_GATEWAY_URL: `http://127.0.0.1:${options.gatewayPort}`,
    E2E_CANVAS_JSON: paths.canvasJson,
    E2E_ISOLATION_ROOT: paths.root,
    E2E_DATA_DIR: path.join(paths.root, "data"),
    E2E_LOG_FILE: path.join(paths.logsDir, "backend.log"),
    E2E_EVIDENCE_PATH: paths.evidenceDir,
    E2E_GATEWAY_PORT: String(options.gatewayPort),
    E2E_VITE_PORT: String(options.vitePort),
  };
  if (options.stack === "B") {
    env.E2E_COMFY_URL = `http://127.0.0.1:${options.fakeComfyPort}`;
    env.E2E_FAKE_COMFY_PORT = String(options.fakeComfyPort);
  }
  return env;
}
/** 起一套栈（假 Comfy → 网关 → Vite），返回该轮的 E2E env。 */
async function startStack(paths, options, children, python) {
  if (options.stack === "B") {
    children.push(
      startProcess("fake-comfy", process.execPath, [FAKE_COMFY_ENTRY], {
        cwd: WEB_DIR,
        env: { ...process.env, FAKE_COMFY_PORT: String(options.fakeComfyPort) },
        log: logSink(path.join(paths.logsDir, "fake-comfy.log"), "fake-comfy", options.verbose),
      }),
    );
    await waitForHttp(
      `http://127.0.0.1:${options.fakeComfyPort}/system_stats`,
      (response) => response.status < 500,
      READY_TIMEOUT_MS,
      "假 ComfyUI",
    );
  }
  const gatewayCode = [
    "from pathlib import Path",
    "from server.entry import main",
    `main(Path(${JSON.stringify(paths.canvasJson)}), port=${options.gatewayPort})`,
  ].join("; ");
  children.push(
    startProcess("gateway", python, ["-c", gatewayCode], {
      cwd: REPO_DIR,
      env: buildGatewayEnv(paths, options),
      log: logSink(path.join(paths.logsDir, "gateway.log"), "gateway", options.verbose),
    }),
  );
  await waitForHttp(
    `http://127.0.0.1:${options.gatewayPort}/api/canvas`,
    (response) => response.status === 200,
    READY_TIMEOUT_MS,
    "网关 /api/canvas",
  );
  children.push(
    startProcess(
      "vite",
      process.execPath,
      [VITE_ENTRY, "--port", String(options.vitePort), "--strictPort"],
      {
        cwd: WEB_DIR,
        env: { ...process.env, CANVAS_GATEWAY_URL: `http://127.0.0.1:${options.gatewayPort}` },
        log: logSink(path.join(paths.logsDir, "vite.log"), "vite", options.verbose),
      },
    ),
  );
  await waitForHttp(
    `http://localhost:${options.vitePort}/`,
    (response) => response.status < 500,
    READY_TIMEOUT_MS,
    "Vite 页面",
  );
  return buildE2eEnv(paths, options);
}
function stackUrls(options) {
  const urls = [
    `http://127.0.0.1:${options.gatewayPort}/api/canvas`,
    `http://localhost:${options.vitePort}/`,
  ];
  if (options.stack === "B") urls.push(`http://127.0.0.1:${options.fakeComfyPort}/system_stats`);
  return urls;
}
async function main() {
  const options = parseArgs(process.argv.slice(2));
  const python = resolvePython();
  if (!fs.existsSync(python) && python !== "python") fail(`Python 不存在：${python}`);
  if (!fs.existsSync(PLAYWRIGHT_ENTRY)) fail(`Playwright CLI 不存在：${PLAYWRIGHT_ENTRY}`);
  if (!fs.existsSync(VITE_ENTRY)) fail(`Vite 不存在：${VITE_ENTRY}`);
  const baseRoot = fs.mkdtempSync(path.join(os.tmpdir(), "b13-controls-"));
  console.log(`[run-controls] stack=${options.stack} baseRoot=${baseRoot}`);
  console.log(`[run-controls] gateway=${options.gatewayPort} vite=${options.vitePort}`);
  console.log(`[run-controls] python=${python}`);
  console.log(`[run-controls] specs=${options.specs.join(",")}`);
  if (options.grep !== "") console.log(`[run-controls] grep=${options.grep}`);
  if (options.runs > 1) console.log(`[run-controls] runs=${options.runs}（每轮新隔离根＋重启整套栈）`);
  const children = [];
  let exitCode = 1;
  const cleanup = () => {
    for (const child of children.slice().reverse()) killTree(child);
    children.length = 0;
  };
  const onSignal = (signal) => {
    console.error(`[run-controls] 收到 ${signal}，收尾自己起的进程…`);
    cleanup();
    process.exit(130);
  };
  process.on("SIGINT", () => onSignal("SIGINT"));
  process.on("SIGTERM", () => onSignal("SIGTERM"));
  try {
    exitCode = 0;
    for (let run = 1; run <= options.runs; run += 1) {
      // F7：上一轮收尾并确认端口释放后，才起这一轮的全新栈；绝不共用脏 root。
      if (run > 1) await waitForStackDown(stackUrls(options), STACK_DOWN_TIMEOUT_MS);
      const paths = createRunPaths(baseRoot, run);
      console.log(`[run-controls] 第 ${run}/${options.runs} 轮：新隔离根 ${paths.root}`);
      try {
        const e2eEnv = await startStack(paths, options, children, python);
        const logPath = path.join(paths.logsDir, "playwright.log");
        const code = await runPlaywright(
          options.specs,
          options.grep,
          e2eEnv,
          logPath,
          options.verbose,
          (child) => children.push(child),
        );
        console.log(`[run-controls] 第 ${run} 轮退出码 ${code}`);
        if (code !== 0) {
          exitCode = code;
          break;
        }
      } finally {
        // 每轮收尾：只杀这一轮起的进程树，并清空列表防止下一轮误杀。
        cleanup();
      }
    }
  } catch (error) {
    console.error(`[run-controls] ${error instanceof Error ? error.message : String(error)}`);
    exitCode = 1;
  } finally {
    cleanup();
  }
  console.log(`[run-controls] 收尾完成；各轮隔离根与日志保留在 ${baseRoot}/run-N`);
  process.exit(exitCode);
}
await main();
