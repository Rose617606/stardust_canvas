/**
 * 控件全量测试 · R22 路：项目／顶栏剩余 15（15 个控件）
 *
 * ## 本文件覆盖的控件与链路坐标（来源＝项目顶栏首页族链路勘测（2026-10-17，不入本仓）实读行号）
 *
 * | 控件 id | 步数 | 第一跳 | 中间各跳 | 末跳 | 终点类型 |
 * |---|---|---|---|---|---|
 * | `projects-refresh` | 4 | `ProjectsPanel.tsx:249` onClick → `load`（`:157`） | `projectsApi.ts:107 listProjects` → `GET /api/projects` → `routers/projects.py:110`＋`server/projects.py:370`（`os.scandir` 读盘） | `setState({kind:"ready"})`（`:161`）→ 列表按后端序上屏 | UI 状态（读盘） |
 * | `projects-row` | 0 | 纯容器 `ProjectCard.tsx` 的 `ProjectCard`（`<li>`；整卡覆盖层 `projects-row-open` 另计） | — | —（无动作；测试断言容器契约与宿主角） | 无动作 |
 * | `projects-row-detail` | 3 | `ProjectCard.tsx` 的 `ProjectCard`「详情」钮 onClick → `ProjectsPanel` 的 `onOpenDetail(row)` | `ProjectsPage` 的 `navigate("projects", row.dir)` 写 hash＋切分支 → 详情页 `load()`／`scanMedia` 两次读盘 | 详情页（面包屑＋资产网格）稳定上屏 | UI 状态（两次读盘） |
 * | `projects-open` | 5 | `ProjectCard.tsx` 的 `ProjectCard`「打开」钮 onClick → `ProjectsPanel` 的 `handleSwitch` | ① `POST /api/projects/switch` ② `switch_workspace`（预检→停监听→`rebind`→重挂→`boot_workspace`）③ `load()` 重拉列表 ④ `ProjectsPage.handleSwitched` 派 `CANVAS_RELOAD_EVENT_NAME`＋`navigate("workspace")` | 服务端换绑完成（盘上新工作区 `.stardust/index.sqlite`）；**自动进工作台**；画布按新工作区重建（`GET /api/canvas` 回新工作区空画布） | 服务端换绑（写盘）＋UI 重读 |
 * | `projects-search` | 1 | `ProjectsPanel.tsx:275-283` onChange（`:278`）→ `setQuery` | — | `visibleRows` 重算（`:174-195`）→ 列表过滤；无命中出「没有匹配的项目」 | UI 状态 |
 * | `projects-archive-section` | 0 | 纯容器 `ProjectsPage.tsx:166-169` | — | —（无动作；测试断言容器契约与 ArchivePanel 宿主） | 无动作 |
 * | `projects-list-section` | 0 | 纯容器 `ProjectsPage.tsx:154-157` | — | —（无动作；测试断言容器契约与 ProjectsPanel 宿主） | 无动作 |
 * | `projects-create-open` | 1 | `ProjectsPanel.tsx:254-259` onClick → `setDraftName("")`／`setNotice("")`／`setCreateOpen(true)` | — | 新建对话框 `create-project-dialog` 上屏（`:367-373`），输入框空、提交钮禁用、旧通知被清 | UI 状态 |
 * | `project-detail.breadcrumb` | 0 | 纯容器 `ProjectDetailPanel.tsx:406-408` | — | —（无动作；测试断言容器契约：根钮＋分隔＋当前都在容器内） | 无动作 |
 * | `project-detail.breadcrumb-root` | 2 | `ProjectDetailPanel.tsx:414-427` onClick（id `:416`、onClick `:417`）→ `onBackToProjects` | `ProjectsPage.tsx:141 navigate("projects")` → `useHashRoute.ts:138-146` 清第二段、写 hash＋`setRoute`；列表分支重挂并发 `GET /api/projects` | `ProjectsPage.tsx:147-175` 列表分支上屏 | UI 状态（读盘） |
 * | `project-detail.breadcrumb-current` | 0 | 纯显示 `ProjectDetailPanel.tsx:433-440` | — | —（显示件；测试断言文本＝项目名＋`aria-current=page`） | 显示件 |
 * | `projects-sort` | 1 | `ProjectsPanel.tsx:287-298` 触发（id `:294`）→ Radix 菜单开 | — | 三档菜单上屏（`:299-315`） | UI 状态 |
 * | `projects-sort-name` | 1 | `ProjectsPanel.tsx:300-314` item（id `:307`）onClick → `setSort("name")`（`:308`） | — | `localeCompare(zh-Hans-CN, {numeric:true})`（`:185-192`）→ 行序重排 | UI 状态 |
 * | `projects-sort-updated` | 1 | 同上 → `setSort("updated")` | — | 行序回后端原序（`:193` 的 Why）；`visibleRows` 重算 | UI 状态 |
 * | `projects-sort-created` | 1 | 同上 → `setSort("created")` | — | `matched.sort(createdAt 降序)`（`:179-184`）→ 行序重排 | UI 状态 |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口由跑测命令给
 *   （本路预留：网关 8891／vite 5241）。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**方法 + 路径**，写类请求再加**本次请求体身份**
 *   （唯一项目目录）；scan-media 谓词再带 `dir` 身份。
 * - 真库/盘：隔离根由 `E2E_ISOLATE_ROOT` 指定（`%TEMP%/2c-e2e/controls-r22/`）；
 *   项目根从 `GET /api/projects` 回体里**现读**（`root`），不在测试里猜一个路径，
 *   并断言它落在隔离根下。写类控件断的是盘上文件（`.stardust/index.sqlite`）与回体字段，
 *   不是"函数被调用"。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ★ 测试数据准备说明：所有 fixture 项目经**真 HTTP** `POST /api/projects` 建立（真写盘）；
 *   排序用例用 `fs.utimesSync` 调整隔离根内 fixture 的 `canvas.json` mtime 来制造
 *   「最近更新」序与「字母顺序」「最近创建」序不同的现场（只动隔离根下的临时文件）。
 *
 * 运行命令见本轮控件测试记录 r22（不入本仓）。
 */
import { expect, test, type Page, type Request, type Response as PlaywrightResponse } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const BASE_URL = (process.env.E2E_BASE_URL ?? "http://localhost:5241").replace(/\/+$/, "");
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8891").replace(/\/+$/, "");
const ISOLATE_ROOT = requireEnvOrSkip("E2E_ISOLATE_ROOT", "无法证明写路径落在隔离根下");

const RUN_TOKEN = crypto.randomUUID().replace(/-/g, "").slice(0, 8);
const CANVAS_RELOAD_EVENT_NAME = "flowforge:canvas-reload";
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

interface ScannedFile {
  name: string;
  absolutePath: string;
}

interface ScanMediaBody {
  files: ScannedFile[];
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

/** 本项目唯一名字（≤20 字符，服务端按码点截 20）。 */
function uniqueProjectName(kind: string): string {
  return `r22-${kind}-${RUN_TOKEN}`;
}

function samePath(left: string, right: string): boolean {
  return path.resolve(left).toLowerCase() === path.resolve(right).toLowerCase();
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

/** `GET /api/files/scan-media?dir=<目录>&limit=` 的身份谓词（目录按大小写不敏感比）。 */
function waitForScanMediaResponse(page: Page, directory: string): Promise<PlaywrightResponse> {
  return page.waitForResponse((response) => {
    if (!isBrowserResponse(response, "/api/files/scan-media", "GET")) return false;
    const requestedDir = new URL(response.url()).searchParams.get("dir");
    return requestedDir !== null && samePath(requestedDir, directory);
  });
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

/** 项目详情的 hash 形态（与 `useHashRoute.shellRouteHash` 同构）。 */
function projectDetailHash(projectDir: string): string {
  return `#/projects/${encodeURIComponent(projectDir)}`;
}

/** 直接打详情页并在加载链（列表读＋scan-media）落地后返回两个回体。 */
async function openProjectDetailPage(
  page: Page,
  projectDir: string,
): Promise<{ listBody: ProjectsListBody; scanBody: ScanMediaBody }> {
  const listResponse = waitForListResponse(page);
  const scanResponse = waitForScanMediaResponse(page, projectDir);
  await page.goto(`${BASE_URL}/${projectDetailHash(projectDir)}`);
  await expect(page.locator('[data-testid="project-detail-panel"]')).toBeVisible();
  const list = await listResponse;
  expect(list.status()).toBe(200);
  const scan = await scanResponse;
  expect(scan.status()).toBe(200);
  return {
    listBody: parseJson<ProjectsListBody>(await list.text(), "详情页 GET /api/projects"),
    scanBody: parseJson<ScanMediaBody>(await scan.text(), "详情页 GET /api/files/scan-media"),
  };
}

/** 某个项目卡片（按名字精确到本 run 的唯一 token）。 */
function findProjectRow(page: Page, name: string) {
  return page.locator('[data-action-ui-id="projects-row"]').filter({ hasText: name });
}

/** 当前列表上屏的名字顺序（只取 `projects-row-name` 文本）。 */
async function readRowOrder(page: Page): Promise<string[]> {
  return (await page.locator('[data-testid="projects-row-name"]').allTextContents()).map((text) =>
    text.trim(),
  );
}

function indexOfName(order: string[], name: string): number {
  return order.findIndex((candidate) => candidate === name);
}

/** 文件系统 mtime（毫秒秒表口径给 `fs.utimesSync` 用）。 */
function setCanvasMtime(projectDir: string, epochMs: number): void {
  const canvasPath = path.join(projectDir, "canvas.json");
  expect(fs.existsSync(canvasPath), `缺少画布文件：${canvasPath}`).toBe(true);
  const seconds = epochMs / 1000;
  fs.utimesSync(canvasPath, seconds, seconds);
}

// ── 0. 样板：projects-open（写入类）──────────────────────────────────────
//
// 链：点「打开」→ POST /api/projects/switch → 服务端换绑（预检/停监听/rebind/起重）
//     → 盘上新工作区库 → 回体重拉列表 → 画布重载事件＋自动导航工作台 → 画布按新工作区重读。

test("【入口·项目】projects-open：点打开 → POST switch 200 → 服务端换绑＋盘上工作区库 → 自动进工作台＋画布重读", async ({
  page,
}) => {
  const name = uniqueProjectName("open");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);

  // 跳 0（前置）：项目页挂载真读盘（这条链的起点现场）。
  const before = await openProjectsPage(page);
  assertUnderIsolateRoot(before.root);
  const currentBefore = path.resolve(before.current);
  expect(currentBefore, "fixture 项目不能已经是当前工作区（否则 changed 恒 false）").not.toBe(
    projectDir,
  );

  const row = findProjectRow(page, name);
  await expect(row).toBeVisible();
  await expect(row.locator('[data-action-ui-id="projects-open"]')).toBeEnabled();

  // 跳 4 的客户端证据：`ProjectsPage.handleSwitched` 派 `CANVAS_RELOAD_EVENT_NAME`。
  await page.evaluate((eventName) => {
    const probeWindow = window as Window & { __r22CanvasReloadCount?: number };
    probeWindow.__r22CanvasReloadCount = 0;
    window.addEventListener(eventName, () => {
      probeWindow.__r22CanvasReloadCount = (probeWindow.__r22CanvasReloadCount ?? 0) + 1;
    });
  }, CANVAS_RELOAD_EVENT_NAME);

  // 监听先挂齐，避免竞态漏捕（请求／回执／回体后的重拉／自动导航后的画布重读）。
  const switchRequest = page.waitForRequest((request) => {
    if (!isBrowserRequest(request, "/api/projects/switch", "POST")) return false;
    const payload = request.postDataJSON() as { dir?: unknown } | null;
    return typeof payload?.dir === "string" && samePath(payload.dir, projectDir);
  });
  const switchResponse = page.waitForResponse((response) =>
    isBrowserResponse(response, "/api/projects/switch", "POST"),
  );
  const relistResponse = waitForListResponse(page);
  const canvasLoaded = page.waitForResponse((response) =>
    isBrowserResponse(response, "/api/canvas", "GET"),
  );

  await row.locator('[data-action-ui-id="projects-open"]').click();

  // 跳 1：点「打开」⇒ 浏览器真发 `POST /api/projects/switch`，体里是本次唯一目录。
  const request = await switchRequest;
  const payload = request.postDataJSON() as { dir?: unknown } | null;
  expect(typeof payload?.dir).toBe("string");
  expect(samePath(String(payload?.dir), projectDir)).toBe(true);
  expect(request.headers()["content-type"]).toContain("application/json");

  // 跳 2：换绑回执 200（服务端真换了格）。
  const response = await switchResponse;
  expect(response.status()).toBe(200);
  expect(response.headers()["x-request-id"], "switch 回执必须带 X-Request-Id").toBeTruthy();
  const switched = parseJson<SwitchProjectBody>(
    await response.text(),
    "POST /api/projects/switch",
  );
  expect(switched.ok).toBe(true);
  expect(switched.changed).toBe(true);
  expect(samePath(switched.dir, projectDir)).toBe(true);
  expect(switched.name).toBe(name);
  expect(typeof switched.previousDir).toBe("string");
  expect(samePath(String(switched.previousDir), currentBefore)).toBe(true);

  // 跳 3：服务端状态真变了 —— 再读一次项目库，current / isCurrent 都指向新格。
  const afterSwitch = await readProjectsFromGateway();
  expect(afterSwitch.status).toBe(200);
  expect(samePath(afterSwitch.body.current, projectDir)).toBe(true);
  const currentRow = afterSwitch.body.projects.find((candidate) =>
    samePath(candidate.dir, projectDir),
  );
  expect(currentRow, "换绑后项目库回体里必须有这一格").toBeTruthy();
  expect(currentRow?.isCurrent).toBe(true);

  // 跳 3 的盘上后果：新工作区真被开起来过（rebind 会建 vault 库）。
  const vaultDb = path.join(projectDir, ".stardust", "index.sqlite");
  expect(fs.existsSync(vaultDb), `换绑后应有工作区库：${vaultDb}`).toBe(true);
  expect(fs.statSync(vaultDb).size).toBeGreaterThan(0);

  // 跳 4：回体之后 `load()` 重拉列表——这一发 GET 只证「页面真重拉」；
  //   **不断言它的回体**：它可能是 switch 之前发出、之后返回的旧快照（实测竞态）。
  //   服务端真相用上一跳 `afterSwitch`（与 switch 回体同源）。
  const relisted = await relistResponse;
  expect(relisted.status()).toBe(200);
  const relistedRow = afterSwitch.body.projects.find((candidate) =>
    samePath(candidate.dir, projectDir),
  );
  expect(relistedRow, "项目库里必须有刚打开的项目").toBeTruthy();
  expect(relistedRow?.isCurrent).toBe(true);
  expect(samePath(afterSwitch.body.current, projectDir)).toBe(true);

  // 末跳：换绑成功派一次画布重载事件。
  await expect
    .poll(
      () =>
        page.evaluate(
          () =>
            (window as Window & { __r22CanvasReloadCount?: number }).__r22CanvasReloadCount ?? 0,
        ),
      { message: "换绑成功后应派一次 CANVAS_RELOAD_EVENT_NAME" },
    )
    .toBe(1);

  // P-128：打开是显式导航——自动进工作台，不再停在项目页看「已切换」提示。
  await expect
    .poll(() => new URL(page.url()).hash, {
      message: "打开后应自动落到工作台 hash",
    })
    .toBe("#/workspace");
  await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();
  await expect(page.locator('[data-testid="projects-notice"]')).toHaveCount(0);

  // 末跳（画布重读）：`App` 翻 reloadKey 后，画布组件按新工作区重建并真读盘。
  const canvasResponse = await canvasLoaded;
  expect(canvasResponse.status()).toBe(200);
  const canvasBody = parseJson<Record<string, unknown>>(
    await canvasResponse.text(),
    "换绑后 GET /api/canvas",
  );
  expect(canvasBody).toEqual({ version: 1, mode: "workflow", nodes: [], edges: [] });
  await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();
});

// ── 1. projects-refresh（读盘）───────────────────────────────────────────

test("【入口·项目】projects-refresh：刷新 → GET /api/projects 200 → 新项目按后端序上屏", async ({
  page,
}) => {
  const nameBefore = uniqueProjectName("refa");
  const fixtureBefore = await createProjectViaGateway(nameBefore);
  assertUnderIsolateRoot(fixtureBefore.body.project.dir);

  const listBefore = await openProjectsPage(page);
  assertUnderIsolateRoot(listBefore.root);
  await expect(findProjectRow(page, nameBefore)).toBeVisible();

  // 页面之外建一格（真写盘）。★ 2026-11 起不再断言「点刷新前 DOM 里一定没有」：
  //   外部写盘可能触发壳层重挂/重拉（实测出现过早上屏）；本格的硬判据是**点刷新真发
  //   GET /api/projects，回体与上屏都带这一格**。
  const nameNew = uniqueProjectName("refb");
  const fixtureNew = await createProjectViaGateway(nameNew);
  const newProjectDir = path.resolve(fixtureNew.body.project.dir);
  assertUnderIsolateRoot(newProjectDir);

  // 跳 1：点「刷新」⇒ 真发 `GET /api/projects`。
  const refreshRequest = page.waitForRequest((request) =>
    isBrowserRequest(request, "/api/projects", "GET"),
  );
  const refreshResponse = waitForListResponse(page);
  await page.locator('[data-action-ui-id="projects-refresh"]').click();

  const request = await refreshRequest;
  expect(request.method()).toBe("GET");

  // 跳 2：真回执 200，回体里带刚建的那一格（真读盘）。
  const response = await refreshResponse;
  expect(response.status()).toBe(200);
  expect(response.headers()["x-request-id"]).toBeTruthy();
  const body = parseJson<ProjectsListBody>(await response.text(), "刷新后的 GET /api/projects");
  const listed = body.projects.find((candidate) => samePath(candidate.dir, newProjectDir));
  expect(listed, "刷新回体里必须有新项目").toBeTruthy();
  expect(listed?.name).toBe(nameNew);
  expect(samePath(body.root, listBefore.root)).toBe(true);

  // 末跳：新行上屏（读盘结果可见）。
  await expect(findProjectRow(page, nameNew)).toBeVisible();
  await expect(findProjectRow(page, nameBefore)).toBeVisible();
});

// ── 2. projects-row（0 步容器）───────────────────────────────────────────

test("【入口·项目】projects-row：卡片容器契约（li／网格宿主／封面＋名字＋两枚动作把手）", async ({
  page,
}) => {
  const name = uniqueProjectName("row");
  await createProjectViaGateway(name);
  await openProjectsPage(page);

  const row = findProjectRow(page, name);
  await expect(row).toBeVisible();
  // 容器契约：列表项（不是按钮），住在项目网格里。
  await expect(row).toHaveJSProperty("tagName", "LI");
  await expect(page.locator('[data-testid="projects-list"]')).toBeVisible();
  await expect(
    page.locator('[data-testid="projects-list"] > [data-action-ui-id="projects-row"]').filter({ hasText: name }),
  ).toHaveCount(1);
  // 卡内五件：封面位、名字、整卡覆盖层、详情钮、打开钮（整卡＝打开；详情是独立钮）。
  await expect(row.locator('[data-testid="projects-cover"]')).toBeVisible();
  await expect(row.locator('[data-testid="projects-row-name"]')).toHaveText(name);
  await expect(row.locator('[data-action-ui-id="projects-row-open"]')).toHaveCount(1);
  await expect(row.locator('[data-action-ui-id="projects-row-detail"]')).toHaveCount(1);
  await expect(row.locator('[data-action-ui-id="projects-row-detail"]')).toHaveText("详情");
  await expect(row.locator('[data-action-ui-id="projects-open"]')).toHaveCount(1);
});

// ── 3. projects-row-detail（3 跳，两次读盘）──────────────────────────────

test("【入口·项目】projects-row-detail：点「详情」→ hash 详情 → 读名单＋scan-media → 面包屑＋资产卡上屏", async ({
  page,
}) => {
  const name = uniqueProjectName("det");
  const fixture = await createProjectViaGateway(name);
  const projectDir = path.resolve(fixture.body.project.dir);
  assertUnderIsolateRoot(projectDir);
  // 盘上放一张图（隔离根内），让 scan-media 有真实一行可上屏。
  const probeName = `probe-${RUN_TOKEN}.png`;
  fs.writeFileSync(
    path.join(projectDir, probeName),
    Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
      "base64",
    ),
  );

  await openProjectsPage(page);
  const row = findProjectRow(page, name);
  await expect(row).toBeVisible();

  // 中间跳的两发读请求先挂监听（详情页挂载即发）。
  const detailList = waitForListResponse(page);
  const detailScan = waitForScanMediaResponse(page, projectDir);

  await row.locator('[data-action-ui-id="projects-row-detail"]').click();

  // 跳 1：路由写 hash（第二段＝encodeURIComponent(项目目录)）。
  await expect
    .poll(() => new URL(page.url()).hash, { message: "应落到项目详情 hash" })
    .toBe(projectDetailHash(projectDir));

  // 跳 2/3：详情面板自己读名单（真 GET 200，回体里有这一格）。
  const listResponse = await detailList;
  expect(listResponse.status()).toBe(200);
  const listBody = parseJson<ProjectsListBody>(
    await listResponse.text(),
    "详情页 GET /api/projects",
  );
  const listedRow = listBody.projects.find((candidate) => samePath(candidate.dir, projectDir));
  expect(listedRow, "详情页名单里必须有这一格").toBeTruthy();
  expect(listedRow?.name).toBe(name);

  // 跳 4：scan-media 真扫盘（dir＝本次唯一目录，limit＝PAGE_SIZE+1=101）。
  const scanResponse = await detailScan;
  expect(scanResponse.status()).toBe(200);
  const scanUrl = new URL(scanResponse.url());
  expect(scanUrl.searchParams.get("limit")).toBe("101");
  const scanBody = parseJson<ScanMediaBody>(
    await scanResponse.text(),
    "详情页 GET /api/files/scan-media",
  );
  expect(scanBody.files.some((file) => file.name === probeName)).toBe(true);

  // 末跳：详情页稳定上屏 —— 面包屑当前格＝项目名，资产网格出现刚放的那张图。
  await expect(page.locator('[data-testid="project-detail-panel"]')).toBeVisible();
  await expect(page.locator('[data-action-ui-id="project-detail.breadcrumb-current"]')).toHaveText(
    name,
  );
  await expect(
    page.locator('[data-testid="project-assets-card"]').filter({ hasText: probeName }),
  ).toBeVisible();
});

// ── 4. projects-search（1 跳，客户端过滤）────────────────────────────────

test("【入口·项目】projects-search：输入过滤 → 只剩命中行；无命中 → 「没有匹配的项目」；清空复原", async ({
  page,
}) => {
  const nameFind = uniqueProjectName("find");
  const nameOther = uniqueProjectName("other");
  await createProjectViaGateway(nameFind);
  await createProjectViaGateway(nameOther);
  await openProjectsPage(page);

  await expect(findProjectRow(page, nameFind)).toBeVisible();
  await expect(findProjectRow(page, nameOther)).toBeVisible();

  const search = page.locator('[data-action-ui-id="projects-search"]');

  // 跳 1：命中过滤（客户端重算 visibleRows，不发请求）。
  await search.fill("find");
  await expect(search).toHaveValue("find");
  await expect(findProjectRow(page, nameFind)).toBeVisible();
  await expect(findProjectRow(page, nameOther)).toHaveCount(0);

  // 无命中 ⇒ 空态标题。
  await search.fill("no-such-project-xyz");
  await expect(page.locator('[data-testid="projects-empty"]')).toBeVisible();
  await expect(page.locator('[data-testid="projects-empty"]')).toContainText("没有匹配的项目");
  await expect(findProjectRow(page, nameFind)).toHaveCount(0);

  // 清空 ⇒ 两行都回来。
  await search.fill("");
  await expect(findProjectRow(page, nameFind)).toBeVisible();
  await expect(findProjectRow(page, nameOther)).toBeVisible();
  await expect(page.locator('[data-testid="projects-empty"]')).toHaveCount(0);
});

// ── 5. projects-create-open（1 跳，清草稿＋清通知）───────────────────────

test("【入口·项目】projects-create-open：点新建 → 对话框上屏（空草稿／提交禁用／旧通知被清）", async ({
  page,
}) => {
  const noticeName = uniqueProjectName("crtui");
  const dialog = page.locator('[data-action-ui-id="create-project-dialog"]');
  const input = page.locator('[data-action-ui-id="create-project-name-input"]');
  const submit = page.locator('[data-action-ui-id="create-project-submit"]');

  await openProjectsPage(page);
  await expect(dialog).toHaveCount(0);

  // 前置：先用真「新建」制造一条「已创建」通知（成功路径留在项目页）。
  // Why 不用「打开」当脚手架：P-128 后打开会自动跳工作台，旧通知随列表一起卸载。
  await page.locator('[data-action-ui-id="projects-create-open"]').click();
  await expect(dialog).toBeVisible();
  await input.fill(noticeName);
  await submit.click();
  await expect(dialog).toHaveCount(0);
  await expect(page.locator('[data-testid="projects-notice"]')).toHaveText(
    `已创建：${noticeName}`,
  );

  // 跳 1：点「新建」⇒ 对话框上屏；草稿清空、提交禁用、旧通知消失。
  await page.locator('[data-action-ui-id="projects-create-open"]').click();
  await expect(dialog).toBeVisible();
  await expect(input).toHaveValue("");
  await expect(submit).toBeDisabled();
  await expect(page.locator('[data-testid="projects-notice"]')).toHaveCount(0);

  // 取消后再开：草稿确实被清（同一处理器的 setDraftName("")）。
  await input.fill("draft-name");
  await expect(input).toHaveValue("draft-name");
  await dialog.getByRole("button", { name: "取消" }).click();
  await expect(dialog).toHaveCount(0);
  await page.locator('[data-action-ui-id="projects-create-open"]').click();
  await expect(dialog).toBeVisible();
  await expect(input).toHaveValue("");
});

// ── 6. projects-archive-section（0 步容器）───────────────────────────────

// ★ UX-12（2026-11-02）：容器 id 改为 `projects-tools-section`，归档默认折叠——
//   断言面板可见前先点开「项目工具」摘要行。
test("【入口·项目】projects-tools-section：页底容器契约（住项目页／ArchivePanel 在容器内）", async ({
  page,
}) => {
  const name = uniqueProjectName("arc");
  await createProjectViaGateway(name);
  await openProjectsPage(page);

  const listSection = page.locator('[data-action-ui-id="projects-list-section"]');
  const archiveSection = page.locator('[data-action-ui-id="projects-tools-section"]');
  await expect(listSection).toBeVisible();
  await expect(archiveSection).toBeVisible();
  await page.getByText("项目工具", { exact: true }).click();

  // 宿主关系：归档容器在项目页里，且装的是真的 ArchivePanel（不是空壳）。
  await expect(
    page.locator('[data-shell-page="projects"] [data-action-ui-id="projects-tools-section"]'),
  ).toHaveCount(1);
  await expect(archiveSection.locator('[data-testid="archive-panel"]')).toBeVisible();
  await expect(archiveSection.locator('[data-action-ui-id="archive.panel"]')).toHaveCount(1);
  await expect(archiveSection).toContainText("项目备份与恢复");
  // 归档不装在列表容器里（两段各管各的）。
  await expect(listSection.locator('[data-testid="archive-panel"]')).toHaveCount(0);

  // 位序：归档在列表之下（页底那一段）。
  const listBox = await listSection.boundingBox();
  const archiveBox = await archiveSection.boundingBox();
  expect(listBox).not.toBeNull();
  expect(archiveBox).not.toBeNull();
  expect(archiveBox!.y).toBeGreaterThanOrEqual(listBox!.y + listBox!.height - 1);
});

// ── 7. projects-list-section（0 步容器）──────────────────────────────────

test("【入口·项目】projects-list-section：主体容器契约（ProjectsPanel ＋ 工具栏动作都在容器内）", async ({
  page,
}) => {
  const name = uniqueProjectName("lst");
  await createProjectViaGateway(name);
  await openProjectsPage(page);

  const listSection = page.locator('[data-action-ui-id="projects-list-section"]');
  await expect(listSection).toBeVisible();
  await expect(listSection.locator('[data-testid="projects-panel"]')).toHaveCount(1);
  await expect(listSection.locator('[data-action-ui-id="projects-refresh"]')).toHaveCount(1);
  await expect(listSection.locator('[data-action-ui-id="projects-create-open"]')).toHaveCount(1);
  await expect(listSection.locator('[data-action-ui-id="projects-search"]')).toHaveCount(1);
  await expect(listSection.locator('[data-action-ui-id="projects-sort"]')).toHaveCount(1);
  await expect(listSection.locator('[data-testid="projects-list"]')).toBeVisible();
  await expect(listSection.filter({ hasText: name })).toBeVisible();
});

// ── 8. project-detail.breadcrumb（0 步容器）──────────────────────────────

test("【入口·项目详情】project-detail.breadcrumb：面包屑容器契约（根钮＋分隔＋当前格同住）", async ({
  page,
}) => {
  const name = uniqueProjectName("bc");
  const fixture = await createProjectViaGateway(name);
  const projectDir = path.resolve(fixture.body.project.dir);

  await openProjectDetailPage(page, projectDir);
  const breadcrumb = page.locator('[data-action-ui-id="project-detail.breadcrumb"]');
  await expect(breadcrumb).toBeVisible();
  await expect(breadcrumb.locator("nav[aria-label='breadcrumb']")).toHaveCount(1);
  await expect(breadcrumb.locator('[data-action-ui-id="project-detail.breadcrumb-root"]')).toHaveCount(1);
  await expect(breadcrumb.locator('[data-action-ui-id="project-detail.breadcrumb-current"]')).toHaveText(
    name,
  );
  // 分隔号槽（aria-hidden 的 presentational li）也在容器里。
  await expect(breadcrumb.locator('[data-slot="breadcrumb-separator"]')).toHaveCount(1);
  // 面包屑在资产区之上（详情页的位序）。
  const breadcrumbBox = await breadcrumb.boundingBox();
  const assetsBox = await page.locator('[data-action-ui-id="local-assets.panel"]').boundingBox();
  expect(breadcrumbBox).not.toBeNull();
  expect(assetsBox).not.toBeNull();
  expect(assetsBox!.y).toBeGreaterThanOrEqual(breadcrumbBox!.y + breadcrumbBox!.height - 1);
});

// ── 9. project-detail.breadcrumb-root（2 跳：回调＋路由重挂）─────────────

test("【入口·项目详情】project-detail.breadcrumb-root：点根钮 → hash 清第二段 → 列表分支重挂并真读盘", async ({
  page,
}) => {
  const name = uniqueProjectName("bcr");
  const fixture = await createProjectViaGateway(name);
  const projectDir = path.resolve(fixture.body.project.dir);

  await openProjectDetailPage(page, projectDir);
  await expect(page.locator('[data-testid="project-detail-panel"]')).toBeVisible();

  const relist = waitForListResponse(page);
  await page.locator('[data-action-ui-id="project-detail.breadcrumb-root"]').click();

  // 跳 1：应用内路由（清掉第二段）。
  await expect
    .poll(() => new URL(page.url()).hash, { message: "应回项目列表 hash" })
    .toBe("#/projects");

  // 跳 2：列表分支重挂并真读一次名单。
  const response = await relist;
  expect(response.status()).toBe(200);
  const body = parseJson<ProjectsListBody>(await response.text(), "回列表后的 GET /api/projects");
  expect(body.projects.some((candidate) => samePath(candidate.dir, projectDir))).toBe(true);

  // 末跳：列表页稳定上屏，详情面板消失。
  await expect(page.locator('[data-testid="projects-panel"]')).toBeVisible();
  await expect(page.locator('[data-testid="project-detail-panel"]')).toHaveCount(0);
  await expect(findProjectRow(page, name)).toBeVisible();
});

// ── 10. project-detail.breadcrumb-current（0 步显示件）───────────────────

test("【入口·项目详情】project-detail.breadcrumb-current：显示当前项目名（aria-current=page）", async ({
  page,
}) => {
  const name = uniqueProjectName("bcc");
  const fixture = await createProjectViaGateway(name);
  const projectDir = path.resolve(fixture.body.project.dir);

  await openProjectDetailPage(page, projectDir);
  const current = page.locator('[data-action-ui-id="project-detail.breadcrumb-current"]');
  await expect(current).toBeVisible();
  await expect(current).toHaveText(name);
  await expect(current).toHaveAttribute("data-testid", "project-detail-breadcrumb-current");
  await expect(current).toHaveAttribute("role", "link");
  await expect(current).toHaveAttribute("aria-current", "page");
  await expect(current).toHaveAttribute("aria-disabled", "true");
});

// ── 11. projects-sort（1 跳：开菜单）─────────────────────────────────────

test("【入口·项目】projects-sort：点排序 → 三档菜单上屏（当前档打 ✓）→ Esc 收起", async ({ page }) => {
  const name = uniqueProjectName("srt");
  await createProjectViaGateway(name);
  await openProjectsPage(page);

  const trigger = page.locator('[data-action-ui-id="projects-sort"]');
  await expect(trigger).toBeVisible();
  await expect(trigger).toHaveText("最近更新");
  await expect(trigger).toHaveAttribute("aria-label", "排列顺序：最近更新");

  // 跳 1：开菜单。
  await trigger.click();
  const items = {
    updated: page.locator('[data-action-ui-id="projects-sort-updated"]'),
    created: page.locator('[data-action-ui-id="projects-sort-created"]'),
    name: page.locator('[data-action-ui-id="projects-sort-name"]'),
  };
  await expect(items.updated).toBeVisible();
  await expect(items.created).toBeVisible();
  await expect(items.name).toBeVisible();
  await expect(items.updated).toContainText("最近更新");
  await expect(items.created).toContainText("最近创建");
  await expect(items.name).toContainText("字母顺序");
  // 当前档（缺省 updated）带 ✓。
  await expect(items.updated).toContainText("✓");
  await expect(items.created).not.toContainText("✓");
  await expect(items.name).not.toContainText("✓");

  // 菜单是 Radix 浮层：Esc 收起（可观察的关闭态）。
  await page.keyboard.press("Escape");
  await expect(items.updated).toHaveCount(0);
});

// ── 12. projects-sort-name（1 跳：字母顺序，认数字）─────────────────────

test("【入口·项目】projects-sort-name：切「字母顺序」→ 名字重排（numeric：2 ＜ 10），菜单打 ✓", async ({
  page,
}) => {
  const nameLow = uniqueProjectName("name2");
  const nameHigh = uniqueProjectName("name10");
  await createProjectViaGateway(nameLow);
  await createProjectViaGateway(nameHigh);
  await openProjectsPage(page);
  await expect(findProjectRow(page, nameLow)).toBeVisible();

  // 缺省「最近更新」＝后端序：后建的 nameHigh 在前（先证明两档确实不同）。
  const backendOrder = await readRowOrder(page);
  expect(indexOfName(backendOrder, nameHigh)).toBeGreaterThanOrEqual(0);
  expect(indexOfName(backendOrder, nameLow)).toBeGreaterThanOrEqual(0);
  expect(indexOfName(backendOrder, nameHigh)).toBeLessThan(indexOfName(backendOrder, nameLow));

  // 跳 1：选「字母顺序」。
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  await page.locator('[data-action-ui-id="projects-sort-name"]').click();

  await expect(page.locator('[data-action-ui-id="projects-sort"]')).toHaveText("字母顺序");
  await expect
    .poll(
      async () => {
        const order = await readRowOrder(page);
        const low = indexOfName(order, nameLow);
        const high = indexOfName(order, nameHigh);
        return low >= 0 && high >= 0 && low < high;
      },
      { message: "字母顺序应把 name2 排在 name10 前（numeric 比较）" },
    )
    .toBe(true);
  // 菜单收起；再开可见 name 档打 ✓。
  await expect(page.locator('[data-action-ui-id="projects-sort-name"]')).toHaveCount(0);
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  await expect(page.locator('[data-action-ui-id="projects-sort-name"]')).toContainText("✓");
  await page.keyboard.press("Escape");
});

// ── 13. projects-sort-updated（1 跳：回后端原序）─────────────────────────

test("【入口·项目】projects-sort-updated：先切字母序再切回「最近更新」→ 回后端原序（mtime 降序）", async ({
  page,
}) => {
  const nameNewest = uniqueProjectName("upz");
  const nameOlder = uniqueProjectName("upa");
  const fixtureNewest = await createProjectViaGateway(nameNewest);
  const fixtureOlder = await createProjectViaGateway(nameOlder);
  const newestDir = path.resolve(fixtureNewest.body.project.dir);
  const olderDir = path.resolve(fixtureOlder.body.project.dir);
  // mtime 现场：让 upz 画布比 upa 新 60 秒 ⇒ 后端「最近更新」序＝upz 在前。
  const nowMs = Date.now();
  setCanvasMtime(newestDir, nowMs);
  setCanvasMtime(olderDir, nowMs - 60_000);

  await openProjectsPage(page);
  await expect(findProjectRow(page, nameNewest)).toBeVisible();
  const backendOrder = await readRowOrder(page);
  expect(indexOfName(backendOrder, nameNewest)).toBeLessThan(indexOfName(backendOrder, nameOlder));

  // 先切「字母顺序」：upa 在前（两档序确实不同）。
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  await page.locator('[data-action-ui-id="projects-sort-name"]').click();
  // 选完必须等浮层真的收起再点触发器——否则第二次触点会落在"仍在关闭"的菜单上
  // （Radix 的下一次 pointerdown 会把已开菜单关掉，等待项永不出现；本路实测逮到）。
  await expect(page.locator('[data-action-ui-id="projects-sort-name"]')).toHaveCount(0);
  await expect(page.locator('[data-action-ui-id="projects-sort"]')).toHaveText("字母顺序");
  await expect
    .poll(async () => {
      const order = await readRowOrder(page);
      return indexOfName(order, nameOlder) < indexOfName(order, nameNewest);
    })
    .toBe(true);

  // 跳 1：切回「最近更新」⇒ 回后端原序（mtime 降序）。
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  await page.locator('[data-action-ui-id="projects-sort-updated"]').click();
  await expect(page.locator('[data-action-ui-id="projects-sort-updated"]')).toHaveCount(0);
  await expect(page.locator('[data-action-ui-id="projects-sort"]')).toHaveText("最近更新");
  await expect
    .poll(
      async () => {
        const order = await readRowOrder(page);
        const newest = indexOfName(order, nameNewest);
        const older = indexOfName(order, nameOlder);
        return newest >= 0 && older >= 0 && newest < older;
      },
      { message: "最近更新档应恢复后端 mtime 降序" },
    )
    .toBe(true);
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  await expect(page.locator('[data-action-ui-id="projects-sort-updated"]')).toContainText("✓");
  await page.keyboard.press("Escape");
});

// ── 14. projects-sort-created（1 跳：createdAt 降序）─────────────────────

test("【入口·项目】projects-sort-created：切「最近创建」→ 按 createdAt 降序（与更新序相反）", async ({
  page,
}) => {
  const nameFirst = uniqueProjectName("cra");
  const fixtureFirst = await createProjectViaGateway(nameFirst);
  // 确保两格 createdAt 毫秒值可分（后端写盘值，不靠 mtime）。
  await new Promise((resolve) => setTimeout(resolve, 30));
  const nameSecond = uniqueProjectName("crb");
  const fixtureSecond = await createProjectViaGateway(nameSecond);
  expect(fixtureSecond.body.project.createdAt).toBeGreaterThan(
    fixtureFirst.body.project.createdAt,
  );
  const firstDir = path.resolve(fixtureFirst.body.project.dir);
  const secondDir = path.resolve(fixtureSecond.body.project.dir);
  // 更新序与创建序**相反**：把先建的 cra 画布 mtime 拨到最新。
  setCanvasMtime(firstDir, Date.now());

  await openProjectsPage(page);
  await expect(findProjectRow(page, nameFirst)).toBeVisible();
  const backendOrder = await readRowOrder(page);
  expect(indexOfName(backendOrder, nameFirst)).toBeLessThan(indexOfName(backendOrder, nameSecond));

  // 跳 1：切「最近创建」⇒ createdAt 降序（crb 在前）。
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  await page.locator('[data-action-ui-id="projects-sort-created"]').click();
  await expect(page.locator('[data-action-ui-id="projects-sort-created"]')).toHaveCount(0);
  await expect(page.locator('[data-action-ui-id="projects-sort"]')).toHaveText("最近创建");
  await expect
    .poll(
      async () => {
        const order = await readRowOrder(page);
        const first = indexOfName(order, nameFirst);
        const second = indexOfName(order, nameSecond);
        return first >= 0 && second >= 0 && second < first;
      },
      { message: "最近创建档应按 createdAt 降序（后建的在前）" },
    )
    .toBe(true);
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  await expect(page.locator('[data-action-ui-id="projects-sort-created"]')).toContainText("✓");
  await page.keyboard.press("Escape");
});
