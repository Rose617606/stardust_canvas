/** 契约测试：`useAgentChat.ts`（发帧、收帧边界、busy/错误/停止）。
 *
 * 依据＝`CONTRACT-chat-sidebar.md`。收帧日志出口在这一层：畸形 chat 帧必须
 * `console.warn("[agent-chat] …")`；非 chat 帧静默。
 */

import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CanvasSocket } from "../canvas/canvasSocket";
import type { CanvasNodeAttachment } from "./canvasChatContext";
import {
  CHAT_ACCEPTED_BY_PENDING_BRAIN,
  CHAT_CANCEL_ACK_TIMEOUT_MS,
  CHAT_CANCEL_COMPLETED_NOTICE,
  CHAT_CANCEL_PENDING_NOTICE,
  CHAT_CANCEL_TIMEOUT_NOTICE,
  CHAT_FRAME_TYPES,
  CHAT_MAX_CONTENT_LENGTH,
  CHAT_PENDING_REASON_AGENT_RUNNING,
  CHAT_PENDING_REASON_AWAITING_GATEWAY,
} from "./chatMessages";
import { useAgentChat, type AgentChatController } from "./useAgentChat";

interface FakeCanvasSocket {
  isConnected: boolean;
  sent: Record<string, unknown>[];
  sendResult: boolean;
  send(frame: unknown): boolean;
  subscribe(listener: (message: unknown) => void): () => void;
  subscribeConnection(listener: (connected: boolean) => void): () => void;
  emit(frame: unknown): void;
  setConnected(connected: boolean): void;
}

function createFakeSocket(initialConnected = true): FakeCanvasSocket {
  const messageListeners = new Set<(message: unknown) => void>();
  const connectionListeners = new Set<(connected: boolean) => void>();
  const fake: FakeCanvasSocket = {
    isConnected: initialConnected,
    sent: [],
    sendResult: true,
    send(frame: unknown): boolean {
      if (!fake.sendResult) return false;
      fake.sent.push(frame as Record<string, unknown>);
      return true;
    },
    subscribe(listener: (message: unknown) => void): () => void {
      messageListeners.add(listener);
      return () => messageListeners.delete(listener);
    },
    subscribeConnection(listener: (connected: boolean) => void): () => void {
      connectionListeners.add(listener);
      return () => connectionListeners.delete(listener);
    },
    emit(frame: unknown): void {
      for (const listener of messageListeners) listener(frame);
    },
    setConnected(connected: boolean): void {
      fake.isConnected = connected;
      for (const listener of connectionListeners) listener(connected);
    },
  };
  return fake;
}

function mountChat(fake: FakeCanvasSocket) {
  return renderHook(() => useAgentChat(fake as unknown as CanvasSocket));
}

function sendText(chat: { current: AgentChatController }, text: string): boolean {
  act(() => chat.current.setInput(text));
  let ok = false;
  act(() => {
    ok = chat.current.send();
  });
  return ok;
}

function emit(fake: FakeCanvasSocket, frame: unknown): void {
  act(() => {
    fake.emit(frame);
  });
}

let warnSpy: ReturnType<typeof vi.spyOn>;

function watchWarnings(): ReturnType<typeof vi.spyOn> {
  warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
  return warnSpy;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("契约 CB-2.1 / CB-2.2：上行 message 帧形状", () => {
  it("CB-2.1 必含 type/content/session_id/client_message_id（agent_type=general，content 裁空白）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    expect(sendText(result, "  你好  ")).toBe(true);

    expect(fake.sent).toHaveLength(1);
    const frame = fake.sent[0]!;
    expect(frame.type).toBe(CHAT_FRAME_TYPES.MESSAGE);
    expect(frame.content).toBe("你好");
    expect(frame.agent_type).toBe("general");
    expect(typeof frame.session_id).toBe("string");
    expect((frame.session_id as string).length).toBeGreaterThan(0);
    expect(typeof frame.client_message_id).toBe("string");
    expect((frame.client_message_id as string).length).toBeGreaterThan(0);
  });

  it("CB-2.2 逐发 client_message_id 不同、session_id 相同", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    sendText(result, "第一条");
    emit(fake, {
      type: CHAT_FRAME_TYPES.SESSION_IDLE,
      session_id: fake.sent[0]!.session_id,
    });
    sendText(result, "第二条");

    expect(fake.sent).toHaveLength(2);
    const [first, second] = fake.sent;
    expect(first!.client_message_id).not.toBe(second!.client_message_id);
    expect(first!.session_id).toBe(second!.session_id);
  });

  it("CB-2.3 纯空白不发；超长不发且 console.warn", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();

    expect(sendText(result, "   ")).toBe(false);
    expect(fake.sent).toHaveLength(0);

    const overlong = "字".repeat(CHAT_MAX_CONTENT_LENGTH + 1);
    expect(sendText(result, overlong)).toBe(false);
    expect(fake.sent).toHaveLength(0);
    expect(warn).toHaveBeenCalled();
    expect(String(warn.mock.calls.at(-1)?.[0] ?? "")).toContain("[agent-chat]");
  });
});

describe("契约 CB-2.4 ～ CB-2.8：畸形 chat 帧在收帧边界被拒且告警", () => {
  it("CB-2.4 message_accepted 缺 client_message_id：告警且仍停在 awaiting_gateway", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();
    sendText(result, "你好");
    warn.mockClear();

    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: fake.sent[0]!.session_id,
      accepted_by: "opencode_http",
    });

    expect(warn).toHaveBeenCalled();
    expect(String(warn.mock.calls[0]?.[0] ?? "")).toContain("[agent-chat]");
    expect(result.current.pendingReasons).toEqual([
      CHAT_PENDING_REASON_AWAITING_GATEWAY,
    ]);
  });

  it("CB-2.5 message_accepted 的 client_message_id 类型错：告警且状态不变", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();
    sendText(result, "你好");
    warn.mockClear();

    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: fake.sent[0]!.session_id,
      client_message_id: 42,
      accepted_by: "opencode_http",
    });

    expect(warn).toHaveBeenCalled();
    expect(result.current.pendingReasons).toEqual([
      CHAT_PENDING_REASON_AWAITING_GATEWAY,
    ]);
  });

  it("CB-2.6 message_received 缺 client_message_id：告警、消息不变", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();
    sendText(result, "你好");
    warn.mockClear();

    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_RECEIVED,
      session_id: fake.sent[0]!.session_id,
    });

    expect(warn).toHaveBeenCalled();
    expect(result.current.messages).toHaveLength(1);
  });

  it("CB-2.6 message_started 缺 session_id：告警且不把空闲会话弄忙", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();

    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_STARTED,
      client_message_id: "client-message-1",
    });

    expect(warn).toHaveBeenCalled();
    expect(result.current.busy).toBe(false);
  });

  it("CB-2.7 part_delta 缺 delta：告警且不产生消息", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();

    emit(fake, { type: CHAT_FRAME_TYPES.PART_DELTA, partId: "part-1" });

    expect(warn).toHaveBeenCalled();
    expect(result.current.messages).toHaveLength(0);
  });

  it("CB-2.8 error 帧无任何文本：告警且不产生错误气泡", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();

    emit(fake, {
      type: CHAT_FRAME_TYPES.ERROR,
      error: { error_code: "SOME_CODE", retryable: false },
    });

    expect(warn).toHaveBeenCalled();
    expect(result.current.messages).toHaveLength(0);
  });

  it("CB-2.9 非 chat 帧静默忽略（不告警、不改变状态）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();

    emit(fake, { type: "canvas_updated", origin: "server" });
    emit(fake, { type: "pong" });

    expect(warn).not.toHaveBeenCalled();
    expect(result.current.messages).toHaveLength(0);
    expect(result.current.busy).toBe(false);
  });
});

describe("契约 CB-2.11：回声/去重（hook 侧）", () => {
  it("CB-2.11a message_received 不生成第二条用户气泡", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");
    const clientMessageId = fake.sent[0]!.client_message_id;

    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_RECEIVED,
      session_id: fake.sent[0]!.session_id,
      client_message_id: clientMessageId,
      timestamp: 1,
    });

    expect(result.current.messages).toHaveLength(1);
    expect(result.current.messages[0]?.role).toBe("user");
  });
});

describe("契约 CB-4：停止", () => {
  it("CB-4.2 等待网关时点停止：cancel 帧 reason=pending_reasons，session_id 同一", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");
    const sessionId = fake.sent[0]!.session_id;

    let stopped = false;
    act(() => {
      stopped = result.current.stop();
    });

    expect(stopped).toBe(true);
    expect(fake.sent).toHaveLength(2);
    expect(fake.sent[1]).toMatchObject({
      type: CHAT_FRAME_TYPES.CANCEL,
      session_id: sessionId,
      source: "message_stop_button",
      reason: "pending_reasons",
    });
  });

  it("CB-4.2 已受理（agent_running）时点停止：reason=agent_running", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");
    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: fake.sent[0]!.session_id,
      client_message_id: fake.sent[0]!.client_message_id,
      accepted_by: "opencode_http",
    });
    expect(result.current.pendingReasons).toEqual([
      CHAT_PENDING_REASON_AGENT_RUNNING,
    ]);

    act(() => {
      result.current.stop();
    });

    expect(fake.sent[1]).toMatchObject({
      type: CHAT_FRAME_TYPES.CANCEL,
      reason: "agent_running",
    });
  });

  // CB-4.3 旧断言（"点击后立即已停止、busy=false"）是 P-241 的 bug 本身：
  // 点击瞬间并无服务端终态，写死"已停止"导致迟到 delta 全丢。按 A 案改为
  // "点击只表达请求，首个终态帧才收口"；旧断言不是回归牙，是有意废弃。
  it("CN-1 / R8 点停止后（终态前）：无已停止、busy 保持、提示正在停止", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");

    act(() => {
      result.current.stop();
    });

    expect(result.current.busy).toBe(true);
    expect(result.current.cancelling).toBe(true);
    expect(result.current.notice).toBe(CHAT_CANCEL_PENDING_NOTICE);
    expect(
      result.current.messages.some((message) => message.type === "cancelled"),
    ).toBe(false);
  });

  it("CN-3 / R8 本会话 session_cancelled 终态：恰好一条已停止、busy 清空", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");
    act(() => {
      result.current.stop();
    });

    emit(fake, {
      type: CHAT_FRAME_TYPES.SESSION_CANCELLED,
      session_id: fake.sent[0]!.session_id,
    });

    expect(result.current.busy).toBe(false);
    expect(result.current.cancelling).toBe(false);
    expect(result.current.notice).toBeNull();
    expect(
      result.current.messages.filter((message) => message.type === "cancelled"),
    ).toHaveLength(1);
  });

  it("CN-2 / R1 终态前的迟到 part_delta 继续上屏", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");
    act(() => {
      result.current.stop();
    });

    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: fake.sent[0]!.session_id,
      part: { id: "late-part", type: "text", text: "" },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      partId: "late-part",
      delta: "停止确认前到达的增量",
    });

    expect(result.current.messages.at(-1)).toMatchObject({
      role: "assistant",
      type: "text",
      content: "停止确认前到达的增量",
    });
    expect(result.current.busy).toBe(true);
  });

  it("CN-4 / R3 完成赢：停止后 root idle 先到 ⇒ 完整文本、无已停止", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");
    act(() => {
      result.current.stop();
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: fake.sent[0]!.session_id,
      part: { id: "part-1", type: "text", text: "" },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      partId: "part-1",
      delta: "停止前已生成的内容",
    });
    // 完成证据＝step-finish（time.end 不作完成判据）。
    emit(fake, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: fake.sent[0]!.session_id,
      part: { id: "step-1", type: "step-finish", reason: "stop" },
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.SESSION_IDLE,
      session_id: fake.sent[0]!.session_id,
    });

    expect(result.current.busy).toBe(false);
    expect(result.current.notice).toBe(CHAT_CANCEL_COMPLETED_NOTICE);
    expect(
      result.current.messages.filter((message) => message.type === "cancelled"),
    ).toHaveLength(0);
    expect(result.current.messages.at(-1)?.content).toBe("停止前已生成的内容");
  });

  it("R9 同 tick 连点两次停止：只发 1 条 cancel 帧，第二次返回 false", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");

    let first = false;
    let second = true;
    act(() => {
      first = result.current.stop();
      second = result.current.stop();
    });

    expect(first).toBe(true);
    expect(second).toBe(false);
    expect(
      fake.sent.filter((frame) => frame.type === CHAT_FRAME_TYPES.CANCEL),
    ).toHaveLength(1);
  });

  it("R10 / run2 60 s 无终态、无最终快照：兜底收口且只一条，明确未收到确认", () => {
    vi.useFakeTimers();
    try {
      const fake = createFakeSocket();
      const { result } = mountChat(fake);
      const warn = watchWarnings();
      sendText(result, "你好");
      emit(fake, {
        type: CHAT_FRAME_TYPES.PART_UPDATED,
        session_id: fake.sent[0]!.session_id,
        part: { id: "part-1", type: "text", text: "" },
      });
      emit(fake, {
        type: CHAT_FRAME_TYPES.PART_DELTA,
        partId: "part-1",
        delta: "服务端没有发终态也没有最终快照时，UI 只能保留已收到的这一段",
      });
      act(() => {
        result.current.stop();
      });
      warn.mockClear();

      act(() => {
        vi.advanceTimersByTime(CHAT_CANCEL_ACK_TIMEOUT_MS);
      });

      expect(
        result.current.messages.filter((message) => message.type === "cancelled"),
      ).toHaveLength(1);
      expect(result.current.notice).toBe(CHAT_CANCEL_TIMEOUT_NOTICE);
      expect(result.current.notice).toContain("未收到服务端确认");
      expect(result.current.busy).toBe(false);
      expect(result.current.cancelling).toBe(false);
      expect(warn).toHaveBeenCalled();
      expect(String(warn.mock.calls.at(-1)?.[0] ?? "")).toContain("[agent-chat]");
      // 残余（不是绿）：服务端始终不发最终快照时，文本只能停在已收到的 delta，
      // 无法与会话导出精确对齐；超时只负责关 UI，不冒充完成。
      expect(result.current.messages.at(-2)?.content).toContain("UI 只能保留已收到");

      // 超时后的迟到终态不得再补第二条终态行（幂等）。
      emit(fake, {
        type: CHAT_FRAME_TYPES.SESSION_CANCELLED,
        session_id: fake.sent[0]!.session_id,
      });
      expect(
        result.current.messages.filter((message) => message.type === "cancelled"),
      ).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("R11 / CN-9 本会话 session_cancelled 缺 session_id：告警且状态不变", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();
    sendText(result, "你好");
    warn.mockClear();

    emit(fake, { type: CHAT_FRAME_TYPES.SESSION_CANCELLED });

    expect(warn).toHaveBeenCalled();
    expect(String(warn.mock.calls.at(-1)?.[0] ?? "")).toContain("[agent-chat]");
    expect(result.current.busy).toBe(true);
    expect(
      result.current.messages.some((message) => message.type === "cancelled"),
    ).toBe(false);
  });

  it("R11 / CN-9 异会话 session_cancelled：静默丢弃、状态不变", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const warn = watchWarnings();
    sendText(result, "你好");
    warn.mockClear();

    emit(fake, {
      type: CHAT_FRAME_TYPES.SESSION_CANCELLED,
      session_id: "another-session",
    });

    expect(warn).not.toHaveBeenCalled();
    expect(result.current.busy).toBe(true);
    expect(
      result.current.messages.some((message) => message.type === "cancelled"),
    ).toBe(false);
  });

  it("CB-4.5 cancel 发不出去：错误气泡、保持忙碌、不追加 cancelled", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");
    fake.sendResult = false;

    act(() => {
      result.current.stop();
    });

    expect(result.current.busy).toBe(true);
    expect(result.current.messages.at(-1)).toMatchObject({
      role: "assistant",
      type: "error",
    });
    expect(result.current.messages.at(-1)?.content).toContain("停止请求");
    expect(
      result.current.messages.some((message) => message.type === "cancelled"),
    ).toBe(false);
  });

  it("CB-4.6 非忙点停止：返回 false、零帧", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    let stopped = true;
    act(() => {
      stopped = result.current.stop();
    });

    expect(stopped).toBe(false);
    expect(fake.sent).toHaveLength(0);
  });
});

describe("契约 CB-5：busy / 错误 / 连接态", () => {
  it("CB-5.1 busy 时发送被拒且零新帧", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "第一条");

    act(() => result.current.setInput("第二条"));
    let sentSecond = true;
    act(() => {
      sentSecond = result.current.send();
    });

    expect(result.current.busy).toBe(true);
    expect(sentSecond).toBe(false);
    expect(fake.sent).toHaveLength(1);
  });

  it("CB-5.2 错误帧上屏、清忙、可再次发送（error 帧可缺 session_id）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");

    emit(fake, {
      type: CHAT_FRAME_TYPES.ERROR,
      content: "模型过载",
      error: {
        error_code: "MODEL_PROVIDER_ERROR",
        user_message: "模型过载",
        retryable: true,
      },
    });

    expect(result.current.busy).toBe(false);
    expect(result.current.messages.at(-1)).toMatchObject({ type: "error" });
    expect(result.current.messages.at(-1)?.error?.error_code).toBe(
      "MODEL_PROVIDER_ERROR",
    );

    expect(sendText(result, "再试一条")).toBe(true);
    expect(fake.sent).toHaveLength(2);
  });

  it("CB-5.3 不自动重试；手动重试发同文新 client_message_id", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "重试我");
    const firstClientMessageId = fake.sent[0]!.client_message_id;

    emit(fake, {
      type: CHAT_FRAME_TYPES.ERROR,
      content: "过载",
      error: {
        error_code: "MODEL_PROVIDER_ERROR",
        user_message: "过载",
        retryable: true,
      },
    });
    expect(fake.sent).toHaveLength(1);

    let retried = false;
    act(() => {
      retried = result.current.retry("重试我");
    });

    expect(retried).toBe(true);
    expect(fake.sent).toHaveLength(2);
    expect(fake.sent[1]).toMatchObject({
      type: CHAT_FRAME_TYPES.MESSAGE,
      content: "重试我",
    });
    expect(fake.sent[1]!.client_message_id).not.toBe(firstClientMessageId);
  });

  it("CB-5.4 未连接：发送返回 false、零帧；连上后可发", () => {
    const fake = createFakeSocket(false);
    const { result } = mountChat(fake);

    expect(result.current.connected).toBe(false);
    expect(sendText(result, "你好")).toBe(false);
    expect(fake.sent).toHaveLength(0);

    act(() => fake.setConnected(true));
    expect(result.current.connected).toBe(true);
    expect(sendText(result, "你好")).toBe(true);
    expect(fake.sent).toHaveLength(1);
  });

  it("CB-5.5 发送失败：无用户气泡、错误气泡含“没有发出去”、可重试", () => {
    const fake = createFakeSocket();
    fake.sendResult = false;
    const { result } = mountChat(fake);

    expect(sendText(result, "发不出去")).toBe(false);

    expect(result.current.busy).toBe(false);
    expect(result.current.messages).toHaveLength(1);
    expect(result.current.messages[0]).toMatchObject({
      role: "assistant",
      type: "error",
    });
    expect(result.current.messages[0]?.content).toContain("没有发出去");
    expect(result.current.messages[0]?.retryPayload).toBe("发不出去");
  });

  it("CB-5.6 pending_brain 受理：清忙、留说明、不产生助手文本", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "你好");

    emit(fake, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: fake.sent[0]!.session_id,
      client_message_id: fake.sent[0]!.client_message_id,
      accepted_by: CHAT_ACCEPTED_BY_PENDING_BRAIN,
    });

    expect(result.current.busy).toBe(false);
    expect(result.current.notice).toContain("回复");
    expect(
      result.current.messages.filter((message) => message.role === "assistant"),
    ).toHaveLength(0);
  });
});

describe("P-320：发帧带画布节点引用（发送时拍快照）", () => {
  const nodeA: CanvasNodeAttachment = {
    id: "n-1",
    type: "image",
    name: "封面",
    assetId: "a-1",
    path: "images/a.png",
  };
  const nodeB: CanvasNodeAttachment = {
    id: "n-2",
    type: "text",
    name: "脚本",
    path: "texts/b.md",
  };

  it("有引用 ⇒ 帧里带 canvas_node_attachments（形状与顺序照传入）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    let sent = false;
    act(() => {
      sent = result.current.send([nodeA, nodeB]);
    });

    expect(sent).toBe(true);
    expect(fake.sent).toHaveLength(1);
    expect(fake.sent[0]!.canvas_node_attachments).toEqual([nodeA, nodeB]);
  });

  it("没有引用 ⇒ 帧里**没有**这个键（不写空数组）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    sendText(result, "你好");

    expect(fake.sent[0]).not.toHaveProperty("canvas_node_attachments");
  });

  it("快照：调用方发送后再改数组，帧里那份不跟着变", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    const input = [nodeA];

    act(() => {
      result.current.send(input);
    });
    input.push(nodeB);

    expect(fake.sent[0]!.canvas_node_attachments).toEqual([nodeA]);
  });

  it("只有引用、正文为空 ⇒ 允许发（hasMessagePayload 的附件支）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    let sent = false;
    act(() => {
      sent = result.current.send([nodeA]);
    });

    expect(sent).toBe(true);
    expect(fake.sent[0]).toMatchObject({ type: "message", content: "" });
    expect(fake.sent[0]!.canvas_node_attachments).toEqual([nodeA]);
  });

  it("正文与引用都空 ⇒ 仍然不发（不发空帧）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    let sent = true;
    act(() => {
      sent = result.current.send([]);
    });

    expect(sent).toBe(false);
    expect(fake.sent).toHaveLength(0);
  });

  it("重试带上那一条的引用快照（错误气泡重试不丢引用）", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);

    act(() => {
      result.current.send([nodeA, nodeB]);
    });
    emit(fake, {
      type: CHAT_FRAME_TYPES.ERROR,
      content: "过载",
      error: {
        error_code: "MODEL_PROVIDER_ERROR",
        user_message: "过载",
        retryable: true,
      },
    });

    let retried = false;
    const errorRow = result.current.messages.at(-1)!;
    act(() => {
      retried = result.current.retry(
        errorRow.retryPayload ?? "",
        errorRow.retryCanvasNodeAttachments,
      );
    });

    expect(retried).toBe(true);
    expect(fake.sent).toHaveLength(2);
    expect(fake.sent[1]!.canvas_node_attachments).toEqual([nodeA, nodeB]);
  });
});

describe("多会话并发停止", () => {
  it("同会话同 tick 连点两次停止：只发 1 条 cancel", () => {
    const fake = createFakeSocket();
    const { result } = mountChat(fake);
    sendText(result, "同会话");

    let first = false;
    let second = true;
    act(() => {
      first = result.current.stop();
      second = result.current.stop();
    });

    expect(first).toBe(true);
    expect(second).toBe(false);
    expect(
      fake.sent.filter((frame) => frame.type === CHAT_FRAME_TYPES.CANCEL),
    ).toHaveLength(1);
  });

  it("两个不同会话同时停：各发 1 条、session_id 各自正确", () => {
    const firstFake = createFakeSocket();
    const secondFake = createFakeSocket();
    const { result } = renderHook(() => ({
      first: useAgentChat(firstFake as unknown as CanvasSocket),
      second: useAgentChat(secondFake as unknown as CanvasSocket),
    }));

    const sendTo = (side: "first" | "second", text: string): void => {
      act(() => {
        result.current[side].setInput(text);
      });
      act(() => {
        result.current[side].send();
      });
    };
    sendTo("first", "会话一");
    sendTo("second", "会话二");

    const sessionIds = [
      result.current.first.sessionId,
      result.current.second.sessionId,
    ];
    expect(new Set(sessionIds).size).toBe(2);

    act(() => {
      result.current.first.stop();
      result.current.second.stop();
    });

    const cancels = [...firstFake.sent, ...secondFake.sent].filter(
      (frame) => frame.type === CHAT_FRAME_TYPES.CANCEL,
    );
    expect(cancels).toHaveLength(2);
    expect(new Set(cancels.map((frame) => frame.session_id))).toEqual(
      new Set(sessionIds),
    );
  });
});
