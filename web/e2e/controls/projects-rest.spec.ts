/**
 * 控件全量测试 · R19 路：项目／首页／顶栏剩余 15（15 个控件）
 *
 * ## 本文件覆盖的控件与链路坐标（来源＝项目顶栏首页族链路勘测（2026-10-17，不入本仓）实读行号）
 *
 * | 控件 id | 步数 | 第一跳 | 中间各跳 | 末跳 | 终点类型 |
 * |---|---|---|---|---|---|
 * | `projects-row-detail` | 2 | `ProjectCard.tsx` 的 `ProjectCard`「详情」钮 onClick → `ProjectsPanel` 的 `onOpenDetail` | `ProjectsPage` 的 `navigate("projects", row.dir)` → `useHashRoute` 写 hash＋切分支 → 详情页 `load()`／`scanMedia` 两次读盘 | 详情页稳定上屏（面包屑＋当前名＋资产网格） | UI 状态（两次读盘） |
 * | `projects-row-open` | 5 | `ProjectCard.tsx` 的 `ProjectCard` 整卡覆盖层 onClick → `ProjectsPanel` 的 `handleSwitch` | ① `POST /api/projects/switch` ② `ProjectsPage.handleSwitched` 派 `CANVAS_RELOAD_EVENT_NAME` ③ `navigate("workspace")` ④ 工作台挂载后 `GET /api/canvas` | 服务端换绑＋自动进工作台＋盘上工作区库 | 服务端换绑（写盘）＋UI |
 * | `projects-open` | 5 | `ProjectCard.tsx` 的 `ProjectCard`「打开」钮 onClick → `ProjectsPanel` 的 `handleSwitch` | 同 `projects-row-open`（显式按钮与整卡走同一条 `handleSwitch`） | 同 `projects-row-open` | 服务端换绑（写盘）＋UI |
 * | `projects-refresh` | 4 | `ProjectsPanel.tsx:249` onClick → `load`（`:157`） | `projectsApi.ts` `listProjects` → `GET /api/projects` → `server/projects.py:370 list_projects`（`os.scandir` 读盘） | `setState ready`（`:161`）→ 列表按后端序上屏 | UI 状态（读盘） |
 * | `projects-search` | 1 | `ProjectsPanel.tsx:278` onChange → `setQuery` | — | `visibleRows` 重算（`:174-195`）→ 过滤/无命中空态 | UI 状态 |
 * | `projects-sort-created` | 1 | `ProjectsPanel.tsx:307-308` item onClick → `setSort("created")` | — | `matched.sort(createdAt 降序)`（`:179-184`）→ 行序重排 | UI 状态 |
 * | `projects-create-open` | 1 | `ProjectsPanel.tsx:255-258` onClick → `setDraftName("")`/`setNotice("")`/`setCreateOpen(true)` | — | 新建对话框上屏、草稿清空、通知清空 | UI 状态 |
 * | `projects-row` | 0 | 卡片容器 `ProjectCard.tsx` 的 `ProjectCard`（`<li>`） | — | 无动作（整卡点击由覆盖层 `projects-row-open` 承担；详情是动作行里的独立钮） | 无动作（容器契约） |
 * | `projects-list-section` | 0 | 纯容器 `ProjectsPage.tsx:154-157` | — | 无动作 | 无动作（容器契约） |
 * | `projects-archive-section` | 0 | 纯容器 `ProjectsPage.tsx:166-169` | — | 无动作（归档面板属 `web/src/archive/**`） | 无动作（容器契约） |
 * | `project-detail.breadcrumb` | 0 | 纯容器 `ProjectDetailPanel.tsx:406-408` | — | 无动作 | 无动作（容器契约） |
 * | `project-detail.breadcrumb-root` | 2 | `ProjectDetailPanel.tsx:417` onClick → `onBackToProjects` | `ProjectsPage.tsx:141 navigate("projects")` → `useHashRoute.ts:138-146` 清第二段 | `ProjectsPage.tsx:147-175` 列表分支重挂上屏 | UI 状态 |
 * | `project-detail.breadcrumb-current` | 0 | 纯显示 `ProjectDetailPanel.tsx:433-440` | — | 显示件（项目名） | 显示件（容器契约） |
 * | `local-assets.panel` | 0 | 纯容器 `ProjectDetailPanel.tsx:447-451` | — | 无动作 | 无动作（容器契约） |
 * | `local-assets.refresh` | 4 | `ProjectDetailPanel.tsx:473` onClick → `reloadAssets`（`:380`）`setReloadToken(+1)` | ① effect（`:349-378`）→ `media.scanMedia(row.dir, 101)` ② `GET /api/files/scan-media` → `files_read_service.py` 的 `scan_media_files` 扫盘 | `setAssetsState`（`:358-363`）→ 网格上屏（新文件出现） | UI 状态（读盘） |
 * | `local-assets.node-card` | 2 | `ProjectDetailPanel.tsx:223` 锚点击（href `:218`）→ 浏览器新标签 `GET /api/local-file?path=` | `files_read.py:445 serve_local_file` 读盘回字节 | 原件在新标签打开（字节与盘上一致） | 盘上文件（读） |
 *
 * ## 真实环境口径（与 R15 同一把尺子）
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口由跑测命令给
 *   （本路预留：网关 8882／vite 5232）。
 * - 真请求：浏览器走 `http://localhost:<vite>/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**方法 + 路径 + 本次请求身份**（唯一项目名／唯一目录）。
 * - 真库/盘：隔离根由 `E2E_ISOLATE_ROOT` 指定（`%TEMP%/2c-e2e/controls-r19/`）；
 *   项目根从 `GET /api/projects` 回体里**现读**（`root`），不在测试里猜一个路径，
 *   并断言它落在隔离根下。写类控件断的是盘上文件与回体字段，不是"函数被调用"。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *
 * ## 测试数据准备（fixture）说明
 *
 * - 项目一律经**真 HTTP** `POST /api/projects` 建立（真写盘），被测控件本身仍是页面上的真钮。
 * - 项目资产一律**真写盘**（隔离根下项目目录里写 PNG 字节），由详情页真发
 *   `GET /api/files/scan-media` 读出来。
 * - 每个用例用运行期随机 token 生成唯一名字，同一隔离根可连跑多次。
 *
 * 运行命令见本轮控件测试记录 r19（不入本仓）。
 */
import {
  expect,
  test,
  type Locator,
  type Page,
  type Request,
  type Response as PlaywrightResponse,
} from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const BASE_URL = (process.env.E2E_BASE_URL ?? "http://localhost:5232").replace(/\/+$/, "");
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8882").replace(/\/+$/, "");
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

interface ScannedMediaFileBody {
  name: string;
  absolutePath: string;
}

interface ScanMediaBody {
  files: ScannedMediaFileBody[];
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
  return `r19-${kind}-${RUN_TOKEN}`;
}

function isBrowserApi(url: string, apiPath: string): boolean {
  const parsed = new URL(url);
  return parsed.pathname.endsWith(apiPath);
}

function isBrowserResponse(
  response: PlaywrightResponse,
  apiPath: string,
  method: string,
): boolean {
  return response.request().method() === method && isBrowserApi(response.url(), apiPath);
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

/** 详情页那一发 `scan-media`：按**本次目录**判身份（同页其它 scan 不算）。 */
function isScanMediaResponseFor(response: PlaywrightResponse, directory: string): boolean {
  if (response.request().method() !== "GET") return false;
  const url = new URL(response.url());
  if (!url.pathname.endsWith("/api/files/scan-media")) return false;
  const requested = url.searchParams.get("dir");
  return requested !== null && path.resolve(requested) === path.resolve(directory);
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

/** 一张 1×1 透明 PNG（真媒体字节：`scan-media` 按扩展名收、`local-file` 按原件回）。 */
const ONE_PIXEL_PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==",
  "base64",
);

/** 在项目目录里真写一个媒体文件（fixture；不是被测链的替身）。 */
function writeAsset(projectDir: string, fileName: string): string {
  assertUnderIsolateRoot(projectDir);
  const absolutePath = path.join(projectDir, fileName);
  fs.writeFileSync(absolutePath, ONE_PIXEL_PNG);
  expect(fs.existsSync(absolutePath)).toBe(true);
  return absolutePath;
}

/** 取项目卡片（按唯一名字过滤，避免点到别的行）。 */
function cardFor(page: Page, name: string) {
  return page.locator('[data-action-ui-id="projects-row"]').filter({ hasText: name });
}

/** hash 第二段解码回项目目录。 */
function detailParamFromUrl(url: string): string {
  const hash = new URL(url).hash;
  const prefix = "#/projects/";
  expect(hash.startsWith(prefix), `hash 不是项目详情形态：${hash}`).toBe(true);
  return decodeURIComponent(hash.slice(prefix.length));
}

// ═════════════════════════════════════════════════════════════════════════
// 样板：projects-row-detail（3 跳；读盘）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·项目】projects-row-detail：点「详情」→ hash 第二段 → 详情读名单＋scan-media 101 → 面包屑＋资产网格上屏", async ({
  page,
}) => {
  // fixture：真建项目（真写盘）＋真写一张 PNG 资产。
  const name = uniqueProjectName("d");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  assertUnderIsolateRoot(projectDir);
  const assetName = `r19-${RUN_TOKEN}-pic.png`;
  const assetPath = writeAsset(projectDir, assetName);

  // 跳 0（前置现场）：项目页挂载真读盘，卡片可点。
  const before = await openProjectsPage(page);
  assertUnderIsolateRoot(before.root);
  const row = cardFor(page, name);
  await expect(row).toBeVisible();
  const detailButton = row.locator('[data-action-ui-id="projects-row-detail"]');
  await expect(detailButton).toBeVisible();

  // 监听：详情面板挂载后的两发真读盘（list ＋ scan）。
  const detailList = waitForListResponse(page);
  const scanResponse = page.waitForResponse((response) =>
    isScanMediaResponseFor(response, projectDir),
  );

  // 跳 1：点「详情」钮（P-128：整卡现在＝「打开」；进详情是动作行里的独立钮）⇒ 路由写 hash 第二段。
  await detailButton.click();

  // 跳 2：hash 第二段＝本次项目目录（SPA 导航，不是整页刷新）。
  await expect
    .poll(() => new URL(page.url()).hash, { message: "hash 应落到项目详情第二段" })
    .toContain("#/projects/");
  expect(path.resolve(detailParamFromUrl(page.url()))).toBe(projectDir);

  // 跳 3：详情面板的 `GET /api/projects` —— 回体里必须有这一格（真读盘）。
  const listResult = await detailList;
  expect(listResult.status()).toBe(200);
  const listBody = parseJson<ProjectsListBody>(
    await listResult.text(),
    "详情页 GET /api/projects",
  );
  const detailRow = listBody.projects.find(
    (candidate) => path.resolve(candidate.dir) === projectDir,
  );
  expect(detailRow, "详情页名单里必须有这一格").toBeTruthy();
  expect(detailRow?.name).toBe(name);

  // 跳 4：`scan-media` 真发（dir＝本格、limit＝101＝PAGE_SIZE+1），回体带盘上那张图。
  const scan = await scanResponse;
  expect(scan.status()).toBe(200);
  const scanUrl = new URL(scan.url());
  expect(path.resolve(String(scanUrl.searchParams.get("dir")))).toBe(projectDir);
  expect(scanUrl.searchParams.get("limit")).toBe("101");
  const scanBody = parseJson<ScanMediaBody>(await scan.text(), "详情页 GET /api/files/scan-media");
  const scannedFile = scanBody.files.find((file) => file.name === assetName);
  expect(scannedFile, "scan-media 回体里必须有盘上那张图").toBeTruthy();
  expect(path.resolve(String(scannedFile?.absolutePath))).toBe(assetPath);

  // 跳 5（末跳）：详情页稳定上屏 —— 面板＋面包屑（根/当前）＋资产网格＋那张卡。
  await expect(page.locator('[data-testid="project-detail-panel"]')).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="project-detail.breadcrumb-root"]'),
  ).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="project-detail.breadcrumb-current"]'),
  ).toHaveText(name);
  await expect(page.locator('[data-testid="project-assets-grid"]')).toBeVisible();
  const assetCard = page
    .locator('[data-action-ui-id="local-assets.node-card"]')
    .filter({ hasText: assetName });
  await expect(assetCard).toBeVisible();
  // 卡上的 href 指向原件（真字节出口），不是详情页自己的 URL。
  await expect(assetCard).toHaveAttribute(
    "href",
    `/canvas-api/api/local-file?path=${encodeURIComponent(assetPath)}`,
  );
});

// ── 详情页入口助手（真导航；不是 mock）──────────────────────────────────

/** 直接落到某一格的详情页，等详情面板的两发真读盘（list ＋ scan）落地。 */
async function openDetailPage(
  page: Page,
  projectDir: string,
): Promise<{ listBody: ProjectsListBody; scanBody: ScanMediaBody }> {
  assertUnderIsolateRoot(projectDir);
  const listResponse = waitForListResponse(page);
  const scanResponse = page.waitForResponse((response) =>
    isScanMediaResponseFor(response, projectDir),
  );
  await page.goto(`${BASE_URL}/#/projects/${encodeURIComponent(projectDir)}`);
  const [listResult, scanResult] = await Promise.all([listResponse, scanResponse]);
  expect(listResult.status()).toBe(200);
  expect(scanResult.status()).toBe(200);
  await expect(page.locator('[data-testid="project-detail-panel"]')).toBeVisible();
  const listBody = parseJson<ProjectsListBody>(
    await listResult.text(),
    "详情页 GET /api/projects",
  );
  const scanBody = parseJson<ScanMediaBody>(
    await scanResult.text(),
    "详情页 GET /api/files/scan-media",
  );
  return { listBody, scanBody };
}

// ═════════════════════════════════════════════════════════════════════════
// 容器件（0 步）：契约断言
// ═════════════════════════════════════════════════════════════════════════

test("【入口·项目】projects-row：卡片容器契约（li；宿主：整卡覆盖层＋详情钮＋打开钮＋名字/目录/封面兜底）", async ({
  page,
}) => {
  const name = uniqueProjectName("r");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);

  await openProjectsPage(page);
  const row = cardFor(page, name);
  await expect(row).toBeVisible();

  // 容器本体：`<li>`（列表项），不是按钮（整卡点击由覆盖层承担）。
  expect(await row.evaluate((element) => element.tagName)).toBe("LI");

  // 宿主契约 ①：整卡覆盖层按钮（P-128：`projects-row-open`；无障碍名带这一格的名字、覆盖整张卡）。
  const overlay = row.locator('[data-action-ui-id="projects-row-open"]');
  await expect(overlay).toHaveCount(1);
  await expect(overlay).toHaveAttribute("aria-label", `打开：${name}`);
  expect(await overlay.evaluate((element) => element.getAttribute("type"))).toBe("button");
  const overlayGeometry = await overlay.evaluate((element) => {
    const style = getComputedStyle(element);
    return {
      position: style.position,
      top: style.top,
      right: style.right,
      bottom: style.bottom,
      left: style.left,
      zIndex: style.zIndex,
    };
  });
  expect(overlayGeometry).toEqual({
    position: "absolute",
    top: "0px",
    right: "0px",
    bottom: "0px",
    left: "0px",
    zIndex: "0",
  });

  // 宿主契约 ②：「详情」钮（P-128：`projects-row-detail` 挂在动作行，压在覆盖层之上）。
  const detailButton = row.locator('[data-action-ui-id="projects-row-detail"]');
  await expect(detailButton).toHaveCount(1);
  await expect(detailButton).toHaveText("详情");
  await expect(detailButton).toHaveAttribute("aria-label", `打开项目详情：${name}`);
  expect(
    await detailButton.evaluate((element) => getComputedStyle(element).position),
  ).toBe("relative");
  expect(
    await detailButton.evaluate((element) => getComputedStyle(element).zIndex),
  ).toBe("10");

  // 宿主契约 ③：「打开」钮（同样压在覆盖层之上，可点到）。
  const openButton = row.locator('[data-action-ui-id="projects-open"]');
  await expect(openButton).toHaveCount(1);
  await expect(openButton).toHaveText("打开");
  expect(
    await openButton.evaluate((element) => getComputedStyle(element).position),
  ).toBe("relative");
  expect(
    await openButton.evaluate((element) => getComputedStyle(element).zIndex),
  ).toBe("10");

  // 宿主契约 ④：名字行、目录行、封面兜底都在这张卡里。
  await expect(row.locator('[data-testid="projects-row-name"]')).toHaveText(name);
  await expect(row).toContainText(projectDir);
  // 2026-10-23 卡片预览统一（P-179）：封面不再恒写「无预览」——fixture 的项目目录是
  // 新建空目录 ⇒ `scan-media` 找不到图片 ⇒ 锚 `data-cover-state="empty"`，视觉由稳定渐变
  // ＋文件夹图标兜底（`projects-cover-placeholder`），卡上不写负面文案。
  // ★ 锚口径＝「目录里有没有源图」，**不是「最终视觉」**：源找到但 `<img>` 加载失败时锚
  //   仍为 `image`，失败视觉由 placeholder 承担——本断言**不要求锚翻转**。
  const cover = row.locator('[data-testid="projects-cover"]');
  await expect(cover).toHaveCount(1);
  await expect(cover).toHaveAttribute("data-cover-state", "empty");
  await expect(cover.locator('[data-testid="projects-cover-placeholder"]')).toBeVisible();
  await expect(cover.locator("svg").first()).toBeVisible();
  await expect(cover).not.toContainText("无预览");
});

test("【入口·项目】projects-list-section：纯容器契约（flex-1 主体；宿主＝ProjectsPanel）", async ({
  page,
}) => {
  await openProjectsPage(page);
  const section = page.locator('[data-action-ui-id="projects-list-section"]');
  await expect(section).toHaveCount(1);
  await expect(section).toBeVisible();

  // 宿主：项目面板整块住在这里（不是两处各画一个壳）。
  await expect(section.locator('[data-testid="projects-panel"]')).toBeVisible();
  // 版式契约：它是主体那一段（`flex-1`），归档段是它的兄弟。
  expect(
    await section.evaluate((element) => getComputedStyle(element).flexGrow),
  ).toBe("1");
  const archive = page.locator('[data-action-ui-id="projects-tools-section"]');
  await expect(archive).toHaveCount(1);
  expect(
    await section.evaluate((element, siblingId) => {
      const archiveElement = document.querySelector(
        `[data-action-ui-id="${siblingId}"]`,
      );
      return (
        archiveElement !== null &&
        element.compareDocumentPosition(archiveElement) ===
          Node.DOCUMENT_POSITION_FOLLOWING
      );
    }, "projects-tools-section"),
  ).toBe(true);
});

// ★ UX-12（2026-11-02）：归档默认收进原生 `<details>`，容器 id 从
//   `projects-archive-section` 改为 `projects-tools-section`（折叠≠卸载，但可见性要展开）。
test("【入口·项目】projects-tools-section：纯容器契约（页底归档段；宿主＝ArchivePanel）", async ({
  page,
}) => {
  await openProjectsPage(page);
  const section = page.locator('[data-action-ui-id="projects-tools-section"]');
  await expect(section).toHaveCount(1);
  await expect(section).toBeVisible();
  await page.getByText("项目工具", { exact: true }).click();

  // 宿主：归档面板（`archive.panel`）整块住在这段里。
  await expect(section.locator('[data-action-ui-id="archive.panel"]')).toBeVisible();
  await expect(section.locator('[data-testid="archive-panel"]')).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 列表页 1 步控件
// ═════════════════════════════════════════════════════════════════════════

test("【入口·项目】projects-create-open：点新建 → 对话框上屏＋草稿清空；已有通知被清空", async ({
  page,
}) => {
  await openProjectsPage(page);
  const trigger = page.locator('[data-action-ui-id="projects-create-open"]');
  await expect(trigger).toBeVisible();

  // 第一跳：点钮 → 对话框上屏，草稿空、提交闸关闭。
  await trigger.click();
  const dialog = page.locator('[data-action-ui-id="create-project-dialog"]');
  await expect(dialog).toBeVisible();
  const input = page.locator('[data-action-ui-id="create-project-name-input"]');
  await expect(input).toHaveValue("");
  await expect(page.locator('[data-action-ui-id="create-project-submit"]')).toBeDisabled();

  // 先留一个通知（走真创建：POST 201 ＋ 重拉列表），再验证入口会清掉它。
  const name = uniqueProjectName("c");
  await input.fill(name);
  const createResponse = page.waitForResponse((response) =>
    isBrowserResponse(response, "/api/projects", "POST"),
  );
  const relistResponse = waitForListResponse(page);
  await page.locator('[data-action-ui-id="create-project-submit"]').click();
  expect((await createResponse).status()).toBe(201);
  expect((await relistResponse).status()).toBe(200);
  await expect(page.locator('[data-testid="projects-notice"]')).toHaveText(`已创建：${name}`);

  // 末跳（本控件）：再点一次入口 → 对话框重新上屏、输入框被清空、通知被清空。
  await trigger.click();
  await expect(dialog).toBeVisible();
  await expect(input).toHaveValue("");
  await expect(page.locator('[data-testid="projects-notice"]')).toHaveCount(0);
});

test("【入口·项目】projects-search：输入 → 列表过滤；无命中出「没有匹配的项目」；清空恢复", async ({
  page,
}) => {
  const token = RUN_TOKEN;
  const alphaName = `r19-s-${token}-alpha`.slice(0, 20);
  const betaName = `r19-s-${token}-beta`.slice(0, 20);
  const alphaFixture = await createProjectViaGateway(alphaName);
  const betaFixture = await createProjectViaGateway(betaName);
  assertUnderIsolateRoot(alphaFixture.body.project.dir);
  assertUnderIsolateRoot(betaFixture.body.project.dir);

  await openProjectsPage(page);
  const search = page.locator('[data-action-ui-id="projects-search"]');
  await expect(search).toBeVisible();
  await expect(cardFor(page, alphaName)).toBeVisible();
  await expect(cardFor(page, betaName)).toBeVisible();

  // 第一跳（唯一一跳）：输入 ⇒ `setQuery` ⇒ `visibleRows` 重算。
  await search.fill("alpha");
  await expect(cardFor(page, alphaName)).toBeVisible();
  await expect(cardFor(page, betaName)).toHaveCount(0);

  // 反向格：换成 beta 的片段。
  await search.fill("beta");
  await expect(cardFor(page, betaName)).toBeVisible();
  await expect(cardFor(page, alphaName)).toHaveCount(0);

  // 无命中格：列表空态改文案（`PROJECTS_SEARCH_EMPTY_LABEL`）。
  await search.fill(`zzz-${token}-nomatch`);
  await expect(page.locator('[data-testid="projects-empty"]')).toBeVisible();
  await expect(page.locator('[data-testid="projects-empty"]')).toContainText(
    "没有匹配的项目",
  );

  // 清空 ⇒ 恢复全量（两张卡都回来）。
  await search.fill("");
  await expect(search).toHaveValue("");
  await expect(cardFor(page, alphaName)).toBeVisible();
  await expect(cardFor(page, betaName)).toBeVisible();
});

test("【入口·项目】projects-sort-created：切「最近创建」→ 行序按 createdAt 降序重排", async ({
  page,
}) => {
  // fixture：三格依次建（createdAt 严格递增，间隔 120ms 避开同毫秒）。
  const token = RUN_TOKEN;
  const nameA = `r19-t-${token}-a`.slice(0, 20);
  const nameB = `r19-t-${token}-b`.slice(0, 20);
  const nameC = `r19-t-${token}-c`.slice(0, 20);
  const fixtureA = await createProjectViaGateway(nameA);
  await new Promise((resolve) => setTimeout(resolve, 120));
  const fixtureB = await createProjectViaGateway(nameB);
  await new Promise((resolve) => setTimeout(resolve, 120));
  const fixtureC = await createProjectViaGateway(nameC);
  for (const fixture of [fixtureA, fixtureB, fixtureC]) {
    assertUnderIsolateRoot(fixture.body.project.dir);
  }
  const createdAt = new Map<string, number>([
    [nameA, fixtureA.body.project.createdAt],
    [nameB, fixtureB.body.project.createdAt],
    [nameC, fixtureC.body.project.createdAt],
  ]);
  expect(createdAt.get(nameA)!).toBeLessThan(createdAt.get(nameB)!);
  expect(createdAt.get(nameB)!).toBeLessThan(createdAt.get(nameC)!);

  await openProjectsPage(page);
  // 切档：开菜单 → 点「最近创建」。
  await page.locator('[data-action-ui-id="projects-sort"]').click();
  const createdItem = page.locator('[data-action-ui-id="projects-sort-created"]');
  await expect(createdItem).toBeVisible();
  await createdItem.click();

  // 末跳：三格的相对序＝c → b → a；且整张表按 createdAt 非增（纯数值降序）。
  await expect
    .poll(async () => {
      const names = await page
        .locator('[data-testid="projects-row-name"]')
        .allTextContents();
      const index = (target: string) => names.indexOf(target);
      return (
        index(nameC) >= 0 &&
        index(nameB) >= 0 &&
        index(nameA) >= 0 &&
        index(nameC) < index(nameB) &&
        index(nameB) < index(nameA)
      );
    }, { message: "「最近创建」应为 createdAt 降序（c→b→a）" })
    .toBe(true);

  const listed = await readProjectsFromGateway();
  expect(listed.status).toBe(200);
  const createdAtFromGateway = new Map<string, number>(
    listed.body.projects.map((row) => [row.name, row.createdAt]),
  );
  const uiNames = await page
    .locator('[data-testid="projects-row-name"]')
    .allTextContents();
  const uiTimestamps = uiNames.map((uiName) => createdAtFromGateway.get(uiName));
  expect(uiTimestamps.every((value) => typeof value === "number")).toBe(true);
  for (let index = 1; index < uiTimestamps.length; index += 1) {
    expect(
      uiTimestamps[index - 1]!,
      `第 ${index} 行（${uiNames[index - 1]}）应不早于下一行（${uiNames[index]}）`,
    ).toBeGreaterThanOrEqual(uiTimestamps[index]!);
  }
  // 切档后触发器显示当前档（控件状态可观察，不依赖菜单开关动画）。
  const sortTrigger = page.locator('[data-action-ui-id="projects-sort"]');
  await expect(sortTrigger).toHaveText("最近创建");
  await expect(sortTrigger).toHaveAttribute("aria-label", "排列顺序：最近创建");
});

test("【入口·项目】projects-refresh：点刷新 → 真 GET → 盘上新项目上屏（不靠整页刷新）", async ({
  page,
}) => {
  await openProjectsPage(page);

  // fixture：页面已经加载完之后，在盘上真建一格（页面不知道）。
  const name = uniqueProjectName("f");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  await expect(cardFor(page, name)).toHaveCount(0);

  // 跳 1：点刷新 ⇒ `load()`；跳 2：真发 GET /api/projects。
  const listResponse = waitForListResponse(page);
  await page.locator('[data-action-ui-id="projects-refresh"]').click();
  const response = await listResponse;
  expect(response.status()).toBe(200);

  // 跳 3：服务端 `os.scandir` 读盘；回体里必须有刚建的这一格。
  const body = parseJson<ProjectsListBody>(
    await response.text(),
    "刷新后的 GET /api/projects",
  );
  const listed = body.projects.find(
    (row) => path.resolve(row.dir) === projectDir,
  );
  expect(listed, "刷新回体里必须有刚建的项目").toBeTruthy();
  expect(listed?.name).toBe(name);

  // 跳 4（末跳）：列表按后端序上屏，新卡片可见。
  await expect(cardFor(page, name)).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 详情页：面包屑三件（0/0/2 步）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·详情】project-detail.breadcrumb：纯容器契约（nav＋根钮＋分隔＋当前格）", async ({
  page,
}) => {
  const name = uniqueProjectName("h");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  await openDetailPage(page, projectDir);

  const breadcrumb = page.locator('[data-action-ui-id="project-detail.breadcrumb"]');
  await expect(breadcrumb).toHaveCount(1);
  await expect(breadcrumb).toBeVisible();

  // 宿主：shadcn Breadcrumb（nav[aria-label=breadcrumb]）＋ 根钮 ＋ 分隔 ＋ 当前格。
  await expect(breadcrumb.locator('nav[aria-label="breadcrumb"]')).toBeVisible();
  await expect(
    breadcrumb.locator('[data-action-ui-id="project-detail.breadcrumb-root"]'),
  ).toBeVisible();
  await expect(
    breadcrumb.locator('[data-action-ui-id="project-detail.breadcrumb-current"]'),
  ).toHaveText(name);
  await expect(
    breadcrumb.locator('[data-slot="breadcrumb-separator"]'),
  ).toHaveCount(1);
});

test("【入口·详情】project-detail.breadcrumb-current：显示件契约（项目名＋aria-current）", async ({
  page,
}) => {
  const name = uniqueProjectName("y");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  await openDetailPage(page, projectDir);

  const current = page.locator('[data-action-ui-id="project-detail.breadcrumb-current"]');
  await expect(current).toHaveCount(1);
  await expect(current).toBeVisible();
  await expect(current).toHaveText(name);
  await expect(current).toHaveAttribute("aria-current", "page");
  await expect(current).toHaveAttribute("data-testid", "project-detail-breadcrumb-current");
  await expect(current).toHaveAttribute("data-slot", "breadcrumb-page");
  // 住在面包屑容器里（不是别处画了一个同名 span）。
  await expect(
    page.locator(
      '[data-action-ui-id="project-detail.breadcrumb"] [data-action-ui-id="project-detail.breadcrumb-current"]',
    ),
  ).toHaveCount(1);
});

test("【入口·详情】project-detail.breadcrumb-root：点根钮 → hash 清第二段 → 项目列表重挂＋真 GET", async ({
  page,
}) => {
  const name = uniqueProjectName("k");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  await openDetailPage(page, projectDir);
  await expect(page.locator('[data-testid="project-detail-panel"]')).toBeVisible();

  // 跳 1：点根钮 → onBackToProjects → navigate("projects")。
  // 跳 2：列表分支重挂 ⇒ ProjectsPanel 的 load 真发 GET /api/projects。
  const listResponse = waitForListResponse(page);
  await page.locator('[data-action-ui-id="project-detail.breadcrumb-root"]').click();

  await expect
    .poll(() => new URL(page.url()).hash, { message: "hash 应清掉第二段" })
    .toBe("#/projects");
  await expect(page.locator('[data-testid="project-detail-panel"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="projects-panel"]')).toBeVisible();

  // 末跳：列表读盘回来，内含这一格。
  const response = await listResponse;
  expect(response.status()).toBe(200);
  const body = parseJson<ProjectsListBody>(
    await response.text(),
    "回列表 GET /api/projects",
  );
  const listed = body.projects.find((row) => path.resolve(row.dir) === projectDir);
  expect(listed, "回列表后回体里必须有这一格").toBeTruthy();
  await expect(cardFor(page, name)).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 详情页：资产区（0/4/2 步）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·详情】local-assets.panel：纯容器契约（区头标题/刷新＋三态之一空态）", async ({
  page,
}) => {
  const name = uniqueProjectName("p");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  await openDetailPage(page, projectDir);

  const panel = page.locator('[data-action-ui-id="local-assets.panel"]');
  await expect(panel).toHaveCount(1);
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-testid", "project-assets");

  // 宿主：区名、刷新钮、空态（这一格没有资产 ⇒ 走空态，不是无限"加载中"）。
  await expect(panel).toContainText("项目资产");
  await expect(
    panel.locator('[data-action-ui-id="local-assets.refresh"]'),
  ).toHaveAttribute("aria-label", "刷新");
  await expect(panel.locator('[data-testid="project-assets-empty"]')).toBeVisible();
  await expect(panel.locator('[data-testid="project-assets-empty"]')).toContainText(
    "这个项目还没有资产",
  );
});

test("【入口·详情】local-assets.refresh：新增盘上文件 → 点刷新 → 再发 scan-media 101 → 新卡上屏", async ({
  page,
}) => {
  const name = uniqueProjectName("a");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  const firstName = `r19-${RUN_TOKEN}-one.png`;
  writeAsset(projectDir, firstName);

  // 前置：详情页首扫只看到一张卡。
  const opened = await openDetailPage(page, projectDir);
  expect(opened.scanBody.files.map((file) => file.name)).toContain(firstName);
  await expect(
    page.locator('[data-action-ui-id="local-assets.node-card"]').filter({ hasText: firstName }),
  ).toBeVisible();
  await expect(page.locator('[data-testid="project-assets-card"]')).toHaveCount(1);

  // fixture：首扫之后盘上再长出一张（页面还不知道）。
  const secondName = `r19-${RUN_TOKEN}-two.png`;
  writeAsset(projectDir, secondName);

  // 跳 1：点刷新 ⇒ reloadToken+1；跳 2：effect 重跑 ⇒ 真发 scan-media（dir＝本格，limit＝101）。
  const secondScan = page.waitForResponse((response) =>
    isScanMediaResponseFor(response, projectDir),
  );
  await page.locator('[data-action-ui-id="local-assets.refresh"]').click();
  const scan = await secondScan;
  expect(scan.status()).toBe(200);
  const scanUrl = new URL(scan.url());
  expect(path.resolve(String(scanUrl.searchParams.get("dir")))).toBe(projectDir);
  expect(scanUrl.searchParams.get("limit")).toBe("101");

  // 跳 3：回体里两张都在（真扫盘）。
  const scanBody = parseJson<ScanMediaBody>(await scan.text(), "刷新后的 scan-media");
  const scannedNames = scanBody.files.map((file) => file.name);
  expect(scannedNames).toContain(firstName);
  expect(scannedNames).toContain(secondName);

  // 跳 4（末跳）：网格两张卡上屏。
  await expect(page.locator('[data-testid="project-assets-card"]')).toHaveCount(2);
  await expect(
    page.locator('[data-action-ui-id="local-assets.node-card"]').filter({ hasText: secondName }),
  ).toBeVisible();
});

test("【入口·详情】local-assets.node-card：点资产卡 → 新标签 GET /api/local-file → 字节与盘上一致", async ({
  page,
  context,
}) => {
  const name = uniqueProjectName("n");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);
  const assetName = `r19-${RUN_TOKEN}-open.png`;
  const assetPath = writeAsset(projectDir, assetName);
  const expectedBytes = fs.readFileSync(assetPath);

  await openDetailPage(page, projectDir);
  const card = page
    .locator('[data-action-ui-id="local-assets.node-card"]')
    .filter({ hasText: assetName });
  await expect(card).toBeVisible();
  // 跳 1 的契约：锚本身指向原件出口（href），新标签打开。
  await expect(card).toHaveAttribute("target", "_blank");
  await expect(card).toHaveAttribute(
    "href",
    `/canvas-api/api/local-file?path=${encodeURIComponent(assetPath)}`,
  );

  // 监听新标签页与它的原件请求（按**本次路径**判身份）。
  const fileResponse = context.waitForEvent("response", {
    predicate: (response) => {
      const url = new URL(response.url());
      const requested = url.searchParams.get("path");
      return (
        response.request().method() === "GET" &&
        url.pathname.endsWith("/api/local-file") &&
        requested !== null &&
        path.resolve(requested) === path.resolve(assetPath)
      );
    },
  });
  const newPagePromise = context.waitForEvent("page");

  // 跳 1：点卡 ⇒ 浏览器新标签。
  await card.click();
  const newPage = await newPagePromise;
  // 跳 2：`serve_local_file` 读盘回原字节。
  const response = await fileResponse;
  expect(response.status()).toBe(200);
  expect(response.headers()["content-type"]).toContain("image/png");
  const bodyBytes = await response.body();
  expect(bodyBytes.equals(expectedBytes), "新标签拿到的字节必须与盘上原件一致").toBe(true);

  // 末跳：新标签停在原件 URL 上。
  expect(new URL(newPage.url()).pathname).toBe("/canvas-api/api/local-file");
  expect(path.resolve(String(new URL(newPage.url()).searchParams.get("path")))).toBe(
    assetPath,
  );
  await newPage.close();
});

// ═════════════════════════════════════════════════════════════════════════
// 打开项目（切画布；放最后跑：会换掉进程工作区）
// 四个入口：显式「打开」钮／整卡点击／整卡双击／详情页「打开画布」
// ═════════════════════════════════════════════════════════════════════════

interface OpenProjectJourney {
  readonly switched: SwitchProjectBody;
  readonly relisted: ProjectsListBody | null;
  readonly canvas: Record<string, unknown>;
}

interface OpenProjectGesture {
  /** 详情页没有「回列表重拉」这一发；列表入口默认有。 */
  readonly expectRelist?: boolean;
  /** 双击触发（整卡双击路径）；默认单击。 */
  readonly doubleClick?: boolean;
}

/** 点触发件 → 等真换绑／列表重拉／自动进工作台／画布读盘，返回三份回体。 */
async function openProjectAndAwaitWorkspace(
  page: Page,
  trigger: Locator,
  projectDir: string,
  expectedName: string,
  gesture: OpenProjectGesture = {},
): Promise<OpenProjectJourney> {
  const switchRequest = page.waitForRequest((request) => {
    if (!isBrowserRequest(request, "/api/projects/switch", "POST")) return false;
    const payload = request.postDataJSON() as { dir?: unknown } | null;
    return typeof payload?.dir === "string" && path.resolve(payload.dir) === projectDir;
  });
  const switchResponse = page.waitForResponse((response) =>
    isBrowserResponse(response, "/api/projects/switch", "POST"),
  );
  const relistResponse =
    gesture.expectRelist === false ? null : waitForListResponse(page);
  // Why 监听必须在点击前挂好：导航在 switch 回体后立刻发生，点完再挂会漏掉这一发。
  const canvasLoaded = page.waitForResponse((response) =>
    isBrowserResponse(response, "/api/canvas", "GET"),
  );

  if (gesture.doubleClick === true) {
    await trigger.dblclick();
  } else {
    await trigger.click();
  }

  const request = await switchRequest;
  const payload = request.postDataJSON() as { dir?: unknown } | null;
  expect(path.resolve(String(payload?.dir))).toBe(projectDir);

  // 服务端真换绑（`switch_workspace`：预检→停监听→rebind→重挂→boot）。
  const response = await switchResponse;
  expect(response.status()).toBe(200);
  expect(response.headers()["x-request-id"]).toBeTruthy();
  const switched = parseJson<SwitchProjectBody>(
    await response.text(),
    "POST /api/projects/switch",
  );
  expect(switched.ok).toBe(true);
  expect(path.resolve(switched.dir)).toBe(projectDir);
  expect(switched.name).toBe(expectedName);

  let relisted: ProjectsListBody | null = null;
  if (relistResponse !== null) {
    // 回体后 `load()` 重拉列表：真发过一发 GET 即算（页面在场证据）。
    const list = await relistResponse;
    expect(list.status()).toBe(200);
    // ★ 不断言**这一发**回体：它可能是在 switch 之前发出、在之后返回的旧快照（实测竞态）。
    //   服务端真相另取一次（与 switch 回体同源），避免"读数标签写宽"。
    const truth = await readProjectsFromGateway();
    expect(truth.status).toBe(200);
    relisted = truth.body;
    expect(path.resolve(relisted.current)).toBe(projectDir);
  }

  // P-128：打开是显式导航——切完画布自动进工作台，不再停在项目页看提示。
  await expect
    .poll(() => new URL(page.url()).hash, {
      message: "打开后应自动落到工作台 hash",
    })
    .toBe("#/workspace");
  await expect(page.locator('[data-shell-page="workspace"]')).toBeVisible();
  await expect(page.locator('[data-testid="projects-notice"]')).toHaveCount(0);

  // 末跳：CanvasView 按新 key 重建并真读新工作区的画布。
  const canvasResponse = await canvasLoaded;
  expect(canvasResponse.status()).toBe(200);
  const canvas = parseJson<Record<string, unknown>>(
    await canvasResponse.text(),
    "换绑后 GET /api/canvas",
  );
  return { switched, relisted, canvas };
}

test("【入口·项目】projects-open：点打开 → POST switch 200 → 服务端换绑＋自动进工作台＋画布重建", async ({
  page,
}) => {
  const name = uniqueProjectName("o");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);

  const before = await openProjectsPage(page);
  assertUnderIsolateRoot(before.root);
  const currentBefore = path.resolve(before.current);
  expect(currentBefore).not.toBe(projectDir);

  // 监听 App 收听的画布重建事件（`CANVAS_RELOAD_EVENT_NAME`）。
  await page.evaluate((eventName) => {
    const store = window as unknown as { __r19ReloadEvents?: number };
    store.__r19ReloadEvents = 0;
    window.addEventListener(eventName, () => {
      store.__r19ReloadEvents = (store.__r19ReloadEvents ?? 0) + 1;
    });
  }, "flowforge:canvas-reload");

  const row = cardFor(page, name);
  await expect(row).toBeVisible();

  const journey = await openProjectAndAwaitWorkspace(
    page,
    row.locator('[data-action-ui-id="projects-open"]'),
    projectDir,
    name,
  );
  expect(journey.switched.changed).toBe(true);
  expect(path.resolve(String(journey.switched.previousDir))).toBe(currentBefore);
  const relisted = journey.relisted;
  if (relisted === null) throw new Error("列表入口必须带回重拉回体");
  const currentRow = relisted.projects.find(
    (candidate) => path.resolve(candidate.dir) === projectDir,
  );
  expect(currentRow?.isCurrent).toBe(true);
  expect(journey.canvas).toEqual({
    version: 1,
    mode: "workflow",
    nodes: [],
    edges: [],
  });

  // 盘上证据：新工作区真的被开起来过（换绑会建 vault 库）。
  const vaultDb = path.join(projectDir, ".stardust", "index.sqlite");
  expect(fs.existsSync(vaultDb), `换绑后应有工作区库：${vaultDb}`).toBe(true);
  expect(fs.statSync(vaultDb).size).toBeGreaterThan(0);

  // `onSwitched` 派 `flowforge:canvas-reload`（App 翻 reloadKey）。
  await expect
    .poll(
      () =>
        page.evaluate(
          () =>
            (window as unknown as { __r19ReloadEvents?: number }).__r19ReloadEvents ?? 0,
        ),
      { message: "换绑成功后必须派画布重建事件" },
    )
    .toBe(1);
});

test("【入口·项目】projects-row-open：点整卡 → POST switch 200 → 自动进工作台＋画布重建", async ({
  page,
}) => {
  const name = uniqueProjectName("rc");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);

  const before = await openProjectsPage(page);
  assertUnderIsolateRoot(before.root);
  expect(path.resolve(before.current)).not.toBe(projectDir);

  const row = cardFor(page, name);
  await expect(row).toBeVisible();
  const journey = await openProjectAndAwaitWorkspace(
    page,
    row.locator('[data-action-ui-id="projects-row-open"]'),
    projectDir,
    name,
  );
  expect(journey.switched.changed).toBe(true);
  expect(journey.canvas).toEqual({
    version: 1,
    mode: "workflow",
    nodes: [],
    edges: [],
  });
});

test("【入口·项目】projects-row-open：双击整卡 = 打开（只发一次 switch）→ 自动进工作台", async ({
  page,
}) => {
  const name = uniqueProjectName("rd");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);

  const before = await openProjectsPage(page);
  assertUnderIsolateRoot(before.root);
  expect(path.resolve(before.current)).not.toBe(projectDir);

  const row = cardFor(page, name);
  await expect(row).toBeVisible();

  let switchPostCount = 0;
  page.on("request", (request) => {
    if (!isBrowserRequest(request, "/api/projects/switch", "POST")) return;
    const payload = request.postDataJSON() as { dir?: unknown } | null;
    if (typeof payload?.dir === "string" && path.resolve(payload.dir) === projectDir) {
      switchPostCount += 1;
    }
  });

  const journey = await openProjectAndAwaitWorkspace(
    page,
    row.locator('[data-action-ui-id="projects-row-open"]'),
    projectDir,
    name,
    { doubleClick: true },
  );
  expect(switchPostCount, "双击不应把同一个项目切换两次").toBe(1);
  expect(journey.switched.changed).toBe(true);
});

test("【入口·项目】project-detail.open-canvas：详情页「打开画布」→ POST switch 200 → 自动进工作台＋画布重建", async ({
  page,
}) => {
  const name = uniqueProjectName("dc");
  const fixture = await createProjectViaGateway(name);
  assertUnderIsolateRoot(fixture.body.project.dir);
  const projectDir = path.resolve(fixture.body.project.dir);

  const detail = await openDetailPage(page, projectDir);
  expect(path.resolve(detail.listBody.current)).not.toBe(projectDir);
  const openCanvas = page.locator('[data-action-ui-id="project-detail.open-canvas"]');
  await expect(openCanvas).toBeVisible();
  await expect(openCanvas).toHaveText("打开画布");

  const journey = await openProjectAndAwaitWorkspace(
    page,
    openCanvas,
    projectDir,
    name,
    { expectRelist: false },
  );
  expect(journey.switched.changed).toBe(true);
  expect(journey.canvas).toEqual({
    version: 1,
    mode: "workflow",
    nodes: [],
    edges: [],
  });
});
