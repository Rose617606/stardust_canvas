/** UX-11（2026-11-02）：聊天「补上下文与可预期性」的契约测试。
 *
 * 依据＝《整体 UI 与交互优化审计》（2026-10-30） §5.4：
 * - 空态给 2–3 条**真实可执行**示例（点击即填进输入框，能真发出去；不造假动作）；
 * - 本轮上下文（引用节点／附件／技能）都可移除；
 * - 模型清单当前项**明确勾选**，媒体类目补「用于本轮…调用」能力句。
 *
 * 画布那头用注入面 `canvasNodes` 喂进来（同 `AgentChatSidebar.mention.p320.test.tsx`）。
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { CanvasSocket } from "../canvas/canvasSocket";
import type { ModelCatalogClient } from "../modelCatalog/modelCatalogApi";
import { AgentChatSidebar } from "./AgentChatSidebar";
import type { CanvasChatNode } from "./canvasChatContext";
import { CHAT_FRAME_TYPES } from "./chatMessages";
import type { ChatWorkflowListClient } from "./useChatModels";

interface FakeSocket {
  isConnected: boolean;
  sent: Record<string, unknown>[];
  send(frame: unknown): boolean;
  subscribe(listener: (message: unknown) => void): () => void;
  subscribeConnection(listener: (connected: boolean) => void): () => void;
}

function createFakeSocket(): FakeSocket {
  const fake: FakeSocket = {
    isConnected: true,
    sent: [],
    send(frame: unknown): boolean {
      fake.sent.push(frame as Record<string, unknown>);
      return true;
    },
    subscribe: () => () => {},
    subscribeConnection: () => () => {},
  };
  return fake;
}

const CATALOG_BODY = {
  imageModels: [{ id: "banana-2", name: "General Image 2" }],
  videoModels: [{ id: "seedance/v1", name: "Seedance" }],
  audioModels: [{ id: "minimax/speech-1", name: "MiniMax Speech" }],
  textModels: [
    { id: "alpha/alpha_high", name: "Claude Opus 4.6" },
    { id: "gamma/gamma", name: "GPT 5.5" },
  ],
  defaultTextModelId: "alpha/alpha_high",
};

function createFakeCatalog(): ModelCatalogClient {
  const body = CATALOG_BODY as unknown as Awaited<
    ReturnType<ModelCatalogClient["catalog"]>
  >;
  return {
    catalog: () => Promise.resolve(body),
    catalogConfig: () => Promise.resolve(body),
    imageModels: () => Promise.resolve([]),
    videoModels: () => Promise.resolve([]),
    speechModels: () => Promise.resolve([]),
    mentionModels: () => Promise.resolve([]),
    concurrencyLimits: () => Promise.resolve({ items: [] }),
    concurrencyUsage: () => Promise.resolve({ items: [] }),
  };
}

function chatNode(
  overrides: Partial<CanvasChatNode> & { id: string },
): CanvasChatNode {
  return {
    type: "image",
    name: overrides.id,
    path: `assets/${overrides.id}.png`,
    selected: false,
    ...overrides,
  };
}

const SELECTED_IMAGE = chatNode({
  id: "i-1",
  type: "image",
  name: "封面",
  path: "images/a.png",
  assetId: "a-1",
  selected: true,
});
const SELECTED_TEXT = chatNode({
  id: "t-1",
  type: "text",
  name: "脚本",
  path: "texts/a.md",
  selected: true,
});
const SELECTED_VIDEO = chatNode({
  id: "v-1",
  type: "video",
  name: "片段",
  path: "videos/a.mp4",
  selected: true,
});

/** P-405：图片/视频组的数据源＝本地工作流清单；本文件验「当前项有勾选」，
 *  所以给齐四条（顺序由卡片表定）。 */
const WORKFLOW_CLIENT: ChatWorkflowListClient = {
  listWorkflows: () =>
    Promise.resolve([
      { workflowId: "flux3_klein_t2i", displayName: "文生图", mediaType: "image" },
      { workflowId: "qwen_image_edit", displayName: "图片编辑", mediaType: "image" },
      { workflowId: "h3_t2v", displayName: "文生视频", mediaType: "video" },
      { workflowId: "h3_r2v", displayName: "全能参考生视频", mediaType: "video" },
    ]),
};

function mountAndOpen(nodes: readonly CanvasChatNode[]): FakeSocket {
  const fake = createFakeSocket();
  render(
    <AgentChatSidebar
      socket={fake as unknown as CanvasSocket}
      canvasNodes={nodes}
      modelCatalogClient={createFakeCatalog()}
      workflowClient={WORKFLOW_CLIENT}
    />,
  );
  fireEvent.click(screen.getByTestId("canvas-chat-launcher"));
  return fake;
}

function textarea(): HTMLTextAreaElement {
  return screen.getByTestId("agent-chat-input") as HTMLTextAreaElement;
}

function suggestionTexts(): string[] {
  return screen
    .queryAllByTestId("agent-chat-suggestion")
    .map((node) => node.textContent ?? "");
}

function chipIds(): string[] {
  return screen
    .queryAllByTestId("agent-chat-context-chip")
    .map((chip) => chip.getAttribute("data-node-id") ?? "");
}

/** P-391 两条入口共用的断言段：移除 → 发送 → 排除集只对本轮生效（chip 回来）。
 *  Why 抽出来：按钮与 Enter 是同一功能的两条入口，**断什么必须同源**；
 *  两条测试的唯一区别只剩 `send()` 的动作。 */
function removeChipThenSendAndAssertRestored(fake: FakeSocket, send: () => void): void {
  expect(chipIds()).toEqual(["i-1"]);
  fireEvent.click(screen.getByRole("button", { name: "移除引用 封面" }));
  expect(chipIds()).toEqual([]);

  fireEvent.change(textarea(), { target: { value: "看看这个" } });
  send();

  expect(fake.sent).toHaveLength(1);
  expect(chipIds()).toEqual(["i-1"]);
}

afterEach(() => {
  cleanup();
});

describe("UX-11·A：空态真实示例", () => {
  it("空态给 2–3 条示例；点击即填进输入框（能真发出去）", () => {
    mountAndOpen([]);

    const suggestions = screen.getAllByTestId("agent-chat-suggestion");
    expect(suggestions.length).toBeGreaterThanOrEqual(2);
    expect(suggestions.length).toBeLessThanOrEqual(3);

    const first = suggestions[0]!;
    const text = first.textContent ?? "";
    fireEvent.click(first);
    expect(textarea().value).toBe(text);
  });

  it("示例必须真能发出：点完直接按发送即有帧", () => {
    const fake = mountAndOpen([]);
    const first = screen.getAllByTestId("agent-chat-suggestion")[0]!;
    const text = first.textContent ?? "";
    fireEvent.click(first);
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(fake.sent).toHaveLength(1);
    expect(fake.sent[0]).toMatchObject({
      type: CHAT_FRAME_TYPES.MESSAGE,
      content: text,
    });
  });

  it("有选中文本卡：示例出现「总结选中的文本」；没有选中时不出这条", () => {
    mountAndOpen([SELECTED_TEXT]);
    expect(suggestionTexts()).toContain("总结选中的文本");
    cleanup();

    mountAndOpen([]);
    expect(suggestionTexts()).not.toContain("总结选中的文本");
  });

  it("有选中图片卡：示例出现图片改写提示；没有图片选中时不出这条", () => {
    mountAndOpen([SELECTED_IMAGE]);
    expect(
      suggestionTexts().some((text) => text.includes("图片")),
    ).toBe(true);
    cleanup();

    mountAndOpen([]);
    expect(
      suggestionTexts().some((text) => text.includes("图片")),
    ).toBe(false);
  });

  it("★ H33：有选中视频卡 ⇒ 出现视频分镜示例；无视频时不出", () => {
    mountAndOpen([SELECTED_VIDEO]);
    expect(suggestionTexts()).toContain("根据这个视频写一条分镜提示词");
    cleanup();

    mountAndOpen([]);
    expect(suggestionTexts()).not.toContain("根据这个视频写一条分镜提示词");
  });

  it("★ H33：示例按 contextNodes（选中/提及）取，不按整张 nodeSource 取", () => {
    // 画布源里有一个未选中的视频；contextNodes 只含已选中的图片。
    // 若实现误用 nodeSource，会多出视频示例。
    mountAndOpen([SELECTED_IMAGE, { ...SELECTED_VIDEO, id: "v-unselected", selected: false }]);
    expect(suggestionTexts()).toContain("根据这张图片写一条改写提示词");
    expect(suggestionTexts()).not.toContain("根据这个视频写一条分镜提示词");
  });
});

describe("UX-11·B：本轮上下文可移除", () => {
  it("移除画布选中节点：chip 消失，发送帧不再带它", () => {
    const fake = mountAndOpen([SELECTED_IMAGE]);
    expect(chipIds()).toEqual(["i-1"]);

    fireEvent.click(screen.getByRole("button", { name: "移除引用 封面" }));
    expect(chipIds()).toEqual([]);

    fireEvent.change(textarea(), { target: { value: "看看这个" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(fake.sent).toHaveLength(1);
    expect(fake.sent[0]!.canvas_node_attachments ?? []).toEqual([]);
  });

  it("★ P-391：按钮发送后排除集清空——移除过的引用重新回来（只对本轮生效）", () => {
    const fake = mountAndOpen([SELECTED_IMAGE]);
    removeChipThenSendAndAssertRestored(fake, () => {
      fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    });
  });

  it("★ P-391：Enter 发送后排除集清空——与按钮路径共用同一段断言", () => {
    const fake = mountAndOpen([SELECTED_IMAGE]);
    removeChipThenSendAndAssertRestored(fake, () => {
      fireEvent.keyDown(textarea(), { key: "Enter" });
    });
  });

  it("移除正文 @ 引用的节点：chip 消失且正文标记一并删掉", () => {
    mountAndOpen([SELECTED_TEXT]);
    fireEvent.change(textarea(), { target: { value: "看 @[texts/a.md] 这段" } });
    expect(chipIds()).toContain("t-1");

    fireEvent.click(screen.getByRole("button", { name: "移除引用 脚本" }));

    expect(chipIds()).not.toContain("t-1");
    expect(textarea().value).not.toContain("@[texts/a.md]");
    expect(textarea().value).toContain("看");
  });

  it("chip 自身仍只读（移除钮是兄弟节点，不长在 chip 里）", () => {
    mountAndOpen([SELECTED_IMAGE]);
    for (const chip of screen.getAllByTestId("agent-chat-context-chip")) {
      expect(chip.querySelectorAll("button, input, textarea, select")).toHaveLength(0);
    }
    expect(
      screen.getByRole("button", { name: "移除引用 封面" }),
    ).toBeTruthy();
  });
});

describe("UX-11·C：模型选择可预期", () => {
  it("当前模型行有可见勾选标记，非当前行没有", async () => {
    mountAndOpen([]);
    const trigger = await screen.findByTestId("agent-chat-model-trigger");
    fireEvent.click(trigger);
    // 媒体类目缺省选第一项 ⇒ 切到图片页签后必有一行是 current。
    fireEvent.click(screen.getByTestId("agent-chat-model-tab-image"));

    const options = screen.getAllByTestId("agent-chat-model-option");
    const current = options.filter(
      (option) => option.getAttribute("data-current") === "true",
    );
    expect(current).toHaveLength(1);
    expect(
      current[0]!.querySelector('[data-testid="agent-chat-model-check"]'),
    ).not.toBeNull();

    for (const option of options.filter((item) => item !== current[0])) {
      expect(
        option.querySelector('[data-testid="agent-chat-model-check"]'),
      ).toBeNull();
    }
  });

  it("类目能力句：语言＝对话回复，图片＝图片生成调用", async () => {
    mountAndOpen([]);
    const trigger = await screen.findByTestId("agent-chat-model-trigger");
    fireEvent.click(trigger);

    expect(screen.getByTestId("agent-chat-model-capability")).toHaveTextContent(
      "用于本轮对话回复",
    );

    fireEvent.click(screen.getByTestId("agent-chat-model-tab-image"));
    expect(screen.getByTestId("agent-chat-model-capability")).toHaveTextContent(
      "用于本轮图片生成调用",
    );
  });
});
