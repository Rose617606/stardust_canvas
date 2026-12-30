import { test, expect, type Locator, type Page, type Request, type Response } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import {
  CANVAS_JSON,
  GATEWAY_BASE,
  bootWorkspace,
  doubleClickBlankSpot,
} from "../helpers/realKit";

/**
 * 控件全量 · R2 路（画布工具条／节点菜单／组运行／导入／生成钮，前 15）。
 *
 * ## 环境（隔离栈；runner 侧必须给这五个 env）
 * - `E2E_BASE_URL=http://localhost:5192`（vite 5192）
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8842`（`server.entry.main`；**不是 `create_app`**）
 * - `E2E_CANVAS_JSON=<WS>/canvas.json`
 * - `E2E_QUEUE_ROOT=<DATA>`（＝网关 `STARDUST_DATA_DIR`；队列表在 `<DATA>/.stardust/generation-queue.json`）
 * - `E2E_LOG_FILE=<LOGS>/backend.log`（网关文件日志；4xx/5xx 同一条 `uvicorn.access`＋`[req:]`）
 *
 * ## 真实环境口径
 * 真 HTTP、真磁盘（`canvas.json`／`.md`／`.htable`／`backend.log`）、真 SQLite。
 * **禁止 mock 客户端、禁止 `page.route` 造 4xx/5xx 当主证据**。
 *
 * ## 云端口径（e1 2026-10-17 **最终**口径，优先级最高）
 * - 云端 GPU 已开且不会关机 ⇒ `group-run-button` / `media-node-generate` **按完整 E2E
 *   真出片**，**不许停在网关 200/201 写成通过**。
 * - 网关（本路自己的 8842）以 `COMFYUI_BASE_URL=http://127.0.0.1:6006` 起——本机 6006
 *   是到云端 ComfyUI 的隧道口（`system_stats` 实测 200，Linux 云端 0.34.0）。
 *   **不重启云端服务**；只重启本路自己的隔离网关。
 * - 出片判据：`canvas.json` 新增产物节点（`data.path` 为 `.mp4`）＋该文件真在盘上
 *   （字节数下限）＋执行账本/日志同一 `executionId`。画面好坏归人看，自动化不判。
 *
 * ## 覆盖（15 个控件 → 15 条测试）
 * `canvas.menu-add-text` / `-add-table` / `-add-generation-task` / `canvas.group-button` /
 * `group-run-button` / `canvas.reload-canvas` / `canvas.tool-dock-trigger` /
 * `-tag-manager` / `canvas.tool-dock-watermark-settings` / `settings.remove-watermark-toggle` /
 * `canvas-text-undo` / `-redo` / `canvas.params.duration-input` / `-slider` /
 * `media-node-generate`。
 */

const GATEWAY = GATEWAY_BASE;
const CANVAS_DIR = path.dirname(CANVAS_JSON);
const LOG_FILE = process.env.E2E_LOG_FILE ?? "";

interface CanvasNode {
  id?: string;
  type?: string;
  parentId?: string;
  assetId?: string;
  positions?: { workflow?: { x?: number; y?: number } };
  size?: { width?: number; height?: number };
  sizes?: { workflow?: { width?: number; height?: number } };
  data?: Record<string, unknown>;
}

interface CanvasDocument {
  nodes: CanvasNode[];
  edges: unknown[];
}

function readCanvas(): CanvasDocument | null {
  try {
    return JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8")) as CanvasDocument;
  } catch {
    return null;
  }
}

function nodeById(id: string): CanvasNode | undefined {
  return readCanvas()?.nodes.find((node) => node.id === id);
}

/** 套件起点把隔离画布清空——**同根连续两跑的布局从同一张白纸开始**。
 *
 * Why 必须清：隔离根跨 run 累积节点，`fitView` 越缩越小、点击目标随之变小/被遮挡
 * （B 组复核 run2：`canvas.group-button` 因 fitView/测量未稳定而红，3/3 复现）。
 * 清空走**真 HTTP**（`POST /api/canvas` ＋ 全量 `deletionIntent`），不是直接改盘——
 * 服务端内存缓存与写漏斗走同一条路；`highBlastConfirmed: true` 是成批删除的二次确认
 * （服务端 shrink guard 的明示口）。 */
async function resetCanvasForSuite(): Promise<void> {
  const { document, version } = await gatewayReadCanvas();
  if (document.nodes.length === 0 && document.edges.length === 0) return;
  const removedNodeIds = document.nodes
    .map((node) => node.id)
    .filter((id): id is string => typeof id === "string");
  const removedEdgeIds = document.edges
    .map((edge) =>
      typeof edge === "object" && edge !== null ? (edge as { id?: unknown }).id : undefined,
    )
    .filter((id): id is string => typeof id === "string");
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "x-stardust-canvas-writer-revision": String(Date.now() * 1000),
  };
  if (version !== null) headers["x-stardust-canvas-base-version"] = version;
  const response = await fetch(`${GATEWAY}/api/canvas`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      ...(document as unknown as Record<string, unknown>),
      nodes: [],
      edges: [],
      deletionIntent: {
        operationId: `r2-suite-reset-${Date.now()}`,
        removedNodeIds,
        removedEdgeIds,
        version: 1,
        highBlastConfirmed: true,
      },
    }),
  });
  expect(response.status, "suite 起点清空隔离画布").toBe(201);
}

/** 确定性落点：**固定网格**（B 组复核要求）。
 *
 * 计数从 0 起、按测试执行顺序递增；每 run 由 `resetCanvasForSuite` 清空画布 ⇒
 * 两跑的落点逐字相同。y 从 1200 起：`doubleClickBlankSpot` 的扫描区是 y=160..680，
 * setup 节点避开它，UI 建的节点与固定网格不打架。 */
let slotCounter = 0;
function fixedSlot(): { x: number; y: number } {
  const index = slotCounter;
  slotCounter += 1;
  const column = index % 4;
  const row = Math.floor(index / 4);
  return { x: 200 + column * 700, y: 1200 + row * 500 };
}

/** 等 React Flow 的 `fitView` 与节点测量稳定：连续 3 个 rAF 的节点矩形＋viewport
 *  变换逐字不变。**不猜时间**——run2 的红就是"测量没稳就点"。 */
async function waitForCanvasSettled(page: Page): Promise<void> {
  await page.waitForFunction(
    () => {
      const nodes = Array.from(document.querySelectorAll('[data-testid^="rf__node-"]'));
      const viewport = document.querySelector(".react-flow__viewport");
      const signature = [
        nodes
          .map((node) => {
            const rect = node.getBoundingClientRect();
            return `${Math.round(rect.x)},${Math.round(rect.y)},${Math.round(rect.width)},${Math.round(rect.height)}`;
          })
          .join("|"),
        viewport instanceof HTMLElement ? viewport.style.transform : "",
      ].join("#");
      const store = window as unknown as {
        __r2CanvasSignature?: string;
        __r2CanvasStableFrames?: number;
      };
      if (store.__r2CanvasSignature === signature) {
        store.__r2CanvasStableFrames = (store.__r2CanvasStableFrames ?? 0) + 1;
      } else {
        store.__r2CanvasSignature = signature;
        store.__r2CanvasStableFrames = 0;
      }
      return (store.__r2CanvasStableFrames ?? 0) >= 3;
    },
    { timeout: 15_000 },
  );
}

/** bootWorkspace ＋ 等画布 GET 落地 ＋ 等 fitView/测量稳定（所有测试统一走这条）。
 *
 * Why 先等 GET：`waitForFunction` 只看"连续 3 帧不变"——节点还没到时 0 个节点也是
 * 稳定的，会在 fitView 之前提前返回。先等这一发 `GET /api/canvas` 回来，再等稳定帧。 */
async function bootCanvas(page: Page): Promise<void> {
  const canvasLoaded = page
    .waitForResponse((response) => isCanvasGet(response.request()), { timeout: 20_000 })
    .catch(() => null);
  await bootWorkspace(page);
  await canvasLoaded;
  await waitForCanvasSettled(page);
}

/** 2026-10-30 起生成/参数/提示词控件迁入详情窗；卡面只留入口。 */
async function openMediaDetail(page: Page, card: Locator): Promise<Locator> {
  await card.locator('[data-testid="media-node-detail-open"]').click();
  const dialog = page.locator('[data-testid="media-node-detail-dialog"]');
  await expect(dialog).toBeVisible();
  return dialog;
}

function readLog(): string {
  try {
    return fs.readFileSync(LOG_FILE, "utf8");
  } catch {
    return "";
  }
}

function pathnameOf(url: string): string {
  return new URL(url).pathname;
}

function isCanvasGet(request: Request): boolean {
  return request.method() === "GET" && pathnameOf(request.url()).endsWith("/api/canvas");
}

function isCanvasSave(request: Request): boolean {
  return request.method() === "POST" && pathnameOf(request.url()).endsWith("/api/canvas");
}

async function gatewayPost(
  pathname: string,
  body: Record<string, unknown>,
  expectedStatus: number,
): Promise<Record<string, unknown>> {
  const response = await fetch(`${GATEWAY}${pathname}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  expect(response.status, `setup: POST ${pathname}`).toBe(expectedStatus);
  return (await response.json()) as Record<string, unknown>;
}

/** setup 用：直打真网关建一张文本卡（真 HTTP＋真写盘）。 */
async function createTextCardViaGateway(
  content: string,
  position: { x: number; y: number },
): Promise<{ nodeId: string; relativePath: string }> {
  const payload = await gatewayPost(
    "/api/canvas/text-node",
    { content, position },
    201,
  );
  expect(typeof payload.nodeId).toBe("string");
  expect(typeof payload.path).toBe("string");
  return { nodeId: payload.nodeId as string, relativePath: payload.path as string };
}

/** setup 用：直打真网关建一张 h3_t2v 生成任务卡（不执行、不出片）。 */
async function createTaskCardViaGateway(
  position: { x: number; y: number },
  modelId = "h3_t2v",
  prompt?: string,
): Promise<string> {
  const body: Record<string, unknown> = { nodeType: "video", modelId, position };
  if (prompt !== undefined) body.prompt = prompt;
  const payload = await gatewayPost("/api/canvas/generation-task", body, 201);
  expect(typeof payload.nodeId).toBe("string");
  return payload.nodeId as string;
}

/** 轮询盘上出现的新产物节点（`data.path` 以 .mp4 结尾且不在跑前集合里）。
 *
 * Why 轮询画布文件而不是等 UI：产物由服务端后台任务落盘；画布文件是权威面，
 * UI 是否已经套上是另一跳（组运行那条另有 notice 断言）。 */
async function waitForNewVideoProduct(
  beforeIds: ReadonlySet<string>,
  timeoutMs: number,
): Promise<CanvasNode> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const candidate = (readCanvas()?.nodes ?? []).find(
      (node) =>
        node.id !== undefined &&
        !beforeIds.has(node.id) &&
        typeof node.data?.path === "string" &&
        (node.data.path as string).endsWith(".mp4"),
    );
    if (candidate !== undefined) return candidate;
    await new Promise((resolve) => setTimeout(resolve, 2_000));
  }
  throw new Error(`等待产物节点超时（${timeoutMs}ms）：画布上始终没有新的 .mp4 节点`);
}

/** 直读网关画布（含版本凭证头——整份保存必须带回它，否则 409）。 */
async function gatewayReadCanvas(): Promise<{
  document: CanvasDocument;
  version: string | null;
}> {
  const response = await fetch(`${GATEWAY}/api/canvas`);
  expect(response.status).toBe(200);
  return {
    document: (await response.json()) as CanvasDocument,
    version: response.headers.get("x-stardust-canvas-version"),
  };
}

/** 直写网关画布（真实 HTTP；用于"盘上先改一张卡"的区分动作）。
 *
 * 不带 `deletionIntent` ⇒ 只允许新增/修改，删除会被 409（删除举证闸）。 */
async function gatewaySaveCanvas(
  document: CanvasDocument,
  version: string | null,
): Promise<number> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "x-stardust-canvas-writer-revision": String(Date.now() * 1000),
  };
  if (version !== null) headers["x-stardust-canvas-base-version"] = version;
  const response = await fetch(`${GATEWAY}/api/canvas`, {
    method: "POST",
    headers,
    body: JSON.stringify(document),
  });
  return response.status;
}

/** 读网关队列表（`<STARDUST_DATA_DIR>/.stardust/generation-queue.json`）。 */
function readQueueRecords(): Array<Record<string, unknown>> {
  const queueRoot = (process.env.E2E_QUEUE_ROOT ?? "").trim();
  if (queueRoot === "") return [];
  const queuePath = path.join(queueRoot, ".stardust", "generation-queue.json");
  try {
    const parsed = JSON.parse(fs.readFileSync(queuePath, "utf8")) as {
      schemaVersion?: unknown;
      records?: unknown;
    };
    if (parsed.schemaVersion !== 1 || !Array.isArray(parsed.records)) return [];
    return parsed.records as Array<Record<string, unknown>>;
  } catch {
    return [];
  }
}

/** 建节点菜单：双击空白画布并等菜单上屏。 */
async function openAddNodeMenu(page: Page): Promise<void> {
  await doubleClickBlankSpot(page);
  await expect(page.locator('[data-action-ui-id="canvas.add-node-menu"]')).toBeVisible();
}

/** 工具浮钮：点开并等清单上屏。 */
async function openToolDock(page: Page): Promise<void> {
  await page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]').click();
  await expect(page.locator('[data-action-ui-id="canvas.tool-dock-menu"]')).toBeVisible();
}

/** 选中两张卡（React Flow 在 Windows 的加选键是 Control）。
 *
 * 点**节点头部标题**而不是节点左上角固定像素：工作区节点多时 `fitView` 会缩小，
 * 固定 (12,12) 可能落到节点边框外/被 pane 吃掉（实测卡在这里）。
 * 标题 span 是节点自己的子元素，点击冒泡到 React Flow 的选中处理。 */
async function selectTwoCards(page: Page, firstId: string, secondId: string): Promise<void> {
  const first = page.locator(`[data-testid="rf__node-${firstId}"]`);
  const second = page.locator(`[data-testid="rf__node-${secondId}"]`);
  await first.locator("[data-node-header-title]").click();
  // 选中态真落地再点第二张（React Flow 在 click 后才加 `selected` 类）。
  await expect(first).toHaveClass(/selected/);
  await second.locator("[data-node-header-title]").click({ modifiers: ["Control"] });
  await expect(second).toHaveClass(/selected/);
}

/** 文本编辑器里的 CodeMirror 编辑面。 */
function codeMirrorContent(page: Page) {
  return page.locator(
    '[data-action-ui-id="canvas-text-large-markdown-editor"] .cm-content',
  );
}

/** 打开文本卡的全屏编辑器（双击卡体）。 */
async function openTextEditor(page: Page, nodeId: string): Promise<void> {
  const body = page.locator(`[data-testid="rf__node-${nodeId}"] [data-testid="canvas-text-node-body"]`);
  await expect(body).toBeVisible();
  await body.dblclick();
  await expect(page.locator('[role="dialog"][aria-label="文本编辑"]')).toBeVisible();
  await expect(codeMirrorContent(page)).toBeVisible();
}

// ★ 套件起点：清空隔离画布 ⇒ 固定网格布局两跑逐字相同（B 组复核要求）。
test.beforeAll(async () => {
  await resetCanvasForSuite();
});

// ────────────────────────────────────────────────────────────────────────────
// 1. canvas.tool-dock-trigger（2 跳：点圆钮 → 清单浮出；无网络）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·工具浮钮】canvas.tool-dock-trigger：点圆钮→工具清单浮出", async ({ page }) => {
  await bootCanvas(page);

  const trigger = page.locator('[data-action-ui-id="canvas.tool-dock-trigger"]');
  await expect(trigger).toBeVisible();
  await expect(trigger).toHaveAttribute("aria-label", "画布工具");

  await trigger.click();

  const menu = page.locator('[data-action-ui-id="canvas.tool-dock-menu"]');
  await expect(menu).toBeVisible();
  await expect(menu.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]')).toBeVisible();
  await expect(menu.locator('[data-action-ui-id="canvas.reload-canvas"]')).toBeVisible();
});

// ────────────────────────────────────────────────────────────────────────────
// 2. canvas.tool-dock-tag-manager（3 跳：点条目 → 面板挂载 → GET tag-registry）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·工具浮钮】canvas.tool-dock-tag-manager：点「管理标签」→面板上屏→名册回包→再点收起", async ({ page }) => {
  await bootCanvas(page);

  // 响应的身份靠"点击之后才挂监听"来钉：面板挂载时真发 GET /api/canvas/tag-registry。
  const registryResponses: Response[] = [];
  const collect = (response: Response): void => {
    if (
      response.request().method() === "GET" &&
      pathnameOf(response.url()).endsWith("/api/canvas/tag-registry")
    ) {
      registryResponses.push(response);
    }
  };
  page.on("response", collect);

  await openToolDock(page);
  await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();

  const panel = page.locator('[data-action-ui-id="canvas.tag-manager"]');
  await expect(panel).toBeVisible();

  await expect.poll(() => registryResponses.length, { timeout: 15_000 }).toBeGreaterThan(0);
  expect(registryResponses.at(-1)?.status()).toBe(200);
  const registryBody = (await registryResponses.at(-1)?.json()) as { registry?: unknown };
  expect(registryBody).toHaveProperty("registry");

  // Radix 条目点完自关（有退场动画）：**等它真退场**再点触发钮——否则第二次点
  // 会被当成"关"，菜单永远不出现（首跑实测红在这里，不是产品问题）。
  const menu = page.locator('[data-action-ui-id="canvas.tool-dock-menu"]');
  await expect(menu).toHaveCount(0);

  // 再点一次 = 收起（条目是开关，面板整件卸载）。
  await openToolDock(page);
  await page.locator('[data-action-ui-id="canvas.tool-dock-tag-manager"]').click();
  await expect(panel).toHaveCount(0);
  page.off("response", collect);
});

// ────────────────────────────────────────────────────────────────────────────
// 3. canvas.tool-dock-watermark-settings（2 跳：画布工具→水印设置 → 对话框出现；无网络）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·水印】canvas.tool-dock-watermark-settings：画布工具→水印设置→对话框出现", async ({ page }) => {
  await bootCanvas(page);
  // 2026-10-30 用户令：右下角常驻 chip 已撤，入口改在「画布工具」清单。
  await expect(page.locator('[data-action-ui-id="canvas.watermark-settings"]')).toHaveCount(0);
  await openToolDock(page);

  const entry = page.locator('[data-action-ui-id="canvas.tool-dock-watermark-settings"]');
  await expect(entry).toBeVisible();

  await entry.click();

  const dialog = page.locator('[role="dialog"][aria-label="水印设置"]');
  await expect(dialog).toBeVisible();
  await expect(dialog.locator('[data-action-ui-id="settings.remove-watermark"]')).toBeVisible();
  // 工具菜单同时收起；对话框不随菜单卸载。
  await expect(page.locator('[data-action-ui-id="canvas.tool-dock-menu"]')).toHaveCount(0);
  await expect(dialog).toBeVisible();
});

// ────────────────────────────────────────────────────────────────────────────
// 4. settings.remove-watermark-toggle（5 跳：拨开关→POST 配置→后端归一值→写 localStorage→状态行翻转）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·水印】settings.remove-watermark-toggle：拨开关→网关 200→localStorage→状态行翻转", async ({ page }) => {
  await bootCanvas(page);
  await openToolDock(page);
  await page.locator('[data-action-ui-id="canvas.tool-dock-watermark-settings"]').click();
  await expect(page.locator('[role="dialog"][aria-label="水印设置"]')).toBeVisible();

  const toggle = page.locator('[data-action-ui-id="settings.remove-watermark-toggle"]');
  const statusLine = page.locator('[data-testid="watermark-status"]');
  await expect(toggle).toHaveAttribute("role", "switch");
  // 新浏览器上下文没有 localStorage ⇒ 组件取网关缺省（有水印）⇒ 去除水印=关。
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await expect(statusLine).toHaveText("当前：有水印");

  // 第一拨：关水印（enabled=false）。请求身份＝本次 POST + 体里的 enabled:false。
  const offResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/watermark/config"),
  );
  await toggle.click();
  const offResponse = await offResponsePromise;
  expect(offResponse.status()).toBe(200);
  expect(offResponse.request().postData() ?? "").toContain('"enabled":false');
  const offBody = (await offResponse.json()) as { ok?: boolean; enabled?: boolean };
  expect(offBody.ok).toBe(true);
  expect(offBody.enabled).toBe(false);

  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await expect(statusLine).toHaveText("当前：无水印");
  const storedAfterOff = await page.evaluate(() =>
    window.localStorage.getItem("flow-smith.watermark.enabled"),
  );
  expect(storedAfterOff).toBe("false");
  // 网关日志：值变化才记（`watermark enabled=False (region=none)`）。
  await expect.poll(() => readLog().includes("watermark enabled=False")).toBe(true);

  // 第二拨：开回水印（enabled=true）——同一条链的另一方向，顺带复原网关默认态。
  const onResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/watermark/config"),
  );
  await toggle.click();
  const onResponse = await onResponsePromise;
  expect(onResponse.status()).toBe(200);
  expect(onResponse.request().postData() ?? "").toContain('"enabled":true');
  const onBody = (await onResponse.json()) as { ok?: boolean; enabled?: boolean };
  expect(onBody.enabled).toBe(true);
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await expect(statusLine).toHaveText("当前：有水印");
  const storedAfterOn = await page.evaluate(() =>
    window.localStorage.getItem("flow-smith.watermark.enabled"),
  );
  expect(storedAfterOn).toBe("true");
  await expect.poll(() => readLog().includes("watermark enabled=True")).toBe(true);
});

// ────────────────────────────────────────────────────────────────────────────
// 5. canvas.reload-canvas（5 跳：点条目→派事件→App setReloadKey→CanvasView 重建→GET /api/canvas）
//
// ★ 区分动作（e1 审计要求）：不能只断"重载没报错"——先在**盘上**改一张卡
//   （真 HTTP＋真写盘，不经页面），断言**重载前 UI 仍是旧值**；点重载后才变成新值。
//   卡用 `group` 类型＋`data.label`：无资产 ⇒ 不会被资产裁剪表清掉，标题直接可见。
// ────────────────────────────────────────────────────────────────────────────
test("【画布·工具浮钮】canvas.reload-canvas：盘上改名一张卡→重载前 UI 仍旧→重载后反映新名", async ({
  page,
}) => {
  const stamp = Date.now();
  const nodeId = `reload-sentinel-${stamp}`;
  const oldLabel = "旧标签";
  const newLabel = `重载哨兵-${stamp}`;

  // setup：盘上先放一张无资产卡（新增，不需要删除举证）。
  const spot = fixedSlot();
  const initial = await gatewayReadCanvas();
  initial.document.nodes.push({
    id: nodeId,
    type: "group",
    positions: { workflow: spot },
    size: { width: 300, height: 180 },
    sizes: { workflow: { width: 300, height: 180 } },
    data: { label: oldLabel },
  });
  expect(await gatewaySaveCanvas(initial.document, initial.version)).toBe(201);
  await expect.poll(() => nodeById(nodeId) !== undefined, { timeout: 20_000 }).toBe(true);

  await bootCanvas(page);
  const card = page.locator(`[data-testid="rf__node-${nodeId}"]`);
  await expect(card).toBeVisible();
  await expect(card).toContainText(oldLabel);

  // 区分动作：在**盘上**把这张卡改名（页面完全没参与）。
  const modified = await gatewayReadCanvas();
  const target = modified.document.nodes.find((node) => node.id === nodeId);
  expect(target, "盘上找不到刚建的卡").toBeDefined();
  target!.data = { ...(target!.data ?? {}), label: newLabel };
  expect(await gatewaySaveCanvas(modified.document, modified.version)).toBe(201);
  await expect
    .poll(() => (nodeById(nodeId)?.data?.label as string | undefined) ?? "", { timeout: 20_000 })
    .toBe(newLabel);

  // 重载之前：UI 必须还是旧标签（页面没收到广播；这是"重载真的重读了盘"的区分点）。
  await expect(card).toContainText(oldLabel);
  await expect(card).not.toContainText(newLabel);

  // 点「重载画布」→ GET /api/canvas → UI 反映盘上的新标签。
  const getResponsePromise = page.waitForResponse(
    (response) => isCanvasGet(response.request()),
    { timeout: 20_000 },
  );
  await openToolDock(page);
  await page.locator('[data-action-ui-id="canvas.reload-canvas"]').click();
  const getResponse = await getResponsePromise;
  expect(getResponse.status()).toBe(200);
  await expect(card).toContainText(newLabel, { timeout: 20_000 });
});

// ────────────────────────────────────────────────────────────────────────────
// 6. canvas.menu-add-text（6 跳：点条目→runCreate→handleCreateTextNode→POST→GET→换 nodes）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·加节点菜单】canvas.menu-add-text：点「文本」→POST 201→GET→卡上屏＋盘上 .md", async ({ page }) => {
  await bootCanvas(page);
  const getBefore = readCanvas()?.nodes.length ?? 0;

  const getResponses: Response[] = [];
  page.on("response", (response) => {
    if (isCanvasGet(response.request())) getResponses.push(response);
  });

  await openAddNodeMenu(page);

  const createResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node"),
    { timeout: 20_000 },
  );
  await page.locator('[data-action-ui-id="canvas.menu-add-text"]').click();

  // 跳 3：建路由 201，回执带 nodeId/path/created。
  const createResponse = await createResponsePromise;
  expect(createResponse.status()).toBe(201);
  const created = (await createResponse.json()) as {
    nodeId?: string;
    path?: string;
    created?: boolean;
  };
  expect(created.created).toBe(true);
  expect(typeof created.nodeId).toBe("string");
  expect(typeof created.path).toBe("string");
  const nodeId = created.nodeId as string;
  const relativePath = created.path as string;

  // 跳 4/5：controller.load({history:"commit"}) 的 GET /api/canvas 回来了。
  await expect.poll(() => getResponses.length, { timeout: 20_000 }).toBeGreaterThan(0);
  expect(getResponses.at(-1)?.status()).toBe(200);

  // 末跳：画布上出现文本节点；菜单关；盘上 canvas.json＋.md 已写。
  await expect(page.locator(`[data-testid="rf__node-${nodeId}"]`)).toBeVisible();
  await expect(page.locator('[data-action-ui-id="canvas.add-node-menu"]')).toHaveCount(0);
  await expect
    .poll(() => (readCanvas()?.nodes.length ?? 0) > getBefore, { timeout: 20_000 })
    .toBe(true);
  const onDisk = nodeById(nodeId);
  expect(onDisk?.type).toBe("text");
  expect(onDisk?.data?.path).toBe(relativePath);
  const markdownPath = path.join(CANVAS_DIR, relativePath);
  await expect
    .poll(() => (fs.existsSync(markdownPath) ? fs.readFileSync(markdownPath, "utf8") : null), {
      timeout: 20_000,
    })
    .toBe("\n");
});

// ────────────────────────────────────────────────────────────────────────────
// 7. canvas.menu-add-table（6 跳：点条目→runCreate→handleCreateTableNode→POST→GET→换 nodes）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·加节点菜单】canvas.menu-add-table：点「表格」→POST 201→GET→表格卡上屏＋盘上 .htable", async ({ page }) => {
  await bootCanvas(page);

  const getResponses: Response[] = [];
  page.on("response", (response) => {
    if (isCanvasGet(response.request())) getResponses.push(response);
  });

  await openAddNodeMenu(page);

  const createResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/table-node"),
    { timeout: 20_000 },
  );
  await page.locator('[data-action-ui-id="canvas.menu-add-table"]').click();

  const createResponse = await createResponsePromise;
  expect(createResponse.status()).toBe(201);
  const created = (await createResponse.json()) as {
    nodeId?: string;
    tablePath?: string;
    columnCount?: number;
    rowCount?: number;
    created?: boolean;
  };
  expect(created.created).toBe(true);
  expect(typeof created.nodeId).toBe("string");
  expect(typeof created.tablePath).toBe("string");
  const nodeId = created.nodeId as string;
  const tablePath = created.tablePath as string;

  await expect.poll(() => getResponses.length, { timeout: 20_000 }).toBeGreaterThan(0);
  expect(getResponses.at(-1)?.status()).toBe(200);

  await expect(page.locator(`[data-testid="rf__node-${nodeId}"]`)).toBeVisible();
  await expect(page.locator('[data-action-ui-id="canvas.add-node-menu"]')).toHaveCount(0);
  await expect
    .poll(() => nodeById(nodeId) !== undefined, { timeout: 20_000 })
    .toBe(true);
  expect(nodeById(nodeId)?.type).toBe("table");
  const tableFile = path.join(CANVAS_DIR, tablePath);
  await expect.poll(() => fs.existsSync(tableFile), { timeout: 20_000 }).toBe(true);
  expect(fs.statSync(tableFile).size).toBeGreaterThan(0);
});

// ────────────────────────────────────────────────────────────────────────────
// 8a. canvas.menu-add-generation-task —— e1 坐标行本体（4 跳 → 工作流清单）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·加节点菜单】canvas.menu-add-generation-task：点「生成任务」→GET 工作流→清单上屏", async ({ page }) => {
  await bootCanvas(page);
  await openAddNodeMenu(page);

  const listResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "GET" &&
      pathnameOf(response.url()).endsWith("/api/canvas/workflows"),
    { timeout: 20_000 },
  );
  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();

  // 末跳（e1 坐标行）：菜单切到工作流清单；只读请求、不写盘。
  const listResponse = await listResponsePromise;
  expect(listResponse.status()).toBe(200);
  const listBody = (await listResponse.json()) as {
    workflows?: Array<{ workflowId?: string; mediaType?: string | null }>;
  };
  const h3 = listBody.workflows?.find((workflow) => workflow.workflowId === "h3_t2v");
  expect(h3, "工作流清单里没有 h3_t2v").toBeDefined();
  expect(h3?.mediaType).toBe("video");

  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu.getByText("h3_t2v").first()).toBeVisible();
});

// ────────────────────────────────────────────────────────────────────────────
// 8b. 续走（用户口谕"后面连着多少步全部要走"）：工作流行 → 建卡 → 菜单关
//
// ★ 已知产品缺陷（不是测试问题）：服务端建卡后经 `/ws` 广播 `canvas_updated`，
//   页面 `realignAfterServerChange` 先把新卡套上；`handleCreateGenerationTask`
//   紧接着 `refreshIfChanged()` 结构指纹相等 ⇒ 返回 false ⇒ 抛
//   "生成任务卡已经建好（<id>），但拉回来的画布里没有它" ⇒ 菜单不关、显示假失败。
//   本条按**正确行为**断言（卡落盘 + 菜单关），故是红的；证据见报告。
// ────────────────────────────────────────────────────────────────────────────
test("【画布·加节点菜单·续走】工作流行→POST 建卡→菜单关（已知产品缺陷：WS 广播竞态）", async ({
  page,
}) => {
  await bootCanvas(page);
  await openAddNodeMenu(page);

  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  const workflowRow = menu.getByText("h3_t2v").first();
  await expect(workflowRow).toBeVisible();

  const createResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/generation-task"),
    { timeout: 20_000 },
  );
  await workflowRow.click();
  const createResponse = await createResponsePromise;
  expect(createResponse.status()).toBe(201);
  const created = (await createResponse.json()) as { nodeId?: string };
  expect(typeof created.nodeId).toBe("string");
  const nodeId = created.nodeId as string;

  // 末跳 1：卡真落盘＋真上屏。
  await expect(page.locator(`[data-testid="rf__node-${nodeId}"]`)).toBeVisible();
  await expect.poll(() => nodeById(nodeId) !== undefined, { timeout: 20_000 }).toBe(true);
  expect(nodeById(nodeId)?.type).toBe("video");
  expect(nodeById(nodeId)?.data?.model_id).toBe("h3_t2v");

  // 末跳 2（正确行为）：成功建卡后菜单必须关。当前产品在 WS 广播先落地时会误报
  // "拉回来的画布里没有它"并保持打开 —— 本条在此处红。
  await expect(menu).toHaveCount(0);
});

// ────────────────────────────────────────────────────────────────────────────
// 9. canvas.group-button（8 跳：点分组→runGroup→groupSelectedNodes→applyLocalNodes→scheduleSave→POST）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·建组】canvas.group-button：选中两张→点「分组」→组节点上屏＋canvas.json 落盘", async ({ page }) => {
  const stamp = Date.now();
  const first = await createTextCardViaGateway(`组A ${stamp}\n`, fixedSlot());
  const second = await createTextCardViaGateway(`组B ${stamp}\n`, fixedSlot());
  await bootCanvas(page);
  await expect(page.locator(`[data-testid="rf__node-${first.nodeId}"]`)).toBeVisible();
  await expect(page.locator(`[data-testid="rf__node-${second.nodeId}"]`)).toBeVisible();
  const beforeIds = new Set((readCanvas()?.nodes ?? []).map((node) => node.id));

  await selectTwoCards(page, first.nodeId, second.nodeId);
  const groupButton = page.locator('[data-action-ui-id="canvas.group-button"]');
  await expect(groupButton).toBeVisible({ timeout: 20_000 });
  await expect(groupButton).toBeEnabled();

  const saveResponsePromise = page.waitForResponse(
    (response) =>
      isCanvasSave(response.request()) &&
      (response.request().postData() ?? "").includes('"type":"group"'),
    { timeout: 20_000 },
  );
  await groupButton.click();

  // 末跳 1：组节点上屏。
  await expect(page.locator('[data-testid="canvas-group-node"]').last()).toBeVisible({
    timeout: 20_000,
  });

  // 末跳 2：80ms 防抖→队列→POST /api/canvas 201，盘上出现组节点＋成员 parentId。
  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status()).toBe(201);

  let groupId = "";
  await expect
    .poll(
      () => {
        const group = (readCanvas()?.nodes ?? []).find(
          (node) => node.type === "group" && node.id !== undefined && !beforeIds.has(node.id),
        );
        groupId = group?.id ?? "";
        return groupId !== "";
      },
      { timeout: 20_000 },
    )
    .toBe(true);

  const document = readCanvas();
  const members = (document?.nodes ?? []).filter((node) => node.parentId === groupId);
  const memberIds = new Set(members.map((node) => node.id));
  expect(memberIds.has(first.nodeId)).toBe(true);
  expect(memberIds.has(second.nodeId)).toBe(true);
  await expect(page.locator(`[data-testid="rf__node-${groupId}"]`)).toBeVisible();
});

// ────────────────────────────────────────────────────────────────────────────
// 10. group-run-button（7 跳 → **真出片**）
//     点「跑这一组」→POST execute-group 200→服务端开跑→客户端 2s 盯画布→
//     canvas-updated→产物节点落回 canvas.json＋.mp4 真在盘上。
//
// ★ 组里放**一张** h3_t2v 任务卡 ＋ 一张文本卡：两条都是"外来者"（canGroup 成立），
//   执行器只跑可执行的那一张、跳过文本卡。Why 不塞两张视频卡：组运行自己盯画布
//   的上限是 5 分钟（`GROUP_RUN_POLL_MAX_MS`），单条 H3 实测约 3~4 分钟；两张串起来
//   可能先到上限——那是**产品自己的 5 分钟收手**，会掩盖"是否真出片"这一判据。
//   本测试仍完整走「建组→开跑→服务端执行→画布更新→产物回盘」的每一步。
// ────────────────────────────────────────────────────────────────────────────
test("【画布·组运行】group-run-button：建组→跑这一组→服务端真执行→done→.mp4 产物回盘", async ({
  page,
}) => {
  test.setTimeout(15 * 60_000);
  const stamp = Date.now();
  const prompt = `控件全量R2·组跑哨兵 ${stamp}`;
  const videoCard = await createTaskCardViaGateway(fixedSlot(), "h3_t2v", prompt);
  const textCard = await createTextCardViaGateway(`组跑陪衬 ${stamp}\n`, fixedSlot());
  await bootCanvas(page);
  const beforeIds = new Set((readCanvas()?.nodes ?? []).map((node) => node.id));

  // ── 建组（前置；组运行按钮只住在组节点上）──────────────────────────────
  await selectTwoCards(page, videoCard, textCard.nodeId);
  const groupButton = page.locator('[data-action-ui-id="canvas.group-button"]');
  await expect(groupButton).toBeVisible({ timeout: 20_000 });
  await groupButton.click();
  await expect(page.locator('[data-testid="canvas-group-node"]').last()).toBeVisible({
    timeout: 20_000,
  });

  let groupId = "";
  await expect
    .poll(
      () => {
        const group = (readCanvas()?.nodes ?? []).find(
          (node) => node.type === "group" && node.id !== undefined && !beforeIds.has(node.id),
        );
        groupId = group?.id ?? "";
        return groupId !== "";
      },
      { timeout: 20_000 },
    )
    .toBe(true);

  const groupNode = page.locator(`[data-testid="rf__node-${groupId}"]`);
  const runButton = groupNode.locator('[data-testid="group-run-button"]');
  await expect(runButton).toBeVisible();

  // ── 跳 1-3：点「跑这一组」→POST →服务端开跑 ───────────────────────────
  const queueBefore = new Set(readQueueRecords().map((record) => String(record.id)));
  const executeResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/execute-group"),
    { timeout: 30_000 },
  );
  await runButton.click();
  const executeResponse = await executeResponsePromise;
  expect(executeResponse.status()).toBe(200);
  expect(executeResponse.request().postData() ?? "").toContain(groupId);

  const executeBody = (await executeResponse.json()) as {
    executionId?: string;
    executableCount?: number;
    totalChildren?: number;
    noop?: boolean;
  };
  expect(executeBody.noop, "组里没有可执行节点（noop:true）").toBe(false);
  const executionId = executeBody.executionId ?? "";
  expect(executionId).not.toBe("");
  expect(executeBody.executableCount ?? 0).toBeGreaterThan(0);
  expect(executeBody.totalChildren ?? 0).toBeGreaterThanOrEqual(2);

  // 跳 4：服务端真的起跑了（日志同一条 executionId）。
  await expect
    .poll(() => readLog().includes(`[group-exec] start executionId=${executionId}`), {
      timeout: 20_000,
    })
    .toBe(true);

  // 账本：提交成功后队列里出现**本次新增**的在途记录（workspaceDir＋model 双佐证）。
  const normalizeDir = (value: unknown): string =>
    String(value ?? "")
      .replace(/\\/g, "/")
      .replace(/\/+$/, "")
      .toLowerCase();
  const expectedWorkspace = normalizeDir(CANVAS_DIR);
  let trackedQueueId = "";
  /** 本次执行新建的**执行节点** id：产物必须由它派生（绑 executionId 的落点）。 */
  let trackedExecutionNodeId = "";
  await expect
    .poll(
      () => {
        const record = readQueueRecords().find(
          (candidate) =>
            !queueBefore.has(String(candidate.id)) &&
            normalizeDir(candidate.workspaceDir) === expectedWorkspace &&
            candidate.model === "h3_t2v" &&
            (candidate.status === "queued" || candidate.status === "running"),
        );
        trackedQueueId = record === undefined ? "" : String(record.id);
        trackedExecutionNodeId =
          record === undefined
            ? ""
            : String(record.replaceNodeId ?? record.placeholderId ?? "");
        return trackedQueueId;
      },
      { timeout: 90_000 },
    )
    .not.toBe("");
  expect(
    trackedExecutionNodeId,
    "队列记录没有执行节点 id（replaceNodeId/placeholderId）——产物无法绑到本次 executionId",
  ).not.toBe("");

  // ── 跳 5-7：客户端每 2s 盯状态口 → 执行完成 → done 上屏 ───────────────
  // ★ 2026-10-20 订正：P-04 起 `done` 的语义＝「执行完成」，不再是旧的
  // `canvas-updated`（该值在组件里已不存在；旧断言会等到 6 分钟超时）。
  const notice = groupNode.locator('[data-testid="group-run-notice"]');
  await expect(notice).toBeVisible({ timeout: 20_000 });
  await expect(notice).toHaveAttribute("data-run-status", "done", {
    timeout: 6 * 60_000,
  });

  // ── 末跳：产物节点回盘＋.mp4 真在盘上 ──────────────────────────────────
  const product = await waitForNewVideoProduct(beforeIds, 12 * 60_000);
  const productId = product.id as string;
  const productPath = product.data?.path as string;
  const artifact = path.join(CANVAS_DIR, productPath);
  expect(fs.existsSync(artifact), `产物文件不存在：${artifact}`).toBe(true);
  expect(fs.statSync(artifact).size).toBeGreaterThan(100_000);

  // 派生边：产物节点必须有一条 derivation 边指进来（执行链的物证）。
  const finalDocument = readCanvas();
  const derivationEdge = (finalDocument?.edges ?? []).find(
    (edge) =>
      typeof edge === "object" &&
      edge !== null &&
      (edge as Record<string, unknown>).target === productId &&
      (edge as Record<string, unknown>).type === "derivation",
  );
  expect(derivationEdge, "产物节点没有 derivation 边").toBeDefined();
  // ★ 产物绑 executionId：派生边的源必须是**本次执行新建的执行节点**
  //   （队列记录的 replaceNodeId/placeholderId），该节点带着本测试的唯一 prompt。
  expect(
    (derivationEdge as Record<string, unknown>).source,
    "派生边源不是本次 executionId 的执行节点",
  ).toBe(trackedExecutionNodeId);
  expect(nodeById(trackedExecutionNodeId)?.data?.prompt).toBe(prompt);

  // 队列结清：tracked 那条在跑完后必须被移除（轮询给账本收口留时间）。
  await expect
    .poll(
      () => readQueueRecords().some((record) => String(record.id) === trackedQueueId),
      { timeout: 120_000 },
    )
    .toBe(false);
});

// ────────────────────────────────────────────────────────────────────────────
// 11. canvas-text-undo（7 跳：点撤销→CodeMirror undo→docChanged→800ms 防抖→POST→写 .md）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·文本编辑器】canvas-text-undo：点「撤销」→编辑面回退→800ms 防抖落盘", async ({ page }) => {
  const created = await createTextCardViaGateway("\n", fixedSlot());
  await bootCanvas(page);
  await openTextEditor(page, created.nodeId);

  const marker = `撤销哨兵-${Date.now()}`;
  const cm = codeMirrorContent(page);
  await cm.click();
  const firstSavePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node") &&
      (response.request().postData() ?? "").includes(created.nodeId),
    { timeout: 20_000 },
  );
  await page.keyboard.type(marker);
  await expect(cm).toContainText(marker);

  // 跳 3-6：docChanged → 800ms 防抖 → POST（replace）→ 写 .md。
  const firstSave = await firstSavePromise;
  expect(firstSave.status()).toBe(201);
  expect(firstSave.request().postData() ?? "").toContain('"mode":"replace"');
  const markdownPath = path.join(CANVAS_DIR, created.relativePath);
  await expect
    .poll(() => (fs.existsSync(markdownPath) ? fs.readFileSync(markdownPath, "utf8") : null), {
      timeout: 20_000,
    })
    .toContain(marker);

  // 第 1 跳：点「撤销」。
  const undoButton = page.locator('[data-action-ui-id="canvas-text-undo"]');
  await expect(undoButton).toBeEnabled();
  const undoSavePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node") &&
      (response.request().postData() ?? "").includes(created.nodeId),
    { timeout: 20_000 },
  );
  await undoButton.click();

  // 末跳 1：编辑面回退（marker 不在）。
  await expect.poll(async () => (await cm.textContent()) ?? "", { timeout: 20_000 }).not.toContain(
    marker,
  );
  // 末跳 2：撤销后的正文再落一次盘（上一次写的是 marker）。
  const undoSave = await undoSavePromise;
  expect(undoSave.status()).toBe(201);
  await expect
    .poll(() => (fs.existsSync(markdownPath) ? fs.readFileSync(markdownPath, "utf8") : null), {
      timeout: 20_000,
    })
    .toBe("\n");
});

// ────────────────────────────────────────────────────────────────────────────
// 12. canvas-text-redo（7 跳：点重做→CodeMirror redo→docChanged→防抖→POST→写 .md）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·文本编辑器】canvas-text-redo：点「重做」→编辑面前进→800ms 防抖落盘", async ({ page }) => {
  const created = await createTextCardViaGateway("\n", fixedSlot());
  await bootCanvas(page);
  await openTextEditor(page, created.nodeId);

  const marker = `重做哨兵-${Date.now()}`;
  const cm = codeMirrorContent(page);
  await cm.click();
  const firstSavePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node") &&
      (response.request().postData() ?? "").includes(created.nodeId),
    { timeout: 20_000 },
  );
  await page.keyboard.type(marker);
  await expect(cm).toContainText(marker);
  expect((await firstSavePromise).status()).toBe(201);

  const markdownPath = path.join(CANVAS_DIR, created.relativePath);
  await expect
    .poll(() => (fs.existsSync(markdownPath) ? fs.readFileSync(markdownPath, "utf8") : null), {
      timeout: 20_000,
    })
    .toContain(marker);

  // setup：先撤销（redo 的前提）。
  const undoButton = page.locator('[data-action-ui-id="canvas-text-undo"]');
  await expect(undoButton).toBeEnabled();
  const undoSavePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node") &&
      (response.request().postData() ?? "").includes(created.nodeId),
    { timeout: 20_000 },
  );
  await undoButton.click();
  await expect.poll(async () => (await cm.textContent()) ?? "", { timeout: 20_000 }).not.toContain(
    marker,
  );
  expect((await undoSavePromise).status()).toBe(201);
  await expect
    .poll(() => (fs.existsSync(markdownPath) ? fs.readFileSync(markdownPath, "utf8") : null), {
      timeout: 20_000,
    })
    .toBe("\n");

  // 第 1 跳：点「重做」。
  const redoButton = page.locator('[data-action-ui-id="canvas-text-redo"]');
  await expect(redoButton).toBeEnabled();
  const redoSavePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/canvas/text-node") &&
      (response.request().postData() ?? "").includes(created.nodeId),
    { timeout: 20_000 },
  );
  await redoButton.click();

  // 末跳 1：编辑面前进。
  await expect.poll(async () => (await cm.textContent()) ?? "", { timeout: 20_000 }).toContain(
    marker,
  );
  // 末跳 2：重做后的正文落盘。
  const redoSave = await redoSavePromise;
  expect(redoSave.status()).toBe(201);
  await expect
    .poll(() => (fs.existsSync(markdownPath) ? fs.readFileSync(markdownPath, "utf8") : null), {
      timeout: 20_000,
    })
    .toContain(marker);
});

// ────────────────────────────────────────────────────────────────────────────
// 13. canvas.params.duration-input（6 跳：输入合法档→commit→updateNodeData→scheduleSave→POST）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·卡上参数】canvas.params.duration-input：输入 10→commit→80ms 防抖→canvas.json 落盘", async ({ page }) => {
  const cardId = await createTaskCardViaGateway(fixedSlot());
  await bootCanvas(page);

  const card = page.locator(`[data-testid="rf__node-${cardId}"]`);
  await expect(card).toBeVisible();
  const detail = await openMediaDetail(page, card);
  await expect(detail.locator('[data-action-ui-id="canvas.params.duration-control"]')).toBeVisible();
  const input = detail.locator('[data-action-ui-id="canvas.params.duration-input"]');
  await expect(input).toBeVisible();
  await expect(input).toHaveValue("5");

  const saveResponsePromise = page.waitForResponse(
    (response) =>
      isCanvasSave(response.request()) &&
      (response.request().postData() ?? "").includes(cardId),
    { timeout: 20_000 },
  );
  await input.fill("10");

  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status()).toBe(201);
  expect(saveResponse.request().postData() ?? "").toContain('"duration":"10"');

  await expect(input).toHaveValue("10");
  await expect
    .poll(
      () => {
        const params = nodeById(cardId)?.data?.params as Record<string, unknown> | undefined;
        return params?.duration ?? null;
      },
      { timeout: 20_000 },
    )
    .toBe("10");
});

// ────────────────────────────────────────────────────────────────────────────
// 14. canvas.params.duration-slider（7 跳：改值→onValueChange 预览→onValueCommit→commit→写盘）
// ────────────────────────────────────────────────────────────────────────────
test("【画布·卡上参数】canvas.params.duration-slider：键盘减一档→commit→canvas.json 落盘", async ({ page }) => {
  const cardId = await createTaskCardViaGateway(fixedSlot());
  await bootCanvas(page);

  const card = page.locator(`[data-testid="rf__node-${cardId}"]`);
  await expect(card).toBeVisible();
  const detail = await openMediaDetail(page, card);
  const thumb = detail.locator('[data-action-ui-id="canvas.params.duration-slider"]');
  await expect(thumb).toBeVisible();
  const start = Number((await thumb.getAttribute("aria-valuenow")) ?? "5");
  expect(Number.isFinite(start)).toBe(true);
  const expected = String(start - 1);

  const saveResponsePromise = page.waitForResponse(
    (response) =>
      isCanvasSave(response.request()) &&
      (response.request().postData() ?? "").includes(cardId),
    { timeout: 20_000 },
  );
  // 键盘路径：焦点在拇指上按 ←（Radix 走 updateValues(commit:true) ⇒ onValueCommit）。
  await thumb.focus();
  await thumb.press("ArrowLeft");

  const saveResponse = await saveResponsePromise;
  expect(saveResponse.status()).toBe(201);
  expect(saveResponse.request().postData() ?? "").toContain(`"duration":"${expected}"`);

  await expect(thumb).toHaveAttribute("aria-valuenow", expected);
  await expect
    .poll(
      () => {
        const params = nodeById(cardId)?.data?.params as Record<string, unknown> | undefined;
        return params?.duration ?? null;
      },
      { timeout: 20_000 },
    )
    .toBe(expected);
});

// ────────────────────────────────────────────────────────────────────────────
// 15. media-node-generate（6 跳 → **真出片**）
//     点「生成」→POST /api/generate/video 201→服务端执行→产物卡回画布→.mp4 在盘上。
// ────────────────────────────────────────────────────────────────────────────
test("【画布·卡内生成】media-node-generate：点生成→网关 201→云端真执行→.mp4 产物回画布", async ({
  page,
}) => {
  test.setTimeout(15 * 60_000);
  const cardId = await createTaskCardViaGateway(fixedSlot());
  await bootCanvas(page);
  const beforeIds = new Set((readCanvas()?.nodes ?? []).map((node) => node.id));

  const card = page.locator(`[data-testid="rf__node-${cardId}"]`);
  await expect(card).toBeVisible();
  const detail = await openMediaDetail(page, card);
  const promptInput = detail.locator('[data-action-ui-id="popover.prompt-input"]');
  await expect(promptInput).toBeVisible();

  const prompt = `控件全量R2·生成哨兵 ${Date.now()}`;
  await promptInput.fill(prompt);

  // 跳 1-2：提示词保存到卡上 `data.prompt`（生成判据读的是卡数据，不是输入框草稿）。
  const promptSavePromise = page.waitForResponse(
    (response) =>
      isCanvasSave(response.request()) &&
      (response.request().postData() ?? "").includes(cardId),
    { timeout: 20_000 },
  );
  await detail.locator('[data-testid="media-node-prompt-save"]').click();
  expect((await promptSavePromise).status()).toBe(201);
  await expect
    .poll(() => (nodeById(cardId)?.data?.prompt as string | undefined) ?? "", {
      timeout: 20_000,
    })
    .toBe(prompt);

  // ── 跳 3-4：点生成 → 现取参考 → resolveCardGeneration → POST /api/generate/video ──
  const queueBefore = new Set(readQueueRecords().map((record) => String(record.id)));
  const generateResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      pathnameOf(response.url()).endsWith("/api/generate/video"),
    { timeout: 30_000 },
  );
  const generateButton = detail.locator('[data-testid="media-node-generate"]');
  await expect(generateButton).toBeEnabled();
  await generateButton.click();

  const generateResponse = await generateResponsePromise;
  expect(generateResponse.status()).toBe(201);
  expect(generateResponse.request().postData() ?? "").toContain(prompt);
  const generateBody = (await generateResponse.json()) as {
    ok?: boolean;
    nodeId?: string;
    executionId?: string;
  };
  expect(generateBody.ok).toBe(true);
  const generatedCardId = generateBody.nodeId ?? "";
  const executionId = generateBody.executionId ?? "";
  expect(generatedCardId).not.toBe("");
  expect(executionId).not.toBe("");

  // ── 跳 5：卡片出现生成提示；服务端日志同一条执行 ────────────────────────
  // P-232c：201 后卡片会从 `polling` 走到终态（succeeded/failed/unknown）——状态值会变，
  // 所以按**稳定 testid** 找提示行。★ P-277：卡面不再显示执行号（内部标识不上屏）；
  // 执行号仍由上面的 201 回体与下面的服务端日志行对账。
  const note = detail.locator('[data-testid="media-node-generate-note"]');
  await expect(note).toBeVisible({ timeout: 20_000 });
  await expect(note).toContainText(/正在生成|已经完成|生成失败|状态查询/);
  await expect(note).not.toContainText(executionId);
  await expect
    .poll(() => readLog().includes(`[group-exec] start executionId=${executionId}`), {
      timeout: 20_000,
    })
    .toBe(true);

  // ★ 产物绑 executionId：同一条日志行的 `nodeId=` 就是**本次执行新建的执行节点**。
  let executionNodeId = "";
  await expect
    .poll(
      () => {
        const marker = `[group-exec] start executionId=${executionId} nodeId=`;
        const line = readLog()
          .split("\n")
          .find((entry) => entry.includes(marker));
        executionNodeId =
          line === undefined
            ? ""
            : (line.slice(line.indexOf(marker) + marker.length).split(/\s+/)[0] ?? "");
        return executionNodeId;
      },
      { timeout: 20_000 },
    )
    .not.toBe("");

  // 账本：本次新增的在途记录（prompt 精确优先；否则新卡 id 精确）。
  const normalizeDir = (value: unknown): string =>
    String(value ?? "")
      .replace(/\\/g, "/")
      .replace(/\/+$/, "")
      .toLowerCase();
  const expectedWorkspace = normalizeDir(CANVAS_DIR);
  let trackedQueueId = "";
  await expect
    .poll(
      () => {
        const record = readQueueRecords().find((candidate) => {
          if (queueBefore.has(String(candidate.id))) return false;
          if (candidate.status !== "queued" && candidate.status !== "running") return false;
          const request = candidate.request;
          const promptMatches =
            typeof request === "object" &&
            request !== null &&
            (request as Record<string, unknown>).prompt === prompt;
          const cardMatches =
            candidate.replaceNodeId === generatedCardId ||
            candidate.placeholderId === generatedCardId;
          return (
            (promptMatches || cardMatches) &&
            normalizeDir(candidate.workspaceDir) === expectedWorkspace
          );
        });
        trackedQueueId = record === undefined ? "" : String(record.id);
        return trackedQueueId;
      },
      { timeout: 90_000 },
    )
    .not.toBe("");

  // ── 末跳：产物节点回画布（画布文件权威面）＋.mp4 真在盘上 ─────────────────
  const product = await waitForNewVideoProduct(beforeIds, 12 * 60_000);
  const productId = product.id as string;
  const productPath = product.data?.path as string;
  const artifact = path.join(CANVAS_DIR, productPath);
  expect(fs.existsSync(artifact), `产物文件不存在：${artifact}`).toBe(true);
  expect(fs.statSync(artifact).size).toBeGreaterThan(100_000);

  // 派生边：产物节点必须有一条 derivation 边指进来（执行链的物证）。
  const finalDocument = readCanvas();
  const derivationEdge = (finalDocument?.edges ?? []).find(
    (edge) =>
      typeof edge === "object" &&
      edge !== null &&
      (edge as Record<string, unknown>).target === productId &&
      (edge as Record<string, unknown>).type === "derivation",
  );
  expect(derivationEdge, "产物节点没有 derivation 边").toBeDefined();
  // ★ 产物绑 executionId：派生边的源必须是本次 executionId 的执行节点，
  //   且那个节点带着本测试的唯一 prompt（不是"随便新出现的 .mp4"）。
  expect(
    (derivationEdge as Record<string, unknown>).source,
    "派生边源不是本次 executionId 的执行节点",
  ).toBe(executionNodeId);
  expect(nodeById(executionNodeId)?.data?.prompt).toBe(prompt);

  // 队列结清：tracked 那条在跑完后必须被移除（给账本收口留时间）。
  await expect
    .poll(
      () => readQueueRecords().some((record) => String(record.id) === trackedQueueId),
      { timeout: 120_000 },
    )
    .toBe(false);
});
