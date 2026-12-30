/** P-225 第二刀（渲染红测）：过程行收成一行摘要，点开才逐条显示。
 *
 * 判据（用户口径）：
 * 1. 默认**不铺满**——含 3 个步骤的回复，过程内容只能有一行摘要，步骤行不在 DOM；
 * 2. 点开摘要才逐条显示；
 * 3. **失败在收起态必须看得见**（文字 + 图标，不只靠颜色）；
 * 4. 最终回答始终可见，不被折叠进过程组；
 * 5. 用户展开后，后续快照更新不把展开状态收回。
 */

import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ChatMessageList } from "./AgentChatSidebar";
import { createChatMessage, type ChatMessage } from "./chatMessages";

function thinking(id: string, content: string, streaming = false): ChatMessage {
  return {
    ...createChatMessage({
      role: "assistant",
      type: "thinking",
      content,
      streaming,
    }),
    id,
  };
}

function tool(
  id: string,
  options: { status: string; title: string; content: string },
): ChatMessage {
  return {
    ...createChatMessage({
      role: "assistant",
      type: "tool_step",
      content: options.content,
      title: options.title,
      toolStatus: options.status,
    }),
    id,
  };
}

function assistantText(id: string, content: string): ChatMessage {
  return {
    ...createChatMessage({ role: "assistant", type: "text", content }),
    id,
  };
}

function cancelled(id: string): ChatMessage {
  return {
    ...createChatMessage({ role: "assistant", type: "cancelled", content: "" }),
    id,
  };
}

function fileAdded(id: string, content: string): ChatMessage {
  return {
    ...createChatMessage({ role: "assistant", type: "file_added", content }),
    id,
  };
}

function renderList(messages: ChatMessage[]) {
  const view = render(
    <ChatMessageList
      messages={messages}
      connected
      busy={false}
      onRetry={() => true}
    />,
  );
  const rerenderList = (next: ChatMessage[]): void => {
    view.rerender(
      <ChatMessageList
        messages={next}
        connected
        busy={false}
        onRetry={() => true}
      />,
    );
  };
  return { ...view, rerenderList };
}

function threeStepReply(): ChatMessage[] {
  return [
    thinking("r1", "先想一步"),
    tool("t1", {
      status: "completed",
      title: "列出文件",
      content: "a.txt",
    }),
    tool("t2", {
      status: "error",
      title: "读取文件",
      content: "命令失败",
    }),
    assistantText("a1", "最终回答"),
  ];
}

describe("P-225 过程组：默认一行摘要", () => {
  it("3 个步骤收成 1 行摘要；步骤行不在 DOM；最终回答可见", () => {
    const { container } = renderList(threeStepReply());

    const groups = screen.getAllByTestId("agent-chat-process-group");
    expect(groups).toHaveLength(1);

    // 逐条步骤行默认不渲染（不是仅视觉隐藏）。
    expect(screen.queryAllByTestId("agent-chat-thinking")).toHaveLength(0);
    expect(screen.queryAllByTestId("agent-chat-tool-step")).toHaveLength(0);
    expect(
      container.querySelectorAll(
        '[data-testid="agent-chat-thinking"], [data-testid="agent-chat-tool-step"]',
      ),
    ).toHaveLength(0);

    const trigger = within(groups[0]!).getByRole("button");
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveTextContent("3 个步骤");
    expect(trigger).toHaveTextContent("失败 1");
    expect(screen.queryByText("列出文件")).toBeNull();
    expect(screen.queryByText("a.txt")).toBeNull();

    // 最终回答不属于过程组，始终可见。
    expect(screen.getByTestId("agent-chat-assistant-message")).toHaveTextContent(
      "最终回答",
    );
  });

  it("点开摘要后逐条显示；每个步骤仍可访问", () => {
    renderList(threeStepReply());

    const group = screen.getByTestId("agent-chat-process-group");
    const trigger = within(group).getByRole("button");
    fireEvent.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getAllByTestId("agent-chat-thinking")).toHaveLength(1);
    expect(screen.getAllByTestId("agent-chat-tool-step")).toHaveLength(2);
    expect(screen.getByText("列出文件")).toBeInTheDocument();
    expect(screen.getByText("读取文件")).toBeInTheDocument();
  });

  it("失败在收起态可见：文字 + 图标，不只靠颜色", () => {
    renderList(threeStepReply());

    const group = screen.getByTestId("agent-chat-process-group");
    expect(group).toHaveAttribute("data-status", "error");
    expect(group).toHaveTextContent("失败 1");
    const failureIcon = screen.getByTestId("agent-chat-process-group-failure");
    expect(failureIcon).toHaveAttribute("aria-hidden", "true");
  });

  it("展开按钮有可读名：整句含失败数（读屏不用自己拼分句）", () => {
    renderList(threeStepReply());

    const trigger = within(
      screen.getByTestId("agent-chat-process-group"),
    ).getByRole("button");
    expect(trigger).toHaveAccessibleName("3 个步骤（已完成 2，失败 1）");
  });

  it("展开后新步骤到达：保持展开，新步骤可见", () => {
    const initial = [
      tool("t1", { status: "completed", title: "列出文件", content: "a.txt" }),
      tool("t2", { status: "completed", title: "读取文件", content: "b.txt" }),
      assistantText("a1", "最终回答"),
    ];
    const view = renderList(initial);
    const trigger = within(
      screen.getByTestId("agent-chat-process-group"),
    ).getByRole("button");
    fireEvent.click(trigger);
    expect(screen.getAllByTestId("agent-chat-tool-step")).toHaveLength(2);

    view.rerenderList([
      ...initial.slice(0, 2),
      tool("t3", { status: "running", title: "生成预览", content: "" }),
      assistantText("a1", "最终回答"),
    ]);

    const group = screen.getByTestId("agent-chat-process-group");
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    expect(screen.getAllByTestId("agent-chat-tool-step")).toHaveLength(3);
    expect(screen.getByText("生成预览")).toBeInTheDocument();
    expect(group).toHaveTextContent("3 个步骤");
  });
});

describe("P-225 过程组：不吞掉单条过程行与正文", () => {
  it("只有 1 条过程行时保持原样，不套摘要", () => {
    renderList([thinking("r1", "先想一步"), assistantText("a1", "最终回答")]);

    expect(screen.queryByTestId("agent-chat-process-group")).toBeNull();
    expect(screen.getByTestId("agent-chat-thinking")).toBeInTheDocument();
    expect(screen.getByTestId("agent-chat-assistant-message")).toHaveTextContent(
      "最终回答",
    );
  });

  it("两段过程行被正文隔开时，各自成组，正文仍在原位", () => {
    renderList([
      tool("t1", { status: "completed", title: "第一步", content: "" }),
      tool("t2", { status: "completed", title: "第二步", content: "" }),
      assistantText("a1", "中间说明"),
      tool("t3", { status: "completed", title: "第三步", content: "" }),
      tool("t4", { status: "completed", title: "第四步", content: "" }),
    ]);

    const groups = screen.getAllByTestId("agent-chat-process-group");
    expect(groups).toHaveLength(2);
    expect(groups[0]).toHaveTextContent("2 个步骤");
    expect(groups[1]).toHaveTextContent("2 个步骤");
    const middle = screen.getByTestId("agent-chat-assistant-message");
    expect(middle).toHaveTextContent("中间说明");
    expect(
      groups[0]!.compareDocumentPosition(middle) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      middle.compareDocumentPosition(groups[1]!) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});

describe("P-225 过程组：已停止 / 文件行同样打断分组", () => {
  it("已停止行打断分组：两段过程行各自成组，已停止行留在原位", () => {
    renderList([
      tool("t1", { status: "completed", title: "第一步", content: "" }),
      tool("t2", { status: "completed", title: "第二步", content: "" }),
      cancelled("c1"),
      tool("t3", { status: "completed", title: "第三步", content: "" }),
      tool("t4", { status: "completed", title: "第四步", content: "" }),
    ]);

    const groups = screen.getAllByTestId("agent-chat-process-group");
    expect(groups).toHaveLength(2);
    expect(groups[0]).toHaveTextContent("2 个步骤");
    expect(groups[1]).toHaveTextContent("2 个步骤");

    const stopped = screen.getByTestId("agent-chat-cancelled");
    expect(stopped).toHaveTextContent("已停止");
    // 已停止行不属于任何过程组。
    expect(within(groups[0]!).queryByTestId("agent-chat-cancelled")).toBeNull();
    expect(within(groups[1]!).queryByTestId("agent-chat-cancelled")).toBeNull();
    expect(
      groups[0]!.compareDocumentPosition(stopped) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      stopped.compareDocumentPosition(groups[1]!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it("文件行打断分组：两段过程行各自成组，文件行留在原位", () => {
    renderList([
      tool("t1", { status: "completed", title: "第一步", content: "" }),
      tool("t2", { status: "completed", title: "第二步", content: "" }),
      fileAdded("f1", "C:\\dir\\报告.pdf"),
      tool("t3", { status: "completed", title: "第三步", content: "" }),
      tool("t4", { status: "completed", title: "第四步", content: "" }),
    ]);

    const groups = screen.getAllByTestId("agent-chat-process-group");
    expect(groups).toHaveLength(2);
    expect(groups[0]).toHaveTextContent("2 个步骤");
    expect(groups[1]).toHaveTextContent("2 个步骤");

    const fileRow = screen.getByTestId("agent-chat-file-added");
    expect(fileRow).toHaveTextContent("报告.pdf");
    // 文件行不属于任何过程组。
    expect(within(groups[0]!).queryByTestId("agent-chat-file-added")).toBeNull();
    expect(within(groups[1]!).queryByTestId("agent-chat-file-added")).toBeNull();
    expect(
      groups[0]!.compareDocumentPosition(fileRow) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      fileRow.compareDocumentPosition(groups[1]!) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});

describe("P-225 过程组：data-status 随步骤状态变化", () => {
  it("仍有进行中步骤时 data-status=running；全部完成后 data-status=done", () => {
    const firstStep = tool("t1", {
      status: "completed",
      title: "列出文件",
      content: "",
    });
    const secondStep = tool("t2", {
      status: "running",
      title: "读取文件",
      content: "",
    });
    const view = renderList([firstStep, secondStep]);

    expect(screen.getByTestId("agent-chat-process-group")).toHaveAttribute(
      "data-status",
      "running",
    );

    view.rerenderList([firstStep, { ...secondStep, toolStatus: "completed" }]);

    expect(screen.getByTestId("agent-chat-process-group")).toHaveAttribute(
      "data-status",
      "done",
    );
  });
});

describe("P-225 补牙（14 四刀缺口）", () => {
  it("有进行中步骤时，可见摘要行以「处理中：」开头（DOM 层，不只断纯函数）", () => {
    renderList([
      tool("t1", { status: "completed", title: "列出文件", content: "" }),
      tool("t2", { status: "running", title: "读取文件", content: "" }),
    ]);

    const group = screen.getByTestId("agent-chat-process-group");
    const trigger = within(group).getByRole("button");
    const visibleText = trigger.textContent?.trim() ?? "";

    // 删掉渲染层的 `PROCESS_GROUP_RUNNING_PREFIX` 后，这一行会以「2 个步骤」开头。
    expect(visibleText.startsWith("处理中：")).toBe(true);
    expect(visibleText).toContain("2 个步骤");
    expect(visibleText).toContain("进行中 1");
  });

  it("失败与进行中混合时 data-status=error，且行首仍是「处理中：」", () => {
    renderList([
      tool("t1", { status: "error", title: "读取文件", content: "" }),
      tool("t2", { status: "running", title: "生成预览", content: "" }),
    ]);

    const group = screen.getByTestId("agent-chat-process-group");
    const trigger = within(group).getByRole("button");
    const visibleText = trigger.textContent?.trim() ?? "";

    // 失败优先于进行中：把优先级改成 running 压过 error 后，这里会红。
    expect(group).toHaveAttribute("data-status", "error");
    expect(visibleText.startsWith("处理中：")).toBe(true);
    expect(visibleText).toContain("失败 1");
    expect(visibleText).toContain("进行中 1");
  });

  it("只有 1 条 tool_step 时保持原样，不套摘要", () => {
    renderList([
      tool("t1", {
        status: "completed",
        title: "列出文件",
        content: "a.txt",
      }),
      assistantText("a1", "最终回答"),
    ]);

    // 单条 tool_step 被套摘要后，这里会出现 agent-chat-process-group。
    expect(screen.queryByTestId("agent-chat-process-group")).toBeNull();
    expect(screen.getByTestId("agent-chat-tool-step")).toBeInTheDocument();
    expect(
      screen.getByTestId("agent-chat-assistant-message"),
    ).toHaveTextContent("最终回答");
  });
});
