/**
 * 控件全量测试 · R17 路：文件面板 15（15 个控件）
 *
 * ★ 2026-10-30 用户令：画布「文件」钮撤除，`FilePanel` 暂无生产宿主 ⇒ 依赖
 *   `openFilePanel` 的用例统一 skip（组件行为仍由 `web/src/files/FilePanel.test.tsx` 覆盖）。
 *
 * ## 覆盖（派单 ids，逐条一个 test；样板 `files-delete-confirm` 已同隔离根两跑绿）
 *
 * | # | 控件 id | 末跳类型 |
 * |---|---|---|
 * | 1 | `files-delete-confirm`（样板；**P-33 已订正**：文案为「10 秒内可撤销；之后不可恢复」） | **写盘（移入 `.stardust/trash`）＋vault 行保留（10 秒缓冲）**＋UI；撤销条带倒计时；末行断「文案与行为一致」 |
 * | 2 | `files-menu-new-folder` | **写盘（工作区目录）**＋UI |
 * | 3 | `files-menu-new-folder-inside-{path}` | **写盘（子目录）**＋UI |
 * | 4 | `files-conflict-skip` | 不写盘（conflict 框关） |
 * | 5 | `files-conflict-rename` | **写盘（退避新目录）**＋UI |
 * | 6 | `files-conflict-overwrite`（**部分 P-32**） | 撞目录 ⇒ 禁用（正确）；撞文件 ⇒ 可点但真 500；末行断「不得 500」= 产品红 |
 * | 7 | `files-delete-cancel` | 不写盘（删除框关） |
 * | 8 | `files-delete-undo-button`（**P-34 已修**：10 秒缓冲内可撤销） | `POST /api/operations/undo` **201 `{ok:true,restored:[…]}`** ＋文件原路径恢复＋树行回来 |
 * | 9 | `files-inline-name` | 分支：Enter／Esc／blur／空名 → 新建或取消；改名消费者 |
 * | 10 | `files-menu-copy-path-{path}` | OS 剪贴板＋toast |
 * | 11 | `files-menu-delete-{path}` | UI（删除确认框上屏，文件/目录两标签） |
 * | 12 | `files-menu-duplicate-{path}` | **写盘（复制品）＋写库（入册）**＋UI |
 * | 13 | `files-menu-open-{path}` | 读盘（浏览器新标签取原件） |
 * | 14 | `files-refresh` | UI 状态（盘上新文件经按钮上屏） |
 * | 15 | `files-close` | UI 状态（面板卸载） |
 *
 * ## 真实环境口径
 *
 * - 真服务：网关 `server.entry.main`（不是 `create_app`）＋ vite dev 代理；
 *   本路预留：网关 **8880**／vite **5230**。`server.__file__` 落开发树（报告 §收工读数）。
 * - 真请求：浏览器走 `http://localhost:5230/canvas-api/...` → vite 代理 → 真网关；
 *   每条 `waitForResponse` 谓词都带**方法 + 路径**，写类再带**本次请求体身份**
 *   （唯一文件/目录名）。
 * - 真盘：工作区＝`E2E_CANVAS_JSON` 的父目录，硬判在 `E2E_ISOLATION_ROOT` 下；
 *   本路隔离根 `%TEMP%/2c-e2e/controls-r17/`。
 * - 真库：vault 行经**真 HTTP** `GET /api/assets?path=<相对路径>` 回读
 *   （同一份 `<ws>/.stardust/index.sqlite`，不另开 SQLite 连接）。
 * - 禁项：末跳不用 mock 客户端；不用 `page.route` 造 4xx/5xx 当主证据。
 *   唯一的 5xx 是 `files-conflict-overwrite` 撞文件那格的真实后端响应（不是造出来的）。
 *
 * ## 运行命令
 *
 * ```
 * E2E_BASE_URL="http://localhost:5230" E2E_GATEWAY_URL="http://127.0.0.1:8880" \
 *   E2E_ISOLATION_ROOT="C:/Users/<user>/AppData/Local/Temp/2c-e2e/controls-r17" \
 *   E2E_CANVAS_JSON="C:/Users/<user>/AppData/Local/Temp/2c-e2e/controls-r17/ws/canvas.json" \
 *   npx playwright test controls/files-panel.spec.ts --config=./playwright.config.ts
 * ```
 */
import { expect, test, type Page, type Request } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { activeElementSnapshot, activeInside, assertTabCycle } from "../helpers/focusCycle";
import { skipIfAnyEnvMissing } from "../helpers/envGate";

// 剪贴板：`files-menu-copy-path-{path}` 的末跳是 OS 剪贴板，要读回来。
test.use({ permissions: ["clipboard-read", "clipboard-write"] });

// ── 环境（缺一即停，不猜）────────────────────────────────────────────────

const ISOLATION_ROOT = (process.env.E2E_ISOLATION_ROOT ?? "").trim();
const CANVAS_JSON = (process.env.E2E_CANVAS_JSON ?? "").trim();
const GATEWAY_BASE = (process.env.E2E_GATEWAY_URL ?? "http://127.0.0.1:8880").replace(/\/+$/, "");

skipIfAnyEnvMissing(["E2E_ISOLATION_ROOT", "E2E_CANVAS_JSON"], "R17 隔离环境");

const WORKSPACE_DIR = path.dirname(path.resolve(CANVAS_JSON));
const RUN_TOKEN = crypto.randomUUID().replace(/-/g, "").slice(0, 8);

test.setTimeout(120_000);

// ── 隔离判据 ─────────────────────────────────────────────────────────────

function assertInsideRoot(target: string, label: string): void {
  const absolute = path.resolve(target);
  const relative = path.relative(path.resolve(ISOLATION_ROOT), absolute);
  if (relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative))) return;
  throw new Error(
    `${label} 不在隔离根下：${absolute}；E2E_ISOLATION_ROOT=${path.resolve(ISOLATION_ROOT)}`,
  );
}

test.beforeAll(() => {
  assertInsideRoot(WORKSPACE_DIR, "工作区目录");
  assertInsideRoot(CANVAS_JSON, "canvas.json");
});

// ── 助手 ─────────────────────────────────────────────────────────────────

/** 浏览器侧请求 URL → 网关路径（剥 vite 的 `/canvas-api` 代理前缀）。 */
function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  return pathname.startsWith("/canvas-api/")
    ? pathname.slice("/canvas-api".length)
    : pathname;
}

/** 工作区相对路径 → 隔离盘绝对路径（并硬判在隔离根下）。 */
function workspaceFile(relativePath: string): string {
  const absolute = path.join(WORKSPACE_DIR, ...relativePath.split("/"));
  assertInsideRoot(absolute, `夹具 ${relativePath}`);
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

function sha256OfFile(absolutePath: string): string {
  return crypto.createHash("sha256").update(fs.readFileSync(absolutePath)).digest("hex");
}

/** 直打网关读 vault 行（真 HTTP；不是被测链的替身）。`GET /api/assets?path=`。 */
async function assetsByPath(relativePath: string): Promise<{ path?: string; id?: string }[]> {
  const response = await fetch(
    `${GATEWAY_BASE}/api/assets?path=${encodeURIComponent(relativePath)}`,
  );
  const text = await response.text();
  expect(response.status, `GET /api/assets?path=${relativePath} 失败：${text}`).toBe(200);
  const body = JSON.parse(text) as { assets?: { path?: string; id?: string }[] };
  return body.assets ?? [];
}

/** 等 vault 行就位（watcher 入册是异步的；末跳要证明"行真的被删/被建"）。 */
async function waitForAssetRow(relativePath: string, expectedCount: number): Promise<void> {
  await expect
    .poll(async () => (await assetsByPath(relativePath)).length, { timeout: 15_000 })
    .toBe(expectedCount);
}

/**
 * 开栈后的入口：工作台页 → 点「文件」→ 面板挂载。
 * 挂载即 `refreshRoot` 发三口真请求；这里把三口都等到，并断言 workspace 回体
 * 指向隔离工作区（写路径硬判）。
 */
async function openFilePanel(page: Page): Promise<void> {
  // 2026-10-30 用户令：画布「文件」钮撤除；FilePanel 目前没有其他生产宿主。
  // 本组用例保留待挂新宿主；组件行为仍由 `web/src/files/FilePanel.test.tsx` 覆盖。
  test.skip(true, "画布文件入口已撤（2026-10-30 用户令）；FilePanel 暂无生产宿主");
  await page.goto("/#/workspace");
  const launcher = page.locator('[data-testid="canvas-files-launcher"]');
  await launcher.waitFor();

  // ★ React StrictMode（`web/src/main.tsx:22`，dev 恒开）把挂载 effect 连跑两遍
  // ⇒ `refreshRoot` 会发**两轮**三口。计数放在点击之前：第一轮由下面的
  // waitForResponse 断言，第二轮只等它落地——否则后续用例的 waitForResponse
  // 会被上一轮迟到的响应截胡（2026-10-17 实测：files-refresh 因此抓错回体）。
  const cycles = { files: 0, dirs: 0, workspace: 0 };
  page.on("response", (response) => {
    if (response.request().method() !== "GET") return;
    const pathname = gatewayPath(response.url());
    if (pathname === "/api/files") cycles.files += 1;
    else if (pathname === "/api/files/dirs") cycles.dirs += 1;
    else if (pathname === "/api/workspace") cycles.workspace += 1;
  });

  const workspaceResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === "/api/workspace",
  );
  const filesResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === "/api/files",
  );
  const dirsResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === "/api/files/dirs",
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
  expect(path.resolve(body.dir ?? "")).toBe(WORKSPACE_DIR);

  await expect(page.locator('[data-testid="canvas-files-panel"]')).toBeVisible();

  // 第二轮挂载（StrictMode）有界等待：两轮三口都落地才放行。
  // 不是断言（第一轮已在上面断言过），所以超时静默放行——StrictMode 哪天关掉，
  // 这里最多等 2s，不会把用例判红。
  await expect
    .poll(() => Math.min(cycles.files, cycles.dirs, cycles.workspace), { timeout: 2_000 })
    .toBeGreaterThanOrEqual(2)
    .catch(() => undefined);
}

/**
 * 根菜单「新建文件夹」/内联输入的前置：面板必须已有至少一行（树视图才渲染）。
 *
 * Why：空工作区走的是空态分支（`isEmpty`），`files-create-row` 整支不挂载——
 * 冷栈首跑 + 空隔离根时 `files-menu-new-folder` 因此不可达（2026-10-17 e1 冷栈复现：
 * spec:409 `files-create-row` not found）。先种一个真实文件，并**等它真上屏**
 * 再动手；这是状态驱动等待，不是固定时长。
 */
async function openFilePanelWithSeedRow(page: Page): Promise<void> {
  const seedName = `r17-tree-seed-${RUN_TOKEN}.txt`;
  writeFileFixture(seedName, `r17 tree seed ${RUN_TOKEN}\n`);
  await openFilePanel(page);
  await expect(rowLocator(page, seedName)).toBeVisible();
}

function rowLocator(page: Page, relativePath: string) {
  return page.locator(`[data-testid="file-row-${relativePath}"]`);
}

/** 右键行 → 等该行菜单里与 path 绑定的条目上屏（Radix 菜单是 portal）。 */
async function openRowMenu(page: Page, relativePath: string): Promise<void> {
  await rowLocator(page, relativePath).click({ button: "right" });
  await expect(
    page.locator(`[data-testid="files-menu-copy-path-${relativePath}"]`),
  ).toBeVisible();
}

/**
 * 空白右键 → 面板根菜单。
 * 点 (2,2)：落在 `files-tree` 的 4px padding（或空态 div）上，不会被行菜单抢走；
 * 行上的右键由行自己的 trigger `preventDefault`，事件不会冒到这里。
 */
async function openRootMenu(page: Page): Promise<void> {
  await page.locator('[data-testid="files-body"]').click({
    button: "right",
    position: { x: 2, y: 2 },
  });
  await expect(page.locator('[data-testid="files-menu-new-folder"]')).toBeVisible();
}

/** Enter/blur 之后的两口重拉（`runCreate`/`rename`/`duplicate`/`delete` 共用）。 */
function waitForListReload(page: Page): Promise<[unknown, unknown]> {
  return Promise.all([
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" && gatewayPath(response.url()) === "/api/files",
    ),
    page.waitForResponse(
      (response) =>
        response.request().method() === "GET" && gatewayPath(response.url()) === "/api/files/dirs",
    ),
  ]);
}

function isCheckConflictsRequest(request: Request, name: string, targetDir?: string): boolean {
  if (request.method() !== "POST") return false;
  if (gatewayPath(request.url()) !== "/api/files/check-conflicts") return false;
  const body = request.postDataJSON() as { items?: { name?: string }[]; targetDir?: string };
  if (body.items?.[0]?.name !== name) return false;
  return targetDir === undefined ? true : body.targetDir === targetDir;
}

function isMkdirRequest(request: Request, targetPath: string): boolean {
  if (request.method() !== "POST") return false;
  if (gatewayPath(request.url()) !== "/api/files/mkdir") return false;
  return (request.postDataJSON() as { path?: string }).path === targetPath;
}

/** 走完「新建文件夹」的两口：check-conflicts 201 无冲突 → mkdir 201 → 两口重拉。 */
async function confirmCreateAndAwait(
  page: Page,
  name: string,
  parentPath: string,
): Promise<{ mkdirStatus: number; mkdirBody: unknown }> {
  const probeResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/check-conflicts" &&
      isCheckConflictsRequest(response.request(), name, parentPath),
  );
  const targetPath = parentPath === "" ? name : `${parentPath}/${name}`;
  const mkdirResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/mkdir" &&
      isMkdirRequest(response.request(), targetPath),
  );
  const reload = waitForListReload(page);

  await page.locator('[data-testid="files-inline-name"]').press("Enter");

  const probe = await probeResponse;
  expect(probe.status()).toBe(201);
  const probeBody = (await probe.json()) as { ok?: boolean; conflicts?: unknown[] };
  expect(probeBody.ok).toBe(true);
  expect(probeBody.conflicts).toEqual([]);

  const mkdir = await mkdirResponse;
  expect(mkdir.status()).toBe(201);
  await reload;
  return { mkdirStatus: mkdir.status(), mkdirBody: await mkdir.json() };
}

/** 通过真 UI 删一个文件并等掉它的重拉（撤销/删除用例的前置动作）。 */
async function deleteFileThroughUi(page: Page, relativePath: string): Promise<void> {
  await openRowMenu(page, relativePath);
  await page.locator(`[data-testid="files-menu-delete-${relativePath}"]`).click();
  await expect(page.locator('[data-testid="files-delete-title"]')).toBeVisible();
  const deleteResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/delete",
  );
  const reload = waitForListReload(page);
  await page.locator('[data-testid="files-delete-confirm"]').click();
  const response = await deleteResponse;
  expect(response.status()).toBe(201);
  await reload;
  await expect(rowLocator(page, relativePath)).toHaveCount(0);
}

// ═════════════════════════════════════════════════════════════════════════
// 1. 样板：files-delete-confirm
// ═════════════════════════════════════════════════════════════════════════

test("【入口·画布·文件面板】files-delete-confirm：行菜单删除 → 确认框 → POST 201 → 移入 .stardust/trash＋vault 行保留（10s 缓冲）→ 行消失＋撤销条上屏", async ({
  page,
}) => {
  const relativePath = `r17-del-${RUN_TOKEN}.txt`;
  const absolutePath = writeFileFixture(relativePath, `r17 sample delete ${RUN_TOKEN}\n`);

  // 准备：watcher 入册（真库行）。末跳要证明"行被删"，先证明"行曾经在"。
  await waitForAssetRow(relativePath, 1);

  await openFilePanel(page);
  await expect(rowLocator(page, relativePath)).toBeVisible();

  // 第一跳：行右键 → 行菜单上屏（删除项按本行 path 命名）。
  await openRowMenu(page, relativePath);
  const deleteMenuItem = page.locator(`[data-testid="files-menu-delete-${relativePath}"]`);
  await expect(deleteMenuItem).toBeVisible();
  await deleteMenuItem.click();

  // 第二跳：删除确认框上屏——标题/说明/取消/确定四件。
  const dialogContent = page.locator('[data-slot="dialog-content"]');
  const title = page.locator('[data-testid="files-delete-title"]');
  await expect(title).toBeVisible();
  await expect(title).toHaveText("删除文件");
  await expect(page.locator('[data-testid="files-delete-cancel"]')).toBeVisible();
  const confirm = page.locator('[data-testid="files-delete-confirm"]');
  await expect(confirm).toHaveText("确定");
  const dialogText = (await dialogContent.textContent()) ?? "";
  expect(dialogText).toContain(`确定删除文件 "${relativePath}" 吗？`);

  // 第三跳：确认 → POST /api/files/delete（请求体带本次文件名）→ 201 {ok:true}。
  const deleteRequest = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      gatewayPath(request.url()) === "/api/files/delete" &&
      ((request.postDataJSON() as { paths?: string[] }).paths ?? []).includes(relativePath),
  );
  const deleteResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/delete",
  );
  // 第四跳：删除成功后重拉两口（列表＋目录）。
  const reload = waitForListReload(page);

  await confirm.click();

  const [request, response] = await Promise.all([deleteRequest, deleteResponse]);
  expect((request.postDataJSON() as { paths: string[] }).paths).toEqual([relativePath]);
  expect(response.status()).toBe(201);
  expect(await response.json()).toEqual({ ok: true });
  await reload;

  // 第五跳：原路径文件消失（新语义：先移入 `.stardust/trash`，不是永久删）。
  await expect.poll(() => fs.existsSync(absolutePath), { timeout: 10_000 }).toBe(false);

  // 第六跳：vault 资产行**仍在**——缓冲支有意不清行，10 秒后 promote 才清。
  // ★ 不在 e2e 里等 10 秒 promote（太慢易 flake）；promote 后清行由单测三时点钉
  //（`74167ae8`）。
  await waitForAssetRow(relativePath, 1);

  // 末跳：UI 行消失 ＋ 纯文件删除挂撤销条（「已删除 1 个文件 · 撤销 (剩余秒)」）。
  await expect(rowLocator(page, relativePath)).toHaveCount(0);
  const undoBar = page.locator('[data-testid="files-delete-undo"]');
  await expect(undoBar).toBeVisible();
  await expect(undoBar).toContainText("已删除 1 个文件");
  const undoButton = page.locator('[data-testid="files-delete-undo-button"]');
  await expect(undoButton).toBeVisible();
  // 倒计时从 10 起跳，断言"带秒数"而不钉死某一秒（删除往返会吃掉零点几秒）。
  await expect(undoButton).toHaveText(/^撤销 \(\d+\)$/);

  console.log(
    `[R17 evidence] delete-confirm path=${relativePath} status=${response.status()} ` +
      `deleteBody={"ok":true} diskExists=${fs.existsSync(absolutePath)} ` +
      `assetRows=${(await assetsByPath(relativePath)).length} undoBar=visible`,
  );

  // ★ P-33（e1 立案；2026-10-18 新语义订正）：删除先经 `buffer_delete` 移入
  // `.stardust/trash`，10 秒内可撤销；超时 `promote`（本部署未配 main bridge ⇒ 降级
  // `fs.rm`）⇒ 之后不可恢复。确认框**不得**承诺「可在系统回收站中找回」——这里断
  // 「文案与行为一致」。放在末跳之后：整条删除链先走完再判这条。
  expect(
    dialogText,
    "P-33：删除确认框仍承诺可从系统回收站找回（文案与行为不一致）",
  ).not.toContain("可在系统回收站中找回");
});

// ═════════════════════════════════════════════════════════════════════════
// 2. files-menu-new-folder
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-menu-new-folder：空白右键 → 新建文件夹 → 内联名 Enter → check-conflicts 201 → mkdir 201 → 盘上目录＋树行", async ({
  page,
}) => {
  const name = `r17-new-${RUN_TOKEN}`;
  const absolutePath = workspaceFile(name);

  // 冷栈首跑 + 空隔离根：空态分支不渲染树/CreateRow；先种一行并等它上屏。
  await openFilePanelWithSeedRow(page);

  // 第一跳：空白右键 → 根菜单；点「新建文件夹」。
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();

  // 第二跳：创建行上屏＋内联输入自动聚焦（`startCreate` 强制切树视图）。
  const createRow = page.locator('[data-testid="files-create-row"]');
  await expect(createRow).toBeVisible();
  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeVisible();
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("");

  // 第三～五跳：填名 → Enter → check-conflicts 201 无冲突 → mkdir 201 → 两口重拉。
  await input.fill(name);
  const outcome = await confirmCreateAndAwait(page, name, "");

  // 第六跳：隔离盘上真目录（不是只有 UI/回体）。
  expect(fs.statSync(absolutePath).isDirectory()).toBe(true);
  expect(outcome.mkdirStatus).toBe(201);
  expect(outcome.mkdirBody).toEqual({ ok: true });

  // 末跳：树行上屏，创建行收掉。
  await expect(rowLocator(page, name)).toBeVisible();
  await expect(createRow).toHaveCount(0);

  console.log(
    `[R17 evidence] new-folder name=${name} mkdir=201 dir=${absolutePath} row=visible`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 3. files-menu-new-folder-inside-{path}
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-menu-new-folder-inside-{path}：父行右键 → 新建子文件夹 → check-conflicts(targetDir=父) → mkdir 父/子 201 → 子目录＋子行", async ({
  page,
}) => {
  const parentName = `r17-parent-${RUN_TOKEN}`;
  const childName = `r17-child-${RUN_TOKEN}`;
  const parentAbsolute = makeFolderFixture(parentName);
  const childAbsolute = path.join(parentAbsolute, childName);
  assertInsideRoot(childAbsolute, "子目录夹具");

  await openFilePanel(page);
  await expect(rowLocator(page, parentName)).toBeVisible();

  // 第一跳：父行右键 → 菜单里的「新建文件夹」（子目录入口按 parent path 命名）。
  await openRowMenu(page, parentName);
  const insideItem = page.locator(
    `[data-testid="files-menu-new-folder-inside-${parentName}"]`,
  );
  await expect(insideItem).toBeVisible();
  await insideItem.click();

  // 第二跳：父行展开 + 创建行（在父行下）＋内联输入聚焦。
  const createRow = page.locator('[data-testid="files-create-row"]');
  await expect(createRow).toBeVisible();
  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeFocused();

  // 第三～五跳：check-conflicts 的 targetDir＝父目录；mkdir 路径＝父/子。
  await input.fill(childName);
  const outcome = await confirmCreateAndAwait(page, childName, parentName);
  expect(outcome.mkdirStatus).toBe(201);

  // 第六跳：隔离盘上的真子目录。
  expect(fs.statSync(childAbsolute).isDirectory()).toBe(true);

  // 末跳：子行上屏（父仍展开）。
  await expect(rowLocator(page, `${parentName}/${childName}`)).toBeVisible();

  console.log(
    `[R17 evidence] new-folder-inside parent=${parentName} child=${childName} ` +
      `mkdir=201 childDir=${childAbsolute} row=visible`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 4. files-inline-name（四个 settle 分支 + 改名消费者）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-inline-name（Enter 提交）：输入框聚焦 → 填名 → Enter → 新建链走完 → 盘上目录", async ({
  page,
}) => {
  const name = `r17-inline-enter-${RUN_TOKEN}`;
  const absolutePath = workspaceFile(name);

  await openFilePanelWithSeedRow(page);
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();

  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("");
  await input.fill(name);

  const outcome = await confirmCreateAndAwait(page, name, "");
  expect(outcome.mkdirStatus).toBe(201);
  expect(fs.statSync(absolutePath).isDirectory()).toBe(true);
  await expect(rowLocator(page, name)).toBeVisible();
});

test("【入口·文件面板】files-inline-name（Esc 取消）：Escape → 输入框收掉 → 零请求 → 盘上无目录", async ({
  page,
}) => {
  const name = `r17-inline-esc-${RUN_TOKEN}`;
  const absolutePath = workspaceFile(name);
  const seen: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      (gatewayPath(request.url()) === "/api/files/check-conflicts" ||
        gatewayPath(request.url()) === "/api/files/mkdir")
    ) {
      seen.push(`${gatewayPath(request.url())} ${request.postData() ?? ""}`);
    }
  });

  await openFilePanelWithSeedRow(page);
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();

  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeVisible();
  await input.fill(name);
  await input.press("Escape");

  // 末跳：输入框/创建行收掉；settle(null) 只走 onCancel。
  await expect(input).toHaveCount(0);
  await expect(page.locator('[data-testid="files-create-row"]')).toHaveCount(0);
  // 负向证据：留一段有界窗口让潜在迟发请求露头，再断言一条都没有。
  await page.waitForTimeout(400);
  expect(seen).toEqual([]);
  expect(fs.existsSync(absolutePath)).toBe(false);
});

test("【入口·文件面板】files-inline-name（blur 提交）：填名后点面板空白 → 失焦提交 → 新建链走完 → 盘上目录", async ({
  page,
}) => {
  const name = `r17-inline-blur-${RUN_TOKEN}`;
  const absolutePath = workspaceFile(name);

  await openFilePanelWithSeedRow(page);
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();

  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeFocused();
  await input.fill(name);

  const probeResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/check-conflicts" &&
      isCheckConflictsRequest(response.request(), name, ""),
  );
  const mkdirResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/mkdir" &&
      isMkdirRequest(response.request(), name),
  );
  const reload = waitForListReload(page);

  // 左键点面板空白（让输入框失焦；`onBlur` 即 submit 那一格）。
  await page.locator('[data-testid="files-body"]').click({
    position: { x: 2, y: 2 },
  });

  expect((await probeResponse).status()).toBe(201);
  expect((await mkdirResponse).status()).toBe(201);
  await reload;
  expect(fs.statSync(absolutePath).isDirectory()).toBe(true);
  await expect(rowLocator(page, name)).toBeVisible();
});

test("【入口·文件面板】files-inline-name（空名取消）：空串 Enter → 输入框收掉 → 零请求 → 无错误条", async ({
  page,
}) => {
  const seen: string[] = [];
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      (gatewayPath(request.url()) === "/api/files/check-conflicts" ||
        gatewayPath(request.url()) === "/api/files/mkdir")
    ) {
      seen.push(`${gatewayPath(request.url())} ${request.postData() ?? ""}`);
    }
  });

  await openFilePanelWithSeedRow(page);
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();

  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeVisible();
  await input.press("Enter");

  // 末跳：空名 ⇒ settle 走 onCancel（空/同名＝取消，不是报错）。
  await expect(input).toHaveCount(0);
  await expect(page.locator('[data-testid="files-error"]')).toHaveCount(0);
  await page.waitForTimeout(400);
  expect(seen).toEqual([]);
});

test("【入口·文件面板】files-inline-name（改名消费者）：同名 Enter 取消 → 再开改名 → 新名 Enter → rename 201 → 盘上改名＋行翻新", async ({
  page,
}) => {
  const oldName = `r17-rename-old-${RUN_TOKEN}.txt`;
  const newName = `r17-rename-new-${RUN_TOKEN}.txt`;
  const oldAbsolute = writeFileFixture(oldName, `r17 rename ${RUN_TOKEN}\n`);
  const newAbsolute = workspaceFile(newName);
  const sourceSha = sha256OfFile(oldAbsolute);

  await openFilePanel(page);
  await expect(rowLocator(page, oldName)).toBeVisible();

  // 分支 A：打开改名输入后不改名直接 Enter ⇒ 同名取消（零 rename 请求）。
  const renameRequests: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === "/api/files/rename") {
      renameRequests.push(request.postData() ?? "");
    }
  });
  await openRowMenu(page, oldName);
  await page.locator(`[data-testid="files-menu-rename-${oldName}"]`).click();
  const input = page.locator('[data-testid="files-inline-name"]');
  await expect(input).toBeVisible();
  await expect(input).toHaveValue(oldName);
  await input.press("Enter");
  await expect(input).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(renameRequests).toEqual([]);
  expect(fs.existsSync(oldAbsolute)).toBe(true);

  // 分支 B：再开改名 → 新名 Enter → POST /api/files/rename 201 → 两口重拉。
  await openRowMenu(page, oldName);
  await page.locator(`[data-testid="files-menu-rename-${oldName}"]`).click();
  const input2 = page.locator('[data-testid="files-inline-name"]');
  await expect(input2).toBeVisible();
  await input2.fill(newName);

  const renameRequest = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      gatewayPath(request.url()) === "/api/files/rename" &&
      (request.postDataJSON() as { path?: string; new_name?: string }).path === oldName &&
      (request.postDataJSON() as { new_name?: string }).new_name === newName,
  );
  const renameResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/rename",
  );
  const reload = waitForListReload(page);
  await input2.press("Enter");

  const request = await renameRequest;
  expect((request.postDataJSON() as { path: string }).path).toBe(oldName);
  const response = await renameResponse;
  expect(response.status()).toBe(201);
  const body = (await response.json()) as { ok?: boolean; new_path?: string; new_name?: string };
  expect(body.ok).toBe(true);
  expect(body.new_path).toBe(newName);
  expect(body.new_name).toBe(newName);
  await reload;

  // 末跳：盘上旧名消失/新名在（内容同字节），UI 行翻新。
  expect(fs.existsSync(oldAbsolute)).toBe(false);
  expect(fs.existsSync(newAbsolute)).toBe(true);
  expect(sha256OfFile(newAbsolute)).toBe(sourceSha);
  await expect(rowLocator(page, oldName)).toHaveCount(0);
  await expect(rowLocator(page, newName)).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 5. files-conflict-skip
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-conflict-skip：同名新建 → 冲突框（existingKind=folder）→ 取消 → 框关、零 mkdir、目录不变", async ({
  page,
}) => {
  const name = `r17-skip-${RUN_TOKEN}`;
  const absolutePath = makeFolderFixture(name);
  const mkdirRequests: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === "/api/files/mkdir") {
      mkdirRequests.push(request.postData() ?? "");
    }
  });

  await openFilePanel(page);
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();
  const input = page.locator('[data-testid="files-inline-name"]');
  await input.fill(name);

  // 第一跳：check-conflicts 201 回一条 conflict（existingKind=folder）。
  const probeResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/check-conflicts" &&
      isCheckConflictsRequest(response.request(), name, ""),
  );
  await input.press("Enter");
  const probe = await probeResponse;
  expect(probe.status()).toBe(201);
  const probeBody = (await probe.json()) as {
    ok?: boolean;
    conflicts?: { name?: string; existingKind?: string }[];
  };
  expect(probeBody.ok).toBe(true);
  expect(probeBody.conflicts).toEqual([{ name, existingKind: "folder" }]);

  // 第二跳：冲突框上屏，标题/说明逐字；撞目录时「覆盖」恒禁用（另一控件的正常态）。
  await expect(page.locator('[data-testid="files-conflict-title"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-conflict-title"]')).toHaveText(
    "文件夹已存在",
  );
  await expect(page.locator('[data-slot="dialog-content"]')).toContainText(
    `「${name}」已存在于目标位置。`,
  );
  await expect(page.locator('[data-testid="files-conflict-overwrite"]')).toBeDisabled();

  // 第三跳：点「取消」→ `handleConflictDecision("skip")` → setConflict(null)。
  await page.locator('[data-testid="files-conflict-skip"]').click();
  await expect(page.locator('[data-testid="files-conflict-title"]')).toHaveCount(0);

  // 末跳：零 mkdir 请求、创建行收掉、盘上目录仍只有原来那一个。
  await page.waitForTimeout(400);
  expect(mkdirRequests).toEqual([]);
  await expect(page.locator('[data-testid="files-create-row"]')).toHaveCount(0);
  expect(fs.readdirSync(WORKSPACE_DIR).filter((entry) => entry === name)).toHaveLength(1);
  expect(fs.statSync(absolutePath).isDirectory()).toBe(true);
});

// ═════════════════════════════════════════════════════════════════════════
// 6. files-conflict-rename
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-conflict-rename：同名新建 → 冲突框 → 重命名 → 探 name(1) 空位 → mkdir name(1) 201 → 退避目录＋树行", async ({
  page,
}) => {
  const name = `r17-conflict-rename-${RUN_TOKEN}`;
  const candidate = `${name}(1)`;
  const originalAbsolute = makeFolderFixture(name);
  const candidateAbsolute = workspaceFile(candidate);

  await openFilePanel(page);
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();
  const input = page.locator('[data-testid="files-inline-name"]');
  await input.fill(name);

  const firstProbe = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/check-conflicts" &&
      isCheckConflictsRequest(response.request(), name, ""),
  );
  await input.press("Enter");
  expect((await firstProbe).status()).toBe(201);
  await expect(page.locator('[data-testid="files-conflict-rename"]')).toBeVisible();

  // 第二跳：点「重命名」→ findFreeName 探 `name(1)`（check-conflicts）。
  const candidateProbe = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/check-conflicts" &&
      isCheckConflictsRequest(response.request(), candidate, ""),
  );
  // 第三跳：空位确认后 mkdir 用退避名。
  const mkdirResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/mkdir" &&
      isMkdirRequest(response.request(), candidate),
  );
  const reload = waitForListReload(page);
  await page.locator('[data-testid="files-conflict-rename"]').click();

  const probe = await candidateProbe;
  expect(probe.status()).toBe(201);
  const probeBody = (await probe.json()) as { conflicts?: unknown[] };
  expect(probeBody.conflicts).toEqual([]);

  const mkdir = await mkdirResponse;
  expect(mkdir.status()).toBe(201);
  await reload;

  // 末跳：盘上原目录仍在、退避目录新建；UI 行上屏。
  expect(fs.statSync(originalAbsolute).isDirectory()).toBe(true);
  expect(fs.statSync(candidateAbsolute).isDirectory()).toBe(true);
  await expect(rowLocator(page, candidate)).toBeVisible();
  await expect(page.locator('[data-testid="files-conflict-title"]')).toHaveCount(0);

  console.log(
    `[R17 evidence] conflict-rename name=${name} candidate=${candidate} ` +
      `probeConflicts=0 mkdir=201 dirs=[${name},${candidate}]`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 7. files-conflict-overwrite
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-conflict-overwrite：撞目录 ⇒ 恒禁用；撞文件 ⇒ 可点 → mkdir 真 409 PATH_CONFLICT → 错误条、文件未动", async ({
  page,
}) => {
  const folderName = `r17-overwrite-folder-${RUN_TOKEN}`;
  makeFolderFixture(folderName);
  const fileName = `r17-overwrite-file-${RUN_TOKEN}.txt`;
  const fileContent = `r17 overwrite target ${RUN_TOKEN}\n`;
  const fileAbsolute = writeFileFixture(fileName, fileContent);

  await openFilePanel(page);

  // ── 分支 A：撞目录（本屏"新建文件夹"的正常冲突形状）⇒ 覆盖钮恒禁用。
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();
  await page.locator('[data-testid="files-inline-name"]').fill(folderName);
  await page.locator('[data-testid="files-inline-name"]').press("Enter");
  const overwrite = page.locator('[data-testid="files-conflict-overwrite"]');
  await expect(overwrite).toBeVisible();
  await expect(overwrite).toBeDisabled();
  await page.locator('[data-testid="files-conflict-skip"]').click();
  await expect(overwrite).toHaveCount(0);

  // ── 分支 B：撞文件 ⇒ `existingKind:"file"` ⇒ 覆盖钮可点，真发 mkdir。
  await openRootMenu(page);
  await page.locator('[data-testid="files-menu-new-folder"]').click();
  await page.locator('[data-testid="files-inline-name"]').fill(fileName);
  const probeResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/check-conflicts" &&
      isCheckConflictsRequest(response.request(), fileName, ""),
  );
  await page.locator('[data-testid="files-inline-name"]').press("Enter");
  const probe = await probeResponse;
  const probeBody = (await probe.json()) as {
    conflicts?: { name?: string; existingKind?: string }[];
  };
  expect(probeBody.conflicts).toEqual([{ name: fileName, existingKind: "file" }]);

  await expect(page.locator('[data-testid="files-conflict-title"]')).toBeVisible();
  await expect(overwrite).toBeEnabled();

  // 第三跳：点「覆盖」→ runCreate → mkdir（目标是一个已存在的**文件**）。
  const mkdirResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/mkdir" &&
      isMkdirRequest(response.request(), fileName),
  );
  await overwrite.click();
  const mkdir = await mkdirResponse;

  // P-32 契约（`ecdba1d0`）：覆盖钮＝「照原名再试一次」，撞同名文件时后端 409
  // `PATH_CONFLICT`（`fs.mkdir` 的 EEXIST 语义，不删不替换），前端把原话上错误条。
  // ★ 不是 201：本服务从不替换被撞上的文件，「覆盖」不改变这一点。
  expect(mkdir.status(), "撞同名文件的 mkdir 应 409，不是 500/201").toBe(409);
  const mkdirBody = (await mkdir.json()) as { code?: string; message?: string };
  expect(mkdirBody.code).toBe("PATH_CONFLICT");
  expect(mkdirBody.message ?? "").toContain("already exists");

  // 末跳 A：错误原话上屏（不是静默失败）。
  const errorBar = page.locator('[data-testid="files-error"]');
  await expect(errorBar).toBeVisible();
  await expect(errorBar).toContainText(`创建失败: ${fileName}`);
  await expect(errorBar).toContainText("already exists");

  // 末跳 B：被撞目标不损坏——仍是文件且内容逐字未变；冲突框已收起。
  expect(fs.statSync(fileAbsolute).isFile()).toBe(true);
  expect(fs.readFileSync(fileAbsolute, "utf8")).toBe(fileContent);
  await expect(page.locator('[data-testid="files-conflict-title"]')).toHaveCount(0);

  console.log(
    `[R17 evidence] conflict-overwrite folderCase=disabled fileCase=reachable ` +
      `mkdirStatus=${mkdir.status()} code=${mkdirBody.code ?? ""}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 8. files-delete-cancel
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-delete-cancel：行菜单删除 → 确认框 → 取消 → 框关、零 delete 请求、文件仍在", async ({
  page,
}) => {
  const relativePath = `r17-cancel-${RUN_TOKEN}.txt`;
  const absolutePath = writeFileFixture(relativePath, `r17 cancel ${RUN_TOKEN}\n`);
  const deleteRequests: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && gatewayPath(request.url()) === "/api/files/delete") {
      deleteRequests.push(request.postData() ?? "");
    }
  });

  await openFilePanel(page);
  await expect(rowLocator(page, relativePath)).toBeVisible();

  // 第一跳：行菜单 → 删除确认框。
  await openRowMenu(page, relativePath);
  await page.locator(`[data-testid="files-menu-delete-${relativePath}"]`).click();
  await expect(page.locator('[data-testid="files-delete-title"]')).toBeVisible();
  await expect(page.locator('[data-testid="files-delete-title"]')).toHaveText("删除文件");

  // 第二跳：点「取消」→ setPendingDelete(null)。
  await page.locator('[data-testid="files-delete-cancel"]').click();
  await expect(page.locator('[data-testid="files-delete-title"]')).toHaveCount(0);

  // 末跳：零 delete 请求、行仍在、盘上文件原样。
  await page.waitForTimeout(400);
  expect(deleteRequests).toEqual([]);
  await expect(rowLocator(page, relativePath)).toBeVisible();
  expect(fs.existsSync(absolutePath)).toBe(true);
});

// ═════════════════════════════════════════════════════════════════════════
// 9. files-menu-delete-{path}（文件/目录两标签）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-menu-delete-{path}：文件行 → 「删除文件」确认框；目录行 → 「删除文件夹」确认框（内容/标签逐字）", async ({
  page,
}) => {
  const fileName = `r17-menu-del-file-${RUN_TOKEN}.txt`;
  writeFileFixture(fileName, `r17 menu delete ${RUN_TOKEN}\n`);
  const folderName = `r17-menu-del-folder-${RUN_TOKEN}`;
  makeFolderFixture(folderName);

  await openFilePanel(page);
  await expect(rowLocator(page, fileName)).toBeVisible();

  // 文件行：菜单项上屏 → 点删除 → 框标题「删除文件」＋说明逐字含文件名。
  await openRowMenu(page, fileName);
  await expect(page.locator(`[data-testid="files-menu-open-${fileName}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="files-menu-duplicate-${fileName}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="files-menu-rename-${fileName}"]`)).toBeVisible();
  await page.locator(`[data-testid="files-menu-delete-${fileName}"]`).click();
  await expect(page.locator('[data-testid="files-delete-title"]')).toHaveText("删除文件");
  await expect(page.locator('[data-slot="dialog-content"]')).toContainText(
    `确定删除文件 "${fileName}" 吗？`,
  );
  await page.locator('[data-testid="files-delete-cancel"]').click();
  await expect(page.locator('[data-testid="files-delete-title"]')).toHaveCount(0);

  // 目录行：没有「打开/复制副本」，有「新建文件夹（内部）」；点删除 → 框标题「删除文件夹」。
  await openRowMenu(page, folderName);
  await expect(
    page.locator(`[data-testid="files-menu-new-folder-inside-${folderName}"]`),
  ).toBeVisible();
  await expect(page.locator(`[data-testid="files-menu-open-${folderName}"]`)).toHaveCount(0);
  await expect(page.locator(`[data-testid="files-menu-duplicate-${folderName}"]`)).toHaveCount(0);
  await page.locator(`[data-testid="files-menu-delete-${folderName}"]`).click();
  await expect(page.locator('[data-testid="files-delete-title"]')).toHaveText("删除整个文件夹");
  await expect(page.locator('[data-slot="dialog-content"]')).toContainText(
    `确定删除文件夹 "${folderName}" 及其所有内容吗？`,
  );
  await page.locator('[data-testid="files-delete-cancel"]').click();
  await expect(page.locator('[data-testid="files-delete-title"]')).toHaveCount(0);
});

// ═════════════════════════════════════════════════════════════════════════
// 10. files-delete-undo-button（死端）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-delete-undo-button：删文件 → 撤销条 → 点撤销 → POST undo 真 201 恢复（P-34 已修）", async ({
  page,
}) => {
  const relativePath = `r17-undo-${RUN_TOKEN}.txt`;
  const absolutePath = writeFileFixture(relativePath, `r17 undo ${RUN_TOKEN}\n`);
  await waitForAssetRow(relativePath, 1);

  await openFilePanel(page);
  await deleteFileThroughUi(page, relativePath);
  expect(fs.existsSync(absolutePath)).toBe(false);

  const undoBar = page.locator('[data-testid="files-delete-undo"]');
  await expect(undoBar).toBeVisible();

  // 第一跳：点撤销钮 → `handleDeleteUndoClick` → `POST /api/operations/undo`
  //（空体、JSON 头——最小请求体）。
  const undoRequest = page.waitForRequest(
    (request) =>
      request.method() === "POST" && gatewayPath(request.url()) === "/api/operations/undo",
  );
  const undoResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/operations/undo",
  );
  await page.locator('[data-testid="files-delete-undo-button"]').click();

  const request = await undoRequest;
  expect(request.postData()).toBeNull();
  const response = await undoResponse;
  const status = response.status();
  const body = (await response.json()) as {
    ok?: boolean;
    restored?: unknown[];
    failed?: unknown[];
    code?: string;
    message?: string;
  };
  // 2026-10-18 新语义：删除走 10 秒撤销缓冲，栈顶有 delete ⇒ 撤销成功 201。
  expect(status, `POST /api/operations/undo -> ${status} ${JSON.stringify(body)}`).toBe(201);
  expect(body.ok, "撤销应回 ok:true").toBe(true);
  expect(Array.isArray(body.restored), "撤销回体应带 restored 数组").toBe(true);
  expect(
    (body.restored ?? []).map((item) => String(item)),
    "restored 应包含被删文件的原路径",
  ).toContainEqual(expect.stringContaining(relativePath));

  // 末跳：撤销条收掉、文件在原路径恢复、树行回来、vault 行仍在（缓冲期未清）。
  await expect(undoBar).toHaveCount(0);
  await expect.poll(() => fs.existsSync(absolutePath), { timeout: 10_000 }).toBe(true);
  await expect(rowLocator(page, relativePath)).toBeVisible();
  await waitForAssetRow(relativePath, 1);

  console.log(
    `[R17 evidence] delete-undo status=${status} body=${JSON.stringify(body)} ` +
      `fileRestored=${fs.existsSync(absolutePath)} undoBar=gone`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 11. files-menu-duplicate-{path}
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-menu-duplicate-{path}：行菜单复制副本 → duplicate 201 → 盘上 _copy 同字节＋入册 → 树行＋「已复制」", async ({
  page,
}) => {
  const sourceName = `r17-dup-${RUN_TOKEN}.txt`;
  const copyName = `r17-dup-${RUN_TOKEN}_copy.txt`;
  const content = `r17 duplicate ${RUN_TOKEN}\n`;
  const sourceAbsolute = writeFileFixture(sourceName, content);
  const copyAbsolute = workspaceFile(copyName);
  const sourceSha = sha256OfFile(sourceAbsolute);

  await openFilePanel(page);
  await expect(rowLocator(page, sourceName)).toBeVisible();

  // 第一跳：行菜单「复制副本」→ POST /api/files/duplicate（体 {paths:[源]}）。
  await openRowMenu(page, sourceName);
  const duplicateRequest = page.waitForRequest(
    (request) =>
      request.method() === "POST" &&
      gatewayPath(request.url()) === "/api/files/duplicate" &&
      ((request.postDataJSON() as { paths?: string[] }).paths ?? []).includes(sourceName),
  );
  const duplicateResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === "/api/files/duplicate",
  );
  const reload = waitForListReload(page);
  await page.locator(`[data-testid="files-menu-duplicate-${sourceName}"]`).click();

  const request = await duplicateRequest;
  expect((request.postDataJSON() as { paths: string[] }).paths).toEqual([sourceName]);
  const response = await duplicateResponse;
  expect(response.status()).toBe(201);
  const body = (await response.json()) as {
    duplicated?: { src?: string; dst?: string; id?: string }[];
  };
  expect(body.duplicated).toHaveLength(1);
  expect(body.duplicated?.[0]?.src).toBe(sourceName);
  expect(body.duplicated?.[0]?.dst).toBe(copyName);
  await reload;

  // 第二跳：盘上复制品（字节级同源）＋服务端入册（真 HTTP 读行）。
  expect(fs.existsSync(copyAbsolute)).toBe(true);
  expect(sha256OfFile(copyAbsolute)).toBe(sourceSha);
  await waitForAssetRow(copyName, 1);

  // 末跳：树行上屏＋toast「已复制」。
  await expect(rowLocator(page, copyName)).toBeVisible();
  await expect(page.locator('[data-testid="files-toast"]')).toHaveText("已复制");

  console.log(
    `[R17 evidence] duplicate src=${sourceName} dst=${copyName} ` +
      `sha=${sourceSha.slice(0, 12)} assetRows=1 toast=已复制`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 12. files-menu-copy-path-{path}
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-menu-copy-path-{path}：行菜单复制路径 → 系统剪贴板写入绝对路径 → toast「路径已复制」", async ({
  page,
}) => {
  const relativePath = `r17-copy-path-${RUN_TOKEN}.txt`;
  const absolutePath = writeFileFixture(relativePath, `r17 copy path ${RUN_TOKEN}\n`);

  await openFilePanel(page);
  await expect(rowLocator(page, relativePath)).toBeVisible();

  // 第一跳：行菜单「复制路径」→ `navigator.clipboard.writeText(absolutePathOf(...))`。
  await openRowMenu(page, relativePath);
  await page.locator(`[data-testid="files-menu-copy-path-${relativePath}"]`).click();

  // 末跳：剪贴板读回＝隔离工作区下的绝对路径；toast 上屏。
  await expect(page.locator('[data-testid="files-toast"]')).toHaveText("已复制路径");
  const clipboardText = await page.evaluate(() => navigator.clipboard.readText());
  expect(path.resolve(clipboardText)).toBe(path.resolve(absolutePath));

  console.log(
    `[R17 evidence] copy-path clipboard=${clipboardText} expected=${absolutePath}`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 13. files-menu-open-{path}
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-menu-open-{path}：行菜单打开 → 新标签 GET /api/local-file 200 → 原字节内容上屏", async ({
  page,
  context,
}) => {
  const relativePath = `r17-open-${RUN_TOKEN}.txt`;
  const content = `r17 open original ${RUN_TOKEN}\n`;
  const absolutePath = writeFileFixture(relativePath, content);

  await openFilePanel(page);
  await expect(rowLocator(page, relativePath)).toBeVisible();

  // 第一跳：行菜单「打开」→ `window.open('/canvas-api/api/local-file?path=<绝对路径>')`。
  await openRowMenu(page, relativePath);
  const pagePromise = context.waitForEvent("page");
  const responsePromise = context.waitForEvent("response", {
    predicate: (response) => {
      if (!response.url().includes("/api/local-file")) return false;
      const requested = new URL(response.url()).searchParams.get("path") ?? "";
      return path.resolve(requested) === path.resolve(absolutePath);
    },
  });

  await page.locator(`[data-testid="files-menu-open-${relativePath}"]`).click();
  const popup = await pagePromise;
  const response = await responsePromise;

  // 第二跳：真网关回 200；末跳：新标签里就是原字节内容。
  expect(response.status()).toBe(200);
  await popup.waitForLoadState("domcontentloaded");
  const popupText = await popup.evaluate(() => document.body.innerText);
  expect(popupText).toContain(content.trim());
  expect(new URL(popup.url()).searchParams.get("path")).toBe(absolutePath);

  await popup.close();

  console.log(
    `[R17 evidence] open path=${relativePath} status=${response.status()} ` +
      `popup=${popup.url()} bytes="${content.trim()}"`,
  );
});

// ═════════════════════════════════════════════════════════════════════════
// 14. files-refresh
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-refresh：面板开着时盘上出现新文件 → 点刷新 → files/dirs/workspace 三口 200 → 新行上屏", async ({
  page,
}) => {
  await openFilePanel(page);

  // 面板已挂载（挂载时那口 refreshRoot 已等到）。此时往隔离盘写新文件：
  // 面板不自动重拉（无事件通道），所以刷新前它不应上屏。
  const relativePath = `r17-refresh-${RUN_TOKEN}.txt`;
  writeFileFixture(relativePath, `r17 refresh ${RUN_TOKEN}\n`);
  await expect(rowLocator(page, relativePath)).toHaveCount(0);

  // 第一跳：点工具栏刷新 → `refreshRoot` 的 Promise.all 三口。
  // files 那一口按**回体身份**等（回体里真有这次新写的文件），不按"下一个同名响应"——
  // 挂载轮次的迟到响应即使漏网也不会被当成刷新证据。
  let refreshedFilesBody: { files?: { path?: string }[] } | null = null;
  const filesResponse = page.waitForResponse(
    async (response) => {
      if (response.request().method() !== "GET") return false;
      if (gatewayPath(response.url()) !== "/api/files") return false;
      const payload = (await response.json().catch(() => null)) as {
        files?: { path?: string }[];
      } | null;
      if (payload?.files?.some((entry) => entry.path === relativePath) !== true) return false;
      refreshedFilesBody = payload;
      return true;
    },
    { timeout: 15_000 },
  );
  const dirsResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === "/api/files/dirs",
  );
  const workspaceResponse = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === "/api/workspace",
  );
  await page.locator('[data-testid="files-refresh"]').click();

  const [files, dirs, workspace] = await Promise.all([
    filesResponse,
    dirsResponse,
    workspaceResponse,
  ]);
  expect(files.status()).toBe(200);
  expect(dirs.status()).toBe(200);
  expect(workspace.status()).toBe(200);

  // 第二跳：files 回体里就有这一条（不是 UI 凑出来的）。
  expect(
    refreshedFilesBody?.files?.some((entry) => entry.path === relativePath),
  ).toBe(true);
  const workspaceBody = (await workspace.json()) as { dir?: string };
  expect(path.resolve(workspaceBody.dir ?? "")).toBe(WORKSPACE_DIR);

  // 末跳：树行上屏。
  await expect(rowLocator(page, relativePath)).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// 15. files-close
// ═════════════════════════════════════════════════════════════════════════

test("【入口·文件面板】files-close：点「关闭」→ onClose → 面板卸载 → 入口 aria-expanded=false", async ({
  page,
}) => {
  await openFilePanel(page);
  const panel = page.locator('[data-testid="canvas-files-panel"]');
  const launcher = page.locator('[data-testid="canvas-files-launcher"]');
  await expect(panel).toBeVisible();
  await expect(launcher).toHaveAttribute("aria-expanded", "true");

  // 第一跳：点关闭钮 → `onClose` → CanvasView `setFilesPanelOpen(false)`。
  await page.locator('[data-testid="files-close"]').click();

  // 末跳：整件卸载（不是隐藏），入口状态翻回。
  await expect(panel).toHaveCount(0);
  await expect(launcher).toHaveAttribute("aria-expanded", "false");
  await expect(page.locator('[data-testid="files-refresh"]')).toHaveCount(0);
});

test("U8·确认类：删除确认框 → Tab 闭环／Escape 只关对话框／焦点回文件行", async ({ page }) => {
  const relativePath = `r17-focus-${RUN_TOKEN}.txt`;
  writeFileFixture(relativePath, `focus sample ${RUN_TOKEN}\n`);
  await waitForAssetRow(relativePath, 1);
  await openFilePanel(page);
  const row = rowLocator(page, relativePath);
  await expect(row).toBeVisible();

  await openRowMenu(page, relativePath);
  await page.locator(`[data-testid="files-menu-delete-${relativePath}"]`).click();
  const dialogSelector = '[data-slot="dialog-content"]';
  const dialog = page.locator(dialogSelector);
  await expect(page.locator('[data-testid="files-delete-title"]')).toBeVisible();
  expect(await activeInside(page, dialogSelector), "打开后焦点应在确认框内").toBe(true);

  const count = await assertTabCycle(page, dialogSelector);
  expect(count, "删除确认框至少取消/确定两个可聚焦件").toBeGreaterThanOrEqual(2);

  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  console.log("[U8·确认类] 关闭后焦点 =", await activeElementSnapshot(page));
  await expect(row, "关闭后焦点应回文件行（菜单项已随菜单卸载）").toBeFocused();
});
