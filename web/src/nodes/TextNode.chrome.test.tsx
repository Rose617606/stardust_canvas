/** P-268 文本节点卡面：不露 `untitled`、选中浮条「编辑文本」、空态引导与助手说明。
 *
 * 期望值出处：
 * - 卡头 `meta.name || t("canvas.text")`；
 * - 工具条「编辑文本」`canvas-text-edit` / `handleWriteOwn`；
 * - 空态快捷动作「自己编写内容」`canvas.text-quick-write` 与引导「试试：」
 *   （i18n `canvas.quickAction.try`）；
 * - 双击进编辑窗与窗 ×（`TextFullscreen` 壳；
 *   ★ 2026-10-30 用户令：壳＝ui/dialog 居中对话框，不再全屏铺满，见 `editor/TextFullscreen.tsx`）。
 *
 * 本文件只钉**卡面**这一层（空态、浮条、标题兜底）；双击 → 编辑 → 落盘那条链
 * 已在 `TextNode.editor.test.tsx`，不重复。
 */

import { act, cleanup, render, screen } from "@testing-library/react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TextNode, isBlankTextContent, textNodeTitleOf } from "./TextNode";
import { TextContentClientProvider, type TextContentClient } from "../editor/textContentApi";
import { FULLSCREEN_EDITOR_CLASS } from "../editor/constants";
import type { CanvasFlowNode } from "../canvas/useCanvasDocument";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function fakeClient(initial: Record<string, string> = {}): TextContentClient {
  const files: Record<string, string> = { "n-text": "", ...initial };
  return {
    loadTextContent: vi.fn(async (nodeId: string) => files[nodeId] ?? ""),
    saveTextContent: vi.fn(async (nodeId: string, content: string) => {
      files[nodeId] = content;
    }),
  };
}

function nodeProps(overrides: Partial<CanvasFlowNode> = {}): NodeProps<CanvasFlowNode> {
  return {
    id: overrides.id ?? "n-text",
    type: "text",
    data: overrides.data ?? { name: "一篇文本", path: "text/alpha.md" },
    selected: overrides.selected ?? false,
    position: { x: 0, y: 0 },
    positions: { workflow: { x: 0, y: 0 } },
  } as unknown as NodeProps<CanvasFlowNode>;
}

function renderTextNode(
  client: TextContentClient,
  overrides: Partial<CanvasFlowNode> = {},
): ReturnType<typeof render> {
  return render(
    // ReactFlowProvider 是 Handle 的挂载环境（库的要求），不是被测物。
    <ReactFlowProvider>
      <TextContentClientProvider value={client}>
        <TextNode {...nodeProps(overrides)} />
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

describe("TextNode · 标题不露 untitled", () => {
  it("新建文本节点的盘上名是 `untitled.md` ⇒ 卡头显示「文本」，不把占位名当标题", async () => {
    renderTextNode(fakeClient({ "n-text": "\n" }), {
      data: { name: "untitled.md", path: "untitled.md" },
    });
    await flushLoad();

    expect(screen.getByText("文本")).toBeInTheDocument();
    expect(screen.queryByText(/untitled/i)).toBeNull();
  });

  it("撞名的 `untitled(2).md` 同样落回「文本」（后端 unique_path 的加号形态）", () => {
    expect(textNodeTitleOf("untitled(2).md")).toBe("文本");
    expect(textNodeTitleOf("untitled (3).md")).toBe("文本");
    // 有真名就照显示（只把扩展名之外的字节原样留着）。
    expect(textNodeTitleOf("笔记.md")).toBe("笔记.md");
    expect(textNodeTitleOf("")).toBe("文本");
    expect(textNodeTitleOf(undefined)).toBe("文本");
  });
});

describe("TextNode · 空态引导（TextNodeQuickActions 的最小可背面）", () => {
  it("新建为空（正文只有换行）⇒ 出引导：「试试：」＋「自己编写内容」＋助手可读写说明", async () => {
    renderTextNode(fakeClient({ "n-text": "\n" }), {
      data: { name: "untitled.md", path: "untitled.md" },
    });
    await flushLoad();

    expect(screen.getByTestId("canvas-text-node-empty")).toBeInTheDocument();
    expect(screen.getByText("试试：")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /自己编写内容/ })).toBeEnabled();
    expect(screen.getByText(/画布助手可以读取并改写这段文本/)).toBeInTheDocument();
  });

  it("有正文 ⇒ 不出引导（引导只在空卡上）", async () => {
    renderTextNode(fakeClient({ "n-text": "已有正文" }), {
      data: { name: "一篇文本", path: "text/alpha.md" },
    });
    await flushLoad();

    expect(screen.queryByTestId("canvas-text-node-empty")).toBeNull();
    expect(screen.queryByText("试试：")).toBeNull();
    expect(screen.getByText("已有正文")).toBeInTheDocument();
  });

  it("isBlankTextContent：空白/换行算空，真字不算", () => {
    expect(isBlankTextContent("")).toBe(true);
    expect(isBlankTextContent("\n\n  \t")).toBe(true);
    expect(isBlankTextContent("字")).toBe(false);
  });
});

describe("TextNode · 选中浮条「编辑文本」（2026-10-30：开出居中编辑窗，不再全屏）", () => {
  it("选中后浮条有「编辑文本」钮；点它开出**居中编辑窗**（ui/dialog 对话框，不是全屏铺满），窗上有 ×", async () => {
    renderTextNode(fakeClient({ "n-text": "正文" }), {
      data: { name: "一篇文本", path: "text/alpha.md" },
      selected: true,
    });
    await flushLoad();

    const edit = screen.getByRole("button", { name: "编辑文本" });
    await act(async () => {
      edit.click();
      await Promise.resolve();
    });

    const dialog = document.querySelector('[data-slot="dialog-content"]');
    expect(dialog, "编辑窗不在 ui/dialog 的 DialogContent 上").not.toBeNull();
    // 旧全屏壳的几何标记不得回来（fixed inset-0 铺满＝用户点名不要的形态）。
    expect(document.querySelector(`.${FULLSCREEN_EDITOR_CLASS}`)).toBeNull();
    expect(screen.getByTitle("关闭")).toBeInTheDocument(); // ×
  });

  it("没选中 ⇒ 浮条不露出（与 NodeToolbar 的显隐口径一致）", async () => {
    renderTextNode(fakeClient({ "n-text": "正文" }), {
      data: { name: "一篇文本", path: "text/alpha.md" },
      selected: false,
    });
    await flushLoad();

    expect(screen.queryByRole("button", { name: "编辑文本" })).toBeNull();
  });

  it("没有盘上文件（data.path 缺席）⇒ 钮在但不可点，并写明原因（不静默）", async () => {
    renderTextNode(fakeClient(), {
      data: { name: "空卡" },
      selected: true,
    });
    await flushLoad();

    const edit = screen.getByRole("button", { name: "编辑文本" });
    expect(edit).toBeDisabled();
    expect(edit).toHaveAttribute("title", "这段文本还没有盘上文件，暂时不能编辑");
  });

  it("空态里的「自己编写内容」也走同一条闸：新建节点（有 path）点得开编辑器", async () => {
    renderTextNode(fakeClient({ "n-text": "\n" }), {
      data: { name: "untitled.md", path: "untitled.md" },
    });
    await flushLoad();

    const writeOwn = screen.getByRole("button", { name: /自己编写内容/ });
    await act(async () => {
      writeOwn.click();
      await Promise.resolve();
    });

    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(document.querySelector(".cm-content")).not.toBeNull();
  });
});
