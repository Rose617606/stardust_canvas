/** 画布 WebSocket 传输层：一条 `/ws` 连接上的收发、重连与帧解析。
 *
 * 边界：
 * - **只负责"线"**：连接/断开/重连、把收到的字节解析成 JSON、按原值交给上层；
 *   按帧型分流是上层的事（本模块不认 `type` 的业务含义）。
 * - **一条连接可被多方消费**：构造时的 `onMessage` / `onConnectionChange` 之外，
 *   `subscribe` / `subscribeConnection` 只做加法，供聊天等第二消费者扇出——
 *   重连与广播因此只有一份，不会出现两条并行 WS。
 * - **出帧用返回值报告结果**：调用方（聊天）据 `false` 出"没发出去"的提示；
 *   未连接与发送异常走同一个出口，异常不穿过调用方的 React 事件边界。
 * - **重连是指数退避**：首档 2s、逐次翻倍、封顶 30s；稳定连接一段时间后复位，
 *   避免"网络已恢复却仍要等半分钟"。
 */

import { CANVAS_SOCKET_PATH } from "./constants";
import type { CanvasEdge, CanvasNode } from "../types/canvas";

/** WS 日志层；缺省不输出。 */
export interface CanvasSocketLogger {
  info(message: string): void;
  warn(message: string): void;
  error(message: string): void;
}

/** 缺省日志只吞消息：三个级别共用同一个空实现。 */
function discardLog(): void {
  // 故意留空：缺省不输出。
}

const NOOP_SOCKET_LOGGER: CanvasSocketLogger = {
  info: discardLog,
  warn: discardLog,
  error: discardLog,
};

const WS_LOG_TAG = "[CanvasSocket]";

/** 画布内容变更广播的帧型。跨端契约值，不得改动。 */
export const CANVAS_UPDATED_MESSAGE_TYPE = "canvas_updated";

/** 增量帧认的四个桶。缺键表示该桶为空；出现但形状不对则整帧丢弃。 */
export const CANVAS_UPDATED_BUCKET_KEYS = [
  "addedNodes",
  "addedEdges",
  "updatedNodes",
  "removedEdgeIds",
] as const;

/** 增量帧的服务端单调序号键。 */
export const CANVAS_UPDATED_SEQUENCE_KEY = "sequence";

/** 增量帧的版本凭证键：值＝写入完成后盘上那一版的凭证。 */
export const CANVAS_UPDATED_VERSION_KEY = "version";

/** 增量帧的改动来路键：区分"生成落卡"与"用户操作"，供上层决定是否播反馈。 */
export const CANVAS_UPDATED_CHANGE_ORIGIN_KEY = "changeOrigin";

/** 增量帧的来路词表。 */
export type CanvasChangeOrigin = "generation" | "user";
// 字面量推断（不写类型注解）：跨端契约检查按 `export const NAME = "…";` 的声明形态取值。
export const CANVAS_CHANGE_ORIGIN_GENERATION = "generation";
export const CANVAS_CHANGE_ORIGIN_USER = "user";

/** 解析后的增量帧。四个桶恒为数组（缺键即空表）。 */
export interface CanvasUpdatedBuckets {
  /** 落盘序号；`null`＝帧没带（旧服务端），此时不做顺序过滤。 */
  sequence: number | null;
  /** 这一帧对应的版本凭证；缺失或畸形时不出现，上层据此走保存前刷新。 */
  version?: string;
  /** 这一笔的来路；缺失或域外值时不出现，上层按"不是生成"处理。 */
  changeOrigin?: CanvasChangeOrigin;
  addedNodes: CanvasNode[];
  addedEdges: CanvasEdge[];
  updatedNodes: CanvasNode[];
  removedEdgeIds: string[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function hasNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/** 逐项校验一个数组字段；任何一项不合格 ⇒ 整个字段作废（返回 null）。
 *
 * Why 不跳过坏项：就地合并没有第二次机会，静默跳项会让内容永远缺失。 */
function readValidatedArray<Item>(
  value: unknown,
  accept: (entry: unknown) => Item | null,
): Item[] | null {
  if (!Array.isArray(value)) return null;
  const accepted: Item[] = [];
  for (let index = 0; index < value.length; index += 1) {
    const item = accept(value[index]);
    if (item === null) return null;
    accepted.push(item);
  }
  return accepted;
}

/** 节点列表：每项必须是带非空字符串 id 的对象。 */
function readNodeBucket(value: unknown): CanvasNode[] | null {
  return readValidatedArray(value, (entry) =>
    isRecord(entry) && hasNonEmptyString(entry.id)
      ? (entry as unknown as CanvasNode)
      : null,
  );
}

/** 边列表：`id` 非空，且 `source` / `target` 都是字符串（端点靠它们连）。 */
function readEdgeBucket(value: unknown): CanvasEdge[] | null {
  return readValidatedArray(value, (entry) => {
    if (!isRecord(entry) || !hasNonEmptyString(entry.id)) return null;
    const linkedEndpoints =
      typeof entry.source === "string" && typeof entry.target === "string";
    return linkedEndpoints ? (entry as unknown as CanvasEdge) : null;
  });
}

/** `removedEdgeIds`：只收非空字符串。 */
function readEdgeIds(value: unknown): string[] | null {
  return readValidatedArray(value, (entry) =>
    hasNonEmptyString(entry) ? entry : null,
  );
}

/** 取一个桶：键缺席＝空表；键在场则交给对应校验器，畸形回 `null`。 */
function readBucket<T>(
  message: Record<string, unknown>,
  key: string,
  reader: (value: unknown) => T[] | null,
): T[] | null {
  if (!(key in message)) return [];
  return reader(message[key]);
}

/** 序号：缺席（含显式 `undefined`）＝`null`；在场但不是整数 ⇒ `undefined`＝整帧畸形。 */
function readSequenceField(message: Record<string, unknown>): number | null | undefined {
  const raw = message[CANVAS_UPDATED_SEQUENCE_KEY];
  if (raw === undefined) return null;
  return typeof raw === "number" && Number.isInteger(raw) ? raw : undefined;
}

/** 凭证类字段：只采纳非空字符串；其余一律视为没带（内容桶仍完整接收，不因它丢帧）。 */
function readOptionalCredential(value: unknown): string | undefined {
  return typeof value === "string" && value !== "" ? value : undefined;
}

/** 来路类字段：只认词表内的两个值；域外值视为没带。 */
function readChangeOriginField(value: unknown): CanvasChangeOrigin | undefined {
  if (value === CANVAS_CHANGE_ORIGIN_GENERATION || value === CANVAS_CHANGE_ORIGIN_USER) {
    return value;
  }
  return undefined;
}

/**
 * 从一帧 `canvas_updated` 中提取增量桶。
 *
 * 判据：
 * - 四个桶键一个都不在场 ⇒ `null`（上层走整份重取）；
 * - 出现桶键但桶形状不对，或 `sequence` 在场却非法 ⇒ 整帧 `null`；
 * - `version` / `changeOrigin` 属于**凭证类**：畸形只丢该字段，不丢内容——
 *   内容帧不会重发，凭证有安全的退路（未采纳＝按缺失处理）。
 */
export function parseCanvasUpdatedBuckets(message: unknown): CanvasUpdatedBuckets | null {
  if (!isRecord(message)) return null;
  const hasAnyBucket = CANVAS_UPDATED_BUCKET_KEYS.some((key) => key in message);
  if (!hasAnyBucket) return null;

  const sequence = readSequenceField(message);
  if (sequence === undefined) return null;

  const version = readOptionalCredential(message[CANVAS_UPDATED_VERSION_KEY]);
  const changeOrigin = readChangeOriginField(message[CANVAS_UPDATED_CHANGE_ORIGIN_KEY]);

  const addedNodes = readBucket(message, "addedNodes", readNodeBucket);
  const addedEdges = readBucket(message, "addedEdges", readEdgeBucket);
  const updatedNodes = readBucket(message, "updatedNodes", readNodeBucket);
  const removedEdgeIds = readBucket(message, "removedEdgeIds", readEdgeIds);
  if (addedNodes === null || addedEdges === null || updatedNodes === null || removedEdgeIds === null) {
    return null;
  }

  const parsed: CanvasUpdatedBuckets = {
    sequence,
    addedNodes,
    addedEdges,
    updatedNodes,
    removedEdgeIds,
  };
  if (version !== undefined) parsed.version = version;
  if (changeOrigin !== undefined) parsed.changeOrigin = changeOrigin;
  return parsed;
}

/** 重连缺省参数：首档 2s、封顶 30s、稳定复位窗口 10s。 */
export const SOCKET_RECONNECT_DELAY_MS = 2_000;
export const SOCKET_MAX_RECONNECT_DELAY_MS = 30_000;
export const SOCKET_RECONNECT_STABLE_RESET_MS = 10_000;

/** `WebSocket.OPEN` 的规范数值。
 *
 * Why 不读静态常量：`webSocketImpl` 是可注入的，测试假件不必带静态常量；
 * 按规范值比对，假件只要 `readyState = 1` 就能走"可发送"分支。 */
const SOCKET_OPEN_READY_STATE = 1;

/** 坏帧日志里最多展示的字符数（避免整帧内容进日志）。 */
const FRAME_PREVIEW_LIMIT = 200;

interface TimerSlot {
  handle: ReturnType<typeof setTimeout> | null;
}

function createTimerSlot(): TimerSlot {
  return { handle: null };
}

function stopTimer(slot: TimerSlot): void {
  const handle = slot.handle;
  if (handle === null) return;
  clearTimeout(handle);
  slot.handle = null;
}

/** 启动定时器；不处理同槽已存在的旧值（调用方按需先 stop）。 */
function startTimer(slot: TimerSlot, delayMs: number, run: () => void): void {
  slot.handle = setTimeout(() => {
    slot.handle = null;
    run();
  }, delayMs);
}

/** 同一槽位只保留一个定时器。 */
function replaceTimer(slot: TimerSlot, delayMs: number, run: () => void): void {
  stopTimer(slot);
  startTimer(slot, delayMs, run);
}

/** 指数退避：首档 → 逐次翻倍 → 封顶；reset 回到首档。 */
class ReconnectBackoff {
  private attemptsSoFar = 0;
  private pendingDelay: number;

  constructor(
    private readonly firstDelay: number,
    private readonly ceilingDelay: number,
  ) {
    this.pendingDelay = firstDelay;
  }

  get attempts(): number {
    return this.attemptsSoFar;
  }

  reset(): void {
    this.attemptsSoFar = 0;
    this.pendingDelay = this.firstDelay;
  }

  /** 取走本次等待档位，并推进下一档。 */
  takeDelay(): number {
    const usedDelay = this.pendingDelay;
    this.attemptsSoFar += 1;
    this.pendingDelay = Math.min(
      Math.max(this.firstDelay, this.pendingDelay * 2),
      this.ceilingDelay,
    );
    return usedDelay;
  }
}

/** 坏帧预览：字符串截断，非字符串只报类型。 */
function previewFrameData(data: unknown): string {
  if (typeof data === "string") return data.slice(0, FRAME_PREVIEW_LIMIT);
  return `<non-string: ${typeof data}>`;
}

export interface CanvasSocketOptions {
  /** `/ws` 的绝对地址（见 `resolveCanvasSocketUrl`）。 */
  url: string;
  /** 每帧按解析结果交出；本模块不按帧型分流。该回调抛错只记日志、不关连接。 */
  onMessage: (message: unknown) => void;
  /** 连接状态变化回调（缺省空函数）。 */
  onConnectionChange?: (connected: boolean) => void;
  /** 注入点：测试给假 WebSocket，生产用全局实现。 */
  webSocketImpl?: typeof WebSocket;
  logger?: CanvasSocketLogger;
  /** 以下四项主要供测试缩短时间；生产使用上方的缺省值。 */
  reconnectDelay?: number;
  maxReconnectDelay?: number;
  reconnectStableResetMs?: number;
  maxReconnectAttempts?: number;
}

/** 构造期冻结的配置，运行期只读。 */
interface SocketSettings {
  readonly url: string;
  readonly onMessage: (message: unknown) => void;
  readonly onConnectionChange: (connected: boolean) => void;
  readonly webSocketImpl: typeof WebSocket;
  readonly logger: CanvasSocketLogger;
  readonly reconnectDelay: number;
  readonly maxReconnectDelay: number;
  readonly reconnectStableResetMs: number;
  readonly maxReconnectAttempts: number;
}

/** 帧解码结果：坏帧用显式分支表达，不用异常穿过事件边界。 */
type DecodedFrame =
  | { readonly status: "decoded"; readonly message: unknown }
  | { readonly status: "unreadable" };

interface MessageListener {
  (message: unknown): void;
}

interface ConnectionListener {
  (connected: boolean): void;
}

export class CanvasSocket {
  private readonly settings: SocketSettings;
  private readonly messageListeners = new Set<MessageListener>();
  private readonly connectionListeners = new Set<ConnectionListener>();

  private readonly backoff: ReconnectBackoff;
  private readonly timers = {
    reconnect: createTimerSlot(),
    stableReset: createTimerSlot(),
  };

  private socket: WebSocket | null = null;
  /** 这条路是否还该活着；`disconnect()` 之后重连一律不再起。 */
  private wantsConnection = false;
  private connected = false;

  constructor(options: CanvasSocketOptions) {
    this.settings = {
      url: options.url,
      onMessage: options.onMessage,
      onConnectionChange: options.onConnectionChange ?? (() => {}),
      webSocketImpl: options.webSocketImpl ?? WebSocket,
      logger: options.logger ?? NOOP_SOCKET_LOGGER,
      reconnectDelay: options.reconnectDelay ?? SOCKET_RECONNECT_DELAY_MS,
      maxReconnectDelay: options.maxReconnectDelay ?? SOCKET_MAX_RECONNECT_DELAY_MS,
      reconnectStableResetMs: options.reconnectStableResetMs ?? SOCKET_RECONNECT_STABLE_RESET_MS,
      maxReconnectAttempts: options.maxReconnectAttempts ?? Number.POSITIVE_INFINITY,
    };
    this.backoff = new ReconnectBackoff(
      this.settings.reconnectDelay,
      this.settings.maxReconnectDelay,
    );
  }

  get isConnected(): boolean {
    return this.connected;
  }

  /** 发一帧，返回"是否已交给底层连接"。
   *
   * 未连接或发送抛错都回 `false`——调用方据此出"没发出去"的提示。
   * 不做断线排队：悄悄攒着重发会让用户误以为已送达。
   */
  send(frame: unknown): boolean {
    const socket = this.socket;
    if (socket === null || socket.readyState !== SOCKET_OPEN_READY_STATE) {
      this.settings.logger.warn(`${WS_LOG_TAG} outgoing frame dropped: socket is not open`);
      return false;
    }
    let payload: string;
    try {
      payload = JSON.stringify(frame);
    } catch (error) {
      this.settings.logger.error(
        `${WS_LOG_TAG} outgoing frame could not be serialized: ${this.describeError(error)}`,
      );
      return false;
    }
    try {
      socket.send(payload);
      return true;
    } catch (error) {
      this.settings.logger.error(`${WS_LOG_TAG} send failed: ${this.describeError(error)}`);
      return false;
    }
  }

  /** 订阅每一帧（加法口，不影响构造时的 `onMessage`）。返回退订函数。 */
  subscribe(listener: MessageListener): () => void {
    this.messageListeners.add(listener);
    return () => {
      this.messageListeners.delete(listener);
    };
  }

  /** 订阅连接状态变化（加法口）。只报变化，不补发当前值；初值用 `isConnected` 读。 */
  subscribeConnection(listener: ConnectionListener): () => void {
    this.connectionListeners.add(listener);
    return () => {
      this.connectionListeners.delete(listener);
    };
  }

  /** 开始连接：标记存活、复位退避、立刻连一次。 */
  connect(): void {
    this.wantsConnection = true;
    this.backoff.reset();
    this.openSocket();
  }

  /** 主动断开：不再重连、清定时器、关连接。
   *
   * `connected` 不在这里改：连接状态的收尾由随后的 close 事件完成，
   * 保证 `isConnected` 在"已关但 close 未到"的窗口里仍读 true。 */
  disconnect(): void {
    this.wantsConnection = false;
    stopTimer(this.timers.reconnect);
    stopTimer(this.timers.stableReset);
    this.socket?.close();
    this.socket = null;
  }

  private openSocket(): void {
    if (!this.wantsConnection) return;
    const socket = new this.settings.webSocketImpl(this.settings.url);
    this.socket = socket;
    socket.onopen = () => {
      this.handleOpen(socket);
    };
    socket.onclose = (event) => {
      this.handleClose(socket, event);
    };
    socket.onerror = () => {
      // 出错即关；重连统一由 close 接管，不另开一条路径。
      socket.close();
    };
    socket.onmessage = (event) => {
      this.handleFrame(socket, event);
    };
  }

  private handleOpen(socket: WebSocket): void {
    // 已被替换或已主动断开的旧连接：迟到的 open 一律关掉，不碰状态、不排定时器。
    // Why 认 socket 身份而不只认连接意愿：StrictMode 的 connect→disconnect→connect
    // 会让旧连接的 open/close 异步晚到，只查标志会把旧事件算到新连接头上。
    const isCurrentSocket = this.socket === socket;
    if (!isCurrentSocket || !this.wantsConnection) {
      socket.close();
      return;
    }
    this.connected = true;
    if (isLogPoint(this.backoff.attempts)) {
      this.settings.logger.info(
        `${WS_LOG_TAG} connected to ${this.settings.url} (after ${this.backoff.attempts} retries)`,
      );
    }
    this.settings.onConnectionChange(true);
    this.publishConnectionChange(true);
    this.armStableReset();
  }

  private handleClose(socket: WebSocket, event: CloseEvent): void {
    // 旧连接迟到的 close 既不许把新连接判成断开，也不许排重连。
    // `this.socket === null`（主动断开之后）仍走完下面收尾：断开状态由 close 事件写。
    if (this.socket !== null && this.socket !== socket) return;
    this.connected = false;
    this.socket = null;
    stopTimer(this.timers.stableReset);
    this.settings.onConnectionChange(false);
    this.publishConnectionChange(false);
    if (!this.wantsConnection) return;

    if (this.backoff.attempts >= this.settings.maxReconnectAttempts) {
      this.settings.logger.error(
        `${WS_LOG_TAG} closed (code=${event.code}); max reconnect attempts (${this.settings.maxReconnectAttempts}) reached, giving up`,
      );
      return;
    }

    // 取走本次档位，同时推进下一档；封顶只约束下一次。
    const delay = this.backoff.takeDelay();
    if (isLogPoint(this.backoff.attempts)) {
      // 只在 2 的幂处记，持续重连的日志量被压到常数级。
      this.settings.logger.warn(
        `${WS_LOG_TAG} closed (code=${event.code} clean=${String(event.wasClean)}); reconnecting in ${delay}ms (attempt ${this.backoff.attempts})`,
      );
    }
    startTimer(this.timers.reconnect, delay, () => {
      this.openSocket();
    });
  }

  private handleFrame(socket: WebSocket, event: MessageEvent): void {
    // 旧连接上的帧不得进入业务回调，否则同一帧会被两条连接各送一遍。
    if (this.socket !== socket) return;

    const decoded = this.decodeFrame(event.data);
    if (decoded.status === "unreadable") {
      // 坏帧只丢这一帧，连接继续可用。
      this.settings.logger.warn(
        `${WS_LOG_TAG} dropped malformed JSON frame: ${previewFrameData(event.data)}`,
      );
      return;
    }

    try {
      this.settings.onMessage(decoded.message);
    } catch (error) {
      // 业务回调抛错同样不关连接，只记一条。
      this.settings.logger.error(`${WS_LOG_TAG} onMessage handler error: ${this.describeError(error)}`);
    }
    this.publishMessage(decoded.message);
  }

  private decodeFrame(data: unknown): DecodedFrame {
    try {
      const text = typeof data === "string" ? data : String(data);
      return { status: "decoded", message: JSON.parse(text) };
    } catch {
      return { status: "unreadable" };
    }
  }

  private publishMessage(message: unknown): void {
    for (const listener of this.messageListeners) {
      try {
        listener(message);
      } catch (error) {
        this.settings.logger.error(`${WS_LOG_TAG} subscriber error: ${this.describeError(error)}`);
      }
    }
  }

  private publishConnectionChange(connected: boolean): void {
    for (const listener of this.connectionListeners) {
      try {
        listener(connected);
      } catch (error) {
        this.settings.logger.error(
          `${WS_LOG_TAG} connection subscriber error: ${this.describeError(error)}`,
        );
      }
    }
  }

  /** 稳定连过一段之后复位退避：那次断线是全新事件，应从首档重新起算。 */
  private armStableReset(): void {
    replaceTimer(this.timers.stableReset, this.settings.reconnectStableResetMs, () => {
      this.backoff.reset();
    });
  }

  private describeError(error: unknown): string {
    if (error instanceof Error) return error.message;
    return String(error);
  }
}

/** 日志档位：只在 2 的幂（含 0）处记录，持续重连风暴的日志量保持常数级。 */
export function isLogPoint(attempt: number): boolean {
  return (attempt & (attempt - 1)) === 0;
}

function trimTrailingSlashes(value: string): string {
  return value.replace(/\/+$/, "");
}

/** `http` → `ws`、`https` → `wss`（前缀替换一次即可覆盖两档）。 */
function httpToSocketProtocol(value: string): string {
  return value.replace(/^http/, "ws");
}

/**
 * 由网关基址推出 `/ws` 地址。三种输入形态各有落点：
 *
 * 1. 已是 `ws(s)://` ⇒ 直接使用；只给到源站时补上路径；
 * 2. 绝对 `http(s)://` ⇒ 换协议并补路径；
 * 3. 相对路径 ⇒ 同源：用页面自身的 host（生产形态下前端与网关同端口伺服）；
 *    非浏览器环境没有 `location`，退回网关地址。
 */
export function resolveCanvasSocketUrl(
  baseUrl: string,
  defaultGatewayUrl: string,
  wsPath = CANVAS_SOCKET_PATH,
): string {
  const trimmed = trimTrailingSlashes(baseUrl);
  if (trimmed.startsWith("ws://") || trimmed.startsWith("wss://")) {
    return trimmed.endsWith(wsPath) ? trimmed : `${trimmed}${wsPath}`;
  }
  if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
    return `${httpToSocketProtocol(trimmed)}${wsPath}`;
  }

  const pageOrigin = globalThis.location?.origin;
  const socketBase =
    pageOrigin !== undefined && pageOrigin !== null && pageOrigin !== "" && pageOrigin !== "null"
      ? httpToSocketProtocol(pageOrigin)
      : httpToSocketProtocol(trimTrailingSlashes(defaultGatewayUrl));
  return `${trimTrailingSlashes(socketBase)}${wsPath}`;
}
