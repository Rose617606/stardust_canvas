/**
 * 接缝网 · 首批第 3 条 —— 409 结构化字段 `reason` / `currentNodeCount` /
 * `incomingNodeCount` 的跨侧传递（**P-45**；台账 §三.3）
 *
 * 计划出处：《接缝网 3 条测试计划》（2026-10-18，不入本仓）§三（e1 只读代理产出）。
 *
 * ## 接缝名
 *
 * `CanvasDestructiveSaveRejectedError`
 *   → `server/http_errors.py::_destructive_save_body()`（`reason` / `currentNodeCount` /
 *     `incomingNodeCount` 三格，`error_body` 的键序按代码里的对象字面量固定）
 *   → `web/src/api/canvasClient.ts::CanvasClient.readErrorBody()`（P-45 修前只读
 *     code/message、三格全丢；开发线 2026-10-18 正在补）
 *   → `useCanvasDocument.handleQueueError()`（`CanvasSaveError.code` 分档）
 *   → `CanvasView` 的 `data-testid="canvas-save-error"` 横幅。
 *
 * ## 这条证什么（真前端＋真 `entry.main`＋真盘；**不用 `page.route` 造 4xx**）
 * 1. **现场是真的**：在 `goto` 之前用 **`page.routeWebSocket` 阻掉页面的 `/ws`**
 *    （不 `connectToServer`：页面那条 CanvasSocket 连的是替身、服务端广播一个客户端
 *    都送不到），再由 runner 直打 `POST /api/canvas/text-node`（服务端真写盘）⇒
 *    页面手里仍是旧文档。**不依赖 `setOffline` 的时序**（首跑实测：恢复联网后
 *    页面会在拖卡前 realign 追平，造不出破坏性 409）。
 * 2. **真 409**：拖卡触发整份保存 ⇒ 删减闸拒（盘上 N+1 节点／入站 N 节点且无删除
 *    举证），响应 409 `CANVAS_DESTRUCTIVE_SAVE_REJECTED`，体里 `reason` /
 *    `currentNodeCount` / `incomingNodeCount` 三格值与现场一致。**计数用相对量**
 *    （跑前 N）——同根两跑本来就会累积，绝对数 2/1 只在全新根成立。
 * 3. **拒写不落盘**：盘上节点 id 集合不变，被拖那张卡的位置仍是拖动前那一份；
 * 4. **末跳（正确行为）**：横幅可见，且把服务端给的三格**暴露出来**——
 *    `data-reason` / `data-current-node-count` / `data-incoming-node-count`
 *    （属性是稳定判据，文案可另定）。
 *
 * ## 预期红绿（按实际记，别按预期）
 * P-45 未修时：`CanvasClient.readErrorBody` 丢弃三格 ⇒ 第三个属性断言红；
 * P-45 已修时：应绿。**不迁就现状**：不得把断言降成"只要横幅出现"
 * ——那与现有 `canvas-save-failure.spec.ts` 的 `page.route` 替身覆盖重复，且不证服务端真会发。
 *
 * ## 边界
 * 只证 **destructive** 这一支的三格。`invalid save` 的 409 本来就没有 `reason`／计数
 * （`http_errors.py` 的注释写明），不要顺手断言它。
 *
 * ## 不证明
 * - `groupApi.readFailure` 的 400（`mode`/`missingNodeIds`/`skippedNodes`）与
 *   `assetIndex`/`assetSurface` 的批量标签 409（`revision`/`tagId`）——台账 §三.3 的另外两格；
 * - 点「重新加载」之后的追平（可选反向确认，本 spec 不设为末跳）。
 *
 * ## 环境（runner 侧必须给；**不开**写者栅栏）
 * - 真 `server.entry.main` 网关 `127.0.0.1:8826`（本路独占）
 * - 真 vite `localhost:5178`
 * - `E2E_BASE_URL=http://localhost:5178`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8826`
 * - `E2E_CANVAS_JSON=%TEMP%/2c-e2e/seam-409-fields/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=%TEMP%/2c-e2e/seam-409-fields`
 *
 * ## 刀（外部临时改、跑完即恢复；本 spec 不执行）
 * - 让 `CanvasClient` 保留三格（`CanvasSaveError` 带 `reason`/计数）并让横幅暴露三个
 *   `data-*` 属性 ⇒ 本条转绿；
 * - 把后端 `_destructive_save_body` 的三格删掉 ⇒ 第 2 跳先红（服务端不再发）。
 */

import fs from "node:fs";
import path from "node:path";

import { expect, test, type Page, type Request, type Response } from "@playwright/test";

import { bootWorkspace } from "./helpers/realKit";
import { requireEnvOrSkip } from "./helpers/envGate";

// ── 常量 ─────────────────────────────────────────────────────────────

const CANVAS_API_PATH = "/api/canvas";
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const DESTRUCTIVE_SAVE_CODE = "CANVAS_DESTRUCTIVE_SAVE_REJECTED";
const MISSING_EVIDENCE_REASON = "missing_deletion_evidence";

const SAVE_ERROR_TEST_ID = "canvas-save-error";
const REASON_ATTRIBUTE = "data-reason";
const CURRENT_NODE_COUNT_ATTRIBUTE = "data-current-node-count";
const INCOMING_NODE_COUNT_ATTRIBUTE = "data-incoming-node-count";

const REQUEST_TIMEOUT_MS = 60_000;
const UI_TIMEOUT_MS = 20_000;
const DRAG_DELTA_X = 60;
const DRAG_DELTA_Y = 40;
const DRAG_STEPS = 12;

/** 本次进程唯一标签：卡片正文用它区分（同根重跑不撞车、不断言绝对总数）。 */
const RUN_TAG = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

test.setTimeout(180_000);

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated seam-409-fields 栈");
}

const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");

// ── 隔离根断言（e1 硬边界：写路径越界即红）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the seam-409-fields isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside seam-409-fields.",
    );
  }
}

assertUnderIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");

// ── 盘上 canvas.json（末跳物证）────────────────────────────────────────

interface DiskNode {
  id: string;
  type?: string;
  positions?: Record<string, unknown>;
}

interface Point {
  x: number;
  y: number;
}

function asRecord(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error(`${what} is not an object: ${JSON.stringify(value)}`);
  }
  return value as Record<string, unknown>;
}

function asString(value: unknown, what: string): string {
  if (typeof value !== "string" || value === "") {
    throw new Error(`${what} is not a non-empty string: ${JSON.stringify(value)}`);
  }
  return value;
}

function readCanvasNodesFromDisk(): DiskNode[] {
  const raw = fs.readFileSync(CANVAS_JSON, "utf8");
  const doc = asRecord(JSON.parse(raw) as unknown, "canvas.json");
  const nodes = doc.nodes;
  if (!Array.isArray(nodes)) throw new Error("canvas.json nodes is not an array");
  return nodes as DiskNode[];
}

function nodePositionOnDisk(nodeId: string): Point | null {
  const node = readCanvasNodesFromDisk().find((candidate) => candidate.id === nodeId);
  const positions = node?.positions;
  if (typeof positions !== "object" || positions === null) return null;
  const workflow = (positions as Record<string, unknown>).workflow;
  if (typeof workflow !== "object" || workflow === null) return null;
  const point = workflow as Record<string, unknown>;
  if (typeof point.x !== "number" || typeof point.y !== "number") return null;
  return { x: point.x, y: point.y };
}

// ── 网关夹具（真 HTTP；不是被测末跳）──────────────────────────────────

interface JsonResult {
  status: number;
  body: unknown;
}

async function gatewayJson(
  method: "GET" | "POST",
  apiPath: string,
  payload?: unknown,
): Promise<JsonResult> {
  const response = await fetch(`${GATEWAY_URL}${apiPath}`, {
    method,
    headers: payload === undefined ? {} : { "content-type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text === "" ? null : (JSON.parse(text) as unknown);
  } catch {
    body = text;
  }
  return { status: response.status, body };
}

async function createTextNode(content: string, position: Point): Promise<string> {
  const rounded = { x: Math.round(position.x), y: Math.round(position.y) };
  const result = await gatewayJson("POST", TEXT_NODE_API_PATH, { content, position: rounded });
  expect(result.status, `POST ${TEXT_NODE_API_PATH}`).toBe(201);
  return asString(asRecord(result.body, "text-node body").nodeId, "nodeId");
}

// ── 请求观察（响应身份匹配：绑定同一个 Request 对象）──────────────────

interface ObservedCall {
  request: Request;
  response: Response;
}

function pathnameOf(url: string): string {
  try {
    return new URL(url).pathname;
  } catch {
    return "";
  }
}

/** 端点匹配：同源代理（`/canvas-api/api/...`）与直连（`/api/...`）两种基址都认。 */
function matchesEndpoint(url: string, endpointPath: string): boolean {
  const pathname = pathnameOf(url);
  return pathname === endpointPath || pathname === `/canvas-api${endpointPath}`;
}

function nextApiCall(
  page: Page,
  method: "GET" | "POST",
  endpointPath: string,
): Promise<ObservedCall> {
  return new Promise<ObservedCall>((resolve, reject) => {
    const timeout = setTimeout(() => {
      page.off("request", onRequest);
      reject(
        new Error(
          `等 ${method} ${endpointPath} 超时：${String(REQUEST_TIMEOUT_MS)}ms 内没有发出该请求`,
        ),
      );
    }, REQUEST_TIMEOUT_MS);

    const onRequest = (request: Request): void => {
      if (request.method() !== method) return;
      if (!matchesEndpoint(request.url(), endpointPath)) return;
      clearTimeout(timeout);
      page.off("request", onRequest);
      page
        .waitForResponse((response) => response.request() === request, {
          timeout: REQUEST_TIMEOUT_MS,
        })
        .then((response) => resolve({ request, response }))
        .catch((error: unknown) => {
          reject(error instanceof Error ? error : new Error(String(error)));
        });
    };

    page.on("request", onRequest);
  });
}

async function responseJson(response: Response): Promise<Record<string, unknown>> {
  return asRecord((await response.json()) as unknown, "response body");
}

// ── 页面小件 ─────────────────────────────────────────────────────────

function nodeCard(page: Page, nodeId: string) {
  if (!/^[A-Za-z0-9_-]+$/.test(nodeId)) {
    throw new Error(`unexpected node id: ${JSON.stringify(nodeId)}`);
  }
  return page.locator(`[data-testid="rf__node-${nodeId}"]`);
}

async function bootCanvas(page: Page): Promise<void> {
  const health = await fetch(`${GATEWAY_URL}/api/health/ready`);
  expect(health.status, `GET ${GATEWAY_URL}/api/health/ready`).toBe(200);
  await bootWorkspace(page);
}

/** 从卡中心按下，位移 (60,40) 屏幕像素后松手（同 canvas-two-writers 的探针结论）。 */
async function dragNode(page: Page, nodeId: string): Promise<void> {
  const node = nodeCard(page, nodeId);
  await node.waitFor({ state: "visible" });
  const box = await node.boundingBox();
  if (box === null) throw new Error(`拖卡前置失败：拿不到节点 ${nodeId} 的包围盒`);
  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  const viewport = page.viewportSize();
  if (
    viewport !== null &&
    (startX < 0 || startY < 0 || startX >= viewport.width || startY >= viewport.height)
  ) {
    throw new Error(
      `拖卡前置失败：节点 ${nodeId} 的中心 (${String(startX)}, ${String(startY)}) 不在视口内`,
    );
  }
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + DRAG_DELTA_X, startY + DRAG_DELTA_Y, { steps: DRAG_STEPS });
  await page.mouse.up();
}

// ── 用例 ─────────────────────────────────────────────────────────────

test("destructive 409 三格：服务端真发 reason/两计数，横幅必须暴露（正确行为；按实际红绿记）", async ({
  page,
}) => {
  // ── 现场搭建：先把页面的 /ws 阻掉（goto 之前挂），再让 runner 直写一张 ──
  // `routeWebSocket` 不 `connectToServer`：页面那条 CanvasSocket 连的是替身，
  // 服务端的 `canvas_updated` 广播一个客户端都送不到 ⇒ 页面不会 realign。
  // 这比 `setOffline` 硬：首跑实测恢复联网后页面会在拖卡前追平，造不出 409。
  await page.routeWebSocket(/\/ws$/, () => {
    // 只吞掉客户端出帧，永不转发/回放服务端帧。
  });

  const pageNode = await createTextNode(`seam-409 ${RUN_TAG}-page\n`, { x: 420, y: 320 });
  await bootCanvas(page);
  await expect(nodeCard(page, pageNode)).toBeVisible({ timeout: UI_TIMEOUT_MS });

  const pageNodePositionBeforeDrag = nodePositionOnDisk(pageNode);
  expect(pageNodePositionBeforeDrag, "载入后盘上没有页面那张卡的位置").not.toBeNull();
  // 相对计数基线（同根两跑会累积，绝不用绝对 2/1）。
  const nodesBeforeServerWrite = readCanvasNodesFromDisk().length;

  const serverNode = await createTextNode(`seam-409 ${RUN_TAG}-server\n`, { x: 420, y: 800 });

  // 场景断言（相对量）：盘上恰 +1；页面仍是载入时那 N 张（/ws 已被阻，没收到广播）。
  const diskIdsBefore = readCanvasNodesFromDisk().map((node) => node.id);
  expect(diskIdsBefore.length, "盘上应比页面载入时多 1 个节点").toBe(
    nodesBeforeServerWrite + 1,
  );
  expect(diskIdsBefore, "盘上应含本跑的服务端卡").toContain(serverNode);
  const cardsOnPage = await page.locator('[data-testid^="rf__node-"]').count();
  expect(
    cardsOnPage,
    "页面已追平（/ws 未阻住）⇒ 本跑测不到破坏性 409（场景不成立，不是产品红）",
  ).toBe(nodesBeforeServerWrite);

  // ── 中间跳：拖卡 ⇒ 真整份保存 ⇒ 删减闸 409 ─────────────────────────
  const saveCall = nextApiCall(page, "POST", CANVAS_API_PATH);
  await dragNode(page, pageNode);
  const save = await saveCall;
  expect(save.response.status(), "页面落后的整份保存应被删减闸拒绝（409）").toBe(409);

  const rejection = await responseJson(save.response);
  expect(rejection.code, "拒绝码应是 destructive 那一族").toBe(DESTRUCTIVE_SAVE_CODE);
  expect(rejection.reason, "服务端应给出拒绝理由").toBe(MISSING_EVIDENCE_REASON);
  expect(rejection.currentNodeCount, "服务端应给出盘上节点数（相对基线 +1）").toBe(
    nodesBeforeServerWrite + 1,
  );
  expect(rejection.incomingNodeCount, "服务端应给出本次入站节点数（相对基线）").toBe(
    nodesBeforeServerWrite,
  );

  // ── 拒写不落盘：节点集合不变，被拖那张的位置没变 ───────────────────
  const diskIdsAfter = new Set(readCanvasNodesFromDisk().map((node) => node.id));
  expect(diskIdsAfter).toEqual(new Set(diskIdsBefore));
  const pageNodePositionAfterReject = nodePositionOnDisk(pageNode);
  expect(pageNodePositionAfterReject).toEqual(pageNodePositionBeforeDrag);

  // ── 末跳（正确行为）：横幅可见，并暴露服务端那三格 ─────────────────
  // P-45 修前 `CanvasClient.readErrorBody` 丢弃三格 ⇒ 三个属性不存在 ⇒ 此处红；
  // P-45 修后应绿。按实际记，不按预期。
  const banner = page.locator(`[data-testid="${SAVE_ERROR_TEST_ID}"]`);
  await expect(banner).toBeVisible({ timeout: UI_TIMEOUT_MS });

  await expect(banner).toHaveAttribute(REASON_ATTRIBUTE, MISSING_EVIDENCE_REASON);
  await expect(banner).toHaveAttribute(
    CURRENT_NODE_COUNT_ATTRIBUTE,
    String(nodesBeforeServerWrite + 1),
  );
  await expect(banner).toHaveAttribute(
    INCOMING_NODE_COUNT_ATTRIBUTE,
    String(nodesBeforeServerWrite),
  );
});
