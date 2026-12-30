/**
 * 层 2 · 控件全量 · R25（尾数补漏：侧栏 2 ＋ 项目资产锚定 2 ＋ 加节点菜单重试 1 ＋
 * 错误边界 1 ＋ 原生播放器 5 ＋ `references-entry` 不可达取证）
 *
 * 派单：控件全量第六批派单（2026-10-17，不入本仓）（逐条坐标与判据）
 * 模板：控件测试派单模板与验收（2026-10-17，不入本仓）
 * 报告：本轮控件测试记录 r25（不入本仓）
 *
 * ## 真实环境（不 mock 客户端、不 `page.route`）
 * - 浏览器 → vite（5244）`/canvas-api` 代理 → `server.entry.main` 隔离网关（8894）；
 * - 真磁盘：画布 `canvas.json`、媒体夹具、锚定副本、ffmpeg 产物都在
 *   `E2E_ISOLATION_ROOT` 之下；
 * - 真 SQLite：`<workspace>/.stardust/index.sqlite`；
 * - 网关启动器先打 `server.__file__`（报告里回读落开发树）。
 *
 * ## 写路径隔离（e1 2026-10-17 硬边界）
 * 所有写路径都必须在 `E2E_ISOLATION_ROOT` 之下：工作区（`E2E_CANVAS_JSON` 的父目录）、
 * 媒体夹具、锚定副本、ffmpeg 产物、日志。`beforeAll` 先断言，越界立即红。
 *
 * ## 环境变量（runner 侧必须给）
 * - `E2E_BASE_URL=http://localhost:5244`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8894`
 * - `E2E_CANVAS_JSON=<ROOT>/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=C:/Users/<user>/AppData/Local/Temp/2c-e2e/controls-r25`
 * - `E2E_LOG_FILE=<ROOT>/logs/backend.log`
 * - `E2E_WORKFLOW_DIR=<ROOT>/workflows`（重试控件：恢复后清单真读这一份）
 * - `E2E_GATEWAY_PYTHON=<repo>/.venv/Scripts/python.exe`
 * - `STARDUST_DATA_DIR` / `STARDUST_LOG_DIR` / `COMFYUI_WORKFLOW_DIR`（重启网关时原样继承）
 *
 * ## 定位器口径
 * 本文件用 `[data-testid="…"]` 精确寻址（测试口），无 testid 的控件用可访问名／
 * 可见文案（侧栏收起钮、项目资产锚定输入/按钮、重试按钮）或角色定位（媒体元素）。
 */

import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { expect, test, type Locator, type Page } from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";
import { VOICE_CLONE_FAILED_TITLE } from "../../src/voice/voiceCopy";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated R25 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");
const LOG_FILE = requireEnv("E2E_LOG_FILE");
const WORKFLOW_DIR = requireEnv("E2E_WORKFLOW_DIR");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const MEDIA_DIR = path.join(WORKSPACE_DIR, "r25-media");
const ANCHOR_SHADOW_DIR = path.join(WORKSPACE_DIR, ".stardust", "project-assets");
const SPEC_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT_DIR = path.resolve(SPEC_DIR, "../../..");
const GATEWAY_PYTHON =
  process.env.E2E_GATEWAY_PYTHON ??
  path.join(REPO_ROOT_DIR, ".venv", "Scripts", "python.exe");
const GATEWAY_PORT = new URL(GATEWAY_URL).port;
const GATEWAY_PID_FILE = path.join(ISOLATION_ROOT, "logs", "gateway.pid");

const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

// ── 隔离根断言（e1 硬边界：写路径越界即红）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the R25 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside controls-r25.",
    );
  }
}

// ── 小件 ───────────────────────────────────────────────────────────────

function ui(page: Page, testId: string): Locator {
  return page.locator(`[data-testid="${testId}"]`);
}

async function bootWorkspace(page: Page): Promise<void> {
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
  await page.goto(`${BASE_URL}/#/workspace`);
  await ui(page, "shell-sidebar").waitFor();
  await ui(page, "canvas-media-node").first().waitFor();
}

/** 现找一个**真空白**的画布点（双击画布空白才开建节点菜单）。
 *
 * ★ Why 不写死坐标（2026-10-19 定性）：本文件串行跑时，前面的用例会自己往画布上
 * 加节点（#9 语音分离会落一张音频卡），`fitView` 之后节点的屏幕位置随节点集合变——
 * 写死的点会落进卡片里。落进卡片时双击只选中卡片（`CanvasPaneDoubleClick.isPaneClick`
 * 正确拒绝开菜单），失败面与"菜单没做出来"长得一样。
 *
 * 判据取「`elementFromPoint` 落在 `.react-flow__pane` 内、且不在节点/小地图里」；
 * 从 pane 右上角往里扫（离底部的小地图与工具浮钮最远），取第一个命中点。 */
async function blankCanvasPoint(page: Page): Promise<{ x: number; y: number }> {
  return page.evaluate(() => {
    const pane = document.querySelector<HTMLElement>(".react-flow__pane");
    if (pane === null) throw new Error("canvas pane not found");
    const rect = pane.getBoundingClientRect();
    const isBlank = (x: number, y: number): boolean => {
      const element = document.elementFromPoint(x, y);
      if (element === null) return false;
      if (element.closest(".react-flow__node") !== null) return false;
      if (element.closest(".react-flow__minimap") !== null) return false;
      return element.closest(".react-flow__pane") !== null;
    };
    for (let y = Math.round(rect.top + 16); y <= rect.bottom - 16; y += 24) {
      for (let x = Math.round(rect.right - 16); x >= rect.left + 16; x -= 24) {
        if (isBlank(x, y)) return { x, y };
      }
    }
    throw new Error("no blank point on the canvas pane");
  });
}

/** 侧栏宽度（真浏览器布局读数）。
 *
 * ★ 224 / 48（2026-11-02 起）：`theme.css` 的 base 层已按用户拍板补上全局
 * `box-sizing: border-box`（`theme.css` 的 `*, ::before, ::after, ::backdrop`），
 * `w-56`(224px)/`w-12`(48px) 即**含 `border-r` 的总宽**。本仓仍跳过 Tailwind
 * preflight，但这一条 box-sizing 已单独补上；旧注释里的 225/49 是 2026-11-02
 * 之前的 content-box 读数，已作废。 */
const SIDEBAR_WIDTH_EXPANDED = 224;
const SIDEBAR_WIDTH_COLLAPSED = 48;

async function sidebarWidth(sidebar: Locator): Promise<number> {
  const box = await sidebar.boundingBox();
  if (box === null) throw new Error("sidebar has no bounding box");
  return Math.round(box.width);
}

/** 等布局收尾（宽度是过渡动画的终点读数，不能点完立刻量）。 */
async function expectSidebarWidth(sidebar: Locator, expected: number): Promise<void> {
  await expect
    .poll(async () => sidebarWidth(sidebar), { timeout: 5_000 })
    .toBe(expected);
}

// ── 网关重启（#5 重试 / #10 #11 云轨边界取证共用）──────────────────────

type GatewayTrack = "local" | "cloud-no-credentials";

function gatewayChildEnv(track: GatewayTrack): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    PYTHONPATH: "src",
    STARDUST_DATA_DIR: requireEnv("STARDUST_DATA_DIR"),
    STARDUST_LOG_DIR: requireEnv("STARDUST_LOG_DIR"),
    STARDUST_ASSET_CENTER_DIR: requireEnv("STARDUST_ASSET_CENTER_DIR"),
    TEMP: requireEnv("STARDUST_TEMP_DIR"),
    TMP: requireEnv("STARDUST_TEMP_DIR"),
    COMFYUI_WORKFLOW_DIR: WORKFLOW_DIR,
    TTS_PROVIDER: track === "local" ? "local" : "cloud",
  };
  if (track === "cloud-no-credentials") {
    // 第二枪（云端成功支不可达的**边界取证**）：切到云轨但**不给凭据**。
    // 不读、不调用任何真实云端凭据——用户本轮明令「不碰云端服务」。
    delete env.MINIMAX_CLOUD_BASE_URL;
    delete env.MINIMAX_API_KEY;
  }
  return env;
}

function readGatewayPid(): number {
  const raw = fs.readFileSync(GATEWAY_PID_FILE, "utf8").trim();
  const pid = Number.parseInt(raw, 10);
  if (!Number.isFinite(pid) || pid <= 0) {
    throw new Error(`invalid gateway pid file: ${raw}`);
  }
  return pid;
}

async function gatewayHealthy(): Promise<boolean> {
  try {
    const response = await fetch(`${GATEWAY_URL}/api/health/ready`, {
      signal: AbortSignal.timeout(2_000),
    });
    return response.status === 200;
  } catch {
    return false;
  }
}

async function waitForGateway(expectHealthy: boolean): Promise<void> {
  await expect
    .poll(gatewayHealthy, { timeout: 40_000, intervals: [200, 300, 500, 1000] })
    .toBe(expectHealthy);
}

async function stopGateway(): Promise<void> {
  if (!(await gatewayHealthy())) return;
  const pid = readGatewayPid();
  // ★ P-423：Windows venv 的 `python.exe` 是 launcher，真正跑 uvicorn 的是它的子进程。
  // 只 `process.kill(pid)` 会留下子进程继续占端口，下一次 startGateway 起不来（实测要等
  // 3 分钟才被 crash-watch 收尸）。`taskkill /T` 连树一起收；launcher 已退时再退单杀。
  try {
    execFileSync("taskkill", ["/PID", String(pid), "/T", "/F"], { stdio: "pipe" });
  } catch {
    try {
      process.kill(pid, "SIGKILL");
    } catch {
      // 进程已不在：交给下面的 waitForGateway 复核端口是否真的释放。
    }
  }
  await waitForGateway(false);
}

async function startGateway(track: GatewayTrack): Promise<void> {
  const stdoutPath = path.join(ISOLATION_ROOT, "logs", "gateway-restart.log");
  const stderrPath = path.join(ISOLATION_ROOT, "logs", "gateway-restart.err.log");
  assertUnderIsolationRoot(stdoutPath, "gateway restart stdout");
  assertUnderIsolationRoot(stderrPath, "gateway restart stderr");
  const stdoutFd = fs.openSync(stdoutPath, "a");
  const stderrFd = fs.openSync(stderrPath, "a");
  const code =
    "import server; print('server.__file__ =', server.__file__, flush=True); " +
    "from pathlib import Path; from server.entry import main; " +
    `main(Path(r'${CANVAS_JSON}'), port=${GATEWAY_PORT})`;
  const child = spawn(GATEWAY_PYTHON, ["-c", code], {
    cwd: REPO_ROOT_DIR,
    env: gatewayChildEnv(track),
    detached: true,
    stdio: ["ignore", stdoutFd, stderrFd],
  });
  child.unref();
  fs.closeSync(stdoutFd);
  fs.closeSync(stderrFd);
  fs.writeFileSync(GATEWAY_PID_FILE, String(child.pid));
  await waitForGateway(true);
}

/** 幂等切轨：已经是目标轨且健康就只回读健康。 */
async function ensureGatewayTrack(track: GatewayTrack): Promise<void> {
  const marker = path.join(ISOLATION_ROOT, "logs", `gateway-track-${track}.marker`);
  if (fs.existsSync(marker) && (await gatewayHealthy())) return;
  await stopGateway();
  await startGateway(track);
  for (const other of ["local", "cloud-no-credentials"] as const) {
    fs.rmSync(path.join(ISOLATION_ROOT, "logs", `gateway-track-${other}.marker`), {
      force: true,
    });
  }
  fs.writeFileSync(marker, new Date().toISOString(), "utf8");
}

// ── #1 侧栏收起/展开（样板）───────────────────────────────────────────
test("【入口·外壳】sidebar-collapse-toggle：收起 → data-collapsed/aria-expanded/文字/宽度四读数 → 展开复位", async ({
  page,
}) => {
  assertUnderIsolationRoot(CANVAS_JSON, "canvas.json");
  await bootWorkspace(page);

  const sidebar = ui(page, "shell-sidebar");
  const homeNav = page.locator(
    '[data-testid="shell-nav-item"][data-shell-page-id="home"]',
  );
  const collapseButton = page.getByRole("button", { name: "收起侧边栏" });

  // 跳 0：初始态（展开）——四读数先钉死，后面每次翻转才有判据。
  await expect(sidebar).toHaveAttribute("data-collapsed", "false");
  await expect(collapseButton).toHaveAttribute("aria-expanded", "true");
  await expect(homeNav.locator("span")).toHaveText("首页");
  expect(await sidebarWidth(sidebar)).toBe(SIDEBAR_WIDTH_EXPANDED);

  // 跳 1：点收起钮 → 组件 state 翻转。
  await collapseButton.click();
  await expect(sidebar).toHaveAttribute("data-collapsed", "true");

  // 跳 2：可访问名与 aria-expanded 翻转（名说的是"按下去会做什么"）。
  const expandButton = page.getByRole("button", { name: "展开侧边栏" });
  await expect(expandButton).toBeVisible();
  await expect(expandButton).toHaveAttribute("aria-expanded", "false");

  // 跳 3：导航项文字不再渲染（收起不等于失名：按钮本身仍有 aria-label）。
  await expect(homeNav.locator("span")).toHaveCount(0);
  await expect(homeNav).toHaveAttribute("aria-label", "首页");

  // 跳 4（末跳·真布局）：整条侧栏宽度从 224 → 48（真浏览器 boundingBox，不是类名）。
  await expectSidebarWidth(sidebar, SIDEBAR_WIDTH_COLLAPSED);

  // 跳 5：展开 → 名字、aria、文字、宽度全部复位。
  await expandButton.click();
  await expect(sidebar).toHaveAttribute("data-collapsed", "false");
  await expect(page.getByRole("button", { name: "收起侧边栏" })).toHaveAttribute(
    "aria-expanded",
    "true",
  );
  await expect(homeNav.locator("span")).toHaveText("首页");
  await expectSidebarWidth(sidebar, SIDEBAR_WIDTH_EXPANDED);
});

// ── #2 侧栏导航项（模板：源级 1）──────────────────────────────────────

test("【入口·外壳】shell-nav-item：点两项 → hash 变 → aria-current 跟走 → 目标页宿主真渲染", async ({
  page,
}) => {
  await bootWorkspace(page);

  const workflowsNav = page.locator(
    '[data-testid="shell-nav-item"][data-shell-page-id="workflows"]',
  );
  const assetsNav = page.locator(
    '[data-testid="shell-nav-item"][data-shell-page-id="assets"]',
  );

  // 跳 0：落地页（工作台）——它是当前项。
  await expect(page).toHaveURL(/#\/workspace$/);
  await expect(
    page.locator('[data-testid="shell-nav-item"][data-shell-page-id="workspace"]'),
  ).toHaveAttribute("aria-current", "page");

  // 跳 1：点「工作流」（2026-10-30 由「流程库」改名）→ hash 变。
  await workflowsNav.click();
  await expect(page).toHaveURL(/#\/workflows$/);

  // 跳 2：aria-current 跟走（旧项摘掉、新项戴上）。
  await expect(workflowsNav).toHaveAttribute("aria-current", "page");
  await expect(
    page.locator('[data-testid="shell-nav-item"][data-shell-page-id="workspace"]'),
  ).not.toHaveAttribute("aria-current", "page");

  // 跳 3（末跳·真渲染）：目标页宿主＋页头标题真的换过去，旧页宿主不在 DOM。
  await expect(page.locator('[data-shell-page="workflows"]')).toBeVisible();
  await expect(
    page.locator('[data-shell-page="workflows"] h1'),
  ).toHaveText("工作流");
  await expect(page.locator('[data-shell-page="workspace"]')).toHaveCount(0);

  // 跳 4：再点第二项「资产」→ hash／aria-current／宿主三样再走一遍。
  // （「资产」＝P-303 v3 改名，2026-10-28：页名由「素材库」改来，hash 与宿主不变。）
  await assetsNav.click();
  await expect(page).toHaveURL(/#\/assets$/);
  await expect(assetsNav).toHaveAttribute("aria-current", "page");
  await expect(workflowsNav).not.toHaveAttribute("aria-current", "page");
  await expect(page.locator('[data-shell-page="assets"]')).toBeVisible();
  await expect(page.locator('[data-shell-page="assets"] h1')).toHaveText("资产");
  await expect(page.locator('[data-shell-page="workflows"]')).toHaveCount(0);
});

// ── #3 / #4 项目资产锚定（路径输入 ＋ 锚定按钮）────────────────────────

const ANCHOR_API_PATH = "/api/files/anchor-project-asset";
const ANCHOR_INPUT_LABEL = "文件绝对路径";
const ANCHOR_ACTION_LABEL = "锚定";

function sha256OfFile(filePath: string): string {
  return createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
}

/** 进「素材库」→「项目文件」→ 工具栏「锚定」抽屉。
 *  ★ 2026-10-30 资产页 v3 后：`assets-tab-project-assets` 页签退役，锚定入口收进
 *  ProjectFilesView 的 `project-files-anchor` 抽屉（旧锚保留 0 断言防止回来）。 */
async function bootProjectAssetsTab(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/assets`);
  await expect(page.locator('[data-shell-page="assets"]')).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="assets-tab-project-assets"]'),
  ).toHaveCount(0);
  await page.locator('[data-action-ui-id="project-files-anchor"]').click();
  await expect(page.locator(`input[aria-label="${ANCHOR_INPUT_LABEL}"]`)).toBeVisible();
}

test("【入口·素材库/项目文件锚定】anchor-path-input：填隔离根内真实绝对路径 → 输入值逐字回读 → 未点锚定 0 请求", async ({
  page,
}) => {
  assertUnderIsolationRoot(MEDIA_DIR, "media fixture dir");
  const sourcePath = path.join(MEDIA_DIR, `r25-anchor-input-${RUN_TAG}.txt`);
  assertUnderIsolationRoot(sourcePath, "anchor input fixture");
  fs.writeFileSync(sourcePath, `R25 anchor input fixture ${RUN_TAG}\n`, "utf8");

  const anchorRequests: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes(ANCHOR_API_PATH)) anchorRequests.push(request.url());
  });

  await bootProjectAssetsTab(page);
  const input = page.locator(`input[aria-label="${ANCHOR_INPUT_LABEL}"]`);

  // 跳 1：输入框可访问名与占位符（唯一入口判据）。
  await expect(input).toHaveAttribute("placeholder", "D:/…");

  // 跳 2：填入真实存在的绝对路径 → React state 回读逐字相等。
  await input.fill(sourcePath);
  await expect(input).toHaveValue(sourcePath);

  // 跳 3（末跳·反向断言）：只填不点，anchor 端点一次请求都不该发。
  expect(anchorRequests).toEqual([]);
  expect(fs.existsSync(sourcePath)).toBe(true);
});

test("【入口·素材库/项目文件锚定】anchor-action-button：点锚定 → POST 201 → 盘上副本字节相等 → 列表上屏", async ({
  page,
}) => {
  assertUnderIsolationRoot(MEDIA_DIR, "media fixture dir");
  const sourcePath = path.join(MEDIA_DIR, `r25-anchor-${RUN_TAG}.txt`);
  const sourceBytes = Buffer.from(`R25 anchor source ${RUN_TAG}\n`, "utf8");
  fs.writeFileSync(sourcePath, sourceBytes);
  const sourceSha = sha256OfFile(sourcePath);

  const anchorRequests: string[] = [];
  page.on("request", (request) => {
    if (request.url().includes(ANCHOR_API_PATH)) anchorRequests.push(request.url());
  });

  await bootProjectAssetsTab(page);
  const input = page.locator(`input[aria-label="${ANCHOR_INPUT_LABEL}"]`);
  await input.fill(sourcePath);
  await expect(input).toHaveValue(sourcePath);
  expect(anchorRequests).toEqual([]);

  // 跳 1：点锚定 → 真 POST（请求体路径逐字）。
  const anchorResponse = page.waitForResponse(
    (response) =>
      response.url().includes(ANCHOR_API_PATH) &&
      response.request().method() === "POST",
    { timeout: 20_000 },
  );
  await page.getByRole("button", { name: ANCHOR_ACTION_LABEL, exact: true }).click();
  const response = await anchorResponse;
  expect(response.status()).toBe(201);
  const requestBody = response.request().postDataJSON() as {
    items?: Array<{ path?: string }>;
  };
  expect(requestBody.items?.[0]?.path).toBe(sourcePath);

  // 跳 2：回执体 `anchored` 含该路径（anchor 回的是工作区相对 POSIX 路径）。
  const receipt = (await response.json()) as {
    ok?: boolean;
    anchored?: Array<{ path?: string; filename?: string }>;
    errors?: unknown;
  };
  expect(receipt.ok).toBe(true);
  expect(receipt.errors).toBeUndefined();
  const anchored = receipt.anchored ?? [];
  expect(anchored).toHaveLength(1);
  const anchorRel = anchored[0]?.path ?? "";
  expect(anchorRel).toBe(`.stardust/project-assets/${path.basename(sourcePath)}`);
  expect(anchored[0]?.filename).toBe(path.basename(sourcePath));

  // 跳 3（末跳·真盘）：副本落在隔离根下，字节与源文件 sha256 相等。
  const anchorAbs = path.join(WORKSPACE_DIR, ...anchorRel.split("/"));
  assertUnderIsolationRoot(anchorAbs, "anchor output");
  await expect.poll(() => fs.existsSync(anchorAbs), { timeout: 8_000 }).toBe(true);
  expect(sha256OfFile(anchorAbs)).toBe(sourceSha);
  expect(fs.statSync(anchorAbs).size).toBe(sourceBytes.length);

  // 跳 4（末跳·UI）：结果行显示 filename 与相对路径。
  await expect(page.getByText(path.basename(sourcePath)).first()).toBeVisible();
  await expect(page.getByText(anchorRel, { exact: true })).toBeVisible();
});

// ── #7 / #8 原生播放器（video / audio）─────────────────────────────────

const MEDIA_NODE_TESTID = "media-node-element";

interface PlaybackSnapshot {
  readonly tag: string;
  readonly controls: boolean;
  readonly pausedBefore: boolean;
  readonly pausedAfterPlay: boolean;
  readonly currentTimeBefore: number;
  readonly currentTimeAfterPlay: number;
  readonly currentTimeAfterPause: number;
  readonly pausedAfterPause: boolean;
  readonly readyState: number;
  readonly src: string;
}

/** AudioStage 那条路：点**自定义播放钮**（不是直接 `element.play()`），
 *  再回读隐藏 `<audio>` 的 paused/currentTime。Why 不直接调 element：这张卡的
 *  用户面就是波形＋播放钮；只测元素会绕开卡片真正的交互。 */
async function exerciseAudioStagePlayback(
  _card: Locator,
  element: Locator,
  toggle: Locator,
): Promise<PlaybackSnapshot> {
  await element.evaluate(async (node: HTMLMediaElement) => {
    node.muted = true;
    if (node.readyState >= 2) return;
    await new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(
        () => reject(new Error("audio metadata did not load")),
        10_000,
      );
      node.addEventListener(
        "loadeddata",
        () => {
          window.clearTimeout(timer);
          resolve();
        },
        { once: true },
      );
    });
  });
  const pausedBefore = await element.evaluate((node) => (node as HTMLAudioElement).paused);
  const currentTimeBefore = await element.evaluate(
    (node) => (node as HTMLAudioElement).currentTime,
  );
  await toggle.click();
  await expect.poll(() => element.evaluate((node) => (node as HTMLAudioElement).paused)).toBe(
    false,
  );
  await expect
    .poll(() => element.evaluate((node) => (node as HTMLAudioElement).currentTime))
    .toBeGreaterThan(currentTimeBefore);
  await expect(toggle).toHaveAttribute("aria-label", "暂停");
  const pausedAfterPlay = await element.evaluate((node) => (node as HTMLAudioElement).paused);
  const currentTimeAfterPlay = await element.evaluate(
    (node) => (node as HTMLAudioElement).currentTime,
  );
  await toggle.click();
  await expect.poll(() => element.evaluate((node) => (node as HTMLAudioElement).paused)).toBe(
    true,
  );
  const pausedAfterPause = await element.evaluate((node) => (node as HTMLAudioElement).paused);
  const currentTimeAfterPause = await element.evaluate(
    (node) => (node as HTMLAudioElement).currentTime,
  );
  return {
    tag: "audio",
    controls: false,
    pausedBefore,
    pausedAfterPlay,
    currentTimeBefore,
    currentTimeAfterPlay,
    currentTimeAfterPause,
    pausedAfterPause,
    readyState: await element.evaluate((node) => (node as HTMLAudioElement).readyState),
    src: await element.evaluate((node) => (node as HTMLAudioElement).currentSrc),
  };
}

/** 真播放/真暂停：对浏览器里的媒体元素调 play()/pause()，回读状态与时间。 */
async function exercisePlayback(media: Locator): Promise<PlaybackSnapshot> {
  return media.evaluate(async (element: HTMLMediaElement) => {
    element.muted = true; // 允许自动播放；静音不改变 currentTime 前进这一事实。

    await new Promise<void>((resolve, reject) => {
      if (element.readyState >= 2) return resolve();
      const timer = window.setTimeout(
        () => reject(new Error("media metadata did not load")),
        10_000,
      );
      element.addEventListener(
        "loadeddata",
        () => {
          window.clearTimeout(timer);
          resolve();
        },
        { once: true },
      );
    });

    const pausedBefore = element.paused;
    const currentTimeBefore = element.currentTime;
    await element.play();
    await new Promise((resolve) => window.setTimeout(resolve, 700));
    const pausedAfterPlay = element.paused;
    const currentTimeAfterPlay = element.currentTime;
    element.pause();
    const pausedAfterPause = element.paused;
    const currentTimeAfterPause = element.currentTime;

    return {
      tag: element.tagName.toLowerCase(),
      controls: element.controls,
      pausedBefore,
      pausedAfterPlay,
      currentTimeBefore,
      currentTimeAfterPlay,
      currentTimeAfterPause,
      pausedAfterPause,
      readyState: element.readyState,
      src: element.currentSrc,
    };
  });
}

async function fetchMediaBytes(absoluteSrc: string): Promise<{
  status: number;
  bytes: Buffer;
  contentType: string;
}> {
  const response = await fetch(absoluteSrc);
  return {
    status: response.status,
    bytes: Buffer.from(await response.arrayBuffer()),
    contentType: response.headers.get("content-type") ?? "",
  };
}

test("【入口·工作台】media-node-element(video)：controls 在 → play() 后 paused=false/时间前进 → pause() 后 paused=true → src 真 mp4 字节", async ({
  page,
}) => {
  const fixtures = ensureR25MediaFixtures();
  seedCanvasNodes([mediaSeedNode("r25-video", "video", "R25 视频", fixtures.videoRel)]);
  await bootWorkspace(page);
  // ★ 按卡片路径文本定位：同一工作区连跑两次时画布上可能已有别的视频/音频卡
  // （语音分离条目会自己长音频节点）——不许用"第一张卡"。
  const card = page.locator('[data-testid="canvas-media-node"]', {
    hasText: "r25-media/r25-video.mp4",
  });
  await expect(card).toHaveCount(1);
  const element = card.locator(`video[data-testid="${MEDIA_NODE_TESTID}"]`);
  await expect(element).toHaveCount(1);
  await expect(element).toBeVisible();

  // 跳 1：原生控件在（这只是前置，不是末跳）。
  await expect
    .poll(() => element.evaluate((node) => (node as HTMLVideoElement).controls))
    .toBe(true);

  // 跳 2/3：真播放 → paused 翻转、currentTime 前进；真暂停 → paused 翻回。
  const playback = await exercisePlayback(element);
  expect(playback.tag).toBe("video");
  expect(playback.controls).toBe(true);
  expect(playback.readyState).toBeGreaterThanOrEqual(2);
  expect(playback.pausedBefore).toBe(true);
  expect(playback.pausedAfterPlay).toBe(false);
  expect(playback.currentTimeAfterPlay).toBeGreaterThan(playback.currentTimeBefore);
  expect(playback.pausedAfterPause).toBe(true);
  expect(playback.currentTimeAfterPause).toBeGreaterThanOrEqual(
    playback.currentTimeAfterPlay,
  );

  // 跳 4：src 是画布播放那条口，且真取得到 mp4 字节（ftyp 签名）。
  expect(playback.src).toContain("/canvas-api/api/asset/video-playback");
  const media = await fetchMediaBytes(playback.src);
  expect(media.status).toBe(200);
  expect(media.bytes.length).toBeGreaterThan(1_000);
  expect(media.contentType).toContain("video");
  expect(media.bytes.subarray(4, 8).toString("ascii")).toBe("ftyp");

  // 跳 5（末跳·真盘）：磁盘上的源文件就是那段可播媒体。
  const sourcePath = path.join(MEDIA_DIR, "r25-video.mp4");
  assertUnderIsolationRoot(sourcePath, "video fixture");
  expect(fs.statSync(sourcePath).size).toBeGreaterThan(1_000);
});

test("【入口·工作台】media-node-element(audio)：AudioStage 自定义播放/暂停（波形＋播放钮）→ paused/currentTime 真翻转 → src 字节与盘上逐字节相等", async ({
  page,
}) => {
  const fixtures = ensureR25MediaFixtures();
  seedCanvasNodes([mediaSeedNode("r25-audio", "audio", "R25 音频", fixtures.audioRel)]);
  await bootWorkspace(page);
  const card = page.locator('[data-testid="canvas-media-node"]', {
    hasText: "r25-media/r25-audio.wav",
  });
  await expect(card).toHaveCount(1);
  // ★ 2026-10-30 起音频卡用 AudioStage（波形＋自定义播放钮）；原生 <audio>
  // 仍带 `media-node-element`，但按设计隐藏（`className="hidden"`）——不是控件缺失。
  const stage = card.locator('[data-testid="media-node-audio-stage"]');
  await expect(stage).toBeVisible();
  await expect(stage).toHaveAttribute("data-audio-has-source", "true");
  const element = card.locator(`audio[data-testid="${MEDIA_NODE_TESTID}"]`);
  await expect(element).toHaveCount(1);
  await expect(element).toBeHidden();

  const toggle = card.locator('[data-testid="media-node-audio-toggle"]');
  await expect(toggle).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-label", "播放");

  const playback = await exerciseAudioStagePlayback(card, element, toggle);
  expect(playback.tag).toBe("audio");
  expect(playback.readyState).toBeGreaterThanOrEqual(2);
  expect(playback.pausedBefore).toBe(true);
  expect(playback.pausedAfterPlay).toBe(false);
  expect(playback.currentTimeAfterPlay).toBeGreaterThan(playback.currentTimeBefore);
  expect(playback.pausedAfterPause).toBe(true);
  expect(playback.currentTimeAfterPause).toBeGreaterThanOrEqual(
    playback.currentTimeAfterPlay,
  );

  // src 走 `/files/` 直吃；取到的是**与盘上同 sha256** 的真音频字节。
  expect(playback.src).toContain("/canvas-api/files/r25-media/r25-audio.wav");
  const media = await fetchMediaBytes(playback.src);
  expect(media.status).toBe(200);
  const sourcePath = path.join(MEDIA_DIR, "r25-audio.wav");
  assertUnderIsolationRoot(sourcePath, "audio fixture");
  expect(media.bytes.length).toBe(fs.statSync(sourcePath).size);
  expect(createHash("sha256").update(media.bytes).digest("hex")).toBe(
    sha256OfFile(sourcePath),
  );
});

// ── #9 人声分离结果播放器 ──────────────────────────────────────────────

const FFMPEG = path.resolve(REPO_ROOT_DIR, "vendor", "ffmpeg", "ffmpeg.exe");

/** 真音频输入（1s 正弦波 wav）——分离链只吃工作区里的真文件。 */
function ensureVoiceIsolationInput(inputPath: string): void {
  assertUnderIsolationRoot(inputPath, "voice isolation input");
  if (fs.existsSync(inputPath) && fs.statSync(inputPath).size > 0) return;
  execFileSync(
    FFMPEG,
    [
      "-hide_banner",
      "-loglevel",
      "error",
      "-f",
      "lavfi",
      "-i",
      "sine=frequency=660:sample_rate=44100:duration=1",
      "-c:a",
      "pcm_s16le",
      "-y",
      inputPath,
    ],
    { stdio: "pipe" },
  );
}

// ── R25 媒体/画布种子（P-423 ④）────────────────────────────────────────
// 这些用例原本假设隔离根里已有 r25-video/r25-audio 与一张预置画布；补成
// 「用例自己造种子」，不再依赖 runner 手工播种。

interface CanvasSeedNode {
  id: string;
  type: "video" | "audio";
  position: { x: number; y: number };
  positions: { workflow: { x: number; y: number } };
  size: { width: number; height: number };
  sizes: { workflow: { width: number; height: number } };
  data: { name: string; path: string };
}

function seedCanvasNodes(nodes: CanvasSeedNode[]): void {
  assertUnderIsolationRoot(CANVAS_JSON, "seeded canvas.json");
  fs.writeFileSync(
    CANVAS_JSON,
    JSON.stringify({ version: 1, mode: "workflow", nodes, edges: [] }, null, 2),
    "utf8",
  );
}

function mediaSeedNode(
  id: string,
  type: "video" | "audio",
  name: string,
  relativePath: string,
): CanvasSeedNode {
  const size = type === "video" ? { width: 350, height: 440 } : { width: 350, height: 260 };
  return {
    id,
    type,
    position: { x: 460, y: 80 },
    positions: { workflow: { x: 460, y: 80 } },
    size,
    sizes: { workflow: size },
    data: { name, path: relativePath },
  };
}

/** r25-video.mp4 / r25-audio.wav：真媒体文件（视频带音轨，供播放器用例）。 */
function ensureR25MediaFixtures(): { videoRel: string; audioRel: string } {
  assertUnderIsolationRoot(MEDIA_DIR, "media fixture dir");
  fs.mkdirSync(MEDIA_DIR, { recursive: true });
  const videoAbs = path.join(MEDIA_DIR, "r25-video.mp4");
  const audioAbs = path.join(MEDIA_DIR, "r25-audio.wav");

  if (!fs.existsSync(videoAbs) || fs.statSync(videoAbs).size === 0) {
    execFileSync(
      FFMPEG,
      [
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=green:s=320x240:d=1:r=15",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=44100:duration=1",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-c:a",
        "aac",
        "-shortest",
        "-y",
        videoAbs,
      ],
      { stdio: "pipe" },
    );
  }
  if (!fs.existsSync(audioAbs) || fs.statSync(audioAbs).size === 0) {
    execFileSync(
      FFMPEG,
      [
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=880:sample_rate=44100:duration=1",
        "-c:a",
        "pcm_s16le",
        "-y",
        audioAbs,
      ],
      { stdio: "pipe" },
    );
  }
  return {
    videoRel: "r25-media/r25-video.mp4",
    audioRel: "r25-media/r25-audio.wav",
  };
}

/** 进「画布」→ 指定音频卡的「详细编辑」→「音色」分区。
 *  ★ 2026-10-30 用户令：资产页只做管理，音色设计收进音频卡 studio 面；旧
 *  「素材库页签」入口已退役，本用例改走这里（不是静默删）。 */
async function bootCanvasAudioStudio(page: Page, cardName: string): Promise<void> {
  await page.goto(`${BASE_URL}/#/workspace`);
  // 网关换轨后必须整页重载：同 hash 的 goto 不会重建页面，上一枪的「详细编辑」
  // 弹层还在，卡面 open 钮会被遮罩挡住（P-423 实测：第二次 boot 卡在 click）。
  await page.reload({ waitUntil: "domcontentloaded" });
  const card = page
    .locator('[data-testid="canvas-media-node"]')
    .filter({ hasText: cardName })
    .first();
  await expect(card).toBeVisible({ timeout: 20_000 });
  await card.locator('[data-testid="media-node-detail-open"]').click();
  await expect(page.locator('[data-testid="media-node-detail-dialog"]')).toBeVisible({
    timeout: 20_000,
  });
  await expect(ui(page, "voice-design-prompt")).toBeVisible({ timeout: 20_000 });
}

// ── add-node-retry 的工作流种子（P-423 ⑤）──────────────────────────────
function seedRetryWorkflow(): void {
  assertUnderIsolationRoot(WORKFLOW_DIR, "workflow seed dir");
  fs.mkdirSync(WORKFLOW_DIR, { recursive: true });
  const source = path.join(
    REPO_ROOT_DIR,
    "comfyui-workflows",
    "birefnet_remove_bg.json",
  );
  fs.copyFileSync(source, path.join(WORKFLOW_DIR, "r25_retry_wf.json"));
  fs.writeFileSync(
    path.join(WORKFLOW_DIR, "r25_retry_wf.manifest.json"),
    JSON.stringify(
      { title: "去背景（BiRefNet 本地轨）", media_type: "image", params: {} },
      null,
      2,
    ),
    "utf8",
  );
}

test("【入口·素材库/音色】voice-isolate-result-audio：真 wav → POST 201 → 产物落盘 → 结果播放器真播放/真暂停 → src 字节与盘上相等", async ({
  page,
}) => {
  const inputRel = `r25-media/r25-voice-input-${RUN_TAG}.wav`;
  const inputAbs = path.join(WORKSPACE_DIR, ...inputRel.split("/"));
  ensureVoiceIsolationInput(inputAbs);

  // ★ 2026-10-30 资产页 v3 后：音色改为「创作资产」区里的类型 chip；旧页签锚已退役。
  await bootVoicesTab(page);
  const pathInput = ui(page, "voice-isolate-path");
  await expect(pathInput).toBeVisible();

  // 跳 1：填工作区相对路径 → state 回读。
  await pathInput.fill(inputRel);
  await expect(pathInput).toHaveValue(inputRel);

  // 跳 2：点「人声去噪」→ 真 POST，请求体两键逐字。
  const isolateResponse = page.waitForResponse(
    (response) =>
      response.url().includes("/api/speech/voice_isolation") &&
      response.request().method() === "POST",
    { timeout: 60_000 },
  );
  await ui(page, "voice-isolate-run").click();
  const response = await isolateResponse;
  expect(response.status()).toBe(201);
  const body = response.request().postDataJSON() as {
    audio_path?: string;
    filename?: string;
  };
  expect(body.audio_path).toBe(inputRel);
  expect(body.filename ?? "").toMatch(/-isolated$/);

  // 跳 3：回执体 `{ok:true, path}`；path 是工作区相对 POSIX 路径。
  const receipt = (await response.json()) as { ok?: boolean; path?: string };
  expect(receipt.ok).toBe(true);
  const resultRel = receipt.path ?? "";
  expect(resultRel).toMatch(/^output_files\/media_edit\/.+\.mp3$/);

  // 跳 4（末跳·真盘）：产物在隔离根下、非空。
  const resultAbs = path.join(WORKSPACE_DIR, ...resultRel.split("/"));
  assertUnderIsolationRoot(resultAbs, "voice isolation output");
  await expect.poll(() => fs.existsSync(resultAbs), { timeout: 10_000 }).toBe(true);
  expect(fs.statSync(resultAbs).size).toBeGreaterThan(1_000);

  // 跳 5（末跳·UI）：结果播放器出现，src 指向该产物。
  const audio = ui(page, "voice-isolate-result-audio");
  await expect(audio).toBeVisible();
  const src = await audio.getAttribute("src");
  expect(src).not.toBeNull();
  expect(src ?? "").toContain(`/canvas-api/files/${resultRel}`);

  // 跳 6（末跳·真播放/真暂停）：paused 翻转 + currentTime 前进。
  const playback = await exercisePlayback(audio);
  expect(playback.tag).toBe("audio");
  expect(playback.pausedAfterPlay).toBe(false);
  expect(playback.currentTimeAfterPlay).toBeGreaterThan(playback.currentTimeBefore);
  expect(playback.pausedAfterPause).toBe(true);

  // 跳 7（末跳·真字节）：src 取回的字节与盘上产物 sha256 相等。
  const media = await fetchMediaBytes(playback.src);
  expect(media.status).toBe(200);
  expect(media.bytes.length).toBe(fs.statSync(resultAbs).size);
  expect(createHash("sha256").update(media.bytes).digest("hex")).toBe(
    sha256OfFile(resultAbs),
  );
});

// ── #10 / #11 声音克隆 / 设计结果播放器（成功支阻塞取证）──────────────────

/** 进「素材库 → 创作资产 → 音色」类型 chip（2026-10-30 资产页 v3 后音色不再是页签）。
 *  旧锚 `assets-tab-voices` 已退役，这里保留 0 断言防止它悄悄回来。 */
async function bootVoicesTab(page: Page): Promise<void> {
  await page.goto(`${BASE_URL}/#/assets`);
  await expect(page.locator('[data-action-ui-id="assets-tab-voices"]')).toHaveCount(0);
  await page.locator('[data-action-ui-id="assets-section-creative"]').click();
  await page.locator('[data-action-ui-id="assets-creative-type-voices"]').click();
  await expect(ui(page, "assets-creative-voices-layer")).toBeVisible({ timeout: 20_000 });
  await expect(ui(page, "voice-isolate-run")).toBeVisible({ timeout: 20_000 });
}

test("【入口·素材库/音色】voice-clone-result-audio：本地轨 501 → 云轨无凭据 500 → 两种真实失败面都不出结果播放器（成功支⛔阻塞）", async ({
  page,
}) => {
  const inputRel = `r25-media/r25-voice-input-${RUN_TAG}.wav`;
  ensureVoiceIsolationInput(path.join(WORKSPACE_DIR, ...inputRel.split("/")));

  try {
    // 第一枪：本地轨（真实默认轨）——设计上响亮拒（`tts_local.py` 的 `clone_voice`）。
    await ensureGatewayTrack("local");
    await bootVoicesTab(page);
    await ui(page, "voice-clone-audio").fill(inputRel);
    await expect(ui(page, "voice-clone-audio")).toHaveValue(inputRel);

    const localResponse = page.waitForResponse(
      (response) =>
        response.url().includes("/api/speech/voice_clone") &&
        response.request().method() === "POST",
      { timeout: 30_000 },
    );
    await ui(page, "voice-clone-run").click();
    const local = await localResponse;
    expect(local.status()).toBe(501);
    const localBody = (await local.json()) as { code?: string; message?: string };
    expect(localBody.code).toBe("SPEECH_TRACK_UNSUPPORTED");
    expect(localBody.message ?? "").toContain("本地轨不支持音色克隆");

    // 末跳（第一枪）：没有成功结果行，也就没有结果播放器。
    await expect(ui(page, "voice-clone-result")).toHaveCount(0);
    await expect(page.locator('[data-testid="voice-clone-result"] audio')).toHaveCount(0);
    await expect(ui(page, "voice-clone-status")).toContainText(VOICE_CLONE_FAILED_TITLE);

    // 第二枪：切到云轨但**不给凭据**（不触碰任何真实云端）——配置缺失必须响亮失败。
    await ensureGatewayTrack("cloud-no-credentials");
    await bootVoicesTab(page);
    await ui(page, "voice-clone-audio").fill(inputRel);
    const cloudResponse = page.waitForResponse(
      (response) =>
        response.url().includes("/api/speech/voice_clone") &&
        response.request().method() === "POST",
      { timeout: 30_000 },
    );
    await ui(page, "voice-clone-run").click();
    const cloud = await cloudResponse;
    expect(cloud.status()).toBe(500);
    const cloudBody = (await cloud.json()) as { code?: string; message?: string };
    expect(cloudBody.code).toBe("SPEECH_UNAVAILABLE");

    // 末跳（第二枪）：仍然没有结果播放器（`voice-clone-result-audio` 只在 ok 支渲染）。
    await expect(ui(page, "voice-clone-result")).toHaveCount(0);
    await expect(page.locator('[data-testid="voice-clone-result"] audio')).toHaveCount(0);
    expect(fs.existsSync(path.join(ISOLATION_ROOT, "logs", "gateway-track-cloud-no-credentials.marker"))).toBe(true);
  } finally {
    await ensureGatewayTrack("local");
  }
});

test("【入口·画布音频卡/音色】voice-design-result-audio：本地轨 501 → 云轨无凭据 500 → 两种真实失败面都不出结果播放器（成功支⛔阻塞）", async ({
  page,
}) => {
  // 本用例要两次真重启网关＋两次进音频卡 studio，默认 30s 不够（P-423）。
  test.setTimeout(180_000);
  const fixtures = ensureR25MediaFixtures();
  seedCanvasNodes([
    mediaSeedNode("r25-design-audio", "audio", "R25 设计音频", fixtures.audioRel),
  ]);
  try {
    // 第一枪：本地轨。
    await ensureGatewayTrack("local");
    // ★ 2026-10-30 用户令：资产页只做管理；音色设计改在音频卡「详细编辑」的
    // studio 面（旧 assets 页签入口已退役，不是静默删）。
    await bootCanvasAudioStudio(page, "R25 设计音频");
    await ui(page, "voice-design-prompt").fill(`R25 design prompt ${RUN_TAG}`);
    await ui(page, "voice-design-preview").fill(`R25 design preview ${RUN_TAG}`);

    const localResponse = page.waitForResponse(
      (response) =>
        response.url().includes("/api/speech/voice_design") &&
        response.request().method() === "POST",
      { timeout: 30_000 },
    );
    await ui(page, "voice-design-run").click();
    const local = await localResponse;
    expect(local.status()).toBe(501);
    const localBody = (await local.json()) as { code?: string; message?: string };
    expect(localBody.code).toBe("SPEECH_TRACK_UNSUPPORTED");
    expect(localBody.message ?? "").toContain("本地轨不支持音色设计");

    // 末跳（第一枪）：结果行与结果播放器都不出现。
    await expect(ui(page, "voice-design-result")).toHaveCount(0);
    await expect(ui(page, "voice-design-result-audio")).toHaveCount(0);
    await expect(ui(page, "voice-design-status")).toContainText("音色设计未成功");

    // 第二枪：云轨无凭据（不触碰真实云端）。
    await ensureGatewayTrack("cloud-no-credentials");
    await bootCanvasAudioStudio(page, "R25 设计音频");
    await ui(page, "voice-design-prompt").fill(`R25 design prompt ${RUN_TAG}`);
    await ui(page, "voice-design-preview").fill(`R25 design preview ${RUN_TAG}`);
    const cloudResponse = page.waitForResponse(
      (response) =>
        response.url().includes("/api/speech/voice_design") &&
        response.request().method() === "POST",
      { timeout: 30_000 },
    );
    await ui(page, "voice-design-run").click();
    const cloud = await cloudResponse;
    expect(cloud.status()).toBe(500);
    const cloudBody = (await cloud.json()) as { code?: string; message?: string };
    expect(cloudBody.code).toBe("SPEECH_UNAVAILABLE");

    // 末跳（第二枪）：仍然没有结果播放器。
    await expect(ui(page, "voice-design-result")).toHaveCount(0);
    await expect(ui(page, "voice-design-result-audio")).toHaveCount(0);
  } finally {
    await ensureGatewayTrack("local");
  }
});

// ── #12 references-entry（生产零挂载取证）──────────────────────────────

/** 生产代码树里 `ReferencesEntry` 组件的挂载点（排除测试文件）。 */
function countProductionReferencesEntryMounts(): {
  componentImports: number;
  jsxUsages: number;
} {
  let componentImports = 0;
  let jsxUsages = 0;
  const walk = (directory: string): void => {
    for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
      const fullPath = path.join(directory, entry.name);
      if (entry.isDirectory()) {
        walk(fullPath);
        continue;
      }
      if (!/\.(ts|tsx)$/.test(entry.name) || /\.test\.(ts|tsx)$/.test(entry.name)) {
        continue;
      }
      const text = fs.readFileSync(fullPath, "utf8");
      if (/import\s*\{[^}]*\bReferencesEntry\b[^}]*\}\s*from/.test(text)) {
        componentImports += 1;
      }
      if (/<ReferencesEntry[\s/>]/.test(text)) {
        jsxUsages += 1;
      }
    }
  };
  walk(path.join(REPO_ROOT_DIR, "web", "src"));
  return { componentImports, jsxUsages };
}

test("【入口·外壳】references-entry：生产零挂载（源码检索 0）＋ 九页真机两枪都点不到（⛔不可达）", async ({
  page,
}) => {
  // 枪 1（源码证据）：生产树里组件 import / JSX 使用都是 0；常量 import 不算挂载。
  const mounts = countProductionReferencesEntryMounts();
  expect(mounts.componentImports).toBe(0);
  expect(mounts.jsxUsages).toBe(0);

  // 枪 2（真机证据）：九页逐页走一遍，`references-entry` 一个都不出现。
  for (const pageId of [
    "home",
    "workspace",
    "assets",
    "outputs",
    "workflows",
    "models",
    "skills",
    "projects",
    "preferences",
  ]) {
    await page.goto(`${BASE_URL}/#/${pageId}`);
    await expect(page.locator(`[data-shell-page="${pageId}"]`)).toBeVisible();
    await expect(
      page.locator('[data-action-ui-id="references-entry"]'),
    ).toHaveCount(0);
    await expect(page.getByRole("button", { name: "引用与依赖" })).toHaveCount(0);
  }

  // 参照物：`REFERENCES_ENTRY_LABEL` 仍以**创作资产「关系」入口＋弹层标题**的形态活着
  // （常量被生产消费，组件没有）——这解释了为什么源文件还在、而入口钮不可达。
  // ★ 2026-10-30 资产页 v3 后：`assets-tab-references` 页签退役，换 `assets-creative-relations`。
  await page.goto(`${BASE_URL}/#/assets`);
  await page.locator('[data-action-ui-id="assets-section-creative"]').click();
  const relationsEntry = page.locator('[data-action-ui-id="assets-creative-relations"]');
  await expect(relationsEntry).toHaveText("关系");
  await expect(
    page.locator('[data-action-ui-id="assets-tab-references"]'),
  ).toHaveCount(0);
  await relationsEntry.click();
  await expect(page.getByText("引用与依赖", { exact: true })).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="references-entry"]'),
  ).toHaveCount(0);
});

// ── #6 错误边界 Show / Hide（生产可达性两枪）─────────────────────────

test("【入口·外壳】CatchBoundary Show/Hide：两枪真机探可达 → 九页正常 ＋ 坏画布走静默恢复，均不触发边界（⛔不可达）", async ({
  page,
}) => {
  const boundaryTitle = page.getByText("Something went wrong!", { exact: true });
  const showError = page.getByRole("button", { name: "Show Error" });

  // 枪 1：九页真数据全部渲染——生产常态下边界不出现。
  for (const pageId of [
    "home",
    "workspace",
    "assets",
    "outputs",
    "workflows",
    "models",
    "skills",
    "projects",
    "preferences",
  ]) {
    await page.goto(`${BASE_URL}/#/${pageId}`);
    await expect(page.locator(`[data-shell-page="${pageId}"]`)).toBeVisible();
    await expect(boundaryTitle).toHaveCount(0);
    await expect(showError).toHaveCount(0);
    await expect(page.locator("pre.text-destructive")).toHaveCount(0);
  }

  // 枪 2：坏画布（真生产可达的恢复路径）——后端把整份判为不可读、留证后回空画布，
  // 前端拿到的是合法空画布 ⇒ 仍不触发渲染错。
  const originalCanvas = fs.readFileSync(CANVAS_JSON);
  const malformedCanvas = {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "dup-node",
        type: "video",
        positions: { workflow: { x: 80, y: 80 } },
        data: { name: "dup-a", path: "r25-media/r25-video.mp4" },
      },
      {
        id: "dup-node",
        type: "audio",
        positions: null,
        sizes: "not-an-object",
        data: { name: "dup-b", path: "r25-media/r25-audio.wav" },
      },
      { id: "bogus-node", type: "bogus", positions: {}, data: null },
    ],
    edges: [],
  };
  try {
    await stopGateway();
    assertUnderIsolationRoot(CANVAS_JSON, "canvas.json (malformed probe)");
    fs.writeFileSync(CANVAS_JSON, JSON.stringify(malformedCanvas, null, 2), "utf8");
    await startGateway("local");

    await page.goto(`${BASE_URL}/#/workspace`);
    await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();
    // 后端读取判据（真 HTTP）：坏画布的两种真实下场——
    // ① 整份判为不可读 → 留证后回**合法空画布**（200）；② 冷加载规范化后仍非法 →
    // 读取 500（`CanvasInvalidSaveRejectedError`）。两种都**不是**渲染错。
    const canvasResponse = await fetch(`${GATEWAY_URL}/api/canvas`);
    expect([200, 500]).toContain(canvasResponse.status);
    if (canvasResponse.status === 200) {
      const canvasBody = (await canvasResponse.json()) as { nodes?: unknown[] };
      expect(canvasBody.nodes).toEqual([]);
    }

    // 末跳（两枪共同）：边界兜底 UI 与 Show/Hide 都不出现——生产可达路径上不可达。
    await expect(boundaryTitle).toHaveCount(0);
    await expect(showError).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Hide Error" })).toHaveCount(0);
    await expect(page.locator('[data-testid="canvas-media-node"]')).toHaveCount(0);
  } finally {
    // 恢复真画布（后续 #5 还要用空白画布双击开菜单）。
    await stopGateway();
    fs.writeFileSync(CANVAS_JSON, originalCanvas);
    await startGateway("local");
  }
});

// ── #5 加节点菜单「重试」（真停网关 → 真恢复）────────────────────────

test("【入口·工作台】add-node-retry：停网关 → 清单真失败 → 恢复网关 → 点重试 → 第二次 GET 200 且清单真上屏", async ({
  page,
}) => {
  seedRetryWorkflow();
  await ensureGatewayTrack("local");
  await bootWorkspace(page);

  // 跳 1：双击**真空白**处开「加节点」菜单。
  // ★ 2026-10-19：原来写死 (980,600)。本文件串行跑时，前面的用例会自己往画布上
  //   加节点（#9 语音分离会落一张音频卡，见上面 media-node 用例的注释），fitView
  //   之后节点的屏幕位置随节点集合变——(980,600) 会落进那张卡里。落进卡片的双击
  //   只选中卡片（`CanvasPaneDoubleClick.isPaneClick` 正确拒绝开菜单），不是菜单没做出来。
  //   所以按当前 DOM 现找空白点，不写死坐标。
  const blankPoint = await blankCanvasPoint(page);
  await page.mouse.dblclick(blankPoint.x, blankPoint.y);
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu).toBeVisible();

  // 跳 2：真失败——先把网关停掉（端口不再监听），再点「生成任务」。
  await stopGateway();
  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();
  const failureAlert = menu.locator('[role="alert"]');
  await expect(failureAlert).toBeVisible({ timeout: 20_000 });
  const retryButton = menu.getByRole("button", { name: "重试" });
  await expect(retryButton).toBeVisible();

  // 跳 3：真恢复——网关重新起在同一端口/同一工作区/同一工作流盘。
  await startGateway("local");
  await waitForGateway(true);

  // 跳 4：点重试 → 恢复后的**新一次** GET（waitForResponse 在点击之后才挂）。
  const retryResponse = page.waitForResponse(
    (response) =>
      response.url().includes("/api/canvas/workflows") &&
      response.request().method() === "GET",
    { timeout: 30_000 },
  );
  await retryButton.click();
  const response = await retryResponse;
  expect(response.status()).toBe(200);
  const body = (await response.json()) as {
    workflows?: Array<{ workflowId?: string; displayName?: string; mediaType?: string }>;
  };
  const target = (body.workflows ?? []).find(
    (workflow) => workflow.workflowId === "r25_retry_wf",
  );
  expect(target).toBeDefined();
  expect(target?.displayName).toBe("去背景（BiRefNet 本地轨）");
  expect(target?.mediaType).toBe("image");

  // 跳 5（末跳·UI）：失败面消失，工作流清单真上屏。
  await expect(failureAlert).toHaveCount(0);
  await expect(retryButton).toHaveCount(0);
  await expect(menu.getByText("去背景（BiRefNet 本地轨）")).toBeVisible();
  await expect(menu.getByText("r25_retry_wf").first()).toBeVisible();

  // 跳 6（末跳·日志）：恢复后那次请求在真网关 access 日志里有 200 行。
  const log = fs.readFileSync(LOG_FILE, "utf8");
  expect(log).toContain("GET /api/canvas/workflows");
  expect(log).toMatch(/GET \/api\/canvas\/workflows HTTP\/1\.1" 200/);
});
