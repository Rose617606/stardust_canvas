/** P-225 第二刀（红测）：一次回复里的过程行收成**一行摘要**，不是逐条铺满。
 *
 * 用户原话（2026-10-24）：「agent的中间步骤不要显示了，太占对话框了」。
 * 第一刀（`processCollapse.p225.test.tsx`）解决了“每条自身默认折叠”，但每条仍各占
 * 一行；本刀把**连续的过程行**（thinking / tool_step）收成一组，只有用户点开才逐条显示。
 *
 * 本件只验纯逻辑：分组、计数、摘要文案。渲染面在 `processGroup.p225.test.tsx`。
 */

import { describe, expect, it } from "vitest";

import { createChatMessage, type ChatMessage } from "./chatMessages";
import {
  buildChatRows,
  summarizeProcessGroup,
  PROCESS_GROUP_ALL_DONE_TEXT,
} from "./chatProcessGroups";

function thinking(id: string, streaming: boolean): ChatMessage {
  return {
    ...createChatMessage({
      role: "assistant",
      type: "thinking",
      content: `reasoning-${id}`,
      streaming,
    }),
    id,
  };
}

function tool(
  id: string,
  status: string,
  title = `tool-${id}`,
): ChatMessage {
  return {
    ...createChatMessage({
      role: "assistant",
      type: "tool_step",
      content: `detail-${id}`,
      title,
      toolStatus: status,
    }),
    id,
  };
}

function assistantText(id: string, content: string): ChatMessage {
  return {
    ...createChatMessage({
      role: "assistant",
      type: "text",
      content,
    }),
    id,
  };
}

function userText(id: string, content: string): ChatMessage {
  return {
    ...createChatMessage({
      role: "user",
      type: "text",
      content,
    }),
    id,
  };
}

describe("P-225 分组：连续过程行收成一组", () => {
  it("3 个连续过程行 → 1 组；最终回答单独一行", () => {
    const messages = [
      userText("u1", "你好"),
      thinking("r1", false),
      tool("t1", "completed"),
      tool("t2", "error"),
      assistantText("a1", "最终回答"),
    ];

    const rows = buildChatRows(messages);

    expect(rows.map((row) => row.kind)).toEqual([
      "message",
      "process-group",
      "message",
    ]);
    const group = rows[1];
    if (group?.kind !== "process-group") throw new Error("第二行应为过程组");
    expect(group.messages.map((message) => message.id)).toEqual(["r1", "t1", "t2"]);
    const finalRow = rows[2];
    if (finalRow?.kind !== "message") throw new Error("第三行应为最终回答");
    expect(finalRow.message.id).toBe("a1");
  });

  it("只有 1 条过程行不套摘要：它本身已经是一行", () => {
    const rows = buildChatRows([
      userText("u1", "你好"),
      thinking("r1", false),
      assistantText("a1", "最终回答"),
    ]);

    expect(rows.map((row) => row.kind)).toEqual([
      "message",
      "message",
      "message",
    ]);
  });

  it("正文打断分组：两段过程行各自成组", () => {
    const rows = buildChatRows([
      thinking("r1", false),
      tool("t1", "completed"),
      assistantText("a1", "中间说明"),
      tool("t2", "completed"),
      tool("t3", "completed"),
    ]);

    expect(rows.map((row) => row.kind)).toEqual([
      "process-group",
      "message",
      "process-group",
    ]);
  });

  it("错误/已停止等非过程行不被吞进过程组", () => {
    const errorMessage = createChatMessage({
      role: "assistant",
      type: "error",
      content: "失败",
      error: {
        error_code: "E_TEST",
        user_message: "失败",
        retryable: false,
      },
    });
    const rows = buildChatRows([
      thinking("r1", false),
      tool("t1", "completed"),
      errorMessage,
    ]);

    expect(rows.map((row) => row.kind)).toEqual(["process-group", "message"]);
    const lastRow = rows[1];
    if (lastRow?.kind !== "message") throw new Error("错误行应保留");
    expect(lastRow.message.type).toBe("error");
  });
});

describe("P-225 摘要：计数与失败可见", () => {
  it("完成/失败/进行中各计一次，文案含失败数", () => {
    const summary = summarizeProcessGroup([
      tool("t1", "completed"),
      tool("t2", "error"),
      tool("t3", "running"),
    ]);

    expect(summary.total).toBe(3);
    expect(summary.completed).toBe(1);
    expect(summary.failed).toBe(1);
    expect(summary.running).toBe(1);
    expect(summary.label).toBe(
      "处理中：3 个步骤（已完成 1，失败 1，进行中 1）",
    );
    expect(
      summary.detailParts.find((part) => part.tone === "danger")?.text,
    ).toBe("失败 1");
  });

  it("全部完成时不报数字，直接说全部完成", () => {
    const summary = summarizeProcessGroup([
      tool("t1", "completed"),
      thinking("r1", false),
      tool("t2", "completed"),
    ]);

    expect(summary.failed).toBe(0);
    expect(summary.running).toBe(0);
    expect(summary.label).toBe(`3 个步骤（${PROCESS_GROUP_ALL_DONE_TEXT}）`);
    expect(summary.detailParts.map((part) => part.text)).toEqual([
      PROCESS_GROUP_ALL_DONE_TEXT,
    ]);
  });

  it("流式中的思考算进行中；收口后算完成", () => {
    expect(summarizeProcessGroup([thinking("r1", true)]).running).toBe(1);
    expect(summarizeProcessGroup([thinking("r1", false)]).completed).toBe(1);
  });

  it("工具只有 error 算失败；未知状态不冒充失败", () => {
    expect(summarizeProcessGroup([tool("t1", "error")]).failed).toBe(1);
    expect(summarizeProcessGroup([tool("t1", "some-new-status")]).failed).toBe(0);
  });
});
