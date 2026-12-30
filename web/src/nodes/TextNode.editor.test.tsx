/** 文本节点 ↔ 编辑器的接线测试（`TextNode` 组件）。
 *
 * **"改完怎么走到落盘"这条链在这里被整条钉住**（除"按键 → CodeMirror 事务"那一步，
 * 那是库的活、由真浏览器那条负责）：
 *
 * ```
 *   三个入口（双击卡体／空态「自己编写内容」／选中浮条「编辑文本」）→ openFullscreen
 *     （闸 editorContentReady；2026-10-30 用户令：编辑窗只有一个——ui/dialog 居中
 *     对话框，不是全屏铺满；三个入口只是开法不同，窗内一切完全一致）
 *     → TextFullscreen（对话框壳）→ SourceTextFullscreen → CodeMirrorSourceEditor
 *     → 文档变 → updateListener → handleDocumentChange → scheduleDraftSaveFrom(reader)
 *     → 800ms 防抖 → persistMarkdownDraft → client.saveTextContent(nodeId, 正文)
 *   ─────────────────────────────────────────────────────────────────────
 *   关闭 → decideFullscreenCloseAction → flush-and-close → 冲出防抖里的字
 * ```
 *
 * 夹具纪律：
 * - 节点组件**从真注册表里取**（`registerDefaultNodes` → `registry.getNodeComponent("text")`），
 *   夹具不自己 `register` 被测物；
 * - 注入的是**假的传输面**（`TextContentClient`，等价于渲染端的 `httpClient`），
 *   编辑器与落盘接线照走真代码。
 */

import { act, cleanup, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { EditorView } from "@codemirror/view";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NodeRegistry } from "../canvas/NodeRegistry";
import { registerDefaultNodes } from "./registerDefaultNodes";
import { TextContentClientProvider, type TextContentClient } from "../editor/textContentApi";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";
import { DRAFT_SAVE_DEBOUNCE_MS, FULLSCREEN_EDITOR_CLASS, SOURCE_EDITOR_UI_ID } from "../editor/constants";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** 假传输面。记录每一次写；`files` 就是"盘上"那份。 */
function fakeTextClient(initial: Record<string, string> = {}) {
  const files: Record<string, string> = { "n-text": "# 盘上的正文", ...initial };
  const saves: Array<{ nodeId: string; content: string }> = [];
  const client: TextContentClient = {
    loadTextContent: vi.fn(async (nodeId: string) => files[nodeId] ?? ""),
    saveTextContent: vi.fn(async (nodeId: string, content: string) => {
      saves.push({ nodeId, content });
      files[nodeId] = content;
    }),
  };
  return { client, saves, files };
}

function nodeProps(overrides: Partial<CanvasFlowNode> = {}): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "n-text",
    type: "text",
    data: overrides.data ?? { name: "一篇文本", path: "text/alpha.md" },
    // 双击入口撤了（2026-10-30 用户令）之后，编辑只走「编辑文本」钮，而那颗钮
    // 只在选中浮条上 ⇒ 夹具默认选中，让入口钮渲染出来。
    selected: true,
    position: { x: 0, y: 0 },
    positions: { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

/** 从**真注册表**取文本节点组件（不是夹具自己 register 进去的）。 */
function textNodeFromRegistry(): React.ComponentType<NodeProps<CanvasFlowNode>> {
  const registry = registerDefaultNodes(new NodeRegistry());
  const registered = registry.getNodeComponent("text");
  if (!registered) throw new Error("registry.getNodeComponent('text') 返回空——注册表没装上");
  return registered as React.ComponentType<NodeProps<CanvasFlowNode>>;
}

function renderTextNode(client: TextContentClient, overrides: Partial<CanvasFlowNode> = {}) {
  const TextNodeComponent = textNodeFromRegistry();
  return render(
    // ReactFlowProvider 是 Handle 组件的挂载环境（库的要求），不是被测物。
    <ReactFlowProvider>
      <TextContentClientProvider value={client}>
        <TextNodeComponent {...nodeProps(overrides)} />
      </TextContentClientProvider>
    </ReactFlowProvider>,
  );
}

async function flushLoad(): Promise<void> {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

function currentView(): EditorView {
  const content = document.querySelector(".cm-content");
  if (!content) throw new Error("画布上没有 CodeMirror 的 .cm-content——编辑器没挂上");
  const view = EditorView.findFromDOM(content as HTMLElement);
  if (!view) throw new Error("EditorView.findFromDOM 没找到 view");
  return view;
}

/** 编辑窗的唯一形态断言（2026-10-30 用户令：编辑窗只有一个——三个入口开同一扇窗，
 *  形态是 ui/dialog 居中对话框，不是全屏铺满）。
 *  牙齿两枚：壳若改回旧 `FullscreenShell`（`FULLSCREEN_EDITOR_CLASS`，fixed inset-0
 *  铺满）就红；不走 ui/dialog 素坯（`DialogContent` 的 `data-slot="dialog-content"`）
 *  也红。role=dialog 恰好就是这一件（恰一扇，防"两扇窗并存"）。 */
function expectEditorDialog(): void {
  const dialog = document.querySelector('[data-slot="dialog-content"]');
  expect(dialog, "编辑窗不在 ui/dialog 的 DialogContent 上（缺 data-slot=dialog-content）").not.toBeNull();
  expect(document.querySelector(`.${FULLSCREEN_EDITOR_CLASS}`), "旧全屏壳（fixed inset-0 铺满）回来了").toBeNull();
  expect(
    document.querySelector(`[data-action-ui-id="${SOURCE_EDITOR_UI_ID}"]`),
    "CodeMirror 宿主（canvas-text-large-markdown-editor）不在窗里",
  ).not.toBeNull();
  expect(document.querySelector(".cm-content"), "CodeMirror 没挂上").not.toBeNull();
  expect(screen.getByRole("dialog")).toBe(dialog);
}

/** 模拟一次真实编辑：向 CodeMirror 派发一个插入事务（打字走的就是这条）。 */
function typeIntoEditor(text: string): void {
  const view = currentView();
  act(() => {
    view.dispatch({
      changes: { from: view.state.doc.length, insert: text },
      selection: { anchor: view.state.doc.length + text.length },
    });
  });
}

/** 模拟"敲了又删回去"：文档先变后变回来（两次 docChanged，最终值与盘上相同）。 */
function typeThenUndoIt(text: string): void {
  const view = currentView();
  act(() => {
    view.dispatch({ changes: { from: view.state.doc.length, insert: text } });
  });
  act(() => {
    view.dispatch({ changes: { from: view.state.doc.length - text.length, to: view.state.doc.length } });
  });
}

async function openEditor(): Promise<void> {
  // 2026-10-30 用户令后唯一入口：选中浮条上的「编辑文本」钮（双击不再触发）。
  await act(async () => {
    screen.getByRole("button", { name: "编辑文本" }).click();
  });
}

async function closeEditor(): Promise<void> {
  await act(async () => {
    screen.getByTitle("关闭").click();
    await Promise.resolve();
  });
}

describe("TextNode · 进入 / 退出编辑态", () => {
  it("卡片上**不挂**编辑器：一开始没有 CodeMirror，也没有对话框", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();

    expect(document.querySelector(".cm-content")).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("★ 2026-10-30 用户令：双击卡体 ⇒ 开出**居中对话框**编辑窗（不是全屏铺满）", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();

    await act(async () => {
      screen
        .getByTestId("canvas-text-node-body")
        .dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
      await Promise.resolve();
    });

    expectEditorDialog();
  });

  it("★ 2026-10-30 定音：「自己编写内容」与「编辑文本」开的是**同一扇**编辑窗" +
    "（三个入口只是开法不同，窗、编辑器、工具条完全一致）", async () => {
    const { client } = fakeTextClient({ "n-text": "" });
    renderTextNode(client);
    await flushLoad();

    // 入口一：空态卡的「自己编写内容」。
    await act(async () => {
      screen.getByRole("button", { name: "自己编写内容" }).click();
    });
    expectEditorDialog();

    await closeEditor();

    // 入口二：选中浮条的「编辑文本」（夹具默认选中）。同一断言、同一形态。
    await openEditor();
    expectEditorDialog();
  });

  it("工具条上挂着版本两件钮（包10 枪3 挂载钉：path/nodeId 由节点透传给编辑器）", async () => {
    // 节点 data.path = "text/alpha.md" ⇒ 版本面可用（available 判据）。
    // 版本清单那一跳走真 fetch ⇒ 给 200 空清单的桩（本钉子只关心工具条挂载）。
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: true,
        status: 200,
        json: async () => ({
          versions: [],
          quota: {
            documentStoredBytes: 0,
            workspaceStoredBytes: 0,
            workspaceQuotaExceeded: false,
            maxPerDocument: 50,
          },
        }),
      })),
    );
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();

    await openEditor();

    // 版本面的挂载是**同步**的（available 判据只看 path 在不在）——不必 waitFor；
    // 且本文件 `vi.useFakeTimers()` 开着，RTL 的 waitFor 在 vitest 假时钟下等不到东西。
    expect(screen.getByTitle("历史版本"), "「历史版本」触发钮没挂上工具条").toBeInTheDocument();
    expect(screen.getByTitle("保存版本"), "「保存版本」钮没挂上工具条").toBeInTheDocument();
  });

  it("没有 path 的文本节点进不去编辑器 ⇒ 版本面也无从出现（挂载点与判据同一条闸）", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client, { data: { name: "空卡", path: undefined } } as never);
    // 无 path 时无懒建通道（本仓网关没有 /api/files/content，TextNode 头注登记过），
    // 「编辑文本」钮 disabled 点不动——顺带证明版本面不会在没有 path 的会话里露头。
    await openEditor();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByTitle("历史版本")).toBeNull();
  });

  it("双击仍被吞掉（防画布 zoomOnDoubleClick），且开出编辑窗" +
    "（牙齿：删掉 handleDoubleClick 里那句 stopPropagation 就红）", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();

    const probe = vi.fn();
    document.addEventListener("dblclick", probe);

    // 夹具自检：同一个探针在不吞事件的目标上会响
    await act(async () => {
      document.body.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    });
    expect(probe).toHaveBeenCalledTimes(1);

    // 卡面双击：被吞（探针不响），编辑窗照开。
    await act(async () => {
      screen
        .getByTestId("canvas-text-node-body")
        .dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
      await Promise.resolve();
    });
    expect(probe).toHaveBeenCalledTimes(1);
    expectEditorDialog();

    document.removeEventListener("dblclick", probe);
  });

  it("读盘没完成时「编辑文本」钮点不进去（editorContentReady 那道闸：拿空正文覆盖盘上的文件是这里挡的）", async () => {
    const neverResolves: TextContentClient = {
      loadTextContent: vi.fn(() => new Promise<string>(() => {})),
      saveTextContent: vi.fn(async () => {}),
    };
    renderTextNode(neverResolves);
    await act(async () => {
      await Promise.resolve();
    });

    await openEditor();

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.querySelector(".cm-content")).toBeNull();
  });

  it("没有 path 的文本节点「编辑文本」点不进去（本包没抄懒建文件那一步）", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client, { data: { name: "空卡" } });
    await flushLoad();

    await openEditor();

    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("点关闭出编辑态，DOM 恢复原样", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    await closeEditor();

    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.querySelector(".cm-content")).toBeNull();
  });

  // ★ P-44（4738c34b）起 Escape **放行到 document**：面板 onKeyDown 对 Escape 提前
  // return（其余键照旧吞）。2026-10-30 壳换成 ui/dialog 后，关窗的是 Radix 在
  // document **捕获期**的 dismiss（preventDefault 但不 stopPropagation ⇒ 冒泡探针
  // 照样响），落到 onOpenChange → handleClose 的 flush 链。旧口径「Escape 关不掉」
  // 已作废（P-85 判定：预期分叉，不是传播回归）。

  it("★ 正在编辑时（事件起点在浮层里的 React 节点上）Escape **放行到 document** ⇒ 浮层关掉" +
    "（P-44 新契约）", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    const probe = vi.fn();
    document.addEventListener("keydown", probe);
    // Why 从**浮层内部**派发而不是 `document.dispatchEvent`：真键盘事件的起点是
    // 焦点所在的元素，路径是「浮层 → … → document.body（React 的 portal 监听在这）
    // → document」。直接往 document 上派发会跳过 React 那一层，测出来的是假象。
    const dialog = screen.getByRole("dialog");
    await act(async () => {
      dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    document.removeEventListener("keydown", probe);

    expect(probe).toHaveBeenCalledTimes(1); // Escape 到达 document（P-44 放行）
    expect(screen.queryByRole("dialog")).toBeNull(); // Radix dismiss 关掉对话框
    expect(document.querySelector(".cm-content")).toBeNull(); // 编辑器随对话框卸载
  });

  it("★ 焦点不在浮层里时（事件起点是 document.body，React 处理器根本不跑）Escape **也关得掉**" +
    "——两种焦点位置都关得掉，差别只在 React 处理器跑不跑", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    await act(async () => {
      document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });

    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("★ 出口：标题栏的 ✕ 任何时候都关得掉（本仓那条不随焦点变的路径）", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();
    await openEditor();
    expect(screen.getByRole("dialog")).toBeInTheDocument();

    await closeEditor();

    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("除 Escape 外……所有键都被壳吞掉：打字不会冒到画布（对照上面那条，证明不是'什么都不吞了'）", async () => {
    const { client } = fakeTextClient();
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    const probe = vi.fn();
    document.addEventListener("keydown", probe);
    const dialog = screen.getByRole("dialog");
    await act(async () => {
      dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
      document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    });
    document.removeEventListener("keydown", probe);

    // 浮层里那一次被吞（0），body 上那一次冒到 document（1）
    expect(probe).toHaveBeenCalledTimes(1);
  });
});

describe("TextNode · 改完怎么走到落盘", () => {
  it("编辑器里的正文来自盘上（不是空、也不是 data.prompt）", async () => {
    const { client } = fakeTextClient({ "n-text": "# 盘上的正文" });
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    expect(currentView().state.doc.toString()).toBe("# 盘上的正文");
  });

  it("敲字 → 800ms 没到不写；到点写一次，写的是**最新正文**（牙齿：把防抖常量改成 0，" +
    "第一条断言就红；把 scheduleDraftSaveFrom 抄成调度时取值，写出去的就少最后那句）", async () => {
    const { client, saves } = fakeTextClient({ "n-text": "第一句\n" });
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    typeIntoEditor("第二句");
    await advance(DRAFT_SAVE_DEBOUNCE_MS - 1);
    expect(saves).toHaveLength(0);

    await advance(1);
    expect(saves).toHaveLength(1);
    expect(saves[0]).toEqual({ nodeId: "n-text", content: "第一句\n第二句" });
  });

  it("连敲只写一次（防抖合并），写的是合并后的最新版", async () => {
    const { client, saves } = fakeTextClient({ "n-text": "" });
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    typeIntoEditor("A");
    await advance(200);
    typeIntoEditor("B");
    await advance(200);
    typeIntoEditor("C");
    expect(saves).toHaveLength(0);

    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(saves).toHaveLength(1);
    expect(saves[0].content).toBe("ABC");
  });

  it("关的时候冲出还没到点的字（关掉编辑器不丢字）", async () => {
    const { client, saves } = fakeTextClient({ "n-text": "" });
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    typeIntoEditor("刚敲完就关");
    // 故意不等 800ms
    await closeEditor();

    expect(saves).toHaveLength(1);
    expect(saves[0].content).toBe("刚敲完就关");
  });

  it("进去不动笔直接关 → **一个字都不写盘**（close-without-save 那一格）", async () => {
    const { client, saves } = fakeTextClient({ "n-text": "原样" });
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    await closeEditor();
    await advance(DRAFT_SAVE_DEBOUNCE_MS * 2);

    expect(saves).toHaveLength(0);
  });

  it("敲了又删回去（最终与盘上同值）→ 不写盘（persistMarkdownDraft 里那道盘上比对）", async () => {
    const { client, saves } = fakeTextClient({ "n-text": "原样" });
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    typeThenUndoIt("多余的一笔");
    expect(currentView().state.doc.toString()).toBe("原样");

    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    expect(saves).toHaveLength(0);
  });

  it("卡片预览跟着编辑走（不用等落盘）", async () => {
    const { client } = fakeTextClient({ "n-text": "旧正文" });
    renderTextNode(client);
    await flushLoad();
    expect(screen.getByText("旧正文")).toBeInTheDocument();

    await openEditor();
    typeIntoEditor(" + 新");

    expect(screen.getByText("旧正文 + 新")).toBeInTheDocument();
  });
});

describe("TextNode · 保存状态指示（TextSaveStatus）", () => {
  it("写超过 400ms 才显示「正在保存…」，落地显示「已保存」再自己消失", async () => {
    const pending: { resolve: (() => void) | null } = { resolve: null };
    const client: TextContentClient = {
      loadTextContent: vi.fn(async () => ""),
      saveTextContent: vi.fn(
        () =>
          new Promise<void>((resolve) => {
            pending.resolve = resolve;
          }),
      ),
    };
    renderTextNode(client);
    await flushLoad();
    await openEditor();

    typeIntoEditor("x");
    await advance(DRAFT_SAVE_DEBOUNCE_MS);
    await advance(399);
    expect(screen.queryByText("正在保存…")).toBeNull();
    await advance(1);
    expect(screen.getByText("正在保存…")).toBeInTheDocument();

    await act(async () => {
      pending.resolve?.();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("已保存")).toBeInTheDocument();

    await advance(1500);
    expect(screen.queryByText("已保存")).toBeNull();
  });
});

describe("卡片预览的截断（truncateForPreview）", () => {
  it("超过 2000 字标出截断提示", async () => {
    const { client } = fakeTextClient({ "n-text": "段".repeat(3000) });
    renderTextNode(client);
    await flushLoad();

    expect(screen.getByTestId("canvas-text-preview-truncated")).toBeInTheDocument();
  });

  it("2000 字以内不标截断", async () => {
    const { client } = fakeTextClient({ "n-text": "段".repeat(2000) });
    renderTextNode(client);
    await flushLoad();

    expect(screen.queryByTestId("canvas-text-preview-truncated")).toBeNull();
  });
});

/** 用新的节点 data 重渲染同一棵树（改 `textRevision` 触发重读走这条）。 */
function rerenderTextNode(
  view: ReturnType<typeof renderTextNode>,
  client: TextContentClient,
  data: Record<string, unknown>,
): void {
  const TextNodeComponent = textNodeFromRegistry();
  view.rerender(
    <ReactFlowProvider>
      <TextContentClientProvider value={client}>
        <TextNodeComponent {...nodeProps({ data })} />
      </TextContentClientProvider>
    </ReactFlowProvider>,
  );
}

describe("TextNode · 读盘竞态与保存基线", () => {
  it("旧请求迟到的响应不覆盖新请求的正文（读盘请求序号闸）", async () => {
    // 可控读盘：每次调用发一张待兑现的票，测试自己决定谁先回。
    const pendingResolvers: Array<(content: string) => void> = [];
    const client: TextContentClient = {
      loadTextContent: vi.fn(
        () =>
          new Promise<string>((resolve) => {
            pendingResolvers.push(resolve);
          }),
      ),
      saveTextContent: vi.fn(async () => {}),
    };

    const view = renderTextNode(client, {
      data: { name: "一篇文本", path: "text/alpha.md" },
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(pendingResolvers).toHaveLength(1);

    // 改 textRevision ⇒ 旧请求作废、发新请求。
    rerenderTextNode(view, client, {
      name: "一篇文本",
      path: "text/alpha.md",
      textRevision: 2,
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(pendingResolvers).toHaveLength(2);

    // 新请求先回：界面采用新正文。
    await act(async () => {
      pendingResolvers[1]("新正文");
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("新正文")).toBeInTheDocument();

    // 旧请求后回：不得覆盖新正文。
    await act(async () => {
      pendingResolvers[0]("旧正文");
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText("新正文")).toBeInTheDocument();
    expect(screen.queryByText("旧正文")).toBeNull();
  });

  it("同值保存不写：外部重读已把基线挪到新正文，编辑器再交出同值 ⇒ 不调写盘", async () => {
    const { client, saves, files } = fakeTextClient({ "n-text": "基线正文" });
    const view = renderTextNode(client, {
      data: { name: "一篇文本", path: "text/alpha.md" },
    });
    await flushLoad();
    await openEditor();
    expect(currentView().state.doc.toString()).toBe("基线正文");

    // 外部修订：重读把节点正文与盘上基线一起换成「新正文」。
    files["n-text"] = "新正文";
    rerenderTextNode(view, client, {
      name: "一篇文本",
      path: "text/alpha.md",
      textRevision: 2,
    });
    await flushLoad();
    expect(client.loadTextContent).toHaveBeenCalledTimes(2);

    // 编辑器不随外部重读换稿（CodeMirror 只吃挂载时的初值）；把它改成新正文。
    // 该值与节点刚读到的盘上基线相同 ⇒ persistDraft 必须跳过写盘。
    const editorView = currentView();
    act(() => {
      editorView.dispatch({
        changes: { from: 0, to: editorView.state.doc.length, insert: "新正文" },
      });
    });

    await advance(DRAFT_SAVE_DEBOUNCE_MS);

    expect(saves).toHaveLength(0);
    expect(client.saveTextContent).toHaveBeenCalledTimes(0);
  });

  it("读盘未完成时「编辑文本」置灰并写明原因（正文还在读取中，稍后再试）", async () => {
    const client: TextContentClient = {
      loadTextContent: vi.fn(() => new Promise<string>(() => {})),
      saveTextContent: vi.fn(async () => {}),
    };
    renderTextNode(client);
    await act(async () => {
      await Promise.resolve();
    });

    const edit = screen.getByRole("button", { name: "编辑文本" });
    expect(edit).toBeDisabled();
    expect(edit).toHaveAttribute("title", "正文还在读取中，稍后再试");
  });
});
