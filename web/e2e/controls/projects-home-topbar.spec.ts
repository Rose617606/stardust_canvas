/**
 * 控件全量测试 · R15 路：项目／首页／顶栏前 15（15 个控件）
 *
 * ## 本文件覆盖的控件与链路坐标（来源＝项目顶栏首页族链路勘测（2026-10-17，不入本仓）实读行号）
 *
 * | 控件 id | 步数 | 第一跳 | 中间各跳 | 末跳 | 终点类型 |
 * |---|---|---|---|---|---|
 * | `create-project-submit` | 4 | `ProjectsPanel.tsx:407` onClick → `handleCreate`（`:197`） | `POST /api/projects`（`routers/projects.py:127`）→ `server/projects.py:415`：`mkdir`＋`_write_empty_canvas`（`:465`）＋`_write_project_meta`（`:313`） | 回体 201 → 关框、`load()` 重拉 `GET /api/projects`、通知「已创建：名」 | **写盘**（canvas.json＋.project.json）＋UI |
 * | `create-project-dialog` | 0 | 纯渲染容器 `ProjectsPanel.tsx:367-373` | — | —（无动作；测试断言容器契约与宿主关系） | 无动作 |
 * | `create-project-name-input` | 1 | `ProjectsPanel.tsx:387` onChange → `setDraftName` | — | `trimmedName` 非空 ⇒ 提交钮解锁（`:405`） | UI 状态 |
 * | `global-search.trigger` | 2 | `App.tsx:155` onClick → `requestGlobalSearch`（`useGlobalSearchTrigger.ts:55-57`） | `CanvasSearchOverlay.tsx:160-161 useGlobalSearchTrigger(openSearch)` → 打开面时 `projects.listProjects()` 真发 `GET /api/projects` | 搜索对话框上屏（`global-search.dialog`） | UI 状态（＋真读盘列表） |
 * | `home-entry-workspace` | 1 | `HomePage.tsx:314` onClick → `navigate("workspace")` | — | hash `#/workspace`＋工作台页上屏；画布挂载真发 `GET /api/canvas` | UI 状态（＋真读盘） |
 * | `home-entry-assets` | 1 | 同上 → `navigate("assets")` | — | hash `#/assets`＋素材库页上屏 | UI 状态 |
 * | `home-entry-outputs` | 1 | 同上 → `navigate("outputs")` | — | hash `#/outputs`＋成片台页上屏 | UI 状态 |
 * | `home-entry-workflows` | 1 | 同上 → `navigate("workflows")` | — | hash `#/workflows`＋流程库页上屏 | UI 状态 |
 * | `home-entry-models` | 1 | 同上 → `navigate("models")` | — | hash `#/models`＋模型台页上屏 | UI 状态 |
 * | `home-entry-skills` | 1 | 同上 → `navigate("skills")` | — | hash `#/skills`＋技能包页上屏 | UI 状态 |
 * | `home-entry-projects` | 1 | 同上 → `navigate("projects")` | — | hash `#/projects`＋项目页上屏 | UI 状态 |
 * | `home-entry-preferences` | 1 | 同上 → `navigate("preferences")` | — | hash `#/preferences`＋偏好页上屏 | UI 状态 |
 * | `home-recent-empty-action` | 1 | `HomePage.tsx:388-389` onClick → `navigate("projects")` | — | hash `#/projects`＋项目页上屏（根不存在 ⇒ 真回 `projects: []`） | UI 状态（真读盘空表） |
 * | `home-recent-retry` | 4 | `HomePage.tsx:365` onClick → `load()`（`:219`） | 真网络失败（离线）→ 恢复后 `GET /api/projects`（`routers/projects.py:110`＋`server/projects.py:370`） | `setState ready`（`:223`）→ 最近项目行上屏 | UI 状态（读盘） |
 * | `home-recent-open` | 5 | `HomePage.tsx:434-435` onClick → `handleOpen`（`:239`） | ① `POST /api/projects/switch` ② `server/projects.py:520 switch_workspace`（预检→停监听→`rebind`→重挂→`start_workspace_watcher`／`boot_workspace`）③ `CANVAS_RELOAD_EVENT_NAME`＋`navigate("workspace")` ④ `CanvasView` 重建＋`GET /api/canvas` | 服务端换绑完成；画布按新工作区重建；页面落到 `#/workspace` | 服务端换绑（写盘：新工作区 `.stardust/index.sqlite`）＋UI 重读 |
 *
 * ★ 2026-11-02 P-408 首页改版：上面表里的 `home-entry-*` 八行与 `home-recent-empty-action`
 *   已随旧首页宫格/空态卡退役（源码锚归零）。现覆盖见 §5–13：八页导航改走侧栏
 *   `shell-nav-item`；首启态改断 HomeHero 的 `home-new-project`/`home-try-canvas`；
 *   作品区改断 `home-recent-works`/`home-recent-work-card`。
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口由跑测命令给
 *   （本路预留：网关 8876／vite 5226）。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**方法 + 路径**，写类请求再加**本次请求体身份**
 *   （唯一项目名／唯一项目目录）。
 * - 真库/盘：隔离根由 `E2E_ISOLATE_ROOT` 指定（`%TEMP%/2c-e2e/controls-r15/`）；
 *   项目根从 `GET /api/projects` 回体里**现读**（`root`），不在测试里猜一个路径，
 *   并断言它落在隔离根下。写类控件断的是盘上文件（`canvas.json`／`.project.json`／
 *   `.stardust/index.sqlite`）与回体字段，不是"函数被调用"。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *   `home-recent-retry` 的失败态用浏览器真离线（`context.setOffline(true)`）制造，
 *   恢复后的末跳是**真** `GET /api/projects`；这是该控件唯一的真实失败入口。
 *
 * ★ 测试数据准备（fixture）说明：
 *   - `home-recent-retry`／`home-recent-open` 的"已有项目"经**真 HTTP**
 *     `POST /api/projects` 建立（真写盘）；被测控件本身仍是页面上的真钮。
 *   - `home-recent-empty-action` 需要"项目根不存在"这一条真生产路径
 *     （`HomePage.tsx` 头注"空态真不真到得了"已实证）：测试期间把隔离根下的
 *     **项目根**临时改名，`finally` 改回——只动隔离根下的临时目录。
 *     ★ 这一格要求跑全量前网关是**新起的**：`home-recent-open` 会把进程工作区换进项目根，
 *     同一栈再跑时 Windows 不允许改名含活句柄的目录（实测 EPERM）。样板
 *     `create-project-submit` 的同栈两跑不受此限（已同一栈连跑两次绿）。
 *
 * 运行命令见本轮控件测试记录 r15（不入本仓）。
 */
import { expect, test, type Page, type Request, type Response as PlaywrightResponse } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const BASE_URL = (process.env.E2E_BASE_URL ?? "http://localhost:5226").replace(/\/+$/, "");
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8876").replace(/\/+$/, "");
const ISOLATE_ROOT = requireEnvOrSkip("E2E_ISOLATE_ROOT", "无法证明写路径落在隔离根下");

const RUN_TOKEN = crypto.randomUUID().replace(/-/g, "").slice(0, 8);
test.setTimeout(120_000);

// ── 回体形状（运行时读出来的；不认识的一律不 cast）─────────────────────

interface ProjectRow {
  name: string;
  dir: string;
  canvasPath: string;
  isCurrent: boolean;
  updatedAt: number;
  createdAt: number;
  isRoot?: boolean;
}

interface ProjectsListBody {
  root: string;
  current: string;
  projects: ProjectRow[];
}

interface CreateProjectBody {
  root: string;
  project: ProjectRow;
}

interface SwitchProjectBody {
  ok: boolean;
  changed: boolean;
  dir: string;
  name: string;
  previousDir?: string;
}

// ── 路径与谓词助手 ───────────────────────────────────────────────────────

/** 断言某路径落在隔离根下（写类证据的硬判）。 */
function assertUnderIsolateRoot(target: string): void {
  const resolvedTarget = path.resolve(target);
  const resolvedRoot = path.resolve(ISOLATE_ROOT);
  const relative = path.relative(resolvedRoot, resolvedTarget);
  if (relative !== "" && (relative.startsWith("..") || path.isAbsolute(relative))) {
    throw new Error(`路径不在隔离根下：${resolvedTarget}（隔离根 ${resolvedRoot}）`);
  }
}

/** 空隔离根首跑时项目根可能尚未创建：先补建再做 realpath，避免 ENOENT 假红。 */
function realpathEnsuringDir(target: string): string {
  fs.mkdirSync(target, { recursive: true });
  return fs.realpathSync(target);
}

/** 本项目唯一名字（≤20 字符，服务端按码点截 20）。 */
function uniqueProjectName(kind: "s" | "r" | "o"): string {
  return `r15-${kind}-${RUN_TOKEN}`;
}

/** 浏览器侧请求路径（vite 代理前缀也包含在内）：按**路径尾部 + 方法**判身份。 */
function isBrowserApi(url: string, apiPath: string): boolean {
  const parsed = new URL(url);
  return parsed.pathname.endsWith(apiPath);
}

function isBrowserResponse(
  response: PlaywrightResponse,
  apiPath: string,
  method: string,
): boolean {
  return (
    response.request().method() === method &&
    isBrowserApi(response.url(), apiPath)
  );
}

function isBrowserRequest(
  request: Request,
  apiPath: string,
  method: string,
): boolean {
  return request.method() === method && isBrowserApi(request.url(), apiPath);
}

function waitForListResponse(page: Page): Promise<PlaywrightResponse> {
  return page.waitForResponse((response) => isBrowserResponse(response, "/api/projects", "GET"));
}

function parseJson<T>(text: string, context: string): T {
  try {
    return JSON.parse(text) as T;
  } catch (error) {
    throw new Error(`${context} 回体不是 JSON：${text.slice(0, 200)}（${String(error)}）`);
  }
}

// ── 真 HTTP fixture 面（跑测侧直打网关；不是被测链的替身）────────────────

async function readProjectsFromGateway(): Promise<{
  status: number;
  requestId: string | null;
  body: ProjectsListBody;
}> {
  const response = await fetch(`${GATEWAY_BASE}/api/projects`, { method: "GET" });
  const text = await response.text();
  return {
    status: response.status,
    requestId: response.headers.get("x-request-id"),
    body: parseJson<ProjectsListBody>(text, "GET /api/projects"),
  };
}

async function createProjectViaGateway(name: string): Promise<{
  status: number;
  requestId: string | null;
  body: CreateProjectBody;
}> {
  const response = await fetch(`${GATEWAY_BASE}/api/projects`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ name }),
  });
  const text = await response.text();
  expect(response.status, `POST /api/projects 失败：${text}`).toBe(201);
  return {
    status: response.status,
    requestId: response.headers.get("x-request-id"),
    body: parseJson<CreateProjectBody>(text, "POST /api/projects"),
  };
}

/** 打开项目页并等它第一次 `GET /api/projects` 落地。 */
async function openProjectsPage(page: Page): Promise<ProjectsListBody> {
  const firstList = waitForListResponse(page);
  await page.goto(`${BASE_URL}/#/projects`);
  const response = await firstList;
  expect(response.status()).toBe(200);
  await expect(page.locator('[data-shell-page="projects"]')).toBeVisible();
  return parseJson<ProjectsListBody>(await response.text(), "项目页 GET /api/projects");
}

/** 打开首页并等它第一次 `GET /api/projects` 落地。 */
async function openHomePage(page: Page): Promise<ProjectsListBody> {
  const firstList = waitForListResponse(page);
  await page.goto(`${BASE_URL}/#/home`);
  const response = await firstList;
  expect(response.status()).toBe(200);
  await expect(page.locator('[data-shell-page="home"]')).toBeVisible();
  return parseJson<ProjectsListBody>(await response.text(), "首页 GET /api/projects");
}

// ── 1. 样板：create-project-submit（写盘）────────────────────────────────

test("【入口·项目】create-project-submit：提交 → POST 201 → canvas.json＋.project.json 落盘 → 关框＋重拉列表＋通知", async ({
  page,
}) => {
  const name = uniqueProjectName("s");

  // 跳 0（前置）：项目页挂载真读盘（不是被测控件本身，但它是这条链的起点现场）。
  const before = await openProjectsPage(page);
  assertUnderIsolateRoot(before.root);
  assertUnderIsolateRoot(realpathEnsuringDir(before.root));
  await expect(page.locator('[data-testid="projects-panel"]')).toBeVisible();

  // 打开新建对话框（真钮；对话框/输入框不在这条链的断言范围内，仅作前置）。
  await page.locator('[data-action-ui-id="projects-create-open"]').click();
  await expect(page.locator('[data-action-ui-id="create-project-dialog"]')).toBeVisible();
  const input = page.locator('[data-action-ui-id="create-project-name-input"]');
  await input.fill(name);
  const submit = page.locator('[data-action-ui-id="create-project-submit"]');
  await expect(submit).toBeEnabled();

  // 跳 1：点提交 ⇒ 浏览器真发 `POST /api/projects`，请求体带本次唯一名字。
  const createRequest = page.waitForRequest((request) => {
    if (!isBrowserRequest(request, "/api/projects", "POST")) return false;
    const payload = request.postDataJSON() as { name?: unknown } | null;
    return payload?.name === name;
  });
  const createResponse = page.waitForResponse((response) =>
    isBrowserResponse(response, "/api/projects", "POST"),
  );
  // 回体之后的第二次列表读取（跳 4 的一部分）——先挂监听，避免竞态漏捕。
  const relistResponse = waitForListResponse(page);

  await submit.click();

  const request = await createRequest;
  const requestPayload = request.postDataJSON() as { name?: unknown } | null;
  expect(requestPayload?.name).toBe(name);
  expect(request.headers()["content-type"]).toContain("application/json");

  // 跳 2：服务端回执 201（真 HTTP，带请求号）。
  const response = await createResponse;
  expect(response.status()).toBe(201);
  const requestId = response.headers()["x-request-id"];
  expect(requestId, "201 回执必须带 X-Request-Id").toBeTruthy();
  const created = parseJson<CreateProjectBody>(await response.text(), "POST /api/projects");
  expect(created.root).toBe(before.root);
  expect(path.resolve(created.project.dir)).toBe(path.resolve(created.root, name));
  expect(created.project.name).toBe(name);
  expect(created.project.canvasPath).toBe(path.join(created.project.dir, "canvas.json"));
  expect(created.project.isCurrent).toBe(false);
  expect(Number.isInteger(created.project.createdAt)).toBe(true);
  expect(created.project.createdAt).toBeGreaterThan(0);
  expect(created.project.createdAt).toBeLessThanOrEqual(Date.now());

  // 跳 3：盘上真实后果 —— 目录 + 空画布 + createdAt 边车（与回体同值）。
  const projectDir = path.resolve(created.project.dir);
  assertUnderIsolateRoot(projectDir);
  expect(fs.existsSync(projectDir)).toBe(true);
  expect(fs.statSync(projectDir).isDirectory()).toBe(true);
  const canvasPath = path.join(projectDir, "canvas.json");
  const metaPath = path.join(projectDir, ".project.json");
  expect(fs.existsSync(canvasPath), `缺空画布：${canvasPath}`).toBe(true);
  expect(fs.existsSync(metaPath), `缺 createdAt 边车：${metaPath}`).toBe(true);

  const canvas = parseJson<Record<string, unknown>>(
    fs.readFileSync(canvasPath, "utf8"),
    "盘上 canvas.json",
  );
  expect(canvas).toEqual({ version: 1, mode: "workflow", nodes: [], edges: [] });
  const meta = parseJson<{ createdAt: number }>(
    fs.readFileSync(metaPath, "utf8"),
    "盘上 .project.json",
  );
  expect(meta.createdAt).toBe(created.project.createdAt);

  // 跳 4：回体之后 UI 收梢 —— 对话框关闭、列表重拉、通知上屏。
  const relisted = await relistResponse;
  expect(relisted.status()).toBe(200);
  // ★ 这一发 GET 只证「页面真重拉」；**不断言它的回体**——它可能是在创建之前发出、
  //   之后返回的旧快照（实测竞态：relisted 里没有刚建的项目）。服务端真相另取一次。
  const truth = await readProjectsFromGateway();
  expect(truth.status).toBe(200);
  const listed = truth.body.projects.find(
    (row) => path.resolve(row.dir) === projectDir,
  );
  expect(listed, "项目库里必须有刚建的项目").toBeTruthy();
  expect(listed?.name).toBe(name);
  expect(listed?.createdAt).toBe(created.project.createdAt);
  expect(listed?.isCurrent).toBe(false);

  await expect(page.locator('[data-action-ui-id="create-project-dialog"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="projects-notice"]')).toHaveText(`已创建：${name}`);
  await expect(
    page.locator('[data-action-ui-id="projects-row"]').filter({ hasText: name }),
  ).toBeVisible();
});

// ── 2. create-project-dialog（0 步容器）──────────────────────────────────

test("【入口·项目】create-project-dialog：新建入口 → 对话框容器上屏（role/aria/宿主三断言）", async ({
  page,
}) => {
  await openProjectsPage(page);
  const dialog = page.locator('[data-action-ui-id="create-project-dialog"]');
  await expect(dialog).toHaveCount(0);

  await page.locator('[data-action-ui-id="projects-create-open"]').click();

  await expect(dialog).toBeVisible();
  await expect(dialog).toHaveAttribute("role", "dialog");
  await expect(dialog).toHaveAttribute("aria-modal", "true");
  await expect(dialog).toHaveAttribute("aria-label", "新建本地项目");
  // 容器契约：两个子控件都住在它里面（不是两处各画一个假壳）。
  await expect(
    dialog.locator('[data-action-ui-id="create-project-name-input"]'),
  ).toBeVisible();
  await expect(
    dialog.locator('[data-action-ui-id="create-project-submit"]'),
  ).toBeVisible();
});

// ── 3. create-project-name-input（提交闸）────────────────────────────────

test("【入口·项目】create-project-name-input：输入名字 → 提交钮解锁；清空/纯空白 → 重新禁用", async ({
  page,
}) => {
  await openProjectsPage(page);
  await page.locator('[data-action-ui-id="projects-create-open"]').click();
  const input = page.locator('[data-action-ui-id="create-project-name-input"]');
  const submit = page.locator('[data-action-ui-id="create-project-submit"]');

  // 初值空 ⇒ 提交禁用（闸在 trimmedName 上，见 ProjectsPanel.tsx:405）。
  await expect(input).toHaveValue("");
  await expect(submit).toBeDisabled();

  const name = uniqueProjectName("s");
  await input.fill(name);
  await expect(input).toHaveValue(name);
  await expect(submit).toBeEnabled();

  // 纯空白 trim 后为空 ⇒ 重新禁用（同一个闸的另一格）。
  await input.fill("   ");
  await expect(input).toHaveValue("   ");
  await expect(submit).toBeDisabled();

  await input.fill(name);
  await expect(submit).toBeEnabled();
});

// ── 4. global-search.trigger ─────────────────────────────────────────────

test("【入口·顶栏】global-search.trigger：点顶栏搜索 → 事件 → 搜索对话框上屏（并真读项目列表）", async ({
  page,
}) => {
  await page.goto(`${BASE_URL}/#/workspace`);
  await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();

  const projectsLoaded = waitForListResponse(page);
  const trigger = page.locator('[data-action-ui-id="global-search.trigger"]');
  await expect(trigger).toBeVisible();
  await trigger.click();

  const dialog = page.locator('[data-action-ui-id="global-search.dialog"]');
  await expect(dialog).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="global-search.input"]'),
  ).toBeVisible();

  // 中间跳的真实证据：打开搜索面会去项目库取默认组（真 GET /api/projects）。
  const listResponse = await projectsLoaded;
  expect(listResponse.status()).toBe(200);
  const listBody = parseJson<ProjectsListBody>(
    await listResponse.text(),
    "搜索面 GET /api/projects",
  );
  expect(Array.isArray(listBody.projects)).toBe(true);
});

// ── 5–12. 八页导航（原 home-entry-*）────────────────────────────────────
//
// ★ 2026-11-02 P-408 首页改版：首页的「八个入口宫格」已退役（HomeHero/RecentWorks
//   取代旧 HomePage 宫格），`home-entry-*` 锚在源码里归零。导航入口改走**侧栏**
//   `shell-nav-item`——断言不变（hash／页壳／h1／侧栏 aria-current／workspace 真读画布）。

const NAV_EXPECTATIONS = [
  { id: "workspace", title: "工作台" },
  // 「资产」＝P-303 v3 改名（2026-10-28，原「素材库」）；hash id 仍是 assets。
  { id: "assets", title: "资产" },
  { id: "outputs", title: "成片台" },
  // 2026-10-30 改名：h1 与侧栏都叫「工作流」（旧文案「流程库」）。
  { id: "workflows", title: "工作流" },
  { id: "models", title: "模型台" },
  { id: "skills", title: "技能包" },
  { id: "projects", title: "项目" },
  { id: "preferences", title: "偏好" },
] as const;

for (const entry of NAV_EXPECTATIONS) {
  test(`【入口·侧栏】shell-nav-${entry.id}：点击 → hash #/${entry.id} → ${entry.title}页上屏`, async ({
    page,
  }) => {
    await openHomePage(page);
    const entryButton = page.locator(
      `[data-testid="shell-nav-item"][data-shell-page-id="${entry.id}"]`,
    );
    await expect(entryButton).toBeVisible();

    // 工作台入口会真的重建画布组件（挂载即 GET /api/canvas）——先挂监听再点。
    const canvasLoaded =
      entry.id === "workspace"
        ? page.waitForResponse((response) =>
            isBrowserResponse(response, "/api/canvas", "GET"),
          )
        : null;

    await entryButton.click();

    // 末跳 1：hash 落位（SPA 导航，不是整页刷新）。
    await expect
      .poll(() => new URL(page.url()).hash, {
        message: `hash 应落到 #/${entry.id}`,
      })
      .toBe(`#/${entry.id}`);

    // 末跳 2：目标页真上屏（页壳 + 标题），侧栏当前项同步。
    const targetPage = page.locator(`[data-shell-page="${entry.id}"]`);
    await expect(targetPage).toBeVisible();
    await expect(targetPage.locator("h1")).toHaveText(entry.title);
    await expect(
      page.locator(
        `[data-testid="shell-nav-item"][data-shell-page-id="${entry.id}"]`,
      ),
    ).toHaveAttribute("aria-current", "page");

    if (canvasLoaded !== null) {
      const canvasResponse = await canvasLoaded;
      expect(canvasResponse.status()).toBe(200);
      const canvasBody = parseJson<Record<string, unknown>>(
        await canvasResponse.text(),
        "工作台 GET /api/canvas",
      );
      expect(canvasBody.version).toBe(1);
    }
  });
}

// ── 13. 首启态 Hero（原 home-recent-empty-action；P-408 首页改版）────────────
//
// ★ 旧「空根 ⇒ 空态卡 + 去项目页」随首页改版退役：空根时新首页渲染 HomeHero 的
//   **first 模式**（`新建项目` / `试试画布`），没有空态卡。本格保留原意图（空根仍可
//   导航），断言改到新入口。
// ★ 空根靠**临时改名隔离根下的项目根**（老测试同一手法）：`list_projects` 对不存在的
//   根早返回空表。要求网关当前工作区**不在项目根内**（本文件此格先于任何 switch 跑）；
//   若 Windows 拒绝改名（活句柄），整条 skip 并写明原因，不把环境态当产品红。
test("【入口·首页】home-hero-first：空项目根 ⇒ 首启态两入口；点「试试画布」→ #/workspace＋工作台页上屏", async ({
  page,
}) => {
  const rootInfo = await readProjectsFromGateway();
  expect(rootInfo.status).toBe(200);
  const projectsRoot = rootInfo.body.root;
  assertUnderIsolateRoot(projectsRoot);
  const backupRoot = `${projectsRoot}.p429-empty-${RUN_TOKEN}`;
  assertUnderIsolateRoot(backupRoot);
  const rootExisted = fs.existsSync(projectsRoot);
  let renamed = false;
  if (rootExisted) {
    try {
      fs.renameSync(projectsRoot, backupRoot);
      renamed = true;
    } catch (error) {
      test.skip(
        true,
        `项目根被占用、无法临时改名（${String(error)}）；本格要求当前工作区不在项目根内（见 web/e2e/README.md）`,
      );
      return;
    }
  }

  try {
    const homeList = waitForListResponse(page);
    await page.goto(`${BASE_URL}/#/home`);
    const homeResponse = await homeList;
    expect(homeResponse.status()).toBe(200);
    const homeBody = parseJson<ProjectsListBody>(
      await homeResponse.text(),
      "首页 GET /api/projects（空根）",
    );
    expect(homeBody.projects).toEqual([]);

  await expect(page.locator('[data-testid="home-hero"]')).toBeVisible();
  const tryCanvas = page.locator('[data-action-ui-id="home-try-canvas"]');
  const newProject = page.locator('[data-action-ui-id="home-new-project"]');
  await expect(tryCanvas).toBeVisible();
  await expect(newProject).toBeVisible();

  // 末跳：工作台入口真重建画布（挂载即 GET /api/canvas）。
  const canvasLoaded = page.waitForResponse((response) =>
    isBrowserResponse(response, "/api/canvas", "GET"),
  );
  await tryCanvas.click();
  await expect
    .poll(() => new URL(page.url()).hash, { message: "应落到 #/workspace" })
    .toBe("#/workspace");
  await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();
  const canvasResponse = await canvasLoaded;
  expect(canvasResponse.status()).toBe(200);
    const canvasBody = parseJson<Record<string, unknown>>(
      await canvasResponse.text(),
      "工作台 GET /api/canvas",
    );
    expect(canvasBody.version).toBe(1);
  } finally {
    if (renamed) fs.renameSync(backupRoot, projectsRoot);
  }
});

// ── 14. home-recent-retry（真离线失败 → 恢复后真 GET）──────────────────
//
// ★ 2026-11-02 P-408 首页改版：旧「最近项目行」(`home-recent-list`/`home-recent-row`)
//   退役，改 `HomeRecentWorks`（当前项目卡 `home-recent-works`/`home-recent-work-card`）。
//   本格保留原链路：真离线失败 → 恢复 → 点重试 → 真 GET 200 → 作品区重新上屏。
test("【入口·首页】home-recent-retry：离线失败态 → 恢复网络点重试 → GET 200 → 作品区上屏", async ({
  page,
  context,
}) => {
  const name = uniqueProjectName("r");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);

  // ★ 不在这里 switch：切进项目根会让后续文件（projects-rest 等）在 Windows 上换绑失败
  //   （项目目录有活句柄）。首页作品区对「当前项目」渲染即可，不要求 fixture 是当前项目。

  // 先在线把壳装好（离线后不再需要加载文档），再切到别的页、断网、切回首页触发真失败。
  await page.goto(`${BASE_URL}/#/workspace`);
  await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();
  await page.evaluate(() => {
    window.location.hash = "#/projects";
  });
  await expect(page.locator('[data-shell-page="projects"]')).toBeVisible();

  await context.setOffline(true);
  try {
    await page.evaluate(() => {
      window.location.hash = "#/home";
    });
    await expect(page.locator('[data-shell-page="home"]')).toBeVisible();
    // 失败态＝真网络失败（fetch 抛），不是 `page.route` 造的 4xx/5xx。
    await expect(page.locator('[data-testid="home-recent-error"]')).toBeVisible();
    await expect(
      page.locator('[data-action-ui-id="home-recent-retry"]'),
    ).toBeVisible();
  } finally {
    await context.setOffline(false);
  }

  // 恢复后点重试：末跳必须是真 GET + 作品区重新上屏。
  const retryList = waitForListResponse(page);
  await page.locator('[data-action-ui-id="home-recent-retry"]').click();
  const retryResponse = await retryList;
  expect(retryResponse.status()).toBe(200);
  const retryBody = parseJson<ProjectsListBody>(
    await retryResponse.text(),
    "重试后的 GET /api/projects",
  );
  const listed = retryBody.projects.find(
    (row) => path.resolve(row.dir) === projectDir,
  );
  expect(listed, "重试后列表里必须有 fixture 项目").toBeTruthy();
  expect(listed?.name).toBe(name);

  await expect(page.locator('[data-testid="home-recent-error"]')).toHaveCount(0);
  await expect(
    page.locator('[data-action-ui-id="home-recent-retry"]'),
  ).toHaveCount(0);
  await expect(page.locator('[data-testid="home-recent-works"]')).toBeVisible();
  await expect(page.locator('[data-testid="home-recent-work-card"]').first()).toBeVisible();
});

// ── 15. home-recent-project-action ──────────────────────────────────────
//
// 旧 `home-recent-open`（最近项目行上的「打开」）随 P-408 首页改版退役：新首页只展示
// **当前项目**卡，动作 id 是 `home-recent-project-action`。现产品语义（`HomePage.handleContinue`）：
// `current.isCurrent === true` ⇒ **只导航**（不重复发 switch、不派画布重读）。
// ★ 本格不制造 switch：用栈现有的当前项目即可；切进项目根会让后续文件在 Windows 上换绑失败。
test("【入口·首页】home-recent-project-action：点当前项目卡动作 → #/workspace（当前项目只导航、不重复 switch）", async ({
  page,
}) => {
  await openHomePage(page);
  // 等 ready 面落地：Hero 两模式都画；作品区只在「有当前项目」时画。
  await expect(page.locator('[data-testid="home-hero"]')).toBeVisible({ timeout: 20_000 });
  const works = page.locator('[data-testid="home-recent-works"]');
  const hasWorks = await works
    .waitFor({ state: "visible", timeout: 5_000 })
    .then(() => true)
    .catch(() => false);
  if (!hasWorks) {
    test.skip(true, "首页处于首启态（无当前项目）：本格需要已有当前项目");
    return;
  }
  const cards = page.locator('[data-testid="home-recent-work-card"]');
  await expect(cards.first()).toBeVisible();
  const card = cards.first();
  const action = card.locator('[data-action-ui-id="home-recent-project-action"]');
  await expect(action).toBeVisible();

  let switchPosts = 0;
  page.on("request", (request) => {
    if (isBrowserRequest(request, "/api/projects/switch", "POST")) switchPosts += 1;
  });
  await action.click();

  // 末跳：落到工作台；**当前项目只导航**——不再发 switch（`handleContinue` 的 isCurrent 早退）。
  await expect
    .poll(() => new URL(page.url()).hash, { message: "打开后应落到 #/workspace" })
    .toBe("#/workspace");
  await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();
  expect(switchPosts, "当前项目不应再发 switch（只导航）").toBe(0);
});
