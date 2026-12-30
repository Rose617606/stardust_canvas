/** P-320：聊天窗的画布节点引用面。
 *
 * 形态（派单）：
 * - **A** 画布选中节点＝默认引用；
 * - **B** 输入框 `@` 唤起节点选择器（cmdk 壳），选中后按标记文本 `@[<path>]`
 *   精确追加（`serializeMentionToken`）；
 * - 汇成同一个 `context.nodes`（id 去重、顺序稳定），**发送时拍快照**。
 *
 * 画布那头用注入面 `canvasNodes` 喂进来——真实路径是 React Flow store
 * （`CanvasFlowNodesBridge`），这里不重复起 React Flow，只测本件的行为。
 */

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { afterEach, describe, expect, it } from "vitest";

import type { CanvasSocket } from "../canvas/canvasSocket";
import { AgentChatSidebar } from "./AgentChatSidebar";
import type { CanvasChatNode } from "./canvasChatContext";
import { CHAT_FRAME_TYPES } from "./chatMessages";
import type { ChatWorkflowListClient } from "./useChatModels";

/** P-405：图片/视频组会拉本地工作流清单——单测喂空清单，别让 jsdom 去拨真网关。
 *  本文件不验模型选择，空清单即可。 */
const EMPTY_WORKFLOW_CLIENT: ChatWorkflowListClient = {
  listWorkflows: () => Promise.resolve([]),
};

interface FakeCanvasSocket {
  isConnected: boolean;
  sent: Record<string, unknown>[];
  send(frame: unknown): boolean;
  subscribe(listener: (message: unknown) => void): () => void;
  subscribeConnection(listener: (connected: boolean) => void): () => void;
}

function createFakeSocket(): FakeCanvasSocket {
  const fake: FakeCanvasSocket = {
    isConnected: true,
    sent: [],
    send(frame: unknown): boolean {
      fake.sent.push(frame as Record<string, unknown>);
      return true;
    },
    subscribe() {
      return () => {};
    },
    subscribeConnection() {
      return () => {};
    },
  };
  return fake;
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
  id: "n-1",
  type: "image",
  name: "封面",
  path: "images/a.png",
  assetId: "a-1",
  selected: true,
});
const TEXT_NODE = chatNode({
  id: "n-2",
  type: "text",
  name: "脚本",
  path: "texts/b.md",
  selected: false,
});
/** 没有 path 的节点（帧组/懒建空卡）：不可引用，不进 chips、不进帧。 */
const GROUP_NODE = chatNode({
  id: "n-3",
  type: "group",
  name: "组",
  path: undefined,
  selected: true,
});

function mountAndOpen(nodes: readonly CanvasChatNode[]): FakeCanvasSocket {
  const fake = createFakeSocket();
  render(
    <AgentChatSidebar
      socket={fake as unknown as CanvasSocket}
      canvasNodes={nodes}
      workflowClient={EMPTY_WORKFLOW_CLIENT}
    />,
  );
  fireEvent.click(screen.getByTestId("canvas-chat-launcher"));
  return fake;
}

function textarea(): HTMLTextAreaElement {
  return screen.getByTestId("agent-chat-input") as HTMLTextAreaElement;
}

function chipIds(): string[] {
  return screen
    .queryAllByTestId("agent-chat-context-chip")
    .map((chip) => chip.getAttribute("data-node-id") ?? "");
}

afterEach(() => {
  cleanup();
});

// jsdom 垫片：它没实现 `scrollIntoView`，而 cmdk 在选中行变化时会调它。
// 这是**环境缺失**（同 `search/CanvasSearchDialog.test.tsx` 的同一处垫片），不是被测对象的替身。
Element.prototype.scrollIntoView = () => {};

describe("P-320·A：画布选中节点＝默认引用", () => {
  it("打开面板即显示引用 chips；没 path 的选中节点不出现", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE, GROUP_NODE]);

    expect(screen.getByTestId("agent-chat-context-chips")).toBeTruthy();
    expect(chipIds()).toEqual(["n-1"]);
    // chips 只读：画布选中态与正文 @ 标记分别承担增删，chip 自身不许长出编辑控件。
    for (const chip of screen.getAllByTestId("agent-chat-context-chip")) {
      expect(chip.tagName).toBe("SPAN");
      expect(chip.querySelectorAll("button, input, textarea, select")).toHaveLength(0);
    }
  });

  it("画布选中态变化（注入面换一份）⇒ chips 跟着换", () => {
    const fake = createFakeSocket();
    const view = render(
      <AgentChatSidebar
        socket={fake as unknown as CanvasSocket}
        canvasNodes={[SELECTED_IMAGE]}
        workflowClient={EMPTY_WORKFLOW_CLIENT}
      />,
    );
    fireEvent.click(screen.getByTestId("canvas-chat-launcher"));
    expect(chipIds()).toEqual(["n-1"]);

    view.rerender(
      <AgentChatSidebar
        socket={fake as unknown as CanvasSocket}
        canvasNodes={[{ ...SELECTED_IMAGE, selected: false, }, { ...TEXT_NODE, selected: true }]}
        workflowClient={EMPTY_WORKFLOW_CLIENT}
      />,
    );
    expect(chipIds()).toEqual(["n-2"]);
  });

  it("发送帧带的就是选中集（形状 {id,type,name,assetId,path}）", () => {
    const fake = mountAndOpen([SELECTED_IMAGE, GROUP_NODE]);

    fireEvent.change(textarea(), { target: { value: "看看这个" } });
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(fake.sent).toHaveLength(1);
    expect(fake.sent[0]).toMatchObject({
      type: CHAT_FRAME_TYPES.MESSAGE,
      content: "看看这个",
      canvas_node_attachments: [
        {
          id: "n-1",
          type: "image",
          name: "封面",
          assetId: "a-1",
          path: "images/a.png",
        },
      ],
    });
  });
});

describe("P-320·B：输入框 `@` 唤起节点选择器", () => {
  it("打 `@` 就开选择器并列出可引用节点（按画布顺序）", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE, GROUP_NODE]);

    fireEvent.change(textarea(), { target: { value: "看 @" } });

    expect(screen.getByTestId("agent-chat-mention-picker")).toBeTruthy();
    expect(
      screen
        .getAllByTestId("agent-chat-mention-item")
        .map((item) => item.getAttribute("data-node-id")),
    ).toEqual(["n-1", "n-2"]);
  });

  it("选择器锚在输入区：与 textarea 同容器，贴输入框上沿", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "看 @" } });
    const picker = screen.getByTestId("agent-chat-mention-picker");
    const input = textarea();

    // 结构性锚定（jsdom 不做布局）：输入框住在 composer 床（`agent-chat-composer`）里，
    // 床与选择器同属那个 relative 容器；选择器用 bottom-full 贴住床的上沿（=输入区上沿）。
    expect(picker.parentElement).toBe(input.parentElement?.parentElement);
    expect(picker.parentElement?.className).toContain("relative");
    expect(picker.className).toContain("bottom-full");
    // 浮层投影只认本仓唯一浮层档（MASTER §四）；`inset-x-0` 保证与输入框同宽、不横向溢出。
    expect(picker.className).toContain("shadow-pop");
    expect(picker.className).not.toContain("shadow-md");
    expect(picker.className).toContain("inset-x-0");
  });

  it("query 按名字过滤（`name.includes(query)`）", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "看 @脚" } });

    const items = screen.getAllByTestId("agent-chat-mention-item");
    expect(items).toHaveLength(1);
    expect(items[0]!.textContent).toContain("脚本");
  });

  it("点一条 ⇒ 触发段换成 `@[path] `（标记文本形态），并进 chips", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "看 @脚" } });
    fireEvent.click(screen.getAllByTestId("agent-chat-mention-item")[0]!);

    expect(textarea().value).toBe("看 @[texts/b.md] ");
    expect(screen.queryByTestId("agent-chat-mention-picker")).toBeNull();
    expect(chipIds()).toEqual(["n-1", "n-2"]);
  });

  it("键盘 ↑↓ + Enter 也能选（焦点留在输入框）", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "@" } });
    fireEvent.keyDown(textarea(), { key: "ArrowDown" });
    // 选中行真的挪到第二条（cmdk 的 data-selected 是它自己的选中语义）
    expect(
      screen
        .getAllByTestId("agent-chat-mention-item")
        .map((item) => item.getAttribute("data-selected")),
    ).toEqual(["false", "true"]);
    fireEvent.keyDown(textarea(), { key: "Enter" });

    expect(textarea().value).toBe("@[texts/b.md] ");
  });

  it("Esc 关选择器；正文里的 `@` 不动", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "看 @" } });
    fireEvent.keyDown(textarea(), { key: "Escape" });

    expect(screen.queryByTestId("agent-chat-mention-picker")).toBeNull();
    expect(textarea().value).toBe("看 @");
  });

  it("没有找到 ⇒ 空态文案，回车不发消息", () => {
    const fake = mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "@不存在" } });
    const empty = screen.getByTestId("agent-chat-mention-empty");
    // 整句钉死：打回过的「没有匹配“x”的节点」两个“节点”打结，不许回流。
    expect(empty.textContent).toBe("没有找到“不存在”");
    // 空态是读屏可播报的状态（不是一条静默的装饰文字）。
    expect(empty.getAttribute("role")).toBe("status");

    fireEvent.keyDown(textarea(), { key: "Enter" });
    expect(fake.sent).toHaveLength(0);
  });

  it("画布上没有可引用节点 ⇒ 空态说“还没有”，别说成“没有匹配”", () => {
    mountAndOpen([]);

    fireEvent.change(textarea(), { target: { value: "@" } });

    expect(screen.getByTestId("agent-chat-mention-empty").textContent).toBe(
      "画布上还没有可引用的节点",
    );
  });

  it("Tab 或失焦关闭选择器，正文里的 `@` 不动", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "看 @" } });
    fireEvent.keyDown(textarea(), { key: "Tab" });
    expect(screen.queryByTestId("agent-chat-mention-picker")).toBeNull();
    expect(textarea().value).toBe("看 @");

    fireEvent.change(textarea(), { target: { value: "看 @脚" } });
    expect(screen.getByTestId("agent-chat-mention-picker")).toBeTruthy();
    fireEvent.blur(textarea());
    expect(screen.queryByTestId("agent-chat-mention-picker")).toBeNull();
    expect(textarea().value).toBe("看 @脚");
  });

  it("候选行 44px、左右边框同宽（换选不位移）", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "@" } });

    for (const item of screen.getAllByTestId("agent-chat-mention-item")) {
      expect(item.className).toContain("h-11");
      expect(item.className).toContain("box-border");
      expect(item.className).toContain("border-l-2");
      // 未选中时也占住同宽边框 ⇒ 选中态只换颜色，不改盒子尺寸。
      expect(item.className).toContain("border-l-transparent");
    }
  });
});

describe("P-320·可达（返工：combobox 语义与中文类型尾注）", () => {
  it("展开时 textarea 接成 combobox，listbox 有中文名，activedescendant 跟着 ↑↓ 走", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "@" } });

    expect(textarea().getAttribute("role")).toBe("combobox");
    expect(textarea().getAttribute("aria-expanded")).toBe("true");
    expect(textarea().getAttribute("aria-autocomplete")).toBe("list");

    const listbox = screen.getByRole("listbox");
    expect(listbox.getAttribute("aria-label")).toBe("画布节点候选");
    expect(textarea().getAttribute("aria-controls")).toBe(listbox.id);

    // 候选本身必须是 option，且 id 与 DOM 行一一对应；只断 testid 不够。
    const options = screen.getAllByRole("option");
    const rows = screen.getAllByTestId("agent-chat-mention-item");
    expect(options).toHaveLength(rows.length);
    expect(options.map((option) => option.getAttribute("id"))).toEqual(
      rows.map((row) => row.getAttribute("id")),
    );

    const activeOf = (): string | null =>
      screen
        .getAllByTestId("agent-chat-mention-item")
        .find((item) => item.getAttribute("aria-selected") === "true")
        ?.getAttribute("id") ?? null;
    expect(textarea().getAttribute("aria-activedescendant")).toBe(activeOf());

    fireEvent.keyDown(textarea(), { key: "ArrowDown" });
    expect(textarea().getAttribute("aria-activedescendant")).toBe(activeOf());
  });

  it("类型尾注说人话：候选行与 chips 用中文标签，不露内部枚举", () => {
    mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    const chip = screen.getAllByTestId("agent-chat-context-chip")[0]!;
    expect(chip.textContent).toContain("图片");
    expect(chip.textContent).not.toContain("image");

    fireEvent.change(textarea(), { target: { value: "@" } });
    const itemTexts = screen
      .getAllByTestId("agent-chat-mention-item")
      .map((item) => item.textContent ?? "");
    expect(itemTexts[0]).toContain("图片");
    expect(itemTexts[1]).toContain("文本");
    expect(itemTexts.join(" ")).not.toContain("image");
  });

  it("引用行是带名字的分组（role=group），计数会礼貌播报", () => {
    mountAndOpen([SELECTED_IMAGE]);

    const group = screen.getByTestId("agent-chat-context-chips");
    expect(group.getAttribute("role")).toBe("group");
    expect(group.textContent).toContain("引用 1 个节点");
    expect(group.querySelector("[aria-live='polite']")).toBeTruthy();
  });

  it("输入框用 border-box 钉住宽度（content-box 会撑出 378 面板）", () => {
    mountAndOpen([SELECTED_IMAGE]);

    // 本仓跳过 preflight ⇒ textarea 默认 content-box；w-full 的 329 只是内容宽，
    // 再加 px-3(24) 与边框(2) 会变成 355，真机上把面板撑出 2px 横向滚动。
    // jsdom 不做布局，这里钉住类名契约；真实宽度由 Playwright 走查读 329/377。
    expect(textarea().className).toContain("box-border");
    expect(textarea().className).toContain("max-w-full");
  });
});

describe("P-320·合并与快照：一个 context.nodes", () => {
  it("选中与 `@` 指到同一个节点 ⇒ 帧里只有一条（id 去重）", () => {
    const fake = mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "@封面" } });
    fireEvent.click(screen.getAllByTestId("agent-chat-mention-item")[0]!);
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    expect(chipIds()).toEqual(["n-1"]);
    const attachments = fake.sent[0]!.canvas_node_attachments as unknown[];
    expect(attachments).toHaveLength(1);
  });

  it("顺序稳定：选中在前、`@` 追加在后", () => {
    const fake = mountAndOpen([SELECTED_IMAGE, TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "@脚本" } });
    fireEvent.click(screen.getAllByTestId("agent-chat-mention-item")[0]!);
    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));

    const attachments = fake.sent[0]!.canvas_node_attachments as {
      id: string;
    }[];
    expect(attachments.map((entry) => entry.id)).toEqual(["n-1", "n-2"]);
  });

  it("只有引用、正文为空 ⇒ 发送钮可用，帧 content 为空串", () => {
    const fake = mountAndOpen([SELECTED_IMAGE]);

    const sendButton = screen.getByRole("button", {
      name: "发送消息",
    }) as HTMLButtonElement;
    expect(sendButton.disabled).toBe(false);

    fireEvent.click(sendButton);

    expect(fake.sent[0]).toMatchObject({ content: "" });
    expect(
      (fake.sent[0]!.canvas_node_attachments as unknown[]).length,
    ).toBe(1);
  });

  it("删掉正文里的标记 ⇒ 该引用从 chips 与帧里消失（发的是当前快照）", () => {
    const fake = mountAndOpen([TEXT_NODE]);

    fireEvent.change(textarea(), { target: { value: "@脚本" } });
    fireEvent.click(screen.getAllByTestId("agent-chat-mention-item")[0]!);
    expect(chipIds()).toEqual(["n-2"]);

    fireEvent.change(textarea(), { target: { value: "不留标记" } });
    expect(screen.queryByTestId("agent-chat-context-chips")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
    expect(fake.sent[0]).not.toHaveProperty("canvas_node_attachments");
  });
});

describe("P-320·真实画布路径：从 React Flow store 读选中节点", () => {
  it("挂在 provider 里 ⇒ store 里的选中节点成为默认引用（桥与 DOM 闸一起验）", async () => {
    const fake = createFakeSocket();
    render(
      <ReactFlowProvider>
        <ReactFlow
          nodes={[
            {
              id: "rf-1",
              type: "default",
              position: { x: 0, y: 0 },
              data: { name: "封面", path: "images/rf.png" },
              selected: true,
            },
            {
              id: "rf-2",
              type: "default",
              position: { x: 200, y: 0 },
              data: { name: "没选中", path: "images/no.png" },
              selected: false,
            },
          ]}
          edges={[]}
          // React Flow 在 jsdom 里量不到尺寸，放大一点省掉一堆 0×0 告警。
          style={{ width: 800, height: 600 }}
        />
        <AgentChatSidebar
          socket={fake as unknown as CanvasSocket}
          workflowClient={EMPTY_WORKFLOW_CLIENT}
        />
      </ReactFlowProvider>,
    );
    fireEvent.click(screen.getByTestId("canvas-chat-launcher"));

    // 桥是"画布根节点出现后"才挂的 ⇒ 等一轮 effect。
    await waitFor(() => expect(chipIds()).toEqual(["rf-1"]));
  });
});

describe("P-320·引用计数（2c 补口径：UI 显示「引用 N 个节点」）", () => {
  it("有 N、N 随节点数变；0 个节点不渲染这一行", () => {
    const fake = createFakeSocket();
    const view = render(
      <AgentChatSidebar
        socket={fake as unknown as CanvasSocket}
        canvasNodes={[]}
        workflowClient={EMPTY_WORKFLOW_CLIENT}
      />,
    );
    fireEvent.click(screen.getByTestId("canvas-chat-launcher"));
    expect(screen.queryByTestId("agent-chat-context-chips")).toBeNull();

    view.rerender(
      <AgentChatSidebar
        socket={fake as unknown as CanvasSocket}
        canvasNodes={[SELECTED_IMAGE]}
        workflowClient={EMPTY_WORKFLOW_CLIENT}
      />,
    );
    expect(
      screen.getByTestId("agent-chat-context-chips").textContent,
    ).toContain("引用 1 个节点");
    expect(screen.getAllByTestId("agent-chat-context-chip")).toHaveLength(1);

    view.rerender(
      <AgentChatSidebar
        socket={fake as unknown as CanvasSocket}
        canvasNodes={[SELECTED_IMAGE, { ...TEXT_NODE, selected: true }]}
        workflowClient={EMPTY_WORKFLOW_CLIENT}
      />,
    );
    expect(
      screen.getByTestId("agent-chat-context-chips").textContent,
    ).toContain("引用 2 个节点");
    expect(screen.getAllByTestId("agent-chat-context-chip")).toHaveLength(2);
  });
});

describe("P-308 挂载：技能入口在聊天窗里（另一单的件，本单只补入口）", () => {
  it("面板打开后「技能」入口钮在输入区（组件本体不改）", () => {
    mountAndOpen([SELECTED_IMAGE]);

    const entry = screen.getByTestId("skill-picker");
    expect(entry.tagName).toBe("BUTTON");
    // 2026-10-30 起入口是 composer 工具条同族的**纯图标钮**，词统一用英文 Skill：
    // 可见文字没有，名字走无障碍名（读屏与悬停提示都是「Skill」）。
    expect(entry).toHaveAccessibleName("Skill");
    expect(entry).toHaveAttribute("title", "Skill");
  });
});
