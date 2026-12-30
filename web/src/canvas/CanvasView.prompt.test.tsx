/** 提示词块在**真画布**上出现 —— 接线那一格的岗（2026-09-29 前端两格·包二·接线）。
 *
 * ## 为什么要有这个文件
 *
 * 包二先前那两条判据（`nodes/MediaNode.prompt.test.tsx`）挂在**测试自己搭的树**上：
 * provider 由测试自己套。所以 `CanvasView` 那两行接线**接没接**都一样绿——
 * 「有件但没接线」在真机上就是断的，而这件事没有岗。本文件补上这一格：
 * 真 `CanvasView` ＋ 真 React Flow，断言 `popover.prompt-input`
 * （那串埋点名，转述）**真出现在画布上**；再往下走一步——在真画布上改提示词，
 * 落盘 file 的 `data.prompt` 就是改的那份（这条把接线与判据①串成一条链）。
 *
 * ## ★ 不覆盖
 *
 * - **真浏览器没验**：jsdom 没有命中测试/排版——「鼠标点得进去、刷新还在不在」不在这里；
 * - 节点尺寸是**垫片给的环境数**（`canvasTestkit`：没声明尺寸的节点一律 160×80）——
 *   「输入框看起来多大、盖住谁」没有判据。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

/** 本文件的单测上限：驱动**真 React Flow**（挂载 + 测量 + 落盘防抖），全量并行跑时
 *  jsdom 本身就吃几十秒——默认 5s 的规格上限实测会假超时（同 `CanvasView.group.test.tsx`）。 */
const INTEGRATION_TIMEOUT_MS = 20_000;

const PROMPT_NODE_ID = "card-1";
/** 输入框的埋点名（**转述**，见 `nodes/MediaNode.tsx` 模块头）。 */
const PROMPT_INPUT_SELECTOR = '[data-action-ui-id="popover.prompt-input"]';
const PROMPT_SAVE_SELECTOR = '[data-testid="media-node-prompt-save"]';
const STORED_PROMPT = "盘上原本的提示词";

/** 一张生成卡（image、**没有** assetId：有 assetId 的节点落盘时 prompt 会被既有剪枝剪掉，
 * 那条不覆盖登记在 `MediaNode.prompt.test.tsx` 的哨兵里）＋ 一个陪跑节点。 */
function promptCanvas(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: PROMPT_NODE_ID,
        type: "image",
        positions: { workflow: { x: 0, y: 0 } },
        data: { name: "生成卡", path: "media/card.png", prompt: STORED_PROMPT },
      },
      {
        id: "other-1",
        type: "text",
        positions: { workflow: { x: 400, y: 0 } },
        data: { name: "别人" },
      },
    ],
    edges: [],
  };
}

function makeClient(initial: CanvasFile): CanvasDocumentClient & {
  saveCanvas: ReturnType<typeof vi.fn>;
  savedFiles: CanvasFile[];
} {
  const savedFiles: CanvasFile[] = [];
  const saveCanvas = vi.fn(async (file: CanvasFile): Promise<SaveResult> => {
    savedFiles.push(file);
    return { ok: true };
  });
  return {
    getCanvas: vi.fn(async () => structuredClone(initial)),
    saveCanvas,
    savedFiles,
  };
}

function noopCreateTextNode(): CreateTextNodeFn {
  return vi.fn<CreateTextNodeFn>(async () => ({
    nodeId: "nobody",
    assetId: "nobody",
    path: "nobody.md",
    contentLength: 1,
    created: true,
  }));
}

function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

function renderCanvas(client: CanvasDocumentClient): { container: HTMLElement } {
  const registry = registerDefaultNodes(new NodeRegistry());
  return render(
    <CanvasView
      registry={registry}
      client={client}
      createTextNode={noopCreateTextNode()}
      generationTaskClient={noopGenerationTaskClient()}
    />,
  );
}

/** 画布水合完了没：节点元素都上屏了才算。 */
function nodesRendered(container: HTMLElement): boolean {
  return container.querySelectorAll(".react-flow__node").length > 0;
}

/** ★ 用户令 2026-10-30：提示词块搬进「详细编辑」窗（Radix Portal 挂 body）。
 *  真画布上先点卡面的详细编辑入口，再在 body 里查输入框——接线本身不变。 */
async function waitForPromptInput(container: HTMLElement): Promise<HTMLTextAreaElement> {
  await waitFor(() =>
    expect(document.querySelector('[data-testid="media-node-detail-open"]')).not.toBeNull(),
  );
  fireEvent.click(
    document.querySelector('[data-testid="media-node-detail-open"]') as HTMLElement,
  );
  await waitFor(() => expect(document.querySelector(PROMPT_INPUT_SELECTOR)).not.toBeNull());
  const element = document.querySelector(PROMPT_INPUT_SELECTOR);
  if (!(element instanceof HTMLTextAreaElement)) throw new Error("没有找到提示词输入框");
  void container;
  return element;
}

describe("CanvasView · 提示词接线（写入口挂上去了没）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("★ 画布上真出现提示词输入框（埋点名 popover.prompt-input）＋ 显示盘上存过的那份", async () => {
    const client = makeClient(promptCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));

    const input = await waitForPromptInput(container);
    expect(input.tagName).toBe("TEXTAREA");
    // 读回也一并钉住：盘上存过的那份要显示出来（不是空白框）。
    expect(input.value).toBe(STORED_PROMPT);
    expect(document.querySelector(PROMPT_SAVE_SELECTOR)).not.toBeNull();
    // 接上写入口之前，真画布上这一格是**没有**的（`nodeDataWrite.ts` 的缺省口径）。
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, INTEGRATION_TIMEOUT_MS);

  it("★ 在真画布上改提示词 ⇒ 点「保存」⇒ 落盘 file 的 data.prompt ＝ 改的那份", async () => {
    const client = makeClient(promptCanvas());
    const { container } = renderCanvas(client);
    await waitFor(() => expect(nodesRendered(container)).toBe(true));
    const input = await waitForPromptInput(container);

    const typed = "在真画布上改的提示词";
    fireEvent.change(input, { target: { value: typed } });
    fireEvent.click(document.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
    const file = client.savedFiles.at(-1);
    if (!file) throw new Error("没有抓到落盘的那份 file");
    expect(file.nodes.find((node) => node.id === PROMPT_NODE_ID)?.data?.prompt).toBe(typed);
    // 别的节点一格不动（patch 只并进那一个节点的 data）。
    expect(file.nodes.find((node) => node.id === "other-1")?.data).toEqual({ name: "别人" });
  }, INTEGRATION_TIMEOUT_MS);
});
