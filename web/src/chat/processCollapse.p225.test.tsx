/** P-225 红测：agent 中间过程（reasoning / 工具步骤）默认折叠。
 *
 * 用户口径（2026-10-24 d8 转述）：「中间过程不要在 UI 里面显示 或者折叠」。
 * 现场证据（E `22-切OpenAI兼容端点聊天首通-reasoning外显.md`）：OpenCode 的
 * `reasoning` part 被当作普通正文整段上屏，工具调用同样默认全展开。
 *
 * 本件只钉两件事：
 * 1. **渲染面**：reasoning / 工具步骤默认 `aria-expanded=false`、正文不在 DOM；
 *    点击后展开；用户手动展开的状态不被后续重渲染（streaming 收口 / 快照更新）重置。
 * 2. **收帧面**：`part_updated` 的 reasoning / tool part 不再落成 `text` 正文；
 *    reasoning 的后续 `part_delta` 追加进同一个思考块。
 */

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ChatMessageRow } from "./AgentChatSidebar";
import {
  CHAT_FRAME_TYPES,
  createChatMessage,
  createInitialChatState,
  reduceAgentChat,
  type AgentChatState,
  type ChatMessage,
} from "./chatMessages";

const REASONING_TEXT = "The user greeted me in Chinese; no tools are needed.";
const TOOL_DETAIL = "a.txt\nb.txt";

function renderRow(message: ChatMessage) {
  const view = render(
    <ChatMessageRow
      message={message}
      connected
      busy={false}
      onRetry={() => true}
    />,
  );
  const rerenderMessage = (next: ChatMessage): void => {
    view.rerender(
      <ChatMessageRow
        message={next}
        connected
        busy={false}
        onRetry={() => true}
      />,
    );
  };
  return { ...view, rerenderMessage };
}

describe("P-225 渲染面：中间过程默认折叠", () => {
  it("reasoning（thinking 行）默认折叠；点击展开；后续重渲染不收回", () => {
    const message = createChatMessage({
      role: "assistant",
      type: "thinking",
      content: REASONING_TEXT,
      streaming: true,
    });
    const view = renderRow(message);

    const root = screen.getByTestId("agent-chat-thinking");
    const trigger = root.querySelector("button");
    expect(trigger).not.toBeNull();
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    // 默认折叠 = 内容不可见（不是只把 aria 改掉）。
    expect(screen.queryByText(REASONING_TEXT)).toBeNull();

    fireEvent.click(trigger!);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(REASONING_TEXT)).toBeInTheDocument();

    // 流式收口是常态重渲染：用户已手动展开 ⇒ 不得被“结束后自动收起”重置。
    view.rerenderMessage({ ...message, streaming: false });
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(REASONING_TEXT)).toBeInTheDocument();
  });

  it("工具步骤默认折叠；点击展开；后续快照更新不收回", () => {
    const message = createChatMessage({
      role: "assistant",
      type: "tool_step",
      title: "bash",
      toolStatus: "completed",
      content: TOOL_DETAIL,
    });
    const view = renderRow(message);

    const root = screen.getByTestId("agent-chat-tool-step");
    const trigger = root.querySelector("button");
    expect(trigger).not.toBeNull();
    // 可访问性：触发件必须是原生 button（键盘可达由 button + aria-expanded 保证）。
    expect(trigger!.tagName).toBe("BUTTON");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(/a\.txt/)).toBeNull();
    expect(root).toHaveTextContent("bash");

    fireEvent.click(trigger!);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText(/a\.txt/)).toBeInTheDocument();

    // 工具 part 会多次到快照（running → completed）：不得把用户展开收回。
    view.rerenderMessage({ ...message, toolStatus: "error", content: "命令失败" });
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("命令失败")).toBeInTheDocument();
  });
});

describe("P-225 收帧面：reasoning / tool part 不再混进正文", () => {
  function stateWithSentMessage(): AgentChatState {
    return reduceAgentChat(createInitialChatState("session-p225"), {
      type: "chat/sent",
      text: "你好",
      message: createChatMessage({
        role: "user",
        type: "text",
        content: "你好",
        clientMessageId: "client-p225",
      }),
    });
  }

  function applyFrame(state: AgentChatState, frame: Record<string, unknown>) {
    return reduceAgentChat(state, { type: "chat/frame", frame });
  }

  it("reasoning 快照建立折叠行，后续 delta 追加进同一行（不产生正文）", () => {
    let state = stateWithSentMessage();
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: "session-p225",
      part: { id: "reasoning-1", type: "reasoning", text: "先想" },
    });
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      session_id: "session-p225",
      partId: "reasoning-1",
      delta: "一步",
    });

    const reasoningRows = state.messages.filter(
      (message) => message.type === "thinking",
    );
    expect(reasoningRows).toHaveLength(1);
    expect(reasoningRows[0]?.content).toBe("先想一步");
    expect(
      state.messages.filter(
        (message) => message.role === "assistant" && message.type === "text",
      ),
    ).toHaveLength(0);
  });

  it("tool 快照后的 part_delta：状态引用不变、不追加正文", () => {
    let state = stateWithSentMessage();
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: "session-p225",
      part: {
        id: "tool-1",
        type: "tool",
        tool: "bash",
        state: { status: "completed", title: "列出文件", output: TOOL_DETAIL },
      },
    });
    const before = state;

    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      session_id: "session-p225",
      partId: "tool-1",
      delta: "工具增量不应上屏",
    });

    // 工具详情以快照为权威：delta 整帧丢，连状态对象都不换。
    expect(next).toBe(before);
    expect(next.messages).toBe(before.messages);
    expect(
      next.messages.filter(
        (message) => message.role === "assistant" && message.type === "text",
      ),
    ).toHaveLength(0);
  });

  it("part_updated 未到的早到 delta 不落正文（未知 kind 兜底）", () => {
    const state = stateWithSentMessage();
    const next = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      session_id: "session-p225",
      partId: "ghost-part",
      delta: "早到的内部推理",
    });

    // partStore 只对已存在的 part 追加；没有创建帧 ⇒ 丢弃，不猜成正文。
    expect(next).toBe(state);
    expect(next.messages).toBe(state.messages);
  });

  it("早到 delta 被丢弃后，reasoning 快照只落快照内容（不泄漏成正文）", () => {
    let state = stateWithSentMessage();
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_DELTA,
      session_id: "session-p225",
      partId: "reasoning-early",
      delta: "早到的推理",
    });
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: "session-p225",
      part: { id: "reasoning-early", type: "reasoning", text: "先想" },
    });

    const reasoningRows = state.messages.filter(
      (message) => message.type === "thinking",
    );
    expect(reasoningRows).toHaveLength(1);
    expect(reasoningRows[0]?.content).toBe("先想");
    expect(
      state.messages.filter(
        (message) => message.role === "assistant" && message.type === "text",
      ),
    ).toHaveLength(0);
  });

  it("tool 快照建立工具步骤行（标题/状态/详情），不产生正文", () => {
    let state = stateWithSentMessage();
    state = applyFrame(state, {
      type: CHAT_FRAME_TYPES.PART_UPDATED,
      session_id: "session-p225",
      part: {
        id: "tool-1",
        type: "tool",
        tool: "bash",
        state: {
          status: "completed",
          title: "列出文件",
          input: { command: "ls" },
          output: TOOL_DETAIL,
        },
      },
    });

    const toolRows = state.messages.filter(
      (message) => message.type === "tool_step",
    );
    expect(toolRows).toHaveLength(1);
    expect(toolRows[0]?.title).toBe("列出文件");
    expect(toolRows[0]?.toolStatus).toBe("completed");
    expect(toolRows[0]?.content).toContain("a.txt");
    expect(
      state.messages.filter(
        (message) => message.role === "assistant" && message.type === "text",
      ),
    ).toHaveLength(0);
  });
});
