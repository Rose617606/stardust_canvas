/**
 * 控件全量回归 · P1/P2 路（e1 派活 2026-10-18）：P-37 / P-40 两条回归（均已修，2026-10-19 复跑转绿）
 *
 * ★ 2026-10-30 用户令：画布「文件」钮撤除，`FilePanel` 暂无生产宿主 ⇒ 依赖
 *   `openFilePanel` 的用例统一 skip（组件行为仍由 `web/src/files/FilePanel.test.tsx` 覆盖）。
 *
 * 来源：
 * - 缺口 B2 测试记录（不入本仓）的 P-B2-1 / P-B2-3；
 * - 本轮控件测试记录 r17（不入本仓）§七第 4 条（P-37 立案）；
 * - 路由状态登记（2026-10-17，不入本仓）的 P-37 / P-40 登记。
 *
 * ## 覆盖（2 条，逐条一个 test；P-37 已修（`1ad11f09`）、P-40 已修（`aa64d890`）复跑均转绿——2026-10-19 两跑 2 passed）
 *
 * | # | 控件（缺陷号） | 末跳类型 |
 * |---|---|---|
 * | 1 | P-37 空工作区根菜单「新建文件夹」 | UI 状态（`files-create-row` / `files-inline-name` 上屏并聚焦）＋真 POST mkdir 201 落盘上屏 |
 * | 2 | P-40 嵌套文件树落位 | **真接口 path 形状**＋UI（挂子目录下、不在根） |
 *
 * ## 逐控件 8 列（判定四档：已测 / 部分 / 阻塞 / 未测）
 *
 * | 控件 id | 第一跳 | 中间各跳 | 末跳 | 真实证据 | 独立复跑 | 刀红位置 | 判定 |
 * |---|---|---|---|---|---|---|---|
 * | **P-37** 空工作区新建 | `FilePanel.tsx` 根菜单「新建文件夹」→ `startCreate(WORKSPACE_ROOT_PATH)`（`FilePanel.tsx:907` / `:337-345`） | 空态 `isEmpty` 分支只挂空态文案（`:826-830`）；`creating` 置位，但 `CreateRow` 只挂在**非空**树分支（`:833-839`），空态无任何消费者 | 应上屏 `files-create-row`＋`files-inline-name`（自动聚焦、空值） | 真 `GET /api/files`＋`/api/files/dirs` 皆空；真空白右键；点后 `files-create-row` 上屏、`mkdir` 201、目录上屏（2026-10-19 两跑一致） | 绿/绿（2 passed ×2，非 flake） | `spec:345`（`files-create-row` `toBeVisible`） | 已测（P-37 已修 `1ad11f09`；2026-10-19 复跑转绿） |
 * | **P-40** 嵌套文件落位 | 真盘造 `p40-nest-<token>/p40-inner-<token>.txt` → 真 `GET /api/files`（`files_read_service.py` 的 `list_files` 的 `os.path.relpath`） | 面板 `loadList` → `buildWorkspaceTree`（`fileTree.ts:118-149`）；`parentPathOf` / `baseNameOf` 只按 `/` 切（`fileTree.ts:67-75`） | 树里子文件挂子目录下（`file-row-<folder>/<child>` 可见）、根上不得有任何反斜杠 path 行；真接口 `path` 必须是工作区相对 POSIX | 真接口回体读数（`path` / `url` / `folder` 原样进 console）＋全树 `data-testid^="file-row-"` 扫描（绿） | 绿/绿（2 passed ×2，非 flake） | `spec:401`（反斜杠根行 `toEqual([])`） | 已测（P-40 已修 `aa64d890`；2026-10-19 复跑转绿） |
 *
 * 覆盖头：`本路 2 = 已测 2 + 部分 0（P-37/P-40 均已修并复跑转绿） + 阻塞 0 + 未测 0`
 *
 * ## 真实环境口径（缺一不做）
 *
 * - 真服务：`server.entry.main`（不是 `create_app`）＋ vite dev 代理；端口缺省
 *   **网关 8966／vite 5306**，可由 `E2E_GATEWAY_PORT` / `E2E_VITE_PORT` 覆盖；
 *   起后打 `server.__file__`（报告 §收工读数）。
 * - 真请求：浏览器走 `http://localhost:5306/canvas-api/...` → vite 代理 → 真网关；
 *   跑测侧直打网关的 `fetch` 只作**夹具面/证据面**（`GET /api/files`），不是被测链的替身。
 * - 真盘：工作区＝`E2E_CANVAS_JSON` 的父目录，硬判在 `E2E_ISOLATION_ROOT` 下；
 *   本路隔离根 `%TEMP%/e1-verify-O/regress/`。
 * - 空工作区前置：`resetWorkspaceToEmpty()` 只删工作区根下**非隐藏**条目（保留 `.stardust`），
 *   并用真 `GET /api/files` / `GET /api/files/dirs` 双 200 且为空兜底——同根两跑时把
 *   上一跑 P-40 造的子目录清掉，保证 P-37 每跑都真的走空态分支。
 * - 禁项：末跳不用 mock 客户端；**不用 `page.route`** 造任何响应（含 4xx/5xx）；
 *   P-40 的反斜杠必须由 **Windows 上的真接口**产出，不用夹具伪造 path。
 *
 * ## 刀计划（只交计划，刀由 e1 排窗；不碰生产件）
 *
 * | # | 控件 | 刀（拆末跳副作用） | 预测红在 |
 * |---:|---|---|---|
 * | 1 | P-37 | `FilePanel.tsx:826` 的空态分支补挂 `CreateRow`（`creating !== null && parentPath === ""`） | 修后本 spec 的 P-37 末跳转绿；拆回即红 |
 * | 2 | P-40 | `files_read_service.py` 的 `list_files` 把 `relative` 转 POSIX（`relative.replace(os.sep, "/")`） | 已修（`aa64d890`）：2026-10-19 两跑 P-40 末跳与真接口 path 断言同转绿；拆回即红 |
 *
 * ## 运行命令
 *
 * ```
 * E2E_BASE_URL="http://localhost:5306" E2E_GATEWAY_URL="http://127.0.0.1:8966" \
 *   E2E_GATEWAY_PORT="8966" E2E_VITE_PORT="5306" \
 *   E2E_ISOLATION_ROOT="C:/Users/<user>/AppData/Local/Temp/e1-verify-O/regress" \
 *   E2E_CANVAS_JSON="C:/Users/<user>/AppData/Local/Temp/e1-verify-O/regress/ws/canvas.json" \
 *   npx playwright test controls/gap-regressions-p37-p40.spec.ts --config=./playwright.config.ts
 * ```
 */

import { expect, test, type Locator, type Page } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

test.setTimeout(120_000);

// ── 隔离根与端口（硬边界；缺一即停，不猜）────────────────────────────────

const ISOLATION_ROOT = (process.env.E2E_ISOLATION_ROOT ?? "").trim();
const CANVAS_JSON_ENV = (process.env.E2E_CANVAS_JSON ?? "").trim();

const DEFAULT_GATEWAY_PORT = "8966";
const DEFAULT_VITE_PORT = "5306";
const EXPECTED_GATEWAY_PORT =
  (process.env.E2E_GATEWAY_PORT ?? "").trim() === ""
    ? DEFAULT_GATEWAY_PORT
    : (process.env.E2E_GATEWAY_PORT ?? "").trim();
const EXPECTED_VITE_PORT =
  (process.env.E2E_VITE_PORT ?? "").trim() === ""
    ? DEFAULT_VITE_PORT
    : (process.env.E2E_VITE_PORT ?? "").trim();

const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "").trim().replace(/\/+$/, "");
const BASE_URL = (process.env.E2E_BASE_URL ?? "").trim();

/** 本进程唯一串：目录/文件/内容都带它，避免与历史残留撞名。 */
const RUN_TOKEN = crypto.randomUUID().replace(/-/g, "").slice(0, 6);

/** 空态文案（`filesConstants.ts` 的 `FILE_PANEL_EMPTY_FOLDER`）。 */
const FILE_PANEL_EMPTY_FOLDER = "还没有文件，开始创作吧";

interface IsolatedPaths {
  workspaceRoot: string;
  canvasJson: string;
  workspaceDb: string;
}

// ── 路径闸（beforeAll 必过；显式拒绝包内缺省库与用户真实工作区）──────────

function assertInsideIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT);
  const resolved = path.resolve(candidate);
  const relative = path.relative(root, resolved);
  const inside =
    relative !== "" &&
    !relative.startsWith(`..${path.sep}`) &&
    relative !== ".." &&
    !path.isAbsolute(relative);
  if (!inside) {
    throw new Error(
      `${label} 不在本路隔离根下：${resolved}（要求落在 ${root} 内）。` +
        "拒绝用包内缺省库/用户真实工作区跑控件测试（e1 2026-10-17 硬边界）。",
    );
  }
}

function resolveIsolatedPaths(): IsolatedPaths {
  if (ISOLATION_ROOT === "") {
    throw new Error(
      "E2E_ISOLATION_ROOT 未设置：本路只允许在隔离根下跑（缺省应为 " +
        `${path.join(os.tmpdir(), "e1-verify-O", "regress")}），拒绝猜一个根。`,
    );
  }
  if (CANVAS_JSON_ENV === "") {
    throw new Error(
      "E2E_CANVAS_JSON 未设置：本路只允许在 E2E_ISOLATION_ROOT 下的 ws 里跑，" +
        "拒绝猜一个缺省工作区（会读到/写到真实数据）。",
    );
  }
  const canvasJson = path.resolve(CANVAS_JSON_ENV);
  const workspaceRoot = path.dirname(canvasJson);
  const workspaceDb = path.join(workspaceRoot, ".stardust", "index.sqlite");
  assertInsideIsolationRoot(workspaceRoot, "workspaceRoot");
  assertInsideIsolationRoot(workspaceDb, "workspaceDb");
  return { workspaceRoot, canvasJson, workspaceDb };
}

function assertPorts(): void {
  if (GATEWAY_BASE === "") {
    throw new Error(
      `E2E_GATEWAY_URL 未设置：不猜网关端口（本路应为 ${EXPECTED_GATEWAY_PORT}）。`,
    );
  }
  if (!GATEWAY_BASE.endsWith(`:${EXPECTED_GATEWAY_PORT}`)) {
    throw new Error(
      `E2E_GATEWAY_URL=${GATEWAY_BASE} 不是本路分配的 :${EXPECTED_GATEWAY_PORT}；` +
        "拒绝打别的栈（可能撞上 e1 独立复跑或真实服务）。",
    );
  }
  if (BASE_URL === "") {
    throw new Error(
      `E2E_BASE_URL 未设置：不猜 vite 端口（本路应为 ${EXPECTED_VITE_PORT}）。`,
    );
  }
  let basePort = "";
  try {
    basePort = new URL(BASE_URL).port;
  } catch {
    throw new Error(`E2E_BASE_URL=${BASE_URL} 不是合法 URL。`);
  }
  if (basePort !== EXPECTED_VITE_PORT) {
    throw new Error(`E2E_BASE_URL=${BASE_URL} 不是本路分配的 :${EXPECTED_VITE_PORT}；拒绝跑错栈。`);
  }
}

// ── 助手：路径 / 请求身份 / 真 HTTP ─────────────────────────────────────

/** 浏览器侧请求 URL → 网关路径（剥 vite 的 `/canvas-api` 代理前缀）。 */
function apiPathnameOf(url: string): string {
  let pathname = "";
  try {
    pathname = new URL(url).pathname;
  } catch {
    return url;
  }
  return pathname.startsWith("/canvas-api/")
    ? pathname.slice("/canvas-api".length)
    : pathname;
}

/** 工作区相对路径 → 隔离盘绝对路径（并硬判在隔离根下）。 */
function workspaceFile(relativePath: string): string {
  const absolute = path.join(paths.workspaceRoot, ...relativePath.split("/"));
  assertInsideIsolationRoot(absolute, `夹具 ${relativePath}`);
  return absolute;
}

function writeFileFixture(relativePath: string, content: string): string {
  const absolute = workspaceFile(relativePath);
  fs.mkdirSync(path.dirname(absolute), { recursive: true });
  fs.writeFileSync(absolute, content, "utf8");
  return absolute;
}

function makeFolderFixture(relativePath: string): string {
  const absolute = workspaceFile(relativePath);
  fs.mkdirSync(absolute, { recursive: true });
  return absolute;
}

async function gatewayJson(
  pathname: string,
  init: RequestInit = { method: "GET" },
): Promise<{ response: globalThis.Response; text: string; json: unknown }> {
  const response = await fetch(`${GATEWAY_BASE}${pathname}`, init);
  const text = await response.text();
  let json: unknown = null;
  try {
    json = text === "" ? null : JSON.parse(text);
  } catch {
    json = null;
  }
  return { response, text, json };
}

// ── 页面动作 ─────────────────────────────────────────────────────────────

async function openFilePanel(page: Page): Promise<void> {
  // 2026-10-30 用户令：画布「文件」钮撤除；FilePanel 目前没有其他生产宿主。
  test.skip(true, "画布文件入口已撤（2026-10-30 用户令）；FilePanel 暂无生产宿主");
  await page.goto("/#/workspace");
  const launcher = page.locator('[data-testid="canvas-files-launcher"]');
  await launcher.waitFor();

  // React StrictMode（dev 恒开）把挂载 effect 连跑两遍 ⇒ refreshRoot 发两轮三口。
  // 第二轮的响应会截胡后续等待；这里只等它落地，不做断言。
  const cycles = { files: 0, dirs: 0, workspace: 0 };
  page.on("response", (response) => {
    if (response.request().method() !== "GET") return;
    const pathname = apiPathnameOf(response.url());
    if (pathname === "/api/files") cycles.files += 1;
    else if (pathname === "/api/files/dirs") cycles.dirs += 1;
    else if (pathname === "/api/workspace") cycles.workspace += 1;
  });

  const workspaceResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/workspace",
  );
  const filesResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files",
  );
  const dirsResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && apiPathnameOf(response.url()) === "/api/files/dirs",
  );

  await launcher.click();

  const [workspace, files, dirs] = await Promise.all([
    workspaceResponse,
    filesResponse,
    dirsResponse,
  ]);
  expect(workspace.status()).toBe(200);
  expect(files.status()).toBe(200);
  expect(dirs.status()).toBe(200);
  const body = (await workspace.json()) as { dir?: string };
  expect(path.resolve(body.dir ?? "")).toBe(paths.workspaceRoot);

  await expect(page.locator('[data-testid="canvas-files-panel"]')).toBeVisible();
  await expect
    .poll(() => Math.min(cycles.files, cycles.dirs, cycles.workspace), { timeout: 2_000 })
    .toBeGreaterThanOrEqual(2)
    .catch(() => undefined);
}

/** 空白右键 → 面板根菜单。点 (2,2) 落在 files-body 的 padding / 空态 div 上。 */
async function openRootMenu(page: Page): Promise<void> {
  await page.locator('[data-testid="files-body"]').click({
    button: "right",
    position: { x: 2, y: 2 },
  });
  await expect(page.locator('[data-testid="files-menu-new-folder"]')).toBeVisible();
}

function rowLocator(page: Page, relativePath: string): Locator {
  return page.locator(`[data-testid="file-row-${relativePath}"]`);
}

/** 工作区根清到「只有隐藏 `.stardust`」：同根两跑时把上一跑 P-40 的夹具清掉。 */
function resetWorkspaceToEmpty(): void {
  assertInsideIsolationRoot(paths.workspaceRoot, "workspaceRoot(reset)");
  const preserved = new Set([".stardust", "canvas.json"]);
  for (const entry of fs.readdirSync(paths.workspaceRoot, { withFileTypes: true })) {
    if (entry.name.startsWith(".") || preserved.has(entry.name)) continue;
    const absolute = path.join(paths.workspaceRoot, entry.name);
    assertInsideIsolationRoot(absolute, `reset ${entry.name}`);
    fs.rmSync(absolute, { recursive: true, force: true });
  }
}

/** 真接口双证：工作区对面板而言确实是空的（不是只信盘）。 */
async function assertWorkspaceEmptyViaApi(): Promise<void> {
  const filesProbe = await gatewayJson("/api/files");
  expect(filesProbe.response.status, `GET /api/files 失败：${filesProbe.text}`).toBe(200);
  const filesBody = filesProbe.json as { files?: unknown[] } | null;
  expect(filesBody?.files, `GET /api/files 回体不是空表：${filesProbe.text}`).toEqual([]);

  const dirsProbe = await gatewayJson("/api/files/dirs");
  expect(dirsProbe.response.status, `GET /api/files/dirs 失败：${dirsProbe.text}`).toBe(200);
  const dirsBody = dirsProbe.json as { dirs?: unknown[] } | null;
  expect(dirsBody?.dirs, `GET /api/files/dirs 回体不是空表：${dirsProbe.text}`).toEqual([]);
}

// ── 共享状态 ─────────────────────────────────────────────────────────────

let paths: IsolatedPaths;

test.beforeAll(async () => {
  paths = resolveIsolatedPaths();
  assertPorts();
  const probe = await fetch(`${GATEWAY_BASE}/api/canvas`);
  expect(probe.status, `网关 ${GATEWAY_BASE}/api/canvas 不可用`).toBe(200);
  expect(fs.existsSync(paths.workspaceDb), `工作区索引库不在：${paths.workspaceDb}`).toBe(true);
  // eslint-disable-next-line no-console
  console.log(
    `[p1p2] 写路径读数 workspaceRoot=${paths.workspaceRoot} canvasJson=${paths.canvasJson} ` +
      `workspaceDb=${paths.workspaceDb} gateway=${GATEWAY_BASE} base=${BASE_URL}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 1. P-37 空工作区根菜单「新建文件夹」
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板回归】P-37 空工作区新建：空白右键 →「新建文件夹」→ 创建行上屏 → 建目录真 201 落盘上屏", async ({
  page,
}) => {
  // 前置：工作区只有隐藏 `.stardust`（真接口双证为空）。同根第二跑靠这一步复位。
  resetWorkspaceToEmpty();
  await assertWorkspaceEmptyViaApi();

  await openFilePanel(page);

  // 中间跳：空态分支上屏（没有树、没有创建行）。
  await expect(page.getByText(FILE_PANEL_EMPTY_FOLDER, { exact: true })).toBeVisible();
  await expect(page.locator('[data-testid="files-tree"]')).toHaveCount(0);
  await expect(page.locator('[data-testid="files-create-row"]')).toHaveCount(0);

  // 第一跳：空白右键 → 根菜单（空态也要可达）；点「新建文件夹」。
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();

  // 中间跳（P-37 `1ad11f09` 修复后）：创建行与内联输入上屏、自动聚焦、初值空。
  const createRow = page.locator('[data-testid="files-create-row"]');
  await expect(createRow, "P-37：空工作区点「新建文件夹」后创建行未出现（产品死点）").toBeVisible();
  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeVisible();
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("");
  await expect(page.locator('[data-testid="files-error"]')).toHaveCount(0);

  // 末跳：输入名字 → Enter → 真冲突探测 → 真 POST mkdir 201 → 盘上目录 ＋ 树行上屏。
  const folderName = `p37-new-${RUN_TOKEN}`;
  await input.fill(folderName);
  const mkdirResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      apiPathnameOf(response.url()) === "/api/files/mkdir",
  );
  await input.press("Enter");
  const mkdir = await mkdirResponse;
  expect(mkdir.status(), "空态创建应真发 mkdir 并 201").toBe(201);
  expect((await mkdir.json()) as { ok?: boolean }).toEqual({ ok: true });
  expect(fs.statSync(workspaceFile(folderName)).isDirectory()).toBe(true);
  await expect(rowLocator(page, folderName)).toBeVisible();
  // 工作区非空了 ⇒ 空态退场、树分支接手（空态判据只在建目录之前成立）。
  await expect(page.locator('[data-testid="files-tree"]')).toHaveCount(1);
  await expect(createRow).toHaveCount(0);

  // eslint-disable-next-line no-console
  console.log(
    `[P1P2 evidence] P-37 emptyRoot=${paths.workspaceRoot} menu-clicked create-row=visible ` +
      `mkdir=201 folder=${folderName}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 2. P-40 嵌套文件树落位（Windows 反斜杠 path）
// ═════════════════════════════════════════════════════════════════════════

test("【文件面板回归】P-40 嵌套文件落位：真 GET /api/files → 树里挂在子目录下、不在根（P-40 已修：path 为 POSIX）", async ({
  page,
}) => {
  resetWorkspaceToEmpty();

  const folder = `p40-nest-${RUN_TOKEN}`;
  const child = `p40-inner-${RUN_TOKEN}.txt`;
  const content = `p40 nested ${RUN_TOKEN}\n`;
  // 真盘：子目录＋嵌套文件（分隔符由 OS 决定，正是缺陷入口；不是伪造回体）。
  makeFolderFixture(folder);
  writeFileFixture(`${folder}/${child}`, content);

  // 第一跳（真接口）：GET /api/files 回体里该文件存在，path 原样进证据。
  const filesProbe = await gatewayJson("/api/files");
  expect(filesProbe.response.status, `GET /api/files 失败：${filesProbe.text}`).toBe(200);
  const body = filesProbe.json as {
    files?: { name?: string; path?: string; folder?: string; url?: string }[];
  } | null;
  const entry = body?.files?.find((item) => item.name === child);
  expect(entry, `GET /api/files 回体里没有 ${child}：${filesProbe.text}`).toBeTruthy();
  const apiPath = entry?.path ?? "";
  // eslint-disable-next-line no-console
  console.log(
    `[P1P2 evidence] P-40 GET /api/files path=${JSON.stringify(apiPath)} ` +
      `folder=${JSON.stringify(entry?.folder)} url=${JSON.stringify(entry?.url)}`,
  );

  await openFilePanel(page);
  const folderRow = rowLocator(page, folder);
  await expect(folderRow).toBeVisible();

  // 中间跳（正确行为）：根层不许出现任何反斜杠 path 的行。
  // P-40 已修（`aa64d890`）：出口 path 为 POSIX；这里断言根层不出现任何反斜杠行。
  const backslashRows = await page.evaluate(() =>
    Array.from(document.querySelectorAll('[data-testid^="file-row-"]'))
      .map((element) => element.getAttribute("data-testid") ?? "")
      .filter((testId) => testId.includes("\\")),
  );
  expect(
    backslashRows,
    `P-40：树里出现反斜杠路径的根行：${backslashRows.join(" | ")}`,
  ).toEqual([]);

  // 末跳 A（正确行为）：展开子目录后，子文件行挂在它下面（POSIX 路径）。
  await folderRow.click();
  await expect(folderRow).toHaveAttribute("aria-selected", "true");
  const nestedRow = rowLocator(page, `${folder}/${child}`);
  await expect(nestedRow, "P-40：嵌套文件未挂在子目录下（真接口 path 为反斜杠）").toBeVisible();

  // 末跳 B（真接口形状）：工作区相对 path 必须是 POSIX。
  expect(apiPath, "P-40：GET /api/files 的嵌套 path 不是工作区相对 POSIX").toBe(
    `${folder}/${child}`,
  );

  // eslint-disable-next-line no-console
  console.log(`[P1P2 evidence] P-40 nestedRow=${folder}/${child} apiPath=${JSON.stringify(apiPath)}`);
});
