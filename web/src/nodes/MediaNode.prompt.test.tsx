/** 提示词块 × 画布文档 —— **集成测**（2026-09-29 前端两格·包二）。
 *
 * 派发简报 §二 的三条判据就钉在这个文件里：
 * ① **输入 ⇒ 落盘**：在 textarea 输入 ⇒ 等过防抖 ⇒ **落盘 file 的 `data.prompt` ＝ 输入**（读 file 断言）；
 * ② **读回**：从 file 载入时，textarea 显示的是**存过**的值；
 * ③ 反向（#57）：把 `useCanvasDocument.updateNodeData` 里 patch 的落点改坏 ⇒ 本文件必红。
 *
 * ## 这里挂的是什么
 *
 * **真** `useCanvasDocument`（真 controller、真 80ms 那条防抖链、真 `PersistSaveQueue`）
 * ＋ `NodeDataWriteProvider` ＋ 真 `MediaNode`；只把"客户端"换成假的
 * （与 `CanvasView.group.test.tsx` 同款做法）。节点从 controller 的 `nodes` 里取
 * **再喂给 `MediaNode`**——所以判据②走的是"file → controller → 节点 → textarea"
 * 这一整条，不是直接塞一个 props 进去。
 *
 * ## ★ 不覆盖（登记，回话里也重复一遍）
 *
 * - **`CanvasView` 还没有挂那个 provider**：挂点只能是 `CanvasView`，而它在本包的
 *   范围阀里"上一包刚落地的文件·只许读"⇒ 已列清单等控制者点头。所以"真画布上点得到"
 *   这一格不在本文件；本文件把 provider 挂在**测试自己搭的树**上，验的是缝的两头都对。
 * - **真浏览器没验**：点进去能不能编辑、刷新还在不在，要 5173 ＋ 8001 两个服务；
 *   本环境（jsdom）没有排版/命中测试。
 * - **资产库 meta 那一层没有**：正因如此，`data.prompt` 是**唯一载体**（P-283，
 *   2026-10-26）：带 `assetId` 的节点落盘时它也**不许被剪**。文件末尾那条哨兵
 *   钉住的就是这件事——"权威在资产库"那条投影规矩在本版不成立。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { openMediaDetail } from "./detailTestkit";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import { CanvasSaveStatusProvider } from "../canvas/canvasSaveStatus";
import { CanvasSaveError } from "../api/canvasClient";
import { useCanvasDocument } from "../canvas/useCanvasDocument";
import type {
  CanvasDocumentClient,
  CanvasDocumentController,
  CanvasFlowNode,
} from "../canvas/useCanvasDocument";
import type { CanvasFile, CanvasNode, SaveResult } from "../types/canvas";

/** 本文件自己的防抖窗口（真定时器）：远小于默认 80ms，判据不受它影响。 */
const PROMPT_DEBOUNCE_MS = 10;
/** 本文件的单测上限：驱动的是真 React Flow 节点组件 ＋ 真落盘链，全量并行跑时
 *  jsdom 本身就慢——默认 5s 的规格上限实测会假超时（同 `CanvasView.group.test.tsx` 的理由）。 */
const HARNESS_TIMEOUT_MS = 20_000;

const PROMPT_NODE_ID = "card-1";
/** 输入框的埋点名（**转述**，见 `MediaNode.tsx` 模块头）——找它就用它自己的名字。 */
const PROMPT_INPUT_SELECTOR = '[data-action-ui-id="popover.prompt-input"]';
const PROMPT_SAVE_SELECTOR = '[data-testid="media-node-prompt-save"]';
const PROMPT_NOTE_SELECTOR = '[data-testid="media-node-prompt-note"]';

/** 一张生成卡（`type: image`、**没有** assetId——生成卡就是这条链上的常态，见
 * `persistFile.ts` 的剪枝守卫：有 assetId 才会剪）＋ 一个陪跑节点（判"没外溢"用）。 */
function promptDoc(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: PROMPT_NODE_ID,
        type: "image",
        positions: { workflow: { x: 0, y: 0 } },
        data: { name: "生成卡", path: "media/card.png" },
      },
      {
        id: "other-1",
        type: "text",
        positions: { workflow: { x: 300, y: 0 } },
        data: { name: "别人", path: "text/b.md" },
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

function nodePropsFrom(flowNode: CanvasFlowNode): NodeProps<CanvasFlowNode> {
  return {
    id: flowNode.id,
    type: flowNode.type,
    data: flowNode.data,
    selected: false,
    position: flowNode.position,
    positions: flowNode.positions,
  } as unknown as NodeProps<CanvasFlowNode>;
}

/** 被测的整棵树：真 controller ＋ 缝 ＋ 真节点（节点数据从 controller 取，不手塞 props）。
 * `onControllerReady` 供需要直接驱动 controller 的用例（如哨兵那条要造一次"真正可落盘
 * 的改动"——2026-10-10 C-1 修复后，只改被剪枝的 prompt 不再发保存）。 */
function PromptCanvas({
  client,
  onControllerReady,
}: {
  client: CanvasDocumentClient;
  onControllerReady?: (controller: CanvasDocumentController) => void;
}) {
  const controller = useCanvasDocument({ client, debounceMs: PROMPT_DEBOUNCE_MS });
  const { load } = controller;
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    onControllerReady?.(controller);
  });

  const flowNode = controller.nodes.find((node) => node.id === PROMPT_NODE_ID);
  return (
    <NodeDataWriteProvider value={controller.updateNodeData}>
      {/* ★ P-258：保存失败面（画布横幅同源、关横幅不归假）——卡片据此不再说"已保存到节点上"。 */}
      <CanvasSaveStatusProvider value={controller.lastSaveFailed}>
        <ReactFlowProvider>
          {flowNode ? <MediaNode {...nodePropsFrom(flowNode)} /> : null}
        </ReactFlowProvider>
      </CanvasSaveStatusProvider>
    </NodeDataWriteProvider>
  );
}

/** 等水合完、提示词框上屏，再把它交出来。
 *
 * ★ 用户令 2026-10-30：提示词块搬进「详细编辑」窗（Radix Portal 挂 body）——
 * 先等卡面入口出现、点开，再到 body 里找输入框（旧用例的 container 参数保留不用）。 */
async function waitForPromptInput(_container?: HTMLElement): Promise<HTMLTextAreaElement> {
  await waitFor(() =>
    expect(document.querySelector('[data-testid="media-node-detail-open"]')).not.toBeNull(),
  );
  openMediaDetail();
  await waitFor(() => expect(document.querySelector(PROMPT_INPUT_SELECTOR)).not.toBeNull());
  const element = document.querySelector(PROMPT_INPUT_SELECTOR);
  if (!(element instanceof HTMLTextAreaElement)) throw new Error("没有找到提示词输入框");
  return element;
}

function nodeInFile(file: CanvasFile, id: string): CanvasNode | undefined {
  return file.nodes.find((node) => node.id === id);
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

afterEach(cleanup);

describe("提示词块 × 画布文档（缝的两头接起来）", () => {
  it("★ 判据①：在 textarea 输入 ⇒ 点「保存」⇒ 落盘 file 的 data.prompt ＝ 输入（读 file 断言）", async () => {
    const client = makeClient(promptDoc());
    const { container } = render(<PromptCanvas client={client} />);
    const input = await waitForPromptInput(container);

    const typed = "落日下的旧书店，一个人翻着账本";
    fireEvent.change(input, { target: { value: typed } });
    // 只打字不落盘：写的那一下在「保存」（本版就是 textarea ＋ 保存，见模块头）。
    expect(client.saveCanvas).not.toHaveBeenCalled();

    fireEvent.click(document.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
    const file = client.savedFiles.at(-1);
    if (!file) throw new Error("没有抓到落盘的那份 file");

    // ★ 判据本身：**读落盘 file** 里的那一格。
    const card = nodeInFile(file, PROMPT_NODE_ID);
    expect(card?.data?.prompt).toBe(typed);
    // patch 只并进 `data`：节点别的键、别的节点一个不动。
    expect(card?.type).toBe("image");
    expect(card?.data?.name).toBe("生成卡");
    expect(card?.positions.workflow).toEqual({ x: 0, y: 0 });
    expect(nodeInFile(file, "other-1")?.data).toEqual({ name: "别人", path: "text/b.md" });

    // 存完出声（不静默），且框里已是存过的那份。
    expect(document.querySelector(PROMPT_NOTE_SELECTOR)?.textContent).toContain("内容已经写进节点");
    expect((document.querySelector(PROMPT_INPUT_SELECTOR) as HTMLTextAreaElement).value).toBe(typed);
  }, HARNESS_TIMEOUT_MS);

  it("★ 判据②：从 file 载入时，textarea 显示的是存过的值（读回），且载入本身不落盘", async () => {
    const doc = promptDoc();
    doc.nodes[0].data = { name: "生成卡", path: "media/card.png", prompt: "存过的提示词" };
    const client = makeClient(doc);
    const { container } = render(<PromptCanvas client={client} />);

    const input = await waitForPromptInput(container);
    expect(input.value).toBe("存过的提示词");

    // 读回来看看不该产生一次写（没动笔就没有落盘）。
    await delay(PROMPT_DEBOUNCE_MS * 3);
    expect(client.saveCanvas).not.toHaveBeenCalled();
  }, HARNESS_TIMEOUT_MS);

  it("哨兵：带 assetId 的节点，落盘 file 里 prompt **仍在**（本版没有资产库 meta 层，P-283）", async () => {
    const doc = promptDoc();
    doc.nodes[0].assetId = "asset-1";
    const client = makeClient(doc);
    let controller: CanvasDocumentController | null = null;
    const { container } = render(
      <PromptCanvas
        client={client}
        onControllerReady={(next) => {
          controller = next;
        }}
      />,
    );
    const input = await waitForPromptInput(container);

    fireEvent.change(input, { target: { value: "这张卡的提示词" } });
    // 挪一下位置再点保存：让"落盘"这件事由一次显式用户动作触发（P-283 之后只改
    // prompt 本身也足以让落盘内容变化，这一步只是把测试夹具钉在确定时序上）。
    act(() => {
      controller!.onNodesChange([
        { id: PROMPT_NODE_ID, type: "position", position: { x: 40, y: 0 } },
      ]);
      controller!.onNodeDragStop();
    });
    fireEvent.click(document.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
    const file = client.savedFiles.at(-1);
    if (!file) throw new Error("没有抓到落盘的那份 file");
    const card = nodeInFile(file, PROMPT_NODE_ID);

    // ★ P-283 哨兵：**必须落上**——本版没有资产库 meta 层，节点 data 是提示词的
    // 唯一载体；带 assetId 时也照落。谁把 prompt 加回投影表，这条当场红。
    expect(card?.data).toHaveProperty("prompt", "这张卡的提示词");
    // 别的键不受影响（不是整份 data 被特别对待）。
    expect(card?.data).toHaveProperty("name", "生成卡");
    expect(card?.assetId).toBe("asset-1");
  }, HARNESS_TIMEOUT_MS);

  it("★ P-258：保存被 409 拒时，卡面不得再说「已保存到节点上」", async () => {
    const doc = promptDoc();
    const staleError = new CanvasSaveError(
      409,
      "CANVAS_STALE_VERSION_REJECTED",
      "base version is stale",
      { reason: "stale_version" },
    );
    const client = {
      getCanvas: vi.fn(async () => structuredClone(doc)),
      saveCanvas: vi.fn(async (): Promise<SaveResult> => {
        throw staleError;
      }),
    } as CanvasDocumentClient;

    const { container } = render(<PromptCanvas client={client} />);
    const input = await waitForPromptInput(container);
    fireEvent.change(input, { target: { value: "这段还没落盘" } });
    fireEvent.click(document.querySelector(PROMPT_SAVE_SELECTOR) as HTMLElement);

    await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
    // 现场矛盾（E73）：红条说"保存失败"，卡面同时说"已保存到节点上"。
    await waitFor(() => {
      const note = document.querySelector(PROMPT_NOTE_SELECTOR)?.textContent ?? "";
      expect(note).not.toContain("已保存到节点上");
      expect(note).toContain("还没写进磁盘");
      // P-258 P2：非冲突失败的横幅只有「知道了」——卡面文案不许点名「重新加载」。
      expect(note).not.toContain("重新加载");
    });
  }, HARNESS_TIMEOUT_MS);
});
