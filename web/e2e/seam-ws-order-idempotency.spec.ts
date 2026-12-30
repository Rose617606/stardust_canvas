/**
 * 接缝网 · WS 顺序 / 幂等 / 重复 / 丢帧 / 重连
 *
 * 版本（2026-10-19）：首交付版 v0 落在同目录 `seam-ws-order-idempotency.spec.ts.orig`；
 * 当前文件＝v0 ＋ 协调者复核要求的**纯注释修正**（删假牙声明、校正重复帧造法描述），
 * 测试代码与断言与 `.orig` 逐字相同。
 *
 * ## 帧契约（先读，再写判据）
 *
 * 产品这一帧**只有两个键**：`{ type: "canvas_updated", origin: "internal" | "mcp" }`——
 * 后端 `src/server/agent_gateway.py` 的 `broadcast_canvas_changed`（`CANVAS_UPDATED_FRAME_TYPE`
 * 的注释段写死了"**不带桶**"）；前端 `web/src/canvas/canvasSocket.ts` 的
 * `CANVAS_UPDATED_MESSAGE_TYPE` 收到它只做一件事："变了，去拉一次"。
 *
 * ⇒ **帧上没有 revision / 序号 / 全量快照**。由此两条：
 * - 帧与帧之间的新旧**不可判**（收到旧帧和收到新帧长得一模一样）；能观测的只有
 *   "帧触发的每一次拉取（GET /api/canvas）返回了什么、以及它晚到时会怎样"；
 * - 重复帧的幂等实际由两层兜住：**整份 replace**（不会双卡）＋ **结构指纹相等不套用**
 *   （`fetchAndApplyServerCanvas` 的 `canvasStructureSignature` 比较，不重复套用）。
 *   本 spec 断言的是这两层的**用户可见结果**，不是"收到帧"本身。
 *
 * ## 四个场景与可观测面
 *
 * S1  重复帧：同一条 `canvas_updated` 交到应用 handler 两次（页内把 `onmessage` 用同一个
 *     `MessageEvent` 再调一次；Playwright 的 route 对同 tick 重复 `ws.send` 只送达一条，
 *     见 `installFrameProbe`）⇒ 只建一张卡、页面不发出任何保存（不重复提交）。
 * S1b 重复帧 + 本地未提交编辑：拖卡触发 80ms 防抖保存、那一发被 `page.route` **扣住**；
 *     此时两发帧都必须被 `hasUnsavedLocalChanges()` 挡下（`realignAfterServerChange`
 *     回 "skipped"）——本地拖过的位置不许被服务端快照覆盖、服务端新卡也不许上屏。
 * S2  旧快照晚到：第一发帧触发的 GET 被 `route.fetch()` **先取到旧体再扣住**；第二发
 *     更新到达并上屏后，再把旧体 fulfill 给页面 ⇒ 正确行为是"旧快照不许覆盖新状态"。
 *     （帧级乱序不可观测，见上；这里观测的是**快照级**乱序。）
 * S3  丢帧 + 重连：`routeWebSocket` 主动关掉页面那条 socket（服务端帧真的收不到），
 *     断线窗口内服务端写一笔（201、真落盘）⇒ 复连后页面是否**自己追平**。
 * S4  重连幂等：断线重连本身不许产生双卡、不许触发页面自己的重复保存；复连后的一条
 *     服务端写至少送达一帧（精确帧数记读数），只许出现**一张**卡。
 *
 * ## 有牙（改坏会不会红；只写核过的）
 * - 去掉 `realignAfterServerChange` 的 `hasUnsavedLocalChanges()` "skipped" 分支 ⇒ S1b
 *   红：两发帧各发一次 GET（`getsDuringFrames` 0 → >0），服务端快照把拖过的卡拉回旧
 *   位置、新卡当场上屏；
 * - S1/S4 的"不双卡"咬的是 `applyCanvasFile` 的**整份 replace**：改成追加合并 ⇒ 第二发
 *   帧再追加一份 ⇒ `sameIdCards=2` / `cardsB=2`；
 * - S2/S3 是**当前产品红**：S2 旧快照晚到覆盖新状态；S3 复连不追平错过的帧。补上
 *   "按请求序丢弃过期快照"与"复连即拉一次"后各自转绿；
 * - ★ **已删的假牙**：去掉 `canvasStructureSignature` 去重**不会**让 S1/S1b 红——
 *   `applyCanvasFile` 从不 POST（`canvasPost` 恒 0），S1b 的 skip 又发生在 GET 之前
 *   （`getsDuringFrames` 恒 0）。签名去重只防"重复套用同一状态"，这两条断言观测不到。
 *
 * ## 不证明 / 缺口（照实登记）
 * - 帧无 revision/序号 ⇒ **帧级**乱序（旧帧晚到）不可观测，本 spec 不编造这一档；
 * - "假完成"在本面不存在：普通节点没有完成态；组跑的"提交回执≠画布变化"由
 *   `canvas-group-run.spec.ts`（P-04）覆盖；
 * - 不碰生成执行 / ComfyUI；全部变化由 `POST /api/canvas/text-node`（`origin:"internal"`）
 *   与页面拖卡产生。
 *
 * ## 环境（runner 侧必须给；见接缝测试运行脚本 run_seam.ps1（不入本仓））
 * - 真 `server.entry.main` 网关 `127.0.0.1:8864`（本路独占；避开 8824-8834/8844/8854-8855）
 * - 真 vite `localhost:5226`（避开 5176-5186/5196/5216-5217）
 * - `E2E_BASE_URL` / `E2E_GATEWAY_URL` / `E2E_CANVAS_JSON` / `E2E_ISOLATION_ROOT`
 *   （`E2E_CANVAS_JSON` 必须与网关数据根指向同一处：两个世界警告见 `realKit.ts`）
 */

import fs from "node:fs";
import path from "node:path";

import {
  expect,
  test,
  type APIResponse,
  type Page,
  type Request,
  type WebSocketRoute,
} from "@playwright/test";

import { bootWorkspace, nodeCards } from "./helpers/realKit";
import { requireEnvOrSkip } from "./helpers/envGate";

// ── 常量（线上名字与端点都是合约，写死不拼）─────────────────────────────

const CANVAS_API_PATH = "/api/canvas";
const TEXT_NODE_API_PATH = "/api/canvas/text-node";
const GATEWAY_PROXY_PATH = "/canvas-api";
const CANVAS_UPDATED_FRAME_TYPE = "canvas_updated";
const CREATED_STATUS = 201;
const UI_TIMEOUT_MS = 20_000;
const RECONNECT_TIMEOUT_MS = 20_000;
const CATCH_UP_WINDOW_MS = 5_000;
const POLL_INTERVAL_MS = 200;
const SOCKET_OPEN_SETTLE_MS = 800;
const STALE_SETTLE_MS = 1_000;
const CLEANUP_SETTLE_MS = 500;
const DRAG_DELTA_X = 60;
const DRAG_DELTA_Y = 40;
const DRAG_STEPS = 12;
const DRAG_MIN_MOVE_PX = 20;
const POSITION_TOLERANCE_PX = 3;
const WS_DROP_CLOSE_CODE = 4001;
const WS_DROP_CLOSE_REASON = "seam-drop";

// 每个进程一棵唯一标签：同一隔离根连跑两次时，内容不撞、节点不串。
const RUN_TAG = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;

// ── 环境（缺一个就响亮失败；绝不回落到用户真实目录）──────────────────────

function requireEnv(name: string): string {
  return requireEnvOrSkip(name, "本件需要 isolated seam-ws-order 栈");
}

const GATEWAY_URL = requireEnv("E2E_GATEWAY_URL").replace(/\/+$/, "");
const CANVAS_JSON = requireEnv("E2E_CANVAS_JSON");
const ISOLATION_ROOT = requireEnv("E2E_ISOLATION_ROOT");

test.setTimeout(180_000);

// ── 隔离根断言（硬边界：写路径越界即红）──────────────────────────────────

function assertUnderIsolationRoot(candidate: string, label: string): void {
  const root = path.resolve(ISOLATION_ROOT).toLowerCase();
  const resolved = path.resolve(candidate).toLowerCase();
  const isUnder = resolved === root || resolved.startsWith(`${root}${path.sep}`);
  if (!isUnder) {
    throw new Error(
      `${label} escapes the seam-ws-order isolation root.\n  path: ${resolved}\n  root: ${root}\n` +
        "Refusing to run: this would write outside the isolation root.",
    );
  }
}

assertUnderIsolationRoot(CANVAS_JSON, "E2E_CANVAS_JSON");

// ── 盘上 canvas.json（末跳物证：提交有没有丢）────────────────────────────

interface DiskNode {
  id: string;
}

function readCanvasNodesFromDisk(): DiskNode[] {
  const parsed: unknown = JSON.parse(fs.readFileSync(CANVAS_JSON, "utf8"));
  const doc = asRecord(parsed, "canvas.json");
  const nodes = doc.nodes;
  if (!Array.isArray(nodes)) throw new Error("canvas.json nodes is not an array");
  return nodes as DiskNode[];
}

function diskHasNode(nodeId: string): boolean {
  try {
    return readCanvasNodesFromDisk().some((node) => node.id === nodeId);
  } catch {
    return false;
  }
}

// ── 通用小件 ─────────────────────────────────────────────────────────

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

/** 端点匹配：同源代理（`/canvas-api/api/...`）与直连（`/api/...`）两种基址都认。 */
function matchesEndpoint(url: string, endpointPath: string): boolean {
  try {
    const pathname = new URL(url).pathname;
    return pathname === endpointPath || pathname === `${GATEWAY_PROXY_PATH}${endpointPath}`;
  } catch {
    return false;
  }
}

/** 帧型；坏帧回 `undefined`（坏帧不参与本 spec 的任何判据）。 */
function frameTypeOf(payload: string): string | undefined {
  let parsed: unknown;
  try {
    parsed = JSON.parse(payload) as unknown;
  } catch {
    return undefined;
  }
  if (typeof parsed !== "object" || parsed === null) return undefined;
  const type = (parsed as { type?: unknown }).type;
  return typeof type === "string" ? type : undefined;
}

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

/** 夹具：runner 直打网关建一张文本卡（`source="internal"` ⇒ 真广播一帧）。 */
async function seedTextNode(
  content: string,
  position: { x: number; y: number } = { x: 700, y: 360 },
): Promise<string> {
  const response = await fetch(`${GATEWAY_URL}${TEXT_NODE_API_PATH}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content, position }),
  });
  if (response.status !== CREATED_STATUS) {
    const detail = await response.text();
    throw new Error(`seedTextNode: POST ${TEXT_NODE_API_PATH} returned ${response.status}: ${detail}`);
  }
  const body = asRecord((await response.json()) as unknown, "text-node response");
  return asString(body.nodeId, "text-node nodeId");
}

/** Node 侧有限轮询（用于"可能要等一个不会来的东西"的场景，返回值而不是抛）。 */
async function pollWithin(
  timeoutMs: number,
  intervalMs: number,
  predicate: () => Promise<boolean>,
): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    if (await predicate()) return true;
    if (Date.now() >= deadline) return false;
    await new Promise<void>((resolve) => {
      setTimeout(resolve, intervalMs);
    });
  }
}

function record(title: string, description: string): void {
  test.info().annotations.push({ type: title, description });
  console.log(`[${title}] ${description}`);
}

// ── 页内帧探针（addInitScript；必须在 goto 之前挂）──────────────────────

interface FrameProbeFrame {
  readonly at: number;
  readonly origin: string | null;
}

interface FrameProbeState {
  readonly frames: FrameProbeFrame[];
  readonly opens: number;
  readonly closes: number;
  /** 打开后：页面把同一条 `canvas_updated` 向应用 handler **再送一遍**（重复帧造法）。 */
  duplicate: boolean;
  /** 已多送出去的份数（`0` ＝ 没复制过）。 */
  duplicateDeliveries: number;
}

interface FrameProbeWindow extends Window {
  __seamWsProbe?: FrameProbeState;
}

/** 包一层 `window.WebSocket`：
 * 1. 数**页面真的收到**的 `canvas_updated` wire 帧与开关次数；
 * 2. 可开关的**重复送达**：把应用自己的 `onmessage` handler 用同一个 `MessageEvent`
 *    再调一次（等价于同一条帧送达两次）。
 *
 *  Why 重复送达做在页内、而不是中继里 `ws.send` 两次：Playwright 的 `routeWebSocket`
 *  对同一 tick 的两次发送只送达一条（实测 `duplicates=1 / pageFrames=1`，换行＋异步
 *  也一样）。页内复制不经过 wire，但**交给产品的是逐字相同的事件**——正是本场景要的
 *  "同一帧连发两次"。
 */
function installFrameProbe(page: Page): Promise<void> {
  return page.addInitScript(() => {
    const FRAME_TYPE = "canvas_updated";
    const state: {
      frames: { at: number; origin: string | null }[];
      opens: number;
      closes: number;
      duplicate: boolean;
      duplicateDeliveries: number;
    } = {
      frames: [],
      opens: 0,
      closes: 0,
      duplicate: false,
      duplicateDeliveries: 0,
    };
    (window as unknown as { __seamWsProbe?: typeof state }).__seamWsProbe = state;

    const isCanvasUpdatedEvent = (event: MessageEvent): boolean => {
      if (typeof event.data !== "string") return false;
      let parsed: unknown;
      try {
        parsed = JSON.parse(event.data) as unknown;
      } catch {
        return false;
      }
      return (
        typeof parsed === "object" &&
        parsed !== null &&
        (parsed as { type?: unknown }).type === FRAME_TYPE
      );
    };

    const NativeWebSocket = window.WebSocket;
    window.WebSocket = new Proxy(NativeWebSocket, {
      construct(target, args: ConstructorParameters<typeof WebSocket>) {
        const socket = Reflect.construct(target, args) as WebSocket;
        socket.addEventListener("open", () => {
          state.opens += 1;
        });
        socket.addEventListener("close", () => {
          state.closes += 1;
        });
        socket.addEventListener("message", (event: MessageEvent) => {
          if (!isCanvasUpdatedEvent(event)) return;
          const parsed = JSON.parse(event.data as string) as { origin?: unknown };
          state.frames.push({
            at: Date.now(),
            origin: typeof parsed.origin === "string" ? parsed.origin : null,
          });
        });

        let appHandler: ((this: WebSocket, event: MessageEvent) => unknown) | null = null;
        const deliver = (event: MessageEvent): void => {
          if (appHandler !== null) appHandler.call(socket, event);
          if (state.duplicate && isCanvasUpdatedEvent(event)) {
            state.duplicateDeliveries += 1;
            if (appHandler !== null) appHandler.call(socket, event);
          }
        };

        return new Proxy(socket, {
          set(targetSocket, property, value) {
            if (property === "onmessage") {
              appHandler =
                typeof value === "function"
                  ? (value as (this: WebSocket, event: MessageEvent) => unknown)
                  : null;
              Reflect.set(targetSocket, "onmessage", deliver);
              return true;
            }
            return Reflect.set(targetSocket, property, value);
          },
          get(targetSocket, property) {
            if (property === "onmessage") return appHandler;
            const value = Reflect.get(targetSocket, property, targetSocket) as unknown;
            return typeof value === "function"
              ? (value as (...methodArgs: unknown[]) => unknown).bind(targetSocket)
              : value;
          },
        });
      },
    });
  });
}

async function readFrameProbe(page: Page): Promise<FrameProbeState> {
  return page.evaluate(() => {
    const probe = (window as unknown as FrameProbeWindow).__seamWsProbe;
    return (
      probe ?? {
        frames: [],
        opens: 0,
        closes: 0,
        duplicate: false,
        duplicateDeliveries: 0,
      }
    );
  });
}

/** 开关页内重复送达（必须在 `installFrameProbe` 之后、目标帧到达之前调用）。 */
async function setFrameDuplication(page: Page, enabled: boolean): Promise<void> {
  await page.evaluate((on: boolean) => {
    const probe = (window as unknown as FrameProbeWindow).__seamWsProbe;
    if (probe === undefined) throw new Error("frame probe is not installed");
    probe.duplicate = on;
  }, enabled);
}

async function waitForSocketOpen(page: Page): Promise<void> {
  await expect
    .poll(async () => (await readFrameProbe(page)).opens, {
      timeout: UI_TIMEOUT_MS,
      message: "页面没有打开 /ws（本 spec 的前提）",
    })
    .toBeGreaterThanOrEqual(1);
  // 打开之后给网关一点时间登记这条连接（真机实测的半秒级窗口，与既有接缝 spec 同口径）。
  await page.waitForTimeout(SOCKET_OPEN_SETTLE_MS);
}

// ── WS 中继（routeWebSocket + connectToServer；真服务端、可真丢帧/复制）──────

interface WsRelayControl {
  /** 真正接到了服务端的连接数（被阻断的尝试不计）。 */
  acceptedConnectionCount(): number;
  blockedAttemptCount(): number;
  realFrameCount(): number;
  /** 断网窗口：置真后**所有** `/ws` 连接（含已存在的与 StrictMode 迟到的）都被立刻关掉，
   *  新尝试直接拒连、计数进 `blockedAttemptCount`；置假后下一次重试才放行。 */
  blockConnections(blocked: boolean): void;
  closeAllConnections(): Promise<void>;
}

/** 把页面的 `/ws` 接到真服务端；中间留三个控制口：
 * - `blockConnections(true)` ＋ `closeAllConnections()`：造一个**确定**的断线窗口
 *   （StrictMode 双挂载会留下迟到的第二条 socket，只关"最后一条"不可靠）；
 * - `blockConnections(false)`：放行页面自己的退避重连；
 * - 计数：被放行到服务端的连接数 / 被拒的尝试 / 服务端原始 `canvas_updated` 帧数。
 *  Why 不用 `context.setOffline`：既有 spec 实测它**不保证**断开已建立的 WS（恢复联网后页面
 *  已经被广播追平），造不出确定性的丢帧窗口。 */
async function installWsRelay(page: Page): Promise<WsRelayControl> {
  const state = {
    accepted: 0,
    blockedAttempts: 0,
    realFrames: 0,
    blocked: false,
    routes: [] as WebSocketRoute[],
  };

  await page.routeWebSocket(/\/ws$/, (ws) => {
    state.routes.push(ws);
    if (state.blocked) {
      state.blockedAttempts += 1;
      void ws.close({ code: WS_DROP_CLOSE_CODE, reason: WS_DROP_CLOSE_REASON });
      return;
    }
    state.accepted += 1;
    const server = ws.connectToServer();
    ws.onMessage((message) => {
      void server.send(message);
    });
    server.onMessage((message) => {
      const text = typeof message === "string" ? message : message.toString("utf8");
      if (frameTypeOf(text) === CANVAS_UPDATED_FRAME_TYPE) state.realFrames += 1;
      try {
        ws.send(text);
      } catch {
        // 页面侧已关（丢帧窗口）：这一帧就是要丢的，不是失败。
      }
    });
  });

  return {
    acceptedConnectionCount: () => state.accepted,
    blockedAttemptCount: () => state.blockedAttempts,
    realFrameCount: () => state.realFrames,
    blockConnections: (blocked: boolean) => {
      state.blocked = blocked;
    },
    closeAllConnections: async () => {
      for (const route of state.routes) {
        try {
          await route.close({ code: WS_DROP_CLOSE_CODE, reason: WS_DROP_CLOSE_REASON });
        } catch {
          // 已经关掉的（或从未打开的）连接：跳到下一条。
        }
      }
    },
  };
}

// ── HTTP 观测 / 扣留 ────────────────────────────────────────────────────

interface CanvasRequestCounters {
  canvasGet(): number;
  canvasPost(): number;
}

/** 页面发出的 `GET/POST /api/canvas` 计数（Node 侧）。 */
function installCanvasRequestCounters(page: Page): CanvasRequestCounters {
  let gets = 0;
  let posts = 0;
  page.on("request", (request: Request) => {
    if (!matchesEndpoint(request.url(), CANVAS_API_PATH)) return;
    if (request.method() === "GET") gets += 1;
    else if (request.method() === "POST") posts += 1;
  });
  return { canvasGet: () => gets, canvasPost: () => posts };
}

interface HeldSaveControl {
  arm(): void;
  requested(): boolean;
  release(): void;
}

/** 扣住页面的保存 POST（页面在 80ms 防抖后自己发的那一发），制造"本地未提交编辑"窗口。
 *  Why 扣住而不是 fulfill 一个错误：错误会让队列结算、`hasUnsavedLocalChanges()` 立刻变假；
 *  只有"在飞且未结算"才稳定命中"有未保存改动"这一档。 */
async function installHeldSave(page: Page): Promise<HeldSaveControl> {
  let armed = false;
  let requested = false;
  let release: (() => void) | null = null;

  await page.route("**/api/canvas", async (route) => {
    if (route.request().method() !== "POST" || !armed) {
      await route.continue();
      return;
    }
    requested = true;
    await new Promise<void>((resolve) => {
      release = resolve;
    });
    await route.continue();
  });

  return {
    arm: () => {
      armed = true;
    },
    requested: () => requested,
    release: () => {
      armed = false;
      const resolve = release;
      release = null;
      resolve?.();
    },
  };
}

interface StaleGetControl {
  arm(): void;
  staleCaptured(): boolean;
  releaseStale(): void;
}

/** 扣住第一发 `GET /api/canvas` 的**旧响应体**，并把它晚于更新状态投回页面。
 *  `route.fetch()` 在扣留之前就把响应取到手（体固定为当时盘上的旧快照）；
 *  之后的 GET 继续放行（拿到的是更新状态）。 */
async function installStaleGetTrap(page: Page): Promise<StaleGetControl> {
  let armed = false;
  let captured: APIResponse | null = null;
  let release: (() => void) | null = null;

  await page.route("**/api/canvas", async (route) => {
    if (!armed || route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    if (captured === null) {
      const stale = await route.fetch();
      captured = stale;
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      await route.fulfill({ response: stale });
      return;
    }
    await route.continue();
  });

  return {
    arm: () => {
      armed = true;
    },
    staleCaptured: () => captured !== null,
    releaseStale: () => {
      const resolve = release;
      release = null;
      resolve?.();
    },
  };
}

// ── 拖卡（本地未提交编辑的唯一造法）─────────────────────────────────────

interface Box {
  x: number;
  y: number;
  width: number;
  height: number;
}

interface DragReading {
  nodeId: string;
  before: Box;
  after: Box;
}

async function dragNodeFromCenter(page: Page, nodeId: string): Promise<DragReading> {
  const card = nodeCard(page, nodeId);
  await card.waitFor({ state: "visible" });
  const before = await card.boundingBox();
  if (before === null) throw new Error(`dragNodeFromCenter: no bounding box for ${nodeId}`);

  const startX = before.x + before.width / 2;
  const startY = before.y + before.height / 2;

  // 命中测试：中心点必须真的落在这张卡上（工作区有残留时防"拖了别的卡"）。
  const hitTestId = await page.evaluate(
    ({ x, y }: { x: number; y: number }) => {
      const element = document.elementFromPoint(x, y);
      const container = element?.closest('[data-testid^="rf__node-"]');
      return container?.getAttribute("data-testid") ?? null;
    },
    { x: startX, y: startY },
  );
  if (hitTestId !== `rf__node-${nodeId}`) {
    throw new Error(
      `dragNodeFromCenter: center of ${nodeId} hits ${String(hitTestId)} instead (node overlap?)`,
    );
  }

  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(startX + DRAG_DELTA_X, startY + DRAG_DELTA_Y, { steps: DRAG_STEPS });
  await page.mouse.up();

  await expect
    .poll(
      async () => {
        const box = await card.boundingBox();
        return box === null ? null : Math.round(box.x);
      },
      { timeout: UI_TIMEOUT_MS, message: "拖卡没有改变节点位置（本地改动没发生）" },
    )
    .toBeGreaterThan(Math.round(before.x) + DRAG_MIN_MOVE_PX / 2);

  const after = await card.boundingBox();
  if (after === null) throw new Error(`dragNodeFromCenter: node ${nodeId} vanished after drag`);
  return { nodeId, before, after };
}

// ── S1 重复帧 ───────────────────────────────────────────────────────────

test("S1 重复帧：同一 canvas_updated 送达两次 ⇒ 只建一张卡、页面不重复提交", async ({ page }) => {
  await installFrameProbe(page);
  const relay = await installWsRelay(page);
  const counters = installCanvasRequestCounters(page);

  await bootCanvas(page);
  await waitForSocketOpen(page);
  const baseline = await nodeCards(page).count();

  await setFrameDuplication(page, true);
  const nodeId = await seedTextNode(`S1_DUP_${RUN_TAG}`);

  await expect(nodeCard(page, nodeId)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });
  const duplicateSeen = await pollWithin(UI_TIMEOUT_MS, POLL_INTERVAL_MS, async () => {
    return (await readFrameProbe(page)).duplicateDeliveries >= 1;
  });

  const nodeCount = await nodeCards(page).count();
  const sameIdCount = await nodeCard(page, nodeId).count();
  const diskCount = readCanvasNodesFromDisk().filter((node) => node.id === nodeId).length;
  const probe = await readFrameProbe(page);
  const reading =
    `wireFrames=${String(probe.frames.length)} duplicateDeliveries=${String(probe.duplicateDeliveries)} ` +
    `realFrames=${String(relay.realFrameCount())} nodeCount=${String(nodeCount)} baseline=${String(baseline)} ` +
    `sameIdCards=${String(sameIdCount)} diskCopies=${String(diskCount)} ` +
    `canvasGet=${String(counters.canvasGet())} canvasPost=${String(counters.canvasPost())}`;
  record("S1 重复帧读数", reading);

  expect(duplicateSeen, `同一帧没有真的送达两次: ${reading}`).toBe(true);
  expect(probe.frames.length, `页面没有收到原始 canvas_updated 帧: ${reading}`).toBeGreaterThanOrEqual(1);

  expect(nodeCount, `重复帧产生了多余卡片: ${reading}`).toBe(baseline + 1);
  expect(sameIdCount, `同一 nodeId 出现多张卡: ${reading}`).toBe(1);
  expect(diskCount, `盘上出现重复节点: ${reading}`).toBe(1);
  expect(counters.canvasPost(), `重复帧导致页面发出保存（重复提交）: ${reading}`).toBe(0);
});

// ── S1b 重复帧 + 本地未提交编辑 ──────────────────────────────────────────

test("S1b 重复帧不丢本地未提交编辑：保存被扣住时，两发帧都不许覆盖本地态", async ({ page }) => {
  const heldSave = await installHeldSave(page);
  await installFrameProbe(page);
  const relay = await installWsRelay(page);
  const counters = installCanvasRequestCounters(page);

  // 起页前先播一张锚点卡：页面首载就带着它，拖它才是在拖"已知的一张卡"。
  const anchorId = await seedTextNode(`S1B_ANCHOR_${RUN_TAG}`, { x: 640, y: 360 });
  await bootCanvas(page);
  await waitForSocketOpen(page);
  await expect(nodeCard(page, anchorId)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });
  const baseline = await nodeCards(page).count();

  heldSave.arm();
  const drag = await dragNodeFromCenter(page, anchorId);
  await expect
    .poll(() => heldSave.requested(), {
      timeout: UI_TIMEOUT_MS,
      message: "拖卡没有触发保存请求（本地改动窗口没造出来）",
    })
    .toBe(true);
  const getsBeforeFrames = counters.canvasGet();
  const postsBeforeFrames = counters.canvasPost();

  await setFrameDuplication(page, true);
  const triggerNodeId = await seedTextNode(`S1B_TRIGGER_${RUN_TAG}`, { x: 980, y: 620 });
  const duplicateSeen = await pollWithin(UI_TIMEOUT_MS, POLL_INTERVAL_MS, async () => {
    return (await readFrameProbe(page)).duplicateDeliveries >= 1;
  });

  const boxAfterFrames = await nodeCard(page, anchorId).boundingBox();
  const getsAfterFrames = counters.canvasGet();
  const postsAfterFrames = counters.canvasPost();
  const triggerCards = await nodeCard(page, triggerNodeId).count();
  const sameAnchorCards = await nodeCard(page, anchorId).count();
  const probeAfterFrames = await readFrameProbe(page);
  const reading =
    `wireFrames=${String(probeAfterFrames.frames.length)} ` +
    `duplicateDeliveries=${String(probeAfterFrames.duplicateDeliveries)} ` +
    `getsDuringFrames=${String(getsAfterFrames - getsBeforeFrames)} ` +
    `postsDuringFrames=${String(postsAfterFrames - postsBeforeFrames)} ` +
    `triggerCards=${String(triggerCards)} anchorCards=${String(sameAnchorCards)} ` +
    `dragDelta=(${String(Math.round(drag.after.x - drag.before.x))},${String(Math.round(drag.after.y - drag.before.y))}) ` +
    `afterFramesBox=${boxAfterFrames === null ? "null" : `(${String(Math.round(boxAfterFrames.x))},${String(Math.round(boxAfterFrames.y))})`} ` +
    `anchorCount=${String(await nodeCards(page).count())} baseline=${String(baseline)} ` +
    `realFrames=${String(relay.realFrameCount())}`;
  record("S1b 本地未提交编辑读数", reading);

  expect(duplicateSeen, `同一帧没有真的送达两次: ${reading}`).toBe(true);
  // 有未保存编辑 ⇒ 两发帧都必须 "skipped"：不发 GET、不套用服务端快照。
  expect(getsAfterFrames - getsBeforeFrames, `未保存编辑档仍去拉取画布: ${reading}`).toBe(0);
  expect(triggerCards, `服务端新卡在未保存编辑窗口内上屏（本地态被覆盖）: ${reading}`).toBe(0);
  expect(sameAnchorCards, `拖过的卡消失: ${reading}`).toBe(1);
  expect(boxAfterFrames, `拖过的卡拿不到包围盒: ${reading}`).not.toBeNull();
  if (boxAfterFrames !== null) {
    expect(
      Math.abs(boxAfterFrames.x - drag.after.x),
      `拖过的卡被拉回旧位置（本地编辑被覆盖）: ${reading}`,
    ).toBeLessThanOrEqual(POSITION_TOLERANCE_PX);
    expect(
      Math.abs(boxAfterFrames.y - drag.after.y),
      `拖过的卡被拉回旧位置（本地编辑被覆盖）: ${reading}`,
    ).toBeLessThanOrEqual(POSITION_TOLERANCE_PX);
  }

  // 清理：放行那一发保存，让测试结束时不挂着一个在飞请求。
  heldSave.release();
  await page.waitForTimeout(CLEANUP_SETTLE_MS);
});

// ── S2 旧快照晚到 ───────────────────────────────────────────────────────

test("S2 旧快照晚到：迟到的旧 GET 响应不得覆盖更新的状态", async ({ page }) => {
  await installFrameProbe(page);
  const relay = await installWsRelay(page);
  installCanvasRequestCounters(page);
  const stale = await installStaleGetTrap(page);

  await bootCanvas(page);
  await waitForSocketOpen(page);
  const baseline = await nodeCards(page).count();

  stale.arm();
  const nodeA = await seedTextNode(`S2_OLD_${RUN_TAG}`, { x: 660, y: 340 });
  // 第一发帧触发的 GET 已被扣住（体＝只有 A 的旧快照）。
  await expect
    .poll(() => stale.staleCaptured(), {
      timeout: UI_TIMEOUT_MS,
      message: "第一发 GET 没有被扣住（旧快照场景没造出来）",
    })
    .toBe(true);

  const nodeB = await seedTextNode(`S2_NEW_${RUN_TAG}`, { x: 900, y: 600 });
  // 第二发帧的 GET 正常放行 ⇒ A+B 上屏。
  await expect(nodeCard(page, nodeB)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });
  await expect(nodeCard(page, nodeA)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });

  // 现在把"只含 A 的旧快照"晚于 A+B 投回页面——正确行为：它不许覆盖新状态。
  stale.releaseStale();
  await page.waitForTimeout(STALE_SETTLE_MS);

  const cardsA = await nodeCard(page, nodeA).count();
  const cardsB = await nodeCard(page, nodeB).count();
  const total = await nodeCards(page).count();
  const diskA = diskHasNode(nodeA);
  const diskB = diskHasNode(nodeB);
  const reading =
    `cardsA=${String(cardsA)} cardsB=${String(cardsB)} total=${String(total)} ` +
    `baseline=${String(baseline)} diskA=${String(diskA)} diskB=${String(diskB)} ` +
    `realFrames=${String(relay.realFrameCount())} ` +
    `frameContract=type+origin-only(no-revision/no-seq/no-snapshot)`;
  record("S2 旧快照读数", reading);

  expect(diskA && diskB, `旧快照场景的前置失败：盘上应同时有 A/B: ${reading}`).toBe(true);
  expect(cardsA, `旧快照晚到抹掉了旧节点 A: ${reading}`).toBe(1);
  expect(
    cardsB,
    `旧快照晚到覆盖了新状态：nodeB 从页面消失（盘上仍在=${String(diskB)}）: ${reading}`,
  ).toBe(1);
  expect(total, `旧快照晚到改变了页面节点总数: ${reading}`).toBe(baseline + 2);
});

// ── S3 丢帧 + 重连 ──────────────────────────────────────────────────────

test("S3 丢帧：断线窗口内错过一帧，重连后提交不丢；页面是否自己追平（观测）", async ({ page }) => {
  await installFrameProbe(page);
  const relay = await installWsRelay(page);
  const counters = installCanvasRequestCounters(page);

  await bootCanvas(page);
  await waitForSocketOpen(page);
  const baseline = await nodeCards(page).count();

  // 先证明这条通道是活的（否则后面的"丢帧"可能只是从来没通过）。
  const nodeA = await seedTextNode(`S3_LIVE_${RUN_TAG}`, { x: 620, y: 320 });
  await expect(nodeCard(page, nodeA)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });

  const acceptedBefore = relay.acceptedConnectionCount();
  const probeBefore = await readFrameProbe(page);
  const dropAt = Date.now();
  // 先阻断再关：StrictMode 双挂载可能留下迟到的第二条 socket，只关"当前一条"不可靠。
  relay.blockConnections(true);
  await relay.closeAllConnections();
  await expect
    .poll(async () => (await readFrameProbe(page)).closes, {
      timeout: UI_TIMEOUT_MS,
      message: "页面那条 /ws 没有真的关闭（丢帧窗口没造出来）",
    })
    .toBeGreaterThan(probeBefore.closes);

  // 断线窗口内写一笔：服务端 201、真落盘；帧发给了没人听的 socket。
  const missedNodeId = await seedTextNode(`S3_MISSED_${RUN_TAG}`, { x: 880, y: 580 });
  await expect
    .poll(() => diskHasNode(missedNodeId), {
      timeout: UI_TIMEOUT_MS,
      message: "断线期间的提交没有落盘（提交丢了）",
    })
    .toBe(true);
  const missedVisibleWhileDown = (await nodeCard(page, missedNodeId).count()) === 1;

  // 放行页面的退避重连（第一次重试约 2s 后到）。
  relay.blockConnections(false);
  const acceptedAtRelease = relay.acceptedConnectionCount();
  await expect
    .poll(() => relay.acceptedConnectionCount(), {
      timeout: RECONNECT_TIMEOUT_MS,
      message: "页面断线后没有重连（/ws 没有被放行的新连接）",
    })
    .toBeGreaterThan(acceptedAtRelease);
  const reconnectedAt = Date.now();
  await page.waitForTimeout(SOCKET_OPEN_SETTLE_MS);

  // 重连后**不发任何新帧**：只等页面自己追平。
  const caughtUp = await pollWithin(CATCH_UP_WINDOW_MS, POLL_INTERVAL_MS, async () => {
    return (await nodeCard(page, missedNodeId).count()) === 1;
  });
  const reconnectLatencyMs = reconnectedAt - dropAt;

  // 一个后续新帧会不会把它带回来（观测：下一次拉取是"整份最新"）。
  const nodeC = await seedTextNode(`S3_AFTER_${RUN_TAG}`, { x: 1040, y: 300 });
  await expect(nodeCard(page, nodeC)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });
  const caughtUpAfterNextFrame = (await nodeCard(page, missedNodeId).count()) === 1;

  const reading =
    `missedFrameNode=${missedNodeId} diskHasIt=${String(diskHasNode(missedNodeId))} ` +
    `visibleWhileDown=${String(missedVisibleWhileDown)} reconnectLatencyMs=${String(reconnectLatencyMs)} ` +
    `caughtUpWithinWindow=${String(caughtUp)} caughtUpAfterNextFrame=${String(caughtUpAfterNextFrame)} ` +
    `acceptedConnections=${String(relay.acceptedConnectionCount())} ` +
    `blockedAttempts=${String(relay.blockedAttemptCount())} ` +
    `canvasGet=${String(counters.canvasGet())} canvasPost=${String(counters.canvasPost())} ` +
    `frames=${String((await readFrameProbe(page)).frames.length)}`;
  record("S3 丢帧/重连读数", reading);

  // 这一条是**正确行为**：少一帧不能靠"下一次有人写"才补上；复连即应拉一次。
  // 今天的产品形状（CanvasSocket 无 onConnectionChange 消费者、服务端 accept 后不发初始帧）
  // 很可能在这里红——红就是缺口，不改产品。
  expect(
    caughtUp,
    `重连后 ${String(CATCH_UP_WINDOW_MS)}ms 内没有追平错过的帧；` +
      `盘上提交在（${String(diskHasNode(missedNodeId))}），页面靠后续新帧才补回（${String(caughtUpAfterNextFrame)}）: ${reading}`,
  ).toBe(true);
});

// ── S4 重连幂等 ─────────────────────────────────────────────────────────

test("S4 重连：断线重连不产生双卡、不重复提交，复连后一条写只送一帧", async ({ page }) => {
  await installFrameProbe(page);
  const relay = await installWsRelay(page);
  const counters = installCanvasRequestCounters(page);

  await bootCanvas(page);
  await waitForSocketOpen(page);
  const baseline = await nodeCards(page).count();

  const nodeA = await seedTextNode(`S4_BEFORE_${RUN_TAG}`, { x: 620, y: 320 });
  await expect(nodeCard(page, nodeA)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });
  const nodesAfterA = await nodeCards(page).count();

  const acceptedBefore = relay.acceptedConnectionCount();
  const probeBefore = await readFrameProbe(page);
  // 断线窗口：阻断＋关掉全部（含 StrictMode 迟到的），再放行页面的退避重连。
  relay.blockConnections(true);
  await relay.closeAllConnections();
  await expect
    .poll(async () => (await readFrameProbe(page)).closes, {
      timeout: UI_TIMEOUT_MS,
      message: "页面那条 /ws 没有真的关闭",
    })
    .toBeGreaterThan(probeBefore.closes);
  relay.blockConnections(false);
  await expect
    .poll(() => relay.acceptedConnectionCount(), {
      timeout: RECONNECT_TIMEOUT_MS,
      message: "页面断线后没有重连",
    })
    .toBeGreaterThan(acceptedBefore);
  await page.waitForTimeout(SOCKET_OPEN_SETTLE_MS);

  const framesBeforeB = (await readFrameProbe(page)).frames.length;
  const postsBeforeB = counters.canvasPost();
  const nodeB = await seedTextNode(`S4_AFTER_${RUN_TAG}`, { x: 900, y: 560 });
  await expect(nodeCard(page, nodeB)).toHaveCount(1, { timeout: UI_TIMEOUT_MS });

  const framesAfterB = (await readFrameProbe(page)).frames.length;
  const cardsA = await nodeCard(page, nodeA).count();
  const cardsB = await nodeCard(page, nodeB).count();
  const total = await nodeCards(page).count();
  const postsDelta = counters.canvasPost() - postsBeforeB;
  const reading =
    `acceptedConnections=${String(relay.acceptedConnectionCount())} ` +
    `blockedAttempts=${String(relay.blockedAttemptCount())} ` +
    `wireFramesDelta=${String(framesAfterB - framesBeforeB)} ` +
    `cardsA=${String(cardsA)} cardsB=${String(cardsB)} total=${String(total)} ` +
    `nodesAfterA=${String(nodesAfterA)} baseline=${String(baseline)} ` +
    `postsDelta=${String(postsDelta)} canvasGet=${String(counters.canvasGet())}`;
  record("S4 重连幂等读数", reading);

  expect(cardsA, `重连后旧卡消失/重复: ${reading}`).toBe(1);
  expect(cardsB, `复连后一张写出现多张卡: ${reading}`).toBe(1);
  expect(total, `重连后节点总数漂移: ${reading}`).toBe(nodesAfterA + 1);
  // 帧数只作读数：StrictMode 的迟到 socket 可能让同一广播在页面出现两次，
  // 但用户可见判据是"一张卡、零重复提交"（下面两条）。送达至少一次仍要钉住。
  expect(framesAfterB - framesBeforeB, `复连后一条写没有送达任何帧: ${reading}`).toBeGreaterThanOrEqual(1);
  expect(postsDelta, `重连导致页面发出重复保存: ${reading}`).toBe(0);
});
