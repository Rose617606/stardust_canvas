/** ★ 2026-10-17 夜班链 1b「甲」· 前端接收那半的牙（派发简报判据 ①：接收侧「坏帧不炸」）。
 *
 * 被测件＝`canvasSocket.ts`（`AgentWSClient` 那一族的**接收那半**）：
 * 连接 / 重连（指数退避 2s→30s、10s 稳定后重置、上限 +∞）/ 坏帧 / 分发。
 *
 * **这两条是这一层的总判据**（对着实读逐字写，改坏了会怎么红写在每条上）：
 *
 * - **坏帧不炸**：`JSON.parse` 抛 ⇒ 只 warn ＋ 丢这一帧，**socket 照用**——所以"丢一帧之后
 *   还能收下一帧"是这条牙真正咬的东西（只断言 warn 被调过的话，一个"把 socket 也关了"
 *   的实现照样绿）。
 * - **handler 抛也不炸**：try/catch 只 log——同上，用
 *   "下一帧照样到"来咬。
 *
 * 重连那几条走假定时器（`vi.useFakeTimers`），退避序列是**逐发算出来的**（见每条的注释）。
 * 测试注假 WebSocket（`webSocketImpl`）：本仓 `vitest.setup.ts` 那份垫片在单测里是**惰性**的
 * （它一个事件都不触发），拿它驱动不了状态机——这里显式换成可点火的假件。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  CANVAS_UPDATED_BUCKET_KEYS,
  CANVAS_UPDATED_CHANGE_ORIGIN_KEY,
  CANVAS_UPDATED_MESSAGE_TYPE,
  CanvasSocket,
  isLogPoint,
  parseCanvasUpdatedBuckets,
  resolveCanvasSocketUrl,
  SOCKET_MAX_RECONNECT_DELAY_MS,
  SOCKET_RECONNECT_DELAY_MS,
  type CanvasSocketLogger,
} from "./canvasSocket";

/** 可点火的假 WebSocket（只带被测件真读的那几样）。 */
class FakeWebSocket {
  static instances: FakeWebSocket[] = [];

  onopen: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  closed = false;

  constructor(public readonly url: string) {
    FakeWebSocket.instances.push(this);
  }

  close(): void {
    this.closed = true;
  }

  // ── 测试驱动面（不是 WebSocket 的 API）────────────────────────────
  fireOpen(): void {
    this.onopen?.(new Event("open"));
  }

  fireClose(code = 1006): void {
    this.onclose?.({ code, wasClean: false } as CloseEvent);
  }

  fireMessage(data: unknown): void {
    this.onmessage?.({ data } as MessageEvent);
  }
}

function makeLogger(): CanvasSocketLogger & { lines: string[] } {
  const lines: string[] = [];
  return {
    lines,
    info: (message: string) => lines.push(`info:${message}`),
    warn: (message: string) => lines.push(`warn:${message}`),
    error: (message: string) => lines.push(`error:${message}`),
  };
}

function lastSocket(): FakeWebSocket {
  const socket = FakeWebSocket.instances.at(-1);
  if (!socket) throw new Error("假 WebSocket 一个都没建起来");
  return socket;
}

beforeEach(() => {
  FakeWebSocket.instances = [];
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

const WS_URL = "ws://127.0.0.1:8861/ws";

function makeSocket(onMessage: (message: unknown) => void, overrides: Partial<{
  reconnectDelay: number;
  maxReconnectDelay: number;
  reconnectStableResetMs: number;
  logger: CanvasSocketLogger;
  onConnectionChange: (connected: boolean) => void;
}> = {}) {
  return new CanvasSocket({
    url: WS_URL,
    onMessage,
    webSocketImpl: FakeWebSocket as unknown as typeof WebSocket,
    reconnectDelay: overrides.reconnectDelay ?? SOCKET_RECONNECT_DELAY_MS,
    maxReconnectDelay: overrides.maxReconnectDelay ?? SOCKET_MAX_RECONNECT_DELAY_MS,
    reconnectStableResetMs: overrides.reconnectStableResetMs ?? 10_000,
    logger: overrides.logger ?? makeLogger(),
    onConnectionChange: overrides.onConnectionChange,
  });
}

describe("连接与分发", () => {
  it("connect 就把 URL 原样交给 WebSocket，并且把连接状态报出去", () => {
    const states: boolean[] = [];
    const socket = makeSocket(() => {}, { onConnectionChange: (connected) => states.push(connected) });

    socket.connect();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(lastSocket().url).toBe(WS_URL);
    expect(socket.isConnected).toBe(false); // 还没 open
    expect(states).toEqual([]);

    lastSocket().fireOpen();
    expect(socket.isConnected).toBe(true);
    expect(states).toEqual([true]);
  });

  it("每一帧解析出来原样交给 onMessage（**不分帧型**——按 type 分支是上层的事）", () => {
    const seen: unknown[] = [];
    const socket = makeSocket((message) => seen.push(message));
    socket.connect();
    lastSocket().fireOpen();

    lastSocket().fireMessage(JSON.stringify({ type: CANVAS_UPDATED_MESSAGE_TYPE, origin: "internal" }));
    lastSocket().fireMessage(JSON.stringify({ type: "message_received", client_message_id: "c-1" }));

    expect(seen).toEqual([
      { type: CANVAS_UPDATED_MESSAGE_TYPE, origin: "internal" },
      { type: "message_received", client_message_id: "c-1" },
    ]);
  });

  it("★ 坏帧不炸：丢这一帧只 warn，**下一帧照样到**（socket 没被关掉）", () => {
    const seen: unknown[] = [];
    const logger = makeLogger();
    const socket = makeSocket((message) => seen.push(message), { logger });
    socket.connect();
    lastSocket().fireOpen();

    lastSocket().fireMessage("{这不是 JSON");
    expect(seen).toEqual([]);
    expect(logger.lines.some((line) => line.startsWith("warn:") && line.includes("malformed JSON frame"))).toBe(true);
    expect(lastSocket().closed).toBe(false);

    // ★ 这一句是这条牙真正咬的东西：坏帧之后 socket 还活着。
    lastSocket().fireMessage(JSON.stringify({ type: CANVAS_UPDATED_MESSAGE_TYPE, origin: "mcp" }));
    expect(seen).toEqual([{ type: CANVAS_UPDATED_MESSAGE_TYPE, origin: "mcp" }]);

    // 非字符串的 data 走同一个解析口（`JSON.parse(event.data)` 那一句）。
    lastSocket().fireMessage({ 不是: "字符串" });
    expect(logger.lines.filter((line) => line.includes("malformed JSON frame"))).toHaveLength(2);
  });

  it("★ handler 抛也不炸：只 log，**下一帧照样到**", () => {
    const logger = makeLogger();
    const delivered: unknown[] = [];
    let shouldThrow = true;
    const socket = makeSocket(
      (message) => {
        if (shouldThrow) throw new Error("调用方炸了");
        delivered.push(message);
      },
      { logger },
    );
    socket.connect();
    lastSocket().fireOpen();

    lastSocket().fireMessage(JSON.stringify({ type: CANVAS_UPDATED_MESSAGE_TYPE }));
    expect(delivered).toEqual([]);
    expect(logger.lines.some((line) => line.startsWith("error:") && line.includes("onMessage handler error"))).toBe(true);
    expect(lastSocket().closed).toBe(false);

    shouldThrow = false;
    lastSocket().fireMessage(JSON.stringify({ type: CANVAS_UPDATED_MESSAGE_TYPE }));
    expect(delivered).toEqual([{ type: CANVAS_UPDATED_MESSAGE_TYPE }]);
  });
});

describe("重连（参数）", () => {
  it("指数退避：2s → 4s → 8s → 16s（**逐发点着时钟验，不看实现里的数**）", () => {
    const socket = makeSocket(() => {});
    socket.connect();
    const expected = [2_000, 4_000, 8_000, 16_000];
    let instances = 1;

    for (const delay of expected) {
      lastSocket().fireClose();
      vi.advanceTimersByTime(delay - 1);
      expect(FakeWebSocket.instances).toHaveLength(instances); // 还没到点
      vi.advanceTimersByTime(1);
      expect(FakeWebSocket.instances).toHaveLength(instances + 1); // 正好到点重连
      instances += 1;
      lastSocket().fireOpen();
    }
  });

  it("退避封顶 30s（上限施加在**下一次**的档位上——沿袭，不修）", () => {
    const socket = makeSocket(() => {});
    socket.connect();
    // 连断 7 次：档位 2s/4s/8s/16s/32s→封顶 30s/30s/30s。
    // ★ 第 5 发用的是 32s：`delay = this.nextReconnectDelay;` **先读**、
    //   封顶**后**写，所以封顶前的那个值会真被用上一次——
    //   逐字引述，别"顺手修好"（改了就是加行为）。
    const expected = [2_000, 4_000, 8_000, 16_000, 32_000, 30_000, 30_000];
    for (const delay of expected) {
      lastSocket().fireClose();
      vi.advanceTimersByTime(delay);
      lastSocket().fireOpen();
    }
    // 退避已经稳定在封顶值：再断一次还是 30s。
    lastSocket().fireClose();
    vi.advanceTimersByTime(29_999);
    const count = FakeWebSocket.instances.length;
    vi.advanceTimersByTime(1);
    expect(FakeWebSocket.instances).toHaveLength(count + 1);
  });

  it("稳连 10s 之后退避复位（scheduleStableOpenReset）", () => {
    const socket = makeSocket(() => {});
    socket.connect();
    lastSocket().fireOpen();

    // 第一断：2s 后重连，档位随之涨到 4s。
    lastSocket().fireClose();
    vi.advanceTimersByTime(2_000);
    lastSocket().fireOpen();

    // 连上之后**稳过 10s** ⇒ 复位（档位回到 2s）。
    vi.advanceTimersByTime(10_000);
    lastSocket().fireClose();
    vi.advanceTimersByTime(1_999);
    const count = FakeWebSocket.instances.length;
    expect(FakeWebSocket.instances).toHaveLength(count); // 还没到 2s
    vi.advanceTimersByTime(1);
    expect(FakeWebSocket.instances).toHaveLength(count + 1); // 若是 4s 档，这里仍然是旧的
  });

  it("disconnect() 之后**不再重连**（那条线上的 close 事件也带不走它）", () => {
    const states: boolean[] = [];
    const socket = makeSocket(() => {}, { onConnectionChange: (connected) => states.push(connected) });
    socket.connect();
    lastSocket().fireOpen();
    const current = lastSocket();
    expect(states).toEqual([true]);

    socket.disconnect();
    expect(current.closed).toBe(true);
    // ★ `disconnect()`**不改** `_connected`——它只关连接，
    //   "已断开"这个状态由**随之而来的 close 事件**写（`onclose` 里那一句）。
    //   所以断言的时刻很要紧：此刻仍是"连着的"，close 一到才是 false。
    //   （复现，不顺手把这一格提前——提前了就是加行为，`isConnected` 的读者会
    //     在一个"连接已经关掉但 close 还没到"的窗口里读到 true，那正是这一格的语义。）
    expect(socket.isConnected).toBe(true);
    expect(states).toEqual([true]);

    current.fireClose();
    expect(socket.isConnected).toBe(false);
    expect(states).toEqual([true, false]);

    vi.advanceTimersByTime(60_000);
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it("退出前就 open 的那条连接会被当场关掉（那一支）", () => {
    const socket = makeSocket(() => {});
    socket.connect();
    const current = lastSocket();
    socket.disconnect();

    current.fireOpen();
    expect(current.closed).toBe(true);
    expect(socket.isConnected).toBe(false);
  });

  it("★ StrictMode 形态：connect→disconnect→connect 之后，旧连接迟到的 open/close 不许碰新连接", () => {
    // 现场（e2e 真机日志里能直接看到）：React StrictMode 挂载 effect 两遍 ⇒
    // connect(A) → disconnect(A) → connect(B)。A 的 close 是**异步**晚到的，
    // 它到达时 `active` 已被 B 的 connect 置回 true——若把 A 的 close
    // 当成一次真断线：调度 2s 后重连（凭空多一条 C，与 B 并存）。
    // 这一格正是 S3「复连即拉」在 e2e 里被假信号点着的来源。
    const states: boolean[] = [];
    const socket = makeSocket(() => {}, { onConnectionChange: (connected) => states.push(connected) });
    socket.connect();
    const stale = lastSocket();
    socket.disconnect();
    socket.connect();
    const live = lastSocket();
    expect(live).not.toBe(stale);

    live.fireOpen();
    expect(socket.isConnected).toBe(true);
    expect(states).toEqual([true]);

    // 旧连接迟到的 open：当场关掉，不许把状态点亮（也不许第二次回调）。
    stale.fireOpen();
    expect(stale.closed).toBe(true);
    expect(socket.isConnected).toBe(true);
    expect(states).toEqual([true]);

    // 旧连接迟到的 close：不许把新连接判成断开，也不许排重连。
    stale.fireClose();
    expect(socket.isConnected).toBe(true);
    expect(states).toEqual([true]);
    vi.advanceTimersByTime(60_000);
    expect(FakeWebSocket.instances).toHaveLength(2); // 没有凭空多出第三条连接

    // 新连接自己的 close 照旧生效（迟到的旧事件没把状态机搞坏）。
    live.fireClose();
    expect(socket.isConnected).toBe(false);
    expect(states).toEqual([true, false]);
  });
});

describe("地址与日志档位", () => {
  it("resolveCanvasSocketUrl 三态（绝对地址 / 相对代理路径 / 已经是 ws）", () => {
    expect(resolveCanvasSocketUrl("http://127.0.0.1:8861", "http://127.0.0.1:8001")).toBe(
      "ws://127.0.0.1:8861/ws",
    );
    expect(resolveCanvasSocketUrl("https://gw.example.com", "http://127.0.0.1:8001")).toBe(
      "wss://gw.example.com/ws",
    );
    // ★ 相对基址（dev 代理 / **生产同源伺服**）⇒ **同源**：用页面自己的 host。
    // 这一格的产品依据＝`server/entry.py` 的 `install_web_serving`（前端 dist 挂在网关
    // 自己身上）。jsdom 的 origin 是它自己的 `location.origin`——照它断言，不写死。
    expect(resolveCanvasSocketUrl("/canvas-api", "http://127.0.0.1:8001")).toBe(
      `${location.origin.replace(/^http/, "ws")}/ws`,
    );
    expect(resolveCanvasSocketUrl("ws://127.0.0.1:9000/ws", "http://127.0.0.1:8001")).toBe(
      "ws://127.0.0.1:9000/ws",
    );
  });

  it("isLogPoint 是 2 的幂（逐字 `(n2 & n2 - 1) === 0`）", () => {
    expect([0, 1, 2, 3, 4, 5, 8, 15, 16].filter(isLogPoint)).toEqual([0, 1, 2, 4, 8, 16]);
  });
});

/** ★ 4-A（2026-10-21）：**增量帧解析**。两档分派的全部判据都在这一层：
 * 不带桶 ⇒ `null`（上层走整份重取的老路）；带桶 ⇒ 解析出四桶 ＋ 序号；
 * 任何畸形（桶不是数组 / 节点缺 id / 序号不是整数）⇒ **整帧判畸形回 `null`**
 * （半份桶并进去会造出一份服务端从没写过的图，而且帧不会重发——退回重取永远安全）。
 */
describe("4-A 增量帧解析（parseCanvasUpdatedBuckets）", () => {
  const mediaNode = { id: "media-1", type: "image", positions: {} };
  const edge = { id: "t1->media-1", source: "t1", target: "media-1", type: "derivation" };

  it("不带桶的帧（非生成写/旧服务端）⇒ null", () => {
    expect(parseCanvasUpdatedBuckets({ type: CANVAS_UPDATED_MESSAGE_TYPE, origin: "internal" })).toBe(
      null,
    );
    expect(parseCanvasUpdatedBuckets({ type: CANVAS_UPDATED_MESSAGE_TYPE })).toBe(null);
    expect(parseCanvasUpdatedBuckets(null)).toBe(null);
    expect(parseCanvasUpdatedBuckets("canvas_updated")).toBe(null);
  });

  it("带桶的帧 ⇒ 四桶＋序号；缺的桶＝空表，空桶不出帧也认", () => {
    const parsed = parseCanvasUpdatedBuckets({
      type: CANVAS_UPDATED_MESSAGE_TYPE,
      origin: "internal",
      sequence: 12,
      addedNodes: [mediaNode],
      addedEdges: [edge],
      updatedNodes: [],
      removedEdgeIds: ["a->b"],
    });
    expect(parsed).toEqual({
      sequence: 12,
      addedNodes: [mediaNode],
      addedEdges: [edge],
      updatedNodes: [],
      removedEdgeIds: ["a->b"],
    });

    // 只带一个桶（服务端"空桶不出现"的常态）：其余按空表。
    const onlyAdded = parseCanvasUpdatedBuckets({
      sequence: 13,
      addedNodes: [mediaNode],
    });
    expect(onlyAdded).toEqual({
      sequence: 13,
      addedNodes: [mediaNode],
      addedEdges: [],
      updatedNodes: [],
      removedEdgeIds: [],
    });
    expect(CANVAS_UPDATED_BUCKET_KEYS).toEqual([
      "addedNodes",
      "addedEdges",
      "updatedNodes",
      "removedEdgeIds",
    ]);
  });

  it("畸形帧 ⇒ null（桶不是数组 / 节点缺 id / 边缺端点 / 序号不是整数）", () => {
    expect(parseCanvasUpdatedBuckets({ addedNodes: {} })).toBe(null);
    expect(parseCanvasUpdatedBuckets({ addedNodes: [{ type: "image" }] })).toBe(null);
    expect(
      parseCanvasUpdatedBuckets({ addedEdges: [{ id: "e1", source: "a" }] }),
    ).toBe(null);
    expect(parseCanvasUpdatedBuckets({ removedEdgeIds: [1] })).toBe(null);
    expect(parseCanvasUpdatedBuckets({ sequence: "12", addedNodes: [mediaNode] })).toBe(null);
    expect(parseCanvasUpdatedBuckets({ sequence: 1.5, addedNodes: [mediaNode] })).toBe(null);
  });

  it("没有序号的老/半新帧：照收（顺序闸没有判据，但不能因此丢内容）", () => {
    const parsed = parseCanvasUpdatedBuckets({ addedNodes: [mediaNode] });
    expect(parsed?.sequence).toBe(null);
    expect(parsed?.addedNodes).toEqual([mediaNode]);
  });

  it("★ P-258：帧里的版本凭证原样带出；缺/空/非串 ⇒ 视为没有（交给保存前刷新）", () => {
    const version = "c".repeat(64);
    const withVersion = parseCanvasUpdatedBuckets({
      sequence: 12,
      version,
      addedNodes: [mediaNode],
    });
    expect(withVersion?.version).toBe(version);

    // 旧服务端（E73 的现场形状）：帧没有 version 键。
    expect(
      parseCanvasUpdatedBuckets({ sequence: 12, addedNodes: [mediaNode] })?.version,
    ).toBeUndefined();
    // 形状不对的版本不许当成凭证（宁可退回"保存前刷新"，也不采纳一个假值）。
    expect(
      parseCanvasUpdatedBuckets({ sequence: 12, version: "", addedNodes: [mediaNode] })?.version,
    ).toBeUndefined();
    expect(
      parseCanvasUpdatedBuckets({ sequence: 12, version: 42, addedNodes: [mediaNode] })?.version,
    ).toBeUndefined();
  });

  it("★ P-387：来源标记原样带出；缺/域外/非串 ⇒ 视为没有（不闪，但不丢桶）", () => {
    expect(CANVAS_UPDATED_CHANGE_ORIGIN_KEY).toBe("changeOrigin");

    const generation = parseCanvasUpdatedBuckets({
      sequence: 20,
      changeOrigin: "generation",
      addedNodes: [mediaNode],
    });
    expect(generation?.changeOrigin).toBe("generation");
    expect(generation?.addedNodes).toEqual([mediaNode]);

    const user = parseCanvasUpdatedBuckets({
      sequence: 21,
      changeOrigin: "user",
      addedNodes: [mediaNode],
    });
    expect(user?.changeOrigin).toBe("user");

    // 缺键（旧服务端/旧帧）与域外值：标记当"没有"，**内容桶照收**——
    // 帧不会重发，丢内容等于把这张卡从活画面上抹掉；不闪只是少一次装饰。
    for (const raw of [undefined, "", "robot", 42, null]) {
      const parsed = parseCanvasUpdatedBuckets({
        sequence: 22,
        changeOrigin: raw,
        addedNodes: [mediaNode],
      });
      expect(parsed).not.toBeNull();
      expect(parsed?.changeOrigin).toBeUndefined();
      expect(parsed?.addedNodes).toEqual([mediaNode]);
    }
  });
});

describe("补测（0F 缺口）：send 失败面 / 重连上限 / 订阅者隔离", () => {
  it("send 三分支：未开 / 序列化抛 / 底层 send 抛都回 false 且记对应日志", () => {
    const logger = makeLogger();
    const socket = makeSocket(() => {}, { logger });

    expect(socket.send({ hello: "world" })).toBe(false);
    expect(
      logger.lines.some(
        (line) =>
          line.startsWith("warn:") &&
          line.includes("outgoing frame dropped: socket is not open"),
      ),
    ).toBe(true);

    socket.connect();
    const current = lastSocket();
    current.fireOpen();
    (current as unknown as { readyState: number }).readyState = 1;

    expect(socket.send({ bad: BigInt(1) })).toBe(false);
    expect(
      logger.lines.some(
        (line) =>
          line.startsWith("error:") && line.includes("could not be serialized"),
      ),
    ).toBe(true);

    (current as unknown as { send: (payload: string) => void }).send = () => {
      throw new Error("write boom");
    };
    expect(socket.send({ ok: true })).toBe(false);
    expect(
      logger.lines.some(
        (line) => line.startsWith("error:") && line.includes("send failed: write boom"),
      ),
    ).toBe(true);
  });

  it("有限 maxReconnectAttempts：到上限后记 error 并停止重连", () => {
    const logger = makeLogger();
    const socket = new CanvasSocket({
      url: WS_URL,
      onMessage: () => {},
      webSocketImpl: FakeWebSocket as unknown as typeof WebSocket,
      reconnectDelay: SOCKET_RECONNECT_DELAY_MS,
      maxReconnectDelay: SOCKET_MAX_RECONNECT_DELAY_MS,
      reconnectStableResetMs: 10_000,
      maxReconnectAttempts: 2,
      logger,
    });

    socket.connect();
    expect(FakeWebSocket.instances).toHaveLength(1);

    lastSocket().fireClose();
    vi.advanceTimersByTime(SOCKET_RECONNECT_DELAY_MS);
    expect(FakeWebSocket.instances).toHaveLength(2);

    lastSocket().fireClose();
    vi.advanceTimersByTime(SOCKET_RECONNECT_DELAY_MS * 2);
    expect(FakeWebSocket.instances).toHaveLength(3);

    lastSocket().fireClose();
    expect(
      logger.lines.some(
        (line) =>
          line.startsWith("error:") &&
          line.includes("max reconnect attempts (2) reached, giving up"),
      ),
    ).toBe(true);

    vi.advanceTimersByTime(60_000);
    expect(FakeWebSocket.instances).toHaveLength(3);
  });

  it("订阅者抛错隔离：消息与连接订阅者各一人抛错，不影响其余人且不抛给事件源", () => {
    const logger = makeLogger();
    const socket = makeSocket(() => {}, { logger });
    const messageOrder: string[] = [];
    socket.subscribe(() => {
      throw new Error("message subscriber boom");
    });
    socket.subscribe(() => {
      messageOrder.push("message-second");
    });
    const connectionOrder: boolean[] = [];
    socket.subscribeConnection(() => {
      throw new Error("connection subscriber boom");
    });
    socket.subscribeConnection((connected) => {
      connectionOrder.push(connected);
    });

    socket.connect();
    expect(() => lastSocket().fireOpen()).not.toThrow();
    expect(connectionOrder).toEqual([true]);
    expect(
      logger.lines.some(
        (line) =>
          line.startsWith("error:") &&
          line.includes("connection subscriber error: connection subscriber boom"),
      ),
    ).toBe(true);

    expect(() =>
      lastSocket().fireMessage(JSON.stringify({ type: "ping" })),
    ).not.toThrow();
    expect(messageOrder).toEqual(["message-second"]);
    expect(
      logger.lines.some(
        (line) =>
          line.startsWith("error:") &&
          line.includes("subscriber error: message subscriber boom"),
      ),
    ).toBe(true);
  });
});
