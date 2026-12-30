/** 契约测试：六类消息的展示件（`AgentChatSidebar.tsx` 须具名导出 `ChatMessageRow`）。
 *
 * 依据＝`CONTRACT-chat-sidebar.md` §3。`thinking` / `file_added` 当前没有推帧入口，
 * 只能直接验展示件；未知类型降级也在这里。
 */

import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ChatMessageRow } from "./AgentChatSidebar";
import { createChatMessage, type ChatMessage } from "./chatMessages";

function renderRow(
  message: ChatMessage,
  overrides: Partial<{
    connected: boolean;
    busy: boolean;
    onRetry: (text: string) => boolean;
  }> = {},
) {
  return render(
    <ChatMessageRow
      message={message}
      connected={overrides.connected ?? true}
      busy={overrides.busy ?? false}
      onRetry={overrides.onRetry ?? (() => true)}
    />,
  );
}

describe("契约 CB-3：六类消息渲染", () => {
  it("CB-3.1 用户文本：锚 + 原文", () => {
    renderRow(
      createChatMessage({
        role: "user",
        type: "text",
        content: "帮我画一只猫",
      }),
    );

    expect(screen.getByTestId("agent-chat-user-message")).toHaveTextContent(
      "帮我画一只猫",
    );
  });

  it("CB-3.2 助手文本：锚 + 原文；流式时 data-streaming=true", () => {
    const { rerender } = renderRow(
      createChatMessage({
        role: "assistant",
        type: "text",
        content: "好的，正在画",
        streaming: true,
      }),
    );

    const assistant = screen.getByTestId("agent-chat-assistant-message");
    expect(assistant).toHaveTextContent("好的，正在画");
    expect(assistant).toHaveAttribute("data-streaming", "true");

    rerender(
      <ChatMessageRow
        message={{
          ...createChatMessage({
            role: "assistant",
            type: "text",
            content: "好的，正在画",
          }),
          streaming: false,
        }}
        connected
        busy={false}
        onRetry={() => true}
      />,
    );
    expect(
      screen.getByTestId("agent-chat-assistant-message"),
    ).not.toHaveAttribute("data-streaming", "true");
  });

  it("CB-3.2b 助手行带角色头像（ink 圆 + Bot），用户行保持气泡", () => {
    renderRow(
      createChatMessage({
        role: "assistant",
        type: "text",
        content: "好的",
      }),
    );

    const avatar = screen.getByTestId("agent-chat-assistant-avatar");
    expect(avatar).toHaveAttribute("aria-hidden", "true");
    expect(
      screen.getByTestId("agent-chat-assistant-message"),
    ).toHaveTextContent("好的");
  });

  it("CB-3.3 思考块：默认收起；点击展开；流式结束不重置用户展开态（P-225）", () => {
    const streamingMessage = createChatMessage({
      role: "assistant",
      type: "thinking",
      content: "先拆需求",
      streaming: true,
    });
    const { rerender } = renderRow(streamingMessage);

    const root = screen.getByTestId("agent-chat-thinking");
    const toggle = root.querySelector("button");
    expect(toggle).not.toBeNull();
    // P-225：默认折叠（旧契约“流式展开”被用户口径推翻）。
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveTextContent("思考中");
    expect(root).not.toHaveTextContent("先拆需求");

    fireEvent.click(toggle!);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(root).toHaveTextContent("先拆需求");

    rerender(
      <ChatMessageRow
        message={{ ...streamingMessage, streaming: false }}
        connected
        busy={false}
        onRetry={() => true}
      />,
    );

    // 收口是常态重渲染：用户展开过的行不得被“结束后自动收起”重置。
    expect(root.querySelector("button")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
    expect(root.querySelector("button")).toHaveTextContent("已思考");
  });

  it("CB-3.4 错误块：alert、错误码、可重试提示、手动重试回调", () => {
    const onRetry = vi.fn(() => true);
    renderRow(
      createChatMessage({
        role: "assistant",
        type: "error",
        content: "模型过载",
        error: {
          error_code: "MODEL_PROVIDER_ERROR",
          user_message: "模型过载",
          retryable: true,
        },
        retryPayload: "重试我",
      }),
      { onRetry },
    );

    const alert = screen.getByTestId("agent-chat-error");
    expect(alert).toHaveAttribute("role", "alert");
    expect(alert).toHaveTextContent("模型过载");
    expect(alert).toHaveTextContent("MODEL_PROVIDER_ERROR");
    expect(alert).toHaveTextContent("可重试");

    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(onRetry).toHaveBeenCalledWith("重试我");
  });

  it("CB-3.4 反例：不可重试时没有重试钮", () => {
    renderRow(
      createChatMessage({
        role: "assistant",
        type: "error",
        content: "永久失败",
        error: {
          error_code: "AUTH_EXPIRED",
          user_message: "永久失败",
          retryable: false,
        },
      }),
    );

    expect(screen.getByTestId("agent-chat-error")).toHaveTextContent(
      "不可重试",
    );
    expect(screen.queryByRole("button", { name: "重试" })).toBeNull();
  });

  it("CB-3.5 已停止：锚 + 文案", () => {
    renderRow(
      createChatMessage({
        role: "assistant",
        type: "cancelled",
        content: "",
      }),
    );

    expect(screen.getByTestId("agent-chat-cancelled")).toHaveTextContent(
      "已停止",
    );
  });

  it("CB-3.6 文件：只显示 basename，不回显全路径", () => {
    renderRow(
      createChatMessage({
        role: "assistant",
        type: "file_added",
        content: "C:\\dir\\报告.pdf",
      }),
    );

    const row = screen.getByTestId("agent-chat-file-added");
    expect(row).toHaveTextContent("报告.pdf");
    expect(row).not.toHaveTextContent("C:\\dir");
  });

  it("CB-3.7 未知类型：不渲染、不抛异常", () => {
    const unknownMessage = {
      ...createChatMessage({
        role: "assistant",
        type: "text",
        content: "不该出现",
      }),
      type: "system_note",
    } as unknown as ChatMessage;

    const { container } = renderRow(unknownMessage);

    expect(container).toBeEmptyDOMElement();
    expect(screen.queryByText("不该出现")).toBeNull();
  });
});
