/**
 * 接缝网 · 首批第 1 条 —— WS 帧 `canvas_updated` 抢提交 ⇒ 建卡不进撤销栈（**P-28**）
 *
 * 计划出处：《接缝网 3 条测试计划》（2026-10-18，不入本仓）§一（e1 只读代理产出）。
 *
 * ## 接缝名（一条链，逐跳都断言）
 *
 * `POST /api/canvas/generation-task`（内部写者落盘）
 *   → `Canvas._notify_canvas_changed`（锁外）
 *   → `AgentGateway.broadcast_canvas_changed("internal")`（`/ws` 帧
 *     `{type:"canvas_updated",origin:"internal"}`）
 *   → `CanvasView` 的 socket effect（`CANVAS_UPDATED_MESSAGE_TYPE` 分支）
 *   → `realignAfterServerChange()` → `realignFromServer()` → `applyCanvasFile(file,"replace")`
 *   → `CanvasHistory.setCurrent()`（**不建条目**）
 *   → 建卡 handler 的 `refreshIfChanged()`（结构指纹已相等 ⇒ 回 `false`，抛假失败）
 *   → `controller.commitHistory()`（**走不到**）
 *   → `Ctrl+Z` 的末跳（节点应当被撤销掉）。
 *
 * ## 这条证什么
 * - 真前端＋真 `server.entry.main`＋真 WebSocket＋真盘：内部写者建卡后，页面**真的**
 *   收到一帧 `canvas_updated`，且帧之后**真的**发了一发 `GET /api/canvas`（realign 那一跳）；
 * - 卡**真的**建成了（201、上屏、`canvas.json` 有它）——这三格先钉住，证明红不在"建卡失败"；
 * - 末跳按**正确行为**断言：用户建卡后按 `Ctrl+Z`，节点从 DOM 消失，且防抖落盘后
 *   `canvas.json` 不再含它。撤销栈该有一条"建卡前"的条目。
 *
 * ## 排序见证（2026-10-19 补；这一条是"接缝真的被踩中"的判据）
 *
 * 只断言"收到帧≥1、帧后有 GET"**不能**证明帧抢在提交之前：帧晚到（提交先完成）时，
 * 那一发 GET 也可以是提交之后的 realign。本 spec 因此在**页面内**挂一条排序探针
 * （`page.addInitScript`，不改产品代码）：
 *
 * - `frame`：页面的 `WebSocket` message 事件里收到 `{type:"canvas_updated"}` 的时刻；
 * - `commitAt`（**严格下界**）：建卡 POST 回执之后，第一发 `GET /api/canvas` 的
 *   `Response.json()` 落地的时刻。`handleCreateGenerationTask` 里这一发拉取返回后
 *   **同步**执行 `controller.commitUserAction()`（中间没有 await），所以
 *   `frameAt < commitAt` ⇒ 帧确实先于提交到达。
 *
 * 断言红因固定为 `seam not exercised（帧未先于提交）`：帧晚到／提交先完成时，
 * 本条必须红——不许"收到过帧"就绿。
 *
 * ## 预期红（产品红 P-28）
 * 当前产品在"帧先到"的时序下：广播的 `applyCanvasFile(..., "replace")` 用
 * `CanvasHistory.setCurrent()` 把当前条目就地换成含新节点的图；随后 `refreshIfChanged()`
 * 结构指纹相等 ⇒ 回 `false` ⇒ handler 抛"拉回来的画布里没有它"，`commitHistory()` 根本
 * 走不到；即便走到了，`commit()` 的深比较也会把同状态去重掉。⇒ `Ctrl+Z` 无事可做。
 * 本条**不迁就现状**：失败点必须在末跳（撤销），前面的证据格必须全绿。
 *
 * ## 不证明
 * - "有未保存改动 ⇒ skipped" 反档（第二批第 5 条）；
 * - 多窗同时编辑（`canvas-two-writers.spec.ts` 已接）、WS 断线重连（`canvas-reconnect.spec.ts`）；
 * - 生成任务真的执行/出片（本 spec 不碰 ComfyUI，不执行生成）。
 *
 * ## 环境（runner 侧必须给）
 * - 真 `server.entry.main` 网关 `127.0.0.1:8844`（本路独占；避开 8824-8826／8834）
 * - 真 vite `localhost:5196`（避开 5176-5178／5186）
 * - `E2E_BASE_URL=http://localhost:5196`
 * - `E2E_GATEWAY_URL=http://127.0.0.1:8844`
 * - `E2E_CANVAS_JSON=%TEMP%/2c-e2e/seam-ws-commit-order/ws/canvas.json`
 * - `E2E_ISOLATION_ROOT=%TEMP%/2c-e2e/seam-ws-commit-order`
 * - `COMFYUI_WORKFLOW_DIR=<repo>/comfyui-workflows`（菜单要列得出 `h3_t2v`）
 *
 * `STARDUST_DATA_DIR` / 网关数据根 / `E2E_CANVAS_JSON` 必须指向**同一处**
 * （`realKit.ts` 头注的"两个世界"警告：`E2E_CANVAS_JSON` 只决定测试读哪份）。
 *
 * ## 刀（外部临时改、跑完即恢复；本 spec 不执行）
 * 在 `web/src/canvas/CanvasView.tsx` 的 `handleCreateGenerationTask` 末尾删掉
 * `controller.commitHistory()` ⇒ 本条**仍然红**（它要证明的正是"少了这一条"）；
 * 反向验证牙的另一半：把 `realignFromServer` 的 `applyCanvasFile(file, "replace")`
 * 改成 `"commit"` ⇒ 本条**转绿**（帧先到也会记一条）。
 *
 * 隔离根硬边界：任何写路径越界即红（本 spec 只读盘、只经真 HTTP 写隔离工作区）。
 */

import fs from "node:fs";
import path from "node:path";

import {
  expect,
  test,
  type Page,
  type Request,
  type Response,
  type Route,
} from "@playwright/test";

import { bootWorkspace, countCanvasUpdatedFrames, doubleClickBlankSpot } from "./helpers/realKit";
import { requireEnvOrSkip } from "./helpers/envGate";

// ── 常量（线上名字与端点都是合约，写死不拼）─────────────────────────────

const CANVAS_API_PATH = "/api/canvas";
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const GENERATION_TASK_API_PATH = "/api/canvas/generation-task";
const CANVAS_UPDATED_FRAME_TYPE = "canvas_updated";
const WORKFLOW_ID = "h3_t2v";
const REQUEST_TIMEOUT_MS = 60_000;
const UI_TIMEOUT_MS = 20_000;
const SETTLE_AFTER_CREATE_MS = 1_500;
const SOCKET_CONNECT_SETTLE_MS = 800;
const DRAG_DELTA_X = 60;
const DRAG_DELTA_Y = 40;
const DRAG_STEPS = 12;
const POSITION_TOLERANCE_PX = 6;
/** 放行后给页面一拍（fetch 收尾 + React 套用/跳过渲染）再断言。 */
const GATE_SETTLE_MS = 150;
/** 只匹配整条 `GET /api/canvas`（不匹配 `/api/canvas/...` 的子路由）。 */
const CANVAS_ROUTE_PATTERN = /\/api\/canvas$/;

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated seam-ws-commit 栈");
}

const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");

test.setTimeout(180_000);

// ── 隔离根断言（e1 硬边界：写路径越界即红）──────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the seam-ws-commit-order isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside the isolation root.",
    );
  }
}

assertUnderIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");

// ── 盘上 canvas.json（末跳物证）────────────────────────────────────────

interface DiskNode {
  id: string;
  type?: string;
  data?: Record<string, unknown>;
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

function readNodeFromDisk(nodeId: string): DiskNode | undefined {
  try {
    return readCanvasNodesFromDisk().find((node) => node.id === nodeId);
  } catch {
    return undefined;
  }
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

// ── 帧／GET 时间线（顺序判据：帧必须在 GET 之前到达）──────────────────

type TimelineEventKind = "frame" | "get";

interface TimelineEvent {
  readonly kind: TimelineEventKind;
}

interface CanvasTimeline {
  readonly events: TimelineEvent[];
  socketSeen(): boolean;
}

/** 必须在 `page.goto` 之前调用：帧（`framereceived`）与画布 GET 记进同一条时间线。 */
function watchCanvasTimeline(page: Page): CanvasTimeline {
  const events: TimelineEvent[] = [];
  let socketSeen = false;
  page.on("websocket", (ws) => {
    socketSeen = true;
    ws.on("framereceived", (frame) => {
      const payload = typeof frame.payload === "string" ? frame.payload : "";
      if (payload === "") return;
      let parsed: unknown;
      try {
        parsed = JSON.parse(payload) as unknown;
      } catch {
        return; // 坏帧不参与本判据（接收侧坏帧不炸另有用例）
      }
      if (
        typeof parsed === "object" &&
        parsed !== null &&
        (parsed as { type?: unknown }).type === CANVAS_UPDATED_FRAME_TYPE
      ) {
        events.push({ kind: "frame" });
      }
    });
  });
  page.on("request", (request) => {
    if (request.method() === "GET" && matchesEndpoint(request.url(), CANVAS_API_PATH)) {
      events.push({ kind: "get" });
    }
  });
  return { events, socketSeen: () => socketSeen };
}

// ── 页内排序探针：帧 vs 提交（2026-10-19；不改产品代码）─────────────────

type SeamProbeEventKind =
  | "frame"
  | "create-request"
  | "create-response"
  | "canvas-get-request"
  | "canvas-get-response"
  | "canvas-get-body";

interface SeamProbeEvent {
  readonly kind: SeamProbeEventKind;
  readonly at: number;
}

interface SeamProbeState {
  readonly events: SeamProbeEvent[];
  readonly frameCount: number;
}

interface SeamProbeWindow extends Window {
  __seamTimeline?: SeamProbeState;
}

/** 在页面脚本之前挂探针；**必须在 `page.goto` 之前调用**。
 *
 * 时间戳全部取页面自己的 `Date.now()`（同一时钟域）：帧是浏览器 message 事件
 * 派发时刻，提交下界是同一页面里 `GET /api/canvas` 的 `Response.json()` 落地时刻。
 * Why 不用 Node 侧 `framereceived`／`waitForResponse` 混比：那是两条事件通道，
 * 跨时钟域比较出来的"先/后"不可信。 */
function installSeamProbe(page: Page): Promise<void> {
  return page.addInitScript(() => {
    const FRAME_TYPE = "canvas_updated";
    const PROXY_PREFIX = "/canvas-api";
    const CREATE_TASK_PATH = "/api/canvas/generation-task";
    const CANVAS_PATH = "/api/canvas";

    const timeline: { events: { kind: string; at: number }[]; frameCount: number } = {
      events: [],
      frameCount: 0,
    };
    (window as unknown as { __seamTimeline: typeof timeline }).__seamTimeline = timeline;

    const matchesEndpoint = (url: string, endpointPath: string): boolean => {
      try {
        const pathname = new URL(url, window.location.href).pathname;
        return pathname === endpointPath || pathname === `${PROXY_PREFIX}${endpointPath}`;
      } catch {
        return false;
      }
    };

    // 1) WS 帧：包一层构造器，在应用自己的 message 监听之前记下派发时刻。
    const NativeWebSocket = window.WebSocket;
    window.WebSocket = new Proxy(NativeWebSocket, {
      construct(target, args: ConstructorParameters<typeof WebSocket>) {
        const socket = Reflect.construct(target, args) as WebSocket;
        socket.addEventListener("message", (event: MessageEvent) => {
          if (typeof event.data !== "string") return;
          let parsed: unknown;
          try {
            parsed = JSON.parse(event.data) as unknown;
          } catch {
            return;
          }
          if (
            typeof parsed === "object" &&
            parsed !== null &&
            (parsed as { type?: unknown }).type === FRAME_TYPE
          ) {
            timeline.events.push({ kind: "frame", at: Date.now() });
            timeline.frameCount += 1;
          }
        });
        return socket;
      },
    });

    // 2) 建卡 POST 与画布 GET 的请求/回执时刻。
    const nativeFetch = window.fetch.bind(window);
    const canvasGetResponses = new WeakSet<Response>();
    window.fetch = async (
      input: RequestInfo | URL,
      init?: RequestInit,
    ): Promise<Response> => {
      const url =
        typeof input === "string" ? input : input instanceof Request ? input.url : input.toString();
      const method = (
        init?.method ?? (input instanceof Request ? input.method : "GET")
      ).toUpperCase();
      const isCreate = method === "POST" && matchesEndpoint(url, CREATE_TASK_PATH);
      const isCanvasGet = method === "GET" && matchesEndpoint(url, CANVAS_PATH);
      if (isCreate) timeline.events.push({ kind: "create-request", at: Date.now() });
      if (isCanvasGet) timeline.events.push({ kind: "canvas-get-request", at: Date.now() });
      const response = await nativeFetch(input, init);
      if (isCreate) timeline.events.push({ kind: "create-response", at: Date.now() });
      if (isCanvasGet) {
        timeline.events.push({ kind: "canvas-get-response", at: Date.now() });
        canvasGetResponses.add(response);
      }
      return response;
    };

    // 3) 提交下界：建卡后那一发 GET 的 body 解析落地（紧接着就是同步的 commitUserAction）。
    const nativeJson = Response.prototype.json;
    Response.prototype.json = function jsonWithSeamProbe(this: Response): Promise<unknown> {
      if (!canvasGetResponses.has(this) && !matchesEndpoint(this.url, CANVAS_PATH)) {
        return nativeJson.call(this);
      }
      return nativeJson.call(this).then((value: unknown) => {
        timeline.events.push({ kind: "canvas-get-body", at: Date.now() });
        return value;
      });
    };
  });
}

async function readSeamProbe(page: Page): Promise<SeamProbeState> {
  return page.evaluate(() => {
    const state = (window as unknown as SeamProbeWindow).__seamTimeline;
    return state === undefined ? { events: [], frameCount: 0 } : state;
  });
}

function findProbeEvent(
  events: readonly SeamProbeEvent[],
  kind: SeamProbeEventKind,
  atOrAfter: number,
): SeamProbeEvent | undefined {
  return events.find((event) => event.kind === kind && event.at >= atOrAfter);
}

function requireProbeEvent(event: SeamProbeEvent | undefined, what: string): SeamProbeEvent {
  if (event === undefined) {
    throw new Error(`seam order probe missing: ${what}（页内排序探针没有记录到这一跳）`);
  }
  return event;
}

// ── 本地改动 × realign 在飞（route 栅栏；2026-10-19 控制者方案 A）──────────

interface JsonResult {
  status: number;
  body: unknown;
}

/** runner 直打网关（真 HTTP；**不经页面**）。新用例用它造外部写与种子卡。 */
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

async function createTextNode(
  content: string,
  position: { x: number; y: number },
): Promise<string> {
  const result = await gatewayJson("POST", TEXT_NODE_API_PATH, {
    content,
    position: { x: Math.round(position.x), y: Math.round(position.y) },
  });
  expect(result.status, `POST ${TEXT_NODE_API_PATH}`).toBe(201);
  return asString(asRecord(result.body, "text-node body").nodeId, "text-node nodeId");
}

/** 从卡中心按下、位移 (60,40) 屏幕像素后松手（同 `canvas-two-writers` 的探针结论）。 */
async function dragNode(page: Page, nodeId: string): Promise<void> {
  const node = nodeCard(page, nodeId);
  await node.waitFor({ state: "visible" });
  const box = await node.boundingBox();
  if (box === null) throw new Error(`拖卡前置失败：拿不到节点 ${nodeId} 的包围盒`);
  const startX = box.x + box.width / 2;
  const startY = box.y + box.height / 2;
  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + DRAG_DELTA_X, startY + DRAG_DELTA_Y, { steps: DRAG_STEPS });
  await page.mouse.up();
}

interface HeldCanvasGet {
  /** route 是否真的扣住了这一发 `GET /api/canvas`（命中读数）。 */
  hitSeen(): boolean;
  /** 放行：扣住的那一发才去 `route.fetch()` 最新盘面并回给页面。 */
  release(): void;
  unhook(): Promise<void>;
}

/** 扣住**下一发**整条 `GET /api/canvas`（realign 那一跳）的响应，直到 `release()`。
 *
 * Why 扣住响应而不是请求后立刻放行：gate 要咬的正是「GET 已发出、响应还没回来」这段
 * 窗口——此时本地动一笔，响应回来时 gate 必须看到 `hasUnsavedLocalChanges()` 为真。
 * 其余 GET（例如后续冲突重取）一律 `continue`，不参与本栅栏。 */
async function holdNextCanvasGet(page: Page): Promise<HeldCanvasGet> {
  let releaseResolve!: () => void;
  const released = new Promise<void>((resolve) => {
    releaseResolve = resolve;
  });
  let hit = false;
  let heldOnce = false;
  const handler = async (route: Route): Promise<void> => {
    if (route.request().method() !== "GET" || heldOnce) {
      await route.continue();
      return;
    }
    heldOnce = true;
    hit = true;
    await released;
    const response = await route.fetch();
    await route.fulfill({ response });
  };
  await page.route(CANVAS_ROUTE_PATTERN, handler);
  return {
    hitSeen: () => hit,
    release: () => releaseResolve(),
    unhook: () => page.unroute(CANVAS_ROUTE_PATTERN, handler),
  };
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

/** 点空白处收起菜单／去焦（**单**击，不双击——双击会再开「加节点」菜单）。 */
async function clickBlankSpot(page: Page): Promise<void> {
  const boxes: { x: number; y: number; width: number; height: number }[] = [];
  for (const card of await page.locator('[data-testid^="rf__node-"]').all()) {
    const box = await card.boundingBox();
    if (box !== null) boxes.push(box);
  }
  const overlaps = (x: number, y: number): boolean =>
    boxes.some(
      (b) => x >= b.x - 30 && x <= b.x + b.width + 30 && y >= b.y - 30 && y <= b.y + b.height + 30,
    );
  let spot = { x: 500, y: 450 };
  outer: for (let y = 160; y <= 680; y += 90) {
    for (let x = 260; x <= 1180; x += 90) {
      if (!overlaps(x, y)) {
        spot = { x, y };
        break outer;
      }
    }
  }
  await page.mouse.click(spot.x, spot.y);
}

// ── 用例 ─────────────────────────────────────────────────────────────

test("WS canvas_updated 抢提交：建卡后 Ctrl+Z 必须撤掉（正确行为；当前 P-28 红）", async ({
  page,
}) => {
  // 帧计数必须在 goto 之前挂（realKit 口径）；排序探针同理（要赶在页面脚本之前）。
  const frames = countCanvasUpdatedFrames(page);
  const timeline = watchCanvasTimeline(page);
  await installSeamProbe(page);

  await bootCanvas(page);
  await expect
    .poll(() => timeline.socketSeen(), {
      timeout: UI_TIMEOUT_MS,
      message: "页面没有建立 /ws 连接（本 spec 的前提）",
    })
    .toBe(true);
  // 给 socket 一点时间走到 open（菜单交互本身也要时间；这一步只防"建卡时还没连上"）。
  await page.waitForTimeout(SOCKET_CONNECT_SETTLE_MS);
  const framesBefore = frames();
  const mark = timeline.events.length;

  // ── 跳 1：真 UI 点「生成任务」→ 工作流清单 → 点 h3_t2v → 真 POST 建卡 ──
  await doubleClickBlankSpot(page);
  const menu = page.locator('[data-action-ui-id="canvas.add-node-menu"]');
  await expect(menu).toBeVisible({ timeout: UI_TIMEOUT_MS });

  await page.locator('[data-action-ui-id="canvas.menu-add-generation-task"]').click();
  const workflowRow = menu.getByText(WORKFLOW_ID).first();
  await expect(workflowRow).toBeVisible({ timeout: UI_TIMEOUT_MS });

  const createCall = nextApiCall(page, "POST", GENERATION_TASK_API_PATH);
  await workflowRow.click();
  const created = await createCall;
  expect(created.response.status(), "POST /api/canvas/generation-task 应回 201").toBe(201);
  const createdBody = await responseJson(created.response);
  const nodeId = asString(createdBody.nodeId, "generation-task nodeId");

  // ── 跳 2：帧到达（≥1）───────────────────────────────────────────────
  await expect
    .poll(() => frames(), {
      timeout: UI_TIMEOUT_MS,
      message: "建卡后没有收到 canvas_updated 帧（接缝上游没接通）",
    })
    .toBeGreaterThan(framesBefore);

  // ── 跳 3：帧之后页面真的发了一发 GET /api/canvas（realign 落地那一跳）──
  const frameIndex = timeline.events.findIndex(
    (event, index) => index >= mark && event.kind === "frame",
  );
  expect(frameIndex, "时间线里没有本场景的 canvas_updated 帧").toBeGreaterThanOrEqual(0);
  const getAfterFrame = timeline.events
    .slice(frameIndex + 1)
    .some((event) => event.kind === "get");
  expect(getAfterFrame, "帧之后没有 GET /api/canvas（realign 那一跳没发生）").toBe(true);

  // ── 跳 4：卡真的建成了（上屏＋落盘）——证明红不在"建卡失败" ─────────────
  await expect(nodeCard(page, nodeId)).toBeVisible({ timeout: UI_TIMEOUT_MS });
  await expect
    .poll(() => readNodeFromDisk(nodeId) !== undefined, {
      timeout: UI_TIMEOUT_MS,
      message: "canvas.json 里没有刚建的生成任务卡",
    })
    .toBe(true);

  // ── 跳 5（排序见证）：frameAt < commitAt ─────────────────────────────
  // 这一跳是"接缝真的被踩中"的**入场券**：帧晚到／提交先完成时，本条必须红。
  // commitAt 取"建卡回执之后第一发 GET /api/canvas 的 body 解析落地"——handler 在
  // `pullForUserAction()` 返回后**同步**调 `controller.commitUserAction()`（中间无 await），
  // 所以它是提交时刻的严格下界；帧在下界之前 = 帧先于提交。
  await expect
    .poll(
      async () => {
        const state = await readSeamProbe(page);
        const request = findProbeEvent(state.events, "create-request", 0);
        const response =
          request === undefined
            ? undefined
            : findProbeEvent(state.events, "create-response", request.at);
        return (
          response !== undefined &&
          findProbeEvent(state.events, "canvas-get-body", response.at) !== undefined
        );
      },
      { timeout: UI_TIMEOUT_MS, message: "建卡后的拉取没有在页面内落地（拿不到提交下界）" },
    )
    .toBe(true);

  const probe = await readSeamProbe(page);
  const createRequestEvent = requireProbeEvent(
    findProbeEvent(probe.events, "create-request", 0),
    "create-request（POST /api/canvas/generation-task 发出）",
  );
  const createResponseEvent = requireProbeEvent(
    findProbeEvent(probe.events, "create-response", createRequestEvent.at),
    "create-response（建卡回执到达页面）",
  );
  const frameEvent = requireProbeEvent(
    findProbeEvent(probe.events, "frame", createRequestEvent.at),
    "frame（建卡后的 canvas_updated 帧）",
  );
  const commitAtEvent = requireProbeEvent(
    findProbeEvent(probe.events, "canvas-get-body", createResponseEvent.at),
    "canvas-get-body（建卡后那一发拉取落地 = 提交下界）",
  );

  const frameAt = frameEvent.at;
  const commitAt = commitAtEvent.at;
  const orderingReading =
    `frameAt=${String(frameAt)} commitAt=${String(commitAt)} ` +
    `deltaMs=${String(commitAt - frameAt)} createResponseAt=${String(createResponseEvent.at)}`;
  test.info().annotations.push({
    type: "S1 排序读数（帧 vs 提交）",
    description: orderingReading,
  });
  console.log(`[S1-seam-order] ${orderingReading}`);
  expect(
    frameAt,
    `seam not exercised（帧未先于提交）: ${orderingReading}`,
  ).toBeLessThan(commitAt);

  // 并列记录（不是主断言）：P-26 的已知现场——菜单是否关、有没有假警报。
  const menuStillOpen = await menu.isVisible();
  const menuText = menuStillOpen ? (await menu.innerText().catch(() => "")).slice(0, 400) : "";
  test
    .info()
    .annotations.push({
      type: "P-26 现场（并列记录，不作断言）",
      description: `建卡后菜单可见=${String(menuStillOpen)}；文案=${menuText}`,
    });

  // 让建卡 handler（refreshCanvas／假失败那一路）彻底结算，再按撤销。
  await page.waitForTimeout(SETTLE_AFTER_CREATE_MS);
  await clickBlankSpot(page);

  // ── 末跳（正确行为）：Ctrl+Z ⇒ 节点从 DOM 消失 ＋ canvas.json 不再含它 ──
  // 当前 P-28：撤销栈里没有"建卡前"那一条（帧的 setCurrent 覆盖 + commit 去重），
  // 这一下无事可做 ⇒ 此处红。
  await page.keyboard.press("Control+z");

  await expect(nodeCard(page, nodeId)).toHaveCount(0, { timeout: UI_TIMEOUT_MS });

  await expect
    .poll(() => readNodeFromDisk(nodeId) === undefined, {
      timeout: UI_TIMEOUT_MS,
      message: "撤销后 canvas.json 仍含该节点（撤销没有落盘）",
    })
    .toBe(true);
});

/**
 * ★ 2026-10-19 控制者方案 A：给 `2919bd38` 的 `hasUnsavedLocalChanges()` 闸做 e2e 红证。
 *
 * 第一条用例踩的是"帧先于提交"，但它**不覆盖**新闸：创建后的 realign GET 毫秒级完成，
 * 且盘面与手里结构相同（`"unchanged"`），随后还等 1.5s 才按 Ctrl+Z——没有"GET 在飞时
 * 本地动了一笔"的窗口。本用例用 `page.route` 把 realign 的 `GET /api/canvas` 响应**扣住**，
 * 在飞行中拖卡（真本地修改），再放行：
 * - 修法态：闸看到 `hasUnsavedLocalChanges()` 为真 ⇒ `"skipped"`，外部卡不上屏、
 *   本地拖动位置不被覆盖，Ctrl+Z 能回到拖动前；
 * - 撤闸态：响应回来直接 `"replace"` ⇒ 外部卡上屏、本地拖动被覆盖，断言必红。
 */
test("route 栅栏：realign GET 在飞时本地拖一笔 ⇒ gate skipped（本地不被覆盖，Ctrl+Z 正常）", async ({
  page,
}) => {
  const timeline = watchCanvasTimeline(page);
  await installSeamProbe(page);

  const runTag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const seedId = await createTextNode(`gate-fence seed ${runTag}\n`, { x: 860, y: 260 });

  await bootCanvas(page);
  await expect(nodeCard(page, seedId)).toBeVisible({ timeout: UI_TIMEOUT_MS });
  await expect
    .poll(() => timeline.socketSeen(), {
      timeout: UI_TIMEOUT_MS,
      message: "页面没有建立 /ws 连接（route 栅栏的前提）",
    })
    .toBe(true);
  await page.waitForTimeout(SOCKET_CONNECT_SETTLE_MS);

  const seedCard = nodeCard(page, seedId);
  const preDragBox = await seedCard.boundingBox();
  if (preDragBox === null) throw new Error("种子卡不在视口内，拿不到拖动前包围盒");

  const held = await holdNextCanvasGet(page);
  try {
    // 外部写 ⇒ 真盘变化 + WS 广播 ⇒ 页面 realign 发出 GET；route 扣住它的响应。
    const externalId = await createTextNode(`gate-fence external ${runTag}\n`, {
      x: 860,
      y: 650,
    });
    await expect
      .poll(() => held.hitSeen(), {
        timeout: UI_TIMEOUT_MS,
        message: "realign 的 GET /api/canvas 没有被 route 扣住（栅栏没命中）",
      })
      .toBe(true);
    console.log(`[S1-gate-fence] GET 在飞 externalId=${externalId}`);

    // 在飞窗口内做一笔真本地修改：拖种子卡（松手即 commitHistory + scheduleSave）。
    await dragNode(page, seedId);
    const postDragBox = await seedCard.boundingBox();
    if (postDragBox === null) throw new Error("拖动后拿不到种子卡包围盒");
    const dragDeltaX = Math.round(postDragBox.x - preDragBox.x);
    const dragDeltaY = Math.round(postDragBox.y - preDragBox.y);
    expect(
      Math.hypot(dragDeltaX, dragDeltaY),
      "拖卡没有产生位移（本地修改未发生，栅栏窗口是空的）",
    ).toBeGreaterThan(20);
    console.log(
      `[S1-gate-fence] 本地已动一笔 dx=${String(dragDeltaX)} dy=${String(dragDeltaY)}`,
    );

    const bodyCountBefore = (await readSeamProbe(page)).events.filter(
      (event) => event.kind === "canvas-get-body",
    ).length;
    held.release();
    await expect
      .poll(
        async () =>
          (await readSeamProbe(page)).events.filter(
            (event) => event.kind === "canvas-get-body",
          ).length,
        { timeout: UI_TIMEOUT_MS, message: "被扣住的 GET 没有在页面内落地" },
      )
      .toBeGreaterThan(bodyCountBefore);
    await page.waitForTimeout(GATE_SETTLE_MS);

    const externalVisible = (await nodeCard(page, externalId).count()) > 0;
    console.log(`[S1-gate-fence] 已放行/已落地 externalVisible=${String(externalVisible)}`);

    // 闸生效：响应回来时本地有未保存改动 ⇒ 不套用服务端版。
    await expect(
      nodeCard(page, externalId),
      "本地有未保存改动时 realign 仍把外部卡套上（gate 未生效）",
    ).toHaveCount(0);
    const afterReleaseBox = await seedCard.boundingBox();
    if (afterReleaseBox === null) throw new Error("放行后拿不到种子卡包围盒");
    expect(
      Math.abs(afterReleaseBox.x - postDragBox.x),
      "本地拖动位置被 realign 响应覆盖了（gate 未生效）",
    ).toBeLessThanOrEqual(POSITION_TOLERANCE_PX);
    expect(
      Math.abs(afterReleaseBox.y - postDragBox.y),
      "本地拖动位置被 realign 响应覆盖了（gate 未生效）",
    ).toBeLessThanOrEqual(POSITION_TOLERANCE_PX);

    // Ctrl+Z 正常：拖动那一条仍在撤销栈里，能回到拖动前。
    await clickBlankSpot(page);
    await page.keyboard.press("Control+z");
    await expect
      .poll(
        async () => {
          const box = await seedCard.boundingBox();
          return box === null
            ? Number.POSITIVE_INFINITY
            : Math.max(Math.abs(box.x - preDragBox.x), Math.abs(box.y - preDragBox.y));
        },
        { timeout: UI_TIMEOUT_MS, message: "Ctrl+Z 后没有回到拖动前位置（撤销异常）" },
      )
      .toBeLessThanOrEqual(POSITION_TOLERANCE_PX);
    console.log("[S1-gate-fence] Ctrl+Z 已回到拖动前位置");
  } finally {
    held.release();
    await held.unhook();
  }
});

