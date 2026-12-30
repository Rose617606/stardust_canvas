/** 契约测试：`chatMessages.ts` 的纯状态机。
 *
 * 依据＝`CONTRACT-chat-sidebar.md`（下称"契约"），每条首行标契约号。
 * 本文件只测**状态与消息模型**；日志出口在 `useAgentChat.test.ts`（收帧边界）。
 */

import { describe, expect, it } from "vitest";

import {
  CHAT_ACCEPTED_BY_PENDING_BRAIN,
  CHAT_CANCEL_COMPLETED_NOTICE,
  CHAT_CANCEL_TIMEOUT_NOTICE,
  CHAT_FRAME_TYPES,
  CHAT_PENDING_REASON_AGENT_RUNNING,
  CHAT_PENDING_REASON_AWAITING_GATEWAY,
  createChatMessage,
  createInitialChatState,
  isAgentChatBusy,
  reduceAgentChat,
  type AgentChatState,
} from "./chatMessages";

const SESSION_ID = "session-chat-1";
const CLIENT_MESSAGE_ID = "client-message-1";

function stateWithSentMessage(text = "你好"): AgentChatState {
  return reduceAgentChat(createInitialChatState(SESSION_ID), {
    type: "chat/sent",
    text,
    message: createChatMessage({
      role: "user",
      type: "text",
      content: text,
      clientMessageId: CLIENT_MESSAGE_ID,
    }),
  });
}

function applyFrame(state: AgentChatState, frame: unknown): AgentChatState {
  return reduceAgentChat(state, { type: "chat/frame", frame });
}

describe("契约 CB-2.4 / CB-2.5 / CB-2.6：下行 receipt 缺字段或类型错 ⇒ 拒绝", () => {
  it("CB-2.4 message_accepted 缺 client_message_id：状态不变（仍 awaiting_gateway）", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: SESSION_ID,
      accepted_by: "opencode_http",
    });

    expect(next).toEqual(state);
    expect(next.pendingReasons).toEqual([CHAT_PENDING_REASON_AWAITING_GATEWAY]);
    expect(isAgentChatBusy(next)).toBe(true);
  });

  it("CB-2.5 message_accepted 的 client_message_id 是数字：状态不变", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: SESSION_ID,
      client_message_id: 42,
      accepted_by: "opencode_http",
    });

    expect(next).toEqual(state);
    expect(next.pendingReasons).toEqual([CHAT_PENDING_REASON_AWAITING_GATEWAY]);
  });

  it("CB-2.6 message_started 缺 session_id：状态不变（不得凭空转成 agent_running）", () => {
    const state = createInitialChatState(SESSION_ID);
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_STARTED,
      client_message_id: CLIENT_MESSAGE_ID,
    });

    expect(next).toEqual(state);
    expect(next.pendingReasons).toEqual([]);
    expect(isAgentChatBusy(next)).toBe(false);
  });

  it("CB-2.6 message_received 缺 client_message_id：状态不变", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_RECEIVED,
      session_id: SESSION_ID,
    });

    expect(next).toEqual(state);
  });
});

describe("契约 CB-2.7 / CB-2.8：畸形推帧不得产生消息", () => {
  it("CB-2.7 part_delta 缺 delta：不立空泡", () => {
    const state = createInitialChatState(SESSION_ID);
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      partId: "part-1",
    });

    expect(next.messages).toEqual([]);
  });

  it("CB-2.7 part_delta 的 partId 类型错：不立空泡", () => {
    const state = createInitialChatState(SESSION_ID);
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      partId: 123,
      delta: "x",
    });

    expect(next.messages).toEqual([]);
  });

  it("CB-2.8 error 帧无任何文本：不产生错误气泡、状态不变", () => {
    const state = createInitialChatState(SESSION_ID);
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.ERROR,
      error: { error_code: "SOME_CODE", retryable: false },
    });

    expect(next).toEqual(state);
    expect(next.messages).toEqual([]);
  });
});

describe("契约 CB-2.9 / CB-2.10：别的 lane 的帧与异会话帧只丢弃", () => {
  it("CB-2.9 canvas_updated / pong 不改变聊天状态", () => {
    const state = stateWithSentMessage();
    const afterCanvas = applyFrame(state, { type: "canvas_updated", origin: "server" });
    const afterPong = applyFrame(afterCanvas, { type: "pong" });

    expect(afterPong).toEqual(state);
  });

  it("CB-2.10 session_id 不匹配的合法 chat 帧丢弃", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: "another-session",
      client_message_id: CLIENT_MESSAGE_ID,
      accepted_by: "opencode_http",
    });

    expect(next).toEqual(state);
  });
});

describe("契约 CB-2.11：回声/去重", () => {
  it("CB-2.11a message_received 从不上屏（仍只有一条用户气泡）", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_RECEIVED,
      session_id: SESSION_ID,
      client_message_id: CLIENT_MESSAGE_ID,
      timestamp: 1_700_000_000_000,
    });

    expect(next.messages).toHaveLength(1);
    expect(next.messages[0]?.role).toBe("user");
  });

  it("CB-2.11b 重复 receipt 幂等：消息不重复、pendingReasons 不累加", () => {
    const state = stateWithSentMessage();
    const receipt = {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: SESSION_ID,
      client_message_id: CLIENT_MESSAGE_ID,
      accepted_by: "opencode_http",
    };
    const once = applyFrame(state, receipt);
    const twice = applyFrame(once, receipt);

    expect(twice.messages).toHaveLength(1);
    expect(twice.pendingReasons).toEqual([CHAT_PENDING_REASON_AGENT_RUNNING]);
  });

  it("CB-2.11c 迟到的 message_accepted 不得复活 busy", () => {
    const idleState = applyFrame(stateWithSentMessage(), {
      type: CHAT_FRAME_TYPES.SESSION_IDLE,
      session_id: SESSION_ID,
    });
    expect(isAgentChatBusy(idleState)).toBe(false);

    const next = applyFrame(idleState, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: SESSION_ID,
      client_message_id: CLIENT_MESSAGE_ID,
      accepted_by: "opencode_http",
    });

    expect(next.pendingReasons).toEqual([]);
    expect(isAgentChatBusy(next)).toBe(false);
  });

  it("CB-2.11d 正在等 C1 时收到 C2 的 receipt：状态不变", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: SESSION_ID,
      client_message_id: "client-message-2",
      accepted_by: "opencode_http",
    });

    expect(next).toEqual(state);
  });
});

describe("契约 CB-2.12：part_delta 聚合与 session_idle 收口", () => {
  it("同一 partId 的增量聚合成一条助手消息，空闲时收口", () => {
    // 新契约 CN-2：增量只在 turnOpen 的回合内有效（`chat/sent` 开回合），
    // 所以本用例从一次发送起手；从空状态直接灌 delta 的写法已不成立。
    // P2-2：`part_updated` 是 `part_delta` 的前置（网关只对已存在的 part 追加），
    // 先落一条空文本快照登记 part，再发增量。
    let state = stateWithSentMessage();
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: SESSION_ID,
      part: { id: "part-1", type: "text", text: "" },
    });
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      partId: "part-1",
      delta: "你",
    });
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      partId: "part-1",
      delta: "好",
    });

    // 一条用户气泡 + 一条聚合后的助手消息。
    expect(state.messages).toHaveLength(2);
    expect(state.messages[1]).toMatchObject({
      role: "assistant",
      type: "text",
      content: "你好",
      streaming: true,
    });
    expect(isAgentChatBusy(state)).toBe(true);

    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.SESSION_IDLE,
      session_id: SESSION_ID,
    });

    expect(state.messages[1]?.streaming).toBe(false);
    expect(state.pendingReasons).toEqual([]);
    expect(isAgentChatBusy(state)).toBe(false);
  });
});

/** 当前回合里所有助手文本（按上屏顺序拼接）——"UI 最终文本"的 reducer 读数。 */
function assistantText(state: AgentChatState): string {
  return state.messages
    .filter((message) => message.role === "assistant" && message.type === "text")
    .map((message) => message.content)
    .join("");
}

function cancelledRows(state: AgentChatState) {
  return state.messages.filter((message) => message.type === "cancelled");
}

function applyDelta(
  state: AgentChatState,
  partId: string,
  delta: string,
): AgentChatState {
  // P2-2 兜底后，delta 需要同一 part 的 `part_updated` 先到（网关契约的前置）。
  // 测试也照这条时序走：先落一条空文本快照登记 part，再发增量。
  const registered = applyFrame(state, {
    type: CHAT_FRAME_TYPES.PART_UPDATED,
    session_id: SESSION_ID,
    part: { id: partId, type: "text", text: "" },
  });
  return applyFrame(registered, {
    type: CHAT_FRAME_TYPES.PART_DELTA,
    partId,
    delta,
  });
}

function requestCancel(state: AgentChatState): AgentChatState {
  return reduceAgentChat(state, { type: "chat/cancel-requested" });
}

function applySessionCancelled(state: AgentChatState): AgentChatState {
  return applyFrame(state, {
    type: CHAT_FRAME_TYPES.SESSION_CANCELLED,
    session_id: SESSION_ID,
  });
}

function applyRootIdle(state: AgentChatState): AgentChatState {
  return applyFrame(state, {
    type: CHAT_FRAME_TYPES.SESSION_IDLE,
    session_id: SESSION_ID,
  });
}

function applyTextPartUpdated(
  state: AgentChatState,
  partId: string,
  text: string,
  extra: Record<string, unknown> = {},
): AgentChatState {
  return applyFrame(state, {
    type: CHAT_FRAME_TYPES.PART_UPDATED,
    session_id: SESSION_ID,
    part: { id: partId, type: "text", text, ...extra },
  });
}

describe("契约 CB-4.3 / CB-4.4（P-241 改写）：停止请求 ≠ 终态", () => {
  it("CN-1 点停止只表达请求：不写行、不清忙、不关增量门", () => {
    const streaming = applyDelta(stateWithSentMessage(), "part-1", "前半");
    const next = requestCancel(streaming);

    expect(next.cancelRequested).toBe(true);
    expect(next.turnOpen).toBe(true);
    expect(next.deltasClosed).toBe(false);
    expect(next.pendingReasons).toEqual(streaming.pendingReasons);
    expect(next.pendingClientMessageId).toBe(streaming.pendingClientMessageId);
    expect(cancelledRows(next)).toHaveLength(0);
    expect(isAgentChatBusy(next)).toBe(true);
    expect(assistantText(next)).toBe("前半");
  });

  it("CN-1b 重复 cancel-requested 幂等：状态引用不变", () => {
    const once = requestCancel(stateWithSentMessage());
    const twice = requestCancel(once);

    expect(twice).toBe(once);
  });

  it("CN-2/R1 终态前的迟到 delta 继续上屏（助手文本单调不减）", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "你");
    state = requestCancel(state);
    state = applyDelta(state, "part-1", "好");

    expect(assistantText(state)).toBe("你好");
    expect(state.messages.find((message) => message.role === "assistant")?.streaming).toBe(
      true,
    );
    expect(isAgentChatBusy(state)).toBe(true);
    expect(cancelledRows(state)).toHaveLength(0);
  });

  it("CN-3/R2 session_cancelled 首帧：取消赢，恰好一条已停止", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "到中止点");
    state = requestCancel(state);
    expect(cancelledRows(state)).toHaveLength(0);

    state = applySessionCancelled(state);

    expect(cancelledRows(state)).toHaveLength(1);
    expect(state.messages.at(-1)).toMatchObject({
      role: "assistant",
      type: "cancelled",
    });
    expect(assistantText(state)).toBe("到中止点");
    expect(
      state.messages.find((message) => message.role === "assistant")?.streaming,
    ).toBe(false);
    expect(state.pendingReasons).toEqual([]);
    expect(state.pendingClientMessageId).toBeNull();
    expect(state.notice).toBeNull();
    expect(state.deltasClosed).toBe(true);
    expect(state.cancelRequested).toBe(false);
    expect(state.turnOpen).toBe(false);
    expect(isAgentChatBusy(state)).toBe(false);

    // 终态之后迟到的 delta 不再改变消息（INV-3）。
    const after = applyDelta(state, "part-1", "终态后增量");
    expect(assistantText(after)).toBe("到中止点");
    expect(after).toBe(state);
  });

  it("R7 UI 最终 == 会话最终：停在第 79 个 chunk，其余 21 个在终态前到达", () => {
    const chunks = Array.from({ length: 100 }, (_, index) => `${index + 1}|`);
    const expected = chunks.join("");
    let state = stateWithSentMessage();
    for (const chunk of chunks.slice(0, 79)) {
      state = applyDelta(state, "part-1", chunk);
    }
    state = requestCancel(state);
    for (const chunk of chunks.slice(79)) {
      state = applyDelta(state, "part-1", chunk);
    }
    state = applySessionCancelled(state);

    expect(assistantText(state)).toBe(expected);
    expect(assistantText(state)).toHaveLength(expected.length);
    expect(cancelledRows(state)).toHaveLength(1);
  });

  it("CN-4/R3 完成赢：cancel 后 21 个迟到 delta 全收，root idle 收口、零已停止", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "0,");
    state = requestCancel(state);
    for (let index = 1; index <= 21; index += 1) {
      state = applyDelta(state, "part-1", `${index},`);
    }
    // 完成证据＝step-finish 快照（抓帧口径：text part 的 time.end 不算）。
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: SESSION_ID,
      part: { id: "step-1", type: "step-finish", reason: "stop" },
    });

    state = applyRootIdle(state);

    const expected = Array.from({ length: 22 }, (_, index) => `${index},`).join("");
    expect(assistantText(state)).toBe(expected);
    expect(cancelledRows(state)).toHaveLength(0);
    expect(state.notice).toBe(CHAT_CANCEL_COMPLETED_NOTICE);
    expect(state.pendingReasons).toEqual([]);
    expect(state.deltasClosed).toBe(true);
    expect(state.cancelRequested).toBe(false);
    expect(state.turnOpen).toBe(false);
    expect(isAgentChatBusy(state)).toBe(false);
  });

  it("CN-4b 停止中先见 step-finish 再 root idle：判为完成赢", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "全文");
    state = requestCancel(state);
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: SESSION_ID,
      part: { id: "step-1", type: "step-finish", reason: "stop" },
    });

    expect(state.stepFinished).toBe(true);
    expect(isAgentChatBusy(state)).toBe(true);

    state = applyRootIdle(state);

    expect(cancelledRows(state)).toHaveLength(0);
    expect(state.notice).toBe(CHAT_CANCEL_COMPLETED_NOTICE);
    expect(isAgentChatBusy(state)).toBe(false);
  });

  it("CN-4d 顺序无关：step-finish 已见时 session_cancelled 先到也判完成赢", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "完整文本");
    state = requestCancel(state);
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: SESSION_ID,
      part: { id: "step-1", type: "step-finish", reason: "stop" },
    });
    expect(state.stepFinished).toBe(true);

    // 服务端先发 abort 受理（session_cancelled），完成证据已在此前出现：
    // 结果不得依赖帧的到达顺序，必须按完成收口。
    state = applySessionCancelled(state);

    expect(assistantText(state)).toBe("完整文本");
    expect(cancelledRows(state)).toHaveLength(0);
    expect(state.notice).toBe(CHAT_CANCEL_COMPLETED_NOTICE);
    expect(state.turnOpen).toBe(false);
    expect(state.cancelRequested).toBe(false);
    expect(isAgentChatBusy(state)).toBe(false);

    // 随后 root idle 是冗余终态：幂等。
    expect(applyRootIdle(state)).toBe(state);
  });

  it("CN-4e 顺序无关：step-finish 已见时 done 先到同样判完成赢", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "完整文本");
    state = requestCancel(state);
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: SESSION_ID,
      part: { id: "step-1", type: "step-finish", reason: "stop" },
    });

    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.DONE,
      session_id: SESSION_ID,
    });

    expect(assistantText(state)).toBe("完整文本");
    expect(cancelledRows(state)).toHaveLength(0);
    expect(state.notice).toBe(CHAT_CANCEL_COMPLETED_NOTICE);
    expect(isAgentChatBusy(state)).toBe(false);
  });

  it("CN-4c 停止中只有 root idle、无 step-finish：按取消收口（abort 诱导 idle）", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "半截");
    state = requestCancel(state);
    state = applyRootIdle(state);

    expect(cancelledRows(state)).toHaveLength(1);
    expect(state.notice).toBeNull();
    expect(state.turnOpen).toBe(false);
    expect(isAgentChatBusy(state)).toBe(false);
  });

  it("CN-8/R4 子会话 idle 不是根终态：不清忙、不收口", () => {
    const streaming = applyDelta(stateWithSentMessage(), "part-1", "主回合中");
    const next = applyFrame(streaming, {
      type: CHAT_FRAME_TYPES.SESSION_IDLE,
      session_id: SESSION_ID,
      childSessionId: "child-runtime-1",
    });

    expect(next).toBe(streaming);
    expect(isAgentChatBusy(next)).toBe(true);
    expect(
      next.messages.find((message) => message.role === "assistant")?.streaming,
    ).toBe(true);
    expect(cancelledRows(next)).toHaveLength(0);
  });

  it("R12/CN-5 停止中收到 error：错误终态，无已停止、无重试入口", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "半截");
    state = requestCancel(state);
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.ERROR,
      content: "取消失败",
      error: {
        error_code: "CANCEL_FAILED",
        user_message: "取消失败",
        retryable: true,
      },
    });

    expect(state.messages.filter((message) => message.type === "error")).toHaveLength(1);
    expect(cancelledRows(state)).toHaveLength(0);
    expect(state.messages.at(-1)?.retryPayload).toBeUndefined();
    expect(state.pendingReasons).toEqual([]);
    expect(state.deltasClosed).toBe(true);
    expect(state.cancelRequested).toBe(false);
    expect(state.turnOpen).toBe(false);
    expect(isAgentChatBusy(state)).toBe(false);
  });

  it("CN-6 停止超时：按取消收口，提示未收到服务端确认", () => {
    let state = requestCancel(stateWithSentMessage());
    state = reduceAgentChat(state, { type: "chat/cancel-timeout" });

    expect(cancelledRows(state)).toHaveLength(1);
    expect(state.notice).toBe(CHAT_CANCEL_TIMEOUT_NOTICE);
    expect(state.notice).toContain("未收到服务端确认");
    expect(state.turnOpen).toBe(false);
    expect(state.cancelRequested).toBe(false);
    expect(isAgentChatBusy(state)).toBe(false);

    // 超时之后再来的终态/超时都必须幂等（仍只有一条终态行）。
    expect(reduceAgentChat(state, { type: "chat/cancel-timeout" })).toBe(state);
    expect(applySessionCancelled(state)).toBe(state);
    expect(applyRootIdle(state)).toBe(state);
  });
});

describe("契约 CN-7：重复 / 乱序终态，首帧赢且幂等", () => {
  it("session_cancelled 两次：已停止行始终 1 条", () => {
    const once = applySessionCancelled(requestCancel(stateWithSentMessage()));
    const twice = applySessionCancelled(once);

    expect(twice).toBe(once);
    expect(cancelledRows(twice)).toHaveLength(1);
  });

  it("session_cancelled 后 root idle：不产生完成提示、状态不变", () => {
    const cancelled = applySessionCancelled(requestCancel(stateWithSentMessage()));
    const afterIdle = applyRootIdle(cancelled);

    expect(afterIdle).toBe(cancelled);
    expect(afterIdle.notice).toBeNull();
    expect(cancelledRows(afterIdle)).toHaveLength(1);
  });

  it("root idle 后 session_cancelled：不补写已停止", () => {
    const completed = applyRootIdle(stateWithSentMessage());
    const afterCancelled = applySessionCancelled(completed);

    expect(afterCancelled).toBe(completed);
    expect(cancelledRows(afterCancelled)).toHaveLength(0);
  });

  it("done 首帧同样是取消终态，且只认首帧", () => {
    const doneFrame = {
      type: CHAT_FRAME_TYPES.DONE,
      session_id: SESSION_ID,
    };
    const once = applyFrame(requestCancel(stateWithSentMessage()), doneFrame);
    const twice = applyFrame(once, doneFrame);

    expect(cancelledRows(once)).toHaveLength(1);
    expect(twice).toBe(once);
  });
});

describe("契约 CN-10：用户气泡保留", () => {
  it("任何停止路径都不删除/重排用户消息，cancelled 只在尾部", () => {
    let state = applyDelta(stateWithSentMessage("保留我"), "part-1", "答");
    state = requestCancel(state);
    state = applySessionCancelled(state);

    const userMessages = state.messages.filter((message) => message.role === "user");
    expect(userMessages).toHaveLength(1);
    expect(userMessages[0]?.content).toBe("保留我");
    expect(state.messages.at(-1)?.type).toBe("cancelled");
  });
});

describe("契约 CN-2b / P-241：part_updated 全量快照（time.end 不作完成判据）", () => {
  it("CN-2b 快照替换同一 part 的文本，后续 delta 继续追加", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "abc");
    state = applyTextPartUpdated(state, "part-1", "abcdef");

    expect(assistantText(state)).toBe("abcdef");

    state = applyDelta(state, "part-1", "g");
    expect(assistantText(state)).toBe("abcdefg");
  });

  it("run3：有 time.end、无 step-finish、cancel/done/idle ⇒ 已停止且对齐服务端快照 1580", () => {
    const snapshot = "字".repeat(1580);
    let state = applyDelta(stateWithSentMessage(), "part-1", "前 79 字");
    state = requestCancel(state);

    // 抓帧事实：text part 带 time.end 时回合未必结束——不得据此收口。
    state = applyTextPartUpdated(state, "part-1", snapshot, {
      time: { start: 1, end: 2 },
    });
    expect(state.turnOpen).toBe(true);
    expect(isAgentChatBusy(state)).toBe(true);
    expect(cancelledRows(state)).toHaveLength(0);

    state = applySessionCancelled(state);
    state = applyFrame(state, { type: CHAT_FRAME_TYPES.DONE, session_id: SESSION_ID });
    state = applyRootIdle(state);

    expect(assistantText(state)).toBe(snapshot);
    expect(assistantText(state)).toHaveLength(1580);
    expect(cancelledRows(state)).toHaveLength(1);
    expect(isAgentChatBusy(state)).toBe(false);
    expect(state.turnOpen).toBe(false);
  });

  it("run3b 终态后才到的全量快照仍替换（取消/空闲态也接受快照）", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "短");
    state = requestCancel(state);
    state = applySessionCancelled(state);
    expect(assistantText(state)).toBe("短");

    state = applyTextPartUpdated(state, "part-1", "服务端最终文本", {
      time: { start: 1, end: 2 },
    });

    expect(assistantText(state)).toBe("服务端最终文本");
    expect(cancelledRows(state)).toHaveLength(1);
    expect(isAgentChatBusy(state)).toBe(false);
  });

  it("终态后才到的首条快照落在终态行之前（先正文、后已停止）", () => {
    let state = requestCancel(stateWithSentMessage());
    state = applySessionCancelled(state);
    expect(state.messages.at(-1)?.type).toBe("cancelled");

    state = applyTextPartUpdated(state, "part-late", "快照正文");

    expect(state.messages.map((message) => message.type)).toEqual([
      "text",
      "text",
      "cancelled",
    ]);
    expect(state.messages.at(-1)?.type).toBe("cancelled");
    expect(state.messages.at(-2)?.content).toBe("快照正文");
  });

  it("空快照不截断已上屏文本（重连/重发空 part 不删有效内容）", () => {
    let state = applyDelta(stateWithSentMessage(), "part-1", "有效内容");
    state = applyTextPartUpdated(state, "part-1", "");

    expect(assistantText(state)).toBe("有效内容");
  });

  it("part_updated 的 user role 文本 part 不上屏成助手消息", () => {
    const state = applyTextPartUpdated(stateWithSentMessage(), "part-user", "用户原文", {
      role: "user",
    });

    expect(assistantText(state)).toBe("");
    expect(state.messages.filter((message) => message.role === "user")).toHaveLength(1);
  });

  it("step-finish 快照只记回合证据，不产生文本行", () => {
    const state = applyFrame(stateWithSentMessage(), {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: SESSION_ID,
      part: { id: "step-1", type: "step-finish", reason: "stop" },
    });

    expect(state.stepFinished).toBe(true);
    expect(assistantText(state)).toBe("");
    expect(state.messages.filter((message) => message.role === "assistant")).toHaveLength(0);
  });

  it("畸形 part_updated（缺 session_id / 缺 part / part.id 为空）不改状态", () => {
    const state = stateWithSentMessage();
    expect(
      applyFrame(state, {
        type: CHAT_FRAME_TYPES.PART_UPDATED,
        part: { id: "part-1", type: "text", text: "x" },
      }),
    ).toBe(state);
    expect(
      applyFrame(state, { type: CHAT_FRAME_TYPES.PART_UPDATED, session_id: SESSION_ID }),
    ).toBe(state);
    expect(
      applyFrame(state, {
        type: CHAT_FRAME_TYPES.PART_UPDATED,
        session_id: SESSION_ID,
        part: { id: "", type: "text", text: "x" },
      }),
    ).toBe(state);
  });
});

describe("契约 CB-5.6：pending_brain 受理不假装接通", () => {
  it("accepted_by=pending_brain：清忙、留说明、不产生助手文本", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.MESSAGE_ACCEPTED,
      session_id: SESSION_ID,
      client_message_id: CLIENT_MESSAGE_ID,
      accepted_by: CHAT_ACCEPTED_BY_PENDING_BRAIN,
    });

    expect(isAgentChatBusy(next)).toBe(false);
    expect(next.notice).not.toBeNull();
    expect(next.notice?.length ?? 0).toBeGreaterThan(0);
    expect(next.messages.filter((message) => message.role === "assistant")).toHaveLength(0);
  });
});
