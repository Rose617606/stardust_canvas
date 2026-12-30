/**
 * 层 2 · 控件全量 · R16（资产面）
 *
 * 宿主与入口（真机壳）：
 * - 资产页 `#/assets` → `web/src/shell/pages/AssetsPage.tsx` 页签「文件账本」
 *   （P-303 v3 改名：页原叫「素材库」、页签原叫「资产」、面板标题原「资产面」）
 *   → `web/src/assetSurface/AssetSurfacePanel.tsx`（页签「音色」→ VoicePanel）。
 *
 * ## 2026-10-27 收缩（不是遗留缺口）
 * 「偏好·杂项」整节**已按用户决定撤除**（语言只留顶栏、HEIC 转自动、网页媒体下载撤；
 * 记忆另归 P-309，2026-10-28 已随偏好页记忆节一并撤除）⇒ 本文件原 `misc-*`
 * **6 条用例随之删除，不留 `skip`**。
 * 文件名仍带 `misc` 是历史名；**内容现在只剩资产面**——重命名待排（避免动 runner 引用）。
 *
 * 链路台账：模型偏好杂项族链路勘测（2026-10-17，不入本仓）（资产面 §3 与 §4）。
 *
 * ## 真实环境（不 mock、不 `page.route`）
 * - 真 HTTP：浏览器 → vite（5227）`/canvas-api` 代理 → `server.entry.main`
 *   隔离网关（8877）。
 * - 真磁盘/库：资产行写在 `<workspace>/.stardust/index.sqlite`；写路径一律在
 *   `E2E_ISOLATION_ROOT`（`%TEMP%/2c-e2e/controls-r16`）之下。
 * - 末跳断言落在：接口回执体 / 盘上文件 / SQLite 行 / 可见 UI 四者之一。
 *
 * ## 隔离硬边界（e1 2026-10-17）
 * `beforeAll` 先断言工作区目录（`E2E_CANVAS_JSON` 的父目录）与数据目录
 * （`E2E_DATA_DIR`，即网关 `STARDUST_DATA_DIR`）都在隔离根下；任何一条越界立即红。
 * 资产种子的所有文件读写都走这两个目录。
 *
 * ## 重跑口径（同一数据目录、不清库、不删文件）
 * 每条用例用本进程唯一标签 `RUN_TAG` 建自己的 `.md` / 资产行 / 缺失行，
 * 断言按本次名字取，不断言绝对总数；第二次运行不依赖第一次留下的任何行。
 * 种子的内容里带 `RUN_TAG`，所以「同一次内两份相同内容」只会在本次内互为候选，
 * 不会被上一次运行留下的旧行抢走候选位。
 *
 * ## 环境变量（runner 侧必须给）
 * - `E2E_BASE_URL=http://localhost:5227`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8877`
 * - `E2E_CANVAS_JSON=<ROOT>/ws/canvas.json`
 * - `E2E_DATA_DIR=<ROOT>/data`（网关 `STARDUST_DATA_DIR` 同一值）
 * - `E2E_ISOLATION_ROOT=C:/Users/<user>/AppData/Local/Temp/2c-e2e/controls-r16`
 *
 * ## 定位器口径
 * 模型包/资产面板的埋点是 `data-testid`（`ModelPackPanel.tsx`、
 * `AssetSurfacePanel.tsx`）；页签用 `data-action-ui-id`
 * （Playwright 的 `testIdAttribute` 指向它）。两类都用精确锚点，不按文本猜结构。
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  expect,
  test,
  type Locator,
  type Page,
  type Response,
  type Route,
} from "@playwright/test";
import { requireEnvOrSkip } from "../helpers/envGate";

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated R16 栈");
}

const BASE_URL = requireEnv("E2E_BASE_URL").replace(/\/+$/, "");
const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const DATA_DIR = requireEnv("E2E_DATA_DIR");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");

const WORKSPACE_DIR = path.dirname(CANVAS_JSON);
const WORKSPACE_DB = path.join(WORKSPACE_DIR, ".stardust", "index.sqlite");
const QUEUE_FILE = path.join(DATA_DIR, ".stardust", "generation-queue.json");

/** 本进程唯一标签：只含 kebab-case 允许的小写字母/数字。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
const RUN_TOKEN = `r16${RUN_TAG}`;

// ── 隔离根断言（e1 硬边界：写路径越界即红）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the R16 isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside controls-r16.",
    );
  }
}

// ── 内置模块（Node 24；@types/node 20 没有 node:sqlite 类型，走 getBuiltinModule）──

interface SqliteStatement {
  get(...parameters: unknown[]): Record<string, unknown> | undefined;
}
interface SqliteDatabase {
  exec(sql: string): void;
  prepare(sql: string): SqliteStatement;
  close(): void;
}
interface SqliteModule {
  DatabaseSync: new (path: string, options?: { readOnly?: boolean }) => SqliteDatabase;
}

function builtinModule<T>(name: string): T {
  const getter = (process as unknown as { getBuiltinModule?: (id: string) => unknown })
    .getBuiltinModule;
  if (typeof getter !== "function") {
    throw new Error(`process.getBuiltinModule 不可用（Node ${process.version}）`);
  }
  return getter(name) as T;
}

const { DatabaseSync } = builtinModule<SqliteModule>("node:sqlite");

/** 只读直连**隔离根下**的工作区库；只跑一条 SELECT，连接立刻关。 */
function readAssetRowFromDb(assetId: string): Record<string, unknown> | undefined {
  const database = new DatabaseSync(WORKSPACE_DB, { readOnly: true });
  try {
    database.exec("PRAGMA busy_timeout = 5000");
    return database
      .prepare(
        "SELECT id, path, status, size, name, metadata, quick_hash, " +
          "candidate_asset_id, candidate_path FROM assets WHERE id = ?",
      )
      .get(assetId);
  } finally {
    database.close();
  }
}

function readAssetRowByPathFromDb(assetPath: string): Record<string, unknown> | undefined {
  const database = new DatabaseSync(WORKSPACE_DB, { readOnly: true });
  try {
    database.exec("PRAGMA busy_timeout = 5000");
    return database
      .prepare(
        "SELECT id, path, status, size, name, metadata, quick_hash, " +
          "candidate_asset_id, candidate_path FROM assets WHERE path = ?",
      )
      .get(assetPath);
  } finally {
    database.close();
  }
}

function parseMetadata(raw: unknown): Record<string, unknown> {
  if (typeof raw !== "string" || raw === "") return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {};
  }
  return parsed !== null && typeof parsed === "object" && !Array.isArray(parsed)
    ? (parsed as Record<string, unknown>)
    : {};
}

// ── beforeAll：隔离根 + 真网关 + 认库探针 ───────────────────────────────

test.beforeAll(async () => {
  assertUnderIsolationRoot(WORKSPACE_DIR, "workspace dir");
  assertUnderIsolationRoot(DATA_DIR, "STARDUST_DATA_DIR");
  assertUnderIsolationRoot(WORKSPACE_DB, "workspace index.sqlite");
  assertUnderIsolationRoot(QUEUE_FILE, "generation queue file");
  expect(fs.existsSync(WORKSPACE_DB), `workspace db exists: ${WORKSPACE_DB}`).toBe(true);

  const healthy = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(healthy.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);

  // 认库探针：真写一份文本资产，回执 path 必须与**直连 SQLite** 读到的那一行逐字相同。
  const canary = await createTextAsset(`r16canary\n${RUN_TOKEN} canary`);
  const row = readAssetRowFromDb(canary.assetId);
  expect(row, "canary row in the gateway's SQLite").toBeDefined();
  expect(row?.path).toBe(canary.path);
  expect(row?.status).toBe("active");
});

// ── 浏览器侧 URL → 网关真实路径（vite 代理前缀剥离）──────────────────────

const GATEWAY_PROXY_PREFIX = "/canvas-api";

function gatewayPath(url: string): string {
  const pathname = new URL(url).pathname;
  if (pathname.startsWith(GATEWAY_PROXY_PREFIX)) {
    return pathname.slice(GATEWAY_PROXY_PREFIX.length);
  }
  return pathname;
}

function ui(page: Page, testId: string): Locator {
  return page.locator(`[data-testid="${testId}"]`);
}

function actionUi(page: Page, actionId: string): Locator {
  return page.locator(`[data-action-ui-id="${actionId}"]`);
}

/**
 * 在 `<select>` 里选中 English 档（P-01 后该档带 `aria-disabled`）。
 *
 * Why 不用 `selectOption("en")`：Playwright 把 `aria-disabled` 视同 disabled，
 * 会一直报 "option being selected is not enabled"（`force` 也绕不过那一格）。
 * 真实 Chromium 并不拦：实测（2026-10-18，同版本 headless）聚焦后 `ArrowDown`
 * 即从中文（index 0）切到 English（index 1），并触发 `change`。所以这里走键盘，
 * 与真人操作同一条路——不是注入 DOM、不是改期望。
 */
async function chooseEnglishByKeyboard(page: Page, select: Locator): Promise<void> {
  await select.focus();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(select).toHaveValue("en");
}

// ── 资产行 HTTP 客户端（真网关；种子与认库都用它）───────────────────────

interface AssetRow {
  id: string;
  path: string;
  type?: string;
  name?: string;
  status?: string;
  fileSize?: number | null;
  tagIds?: string[];
  candId?: string;
  candidate?: { asset_id: string; path: string };
  metadata?: Record<string, unknown>;
}

interface HttpResult {
  status: number;
  body: unknown;
  text: string;
}

async function httpJson(method: string, apiPath: string, payload?: unknown): Promise<HttpResult> {
  const response = await fetch(`${GATEWAY_URL}${apiPath}`, {
    method,
    headers: payload === undefined ? undefined : { "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const text = await response.text();
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    body = undefined;
  }
  return { status: response.status, body, text };
}

async function createTextAsset(content: string): Promise<{ assetId: string; path: string }> {
  const result = await httpJson("POST", "/api/files/text-asset", { content });
  expect(result.status, `POST /api/files/text-asset -> ${result.text}`).toBe(201);
  const body = result.body as { ok?: unknown; assetId?: unknown; path?: unknown } | undefined;
  expect(body?.ok).toBe(true);
  if (typeof body?.assetId !== "string" || typeof body?.path !== "string") {
    throw new Error(`text asset receipt is missing assetId/path: ${result.text}`);
  }
  return { assetId: body.assetId, path: body.path };
}

async function listAssets(includeMetadata = false): Promise<AssetRow[]> {
  const suffix = includeMetadata ? "?include=metadata" : "";
  const result = await httpJson("GET", `/api/assets${suffix}`);
  expect(result.status, `GET /api/assets${suffix} -> ${result.text}`).toBe(200);
  const body = result.body as { assets?: unknown } | undefined;
  if (!Array.isArray(body?.assets)) {
    throw new Error(`assets response has no assets array: ${result.text}`);
  }
  return body.assets.filter(
    (row): row is AssetRow =>
      row !== null && typeof row === "object" && typeof (row as AssetRow).id === "string",
  );
}

async function getAssetById(assetId: string, includeMetadata = false): Promise<AssetRow | undefined> {
  return (await listAssets(includeMetadata)).find((row) => row.id === assetId);
}

async function getAssetByPath(
  assetPath: string,
  includeMetadata = false,
): Promise<AssetRow | undefined> {
  const query = `path=${encodeURIComponent(assetPath)}${includeMetadata ? "&include=metadata" : ""}`;
  const result = await httpJson("GET", `/api/assets?${query}`);
  expect(result.status, `GET /api/assets?${query} -> ${result.text}`).toBe(200);
  const body = result.body as { assets?: unknown } | undefined;
  if (!Array.isArray(body?.assets)) {
    throw new Error(`assets response has no assets array: ${result.text}`);
  }
  const rows = body.assets.filter(
    (row): row is AssetRow =>
      row !== null && typeof row === "object" && typeof (row as AssetRow).id === "string",
  );
  return rows[0];
}

function workspaceFile(relativePath: string): string {
  return path.join(WORKSPACE_DIR, relativePath);
}

function repairWorkspaceFile(relativePath: string, content: string): string {
  const absolute = workspaceFile(relativePath);
  fs.mkdirSync(path.dirname(absolute), { recursive: true });
  fs.writeFileSync(absolute, content, "utf8");
  return absolute;
}

function removeWorkspaceFile(relativePath: string): void {
  fs.rmSync(workspaceFile(relativePath), { force: true });
}

interface ReconcileResult {
  status?: string;
  marked_missing?: number;
  candidates_set?: number;
  enrolled?: number;
  [key: string]: unknown;
}

async function reconcileUntilCompleted(): Promise<ReconcileResult> {
  for (let attempt = 0; attempt < 30; attempt += 1) {
    const result = await httpJson("POST", "/api/assets/reconcile");
    expect(result.status, `POST /api/assets/reconcile -> ${result.text}`).toBe(201);
    const body = result.body as ReconcileResult;
    if (body.status !== "skipped-locked") return body;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("reconcile kept returning skipped-locked");
}

async function waitForAssetRow(
  assetId: string,
  predicate: (row: AssetRow) => boolean,
  timeout = 15_000,
): Promise<AssetRow> {
  let latest: AssetRow | undefined;
  await expect
    .poll(
      async () => {
        latest = await getAssetById(assetId, true);
        return latest !== undefined && predicate(latest);
      },
      { timeout },
    )
    .toBe(true);
  if (latest === undefined) throw new Error(`asset row disappeared: ${assetId}`);
  return latest;
}

interface MissingSeed {
  missingId: string;
  missingPath: string;
  candidateId?: string;
  candidatePath?: string;
  content: string;
}

/**
 * 造一条真实 missing 行：
 * 1) 真 HTTP `POST /api/files/text-asset` 落 `.md` 并入册（拿到真实 id/path）；
 * 2) 从盘上删掉该文件；
 * 3) 真 HTTP `POST /api/assets/reconcile` → 相位 4 翻 `missing`（有候选时顺带挂候选）。
 *
 * `withCandidate` 的那一支要两份**字节完全相同**的资产：文本资产按首行派生文件名，
 * 第二份自动落 `-2` 后缀，内容相同 ⇒ `(quick_hash, size)` 相同 ⇒ 对账 Phase 4 会挂候选。
 */
async function seedMissingAsset(
  label: string,
  options: { withCandidate: boolean },
): Promise<MissingSeed> {
  // ★ P-423：文本资产路径由首行前 12 字派生 ⇒ 前缀必须从**第一字**就带本次
  // RUN_TAG（12 位）。否则共享数据根里上一跑的同名文件会被复用，reconcile 会把
  // 更早的旧候选挂给本跑（P-425 实测：候选指向 r16-merge-mw-2.md）。
  const content = `${RUN_TAG}-r16-${label}\n${RUN_TOKEN} ${label}`;
  const first = await createTextAsset(content);
  expect(fs.existsSync(workspaceFile(first.path)), `seeded file: ${first.path}`).toBe(true);

  let second: { assetId: string; path: string } | undefined;
  if (options.withCandidate) {
    second = await createTextAsset(content);
    expect(second.path).not.toBe(first.path);
    expect(fs.existsSync(workspaceFile(second.path)), `candidate file: ${second.path}`).toBe(true);
  }

  removeWorkspaceFile(first.path);
  expect(fs.existsSync(workspaceFile(first.path))).toBe(false);

  const reconcile = await reconcileUntilCompleted();
  expect(reconcile.status).toBe("completed");

  const missing = await waitForAssetRow(first.assetId, (row) => row.status === "missing");
  if (second === undefined) {
    expect(missing.candidate).toBeUndefined();
    return { missingId: first.assetId, missingPath: first.path, content };
  }

  const withCandidate = await waitForAssetRow(
    first.assetId,
    (row) => row.candidate?.asset_id === second?.assetId,
  );
  return {
    missingId: first.assetId,
    missingPath: first.path,
    candidateId: second.assetId,
    candidatePath: second.path,
    content,
  };
}

// ── 页面小件 ─────────────────────────────────────────────────────────

function assetRowLocator(page: Page, assetId: string): Locator {
  return page.locator(`[data-testid="asset-surface-row"][data-asset-id="${assetId}"]`);
}

/** 起「素材库」→「项目文件」→「账本维护」弹层；返回面板挂载那一发 `GET /api/assets` 的 200 回执。
 *  ★ 2026-10-30 资产页 v3 后：`assets-tab-surface` 页签退役，账本维护收进 ProjectFilesView
 *  工具栏的 `project-files-maintenance` 弹层。旧锚保留 0 断言防止它悄悄回来。 */
async function bootAssetsSurface(page: Page): Promise<Response> {
  await page.goto(`${BASE_URL}/#/assets`);
  await expect(ui(page, "project-files-view")).toBeVisible({ timeout: 20_000 });
  await expect(actionUi(page, "assets-tab-surface")).toHaveCount(0);
  await expect(ui(page, "asset-surface-panel")).toHaveCount(0);

  const listRound = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" && gatewayPath(response.url()) === "/api/assets",
  );
  await actionUi(page, "project-files-maintenance").click();
  const response = await listRound;
  expect(response.status()).toBe(200);
  await expect(ui(page, "asset-surface-panel")).toBeVisible();
  return response;
}

/**
 * 选中一行：点行 → `selectRow` 拉一次**带 metadata** 的单查（`?path=…&include=metadata`）。
 * 返回这次单查的 200 回执；调用方再断言面板上的详情/缺件区。
 */
async function selectAssetRow(page: Page, assetId: string): Promise<Response> {
  const row = assetRowLocator(page, assetId);
  await expect(row).toBeVisible();
  const detailRound = page.waitForResponse((response) => {
    if (response.request().method() !== "GET") return false;
    if (gatewayPath(response.url()) !== "/api/assets") return false;
    return new URL(response.url()).searchParams.get("include") === "metadata";
  });
  await row.click();
  const response = await detailRound;
  expect(response.status()).toBe(200);
  return response;
}


// ═════════════════════════════════════════════════════════════════════════
// ⑨ 素材库 · 账本维护（开弹层 → 挂载 → GET /api/assets → 行上屏）
// ★ 2026-10-30 v3 后：`assets-tab-surface` 退役，入口改为 `project-files-maintenance`。
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】project-files-maintenance：开「账本维护」→ 挂载 AssetSurfacePanel → GET /api/assets → 行上屏", async ({
  page,
}) => {
  const seeded = await createTextAsset(`r16-tab-${RUN_TAG}\n${RUN_TOKEN} tab`);
  const response = await bootAssetsSurface(page);

  // hop 1：挂载 effect `loadList()` → `GET /api/assets`（真网关 200）。
  const body = (await response.json()) as { assets?: unknown };
  expect(Array.isArray(body.assets)).toBe(true);

  // hop 2（末跳）：行上屏（按本行 id 精确取，不断言总数）。
  const row = assetRowLocator(page, seeded.assetId);
  await expect(row).toBeVisible();
  await expect(row).toContainText(seeded.path);
  // 「文件账本」＝P-303 v3 改名（2026-10-28，面板标题原「资产面」）。
  // 只断**面板标题**：页签也叫「文件账本」，裸 getByText 会命中两个（strict violation）。
  await expect(
    ui(page, "asset-surface-panel").getByText("文件账本", { exact: true }),
  ).toBeVisible();
});

// ═════════════════════════════════════════════════════════════════════════
// ⑩ 资产面 · asset-surface-row-check（勾选集合 → 批量覆写消费）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface-row-check：勾选行 → 选标签 → 批量突变白名单三键（P-164）", async ({
  page,
}) => {
  const seeded = await createTextAsset(`r16-check-${RUN_TAG}\n${RUN_TOKEN} check`);
  await bootAssetsSurface(page);
  const row = assetRowLocator(page, seeded.assetId);
  await expect(row).toBeVisible();

  const checkbox = row.locator('[data-testid="asset-surface-row-check"]');
  await expect(checkbox).toBeVisible();

  // hop 1（末跳的本体）：勾选 → `setCheckedIds([id])` → 复选框态。
  await checkbox.check();
  await expect(checkbox).toBeChecked();

  // P-164：不再暴露原始 tagIds 输入框，改从**名册**选一条标签（选项是文字名）。
  await expect(ui(page, "asset-surface-batch-tags")).toHaveCount(0);
  const tagSelect = ui(page, "asset-surface-batch-tag-select");
  await expect(tagSelect.locator('option[value="color:red"]')).toHaveText("人物");
  await tagSelect.selectOption("color:red");

  // 消费链证据：批量突变出网体是白名单三键（多一个键后端回 400）。
  const batchRound = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      gatewayPath(response.url()) === "/api/assets/tags/mutations/batch",
  );
  await ui(page, "asset-surface-batch-apply").click();
  const batchResponse = await batchRound;
  expect(batchResponse.status()).toBe(200);
  expect(batchResponse.request().postDataJSON()).toEqual({
    assetIds: [seeded.assetId],
    tagId: "color:red",
    operation: "assign",
  });
  const batchBody = (await batchResponse.json()) as {
    ok?: unknown;
    updatedAssets?: { id: string; tagIds: string[] }[];
  };
  expect(batchBody.ok).toBe(true);
  expect(batchBody.updatedAssets).toEqual([
    { id: seeded.assetId, tagIds: ["color:red"] },
  ]);
  await expect(ui(page, "asset-surface-batch-status")).toHaveText("已写入：1");

  // 取消勾选 → 集合回落。
  await checkbox.uncheck();
  await expect(checkbox).not.toBeChecked();
});

// ═════════════════════════════════════════════════════════════════════════
// ⑪ 资产面 · asset-surface-tag-chip（单行标签 toggle → 写库）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface-tag-chip：点色签 → PATCH 突变三键 → metadata.tagIds 落库 → chip 态翻转", async ({
  page,
}) => {
  const seeded = await createTextAsset(`r16-tag-${RUN_TAG}\n${RUN_TOKEN} tag`);
  await bootAssetsSurface(page);
  await selectAssetRow(page, seeded.assetId);

  const chip = page.locator('[data-testid="asset-surface-tag-chip"][data-tag-id="color:red"]');
  await expect(chip).toBeVisible();
  await expect(chip).toHaveAttribute("aria-pressed", "false");

  // hop 1+2：点 chip → `toggleTag` → `client.mutateAssetTags` → PATCH 突变路由。
  const addRound = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      gatewayPath(response.url()) === "/api/assets/tags/mutations/batch",
  );
  await chip.click();
  const addResponse = await addRound;
  expect(addResponse.status()).toBe(200);
  expect(addResponse.request().postDataJSON()).toEqual({
    assetIds: [seeded.assetId],
    tagId: "color:red",
    operation: "assign",
  });

  // hop 3：路由 → `mutate_canvas_asset_tag_ids` → `commit_changes` 写 SQLite。
  const addBody = (await addResponse.json()) as {
    ok?: unknown;
    updatedAssets?: { id: string; tagIds: string[] }[];
  };
  expect(addBody.ok).toBe(true);
  expect(addBody.updatedAssets).toEqual([
    { id: seeded.assetId, tagIds: ["color:red"] },
  ]);

  // hop 4（末跳）：直连库读 metadata.tagIds + UI 落点。
  await expect
    .poll(() => {
      const dbRow = readAssetRowFromDb(seeded.assetId);
      const tagIds = parseMetadata(dbRow?.metadata).tagIds;
      return Array.isArray(tagIds) && tagIds.includes("color:red");
    })
    .toBe(true);
  await expect(ui(page, "asset-surface-tags-status")).toHaveText("已写入：color:red");
  await expect(chip).toHaveAttribute("aria-pressed", "true");

  // 再点一次＝摘掉（operation=remove；服务端删键）。
  const removeRound = page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      gatewayPath(response.url()) === "/api/assets/tags/mutations/batch",
  );
  await chip.click();
  const removeResponse = await removeRound;
  expect(removeResponse.status()).toBe(200);
  expect(removeResponse.request().postDataJSON()).toEqual({
    assetIds: [seeded.assetId],
    tagId: "color:red",
    operation: "remove",
  });
  expect(await removeResponse.json()).toEqual({
    ok: true,
    updatedAssets: [{ id: seeded.assetId, tagIds: [] }],
  });
  await expect(ui(page, "asset-surface-tags-status")).toHaveText("已写入：");
  await expect(chip).toHaveAttribute("aria-pressed", "false");
  await expect
    .poll(() => {
      const dbRow = readAssetRowFromDb(seeded.assetId);
      return parseMetadata(dbRow?.metadata).tagIds === undefined;
    })
    .toBe(true);
});

// ═════════════════════════════════════════════════════════════════════════
// ⑪b 资产面 · asset-surface-tag-filter（P-164：按标签找给文字名）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface-tag-filter：筛选弹层给文字名（不是内部 id），点选后行仍可达", async ({
  page,
}) => {
  const seeded = await createTextAsset(`r16-filter-${RUN_TAG}\n${RUN_TOKEN} filter`);
  const tagged = await fetch(`${GATEWAY_URL}/api/assets/tags/mutations/batch`, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      assetIds: [seeded.assetId],
      tagId: "color:red",
      operation: "assign",
    }),
  });
  expect(tagged.status, `种标签失败：${await tagged.text()}`).toBe(200);

  await bootAssetsSurface(page);
  const trigger = ui(page, "asset-surface-tag-filter-trigger");
  await expect(trigger).toBeVisible();
  await trigger.click();

  const filterItem = page.locator(
    '[data-testid="asset-surface-tag-filter-item"][data-tag-id="color:red"]',
  );
  await expect(filterItem).toBeVisible();
  // P-164：弹层条目给**文字名**（预置 color:red ＝「人物」），不是 `color:red` 这种内部 id。
  await expect(filterItem).toContainText("人物");
  await expect(filterItem).not.toContainText("color:red");

  await filterItem.click();
  await expect(trigger).toContainText("标签 · 1");
  await expect(assetRowLocator(page, seeded.assetId)).toBeVisible();
  await expect(ui(page, "asset-surface-tag-filter-count")).toContainText("条");

  // 清除筛选 → 结果区收起、触发器回到无计数文案。
  await ui(page, "asset-surface-tag-filter-clear").click();
  await expect(trigger).not.toContainText("标签 · 1");
});

// ═════════════════════════════════════════════════════════════════════════
// ⑫ 资产面 · asset-surface-missing-new-path（纯本地输入）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface-missing-new-path：选中缺件行 → 填新路径 → 本地值上屏（不发请求）", async ({
  page,
}) => {
  const seed = await seedMissingAsset("newpath", { withCandidate: false });
  await bootAssetsSurface(page);
  await selectAssetRow(page, seed.missingId);

  await expect(ui(page, "asset-surface-missing")).toBeVisible();
  const newPathInput = ui(page, "asset-surface-missing-new-path");
  await expect(newPathInput).toBeVisible();
  // 无候选 ⇒ 出「手动定位」那一支，而不是「合并候选」。
  await expect(ui(page, "asset-surface-missing-merge")).toHaveCount(0);
  await expect(ui(page, "asset-surface-missing-locate")).toBeVisible();

  let locateRequests = 0;
  page.on("request", (request) => {
    if (
      request.method() === "POST" &&
      gatewayPath(request.url()) === `/api/assets/${seed.missingId}/locate`
    ) {
      locateRequests += 1;
    }
  });

  // hop 1（末跳）：本地输入值（映射到 `setNewPath`），一个请求都不发。
  const typed = path.join(ISOLATION_ROOT, "external", `r16-newpath-${RUN_TAG}.md`);
  await newPathInput.fill(typed);
  await expect(newPathInput).toHaveValue(typed);
  expect(locateRequests).toBe(0);
});

// ═════════════════════════════════════════════════════════════════════════
// ⑬ 资产面 · asset-surface-missing-locate（区外拷贝 + 改绑行）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface-missing-locate：填区外路径 → POST locate → 拷入工作区 + 行回 active", async ({
  page,
}) => {
  const seed = await seedMissingAsset("locate", { withCandidate: false });
  const externalDir = path.join(ISOLATION_ROOT, "external");
  fs.mkdirSync(externalDir, { recursive: true });
  const externalFile = path.join(externalDir, `r16-locate-${RUN_TAG}.md`);
  const externalContent = `# r16 locate ${RUN_TOKEN}\n`;
  fs.writeFileSync(externalFile, externalContent, "utf8");
  expect(fs.existsSync(externalFile)).toBe(true);

  await bootAssetsSurface(page);
  await selectAssetRow(page, seed.missingId);
  await expect(ui(page, "asset-surface-missing")).toBeVisible();
  await expect(ui(page, "asset-surface-missing-new-path")).toBeVisible();

  await ui(page, "asset-surface-missing-new-path").fill(externalFile);

  // hop 1+2：点「手动定位」→ `runMissingAction` → `client.locateMissing` → POST。
  const locateRound = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === `/api/assets/${seed.missingId}/locate`,
  );
  await ui(page, "asset-surface-missing-locate").click();
  const response = await locateRound;
  expect(response.status()).toBe(201);
  expect(response.request().postDataJSON()).toEqual({ newPath: externalFile });
  expect(await response.json()).toEqual({ ok: true });

  // hop 3+4：路由 → `locate_missing_asset` → 区外支：`unique_path` 取名 + 独占拷贝
  //          + `mark_active`（带指纹那一支）→ SQLite 行改绑回 active。
  await expect(ui(page, "asset-surface-missing-status")).toHaveText("ok");
  let located: AssetRow | undefined;
  await expect
    .poll(async () => {
      located = await getAssetById(seed.missingId, true);
      return located?.status === "active" && located.path !== seed.missingPath;
    })
    .toBe(true);
  if (located === undefined) throw new Error("located row disappeared");
  expect(located.candidate).toBeUndefined();
  expect(located.path.endsWith(path.basename(externalFile))).toBe(true);

  // hop 4（末跳）：两份文件都在（拷不是移），新路径的字节数＝外部源；库行字段与落盘文件一致。
  const copiedFile = workspaceFile(located.path);
  expect(fs.existsSync(copiedFile), `copied file: ${copiedFile}`).toBe(true);
  expect(fs.existsSync(externalFile), "external source remains").toBe(true);
  expect(fs.readFileSync(copiedFile, "utf8")).toBe(externalContent);
  const dbRow = readAssetRowFromDb(seed.missingId);
  expect(dbRow?.status).toBe("active");
  expect(dbRow?.path).toBe(located.path);
  expect(dbRow?.size).toBe(fs.statSync(copiedFile).size);
});

// ═════════════════════════════════════════════════════════════════════════
// ⑭ 资产面 · asset-surface-missing-merge（候选身份并入 + 候选行删除）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface-missing-merge：点合并候选 → 身份/路径/元数据并入 missing 行 → 候选行删除", async ({
  page,
}) => {
  const seed = await seedMissingAsset("merge", { withCandidate: true });
  if (seed.candidateId === undefined || seed.candidatePath === undefined) {
    throw new Error("merge seed did not produce a candidate");
  }

  // 种子：给两行各写一份 metadata（候选是 base、missing 是 override；同名键看覆盖方向）。
  const missingPatch = await httpJson("PATCH", `/api/assets/${seed.missingId}/metadata`, {
    patch: { shared: "missing", miss: "yes" },
  });
  expect(missingPatch.status).toBe(200);
  const candidatePatch = await httpJson(
    "PATCH",
    `/api/assets/${seed.candidateId}/metadata`,
    { patch: { shared: "candidate", cand: "yes" } },
  );
  expect(candidatePatch.status).toBe(200);

  await bootAssetsSurface(page);
  await selectAssetRow(page, seed.missingId);
  await expect(ui(page, "asset-surface-missing")).toBeVisible();
  await expect(ui(page, "asset-surface-missing-candidate")).toContainText(
    `已找到候选: ${seed.candidatePath}`,
  );
  await expect(ui(page, "asset-surface-missing-merge")).toBeVisible();
  await expect(ui(page, "asset-surface-missing-new-path")).toHaveCount(0);

  // hop 1+2：点「合并候选」→ `runMissingAction` → `client.mergeCandidate` → POST。
  const mergeRound = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === `/api/assets/${seed.missingId}/merge-candidate`,
  );
  await ui(page, "asset-surface-missing-merge").click();
  const response = await mergeRound;
  expect(response.status()).toBe(201);
  expect(response.request().postDataJSON()).toEqual({ candidateId: seed.candidateId });
  expect(await response.json()).toEqual({ ok: true });

  // hop 3+4：路由 → `merge_missing_candidate` → `merge_missing_with_candidate` 事务
  //          （依赖边改指 → metadata → 清引用 → 删候选 → 迁移身份 + 翻 active）。
  await expect(ui(page, "asset-surface-missing-status")).toHaveText("ok");
  let merged: AssetRow | undefined;
  await expect
    .poll(async () => {
      merged = await getAssetById(seed.missingId, true);
      return merged?.status === "active" && merged.path === seed.candidatePath;
    })
    .toBe(true);
  if (merged === undefined) throw new Error("merged row disappeared");
  expect(await getAssetById(seed.candidateId)).toBeUndefined();

  // 末跳 1：合并后的 metadata（候选为 base，missing 覆盖）逐键对。
  expect(merged.metadata?.shared).toBe("missing");
  expect(merged.metadata?.miss).toBe("yes");
  expect(merged.metadata?.cand).toBe("yes");

  // 末跳 2：直连 SQLite——missing 行接管候选路径，候选行在库里消失。
  const mergedDb = readAssetRowFromDb(seed.missingId);
  expect(mergedDb?.status).toBe("active");
  expect(mergedDb?.path).toBe(seed.candidatePath);
  expect(readAssetRowFromDb(seed.candidateId)).toBeUndefined();
  const dbMetadata = parseMetadata(mergedDb?.metadata);
  expect(dbMetadata.shared).toBe("missing");
  expect(dbMetadata.cand).toBe("yes");

  // 末跳 3：盘上文件仍在候选路径（合并只动库，不动文件）。
  expect(fs.existsSync(workspaceFile(seed.candidatePath))).toBe(true);
});

// ═════════════════════════════════════════════════════════════════════════
// ⑮ 资产面 · asset-surface-missing-remove（一点即删，无确认）
// ═════════════════════════════════════════════════════════════════════════

test("【入口·素材库】asset-surface-missing-remove：点移除记录 → POST remove-missing → SQLite 行硬删（无确认层）", async ({
  page,
}) => {
  const seed = await seedMissingAsset("remove", { withCandidate: false });
  expect(readAssetRowFromDb(seed.missingId), "missing row before remove").toBeDefined();

  await bootAssetsSurface(page);
  await selectAssetRow(page, seed.missingId);
  await expect(ui(page, "asset-surface-missing")).toBeVisible();
  await expect(ui(page, "asset-surface-missing-remove")).toBeVisible();

  // 「无确认层」也是一条要断言的行为：点下去不许弹任何 dialog。
  let dialogs = 0;
  page.on("dialog", async (dialog) => {
    dialogs += 1;
    await dialog.dismiss();
  });

  // hop 1+2：点「移除记录」→ `runMissingAction` → `client.removeMissing` → POST（不发体）。
  const removeRound = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      gatewayPath(response.url()) === `/api/assets/${seed.missingId}/remove-missing`,
  );
  await ui(page, "asset-surface-missing-remove").click();
  const response = await removeRound;
  expect(response.status()).toBe(201);
  expect(response.request().postData()).toBeNull();
  expect(await response.json()).toEqual({ ok: true });
  expect(dialogs).toBe(0);

  // hop 3+4（末跳）：SQLite `DELETE`——行从库与列表里都消失；盘上文件本来就不在。
  await expect(ui(page, "asset-surface-missing-status")).toHaveText("ok");
  await expect
    .poll(async () => (await getAssetById(seed.missingId)) === undefined)
    .toBe(true);
  await expect
    .poll(() => readAssetRowFromDb(seed.missingId) === undefined)
    .toBe(true);
  expect(fs.existsSync(workspaceFile(seed.missingPath))).toBe(false);
});

// ═════════════════════════════════════════════════════════════════════════
// U8 数据态矩阵：VoicePanel loading/error
// （empty/ready 由既有用例覆盖：音色空/错/ready `topbar-menus-gap.spec.ts`）
// ★ 2026-10-30 资产页 v3 后：音色不再是独立页签，改为「创作资产」区的类型 chip
//   `assets-creative-type-voices`；面板落在 `assets-creative-voices-layer`。
//   旧锚 `assets-tab-voices` 已退役，用例里保留 0 断言防止它悄悄回来。
//   ModelCatalog 两档随「模型目录」页签移除（P-140b）一并退役。
// ═════════════════════════════════════════════════════════════════════════

function delayGet(): (route: Route) => Promise<void> {
  return async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    await route.continue();
  };
}

test("【素材库·数据态】VoicePanel loading：voices 延迟 1.5s → 「正在加载音色…」上屏", async ({
  page,
}) => {
  await page.route("**/api/speech/voices", delayGet());
  await page.goto(`${BASE_URL}/#/assets`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("assets-tab-voices")).toHaveCount(0);
  await page.getByTestId("assets-section-creative").click();
  await expect(page.getByTestId("assets-creative-type-voices")).toBeVisible({
    timeout: 30_000,
  });
  await page.getByTestId("assets-creative-type-voices").click();
  await expect(ui(page, "assets-creative-voices-layer")).toBeVisible();
  await expect(ui(page, "voice-panel")).toBeVisible();
  await expect(
    page.getByText("音色加载中…", { exact: true }),
  ).toBeVisible();
});

test("【素材库·数据态】VoicePanel error：真离线切音色 chip → 错误 status 上屏", async ({
  page,
  context,
}) => {
  await page.goto(`${BASE_URL}/#/assets`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("assets-tab-voices")).toHaveCount(0);
  await page.getByTestId("assets-section-creative").click();
  await expect(page.getByTestId("assets-creative-type-voices")).toBeVisible({
    timeout: 30_000,
  });

  await context.setOffline(true);
  try {
    // 到过的类型才挂载（P-24）⇒ 断网后才点，面板在离线状态里首挂、首发失败。
    await page.getByTestId("assets-creative-type-voices").click();
    await expect(ui(page, "assets-creative-voices-layer")).toBeVisible();
    await expect(ui(page, "voice-panel")).toBeVisible();
    await expect(ui(page, "voice-library-status")).toBeVisible({
      timeout: 15_000,
    });
    await expect(ui(page, "voice-library-status")).toHaveAttribute(
      "role",
      "alert",
    );
  } finally {
    await context.setOffline(false);
  }
});
