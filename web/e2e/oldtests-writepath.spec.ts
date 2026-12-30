import { expect, test, type Locator, type Page } from "@playwright/test";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import {
  CANVAS_JSON,
  GATEWAY_BASE,
  bootWorkspace,
  doubleClickBlankSpot,
  nodeCards,
} from "./helpers/realKit";

/** Playwright 的响应对象（与全局 fetch 的 `Response` 区分：本文件两者都用）。 */
type PlaywrightResponse = import("@playwright/test").Response;

/**
 * 旧测试重写 · Phase 1：四条**画布写盘路径**（W-095＝W-247 / W-129 / W-130 / W-144）。
 *
 * ## 这条 spec 证什么、不证什么
 *
 * **证**（真栈：`server.entry.main` ＋ 真 vite ＋ 真 HTTP ＋ 真 SQLite ＋ 真磁盘）：
 * 1. **Escape 关编辑器并冲草稿**：编辑器里输入未落盘改动 → 按 Escape → 关闭编辑器
 *    → `POST /api/canvas/text-node`（`mode:"replace"`）→ 盘上 `.md` 含这一笔。
 * 2. **连线落盘**：真 React Flow 从 A 的 source 手柄拖到 B 的 target 手柄 →
 *    `POST /api/canvas` 201 → `canvas.json` 新增边，id＝`source->target`。
 * 3. **Delete 删节点**：选中节点按 Delete → `POST /api/canvas` 201 →
 *    `canvas.json` 节点消失、挂接边一并消失、`deletionIntent` 举证字段在。
 * 4. **键盘 Ctrl+Z / Ctrl+Shift+Z**：真画布建卡 → 拖动（保证撤销栈有确定条目）→
 *    Ctrl+Z 撤销落盘 → Ctrl+Shift+Z 重做落盘；焦点在输入框里按 Ctrl+Z 不动画布、
 *    不产生整份保存。
 *
 * **不证 / 已知边界**：
 * - **Backspace 删节点**与 Delete 共用 React Flow 的 `deleteKeyCode` 数组
 *   （`CanvasView.tsx` 的 `deleteKeyCode={["Backspace", "Delete"]}`）；本 spec 按派单
 *   只真按 Delete，不把"同一个数组里的另一格"写成已验。
 * - 删除只验 `canvas.json` 的节点/边；**不验** `.md` 文件是否被回收（删除路径不碰正文文件）。
 * - 连线只验"合法连线落盘"；`isValidConnection` 的拒绝支（自连/重复边/group 端点）
 *   不在本 spec（旧单测已覆盖规则本身）。
 * - 不测多窗口广播、不测冲突重取、不碰 GPU。
 *
 * ## 环境（runner 必须给；缺一即红，拒绝猜数据根）
 *
 * - `E2E_BASE_URL=http://localhost:5310`（vite）
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8970`（`server.entry.main`，**不是** `create_app`）
 * - `E2E_CANVAS_JSON=<ROOT>/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=<ROOT>`（预留根
 *   `C:\Users\<user>\AppData\Local\Temp\e1-verify-R\writepath`）
 *
 * ## 隔离与两跑
 *
 * - `beforeAll` 显式拒绝：env 缺失、隔离根不在预留根下、工作区库不存在。
 * - `beforeEach` 走**真 HTTP**（`GET /api/canvas` → `POST /api/canvas` ＋ 全量
 *   `deletionIntent`/`highBlastConfirmed`）清空画布——**同根连续两跑从同一张白纸开始**；
 *   不直接改盘（服务端内存缓存与写漏斗走同一条路）。
 *
 * ## 运行时机
 *
 * ★ 本文件写于 G1（B1 成功支）仍在 GPU 跑的时候：**只做静态 `--list`，不起栈、不跑**。
 *   等 e1 明确"G1 收工"后，才在同一根上跑两遍。
 *
 * ## 预判（写 spec 时的代码事实，跑后以真实红绿为准）
 *
 * - W-129 / W-130 / W-144：预期**绿**（真 React Flow 手势 + 真队列 + 真落盘）。
 * - W-095＝W-247：当前代码**预期红**——`FullscreenShell` 的 `handlePanelKeyDown`
 *   对**所有键**（含 Escape）`stopPropagation()`，而 `useEscapeClose` 挂在
 *   `document` 冒泡上；焦点在 `.cm-content` 里时 Escape 到不了 document ⇒ 编辑器
 *   关不掉、也就不会 flush。本条按**正确行为**断言并保持红，归因写进报告。
 */

// ── 具名常量（禁止魔法值；出处写在名字旁边）────────────────────────────────

/** `server/app.py` 的整份画布路由（`@app.post("/api/canvas", 201)`）。 */
const CANVAS_API_PATH = "/api/canvas";
/** `server/app.py` 的建/改文本节点路由（`@app.post("/api/canvas/text-node", 201)`）。 */
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
/** `useCanvasDocument.ts` 的 `onConnect`：边 id＝`${source}->${target}`。 */
const EDGE_ID_SEPARATOR = "->";
/** `canvas/constants.ts` 的 `DEFAULT_EDGE_TYPE`。 */
const DEFAULT_EDGE_TYPE = "default";
/** `canvas/constants.ts` 的 `DELETION_INTENT_VERSION`。 */
const DELETION_INTENT_VERSION = 1;
/** `canvasClient.ts` 的写者序号头（服务端据此认"渲染端写者"）。 */
const WRITER_REVISION_HEADER = "x-stardust-canvas-writer-revision";
/** `canvasClient.ts` 的版本凭证头（整份保存必须带回，否则 409）。 */
const CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version";
const CANVAS_VERSION_HEADER = "x-stardust-canvas-version";
/** 建节点/整份保存成功码（`server/app.py` 的 `status.HTTP_201_CREATED`）。 */
const CREATED_STATUS = 201;
/** 版本凭证不符（`CANVAS_STALE_VERSION_REJECTED`）；beforeEach 清画布时重读重试。 */
const STALE_VERSION_STATUS = 409;
/** 清画布最多试几轮：上一页面关闭时的 `beforeunload` 保存可能与 reset 抢版本凭证。 */
const RESET_MAX_ATTEMPTS = 5;
const RESET_RETRY_DELAY_MS = 100;
/** 在防抖窗内取证：`useDebouncedDraftSave.ts` 的防抖是 800ms，等 200ms 仍应
 *  "盘上不含这一笔"——证明后面的写是关前冲出，不是防抖到点。 */
const PRE_FLUSH_WAIT_MS = 200;
/** 证明"没有发生保存"的观察窗：大于 `SAVE_DEBOUNCE_MS` 与队列往返。 */
const QUIET_WINDOW_MS = 1_200;
/** React Flow 在 Windows 的加选键（`multiSelectionKeyCode` 缺省）。 */
const MULTI_SELECT_KEY = "Control";
/** W-144 的两次拖动量：第一次建**确定的历史基线**，第二次才是撤销条目。 */
const BASELINE_DRAG = { x: 60, y: 40 } as const;
const UNDO_DRAG = { x: 90, y: 60 } as const;

/** 预设落点：每个用例的 beforeEach 都会清空画布，落点逐跑相同。 */
const FIXED_POSITIONS = {
  editorCard: { x: 280, y: 320 },
  // 两张卡错开 y：连线是斜线，`<path>` 的包围盒两个方向都非零（水平线的盒高为 0，
  // 有些可见性判据会把 0 高判成"看不见"——那是判据问题，不是线没画出来）。
  connectSource: { x: 220, y: 320 },
  connectTarget: { x: 820, y: 420 },
  deleteAnchor: { x: 220, y: 320 },
  deleteTarget: { x: 820, y: 420 },
} as const;

/** 预留隔离根的后缀（规范化后比较；`e1-verify-R/writepath`）。 */
const ISOLATION_ROOT_SUFFIX = "e1-verify-r/writepath";

const GATEWAY = (process.env.E2E_GATEWAY_URL ?? GATEWAY_BASE).replace(/\/+$/, "");
const CANVAS_DIR = path.dirname(CANVAS_JSON);

// ── 文档形状（只声明本 spec 读/断言的字段）────────────────────────────────

interface CanvasPosition {
  x: number;
  y: number;
}

interface CanvasNodeOnDisk {
  id?: string;
  type?: string;
  positions?: Record<string, CanvasPosition>;
  size?: { width?: number; height?: number };
  data?: Record<string, unknown>;
}

interface CanvasEdgeOnDisk {
  id?: string;
  source?: string;
  target?: string;
  type?: string;
  data?: Record<string, unknown>;
}

interface CanvasDocumentOnDisk {
  version?: number;
  mode?: string;
  nodes: CanvasNodeOnDisk[];
  edges: CanvasEdgeOnDisk[];
  hiddenAssetIds?: string[];
}

interface TextNodeReceipt {
  nodeId?: string;
  path?: string;
  created?: boolean;
}

interface CreatedTextCard {
  nodeId: string;
  relativePath: string;
  absPath: string;
}

// ── 环境与隔离硬边界 ─────────────────────────────────────────────────────

function normalizeForCompare(value: string): string {
  return path.resolve(value).replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

/** 派生子路径必须严格落在隔离根下（根本身与越界都算违规）。 */
function assertUnderIsolationRoot(label: string, candidate: string): void {
  const root = normalizeForCompare(process.env.E2E_ISOLATION_ROOT ?? "");
  const resolved = normalizeForCompare(candidate);
  const relative = path.relative(root, resolved);
  if (
    relative === "" ||
    relative === ".." ||
    relative.startsWith(`..${path.sep}`) ||
    path.isAbsolute(relative)
  ) {
    throw new Error(`${label} 不在隔离根下：${candidate}（隔离根 ${root}）——拒绝读写真实数据`);
  }
}

test.describe.configure({ mode: "default", timeout: 120_000 });

test.beforeAll(() => {
  const required = [
    ["E2E_BASE_URL", (process.env.E2E_BASE_URL ?? "").trim()],
    ["E2E_GATEWAY_URL", (process.env.E2E_GATEWAY_URL ?? "").trim()],
    ["E2E_CANVAS_JSON", (process.env.E2E_CANVAS_JSON ?? "").trim()],
    ["E2E_ISOLATION_ROOT", (process.env.E2E_ISOLATION_ROOT ?? "").trim()],
  ] as const;
  const missing = required.filter(([, value]) => value === "").map(([name]) => name);
  if (missing.length > 0) {
    throw new Error(
      `缺少隔离环境变量：${missing.join("、")}——拒绝猜数据根（会写到真实 workspace/DB）`,
    );
  }
  const isolationRoot = normalizeForCompare(process.env.E2E_ISOLATION_ROOT ?? "");
  if (!isolationRoot.endsWith(ISOLATION_ROOT_SUFFIX)) {
    throw new Error(
      `E2E_ISOLATION_ROOT 不是预留根（应落在 .../${ISOLATION_ROOT_SUFFIX}）：${isolationRoot}`,
    );
  }
  const workspace = path.dirname(path.resolve(CANVAS_JSON));
  assertUnderIsolationRoot("workspace", workspace);
  assertUnderIsolationRoot("canvas.json", CANVAS_JSON);
  const workspaceDb = path.join(workspace, ".stardust", "index.sqlite");
  if (!fs.existsSync(workspaceDb)) {
    throw new Error(`工作区库不存在：${workspaceDb}（网关没起，或 STARDUST 数据根与工作区没对上）`);
  }
  console.log(`[writepath][isolation] root=${isolationRoot}`);
  console.log(`[writepath][isolation] workspace=${workspace}`);
  console.log(`[writepath][isolation] gateway=${GATEWAY}`);
});

// ── 盘上读 / 网关读写（全部真 HTTP）──────────────────────────────────────

function readCanvasOnDisk(): CanvasDocumentOnDisk | null {
  try {
    return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as CanvasDocumentOnDisk;
  } catch {
    return null;
  }
}

function nodeOnDisk(nodeId: string): CanvasNodeOnDisk | undefined {
  return (readCanvasOnDisk()?.nodes ?? []).find((node) => node.id === nodeId);
}

function edgeOnDisk(edgeId: string): CanvasEdgeOnDisk | undefined {
  return (readCanvasOnDisk()?.edges ?? []).find((edge) => edge.id === edgeId);
}

function nodePositionOnDisk(nodeId: string): CanvasPosition | null {
  const position = nodeOnDisk(nodeId)?.positions?.workflow;
  return typeof position?.x === "number" && typeof position?.y === "number"
    ? { x: position.x, y: position.y }
    : null;
}

function positionsClose(left: CanvasPosition, right: CanvasPosition): boolean {
  return Math.abs(left.x - right.x) < 0.5 && Math.abs(left.y - right.y) < 0.5;
}

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

function parseJsonBody(request: { postData(): string | null }): Record<string, unknown> | null {
  const raw = request.postData();
  if (raw === null) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

async function gatewayReadCanvas(): Promise<{
  document: CanvasDocumentOnDisk;
  version: string | null;
}> {
  const response = await fetch(`${GATEWAY}${CANVAS_API_PATH}`);
  expect(response.status, "setup: GET /api/canvas").toBe(200);
  return {
    document: (await response.json()) as CanvasDocumentOnDisk,
    version: response.headers.get(CANVAS_VERSION_HEADER),
  };
}

interface DeletionIntentPayload {
  version: number;
  operationId: string;
  removedNodeIds: string[];
  removedEdgeIds: string[];
  highBlastConfirmed?: boolean;
}

function canvasSaveBody(
  canvas: CanvasDocumentOnDisk,
  deletionIntent?: DeletionIntentPayload,
): Record<string, unknown> {
  return deletionIntent === undefined
    ? ({ ...canvas } as unknown as Record<string, unknown>)
    : ({ ...canvas, deletionIntent } as unknown as Record<string, unknown>);
}

async function gatewaySaveCanvas(
  canvas: CanvasDocumentOnDisk,
  version: string | null,
  deletionIntent?: DeletionIntentPayload,
): Promise<Response> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    [WRITER_REVISION_HEADER]: String(Date.now() * 1000),
  };
  if (version !== null) headers[CANVAS_BASE_VERSION_HEADER] = version;
  return fetch(`${GATEWAY}${CANVAS_API_PATH}`, {
    method: "POST",
    headers,
    body: JSON.stringify(canvasSaveBody(canvas, deletionIntent)),
  });
}

/** 走真 HTTP 清空隔离画布（服务端缓存与写漏斗走同一条路）。
 *
 * Why 重试：上一用例的页面关闭时 `useCanvasDocument` 的 `beforeunload` 处理器会
 * `buildAndEnqueue()` ＋ `flushPendingNow()`（fire-and-forget）。那一发可能在
 * 本轮 `GET`（领版本）与 `POST`（清空）之间落地，把本轮版本凭证顶旧 ⇒ 409。
 * 这不是产品行为，是测试基建的已知竞态；重读版本再清一次即可。 */
async function resetCanvasForSuite(): Promise<void> {
  let lastStatus = 0;
  let lastBody = "";
  for (let attempt = 1; attempt <= RESET_MAX_ATTEMPTS; attempt += 1) {
    const { document, version } = await gatewayReadCanvas();
    const nodes = Array.isArray(document.nodes) ? document.nodes : [];
    const edges = Array.isArray(document.edges) ? document.edges : [];
    if (nodes.length === 0 && edges.length === 0) return;
    const removedNodeIds = nodes
      .map((node) => node.id)
      .filter((id): id is string => typeof id === "string");
    const removedEdgeIds = edges
      .map((edge) => edge.id)
      .filter((id): id is string => typeof id === "string");
    const response = await gatewaySaveCanvas(
      { ...document, nodes: [], edges: [] },
      version,
      {
        version: DELETION_INTENT_VERSION,
        operationId: `writepath-reset-${Date.now()}-${attempt}`,
        removedNodeIds,
        removedEdgeIds,
        highBlastConfirmed: true,
      },
    );
    lastStatus = response.status;
    if (lastStatus === CREATED_STATUS) return;
    lastBody = await response.text();
    if (lastStatus !== STALE_VERSION_STATUS) {
      throw new Error(`beforeEach 清空画布被拒：${lastStatus} ${lastBody}`);
    }
    await new Promise((resolve) => setTimeout(resolve, RESET_RETRY_DELAY_MS));
  }
  throw new Error(
    `beforeEach 清空画布连续 ${RESET_MAX_ATTEMPTS} 轮版本不符（最后一次 ${lastStatus}）：${lastBody}`,
  );
}

// ── 真网关 setup ─────────────────────────────────────────────────────────

async function createTextCardViaGateway(
  content: string,
  position: { x: number; y: number },
): Promise<CreatedTextCard> {
  const response = await fetch(`${GATEWAY}${TEXT_NODE_API_PATH}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, position }),
  });
  expect(response.status, "setup: POST /api/canvas/text-node").toBe(CREATED_STATUS);
  const payload = (await response.json()) as TextNodeReceipt;
  expect(typeof payload.nodeId).toBe("string");
  expect(typeof payload.path).toBe("string");
  const nodeId = payload.nodeId as string;
  const relativePath = payload.path as string;
  expect(nodeId).not.toBe("");
  expect(relativePath).toMatch(/\.md$/);
  return {
    nodeId,
    relativePath,
    absPath: path.join(CANVAS_DIR, relativePath),
  };
}

/** 在盘上补一条边（真 HTTP；删除用例的前置，不是被测动作）。 */
async function appendEdgeOnDisk(sourceId: string, targetId: string): Promise<string> {
  const { document, version } = await gatewayReadCanvas();
  const edgeId = `${sourceId}${EDGE_ID_SEPARATOR}${targetId}`;
  document.edges = [
    ...document.edges,
    { id: edgeId, source: sourceId, target: targetId, type: DEFAULT_EDGE_TYPE, data: {} },
  ];
  const response = await gatewaySaveCanvas(document, version);
  expect(response.status, "setup: 盘上补一条边").toBe(CREATED_STATUS);
  return edgeId;
}

// ── 页面 helpers ─────────────────────────────────────────────────────────

/** 起页 + 等壳 + 等首屏 `GET /api/canvas` 落地 + 等画布水合
 *  （页卡数＝盘上节点数，防止旧卡/空画布抢在新动作之前）。 */
async function bootCanvasReady(page: Page): Promise<void> {
  const canvasLoaded = page
    .waitForResponse(
      (response) =>
        response.request().method() === "GET" &&
        pathnameOf(response.url()).endsWith(CANVAS_API_PATH),
      { timeout: 20_000 },
    )
    .catch(() => null);
  await bootWorkspace(page);
  await canvasLoaded;
  const expected = readCanvasOnDisk()?.nodes.length ?? 0;
  if (expected > 0) {
    await expect.poll(() => nodeCards(page).count(), { timeout: 20_000 }).toBe(expected);
  }
}

/** 双击卡体 → 全屏编辑器；读盘闸未就绪时重试（判据在 `TextNode.isTextEditorContentReady`）。 */
async function openTextEditor(page: Page, nodeId: string): Promise<Locator> {
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();
  const body = card.locator('[data-testid="canvas-text-node-body"]');
  await expect(body).toBeVisible();
  const dialog = page.locator('[role="dialog"][aria-label="文本编辑"]');
  for (let attempt = 0; attempt < 5; attempt += 1) {
    await body.dblclick();
    const opened = await dialog
      .waitFor({ state: "visible", timeout: 800 })
      .then(() => true)
      .catch(() => false);
    if (opened) return dialog;
  }
  await expect(dialog).toBeVisible({ timeout: 5_000 });
  return dialog;
}

function textEditorContent(page: Page): Locator {
  return page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
}

/** React Flow 的边是一条 SVG `<g>` 包着的 `<path>`。
 *
 * ★ 判据不能拿 `<g>` 的 `toBeVisible()`：`<g>` 自身没有盒模型，Playwright 会回
 * `hidden`；水平线的 `<path>` 盒高也可能是 0（2026-10-18 首跑实测：`<g data-testid=
 * "rf__edge-…">` 在 DOM 里、`data-id` 也对，但判 hidden）。故用**挂载 + 有 `d`**：
 * `<g>` 存在且 `data-id` 逐字对，`<path>` 存在且 `d` 非空——证明边真被画出来。 */
function edgeGroup(page: Page, edgeId: string): Locator {
  return page.locator(`[data-testid="rf__edge-${edgeId}"]`);
}

async function expectEdgeRendered(page: Page, edgeId: string): Promise<void> {
  const group = edgeGroup(page, edgeId);
  await expect(group).toHaveCount(1);
  await expect(group).toHaveAttribute("data-id", edgeId);
  const path_ = group.locator(".react-flow__edge-path");
  await expect(path_).toHaveCount(1);
  await expect(path_).toHaveAttribute("d", /\S/);
}

/** 等一发 `POST /api/canvas/text-node`，请求体带本次身份（nodeId ＋ 可选 marker）。 */
function waitForTextNodePost(
  page: Page,
  nodeId: string,
  marker?: string,
): Promise<PlaywrightResponse> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith(TEXT_NODE_API_PATH)) return false;
      const body = parseJsonBody(response.request());
      if (body?.nodeId !== nodeId) return false;
      if (marker === undefined) return true;
      return typeof body.content === "string" && body.content.includes(marker);
    },
    { timeout: 20_000 },
  );
}

/** 等一发整份画布保存，谓词读请求体（本次身份必须带进谓词）。 */
function waitForCanvasSave(
  page: Page,
  predicate: (body: Record<string, unknown>) => boolean,
): Promise<PlaywrightResponse> {
  return page.waitForResponse(
    (response) => {
      if (response.request().method() !== "POST") return false;
      if (!pathnameOf(response.url()).endsWith(CANVAS_API_PATH)) return false;
      const body = parseJsonBody(response.request());
      return body !== null && predicate(body);
    },
    { timeout: 20_000 },
  );
}

function nodePositionInSaveBody(
  body: Record<string, unknown>,
  nodeId: string,
): CanvasPosition | null {
  const nodes = Array.isArray(body.nodes) ? body.nodes : [];
  const node = nodes.find(
    (candidate) =>
      typeof candidate === "object" &&
      candidate !== null &&
      (candidate as { id?: unknown }).id === nodeId,
  ) as { positions?: Record<string, CanvasPosition> } | undefined;
  const position = node?.positions?.workflow;
  return typeof position?.x === "number" && typeof position?.y === "number"
    ? { x: position.x, y: position.y }
    : null;
}

function nodeIdsInSaveBody(body: Record<string, unknown>): string[] {
  const nodes = Array.isArray(body.nodes) ? body.nodes : [];
  return nodes
    .map((candidate) =>
      typeof candidate === "object" && candidate !== null
        ? (candidate as { id?: unknown }).id
        : undefined,
    )
    .filter((id): id is string => typeof id === "string");
}

function edgeIdsInSaveBody(body: Record<string, unknown>): string[] {
  const edges = Array.isArray(body.edges) ? body.edges : [];
  return edges
    .map((candidate) =>
      typeof candidate === "object" && candidate !== null
        ? (candidate as { id?: unknown }).id
        : undefined,
    )
    .filter((id): id is string => typeof id === "string");
}

function deletionIntentInBody(body: Record<string, unknown>): Record<string, unknown> | null {
  const intent = body.deletionIntent;
  return typeof intent === "object" && intent !== null
    ? (intent as Record<string, unknown>)
    : null;
}

/** 真 React Flow 连线：从手柄中心拖到另一只手柄中心。
 *
 * Why 手工 mouse 序列而不是 `dragTo`：React Flow 走 pointer 事件，HTML5 drag 事件
 * 不会触发连线状态机。起点先用 `elementFromPoint` 证明命中的真是手柄——固定像素
 * 在缩放/测量未稳时会落到卡片或画布上，失败现场会很难读。 */
async function dragHandleToHandle(
  page: Page,
  source: Locator,
  target: Locator,
): Promise<void> {
  await expect(source).toBeVisible();
  await expect(target).toBeVisible();
  const sourceBox = await source.boundingBox();
  const targetBox = await target.boundingBox();
  if (sourceBox === null || targetBox === null) {
    throw new Error("连线前置失败：拿不到手柄包围盒");
  }
  const start = {
    x: sourceBox.x + sourceBox.width / 2,
    y: sourceBox.y + sourceBox.height / 2,
  };
  const end = {
    x: targetBox.x + targetBox.width / 2,
    y: targetBox.y + targetBox.height / 2,
  };
  const hit = await page.evaluate(
    ({ x, y }) => {
      const element = document.elementFromPoint(x, y);
      return {
        isHandle: element?.classList.contains("react-flow__handle") ?? false,
        className: typeof element?.className === "string" ? element.className : "",
        tag: element?.tagName ?? null,
      };
    },
    start,
  );
  expect(hit.isHandle, `连线起点不是 React Flow 手柄：${JSON.stringify(hit)}`).toBe(true);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  // 先挪出阈值再直奔目标：React Flow 的 connectionDragThreshold 缺省 1px。
  await page.mouse.move(start.x + 8, start.y, { steps: 2 });
  await page.mouse.move(end.x, end.y, { steps: 12 });
  await page.mouse.up();
}

/** 找一个不与任何卡相交的 viewport 空点并双击（建卡入口）。 */
async function openAddTextMenu(page: Page): Promise<void> {
  await doubleClickBlankSpot(page);
  await expect(page.locator('[data-action-ui-id="canvas.add-node-menu"]')).toBeVisible();
}

/** 真鼠标拖卡：从卡片中心拖 `delta`（React Flow 的拖动阈值远小于这两个量）。 */
async function dragCardBy(
  page: Page,
  card: Locator,
  delta: { x: number; y: number },
): Promise<void> {
  const box = await card.boundingBox();
  if (box === null) throw new Error("拖拽前置失败：拿不到卡片包围盒");
  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + delta.x, startY + delta.y, { steps: 12 });
  await page.mouse.up();
}

// ── 每个用例从同一张白纸开始（同根两跑也成立）──────────────────────────────
test.beforeEach(async () => {
  await resetCanvasForSuite();
});

// ────────────────────────────────────────────────────────────────────────────
// 1. W-095＝W-247：Escape 关编辑器并冲未落盘草稿
//
// 入口：双击文本卡体 → 编辑器；在 `.cm-content` 里输入 marker（800ms 防抖未到）。
// 中间：按 Escape → `FullscreenShell.useEscapeClose`（document 冒泡）→ `handleClose`
//       → `decideFullscreenCloseAction`（userEdited=true）→ `flushDraftSave()`
//       → `TextNode.persistMarkdownDraft` → `POST /api/canvas/text-node`。
// 末跳：编辑器关闭；201 回执 `{nodeId, content 含 marker, mode:"replace"}`；
//       盘上 `.md` 含 marker。
//
// ★ 正确行为断言：焦点在编辑器里时 Escape 也必须关（当前代码预期红，见文件头预判）。
// ────────────────────────────────────────────────────────────────────────────
test("【旧测重写·写盘】W-095＝W-247 Escape 关编辑器：未落盘改动 → Escape → flush POST text-node(201) → .md 含内容", async ({
  page,
}) => {
  const marker = `writepath-esc-${crypto.randomUUID().slice(0, 8)}`;
  const created = await createTextCardViaGateway("\n", FIXED_POSITIONS.editorCard);
  await bootCanvasReady(page);
  const dialog = await openTextEditor(page, created.nodeId);

  const content = textEditorContent(page);
  await expect(content).toBeVisible();
  await content.click();
  await page.keyboard.type(marker);
  await expect(content).toContainText(marker);

  // 防抖窗内取证：此刻盘上还没有这一笔，证明后面的写是"Escape 关前冲出"的那一下。
  await page.waitForTimeout(PRE_FLUSH_WAIT_MS);
  const beforeFlush = fs.existsSync(created.absPath)
    ? fs.readFileSync(created.absPath, "utf8")
    : "";
  expect(beforeFlush, "动笔后 200ms（<800ms 防抖）盘上不应已有 marker").not.toContain(marker);

  // 监听先挂：Escape 若真走了关闭路径，这一发必定出现。
  const flushPromise = waitForTextNodePost(page, created.nodeId, marker).catch(
    (error: unknown) => {
      console.log(
        `[writepath][escape] flush POST 未出现：${
          error instanceof Error ? error.message.split("\n")[0] : String(error)
        }`,
      );
      return null;
    },
  );

  await page.keyboard.press("Escape");
  const closed = await dialog
    .waitFor({ state: "hidden", timeout: 5_000 })
    .then(() => true)
    .catch(() => false);
  const flushResponse = await flushPromise;

  // 两条软断言一起留证：关闭与 flush 是同一个缺陷的两个面。
  expect.soft(closed, "W-095/W-247：编辑器里有未落盘改动时，Escape 必须关闭编辑器").toBe(true);
  expect.soft(flushResponse, "W-095/W-247：Escape 关闭前必须发出 flush POST").not.toBeNull();
  if (flushResponse === null) return;

  expect(flushResponse.status()).toBe(CREATED_STATUS);
  const flushBody = parseJsonBody(flushResponse.request());
  expect(flushBody?.nodeId).toBe(created.nodeId);
  expect(flushBody?.mode).toBe("replace");
  expect(String(flushBody?.content ?? "")).toContain(marker);

  await expect
    .poll(
      () =>
        fs.existsSync(created.absPath)
          ? fs.readFileSync(created.absPath, "utf8")
          : null,
      { timeout: 20_000 },
    )
    .toContain(marker);

  console.log(`[writepath][escape] node=${created.nodeId} md=${created.absPath}`);
  console.log(`[writepath][escape] flush_url=${flushResponse.url()}`);
});

// ────────────────────────────────────────────────────────────────────────────
// 2. W-129：真 React Flow 连线落盘
//
// 入口：两张文本卡（真网关 setup）→ 页面上从 A 的 source 手柄拖到 B 的 target 手柄。
// 中间：`onConnect` → `isValidConnection`（非自连/非重复/非 group）→ 新边
//       `{id:"<A>-><B>", type:"default"}` 换进本地边表 → `scheduleSave()`
//       （80ms 防抖）→ `buildPersistedCanvasFile` → `POST /api/canvas`。
// 末跳：201 请求体 `edges` 含该边（id/source/target/type 逐键）；盘上 `canvas.json`
//       含该边；页面上 `rf__edge-<id>` 在屏。
// ────────────────────────────────────────────────────────────────────────────
test("【旧测重写·写盘】W-129 连线：A source 手柄拖到 B target → POST /api/canvas(201) → canvas.json 边 id=source->target", async ({
  page,
}) => {
  const stamp = Date.now();
  const sourceCard = await createTextCardViaGateway(
    `连线源 ${stamp}\n`,
    FIXED_POSITIONS.connectSource,
  );
  const targetCard = await createTextCardViaGateway(
    `连线靶 ${stamp}\n`,
    FIXED_POSITIONS.connectTarget,
  );
  const expectedEdgeId = `${sourceCard.nodeId}${EDGE_ID_SEPARATOR}${targetCard.nodeId}`;

  await bootCanvasReady(page);
  const sourceHandle = page.locator(
    `[data-testid="rf__node-${sourceCard.nodeId}"] .react-flow__handle.source`,
  );
  const targetHandle = page.locator(
    `[data-testid="rf__node-${targetCard.nodeId}"] .react-flow__handle.target`,
  );

  const savePromise = waitForCanvasSave(page, (body) =>
    edgeIdsInSaveBody(body).includes(expectedEdgeId),
  );

  // Windows 的加选/缩放修饰键是 Control（React Flow `multiSelectionKeyCode` /
  // `zoomActivationKeyCode` 缺省）。连线本身走 pointer 事件；按住它是按派单口径
  // 保留 Windows 真机姿态，不参与判定。
  await page.keyboard.down(MULTI_SELECT_KEY);
  try {
    await dragHandleToHandle(page, sourceHandle, targetHandle);
  } finally {
    await page.keyboard.up(MULTI_SELECT_KEY);
  }

  const saveResponse = await savePromise;
  expect(saveResponse.status()).toBe(CREATED_STATUS);
  const saveBody = parseJsonBody(saveResponse.request());
  expect(saveBody).not.toBeNull();
  const savedEdges = Array.isArray(saveBody?.edges)
    ? (saveBody.edges as Array<Record<string, unknown>>)
    : [];
  const savedEdge = savedEdges.find((edge) => edge.id === expectedEdgeId);
  expect(savedEdge, "保存请求体里没有本次连线").toBeDefined();
  expect(savedEdge?.source).toBe(sourceCard.nodeId);
  expect(savedEdge?.target).toBe(targetCard.nodeId);
  expect(savedEdge?.type).toBe(DEFAULT_EDGE_TYPE);

  // 末跳 1：页面上的边真渲染出来（`rf__edge-<id>` 挂载 + `data-id` 对 + path 的 `d` 非空）。
  await expectEdgeRendered(page, expectedEdgeId);

  // 末跳 2：盘上 canvas.json 真被覆盖保存。
  await expect.poll(() => edgeOnDisk(expectedEdgeId) !== undefined, { timeout: 20_000 }).toBe(true);
  const onDisk = edgeOnDisk(expectedEdgeId);
  expect(onDisk?.source).toBe(sourceCard.nodeId);
  expect(onDisk?.target).toBe(targetCard.nodeId);
  expect(onDisk?.type).toBe(DEFAULT_EDGE_TYPE);

  console.log(`[writepath][connect] edge=${expectedEdgeId}`);
  console.log(`[writepath][connect] save_url=${saveResponse.url()}`);
});

// ────────────────────────────────────────────────────────────────────────────
// 3. W-130：Delete 删节点（节点 ＋ 挂接边 ＋ 删除举证）
//
// 入口：两张文本卡 ＋ 盘上一条 A→B 边（真网关 setup）→ 页面选中 B。
// 中间：按 Delete → React Flow `deleteElements`（先边、后节点）→ `onNodesDelete`
//       与 `onEdgesChange` 记 pending 删除批 → `onNodesChange` remove →
//       `scheduleSave()` → `buildAndEnqueue` 把"当前图里已不存在"的 id 合成
//       `deletionIntent` → `POST /api/canvas`。
// 末跳：201 请求体 `nodes` 无 B、`edges` 无 A→B、`deletionIntent` 带
//       `{version:1, operationId, removedNodeIds:[B], removedEdgeIds:[edge]}`；
//       盘上 canvas.json 同样三件事。
// ────────────────────────────────────────────────────────────────────────────
test("【旧测重写·写盘】W-130 Delete 删节点：选中按 Delete → POST /api/canvas(201) → 节点/挂接边消失＋deletionIntent 举证", async ({
  page,
}) => {
  const stamp = Date.now();
  const anchorCard = await createTextCardViaGateway(
    `删除锚点 ${stamp}\n`,
    FIXED_POSITIONS.deleteAnchor,
  );
  const targetCard = await createTextCardViaGateway(
    `删除靶 ${stamp}\n`,
    FIXED_POSITIONS.deleteTarget,
  );
  const edgeId = await appendEdgeOnDisk(anchorCard.nodeId, targetCard.nodeId);

  await bootCanvasReady(page);
  const targetNode = page.locator(`[data-testid="rf__node-${targetCard.nodeId}"]`);
  await expect(targetNode).toBeVisible();
  await expectEdgeRendered(page, edgeId);

  // 选中 B：点节点头部标题（冒泡到 React Flow 的选中处理）。
  await targetNode.locator("[data-node-header-title]").click();
  await expect(targetNode).toHaveClass(/selected/);

  const savePromise = waitForCanvasSave(page, (body) => {
    const intent = deletionIntentInBody(body);
    if (intent === null) return false;
    const removedNodeIds = Array.isArray(intent.removedNodeIds) ? intent.removedNodeIds : [];
    return removedNodeIds.includes(targetCard.nodeId);
  });

  await page.keyboard.press("Delete");

  const saveResponse = await savePromise;
  expect(saveResponse.status()).toBe(CREATED_STATUS);
  const saveBody = parseJsonBody(saveResponse.request());
  expect(saveBody).not.toBeNull();

  // 末跳 1：请求体三件事（节点没了、边没了、举证在且逐字段对）。
  expect(nodeIdsInSaveBody(saveBody!)).not.toContain(targetCard.nodeId);
  expect(nodeIdsInSaveBody(saveBody!)).toContain(anchorCard.nodeId);
  expect(edgeIdsInSaveBody(saveBody!)).not.toContain(edgeId);
  const intent = deletionIntentInBody(saveBody!);
  expect(intent, "删除保存必须带 deletionIntent 举证").not.toBeNull();
  expect(intent?.version).toBe(DELETION_INTENT_VERSION);
  expect(typeof intent?.operationId).toBe("string");
  expect(String(intent?.operationId ?? "")).not.toBe("");
  expect(intent?.removedNodeIds).toContain(targetCard.nodeId);
  expect(intent?.removedEdgeIds).toContain(edgeId);

  // 末跳 2：页面上节点与边都退场。
  await expect(targetNode).toHaveCount(0);
  await expect(edgeGroup(page, edgeId)).toHaveCount(0);
  await expect(page.locator(`[data-testid="rf__node-${anchorCard.nodeId}"]`)).toBeVisible();

  // 末跳 3：盘上 canvas.json 真被覆盖保存。
  await expect
    .poll(() => (readCanvasOnDisk()?.nodes ?? []).some((node) => node.id === targetCard.nodeId), {
      timeout: 20_000,
    })
    .toBe(false);
  await expect.poll(() => edgeOnDisk(edgeId) !== undefined, { timeout: 20_000 }).toBe(false);
  expect(nodeOnDisk(anchorCard.nodeId), "未选中的锚点节点必须留着").toBeDefined();

  console.log(`[writepath][delete] removed_node=${targetCard.nodeId} removed_edge=${edgeId}`);
  console.log(`[writepath][delete] operation=${String(intent?.operationId ?? "")}`);
});

// ────────────────────────────────────────────────────────────────────────────
// 4. W-144：键盘 Ctrl+Z / Ctrl+Shift+Z（真落盘）＋ 输入框内不劫持
//
// 入口：双击空白 → 菜单「文本」→ 真 201 建卡（真画布入口，不是 API 夹具）。
// 中间（两次拖动）：第一次拖动建立**确定的历史基线**；第二次拖动才是撤销条目。
//       每次拖停 → `onNodeDragStop` → `scheduleSave()` ＋ `commitHistory()`。
//       Ctrl+Z → `CanvasView` 的 window keydown → `runHistoryAction("undo")`
//       → `controller.undo` → `applyHistoryState` → `scheduleSave()` → POST。
//       Ctrl+Shift+Z → 同一条 handler 的 redo 支。
// 末跳：撤销回到"第一次拖动后"的位置、重做回到"第二次拖动后"的位置；两发各是
//       `POST /api/canvas` 201，盘上位置同步。焦点在全局搜索输入框里按 Ctrl+Z 时
//       **零**整份保存、位置不动。
//
// ★ 为什么要两次拖动：2026-10-17 R12 文档化的竞态——建卡的 `canvas_updated` 广播
//   可能先被 `realignFromServer` 以 `"replace"` 套用，随后 `load({history:"commit"})`
//   去重回 false ⇒ 栈里的基线可能还是空画布。若只拖一次，Ctrl+Z 会撤到空画布
//   （节点整个消失），断不到"位置回退"。先拖一次把"卡在已知位置"封成基线，再拖一次
//   做条目 ⇒ 无论建卡 commit 成没成，撤销目标都确定是"第一次拖动后"。
// ────────────────────────────────────────────────────────────────────────────
test("【旧测重写·写盘】W-144 键盘 Ctrl+Z / Ctrl+Shift+Z：建卡→拖动→撤销落盘→重做落盘；输入框内不劫持", async ({
  page,
}) => {
  await bootCanvasReady(page);

  // ── 入口：真画布建卡（双击空白 → 菜单「文本」→ 真 POST 201）─────────────
  const createPromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith(TEXT_NODE_API_PATH),
    { timeout: 20_000 },
  );
  await openAddTextMenu(page);
  await page.locator('[data-action-ui-id="canvas.menu-add-text"]').click();
  const createResponse = await createPromise;
  expect(createResponse.status()).toBe(CREATED_STATUS);
  const created = (await createResponse.json()) as TextNodeReceipt;
  const nodeId = created.nodeId ?? "";
  expect(nodeId).not.toBe("");
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible({ timeout: 20_000 });

  const createdPosition = nodePositionOnDisk(nodeId);
  expect(createdPosition, "建卡后盘上应有该节点的 positions.workflow").not.toBeNull();

  // ── 拖动 1：建立确定的历史基线（拖停必 commit + 必落盘）─────────────────
  const baselineSavePromise = waitForCanvasSave(page, (body) => {
    const position = nodePositionInSaveBody(body, nodeId);
    return position !== null && !positionsClose(position, createdPosition!);
  });
  await dragCardBy(page, card, BASELINE_DRAG);
  const baselineSaveResponse = await baselineSavePromise;
  expect(baselineSaveResponse.status()).toBe(CREATED_STATUS);
  const baselinePosition = nodePositionInSaveBody(
    parseJsonBody(baselineSaveResponse.request())!,
    nodeId,
  );
  expect(baselinePosition).not.toBeNull();
  expect(positionsClose(baselinePosition!, createdPosition!)).toBe(false);
  await expect
    .poll(() => {
      const onDisk = nodePositionOnDisk(nodeId);
      return onDisk !== null && positionsClose(onDisk, baselinePosition!);
    }, { timeout: 20_000 })
    .toBe(true);

  // ── 拖动 2：撤销条目（下一次 Ctrl+Z 要回到 baselinePosition）────────────
  const dragSavePromise = waitForCanvasSave(page, (body) => {
    const position = nodePositionInSaveBody(body, nodeId);
    return position !== null && !positionsClose(position, baselinePosition!);
  });
  await dragCardBy(page, card, UNDO_DRAG);
  const dragSaveResponse = await dragSavePromise;
  expect(dragSaveResponse.status()).toBe(CREATED_STATUS);
  const draggedPosition = nodePositionInSaveBody(
    parseJsonBody(dragSaveResponse.request())!,
    nodeId,
  );
  expect(draggedPosition).not.toBeNull();
  expect(positionsClose(draggedPosition!, baselinePosition!)).toBe(false);
  await expect
    .poll(() => {
      const onDisk = nodePositionOnDisk(nodeId);
      return onDisk !== null && positionsClose(onDisk, draggedPosition!);
    }, { timeout: 20_000 })
    .toBe(true);

  // ── 第 1 跳：Ctrl+Z → 撤销 → 落盘（本次身份：位置＝第一次拖动后）────────
  const undoSavePromise = waitForCanvasSave(page, (body) => {
    const position = nodePositionInSaveBody(body, nodeId);
    return position !== null && positionsClose(position, baselinePosition!);
  });
  await page.keyboard.press("Control+z");
  const undoSaveResponse = await undoSavePromise;
  expect(undoSaveResponse.status()).toBe(CREATED_STATUS);
  const undoBody = parseJsonBody(undoSaveResponse.request());
  expect(undoBody?.deletionIntent).toBeUndefined();
  await expect
    .poll(() => {
      const onDisk = nodePositionOnDisk(nodeId);
      return onDisk !== null && positionsClose(onDisk, baselinePosition!);
    }, { timeout: 20_000 })
    .toBe(true);

  // ── 第 2 跳：Ctrl+Shift+Z → 重做 → 落盘（本次身份：位置＝第二次拖动后）──
  const redoSavePromise = waitForCanvasSave(page, (body) => {
    const position = nodePositionInSaveBody(body, nodeId);
    return position !== null && positionsClose(position, draggedPosition!);
  });
  await page.keyboard.press("Control+Shift+z");
  const redoSaveResponse = await redoSavePromise;
  expect(redoSaveResponse.status()).toBe(CREATED_STATUS);
  const redoBody = parseJsonBody(redoSaveResponse.request());
  expect(redoBody?.deletionIntent).toBeUndefined();
  await expect
    .poll(() => {
      const onDisk = nodePositionOnDisk(nodeId);
      return onDisk !== null && positionsClose(onDisk, draggedPosition!);
    }, { timeout: 20_000 })
    .toBe(true);

  // ── 第 3 跳（反证）：输入框里按 Ctrl+Z 不动画布、不产生整份保存 ──────────
  let canvasSaveRequests = 0;
  const countCanvasSaves = (request: import("@playwright/test").Request): void => {
    if (request.method() !== "POST") return;
    if (pathnameOf(request.url()).endsWith(CANVAS_API_PATH)) canvasSaveRequests += 1;
  };
  page.on("request", countCanvasSaves);
  try {
    await page.locator('[data-action-ui-id="global-search.trigger"]').click();
    const searchInput = page.locator('[data-action-ui-id="global-search.input"]');
    await expect(searchInput).toBeVisible();
    await searchInput.click();
    const savesBeforeInputUndo = canvasSaveRequests;
    await page.keyboard.press("Control+z");
    await page.waitForTimeout(QUIET_WINDOW_MS);
    expect(
      canvasSaveRequests,
      "输入框内的 Ctrl+Z 不应触发画布撤销/整份保存",
    ).toBe(savesBeforeInputUndo);

    const positionAfterInputUndo = nodePositionOnDisk(nodeId);
    expect(positionAfterInputUndo).not.toBeNull();
    expect(positionsClose(positionAfterInputUndo!, draggedPosition!)).toBe(true);

    await page.keyboard.press("Escape");
    await expect(page.locator('[data-action-ui-id="global-search.dialog"]')).toHaveCount(0);
  } finally {
    page.off("request", countCanvasSaves);
  }

  console.log(`[writepath][keyboard] node=${nodeId}`);
  console.log(`[writepath][keyboard] created=${JSON.stringify(createdPosition)}`);
  console.log(`[writepath][keyboard] baseline=${JSON.stringify(baselinePosition)}`);
  console.log(`[writepath][keyboard] dragged=${JSON.stringify(draggedPosition)}`);
  console.log(`[writepath][keyboard] undo_url=${undoSaveResponse.url()}`);
  console.log(`[writepath][keyboard] redo_url=${redoSaveResponse.url()}`);
});
