/**
 * 控件全量测试 · R7 路：编辑器＋文本版本（全部 7 个）
 *
 * ## 覆盖（7 个控件 → 7 条测试）
 *
 * | 控件 id | 链路步数 | 末跳类型 |
 * |---|---|---|
 * | `canvas-text-version-save` | 6（＋入口 2） | 写盘（CAS＋SQLite）＋接口回执＋UI |
 * | `canvas-text-undo` | 7 | 写盘（`.md` 回退）＋编辑器状态 |
 * | `canvas-text-redo` | 7 | 写盘（`.md` 写回）＋编辑器状态 |
 * | `canvas-text-source-editor-surface`（`canvas-text-large-markdown-editor` 同链） | 7 | 写盘（`.md`） |
 * | `canvas-text-version-history` | 3 | UI 稳定态（挂载 GET→行上屏） |
 * | `canvas-text-version-confirm` | 5 | 写盘（SQLite）＋UI |
 * | `canvas-text-version-ai-note` | 6 | 接口回执（201）＋UI（两格被填） |
 *
 * 链路坐标来源：编辑器版本族链路勘测（2026-10-17，不入本仓）§二（逐跳行号见下方各测试头注）。
 *
 * ## 真实环境口径
 *
 * - 真网关 `server.entry.main`（**不是** `create_app`）＋ vite dev 代理；真 HTTP、真磁盘、真 SQLite。
 * - 浏览器请求走 `http://localhost:5202/canvas-api/...` → vite 代理 → 网关 `127.0.0.1:8852`。
 * - 入口一律真走：双击空白 → 菜单「文本」→ 真 201 建卡 → 卡挂载读正文 → 双击卡体开全屏编辑器。
 * - **末跳禁 mock／禁 `page.route` 造假码**；所有成功档都断真回执、真盘、真库。
 *
 * ## 隔离硬边界（e1 2026-10-17；违反即红，不降级）
 *
 * - 所有写路径必须在 `E2E_ISOLATION_ROOT`（默认 `%TEMP%/2c-e2e/controls-r7`）下：
 *   工作区 `<ROOT>/ws`（含 `canvas.json`、`.stardust/index.sqlite`、`.stardust/text-versions/**`）
 *   ＋ `STARDUST_DATA_DIR=<ROOT>/data` ＋ `STARDUST_LOG_DIR=<ROOT>/logs`。
 * - `beforeAll` 显式拒绝：① 任一派生路径不在隔离根下；② 工作区库落在包内缺省树
 *   （`<repo>/.stardust/index.sqlite`）或用户真实工作区（`~/StardustCanvas`）下；③ 库不存在。
 * - 直连 SQLite **只读**（`readOnly: true`），只 `SELECT`，连接用完立刻关。
 *
 * ## 环境变量（runner 必给；缺一即红，不猜）
 *
 * `E2E_BASE_URL`（vite 5202）／`E2E_GATEWAY_URL`（8852）／`E2E_CANVAS_JSON`（`<ROOT>/ws/canvas.json`）／
 * `E2E_DATA_DIR`（`<ROOT>/data`）／`E2E_LOG_FILE`（`<ROOT>/logs/backend.log`，可选）／
 * `E2E_ISOLATION_ROOT`（`<ROOT>`，缺省取 `%TEMP%/2c-e2e/controls-r7`）。
 *
 * ## 刀计划（只交计划；刀由 2c 下，subagent 不碰生产件）
 *
 * 见本轮控件测试记录 r7（不入本仓）§5：每个控件一条，均拆末跳副作用。
 */
import { expect, test, type Locator, type Page, type Request, type Response } from "@playwright/test";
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
  ENV_ISOLATION_ROOT !== "" ? ENV_ISOLATION_ROOT : path.join(os.tmpdir(), "2c-e2e", "controls-r7"),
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

test.describe.configure({ mode: "serial" });
test.setTimeout(180_000);

test.beforeAll(() => {
  const missing = [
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
  // 报告要的「实际写路径读数」：这四行就是证据，失败时也先打出来。
  console.log(`[r7][isolation] root=${ISO_ROOT}`);
  console.log(`[r7][isolation] workspace=${WORKSPACE}`);
  console.log(`[r7][isolation] workspace_db=${WORKSPACE_DB}`);
  console.log(`[r7][isolation] stardust_data_dir=${DATA_ROOT}`);
  if (ENV_LOG_FILE !== "") console.log(`[r7][isolation] gateway_log=${ENV_LOG_FILE}`);
});

// ── 内置模块（Node 24；@types/node 20 没有 node:sqlite/zstd 类型，走 getBuiltinModule）──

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

// ── 形状 ─────────────────────────────────────────────────────────────────

interface CreateTextNodeReceipt {
  nodeId?: string;
  assetId?: string;
  path?: string;
  contentLength?: number;
  created?: boolean;
}

interface TextCard {
  nodeId: string;
  relativePath: string;
  absPath: string;
  initialContent: string;
  card: Locator;
}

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

interface DetailObservation {
  status: number;
  nodeIds: string[];
  textContentByNode: Map<string, string>;
}

interface TextNodePostObservation {
  status: number;
  nodeId: string;
  content: string;
  mode: string;
}

// ── 小工具 ───────────────────────────────────────────────────────────────

function parseJsonBody(request: Request): Record<string, unknown> | null {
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

/** 卡挂载后 `TextNode` 会 `POST /api/canvas/nodes/detail` 读正文——收成观察记录。 */
function collectDetailResponse(response: Response, sink: DetailObservation[]): void {
  const request = response.request();
  if (request.method() !== "POST") return;
  if (!pathnameOf(response.url()).endsWith("/api/canvas/nodes/detail")) return;
  const requestBody = parseJsonBody(request);
  const rawNodeIds = requestBody?.nodeIds;
  const nodeIds = Array.isArray(rawNodeIds)
    ? rawNodeIds.filter((value): value is string => typeof value === "string")
    : [];
  if (nodeIds.length === 0) return;
  void response
    .json()
    .then((payload: unknown) => {
      const nodes = (payload as { nodes?: Array<{ id?: unknown; textContent?: unknown }> }).nodes ?? [];
      const textContentByNode = new Map<string, string>();
      for (const node of nodes) {
        if (typeof node.id === "string") {
          textContentByNode.set(
            node.id,
            typeof node.textContent === "string" ? node.textContent : "",
          );
        }
      }
      sink.push({ status: response.status(), nodeIds, textContentByNode });
    })
    .catch(() => {
      // 回体不是 JSON 时不入观察——detail 断言会以"等不到"红，不伪装成功。
    });
}

/** 编辑器每一次草稿写（`POST /api/canvas/text-node`）的请求身份与状态。 */
function collectTextNodePost(response: Response, sink: TextNodePostObservation[]): void {
  const request = response.request();
  if (request.method() !== "POST") return;
  if (!pathnameOf(response.url()).endsWith("/api/canvas/text-node")) return;
  const body = parseJsonBody(request);
  if (typeof body?.nodeId !== "string" || typeof body.content !== "string") return;
  sink.push({
    status: response.status(),
    nodeId: body.nodeId,
    content: body.content,
    mode: typeof body.mode === "string" ? body.mode : "",
  });
}

function latestTextNodePost(
  sink: TextNodePostObservation[],
  nodeId: string,
  predicate: (content: string) => boolean,
): TextNodePostObservation | undefined {
  for (let index = sink.length - 1; index >= 0; index -= 1) {
    const item = sink[index];
    if (item.nodeId === nodeId && predicate(item.content)) return item;
  }
  return undefined;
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

/** `POST /api/canvas/text-node` 且请求体带本次身份（nodeId ＋ 内容谓词）。 */
function waitForDraftPost(
  page: Page,
  nodeId: string,
  contentPredicate: (content: string) => boolean,
): Promise<Response> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith("/api/canvas/text-node")) return false;
      const body = parseJsonBody(response.request());
      return (
        body?.nodeId === nodeId &&
        typeof body.content === "string" &&
        contentPredicate(body.content)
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

/** `PATCH /api/files/versions/{id}`（命名确认）。 */
function waitForVersionPatch(page: Page, versionId: string): Promise<Response> {
  return page.waitForResponse(
    (response) =>
      response.request().method() === "PATCH" &&
      pathnameOf(response.url()).endsWith(
        `/api/files/versions/${encodeURIComponent(versionId)}`,
      ),
    { timeout: 20_000 },
  );
}

/** `POST /api/files/versions/summarize`（AI 一键填写）。 */
function waitForVersionSummarize(page: Page): Promise<Response> {
  return page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/files/versions/summarize"),
    { timeout: 20_000 },
  );
}

/**
 * 入口整链：双击空白 → 菜单「文本」→ 真 201 建卡 → 卡挂载读正文（201）→ 盘上初始 `.md`。
 * 返回本次卡的身份；建卡是入口链的一部分，不是夹具。
 */
async function createTextCardViaUi(page: Page): Promise<TextCard> {
  const detailObservations: DetailObservation[] = [];
  const collectDetails = (response: Response): void => {
    collectDetailResponse(response, detailObservations);
  };
  page.on("response", collectDetails);
  try {
    const beforeCount = await nodeCards(page).count();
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
    expect(receipt.created).toBe(true);
    const nodeId = receipt.nodeId ?? "";
    const relativePath = receipt.path ?? "";
    expect(nodeId).not.toBe("");
    expect(relativePath).toMatch(/\.md$/);
    const absPath = path.join(WORKSPACE, relativePath);

    const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
    await expect(card).toBeVisible();
    await expect(nodeCards(page)).toHaveCount(beforeCount + 1);

    await expect
      .poll(() => detailObservations.some((item) => item.nodeIds.includes(nodeId)), {
        timeout: 10_000,
      })
      .toBe(true);
    const detail = detailObservations.find((item) => item.nodeIds.includes(nodeId));
    // 路由 `src/server/app.py:2636`：`POST /api/canvas/nodes/detail` 是 **201**。
    expect(detail?.status).toBe(201);
    const initialContent = detail?.textContentByNode.get(nodeId) ?? "";
    expect(initialContent).toBe("\n");
    expect(fs.existsSync(absPath)).toBe(true);
    expect(readTextFile(absPath)).toBe(initialContent);

    return { nodeId, relativePath, absPath, initialContent, card };
  } finally {
    page.off("response", collectDetails);
  }
}

/** 双击卡体开编辑器，并等版本面挂载时的清单 GET（同时回填基线版本）。 */
async function openEditorWithVersionList(
  page: Page,
  card: Locator,
  relativePath: string,
): Promise<VersionListResult> {
  const mountListPromise = waitForVersionList(page, relativePath);
  await openFullscreenEditor(page, card);
  await expect(
    page.locator('[data-action-ui-id="canvas-text-source-editor-surface"]'),
  ).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="canvas-text-large-markdown-editor"]'),
  ).toBeVisible();
  await expect(
    page.locator('[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content'),
  ).toBeVisible();
  const response = await mountListPromise;
  expect(response.status()).toBe(200);
  const payload = (await response.json()) as VersionListResult;
  expect(Array.isArray(payload.versions)).toBe(true);
  expect(payload.versions.length).toBeGreaterThanOrEqual(1);
  return payload;
}

/** 打开历史下拉并返回其行容器（直接子 div ＝ 版本行；空态也是一个 div）。 */
async function openHistoryMenu(page: Page): Promise<Locator> {
  const trigger = page.locator('[data-action-ui-id="canvas-text-version-history"]');
  await expect(trigger).toBeVisible();
  await trigger.click();
  const menu = page.locator('[data-slot="dropdown-menu-content"]');
  await expect(menu).toBeVisible();
  return menu;
}

// ── 1. canvas-text-version-save ─────────────────────────────────────────

test("【编辑器·版本】canvas-text-version-save：保存版本 → 冲草稿(POST text-node) → POST versions(201) → CAS 对象 ＋ SQLite 行 ＋ 刷新清单 ＋「已保存版本」通知", async ({
  page,
}) => {
  const runToken = crypto.randomUUID().slice(0, 8);
  const markerA = `r7sv-a-${runToken}`;
  const markerB = `r7sv-b-${runToken}`;

  await bootWorkspace(page);
  const { nodeId, relativePath, absPath } = await createTextCardViaUi(page);
  const mountList = await openEditorWithVersionList(
    page,
    page.locator(`[data-testid="rf__node-${nodeId}"]`),
    relativePath,
  );
  // 挂载即建基线：origin=initial，快照内容就是盘上初始 `"\n"`。
  const baseline = mountList.versions[0];
  expect(baseline.origin).toBe("initial");
  expect(baseline.contentHash).toBe(sha256Hex(Buffer.from("\n", "utf8")));

  const cmContent = page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
  const saveButton = page.locator('[data-action-ui-id="canvas-text-version-save"]');
  await expect(saveButton).toBeVisible();

  // hop 1：动笔 → 800ms 防抖 → POST /api/canvas/text-node 201 → 写 .md
  const firstDraftPromise = waitForDraftPost(page, nodeId, (content) => content.includes(markerA));
  await typeIntoEditor(page, markerA);
  await expect(cmContent).toContainText(markerA);
  const firstDraftResponse = await firstDraftPromise;
  expect(firstDraftResponse.status()).toBe(201);
  const firstDraftReceipt = (await firstDraftResponse.json()) as { created?: boolean };
  expect(firstDraftReceipt.created).toBe(false);
  await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toContain(markerA);
  await expect(saveButton).toBeEnabled(); // 脏值已登记（版本面保存判据）

  // hop 2：第二笔尚未防抖就点保存 → flushBeforeSave 冲出
  const flushPromise = waitForDraftPost(page, nodeId, (content) => content.includes(markerB));
  const savePromise = waitForVersionSave(page, relativePath, nodeId);
  const refreshPromise = waitForVersionList(page, relativePath);
  await typeIntoEditor(page, markerB); // 点击聚焦＋输入，距点保存 < 800ms
  await saveButton.click();

  const flushResponse = await flushPromise;
  expect(flushResponse.status()).toBe(201);
  const flushRequest = parseJsonBody(flushResponse.request());
  expect(flushRequest?.nodeId).toBe(nodeId);
  expect(flushRequest?.mode).toBe("replace");
  expect(String(flushRequest?.content ?? "")).toContain(markerA);
  expect(String(flushRequest?.content ?? "")).toContain(markerB);

  // hop 3：POST /api/files/versions 201（真回执）
  const saveResponse = await savePromise;
  expect(saveResponse.status()).toBe(201);
  const saveRequest = parseJsonBody(saveResponse.request());
  expect(saveRequest).toEqual({ path: relativePath, nodeId });
  const saved = (await saveResponse.json()) as VersionSaveResult;
  expect(saved.ok).toBe(true);
  const version = saved.version;
  expect(version.id).not.toBe("");
  expect(version.contentHash).toMatch(/^[0-9a-f]{64}$/);
  expect(version.relPath).toBe(relativePath);
  expect(version.nodeId).toBe(nodeId);
  expect(version.origin).toBe("manual");
  expect(version.codec).toBe("zstd");
  expect(version.seq).toBeGreaterThanOrEqual(2);
  expect(version.contentBytes).toBeGreaterThan(Buffer.byteLength("\n", "utf8"));

  // hop 4：盘上 .md 就是快照（hash/字节数对得上）
  const mdBytes = fs.readFileSync(absPath);
  const mdText = mdBytes.toString("utf8");
  expect(mdText).toContain(markerA);
  expect(mdText).toContain(markerB);
  expect(sha256Hex(mdBytes)).toBe(version.contentHash);
  expect(mdBytes.byteLength).toBe(version.contentBytes);

  // hop 5：CAS 对象存在、大小对得上、解压后与 .md 逐字节相同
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

  // hop 6：SQLite `text_document_versions` 行（隔离根下的库）
  await expect
    .poll(() => readVersionRow(version.id)?.content_hash, { timeout: 10_000 })
    .toBe(version.contentHash);
  const row = readVersionRow(version.id);
  expect(row).toBeDefined();
  expect(row?.id).toBe(version.id);
  expect(row?.asset_id).toBe(version.assetId);
  expect(row?.seq).toBe(version.seq);
  expect(row?.rel_path).toBe(relativePath);
  expect(row?.node_id).toBe(nodeId);
  expect(row?.origin).toBe("manual");
  expect(row?.object_state).toBe("present");
  expect(row?.codec).toBe("zstd");
  expect(row?.stored_bytes).toBe(version.storedBytes);
  expect(row?.content_bytes).toBe(version.contentBytes);

  // hop 7：保存后刷新清单（GET 200，最新在前）
  const refreshResponse = await refreshPromise;
  expect(refreshResponse.status()).toBe(200);
  const refreshed = (await refreshResponse.json()) as VersionListResult;
  expect(refreshed.versions[0]?.id).toBe(version.id);

  // hop 8（末跳）：通知条「已保存版本」＋保存钮清脏禁用
  const notice = page.locator('[data-action-ui-id="canvas-text-version-saved-notice"]');
  await expect(notice).toBeVisible();
  await expect(notice).toContainText("已保存版本");
  await expect(saveButton).toBeDisabled();

  // 报告证据读数（绝对路径；失败时上面的断言已红，不靠这行兜底）。
  console.log(`[r7][version-save] md=${absPath}`);
  console.log(`[r7][version-save] md_sha256=${sha256Hex(mdBytes)}`);
  console.log(`[r7][version-save] cas=${objectPath} bytes=${objectBytes.byteLength}`);
  console.log(`[r7][version-save] db=${WORKSPACE_DB} version_id=${version.id}`);
  console.log(`[r7][version-save] save_url=${saveResponse.url()}`);
  console.log(`[r7][version-save] refresh_url=${refreshResponse.url()}`);
});

// ── 2. canvas-text-undo ────────────────────────────────────────────────

test("【编辑器·版本】canvas-text-undo：点撤销 → CodeMirror history 回退 → docChanged → 800ms 防抖 → POST text-node(201) → 盘上 .md 回退", async ({
  page,
}) => {
  const marker = `r7undo-${crypto.randomUUID().slice(0, 8)}`;
  await bootWorkspace(page);
  const { nodeId, relativePath, absPath, initialContent, card } = await createTextCardViaUi(page);
  await openEditorWithVersionList(page, card, relativePath);

  const cmContent = page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
  const undoButton = page.locator('[data-action-ui-id="canvas-text-undo"]');
  const redoButton = page.locator('[data-action-ui-id="canvas-text-redo"]');
  const posts: TextNodePostObservation[] = [];
  const collectPosts = (response: Response): void => {
    collectTextNodePost(response, posts);
  };
  page.on("response", collectPosts);
  try {
    // hop 1：先写一笔并等它真落盘（证明撤销前盘上是 marker，不是"本来就没写"）
    await typeIntoEditor(page, marker);
    await expect(cmContent).toContainText(marker);
    await expect(undoButton).toBeEnabled(); // 历史可用（docChanged 后）
    await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toContain(marker);
    await expect
      .poll(() => latestTextNodePost(posts, nodeId, (content) => content.includes(marker))?.status ?? 0, {
        timeout: 10_000,
      })
      .toBe(201);

    // hop 2：点撤销 → CodeMirror undo → 正文回退 → 重做可用
    await undoButton.click();
    await expect(cmContent).not.toContainText(marker);
    await expect(redoButton).toBeEnabled();

    // hop 3（末跳）：docChanged → 防抖 → POST 201 → 盘上 .md 回退到初始正文
    await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toBe(initialContent);
    const undoPost = latestTextNodePost(posts, nodeId, (content) => content === initialContent);
    expect(undoPost, "撤销后的防抖写回必须真发 POST /api/canvas/text-node").toBeDefined();
    expect(undoPost?.status).toBe(201);
    expect(undoPost?.mode).toBe("replace");

    console.log(`[r7][undo] md=${absPath} reverted_to_initial=${JSON.stringify(initialContent)}`);
    console.log(`[r7][undo] undo_post_status=${undoPost?.status} post_count=${posts.length}`);
  } finally {
    page.off("response", collectPosts);
  }
});

// ── 3. canvas-text-redo ────────────────────────────────────────────────

test("【编辑器·版本】canvas-text-redo：撤销后再点重做 → CodeMirror redo → docChanged → 防抖 → POST text-node(201) → 盘上 .md 写回 marker", async ({
  page,
}) => {
  const marker = `r7redo-${crypto.randomUUID().slice(0, 8)}`;
  await bootWorkspace(page);
  const { nodeId, relativePath, absPath, initialContent, card } = await createTextCardViaUi(page);
  await openEditorWithVersionList(page, card, relativePath);

  const cmContent = page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
  const undoButton = page.locator('[data-action-ui-id="canvas-text-undo"]');
  const redoButton = page.locator('[data-action-ui-id="canvas-text-redo"]');
  const posts: TextNodePostObservation[] = [];
  const collectPosts = (response: Response): void => {
    collectTextNodePost(response, posts);
  };
  page.on("response", collectPosts);
  try {
    // 前置：写一笔落盘 → 撤销并等盘上回退（redo 的起点）
    await typeIntoEditor(page, marker);
    await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toContain(marker);
    await undoButton.click();
    await expect(cmContent).not.toContainText(marker);
    await expect(redoButton).toBeEnabled();
    await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toBe(initialContent);
    const markerPostsBeforeRedo = posts.filter(
      (item) => item.nodeId === nodeId && item.content.includes(marker),
    ).length;
    expect(markerPostsBeforeRedo).toBeGreaterThanOrEqual(1);

    // hop 2：点重做 → 正文回到 marker → 重做栈清空
    await redoButton.click();
    await expect(cmContent).toContainText(marker);
    await expect(redoButton).toBeDisabled();

    // hop 3（末跳）：防抖写回 marker → 盘上 .md 含 marker（且确实新发了一次 POST）
    await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toContain(marker);
    const markerPostsAfterRedo = posts.filter(
      (item) => item.nodeId === nodeId && item.content.includes(marker),
    );
    expect(markerPostsAfterRedo.length).toBeGreaterThan(markerPostsBeforeRedo);
    expect(markerPostsAfterRedo[markerPostsAfterRedo.length - 1]?.status).toBe(201);

    console.log(`[r7][redo] md=${absPath} contains_marker=true`);
    console.log(
      `[r7][redo] marker_posts before=${markerPostsBeforeRedo} after=${markerPostsAfterRedo.length}`,
    );
  } finally {
    page.off("response", collectPosts);
  }
});

// ── 4. canvas-text-source-editor-surface / large-markdown-editor ───────

test("【编辑器·版本】canvas-text-source-editor-surface：CodeMirror 宿主在编辑面内可编辑 → 动笔 → 防抖 → POST text-node(201) → 盘上 .md 覆盖", async ({
  page,
}) => {
  const marker = `r7surface-${crypto.randomUUID().slice(0, 8)}`;
  await bootWorkspace(page);
  const { nodeId, relativePath, absPath, card } = await createTextCardViaUi(page);
  await openEditorWithVersionList(page, card, relativePath);

  const surface = page.locator('[data-action-ui-id="canvas-text-source-editor-surface"]');
  const cmHost = page.locator('[data-action-ui-id="canvas-text-large-markdown-editor"]');
  const cmContent = cmHost.locator(".cm-content");

  // 宿主关系与可编辑性（编辑面这一跳的可观察证据）
  await expect(surface).toBeVisible();
  await expect(surface.locator('[data-action-ui-id="canvas-text-large-markdown-editor"]')).toHaveCount(1);
  await expect(cmContent).toHaveAttribute("contenteditable", "true");

  const posts: TextNodePostObservation[] = [];
  const collectPosts = (response: Response): void => {
    collectTextNodePost(response, posts);
  };
  page.on("response", collectPosts);
  try {
    // hop 1：真实输入 → docChanged → handleDocumentChange → 800ms 防抖
    await typeIntoEditor(page, marker);
    await expect(cmContent).toContainText(marker);

    // hop 2（末跳）：POST 201 → persistMarkdownDraft → 盘上 .md 覆盖
    await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toContain(marker);
    const surfacePost = latestTextNodePost(posts, nodeId, (content) => content.includes(marker));
    expect(surfacePost, "编辑面输入后必须真发 POST /api/canvas/text-node").toBeDefined();
    expect(surfacePost?.status).toBe(201);
    expect(surfacePost?.mode).toBe("replace");

    console.log(`[r7][surface] md=${absPath} marker=${marker}`);
    console.log(`[r7][surface] post_status=${surfacePost?.status}`);
  } finally {
    page.off("response", collectPosts);
  }
});

// ── 5. canvas-text-version-history ─────────────────────────────────────

test("【编辑器·版本】canvas-text-version-history：点历史钮 → 下拉展开 → 挂载清单 GET 的行上屏（初始版本＋当前标）", async ({
  page,
}) => {
  await bootWorkspace(page);
  const { relativePath, card } = await createTextCardViaUi(page);
  const mountList = await openEditorWithVersionList(page, card, relativePath);
  const baseline = mountList.versions[0];
  expect(baseline.origin).toBe("initial");

  // hop 2：点历史钮 → setOpen(true) → 菜单渲染（数据来自挂载时 GET）
  const menu = await openHistoryMenu(page);
  const rows = menu.locator(":scope > div");
  await expect(rows).toHaveCount(mountList.versions.length);
  await expect(rows.first()).toContainText("初始版本");
  await expect(rows.first()).toContainText("当前");
  await expect(menu).not.toContainText("暂无历史版本");
  // 行上还有时间（`formatVersionTimestamp`）——至少不是空行。
  await expect(rows.first()).not.toHaveText("");

  console.log(`[r7][history] rows=${mountList.versions.length} baseline_id=${baseline.id}`);
});

// ── 6. canvas-text-version-confirm ─────────────────────────────────────

test("【编辑器·版本】canvas-text-version-confirm：历史行铅笔 → 命名框 → 填标题/备注 → PATCH(200) → SQLite 行更新 → 刷新清单 + 新标题上屏", async ({
  page,
}) => {
  const title = `R7 命名 ${crypto.randomUUID().slice(0, 8)}`;
  const note = `R7 备注 ${crypto.randomUUID().slice(0, 8)}`;

  await bootWorkspace(page);
  const { relativePath, card } = await createTextCardViaUi(page);
  const mountList = await openEditorWithVersionList(page, card, relativePath);
  const baseline = mountList.versions[0];
  expect(baseline.origin).toBe("initial");

  // 入口：历史行铅笔（第一行＝最新＝基线）
  const menu = await openHistoryMenu(page);
  const firstRow = menu.locator(":scope > div").first();
  await expect(firstRow).toContainText("初始版本");
  await firstRow.locator('[data-action-ui-id="canvas-text-version-rename"]').click();

  const dialog = page.locator('[data-action-ui-id="canvas-text-version-dialog"]');
  await expect(dialog).toBeVisible();
  const titleInput = dialog.locator('[data-action-ui-id="canvas-text-version-title"]');
  const noteInput = dialog.locator('[data-action-ui-id="canvas-text-version-note"]');
  const confirmButton = dialog.locator('[data-action-ui-id="canvas-text-version-confirm"]');
  await expect(titleInput).toHaveAttribute("placeholder", "初始版本");
  await titleInput.fill(title);
  await noteInput.fill(note);

  // hop 1-3：确认 → PATCH 200 → 服务端 update 写 SQLite
  const patchPromise = waitForVersionPatch(page, baseline.id);
  const refreshPromise = waitForVersionList(page, relativePath);
  await confirmButton.click();
  const patchResponse = await patchPromise;
  expect(patchResponse.status()).toBe(200);
  const patchBody = (await patchResponse.json()) as VersionRow;
  expect(patchBody.id).toBe(baseline.id);
  expect(patchBody.title).toBe(title);
  expect(patchBody.note).toBe(note);
  expect(patchBody.noteSource).toBe("manual");
  await expect(dialog).toBeHidden();

  // hop 3（末跳写盘）：SQLite `text_document_versions` 行已改
  await expect
    .poll(() => readVersionRow(baseline.id)?.title, { timeout: 10_000 })
    .toBe(title);
  const row = readVersionRow(baseline.id);
  expect(row?.note).toBe(note);
  expect(row?.note_source).toBe("manual");

  // hop 4：refresh GET 200 → 清单重渲
  const refreshResponse = await refreshPromise;
  expect(refreshResponse.status()).toBe(200);
  const refreshed = (await refreshResponse.json()) as VersionListResult;
  const refreshedRow = refreshed.versions.find((item) => item.id === baseline.id);
  expect(refreshedRow?.title).toBe(title);

  // 末跳（UI）：重开历史，行标签换成新标题
  const reopened = await openHistoryMenu(page);
  await expect(reopened.locator(":scope > div").first()).toContainText(title);

  console.log(`[r7][confirm] db=${WORKSPACE_DB} version_id=${baseline.id} title=${title}`);
  console.log(`[r7][confirm] patch_url=${patchResponse.url()}`);
});

// ── 7. canvas-text-version-ai-note ─────────────────────────────────────

test("【编辑器·版本】canvas-text-version-ai-note：命名框点 AI → POST summarize(201) → 回执 title/note → 两格被填", async ({
  page,
}) => {
  const marker = `r7ai-${crypto.randomUUID().slice(0, 8)}`;
  await bootWorkspace(page);
  const { nodeId, relativePath, absPath, card } = await createTextCardViaUi(page);
  await openEditorWithVersionList(page, card, relativePath);

  // 前置：写一笔并落盘 → 存一个版本（AI 摘要要有非空正文/差异可讲）
  await typeIntoEditor(page, marker);
  await expect.poll(() => readTextFile(absPath), { timeout: 10_000 }).toContain(marker);
  const saveButton = page.locator('[data-action-ui-id="canvas-text-version-save"]');
  const savePromise = waitForVersionSave(page, relativePath, nodeId);
  const saveRefreshPromise = waitForVersionList(page, relativePath);
  await saveButton.click();
  const saveResponse = await savePromise;
  expect(saveResponse.status()).toBe(201);
  const saved = (await saveResponse.json()) as VersionSaveResult;
  const savedVersion = saved.version;
  expect(savedVersion.origin).toBe("manual");
  const saveRefresh = await saveRefreshPromise;
  expect(saveRefresh.status()).toBe(200);
  const afterSave = (await saveRefresh.json()) as VersionListResult;
  expect(afterSave.versions[0]?.id).toBe(savedVersion.id);

  // 入口：历史第一行（最新＝刚存的版本）的铅笔 → 命名框
  const menu = await openHistoryMenu(page);
  const firstRow = menu.locator(":scope > div").first();
  const expectedLabel = `版本 ${afterSave.versions.length}`;
  await expect(firstRow).toContainText(expectedLabel);
  await firstRow.locator('[data-action-ui-id="canvas-text-version-rename"]').click();

  const dialog = page.locator('[data-action-ui-id="canvas-text-version-dialog"]');
  await expect(dialog).toBeVisible();
  const titleInput = dialog.locator('[data-action-ui-id="canvas-text-version-title"]');
  const noteInput = dialog.locator('[data-action-ui-id="canvas-text-version-note"]');
  const aiButton = dialog.locator('[data-action-ui-id="canvas-text-version-ai-note"]');
  await expect(titleInput).toHaveAttribute("placeholder", expectedLabel);

  // hop 1-3：点 AI → POST /api/files/versions/summarize 201 → 回执 title/note
  const summarizePromise = waitForVersionSummarize(page);
  await aiButton.click();
  const summarizeResponse = await summarizePromise;
  expect(summarizeResponse.status()).toBe(201);
  const summarizeRequest = parseJsonBody(summarizeResponse.request());
  expect(summarizeRequest?.path).toBe(relativePath);
  expect(summarizeRequest?.versionId).toBe(savedVersion.id);
  const summary = (await summarizeResponse.json()) as VersionSummary;
  expect(typeof summary.title).toBe("string");
  expect(summary.title.length).toBeGreaterThan(0);
  expect(typeof summary.note).toBe("string");
  expect(summary.note.length).toBeGreaterThan(0);

  // hop 4（末跳）：对话框两格被 AI 回执填上（noteSource 转 ai）
  await expect(titleInput).toHaveValue(summary.title);
  await expect(noteInput).toHaveValue(summary.note);
  await expect(aiButton).toHaveText("AI 一键填写"); // generating 结束

  console.log(`[r7][ai-note] summarize_url=${summarizeResponse.url()}`);
  console.log(`[r7][ai-note] summary_title=${summary.title} summary_note=${summary.note}`);
});

// ── 批次 13 追加（append-only）：P-506 用户可见格（回原样清脏）──────────────
//
// 依据：`W4-B11-CONTROL-RECEIPT.md` §4（D1：改回原样不清脏）＋ 修复后的
// `src/versions/textVersionDirty.test.tsx`（P-506 回归）＋
// `W4-B13-CONTROL-TEST-DISPATCH-SPEC.md` §5.1。
// ★ `CONTENT_SETTLE_DEBOUNCE_MS` 在 `src/versions/textVersionDirty.ts` 是模块私有
//   （未导出），本单 test-only 不改产品码，故按符号名复制一份。
//
// 负向可红点（给 e1）：把 `useVersionBaselineDirtySync` 的 effect 依赖表里的 `dirty`
// 删掉（退回 P-506 之前的形状）⇒ 退回原样后保存钮仍 enabled、「当前」不回来，本条红。

const CONTENT_SETTLE_DEBOUNCE_MS = 300;
/** 静默观察窗（防抖 + 余量）：反向格要证明「等够了也不清脏」。 */
const SETTLE_OBSERVE_MS = CONTENT_SETTLE_DEBOUNCE_MS + 250;

test("@b13 @real P-506 用户可见：编辑→保存钮可用/无「当前」；逐字退回最新版→禁用/「当前」回；仍不同不误清；全程 0 次版本保存", async ({
  page,
}) => {
  const editMarker = "B13-EDIT";
  const stillDiffMarker = "B13-STILL-DIFF";

  await bootWorkspace(page);
  const { nodeId, relativePath, card } = await createTextCardViaUi(page);
  await openEditorWithVersionList(page, card, relativePath);

  let versionSaves = 0;
  page.on("request", (request) => {
    if (request.method() !== "POST") return;
    if (pathnameOf(request.url()).endsWith("/api/files/versions")) versionSaves += 1;
  });

  const saveButton = page.locator('[data-action-ui-id="canvas-text-version-save"]');

  // 初始：正文＝最新版 ⇒ 保存钮禁用「没有新的修改」；历史菜单有「当前」标。
  await expect(saveButton).toBeDisabled();
  await expect(saveButton).toHaveAttribute("title", "没有新的修改");
  let menu = await openHistoryMenu(page);
  await expect(menu, "初始态历史清单应有「当前」标").toContainText("当前");
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);

  // 编辑一笔：保存钮可用；「当前」标消失。
  await typeIntoEditor(page, editMarker);
  await expect(saveButton).toBeEnabled();
  await expect(saveButton).toHaveAttribute("title", "保存版本");
  menu = await openHistoryMenu(page);
  await expect(menu, "改过之后不应再显示「当前」").not.toContainText("当前");
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);

  // 逐字退回最新版（删掉刚输入的字符）⇒ 300ms 静默窗后对账重跑：禁用＋「当前」回来。
  const content = page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
  await content.click();
  for (let count = 0; count < editMarker.length; count += 1) {
    await page.keyboard.press("Backspace");
  }
  await expect
    .poll(async () => await saveButton.isDisabled(), {
      timeout: 8_000,
      message: "正文已逐字回到最新版，保存钮仍未禁用（P-506 对账没重跑）",
    })
    .toBe(true);
  await expect(saveButton).toHaveAttribute("title", "没有新的修改");
  menu = await openHistoryMenu(page);
  await expect(menu, "回到最新版后「当前」标应回来").toContainText("当前");
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);

  // 反向：正文仍与最新版不同 ⇒ 静默窗口后不得误清。
  await typeIntoEditor(page, stillDiffMarker);
  await page.waitForTimeout(SETTLE_OBSERVE_MS);
  await expect(saveButton, "正文仍不同，保存钮不该被禁用").toBeEnabled();
  menu = await openHistoryMenu(page);
  await expect(menu, "正文仍不同，不该误亮「当前」").not.toContainText("当前");
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);

  expect(versionSaves, "本用例没有点「保存版本」，版本保存请求数应为 0").toBe(0);
  console.log(`[b13][p506] node=${nodeId} path=${relativePath} version_saves=${versionSaves}`);
});
