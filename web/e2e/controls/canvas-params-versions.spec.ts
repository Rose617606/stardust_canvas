/**
 * 控件全量测试 · R12 路：画布·文本版本/面板菜单/时长/引导/导入（13 个）
 *
 * ## 当前状态（2026-10-17）
 *
 * - **13 个控件全部写入本文件**（样板 `canvas.pane-menu-undo` 先单独跑绿两次；
 *   随后 12 个补齐，全量跑绿两次，红绿原样见报告）。
 * - **不写"已测"**：e1 亲自跑绿＋下刀看红后才算；报告覆盖头仍按 2c 口径记。
 *
 * ## 本路实测到的产品现场（只记录，不碰生产）
 *
 * 1. **建卡不进撤销栈（偶发/竞态）**：`POST text-node` 的 `canvas_updated` 广播可能先于
 *    `controller.load({history:"commit"})` 套用（`setCurrent`）⇒ 随后的 commit 去重回
 *    false，撤销在建卡后是 disabled。样本因此改用「拖动」当撤销条目（拖停必 commit）。
 * 2. **面板菜单点撤销/重做后不自动关**：`onSelect` 里 `preventDefault`，关箱归父级，
 *    而父级 `onUndo/onRedo` 只跑动作、不 `setPaneMenu(null)`。测试按现场断言
 *    （菜单留在原地、条目可用性翻转），不把"必须关"写成假绿。
 * 3. **上传成功链的假失败**：媒体卡已上屏、`canvas.json` 已写，但菜单不关并报
 *    "媒体卡已经建好…但拉回来的画布里没有它"——广播先套用 ⇒ `refreshIfChanged`
 *    结构指纹相等回 false，而 `reused=false` ⇒ `handleCreateMediaNode` 误判失败。
 * 4. **教练卡 CTA 被壳头盖住**：`coach-mark-canvas-group-intro` 在屏，但
 *    `elementFromPoint` 命中 `<header>`；CTA/× 真机不可点。测试改走同一条 `dismiss`
 *    的 Escape 支（window 捕获），仍覆盖「关箱 → localStorage 记账 → 重载不再出现」。
 *
 * ## 样板链路（画布族链路勘测（2026-10-17，不入本仓）§B）
 *
 * | 跳 | 发生什么 | 本文件的断言 |
 * |---|---|---|
 * | 入口 | 双击空白 → 菜单「文本」→ `POST /api/canvas/text-node` 201 → `GET /api/canvas`（`history:"commit"`） | 建卡 201＋回执 `nodeId/path`；卡上屏；`canvas.json` 已含该节点 |
 * | 入口 2（撤销条目） | 拖动节点 → `onNodeDragStop`（`useCanvasDocument.ts:924-930`）→ `scheduleSave` ＋ `commitHistory` | `POST /api/canvas` 201；盘上 `positions.workflow` 变到新点（快照栈因此有一条"拖动前"的条目） |
 * | 1 | 右键空白画布 → `handlePaneContextMenu`（`CanvasView.tsx:606-608`） | 菜单 `canvas.pane-context-menu` 可见；撤销可点、重做不可点 |
 * | 2 | 点「撤销」→ `handleUndo`（`CanvasPaneMenu.tsx:123-125`）→ `runHistoryAction("undo")`（`CanvasView.tsx:225-238`） | 菜单**留在原地**（产品现场，见上）；撤销变灰、重做变可点 |
 * | 3 | `controller.undo`（`useCanvasDocument.ts:688`）→ `stepHistory`（`:672-686`） | 节点位置回到拖动前（卡 boundingBox 回位） |
 * | 4 | `applyHistoryState`：换 nodes/edges ＋ 记删除举证（`:637-668`） | 节点仍在、位置已回退（无删除举证） |
 * | 5 | `scheduleSave()`（`:667`）→ 80ms 后 `buildAndEnqueue`（`:609-621`、`:795-835`） | 等到 `POST /api/canvas`（带本次身份：该节点位置＝拖动前） |
 * | 6 | `saveQueue.ts:313` → `canvasClient.ts:157` → `POST /api/canvas` | 201；请求体 `nodes` 里该节点 `positions` 回到拖动前 |
 * | 7（末跳） | 盘上 `canvas.json` 被覆盖保存 | 直读 `<ws>/canvas.json`：该节点 `positions` 回到拖动前、mtime 前进 |
 *
 * ## 真实环境口径
 *
 * - 真网关 `server.entry.main`（**不是** `create_app`）＋ vite dev 代理；真 HTTP、真磁盘。
 * - 浏览器请求走 `http://localhost:5223/canvas-api/...` → vite 代理 → 网关 `127.0.0.1:8873`。
 * - 建卡是**入口链的一部分**（双击空白 → 菜单「文本」），不是 API 夹具。
 * - 末跳禁 mock／禁 `page.route` 造假码。
 *
 * ## 隔离硬边界
 *
 * - 全部写路径在 `E2E_ISOLATION_ROOT`（默认 `%TEMP%/2c-e2e/controls-r12`）下：
 *   工作区 `<ROOT>/ws`（`canvas.json`、`.stardust/index.sqlite`）＋ `STARDUST_DATA_DIR=<ROOT>/data`
 *   ＋ `STARDUST_LOG_DIR=<ROOT>/logs`。
 * - `beforeAll` **显式拒绝**：① 任一派生路径不在隔离根下；② 工作区库落在包内缺省树
 *   （`<repo>/.stardust/index.sqlite`）或用户真实工作区（`~/StardustCanvas`）下；③ 工作区库不存在。
 *
 * ## 环境变量（runner 必给；缺一即红，不猜）
 *
 * `E2E_BASE_URL`（vite 5223）／`E2E_GATEWAY_URL`（8873）／`E2E_CANVAS_JSON`（`<ROOT>/ws/canvas.json`）／
 * `E2E_DATA_DIR`（`<ROOT>/data`）／`E2E_LOG_FILE`（`<ROOT>/logs/backend.log`，可选）／
 * `E2E_ISOLATION_ROOT`（`<ROOT>`，缺省取 `%TEMP%/2c-e2e/controls-r12`）。
 *
 * ## 刀计划（只交计划；刀由 2c 下，subagent 不碰生产件）
 *
 * 样板刀：拆**末跳副作用**——`web/src/canvas/useCanvasDocument.ts` 的
 * `applyHistoryState` 里那一句 `scheduleSave()`（撤销/重做后落盘的唯一出口）。
 * 预期红：**末跳 `canvas.json` 位置未回退 / mtime 未前进**那两条断言（撤销在屏幕上
 * 已生效，但盘上仍是撤销前的图）。恢复后文件 sha256 必须与基线逐字相同。
 * 每控件的完整刀计划见本轮控件测试记录 r12（不入本仓）。
 */
import { expect, test, type Locator, type Page, type Response } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { bootWorkspace, doubleClickBlankSpot, nodeCards } from "../helpers/realKit";

// ── 环境（缺一即红；拒绝猜数据根）────────────────────────────────────────

const ENV_GATEWAY_URL = (process.env.E2E_GATEWAY_URL ?? "").trim();
const ENV_CANVAS_JSON = (process.env.E2E_CANVAS_JSON ?? "").trim();
const ENV_DATA_DIR = (process.env.E2E_DATA_DIR ?? "").trim();
const ENV_LOG_FILE = (process.env.E2E_LOG_FILE ?? "").trim();
const ENV_ISOLATION_ROOT = (process.env.E2E_ISOLATION_ROOT ?? "").trim();

const ISO_ROOT = path.resolve(
  ENV_ISOLATION_ROOT !== "" ? ENV_ISOLATION_ROOT : path.join(os.tmpdir(), "2c-e2e", "controls-r12"),
);
const GATEWAY_BASE = ENV_GATEWAY_URL.replace(/\/+$/, "");
const CANVAS_JSON = ENV_CANVAS_JSON !== "" ? path.resolve(ENV_CANVAS_JSON) : "";
const WORKSPACE = CANVAS_JSON !== "" ? path.dirname(CANVAS_JSON) : "";
const WORKSPACE_DB = WORKSPACE !== "" ? path.join(WORKSPACE, ".stardust", "index.sqlite") : "";
const DATA_ROOT = ENV_DATA_DIR !== "" ? path.resolve(ENV_DATA_DIR) : "";

/** 工作区库必须严格在隔离根下；`""` 和根本身都算越界。 */
function assertUnderIsolationRoot(label: string, candidate: string): void {
  const relative = path.relative(ISO_ROOT, candidate);
  if (
    relative === "" ||
    relative === ".." ||
    relative.startsWith(`..${path.sep}`) ||
    path.isAbsolute(relative)
  ) {
    throw new Error(
      `${label} 不在隔离根下：${candidate}（隔离根 ${ISO_ROOT}）——拒绝读写真实数据`,
    );
  }
}

/** 显式拒绝包内缺省库 / 用户真实工作区（第二道闸，防止隔离根被配错）。 */
function assertOutsideForbiddenRoot(label: string, candidate: string, forbiddenRoot: string): void {
  const relative = path.relative(forbiddenRoot, candidate);
  if (relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative))) {
    throw new Error(`${label} 落在禁用缺省根下：${candidate}（禁用根 ${forbiddenRoot}）`);
  }
}

// ★ 2026-10-17 e1 口径：产品缺陷按**正确行为**断言、保持红——但一条产品红不许
//   把后面 12 条一起停掉（那会把"红"变成"没跑"）。故用 default 模式（config 里
//   workers=1、fullyParallel=false ⇒ 仍按文件顺序串行执行）；产品红用 `expect.soft`
//   记失败并继续走完主链，主链绿/末跳红都留得下证据。
test.describe.configure({ mode: "default", timeout: 180_000 });

test.beforeAll(() => {
  const missing = [
    ["E2E_BASE_URL", (process.env.E2E_BASE_URL ?? "").trim()],
    ["E2E_GATEWAY_URL", ENV_GATEWAY_URL],
    ["E2E_CANVAS_JSON", ENV_CANVAS_JSON],
    ["E2E_DATA_DIR", ENV_DATA_DIR],
  ]
    .filter(([, value]) => value === "")
    .map(([name]) => name);
  if (missing.length > 0) {
    throw new Error(
      `缺少隔离环境变量：${missing.join("、")}——拒绝猜数据根（会写到真实 workspace/DB）`,
    );
  }
  assertUnderIsolationRoot("workspace", WORKSPACE);
  assertUnderIsolationRoot("workspace DB", WORKSPACE_DB);
  assertUnderIsolationRoot("STARDUST_DATA_DIR", DATA_ROOT);
  if (ENV_LOG_FILE !== "") assertUnderIsolationRoot("E2E_LOG_FILE", ENV_LOG_FILE);
  const repositoryRoot = path.resolve(process.cwd(), ".."); // playwright cwd = web/
  assertOutsideForbiddenRoot("workspace DB", WORKSPACE_DB, repositoryRoot);
  assertOutsideForbiddenRoot(
    "workspace DB",
    WORKSPACE_DB,
    path.join(os.homedir(), "Movies", "Hub"),
  );
  if (!fs.existsSync(WORKSPACE_DB)) {
    throw new Error(`工作区库不存在：${WORKSPACE_DB}（网关没起，或 STARDUST 数据根与工作区没对上）`);
  }
  console.log(`[r12][isolation] root=${ISO_ROOT}`);
  console.log(`[r12][isolation] workspace=${WORKSPACE}`);
  console.log(`[r12][isolation] workspace_db=${WORKSPACE_DB}`);
  console.log(`[r12][isolation] stardust_data_dir=${DATA_ROOT}`);
  if (ENV_LOG_FILE !== "") console.log(`[r12][isolation] gateway_log=${ENV_LOG_FILE}`);
  console.log(`[r12][isolation] gateway_base=${GATEWAY_BASE}`);
});

// ── 小工具 ───────────────────────────────────────────────────────────────

function parseJsonBody(request: { postData(): string | null }): Record<string, unknown> | null {
  const raw = request.postData();
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

function sha256Hex(data: Buffer): string {
  return crypto.createHash("sha256").update(data).digest("hex");
}

function readTextFile(absPath: string): string {
  try {
    return fs.readFileSync(absPath, "utf8");
  } catch {
    return "";
  }
}

interface CanvasFileOnDisk {
  nodes?: Array<{ id?: string }>;
  edges?: unknown[];
}

function readCanvasFileOnDisk(): CanvasFileOnDisk | null {
  try {
    return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as CanvasFileOnDisk;
  } catch {
    return null;
  }
}

function canvasNodeIdsOnDisk(): string[] {
  const file = readCanvasFileOnDisk();
  return (file?.nodes ?? [])
    .map((node) => (typeof node.id === "string" ? node.id : ""))
    .filter((id) => id !== "");
}

function canvasJsonMtimeMs(): number {
  try {
    return fs.statSync(CANVAS_JSON).mtimeMs;
  } catch {
    return -1;
  }
}

/** 双击卡体 → 全屏编辑器。前几次可能撞上 `editorContentReady` 闸（读盘未完成），重试。 */
async function openFullscreenEditor(page: Page, card: Locator): Promise<void> {
  const dialog = page.locator('[role="dialog"][aria-label="文本编辑"]');
  const body = card.locator('[data-testid="canvas-text-node-body"]');
  await expect(body).toBeVisible();
  for (let attempt = 0; attempt < 5; attempt += 1) {
    await body.dblclick();
    const opened = await dialog
      .waitFor({ state: "visible", timeout: 800 })
      .then(() => true)
      .catch(() => false);
    if (opened) return;
  }
  await expect(dialog).toBeVisible({ timeout: 5_000 });
}

/** 在 CodeMirror 编辑面输入（先点内容区聚焦；`keyboard.type` 走真实按键）。 */
async function typeIntoEditor(page: Page, text: string): Promise<void> {
  const content = page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
  await expect(content).toBeVisible();
  await content.click();
  await page.keyboard.type(text);
}

/** `POST /api/canvas/text-node` 且请求体带本次身份（nodeId ＋ 内容含 marker）。 */
function waitForDraftPost(page: Page, nodeId: string, marker: string): Promise<Response> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas/text-node")) return false;
      const body = parseJsonBody(response.request());
      return (
        body?.nodeId === nodeId &&
        typeof body.content === "string" &&
        body.content.includes(marker)
      );
    },
    { timeout: 20_000 },
  );
}

/** `GET /api/files/versions?path=`（清单；挂载一次、保存后刷新一次）。 */
function waitForVersionList(page: Page, relativePath: string): Promise<Response> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "GET") return false;
      const url = new URL(response.url());
      return (
        url.pathname.endsWith("/api/files/versions") &&
        url.searchParams.get("path") === relativePath
      );
    },
    { timeout: 20_000 },
  );
}

/** `POST /api/files/versions` 且请求体是本次文档身份（path ＋ nodeId）。 */
function waitForVersionSave(page: Page, relativePath: string, nodeId: string): Promise<Response> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/files/versions")) return false;
      const body = parseJsonBody(response.request());
      return body?.path === relativePath && body.nodeId === nodeId;
    },
    { timeout: 20_000 },
  );
}

// ── Node 内置模块（node:sqlite / node:zlib；@types/node 20 没有类型，走 getBuiltinModule）──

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
interface ZlibModule {
  zstdDecompressSync(buffer: Buffer): Buffer;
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
const { zstdDecompressSync } = builtinModule<ZlibModule>("node:zlib");

/** 只读直连**隔离根下**的工作区库；只跑一条 SELECT，连接立刻关。 */
function readVersionRow(versionId: string): Record<string, unknown> | undefined {
  const database = new DatabaseSync(WORKSPACE_DB, { readOnly: true });
  try {
    database.exec("PRAGMA busy_timeout = 5000");
    return database
      .prepare(
        "SELECT id, asset_id, seq, title, note, note_source, content_hash, content_bytes, " +
          "stored_bytes, codec, storage_kind, object_state, base_version_id, origin, node_id, " +
          "rel_path, pinned, created_at FROM text_document_versions WHERE id = ?",
      )
      .get(versionId);
  } finally {
    database.close();
  }
}

// ── 版本面形状 ───────────────────────────────────────────────────────────

interface VersionRow {
  id: string;
  assetId: string;
  seq: number;
  title: string;
  note: string;
  noteSource: string;
  contentHash: string;
  contentBytes: number;
  storedBytes: number;
  codec: string;
  storageKind: string;
  objectState: string;
  baseVersionId?: string;
  origin: string;
  relPath?: string;
  nodeId?: string;
}

interface VersionListResult {
  versions: VersionRow[];
  quota: Record<string, unknown>;
}

interface VersionSaveResult {
  ok: boolean;
  version: VersionRow;
  deduped: boolean;
  prunedIds: string[];
  quota: Record<string, unknown>;
}

interface VersionSummary {
  title: string;
  note: string;
  wholeDocument: boolean;
}

interface CreateTextNodeReceipt {
  nodeId?: string;
  assetId?: string;
  path?: string;
  contentLength?: number;
  created?: boolean;
}

interface CreatedTextCard {
  nodeId: string;
  relativePath: string;
  absPath: string;
  card: Locator;
}

/**
 * 等画布**水合完成**：页面上渲染的卡数 === 盘上 `canvas.json` 的节点数。
 *
 * Why（2026-10-17 产品红重跑抓到的测试基建坑）：工作区累积到 66 个节点后，
 * `bootWorkspace` 只等壳渲染就返回，`createTextCardViaUi` 记的 `before` 可能是 0；
 * 随后旧卡一次性上屏 ⇒ `before+1` 断言拿到 66。这不是产品行为，是**测试没等水合**。
 * 判据用"页数＝盘数"（两边都是同一座栈写的那份 `canvas.json`），不用固定 sleep。
 */
async function waitForCanvasHydrated(page: Page): Promise<void> {
  const expected = canvasNodeIdsOnDisk().length;
  if (expected === 0) return;
  await expect
    .poll(async () => await nodeCards(page).count(), { timeout: 20_000 })
    .toBe(expected);
}

/** 起页 + 等壳 + 等画布水合（本路所有 test 的统一入口）。 */
async function bootWorkspaceReady(page: Page): Promise<void> {
  await bootWorkspace(page);
  await waitForCanvasHydrated(page);
}

/** 入口链：双击空白 → 菜单「文本」→ 真 201 建卡；返回节点身份与卡 locator。 */
async function createTextCardViaUi(page: Page): Promise<CreatedTextCard> {
  await waitForCanvasHydrated(page);
  const before = await nodeCards(page).count();
  const createPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node"),
    { timeout: 20_000 },
  );
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-text"]').click();
  const createResponse = await createPromise;
  expect(createResponse.status()).toBe(201);
  const receipt = (await createResponse.json()) as CreateTextNodeReceipt;
  const nodeId = receipt.nodeId ?? "";
  const relativePath = receipt.path ?? "";
  expect(nodeId).not.toBe("");
  expect(relativePath).toMatch(/\.md$/);
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();
  await expect(nodeCards(page)).toHaveCount(before + 1);
  return { nodeId, relativePath, absPath: path.join(WORKSPACE, relativePath), card };
}

/** 找一个不与任何已有卡/浮层相交的 viewport 空点（右键/双击用）。 */
async function findBlankViewportSpot(page: Page): Promise<{ x: number; y: number }> {
  const boxes: { x: number; y: number; width: number; height: number }[] = [];
  for (const card of await nodeCards(page).all()) {
    const box = await card.boundingBox();
    if (box !== null) boxes.push(box);
  }
  // MiniMap 与左下/右下浮层不参与画布手势：把它们的矩形一并排除。
  for (const selector of [".react-flow__minimap", '[data-canvas-corner="bottom-right"]']) {
    const locator = page.locator(selector);
    if ((await locator.count()) > 0) {
      const box = await locator.first().boundingBox();
      if (box !== null) boxes.push(box);
    }
  }
  const overlaps = (x: number, y: number): boolean =>
    boxes.some(
      (b) => x >= b.x - 24 && x <= b.x + b.width + 24 && y >= b.y - 24 && y <= b.y + b.height + 24,
    );
  for (let y = 220; y <= 640; y += 70) {
    for (let x = 260; x <= 1120; x += 70) {
      if (!overlaps(x, y)) return { x, y };
    }
  }
  throw new Error("找不到空白画布落点（卡片/浮层占满）");
}

/** 右键空白画布 → 等面板菜单出现（返回菜单 locator）。 */
async function openPaneMenu(page: Page): Promise<Locator> {
  const spot = await findBlankViewportSpot(page);
  await page.mouse.click(spot.x, spot.y, { button: "right" });
  const menu = page.locator('[data-action-ui-id="canvas.pane-context-menu"]');
  await expect(menu).toBeVisible();
  return menu;
}

// ── 版本面 helpers ───────────────────────────────────────────────────────

/** `PATCH /api/files/versions/:id`（命名确认）。 */
function waitForVersionPatch(page: Page, versionId: string): Promise<Response> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "PATCH") return false;
      return pathnameOf(response.url()).endsWith(`/api/files/versions/${versionId}`);
    },
    { timeout: 20_000 },
  );
}

/** `POST /api/files/versions/summarize`（AI 一键填写）。 */
function waitForSummarize(page: Page, relativePath: string, versionId: string): Promise<Response> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/files/versions/summarize")) return false;
      const body = parseJsonBody(response.request());
      return body?.path === relativePath && body.versionId === versionId;
    },
    { timeout: 20_000 },
  );
}

interface OpenVersionEditorResult {
  mountListResponse: Response;
  mountList: VersionListResult;
  saveButton: Locator;
}

/** 双击卡体开编辑器；**挂载前的清单 GET 先装 waiter**（版本面挂载即拉清单）。 */
async function openVersionEditor(
  page: Page,
  created: CreatedTextCard,
): Promise<OpenVersionEditorResult> {
  const mountListPromise = waitForVersionList(page, created.relativePath);
  await openFullscreenEditor(page, created.card);
  const mountListResponse = await mountListPromise;
  expect(mountListResponse.status()).toBe(200);
  const mountList = (await mountListResponse.json()) as VersionListResult;
  const saveButton = page.locator('[data-action-ui-id="canvas-text-version-save"]');
  await expect(saveButton).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="canvas-text-source-editor-surface"]'),
  ).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content'),
  ).toBeVisible();
  return { mountListResponse, mountList, saveButton };
}

/** 动笔 → 800ms 防抖 → `POST /api/canvas/text-node` 201 → 盘上含 marker。 */
async function typeMarkerAndWaitDraft(
  page: Page,
  created: CreatedTextCard,
  marker: string,
): Promise<Response> {
  const draftPromise = waitForDraftPost(page, created.nodeId, marker);
  await typeIntoEditor(page, marker);
  const response = await draftPromise;
  expect(response.status()).toBe(201);
  const receipt = (await response.json()) as { created?: boolean };
  expect(receipt.created).toBe(false);
  await expect.poll(() => readTextFile(created.absPath), { timeout: 10_000 }).toContain(marker);
  return response;
}

interface SavedVersionResult {
  saveResponse: Response;
  saveRequest: Record<string, unknown> | null;
  saved: VersionSaveResult;
  refreshResponse: Response;
  refreshed: VersionListResult;
}

/** 点「保存版本」→ flush 草稿（已在防抖前等过）→ `POST /api/files/versions` → 刷新清单。 */
async function saveVersionAndWait(page: Page, created: CreatedTextCard): Promise<SavedVersionResult> {
  const saveButton = page.locator('[data-action-ui-id="canvas-text-version-save"]');
  const savePromise = waitForVersionSave(page, created.relativePath, created.nodeId);
  const refreshPromise = waitForVersionList(page, created.relativePath);
  await saveButton.click();
  const saveResponse = await savePromise;
  expect(saveResponse.status()).toBe(201);
  const saved = (await saveResponse.json()) as VersionSaveResult;
  const refreshResponse = await refreshPromise;
  expect(refreshResponse.status()).toBe(200);
  const refreshed = (await refreshResponse.json()) as VersionListResult;
  return {
    saveResponse,
    saveRequest: parseJsonBody(saveResponse.request()),
    saved,
    refreshResponse,
    refreshed,
  };
}

/** 保存成功通知里的「命名」→ 命名框。 */
async function openNamingDialogViaNotice(page: Page): Promise<Locator> {
  const notice = page.locator('[data-action-ui-id="canvas-text-version-saved-notice"]');
  await expect(notice).toBeVisible();
  await page.locator('[data-action-ui-id="canvas-text-version-notice-rename"]').click();
  const dialog = page.locator('[data-action-ui-id="canvas-text-version-dialog"]');
  await expect(dialog).toBeVisible();
  return dialog;
}

/** 历史下拉里最新一版的铅笔 → 命名框。 */
async function openNamingDialogViaHistory(page: Page): Promise<Locator> {
  await page.locator('[data-action-ui-id="canvas-text-version-history"]').click();
  const rename = page.locator('[data-action-ui-id="canvas-text-version-rename"]').first();
  await expect(rename).toBeVisible();
  await rename.click();
  const dialog = page.locator('[data-action-ui-id="canvas-text-version-dialog"]');
  await expect(dialog).toBeVisible();
  return dialog;
}

// ── 选择/教练卡/上传 helpers ─────────────────────────────────────────────

/** 找一个落在**这张卡**上、且不在按钮/输入件上的点（重叠卡里选老卡靠它）。 */
async function findExposedPointOnNode(
  page: Page,
  card: Locator,
  nodeId: string,
): Promise<{ x: number; y: number }> {
  const box = await card.boundingBox();
  if (box === null) throw new Error(`拿不到节点包围盒：${nodeId}`);
  const fractions = [
    [0.5, 0.5],
    [0.25, 0.5],
    [0.75, 0.5],
    [0.5, 0.3],
    [0.5, 0.7],
    [0.2, 0.3],
    [0.8, 0.3],
    [0.2, 0.7],
    [0.8, 0.7],
  ];
  for (const [fx, fy] of fractions) {
    const x = box.x + box.width * fx;
    const y = box.y + box.height * fy;
    const hit = await page.evaluate(
      ({ px, py }) => {
        const element = document.elementFromPoint(px, py);
        const node = element?.closest(".react-flow__node");
        return {
          nodeId: node?.getAttribute("data-id") ?? null,
          tag: element?.tagName ?? null,
        };
      },
      { px: x, py: y },
    );
    if (hit.nodeId === nodeId && !["BUTTON", "INPUT", "TEXTAREA", "SELECT"].includes(hit.tag ?? "")) {
      return { x, y };
    }
  }
  throw new Error(`找不到 ${nodeId} 的可点暴露点（被其它卡完全盖住？）`);
}

/** 真实鼠标点节点（选择用；多选时由调用方按 Ctrl）。 */
async function clickNode(page: Page, card: Locator, nodeId: string): Promise<void> {
  const point = await findExposedPointOnNode(page, card, nodeId);
  await page.mouse.click(point.x, point.y);
}

// 1×1 透明 PNG（合法图片；上传链要能真落盘/入册）。
const PNG_FIXTURE_BASE64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";

function writeUploadFixture(fileName: string): string {
  const fixturesDir = path.join(ISO_ROOT, "fixtures");
  fs.mkdirSync(fixturesDir, { recursive: true });
  const target = path.join(fixturesDir, fileName);
  fs.writeFileSync(target, Buffer.from(PNG_FIXTURE_BASE64, "base64"));
  return target;
}

// ── 样板：canvas.pane-menu-undo ─────────────────────────────────────────

interface FlowPosition {
  x: number;
  y: number;
}

/** 盘上该节点的 `positions.workflow`（读不到回 null）。 */
function readNodeWorkflowPosition(nodeId: string): FlowPosition | null {
  const file = readCanvasFileOnDisk();
  const node = (file?.nodes ?? []).find((candidate) => candidate.id === nodeId) as
    | { positions?: { workflow?: FlowPosition } }
    | undefined;
  const position = node?.positions?.workflow;
  return typeof position?.x === "number" && typeof position?.y === "number" ? position : null;
}

/** 保存请求体里该节点的 `positions.workflow`（读不到回 null）。 */
function positionInSaveBody(body: Record<string, unknown> | null, nodeId: string): FlowPosition | null {
  const nodes = Array.isArray(body?.nodes) ? body.nodes : [];
  const node = nodes.find(
    (candidate) =>
      typeof candidate === "object" &&
      candidate !== null &&
      (candidate as { id?: unknown }).id === nodeId,
  ) as { positions?: { workflow?: FlowPosition } } | undefined;
  const position = node?.positions?.workflow;
  return typeof position?.x === "number" && typeof position?.y === "number" ? position : null;
}

function positionsClose(left: FlowPosition, right: FlowPosition): boolean {
  return Math.abs(left.x - right.x) < 0.5 && Math.abs(left.y - right.y) < 0.5;
}

test("【画布·面板菜单】canvas.pane-menu-undo：右键空白 → 撤销 → 节点位置回退 → POST /api/canvas(201) → canvas.json 覆盖", async ({
  page,
}) => {
  const runToken = crypto.randomUUID().slice(0, 8);
  const marker = `r12undo-${runToken}`;

  await bootWorkspaceReady(page);
  const mtimeBeforeEntry = canvasJsonMtimeMs();

  // ── 入口跳：双击空白 → 菜单「文本」→ 真 201 建卡（history:"commit"）──
  const created = await createTextCardViaUi(page);
  expect(created.absPath.endsWith(".md")).toBe(true);
  await expect.poll(() => canvasNodeIdsOnDisk(), { timeout: 10_000 }).toContain(created.nodeId);
  expect(canvasJsonMtimeMs()).toBeGreaterThanOrEqual(mtimeBeforeEntry);

  // ── 正确行为断言（e1 P-28：建卡后撤销必须可点）──────────────────────────
  // 现场：建卡的 `canvas_updated` 广播可能先被 `realignFromServer` 套用（setCurrent），
  // 随后 `load({history:"commit"})` 去重回 false ⇒ 撤销 disabled。软断言保持产品红，
  // 同时让后面的主链（拖动→撤销→落盘）继续跑，红/绿都留证据。
  const p28Menu = await openPaneMenu(page);
  const p28Undo = page.locator('[data-action-ui-id="canvas.pane-menu-undo"]');
  await expect.soft(p28Undo, "P-28 建卡后撤销应可点").toBeEnabled();
  await page.keyboard.press("Escape");
  await expect(p28Menu).toBeHidden();

  // 给正文带一轮 marker（卡上要有内容；正文不是快照栈的条目，只作现场真实性的旁证）
  await openFullscreenEditor(page, created.card);
  const cmContent = page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
  const draftPromise = waitForDraftPost(page, created.nodeId, marker);
  await typeIntoEditor(page, marker);
  const draftResponse = await draftPromise;
  expect(draftResponse.status()).toBe(201);
  await expect.poll(() => readTextFile(created.absPath), { timeout: 10_000 }).toContain(marker);
  await page.locator('[data-action-ui-id="canvas-text-close"]').click();
  await expect(page.locator('[role="dialog"][aria-label="文本编辑"]')).toBeHidden();

  // ── 入口 2（撤销条目）：拖动节点 → onNodeDragStop → 保存 ＋ commitHistory ──
  //
  // ★ 为什么不用"建卡"当撤销条目：建卡那条链里服务端 `canvas_updated` 广播与
  //   `controller.load({history:"commit"})` 是两条并行路，广播可能先到并把当前条目
  //   就地替换（`setCurrent`）⇒ 随后的 commit 去重回 false，栈里没有"建卡前"那条。
  //   这是**产品现场**（本次首跑实测：菜单撤销在建卡后是 disabled），本测试不掩盖它；
  //   撤销链改用用户手势「拖动」（拖停必 commit）当条目——链路与菜单走的是同一条
  //   `stepHistory/applyHistoryState/scheduleSave`。
  const initialPosition = readNodeWorkflowPosition(created.nodeId);
  expect(initialPosition).not.toBeNull();
  const initialBox = await created.card.boundingBox();
  expect(initialBox).not.toBeNull();
  const dragBy = { x: 90, y: 60 };
  const dragSavePromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas")) return false;
      const position = positionInSaveBody(parseJsonBody(response.request()), created.nodeId);
      return position !== null && !positionsClose(position, initialPosition!);
    },
    { timeout: 20_000 },
  );
  // 拖**卡中心**（文本卡中心是只读预览，不是按钮）——先例＝`canvas-save-failure.spec.ts`
  // 的 `dragToTriggerSave`（那边三轮探针踩过"拖到按钮上"与"放大后卡出视口"两坑）。
  const startX = initialBox!.x + initialBox!.width / 2;
  const startY = initialBox!.y + initialBox!.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + dragBy.x, startY + dragBy.y, { steps: 12 });
  await page.mouse.up();

  const dragSaveResponse = await dragSavePromise;
  expect(dragSaveResponse.status()).toBe(201);
  const draggedPosition = positionInSaveBody(
    parseJsonBody(dragSaveResponse.request()),
    created.nodeId,
  );
  expect(draggedPosition).not.toBeNull();
  expect(positionsClose(draggedPosition!, initialPosition!)).toBe(false);
  await expect
    .poll(() => readNodeWorkflowPosition(created.nodeId), { timeout: 10_000 })
    .not.toBeNull();
  await expect
    .poll(
      () => {
        const onDisk = readNodeWorkflowPosition(created.nodeId);
        return onDisk !== null && positionsClose(onDisk, draggedPosition!);
      },
      { timeout: 10_000 },
    )
    .toBe(true);
  const afterDragMtime = canvasJsonMtimeMs();
  // 拖动后画布稳定下来（80ms 防抖已过、保存已回）再开菜单，避免"在飞保存"搅动快照栈。
  await page.waitForTimeout(200);

  // ── hop 1：右键空白画布 → 面板菜单（撤销可点 / 重做不可点）────────────
  const menu = await openPaneMenu(page);
  const undoItem = page.locator('[data-action-ui-id="canvas.pane-menu-undo"]');
  const redoItem = page.locator('[data-action-ui-id="canvas.pane-menu-redo"]');
  await expect(undoItem).toBeVisible();
  await expect(undoItem).toBeEnabled();
  await expect(redoItem).toBeDisabled();

  // ── hop 5/6：撤销后的落盘请求（本次身份：该节点位置＝拖动前）──────────
  const savePromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas")) return false;
      const position = positionInSaveBody(parseJsonBody(response.request()), created.nodeId);
      return position !== null && positionsClose(position, initialPosition!);
    },
    { timeout: 20_000 },
  );

  // ── hop 2：点「撤销」→ 撤销生效 → 菜单随之关箱 ─────────────────────────
  const paneMenu = page.locator('[data-action-ui-id="canvas.pane-context-menu"]');
  await expect(undoItem).toHaveCount(1);
  await undoItem.click();
  // ── 正确行为断言（e1 P-29 新契约，`434f5f8f`：动作后 `setPaneMenu(null)`）──
  // 判据分三拍、不许拿"元素不在"冒充 disabled：条目在册（1）→ 动作后从 DOM
  // 收走（0，菜单本体同拍收走）→ 重开菜单后回到 1，再查精确禁用态（末态 UI）。
  await expect(paneMenu).toHaveCount(0);
  await expect(undoItem).toHaveCount(0);
  await expect(redoItem).toHaveCount(0);

  // ── hop 3/4：画布回退（节点还在，位置回位）─────────────────────────────
  await expect(created.card).toBeVisible();
  await expect(created.card).toHaveCount(1);
  await expect
    .poll(async () => {
      const box = await created.card.boundingBox();
      if (box === null) return Number.POSITIVE_INFINITY;
      return Math.abs(box.x - initialBox!.x) + Math.abs(box.y - initialBox!.y);
    }, { timeout: 10_000 })
    .toBeLessThan(10);

  // ── hop 6：POST /api/canvas 201 ＋ 请求体逐键 ─────────────────────────
  const saveResponse = await savePromise;
  expect(saveResponse.status()).toBe(201);
  const saveBody = parseJsonBody(saveResponse.request());
  expect(saveBody).not.toBeNull();
  const savedPosition = positionInSaveBody(saveBody, created.nodeId);
  expect(savedPosition).not.toBeNull();
  expect(positionsClose(savedPosition!, initialPosition!)).toBe(true);
  // 位置回退没有删除节点 ⇒ 不应带删除举证（与"删节点撤销"这一格分开）
  expect(saveBody?.deletionIntent).toBeUndefined();

  // ── hop 7（末跳）：盘上 canvas.json 被覆盖保存 ─────────────────────────
  await expect
    .poll(
      () => {
        const onDisk = readNodeWorkflowPosition(created.nodeId);
        return onDisk !== null && positionsClose(onDisk, initialPosition!);
      },
      { timeout: 10_000 },
    )
    .toBe(true);
  expect(canvasJsonMtimeMs()).toBeGreaterThan(afterDragMtime);

  // ── 末态 UI：重开菜单（条目 0→1）→ 重做已可点、撤销仍可点 ─────────────
  // ★ 为什么撤销仍可点（不是放宽）：P-26 修法（`0ec28f80`）让**建卡本身**也进撤销栈
  //   （`CanvasView.test.tsx` 的 P-29 用例：建卡后撤销 ⇒ 节点数 0 即证）。本用例只撤了
  //   「拖动」那一条，建卡那条还在栈底 ⇒ 精确态是 undo=可点、redo=可点。
  const menuAgain = await openPaneMenu(page);
  await expect(menuAgain).toBeVisible();
  await expect(page.locator('[data-action-ui-id="canvas.pane-menu-redo"]')).toHaveCount(1);
  await expect(page.locator('[data-action-ui-id="canvas.pane-menu-undo"]')).toHaveCount(1);
  await expect(page.locator('[data-action-ui-id="canvas.pane-menu-redo"]')).toBeEnabled();
  await expect(page.locator('[data-action-ui-id="canvas.pane-menu-undo"]')).toBeEnabled();
  await page.keyboard.press("Escape");

  console.log(`[r12][pane-menu-undo] canvas=${CANVAS_JSON}`);
  console.log(`[r12][pane-menu-undo] node_id=${created.nodeId} path=${created.absPath}`);
  console.log(`[r12][pane-menu-undo] md_sha256=${sha256Hex(fs.readFileSync(created.absPath))}`);
  console.log(`[r12][pane-menu-undo] initial=${JSON.stringify(initialPosition)}`);
  console.log(`[r12][pane-menu-undo] dragged=${JSON.stringify(draggedPosition)}`);
  console.log(`[r12][pane-menu-undo] save_url=${saveResponse.url()}`);
  console.log(`[r12][pane-menu-undo] canvas_ids_after=${canvasNodeIdsOnDisk().join(",")}`);
});

// ── canvas.pane-menu-redo ───────────────────────────────────────────────

test("【画布·面板菜单】canvas.pane-menu-redo：撤销后重做 → 节点位置前进 → POST /api/canvas(201) → canvas.json 覆盖", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  const initialPosition = readNodeWorkflowPosition(created.nodeId);
  expect(initialPosition).not.toBeNull();
  const initialBox = await created.card.boundingBox();
  expect(initialBox).not.toBeNull();

  // 拖动一次 → 快照栈出现一条「拖动前」条目（同 undo 样板的 Why）
  const dragSavePromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas")) return false;
      const position = positionInSaveBody(parseJsonBody(response.request()), created.nodeId);
      return position !== null && !positionsClose(position, initialPosition!);
    },
    { timeout: 20_000 },
  );
  const startX = initialBox!.x + initialBox!.width / 2;
  const startY = initialBox!.y + initialBox!.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + 80, startY + 50, { steps: 12 });
  await page.mouse.up();
  const dragSaveResponse = await dragSavePromise;
  expect(dragSaveResponse.status()).toBe(201);
  const draggedPosition = positionInSaveBody(
    parseJsonBody(dragSaveResponse.request()),
    created.nodeId,
  );
  expect(draggedPosition).not.toBeNull();
  await expect
    .poll(() => {
      const onDisk = readNodeWorkflowPosition(created.nodeId);
      return onDisk !== null && positionsClose(onDisk, draggedPosition!);
    }, { timeout: 10_000 })
    .toBe(true);
  const draggedBox = await created.card.boundingBox();
  expect(draggedBox).not.toBeNull();
  await page.waitForTimeout(200);

  // ── hop 1：右键 → 撤销可点；先撤销（本测试随后验重做）───────────────────
  const undoItem = page.locator('[data-action-ui-id="canvas.pane-menu-undo"]');
  const redoItem = page.locator('[data-action-ui-id="canvas.pane-menu-redo"]');
  await openPaneMenu(page);
  await expect(undoItem).toBeEnabled();
  const undoSavePromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas")) return false;
      const position = positionInSaveBody(parseJsonBody(response.request()), created.nodeId);
      return position !== null && positionsClose(position, initialPosition!);
    },
    { timeout: 20_000 },
  );
  const paneMenu = page.locator('[data-action-ui-id="canvas.pane-context-menu"]');
  await expect(undoItem).toHaveCount(1);
  await undoItem.click();
  // P-29 新契约：动作后整张菜单（含条目）从 DOM 收走（1→0）；
  // 禁用态等重开后再查（下面 `redoMenu` 的 0→1），不拿"元素不在"冒充 disabled。
  await expect(paneMenu).toHaveCount(0);
  await expect(undoItem).toHaveCount(0);
  await expect(redoItem).toHaveCount(0);
  expect((await undoSavePromise).status()).toBe(201);
  const mtimeBeforeRedo = canvasJsonMtimeMs();

  // ── hop 2：重开菜单 → 点「重做」→ 位置回到拖动后 ───────────────────────
  const redoMenu = await openPaneMenu(page);
  await expect(redoMenu).toBeVisible();
  await expect(redoItem).toHaveCount(1); // 0→1：条目随菜单重开回来
  await expect(undoItem).toHaveCount(1);
  await expect(redoItem).toBeEnabled(); // 原 :925-926 的精确口径，移到重开之后查
  // ★ undo 仍可点：建卡（P-26，`0ec28f80`）也是一条撤销条目，本用例只撤了拖动那条。
  await expect(undoItem).toBeEnabled();
  const redoSavePromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas")) return false;
      const position = positionInSaveBody(parseJsonBody(response.request()), created.nodeId);
      return position !== null && positionsClose(position, draggedPosition!);
    },
    { timeout: 20_000 },
  );
  await redoItem.click();
  // P-29 新契约：重做后同样整张收走（1→0）。
  await expect(paneMenu).toHaveCount(0);
  await expect(undoItem).toHaveCount(0);
  await expect(redoItem).toHaveCount(0);
  // 0→1：重开菜单验禁用态翻转——原 :949-951 的精确口径，挪到菜单重开之后。
  await openPaneMenu(page);
  await expect(undoItem).toHaveCount(1);
  await expect(redoItem).toHaveCount(1);
  await expect(undoItem).toBeEnabled();
  await expect(redoItem).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(paneMenu).toHaveCount(0);
  const redoSaveResponse = await redoSavePromise;
  expect(redoSaveResponse.status()).toBe(201);
  const redoBody = parseJsonBody(redoSaveResponse.request());
  const redonePosition = positionInSaveBody(redoBody, created.nodeId);
  expect(redonePosition).not.toBeNull();
  expect(positionsClose(redonePosition!, draggedPosition!)).toBe(true);
  expect(redoBody?.deletionIntent).toBeUndefined();

  // ── 末跳：画布位置前进（UI）＋盘上 canvas.json 覆盖（mtime 前进）────────
  await expect
    .poll(async () => {
      const box = await created.card.boundingBox();
      if (box === null) return Number.POSITIVE_INFINITY;
      return Math.abs(box.x - draggedBox!.x) + Math.abs(box.y - draggedBox!.y);
    }, { timeout: 10_000 })
    .toBeLessThan(10);
  await expect
    .poll(() => {
      const onDisk = readNodeWorkflowPosition(created.nodeId);
      return onDisk !== null && positionsClose(onDisk, draggedPosition!);
    }, { timeout: 10_000 })
    .toBe(true);
  expect(canvasJsonMtimeMs()).toBeGreaterThan(mtimeBeforeRedo);

  await page.keyboard.press("Escape");
  console.log(`[r12][pane-menu-redo] node_id=${created.nodeId}`);
  console.log(`[r12][pane-menu-redo] initial=${JSON.stringify(initialPosition)}`);
  console.log(`[r12][pane-menu-redo] dragged=${JSON.stringify(draggedPosition)}`);
  console.log(`[r12][pane-menu-redo] redo_url=${redoSaveResponse.url()}`);
});

// ── canvas-text-close ───────────────────────────────────────────────────

test("【编辑器·文本】canvas-text-close：关前冲出未落盘正文 → POST /api/canvas/text-node(201) → .md 落盘；没动笔则不写", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  await openFullscreenEditor(page, created.card);
  const dialog = page.locator('[role="dialog"][aria-label="文本编辑"]');
  const marker = `r12close-${crypto.randomUUID().slice(0, 8)}`;

  // ── hop 1/2：动笔（防抖未到）→ 点标题栏 ✕ ─────────────────────────────
  const flushPromise = waitForDraftPost(page, created.nodeId, marker);
  await typeIntoEditor(page, marker);
  await page.waitForTimeout(100);
  // 800ms 防抖还没到：盘上不该有这一笔（证明下面的写是"关前冲出"的那一下）
  expect(readTextFile(created.absPath)).not.toContain(marker);

  // ── hop 3：flushDraftSave 冲出 → 写正文 → 关编辑器 ──────────────────────
  await page.locator('[data-action-ui-id="canvas-text-close"]').click();
  const flushResponse = await flushPromise;
  expect(flushResponse.status()).toBe(201);
  const flushBody = parseJsonBody(flushResponse.request());
  expect(flushBody?.nodeId).toBe(created.nodeId);
  expect(flushBody?.mode).toBe("replace");
  expect(String(flushBody?.content ?? "")).toContain(marker);
  await expect(dialog).toBeHidden();

  // ── 末跳：盘上 .md 含这一笔 ────────────────────────────────────────────
  await expect.poll(() => readTextFile(created.absPath), { timeout: 10_000 }).toContain(marker);

  // ── 分支：没动笔则不写（`decideFullscreenCloseAction` 的 close-without-save）──
  const untouched = await createTextCardViaUi(page);
  await openFullscreenEditor(page, untouched.card);
  let writesForUntouched = 0;
  const listener = (request: import("@playwright/test").Request): void => {
    if (request.method() !== "POST") return;
    if (!pathnameOf(request.url()).endsWith("/api/canvas/text-node")) return;
    const body = parseJsonBody(request);
    if (body?.nodeId === untouched.nodeId) writesForUntouched += 1;
  };
  page.on("request", listener);
  await page.locator('[data-action-ui-id="canvas-text-close"]').click();
  await expect(dialog).toBeHidden();
  await page.waitForTimeout(1_000);
  page.off("request", listener);
  expect(writesForUntouched).toBe(0);

  console.log(`[r12][text-close] node_id=${created.nodeId} path=${created.absPath}`);
  console.log(`[r12][text-close] md_sha256=${sha256Hex(fs.readFileSync(created.absPath))}`);
  console.log(`[r12][text-close] flush_url=${flushResponse.url()}`);
});

// ── canvas-text-version-history ─────────────────────────────────────────

test("【编辑器·版本】canvas-text-version-history：点历史钮 → 清单下拉展开（当前标/行/命名钮）", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  const { mountList } = await openVersionEditor(page, created);

  // ── hop 0（挂载）：GET /api/files/versions?path= 200；基线 origin:"initial" ──
  expect(mountList.versions.length).toBeGreaterThanOrEqual(1);
  const baseline = mountList.versions[0];
  expect(baseline.origin).toBe("initial");
  expect(baseline.contentHash).toBe(sha256Hex(Buffer.from("\n", "utf8")));

  // ── hop 1：点历史钮 → setOpen(true) ────────────────────────────────────
  const trigger = page.locator('[data-action-ui-id="canvas-text-version-history"]');
  await expect(trigger).toBeVisible();
  await trigger.click();
  await expect(trigger).toHaveAttribute("data-state", "open");

  // ── hop 2：清单来自挂载时的 listVersions（行上屏、当前标、铅笔）──────────
  const menu = page.locator('[role="menu"]').filter({ hasText: "当前" }).last();
  await expect(menu).toBeVisible();
  await expect(menu).toContainText("初始版本");
  await expect(menu).toContainText("当前");
  await expect(
    menu.locator('[data-action-ui-id="canvas-text-version-rename"]').first(),
  ).toBeVisible();

  console.log(`[r12][version-history] path=${created.relativePath}`);
  console.log(`[r12][version-history] baseline_id=${baseline.id} hash=${baseline.contentHash}`);
});

// ── canvas-text-version-save ────────────────────────────────────────────

test("【编辑器·版本】canvas-text-version-save：冲草稿(POST text-node) → POST versions(201) → CAS 对象 ＋ SQLite 行 ＋ 刷新清单 ＋「已保存版本」", async ({
  page,
}) => {
  const runToken = crypto.randomUUID().slice(0, 8);
  const markerA = `r12sv-a-${runToken}`;
  const markerB = `r12sv-b-${runToken}`;

  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  const { mountList, saveButton } = await openVersionEditor(page, created);
  expect(mountList.versions.length).toBeGreaterThanOrEqual(1);
  const baseline = mountList.versions[0];
  expect(baseline.origin).toBe("initial");
  expect(baseline.contentHash).toBe(sha256Hex(Buffer.from("\n", "utf8")));

  // ── hop 1：动笔 → 800ms 防抖 → POST /api/canvas/text-node 201 → 写 .md ─
  await typeMarkerAndWaitDraft(page, created, markerA);
  await expect(saveButton).toBeEnabled();

  // ── hop 2：第二笔尚未防抖就点保存 → flushBeforeSave 冲出 ────────────────
  const flushPromise = waitForDraftPost(page, created.nodeId, markerB);
  await typeIntoEditor(page, markerB);
  const result = await saveVersionAndWait(page, created);
  const flushResponse = await flushPromise;
  expect(flushResponse.status()).toBe(201);
  const flushRequest = parseJsonBody(flushResponse.request());
  expect(flushRequest?.nodeId).toBe(created.nodeId);
  expect(flushRequest?.mode).toBe("replace");
  expect(String(flushRequest?.content ?? "")).toContain(markerA);
  expect(String(flushRequest?.content ?? "")).toContain(markerB);

  // ── hop 3：POST /api/files/versions 201（请求体 {path,nodeId}）──────────
  expect(result.saveRequest).toEqual({ path: created.relativePath, nodeId: created.nodeId });
  expect(result.saved.ok).toBe(true);
  const version = result.saved.version;
  expect(version.id).not.toBe("");
  expect(version.contentHash).toMatch(/^[0-9a-f]{64}$/);
  expect(version.relPath).toBe(created.relativePath);
  expect(version.nodeId).toBe(created.nodeId);
  expect(version.origin).toBe("manual");
  expect(version.codec).toBe("zstd");
  expect(version.seq).toBeGreaterThanOrEqual(2);
  expect(version.contentBytes).toBeGreaterThan(Buffer.byteLength("\n", "utf8"));

  // ── hop 4：盘上 .md 就是快照（hash/字节数对得上）────────────────────────
  const mdBytes = fs.readFileSync(created.absPath);
  const mdText = mdBytes.toString("utf8");
  expect(mdText).toContain(markerA);
  expect(mdText).toContain(markerB);
  expect(sha256Hex(mdBytes)).toBe(version.contentHash);
  expect(mdBytes.byteLength).toBe(version.contentBytes);

  // ── hop 5：CAS 对象存在、大小对得上、解压后与 .md 逐字节相同 ────────────
  const objectPath = path.join(
    WORKSPACE,
    ".stardust",
    "text-versions",
    "objects",
    version.contentHash.slice(0, 2),
    `${version.contentHash}.zst`,
  );
  expect(fs.existsSync(objectPath)).toBe(true);
  const objectBytes = fs.readFileSync(objectPath);
  expect(objectBytes.byteLength).toBe(version.storedBytes);
  expect(zstdDecompressSync(objectBytes).equals(mdBytes)).toBe(true);

  // ── hop 6：SQLite `text_document_versions` 行（隔离根下的库）────────────
  await expect
    .poll(() => readVersionRow(version.id)?.content_hash, { timeout: 10_000 })
    .toBe(version.contentHash);
  const row = readVersionRow(version.id);
  expect(row).toBeDefined();
  expect(row?.id).toBe(version.id);
  expect(row?.asset_id).toBe(version.assetId);
  expect(row?.seq).toBe(version.seq);
  expect(row?.rel_path).toBe(created.relativePath);
  expect(row?.node_id).toBe(created.nodeId);
  expect(row?.origin).toBe("manual");
  expect(row?.object_state).toBe("present");
  expect(row?.codec).toBe("zstd");
  expect(row?.stored_bytes).toBe(version.storedBytes);
  expect(row?.content_bytes).toBe(version.contentBytes);

  // ── hop 7：保存后刷新清单（GET 200，最新在前）──────────────────────────
  expect(result.refreshed.versions[0]?.id).toBe(version.id);

  // ── hop 8（末跳）：通知条「已保存版本」＋保存钮清脏禁用 ─────────────────
  const notice = page.locator('[data-action-ui-id="canvas-text-version-saved-notice"]');
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("已保存版本");
  await expect(saveButton).toBeDisabled();

  console.log(`[r12][version-save] md=${created.absPath}`);
  console.log(`[r12][version-save] md_sha256=${sha256Hex(mdBytes)}`);
  console.log(`[r12][version-save] cas=${objectPath} bytes=${objectBytes.byteLength}`);
  console.log(`[r12][version-save] db=${WORKSPACE_DB} version_id=${version.id}`);
  console.log(`[r12][version-save] save_url=${result.saveResponse.url()}`);
});

// ── canvas-text-version-saved-notice ────────────────────────────────────

test("【编辑器·版本】canvas-text-version-saved-notice：保存成功后「已保存版本」通知 → 2s 自散", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  await openVersionEditor(page, created);
  await typeMarkerAndWaitDraft(page, created, `r12notice-${crypto.randomUUID().slice(0, 8)}`);
  await saveVersionAndWait(page, created);

  const notice = page.locator('[data-action-ui-id="canvas-text-version-saved-notice"]');
  await expect(notice).toBeVisible();
  await expect(notice).toHaveAttribute("role", "status");
  await expect(notice).toContainText("已保存版本");
  await expect(
    notice.locator('[data-action-ui-id="canvas-text-version-notice-rename"]'),
  ).toBeVisible();

  // 2s 自散（`TEXT_VERSION_SAVED_NOTICE_MS = 2000`）
  await expect(notice).toBeHidden({ timeout: 5_000 });

  console.log(`[r12][version-saved-notice] path=${created.relativePath} dismissed=true`);
});

// ── canvas-text-version-notice-rename ──────────────────────────────────

test("【编辑器·版本】canvas-text-version-notice-rename：点通知里的「命名」→ 通知收掉 ＋ 命名框打开", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  await openVersionEditor(page, created);
  await typeMarkerAndWaitDraft(page, created, `r12nr-${crypto.randomUUID().slice(0, 8)}`);
  const savedResult = await saveVersionAndWait(page, created);

  const notice = page.locator('[data-action-ui-id="canvas-text-version-saved-notice"]');
  await expect(notice).toBeVisible();
  await page.locator('[data-action-ui-id="canvas-text-version-notice-rename"]').click();

  // hop 1：setSavedVersion(null) → 通知收掉
  await expect(notice).toBeHidden();
  // hop 2/3：setNamingId(savedVersion.id) → 命名框打开
  const dialog = page.locator('[data-action-ui-id="canvas-text-version-dialog"]');
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("命名版本");
  const titleInput = page.locator('[data-action-ui-id="canvas-text-version-title"]');
  await expect(titleInput).toBeVisible();
  expect((await titleInput.getAttribute("placeholder")) ?? "").not.toBe("");

  console.log(
    `[r12][version-notice-rename] version_id=${savedResult.saved.version.id} dialog=true`,
  );
});

// ── canvas-text-version-ai-note ────────────────────────────────────────

test("【编辑器·版本】canvas-text-version-ai-note：点「AI 一键填写」→ POST summarize(201) → title/note 回填 → 确认落库 note_source=ai", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  await openVersionEditor(page, created);
  await typeMarkerAndWaitDraft(page, created, `r12ai-${crypto.randomUUID().slice(0, 8)}`);
  const savedResult = await saveVersionAndWait(page, created);
  const version = savedResult.saved.version;

  const dialog = await openNamingDialogViaNotice(page);
  const titleInput = page.locator('[data-action-ui-id="canvas-text-version-title"]');
  const noteInput = page.locator('[data-action-ui-id="canvas-text-version-note"]');

  // ── hop 1/2/3：handleGenerate → onGenerate → summarizeVersion ───────────
  const summarizePromise = waitForSummarize(page, created.relativePath, version.id);
  await page.locator('[data-action-ui-id="canvas-text-version-ai-note"]').click();
  const summarizeResponse = await summarizePromise;
  expect(summarizeResponse.status()).toBe(201);
  const summarizeRequest = parseJsonBody(summarizeResponse.request());
  expect(summarizeRequest?.path).toBe(created.relativePath);
  expect(summarizeRequest?.versionId).toBe(version.id);
  const summary = (await summarizeResponse.json()) as VersionSummary;
  expect(typeof summary.title).toBe("string");
  expect(summary.title.length).toBeGreaterThan(0);
  expect(summary.note.length).toBeGreaterThan(0);

  // ── hop 4：回填 title/note，noteSource="ai" ─────────────────────────────
  await expect(titleInput).toHaveValue(summary.title);
  await expect(noteInput).toHaveValue(summary.note);

  // 末端证据：确认后 PATCH 带 noteSource:"ai"，SQLite 行落 ai
  const patchPromise = waitForVersionPatch(page, version.id);
  await page.locator('[data-action-ui-id="canvas-text-version-confirm"]').click();
  const patchResponse = await patchPromise;
  expect(patchResponse.status()).toBe(200);
  const patchBody = parseJsonBody(patchResponse.request());
  expect(patchBody?.noteSource).toBe("ai");
  expect(patchBody?.title).toBe(summary.title);
  expect(patchBody?.note).toBe(summary.note);
  await expect(dialog).toBeHidden();
  await expect
    .poll(() => readVersionRow(version.id)?.note_source, { timeout: 10_000 })
    .toBe("ai");
  const row = readVersionRow(version.id);
  expect(row?.title).toBe(summary.title);
  expect(row?.note).toBe(summary.note);

  console.log(`[r12][version-ai-note] version_id=${version.id}`);
  console.log(`[r12][version-ai-note] summary=${JSON.stringify(summary)}`);
  console.log(`[r12][version-ai-note] summarize_url=${summarizeResponse.url()}`);
});

// ── canvas-text-version-confirm ────────────────────────────────────────

test("【编辑器·版本】canvas-text-version-confirm：填标题/备注 → PATCH versions/:id(200) → SQLite 行更新 ＋ 清单重拉 ＋ 命名框关闭", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);
  await openVersionEditor(page, created);
  await typeMarkerAndWaitDraft(page, created, `r12confirm-${crypto.randomUUID().slice(0, 8)}`);
  const savedResult = await saveVersionAndWait(page, created);
  const version = savedResult.saved.version;

  const dialog = await openNamingDialogViaHistory(page);
  const runToken = crypto.randomUUID().slice(0, 8);
  const title = `R12 版本 ${runToken}`;
  const note = `R12 备注 ${runToken}`;
  await page.locator('[data-action-ui-id="canvas-text-version-title"]').fill(title);
  await page.locator('[data-action-ui-id="canvas-text-version-note"]').fill(note);

  // ── hop 1/2/3：onConfirm → handleConfirmName → updateVersion → PATCH ────
  const patchPromise = waitForVersionPatch(page, version.id);
  const refreshPromise = waitForVersionList(page, created.relativePath);
  await page.locator('[data-action-ui-id="canvas-text-version-confirm"]').click();
  const patchResponse = await patchPromise;
  expect(patchResponse.status()).toBe(200);
  const patchRequest = parseJsonBody(patchResponse.request());
  expect(patchRequest).toEqual({ title, note, noteSource: "manual" });
  const patched = (await patchResponse.json()) as VersionRow;
  expect(patched.id).toBe(version.id);
  expect(patched.title).toBe(title);
  expect(patched.note).toBe(note);
  expect(patched.noteSource).toBe("manual");

  // ── hop 4：refresh() 重拉清单 200 ──────────────────────────────────────
  const refreshResponse = await refreshPromise;
  expect(refreshResponse.status()).toBe(200);

  // ── 末跳：SQLite 行已改 ＋ 命名框关闭 ──────────────────────────────────
  await expect(dialog).toBeHidden();
  await expect
    .poll(() => readVersionRow(version.id)?.title, { timeout: 10_000 })
    .toBe(title);
  const row = readVersionRow(version.id);
  expect(row?.note).toBe(note);
  expect(row?.note_source).toBe("manual");

  console.log(`[r12][version-confirm] version_id=${version.id} title=${title}`);
  console.log(`[r12][version-confirm] patch_url=${patchResponse.url()}`);
});

// ── canvas.params.duration-min / -max ──────────────────────────────────

/** 打开卡的「详细编辑」窗（2026-10-30 起时长控件在窗内，卡面只留入口）。 */
async function openCardDetail(page: Page, card: Locator): Promise<Locator> {
  await card.locator('[data-testid="media-node-detail-open"]').click();
  const dialog = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(dialog).toBeVisible({ timeout: 20_000 });
  return dialog;
}

test("【画布·参数】canvas.params.duration-min/-max：视频生成任务卡上两端静态标签 4s/15s（不可点）", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const workflowsPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      pathnameOf(response.url()).endsWith("/api/canvas/workflows"),
    { timeout: 20_000 },
  );
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();
  const workflowsResponse = await workflowsPromise;
  expect(workflowsResponse.status()).toBe(200);
  const workflowsBody = (await workflowsResponse.json()) as {
    workflows?: Array<{ workflowId?: string; mediaType?: string }>;
  };
  expect((workflowsBody.workflows ?? []).some((row) => row.workflowId === "h3_t2v")).toBe(true);

  const row = page
    .locator(".add-node-menu-list button")
    .filter({ hasText: "h3_t2v" })
    .first();
  await expect(row).toBeVisible();
  const createPromise = page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas/generation-task")) return false;
      const body = parseJsonBody(response.request());
      return body?.modelId === "h3_t2v";
    },
    { timeout: 20_000 },
  );
  await row.click();
  const createResponse = await createPromise;
  expect(createResponse.status()).toBe(201);
  const createBody = (await createResponse.json()) as { nodeId?: string };
  const nodeId = createBody.nodeId ?? "";
  expect(nodeId).not.toBe("");
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();

  // 卡上 data.model_id 落盘（时长控件的判据）
  const file = readCanvasFileOnDisk() as
    | { nodes?: Array<{ id?: string; data?: { model_id?: unknown } }> }
    | null;
  const diskNode = (file?.nodes ?? []).find((node) => node.id === nodeId);
  expect(diskNode?.data?.model_id).toBe("h3_t2v");

  // ── 末跳：两端静态标签（2026-10-30 起在「详细编辑」窗内）────────────────
  const detail = await openCardDetail(page, card);
  const min = detail.locator('[data-action-ui-id="canvas.params.duration-min"]');
  const max = detail.locator('[data-action-ui-id="canvas.params.duration-max"]');
  await expect(min).toBeVisible();
  await expect(max).toBeVisible();
  await expect(min).toHaveText("4s");
  await expect(max).toHaveText("15s");
  await expect(min).toHaveAttribute("aria-hidden", "true");
  await expect(max).toHaveAttribute("aria-hidden", "true");
  expect(await min.evaluate((element) => element.tagName)).toBe("SPAN");
  expect(await max.evaluate((element) => element.tagName)).toBe("SPAN");
  expect(await min.getAttribute("role")).toBeNull();
  expect(await max.getAttribute("role")).toBeNull();
  expect(await min.getAttribute("tabindex")).toBeNull();

  // 不可点：点一下灰字——没有对话框/菜单出现，文案不变（静态标签，不是按钮）。
  // ★ 不断言"没有保存"：点卡上任何位置都会让节点进入选中态，选中态本身走一次画布保存，
  //   那是画布手势的副作用，不是这个标签可点的证据。
  const minBox = await min.boundingBox();
  expect(minBox).not.toBeNull();
  await page.mouse.click(minBox!.x + minBox!.width / 2, minBox!.y + minBox!.height / 2);
  await expect(min).toHaveText("4s");
  await expect(max).toHaveText("15s");
  await expect(page.locator('[role="dialog"]')).toHaveCount(1);

  console.log(`[r12][duration] node_id=${nodeId} min=4s max=15s`);
});

// ── coach-mark-canvas-group-intro ──────────────────────────────────────

test("【画布·引导】coach-mark-canvas-group-intro：选中≥2 → 500ms 浮出 → 点 CTA 关闭 → localStorage 记账 → 重载不再出现", async ({
  page,
}) => {
  // 只在开测时清一次"看过"记账（不能挂 initScript：末跳要 reload 验持久化，
  // initScript 会在 reload 时把刚写进去的记账又抹掉，等于自己把判据拆了）。
  await bootWorkspaceReady(page);
  await page.evaluate(() => {
    localStorage.removeItem("global.dismissedCoachMarks");
  });
  await page.reload();
  await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor();
  await waitForCanvasHydrated(page);

  const first = await createTextCardViaUi(page);
  const second = await createTextCardViaUi(page);
  const coach = page.locator('[data-action-ui-id="coach-mark-canvas-group-intro"]');
  const groupButton = page.locator('[data-action-ui-id="canvas.group-button"]');

  // ── hop 1：选中 ≥2（工具条露头）→ GroupCoachMark 挂载 → 500ms 浮出 ───────
  await clickNode(page, first.card, first.nodeId);
  await page.keyboard.down("Control");
  await clickNode(page, second.card, second.nodeId);
  await page.keyboard.up("Control");
  await expect(groupButton).toBeVisible();
  await expect(coach).toBeVisible({ timeout: 5_000 });
  await expect(coach).toContainText("素材编组");
  await expect(coach).toContainText("我知道了");

  const beforeDismiss = await page.evaluate(() =>
    localStorage.getItem("global.dismissedCoachMarks"),
  );
  expect(beforeDismiss ?? "").not.toContain("canvas-group-intro");

  // ── 正确行为断言（e1 P-31：CTA 必须可命中；三档视口逐档硬判）────────────
  //
  // 旧现场：CTA「我知道了」在屏，但被壳的 `<header>` 盖住（`elementFromPoint`
  //   命中 HEADER）。修复（`b94d974a`）把卡片 portal 到 body 并按视口翻转。
  // 判据：1440×900 / 1280×720 / 1024×640 三档视口逐档 `elementFromPoint`，
  //   命中面必须属于教练卡——任一档不中即红；不许只留 log、不许跳过。
  const cta = coach.getByRole("button", { name: "我知道了" });
  await expect(cta).toBeVisible();
  // 悬停让 8s 自动关计时器暂停：三档测量期间卡片不会自己消失。
  await coach.hover();
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 1280, height: 720 },
    { width: 1024, height: 640 },
  ] as const) {
    const label = `${viewport.width}x${viewport.height}`;
    await page.setViewportSize(viewport);
    let reading: { viewport: string; hitTarget: string; inCoachMark: boolean } = {
      viewport: label,
      hitTarget: "unmeasured",
      inCoachMark: false,
    };
    await expect
      .poll(
        async () => {
          const box = await cta.boundingBox();
          if (box === null) {
            reading = { viewport: label, hitTarget: "cta-not-visible", inCoachMark: false };
            return reading.inCoachMark;
          }
          reading = await page.evaluate(
            ({ x, y, viewport: viewportLabel }) => {
              const element = document.elementFromPoint(x, y);
              const coachRoot =
                element === null
                  ? null
                  : element.closest('[data-action-ui-id="coach-mark-canvas-group-intro"]');
              return {
                viewport: viewportLabel,
                hitTarget:
                  element === null
                    ? "null"
                    : `${element.tagName.toLowerCase()}${coachRoot === null ? "" : "(coach-mark)"}`,
                inCoachMark: coachRoot !== null,
              };
            },
            { x: box.x + box.width / 2, y: box.y + box.height / 2, viewport: label },
          );
          return reading.inCoachMark;
        },
        { message: `P-31 ${label}：CTA 命中面必须属于教练卡` },
      )
      .toBe(true);
    console.log(`[r12][coach-mark] viewport=${label} hit=${JSON.stringify(reading)}`);
  }
  // 恢复到本用例的基准视口，再真点一次（硬等，不再吞错）：三档命中已硬证可点，
  // 这里走 CTA 关箱并继续验 localStorage 记账与重载持久化。
  await page.setViewportSize({ width: 1280, height: 720 });
  await cta.click();
  await expect(coach).toBeHidden();
  const stored = await page.evaluate(() => localStorage.getItem("global.dismissedCoachMarks"));
  const dismissed = stored === null ? [] : (JSON.parse(stored) as unknown[]);
  expect(Array.isArray(dismissed)).toBe(true);
  expect(dismissed).toContain("canvas-group-intro");

  // ── 末跳：重载后再选 ≥2，教练卡不再出现（只写 localStorage 的持久化）────
  await page.reload();
  await page.locator('[data-action-ui-id="global-search.trigger"]').waitFor();
  await waitForCanvasHydrated(page);
  await clickNode(page, first.card, first.nodeId);
  await page.keyboard.down("Control");
  await clickNode(page, second.card, second.nodeId);
  await page.keyboard.up("Control");
  await expect(groupButton).toBeVisible();
  await page.waitForTimeout(1_200);
  await expect(coach).toHaveCount(0);

  console.log(`[r12][coach-mark] stored=${JSON.stringify(dismissed)}`);
});

// ── asset-picker.upload.pick ───────────────────────────────────────────

test("【画布·媒体】asset-picker.upload.pick：类型拒收 → 选文件 → POST /api/upload(201) → POST media-node(201) → 盘上文件＋媒体卡＋canvas.json", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const runToken = crypto.randomUUID().slice(0, 8);
  const pngPath = writeUploadFixture(`r12-upload-${runToken}.png`);
  const badPath = writeUploadFixture(`r12-upload-${runToken}.txt`);

  const assetsPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      pathnameOf(response.url()).endsWith("/api/assets"),
    { timeout: 20_000 },
  );
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-image"]').click();
  expect((await assetsPromise).status()).toBe(200);

  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  const pickButton = page.locator('[data-action-ui-id="asset-picker.upload.pick"]');
  await expect(pickButton).toBeVisible();

  let uploadRequests = 0;
  const uploadRequestListener = (request: import("@playwright/test").Request): void => {
    if (request.method() === "POST" && pathnameOf(request.url()).endsWith("/api/upload")) {
      uploadRequests += 1;
    }
  };
  page.on("request", uploadRequestListener);

  // ── hop 2（拒收支）：选了不在允许范围内的文件 → 就地红字，不发上传 ────────
  const badChooserPromise = page.waitForEvent("filechooser");
  await pickButton.click();
  const badChooser = await badChooserPromise;
  await badChooser.setFiles(badPath);
  await expect(menu.locator('[role="alert"]')).toContainText("类型不在允许范围内");
  expect(uploadRequests).toBe(0);

  // ── hop 1/3/4/5/6：选合法文件 → 上传 → 建媒体卡 → 刷新 ─────────────────
  const canvasGets: Response[] = [];
  const canvasGetListener = (response: Response): void => {
    if (response.request().method() === "GET" && pathnameOf(response.url()).endsWith("/api/canvas")) {
      canvasGets.push(response);
    }
  };
  page.on("response", canvasGetListener);
  const getsBefore = canvasGets.length;

  const uploadPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/upload"),
    { timeout: 20_000 },
  );
  const mediaNodePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/media-node"),
    { timeout: 20_000 },
  );
  const chooserPromise = page.waitForEvent("filechooser");
  await pickButton.click();
  const chooser = await chooserPromise;
  await chooser.setFiles(pngPath);

  const uploadResponse = await uploadPromise;
  expect(uploadResponse.status()).toBe(201);
  const uploaded = (await uploadResponse.json()) as {
    ok?: boolean;
    relative?: string;
    path?: string;
    id?: string;
    staged?: boolean;
  };
  expect(uploaded.ok).toBe(true);
  expect(typeof uploaded.relative).toBe("string");
  expect(uploaded.relative).not.toBe("");
  expect(typeof uploaded.id).toBe("string");
  expect(uploaded.relative).toMatch(/\.png$/);

  const mediaNodeResponse = await mediaNodePromise;
  expect(mediaNodeResponse.status()).toBe(201);
  const mediaNodeRequest = parseJsonBody(mediaNodeResponse.request());
  expect(mediaNodeRequest?.assetPath).toBe(uploaded.relative);
  const position = mediaNodeRequest?.position as { x?: unknown; y?: unknown } | undefined;
  expect(Number.isInteger(position?.x)).toBe(true);
  expect(Number.isInteger(position?.y)).toBe(true);
  const mediaNode = (await mediaNodeResponse.json()) as {
    nodeId?: string;
    assetId?: string;
    reused?: boolean;
  };
  const nodeId = mediaNode.nodeId ?? "";
  expect(nodeId).not.toBe("");
  expect(mediaNode.reused === true).toBe(false);

  // ── hop 7：refreshIfChanged（flush＋GET /api/canvas）─────────────────────
  await expect.poll(() => canvasGets.length, { timeout: 20_000 }).toBeGreaterThan(getsBefore);

  // ── 末跳：媒体卡上屏、菜单关闭、文件落工作区、canvas.json 已写 ──────────
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();
  // ★ 正确行为断言（e1 P-30：上传成功后菜单必须关）——现场是产品红：
  //   媒体卡已上屏，但菜单不关并报"拉回来的画布里没有它"。归因＝`POST media-node`
  //   的 `canvas_updated` 广播先被 `realignFromServer` 套用，随后 `refreshIfChanged`
  //   的 GET 结构指纹相等 ⇒ `changed=false`；而 `reused=false` ⇒ `handleCreateMediaNode`
  //   把"没变化"误判成失败。软断言保持产品红，后面的盘上证据继续走。
  const menuStillOpen = await menu.isVisible();
  const menuAlert = menuStillOpen
    ? (await menu.locator('[role="alert"]').allTextContents()).join(" | ")
    : "";
  console.log(`[r12][upload-pick] menu_after_create=${menuStillOpen} alert=${menuAlert}`);
  await expect.soft(menu, "P-30 上传成功后菜单应关闭").toBeHidden({ timeout: 2_000 });
  const landedPath = path.join(WORKSPACE, uploaded.relative);
  expect(fs.existsSync(landedPath)).toBe(true);
  expect(sha256Hex(fs.readFileSync(landedPath))).toBe(sha256Hex(fs.readFileSync(pngPath)));
  await expect
    .poll(() => {
      const file = readCanvasFileOnDisk() as
        | { nodes?: Array<{ id?: string; assetId?: string; data?: { path?: unknown } }> }
        | null;
      const node = (file?.nodes ?? []).find((candidate) => candidate.id === nodeId);
      return node;
    }, { timeout: 10_000 })
    .toBeDefined();
  const savedNode = (readCanvasFileOnDisk() as {
    nodes?: Array<{ id?: string; assetId?: string; data?: { path?: unknown } }>;
  }).nodes?.find((node) => node.id === nodeId);
  expect(savedNode?.assetId).toBe(uploaded.id);
  expect(savedNode?.data?.path).toBe(uploaded.relative);
  page.off("response", canvasGetListener);
  page.off("request", uploadRequestListener);

  console.log(`[r12][upload-pick] node_id=${nodeId}`);
  console.log(`[r12][upload-pick] relative=${uploaded.relative} asset_id=${uploaded.id}`);
  console.log(`[r12][upload-pick] landed=${landedPath} sha256=${sha256Hex(fs.readFileSync(landedPath))}`);
  console.log(`[r12][upload-pick] upload_url=${uploadResponse.url()}`);
});

// ── media-import-external / media-import-url：★ P-162 已从 UI 撤下 ──────
//
// 产品语义（2026-10-22 用户拍板）：媒体屏只留资产行＋「选择文件」；两块导入入口
// 与导入表单从渲染树里撤下（不是禁用）。底层链（网关导入路由、后端
// `files_import.import_urls`、MCP `import-url`）未动——本控件位的测试改为钉
// 「入口不再存在、也不会暗发导入请求」，不再走旧入口的展开/取消路径。

test("【画布·媒体】media-import-external/-url：旧导入入口已撤下——媒体屏只剩资产行＋「选择文件」，全程无导入请求", async ({
  page,
}) => {
  let importRequests = 0;
  const listener = (request: import("@playwright/test").Request): void => {
    if (request.method() !== "POST") return;
    const path = pathnameOf(request.url());
    if (path.endsWith("/api/files/import-external") || path.endsWith("/api/files/import-url")) {
      importRequests += 1;
    }
  };
  page.on("request", listener);

  await bootWorkspaceReady(page);
  const assetsPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      pathnameOf(response.url()).endsWith("/api/assets"),
    { timeout: 20_000 },
  );
  await doubleClickBlankSpot(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-image"]').click();
  expect((await assetsPromise).status()).toBe(200);

  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu).toBeVisible();

  // 两块入口与导入表单都不在渲染树里（count=0，不是 disabled）。
  await expect(page.locator('[data-action-ui-id="media-import-external"]')).toHaveCount(0);
  await expect(page.locator('[data-action-ui-id="media-import-url"]')).toHaveCount(0);
  await expect(menu.locator("textarea")).toHaveCount(0);
  await expect(menu.getByText("从磁盘路径导入", { exact: true })).toHaveCount(0);
  await expect(menu.getByText("从链接导入", { exact: true })).toHaveCount(0);
  await expect(menu.getByRole("button", { name: "导入", exact: true })).toHaveCount(0);

  // 剩下的入口：资产行区＋「选择文件」。
  await expect(menu.locator(".add-node-menu-list")).toBeVisible();
  await expect(page.locator('[data-action-ui-id="asset-picker.upload.pick"]')).toBeVisible();

  // 停留一拍再数：没有入口可触发，也不许暗发导入请求。
  await page.waitForTimeout(400);
  page.off("request", listener);
  expect(importRequests).toBe(0);

  console.log(`[r12][media-import] entries=0 pick=visible import_requests=${importRequests}`);
});

// ══════════════════════════════════════════════════════════════════════
// 批次 13 追加（append-only）：全屏保存三态 ＋ P-505 焦点观测
// 依据：`W4-B10-CONTROL-RECEIPT.md` §2.1/§2.4 ＋
//       `W4-B13-CONTROL-TEST-DISPATCH-SPEC.md` §4.1（2 例）。
//
// 负向可红点（给 e1 下刀；写者不跑刀）：
// - 三态#1：把 `FullscreenShell.tsx` 的 `SAVED_HINT_LINGER_MS` 改成 0 ⇒
//   「已保存」停留时长下界断言红；
// - 三态#2：给草稿保存体多带一个键（如 `reason`）⇒ `Object.keys` 逐键断言红；
// - P-505：把 Escape 改成不卸 dialog（`onOpenChange` no-op）⇒ `toHaveCount(0)` 红。
// ══════════════════════════════════════════════════════════════════════

/**
 * 草稿保存时序常量。
 * - `DRAFT_SAVE_DEBOUNCE_MS` 来自 `src/editor/constants.ts`（已导出，直接 import 取值）；
 * - `SAVING_HINT_DELAY_MS`／`SAVED_HINT_LINGER_MS` 在 `src/editor/FullscreenShell.tsx`
 *   是**模块私有**常量（未导出）。本单是 test-only，不许改产品码导出它们，
 *   故在此按符号名复制一份；若 2c 要求 import，必须先由产品侧放行一次导出改动。
 */
const DRAFT_SAVE_DEBOUNCE_MS = 800;
const SAVING_HINT_DELAY_MS = 400;
const SAVED_HINT_LINGER_MS = 1_500;
/** 自隐时长的下界容差（定时器只会晚到，不会早到；给 CI 抖动留余量）。 */
const SAVED_HINT_TOLERANCE_MS = 300;
const FULLSCREEN_DIALOG = '[role="dialog"][aria-label="文本编辑"]';
const SAVE_STATUS = '[data-action-ui-id="canvas-text-save-status"]';

test("@b13 @real @fake 全屏保存状态三态：正在保存…→已保存→1.5s 自隐；保存体只带 nodeId/content/mode", async ({
  page,
}) => {
  const marker = `B13-SAVE-${crypto.randomUUID().slice(0, 8)}`;
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);

  // 故障注入（@fake）：把草稿写盘延迟 1500ms，让「正在保存…」有稳定的可见窗口；
  // 其余字段/状态全部真网关。
  await page.route("**/api/canvas/text-node", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    return route.continue();
  });

  // ★ F3（2c 真栈评审）：既有 helper 的第三个参数是 **marker 字符串**（内部做
  // `content.includes(marker)`）。此前误传 predicate 函数 ⇒ `includes(fn)` 恒 false。
  const draftPromise = waitForDraftPost(page, created.nodeId, marker);
  await openFullscreenEditor(page, created.card);
  await typeIntoEditor(page, marker);
  const typedAt = Date.now();

  const status = page.locator(SAVE_STATUS);
  // ① 保存中：进入 saving 满 400ms 才现身（防闪烁）。
  await expect(status, "草稿保存中应出现「正在保存…」").toHaveText("正在保存…", {
    timeout: SAVING_HINT_DELAY_MS + 5_000,
  });
  // ② 已保存：请求 201 之后出现。
  await expect(status, "草稿落盘后应出现「已保存」").toHaveText("已保存", { timeout: 10_000 });
  const savedSeenAt = Date.now();
  // ③ 自隐：满 1500ms 后消失。
  await expect(status, "「已保存」应在自隐时长后消失").toHaveCount(0, {
    timeout: SAVED_HINT_LINGER_MS + 5_000,
  });
  const lingerMs = Date.now() - savedSeenAt;
  expect(
    lingerMs,
    `「已保存」停留 ${lingerMs}ms，短于自隐时长 ${SAVED_HINT_LINGER_MS}ms（容差 ${SAVED_HINT_TOLERANCE_MS}ms）`,
  ).toBeGreaterThanOrEqual(SAVED_HINT_LINGER_MS - SAVED_HINT_TOLERANCE_MS);

  const response = await draftPromise;
  expect(response.status(), "草稿写盘应 201").toBe(201);
  expect(
    Date.now() - typedAt,
    `草稿请求比防抖窗 ${DRAFT_SAVE_DEBOUNCE_MS}ms 还早到（防抖被绕过？）`,
  ).toBeGreaterThanOrEqual(DRAFT_SAVE_DEBOUNCE_MS);
  const body = parseJsonBody(response.request());
  expect(body, "草稿保存请求体应可解析").not.toBeNull();
  expect(
    Object.keys(body ?? {}).sort(),
    "草稿保存体只许带 nodeId/content/mode（多一个键就是契约漂移）",
  ).toEqual(["content", "mode", "nodeId"]);
  expect(body?.mode).toBe("replace");
  expect(body?.nodeId).toBe(created.nodeId);
});

test("@b13 @observation 全屏关闭焦点（P-505）：关闭后焦点不留在已卸载 dialog 内；不回原节点/BODY 均不作期望", async ({
  page,
}) => {
  await bootWorkspaceReady(page);
  const created = await createTextCardViaUi(page);

  // 开窗前把焦点放到外层节点（B10 §2.4 的现场）。
  const outer = page.locator(`[data-id="${created.nodeId}"]`);
  await outer.focus();
  expect(
    await outer.evaluate((element) => document.activeElement === element),
    "开窗前外层节点应可聚焦（React Flow 节点壳 tabindex=0）",
  ).toBe(true);

  await openFullscreenEditor(page, created.card);
  const dialog = page.locator(FULLSCREEN_DIALOG);
  await expect(dialog).toBeVisible();
  const dialogHandle = await dialog.elementHandle();
  expect(dialogHandle, "应拿到 dialog 句柄").not.toBeNull();

  await page.keyboard.press("Escape");
  await expect(dialog, "Escape 应关闭文本编辑对话框").toHaveCount(0, { timeout: 10_000 });

  // 只写不变量：焦点不留在**已卸载**的 dialog 内。
  // ★ 现状实测是 BODY（B10 §2.4 O1）；P-505 已定性为既有行为/非缺陷，
  //   故不把 BODY 写成期望、也不要求回到原节点；是否回节点由 design 另立 UX 工单。
  const focusLeftInClosedDialog = await page.evaluate((element) => {
    const active = document.activeElement;
    return element !== null && active !== null && (element === active || element.contains(active));
  }, dialogHandle);
  expect(focusLeftInClosedDialog, "焦点仍留在已卸载的 dialog 内").toBe(false);
  const activeTag = await page.evaluate(() => document.activeElement?.tagName ?? "null");
  console.log(`[b13][p505] activeElement=${activeTag}（观测，不作通过判据）`);
});
