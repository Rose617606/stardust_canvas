import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { TextNode } from "./TextNode";
import { MediaNode } from "./MediaNode";
import { TableNode } from "./TableNode";
import { GroupNode } from "./GroupNode";
import { StickerNode } from "./StickerNode";
import { registerDefaultNodes } from "./registerDefaultNodes";
import { NodeRegistry } from "../canvas/NodeRegistry";
import { TextContentClientProvider, type TextContentClient } from "../editor/textContentApi";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function nodeProps(overrides: Partial<CanvasFlowNode>): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "n1",
    type: overrides.type ?? "text",
    data: overrides.data ?? {},
    selected: false,
    position: { x: 0, y: 0 },
    positions: overrides.positions ?? { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

// Handle 组件要求 ReactFlowProvider 祖先——这是库的挂载环境，不是被测对象
// （被测的是节点组件与注册表本身，照走真代码）。
function renderNode(element: React.ReactElement): void {
  render(<ReactFlowProvider>{element}</ReactFlowProvider>);
}

// 文本节点的渲染走**真注册表**取组件（夹具不自己 register 被测物），
// 注入的只是假的传输面（`TextContentClient`，等价于渲染端的 `httpClient`）。
function renderRegisteredTextNode(
  client: TextContentClient,
  overrides: Partial<CanvasFlowNode>,
): void {
  const registry = registerDefaultNodes(new NodeRegistry());
  const Registered = registry.getNodeComponent("text");
  if (!Registered) throw new Error("registry.getNodeComponent('text') 返回空——注册表没装上");
  const TextNodeComponent = Registered as React.ComponentType<NodeProps<CanvasFlowNode>>;
  render(
    <ReactFlowProvider>
      <TextContentClientProvider value={client}>
        <TextNodeComponent {...nodeProps(overrides)} />
      </TextContentClientProvider>
    </ReactFlowProvider>,
  );
}

async function flushAsync(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

describe("TextNode", () => {
  // ★ 这一组在"CodeMirror 编辑器"那一包里改过口径：**卡片预览的是文件的正文**，
  // 不是 `prompt → description → path` 那串兜底。改的依据是实读证据——
  // `TextPreview` 吃的是 `loadTextContent(textPath)` 读回来的 markdown
  // （实读），`prompt` 只在 T2T 弹层里当种子用。
  // 编辑器的进入/退出与落盘另有一组测试：`TextNode.editor.test.tsx`。

  it("渲染 name 与**盘上正文**的预览", async () => {
    const client: TextContentClient = {
      loadTextContent: vi.fn(async () => "这是正文的第一句。"),
      saveTextContent: vi.fn(async () => {}),
    };
    renderRegisteredTextNode(client, {
      data: { name: "一篇文本", path: "text/a.md", prompt: "这段 prompt 不该出现在卡片上" },
    });
    await flushAsync();

    expect(screen.getByText("一篇文本")).toBeInTheDocument();
    expect(screen.getByText("这是正文的第一句。")).toBeInTheDocument();
    expect(screen.queryByText("这段 prompt 不该出现在卡片上")).toBeNull();
  });

  it("正文为空时进空态引导（不再是干巴巴的节点名兜底，卡片不空白）", async () => {
    const client: TextContentClient = {
      loadTextContent: vi.fn(async () => ""),
      saveTextContent: vi.fn(async () => {}),
    };
    renderRegisteredTextNode(client, { data: { name: "无正文", path: "text/b.md" } });
    await flushAsync();

    // P-268（2026-10-27）改钉：空态由 `TextNodeQuickActions` 承担，
    // 不是把节点名当正文画在预览里。引导块与「自己编写内容」必须有落点。
    const body = screen.getByTestId("canvas-text-node-body");
    expect(body.textContent).toContain("试试：");
    expect(screen.getByRole("button", { name: /自己编写内容/ })).toBeInTheDocument();
  });
});

// ⚠️ `MediaNode` 的用例**已搬到 `MediaNode.test.tsx`**（本文件原来那两条钉的是
// "占位卡不发请求"——占位卡已换成真卡片，那两条断言成了假话，随实现一起换掉）。
// 搬出去而不是就地改：本文件另外三块（TextNode / GroupNode / registry）不是本包的，
// 少动一行就少一处与并行的前端包抢同一段的机会。

describe("GroupNode", () => {
  it("渲染组标签 label", () => {
    renderNode(<GroupNode {...nodeProps({ id: "g1", type: "group", data: { label: "一组" } })} />);
    expect(screen.getByText("一组")).toBeInTheDocument();
  });

  it("没有 label 时显示兜底文案（不空白）", () => {
    renderNode(<GroupNode {...nodeProps({ id: "g1", type: "group", data: {} })} />);
    expect(screen.getByText("分组")).toBeInTheDocument();
  });
});

describe("registerDefaultNodes（NodeRegistry 的默认注册）", () => {
  it("text / media 系 / placeholder / group / table / sticker 全部注册进 registry", () => {
    const registry = new NodeRegistry();
    registerDefaultNodes(registry);

    const componentMap = registry.getNodeComponentMap();
    expect(componentMap).toHaveProperty("text");
    expect(componentMap).toHaveProperty("image");
    expect(componentMap).toHaveProperty("video");
    expect(componentMap).toHaveProperty("audio");
    expect(componentMap).toHaveProperty("file");
    expect(componentMap).toHaveProperty("placeholder");
    expect(componentMap).toHaveProperty("group");
    // ⚑ 2026-10-17 用户拍板「贴纸（sticker）写了为何前端不暴露出来 暴露出来 注册吧」。
    expect(componentMap).toHaveProperty("table");
    expect(componentMap).toHaveProperty("sticker");
  });

  it("★ placeholder 注册到 MediaNode（补位轮改钉）；table 注册到自己的卡（A7 改钉）；sticker 注册到 StickerNode（2026-10-17 改钉）", () => {
    const registry = new NodeRegistry();
    registerDefaultNodes(registry);

    // ⚑ 订正（2026-10-10 夜班 B4 补位包，真机实锤）：这条先前钉的是 **`placeholder` 不注册**
    //（"画布回落到 React Flow 默认节点"）——**钉错了**：失败/在途态就住在 `type="placeholder"`
    // 的卡上（`placeholder_lifecycle.add_placeholder` 建卡／`fail_placeholder` 翻错；
    // `placeholder_batch.create_placeholder:151`），不注册＝这些卡在真机上渲染成**空白默认框**
    //（复核 §⑥ 实锤：`9e3c45a5` → `react-flow__node-default`、`media-node-face-failed` 零个）。
    // 按新证据改钉（不是把红刷绿——错的是这条钉子本身）：
    expect(registry.getNodeComponent("placeholder")).toBe(MediaNode);
    // ⚑ 再订正（2026-10-11 夜班 A7，取证 《2026-10-10 夜班 A7 取证》（内部记录） §③）：
    // 这条先前钉的是 **`table` 不注册**（"回落 React Flow 默认框"）——**钉的是当时的事实**，
    // 但简报点名"table 的将来就是现在"：本包落了 `TableNode.tsx`（对应 `TableNodeInner`
    //）并注册。**改钉不是把红刷绿**：变的是决定，不是断言写法。
    expect(registry.getNodeComponent("table")).toBe(TableNode);
    // ⚑ 再订正（2026-10-17）：这条先前钉的是 ~~`sticker` 不注册~~（`expect(...)
    // .not.toHaveProperty("sticker")`）——**钉的是当时的事实**（类型在模型里，但本仓既
    // 没有产出方、也没有组件）。用户 2026-10-17 拍板「注册吧」：本包落了 `StickerNode.tsx`
    //（对应 `StickerNode`）并注册。**改钉不是把红刷绿**：变的是决定。
    // ★ 注册 ≠ 能新建：`POST /api/canvas/add-node` 强制要 `assetId`，而 sticker 永远没有
    // assetId（`src/canvas/constants.py:69` 逐字「table / placeholder / group / sticker
    // 永远没有 assetId」）⇒ 只有画布 JSON 里本来就有的贴纸会上屏，UI 里造不出新贴纸。
    expect(registry.getNodeComponent("sticker")).toBe(StickerNode);
  });

  it("注册的组件就是各节点组件本身（不是替身）", () => {
    const registry = new NodeRegistry();
    registerDefaultNodes(registry);

    expect(registry.getNodeComponent("text")).toBe(TextNode);
    expect(registry.getNodeComponent("group")).toBe(GroupNode);
    expect(registry.getNodeComponent("image")).toBe(MediaNode);
    expect(registry.getNodeComponent("placeholder")).toBe(MediaNode);
    expect(registry.getNodeComponent("table")).toBe(TableNode);
    // ★ 贴纸必须是它自己，不是替身（2026-10-17 注册；`getNodeComponentMap` 那条只证明
    // "有个键"，这条钉"键上挂的就是 StickerNode 本身"）。
    expect(registry.getNodeComponent("sticker")).toBe(StickerNode);
  });
});
