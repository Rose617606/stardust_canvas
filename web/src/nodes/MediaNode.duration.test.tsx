/** 卡上的「时长」× 画布文档 —— **集成测**（2026-10-11 链A·包A9，体验 #3）。
 *
 * 钉的是"这一格真的落到盘上、且落成执行口收得下的形状"：
 * ① **哪张卡上有它**：`h3_t2v` 的视频任务卡上有；图片卡 / 别的工作流卡上没有；
 * ② **输入 ⇒ 落盘 `data.params.duration`＝输入**（**读落盘的 file 断言**）；
 * ③ 值是**字符串**（执行口 `read_string_record` 只收字符串，数字会被静默丢）；
 * ④ 落盘只并进 `data`、别的键与别的节点一个不动；
 * ⑤ **旧键清零**：切 manifest 名前写的 `140:133.value` 读时回落、写时删掉。
 *
 * ## 这里挂的是什么
 *
 * **真** `useCanvasDocument`（真 controller、真 80ms 防抖链、真 saveQueue）＋
 * `NodeDataWriteProvider` ＋ 真 `MediaNode`，只把客户端换成假的——与
 * `MediaNode.prompt.test.tsx` 同款做法（那一条链已经用同一副夹具验过）。
 *
 * ## ★ 不覆盖（登记）
 *
 * - **真浏览器没验**：拖滑杆的手感/命中测试要 5173 ＋ 8001 两个服务，jsdom 没有排版；
 *   本文件走的是键盘与输入框两条**不需要命中测试**的路。
 * - **云端那一段没跑**：值到 `inject` 之后写进 ComfyUI 工作流的 `140:133.value`，
 *   再往后要云卡（**今天关着**）。链路逐跳坐标在 `canvas/cardDuration.ts` 模块头；
 *   真机打了几格记在交付报告。 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { useEffect } from "react";
import { ReactFlowProvider, type NodeProps } from "@xyflow/react";
import { MediaNode } from "./MediaNode";
import { NodeDataWriteProvider } from "../canvas/nodeDataWrite";
import { useCanvasDocument } from "../canvas/useCanvasDocument";
import { dragSliderToMax } from "../canvas/sliderDragTestkit";
import type {
  CanvasDocumentClient,
  CanvasFlowNode,
} from "../canvas/useCanvasDocument";
import type { CanvasFile, CanvasNode, SaveResult } from "../types/canvas";

const DEBOUNCE_MS = 10;
const HARNESS_TIMEOUT_MS = 20_000;

const CARD_ID = "card-h3";
const OTHER_ID = "other-1";
const CONTROL_SELECTOR = '[data-action-ui-id="canvas.params.duration-control"]';
const INPUT_SELECTOR = '[data-action-ui-id="canvas.params.duration-input"]';
const THUMB_SELECTOR = '[data-action-ui-id="canvas.params.duration-slider"]';

/** 一张 H3 视频生成卡（`model_id` ＝ 工作流 id）＋ 一张图片卡 ＋ 一个陪跑节点。
 * `cardParams` 可换：旧键回落 / 双键清零那两条用例要不同的初始参数。 */
function durationDoc(
  cardParams: Record<string, unknown> = { "140:131.prompt": "雨后的城市" },
): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: CARD_ID,
        type: "video",
        positions: { workflow: { x: 0, y: 0 } },
        data: {
          model_id: "h3_t2v",
          prompt: "雨后的城市",
          // 卡上原有的别的工作流参数：这一格不许被时长那一下冲掉。
          params: cardParams,
        },
      },
      {
        id: "card-image",
        type: "image",
        positions: { workflow: { x: 0, y: 400 } },
        data: { model_id: "some_image_flow", path: "media/a.png" },
      },
      {
        id: OTHER_ID,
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
  return { getCanvas: vi.fn(async () => structuredClone(initial)), saveCanvas, savedFiles };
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

/** 被测整棵树：真 controller ＋ 写入口缝 ＋ 真节点（数据从 controller 取，不手塞 props）。
 * `only` 指定渲染哪一个节点（"这一格长在哪张卡上"那两条用例要分别看两张卡）。 */
function DurationCanvas({ client, only }: { client: CanvasDocumentClient; only?: string }) {
  const controller = useCanvasDocument({ client, debounceMs: DEBOUNCE_MS });
  const { load } = controller;
  useEffect(() => {
    void load();
  }, [load]);
  const wanted = only ?? CARD_ID;
  const flowNode = controller.nodes.find((node) => node.id === wanted);
  return (
    <NodeDataWriteProvider value={controller.updateNodeData}>
      <ReactFlowProvider>
        {flowNode ? <MediaNode {...nodePropsFrom(flowNode)} /> : null}
      </ReactFlowProvider>
    </NodeDataWriteProvider>
  );
}

async function waitForControl(container: HTMLElement): Promise<void> {
  // 时长控件搬进「详细编辑」窗（用户令 2026-10-30）：先等卡面入口，点开，再等控件。
  await waitFor(() =>
    expect(container.querySelector('[data-testid="media-node-detail-open"]')).not.toBeNull(),
  );
  fireEvent.click(container.querySelector('[data-testid="media-node-detail-open"]') as HTMLElement);
  await waitFor(() => expect(container.querySelector(CONTROL_SELECTOR)).not.toBeNull());
}

/** 卡面 + 详细编辑窗同屏（Portal 挂 body）⇒ 查询根换成 body（窗里的控件才找得到）。 */
function renderDurationView(element: React.ReactElement) {
  const view = render(element);
  return { ...view, container: document.body };
}

function nodeInFile(file: CanvasFile, id: string): CanvasNode | undefined {
  return file.nodes.find((node) => node.id === id);
}

afterEach(cleanup);

describe("时长这一格长在哪张卡上", () => {
  it(
    "h3_t2v 的视频任务卡 ⇒ 有（两端 4s/15s、数字框显示缺省 5）",
    async () => {
      const { container } = renderDurationView(<DurationCanvas client={makeClient(durationDoc())} />);
      await waitForControl(container);
      const input = container.querySelector(INPUT_SELECTOR) as HTMLInputElement;
      expect(input.value).toBe("5");
      expect(container.textContent).toContain("4s");
      expect(container.textContent).toContain("15s");
    },
    HARNESS_TIMEOUT_MS,
  );

  it(
    "图片卡 ⇒ 没有这一格（有 model_id 也不画：取值集与落点只对 h3_t2v 成立）",
    async () => {
      const { container } = renderDurationView(
        <DurationCanvas client={makeClient(durationDoc())} only="card-image" />,
      );
      await waitFor(() =>
        expect(container.querySelector('[data-testid="canvas-media-node"]')).not.toBeNull(),
      );
      expect(container.querySelector(CONTROL_SELECTOR)).toBeNull();
      // ★ 连带的一条牙：不许留一条**空的分隔线**——本包第一版把分隔线让宿主包一层，
      // 于是每张非时长卡上都多出一道空的横线（实测抓过）。这条断言就是钉它：
      // 卡上每一块带分隔线的块里都得有内容。
      const separatorBlocks = Array.from(
        container.querySelectorAll('[data-testid="canvas-media-node"] [class*="border-rule"]'),
      );
      expect(separatorBlocks.length).toBeGreaterThan(0);
      for (const block of separatorBlocks) {
        expect(block.textContent?.trim()).not.toBe("");
      }
    },
    HARNESS_TIMEOUT_MS,
  );
});

describe("★ 判据：输入 ⇒ 落盘（读 file 断言）", () => {
  it(
    "数字框敲 12 ⇒ 过防抖 ⇒ file 里 data.params.duration ＝ \"12\"（**字符串**）",
    async () => {
      const client = makeClient(durationDoc());
      const { container } = renderDurationView(<DurationCanvas client={client} />);
      await waitForControl(container);

      fireEvent.change(container.querySelector(INPUT_SELECTOR) as HTMLInputElement, {
        target: { value: "12" },
      });

      await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
      const file = client.savedFiles.at(-1);
      if (!file) throw new Error("没有抓到落盘的那份 file");
      const card = nodeInFile(file, CARD_ID);
      const params = card?.data?.params as Record<string, unknown>;

      // ★ 判据本身：落盘那一格的值与形状。
      expect(params.duration).toBe("12");
      // 必须是字符串：执行口 `read_string_record` 只收字符串（数字会被静默丢）。
      expect(typeof params.duration).toBe("string");
      // 合并而不是覆盖：卡上原有的别的工作流参数还在。
      expect(params["140:131.prompt"]).toBe("雨后的城市");
      // 只并进 `data`：节点别的键、别的节点一个不动。
      expect(card?.type).toBe("video");
      expect(card?.data?.model_id).toBe("h3_t2v");
      expect(card?.positions.workflow).toEqual({ x: 0, y: 0 });
      expect(nodeInFile(file, OTHER_ID)?.data).toEqual({ name: "别人", path: "text/b.md" });
    },
    HARNESS_TIMEOUT_MS,
  );

  it(
    "滑杆按一次方向键 ⇒ 落盘下一档（5 → 6），同样是字符串",
    async () => {
      const client = makeClient(durationDoc());
      const { container } = renderDurationView(<DurationCanvas client={client} />);
      await waitForControl(container);

      fireEvent.keyDown(container.querySelector(THUMB_SELECTOR) as Element, {
        key: "ArrowRight",
      });

      await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
      const params = nodeInFile(client.savedFiles.at(-1) as CanvasFile, CARD_ID)?.data
        ?.params as Record<string, unknown>;
      expect(params.duration).toBe("6");
    },
    HARNESS_TIMEOUT_MS,
  );

  it(
    "★ 拖滑杆到最右端 ⇒ 落盘 15（拖拽那一路真的走到盘上，不是只到预览）",
    async () => {
      const client = makeClient(durationDoc());
      const { container } = renderDurationView(<DurationCanvas client={client} />);
      await waitForControl(container);

      // 拖拽路的夹具：真尺寸的框 ＋ 指针捕获（jsdom 欠的两样，见 `sliderDragTestkit`）。
      dragSliderToMax(container.querySelector(THUMB_SELECTOR) as Element);

      await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
      const params = nodeInFile(client.savedFiles.at(-1) as CanvasFile, CARD_ID)?.data
        ?.params as Record<string, unknown>;
      expect(params.duration).toBe("15");
      expect(typeof params.duration).toBe("string");
    },
    HARNESS_TIMEOUT_MS,
  );

  it(
    "坏值不许落盘：数字框敲 99 后失焦 ⇒ 落盘的是夹过界的 15（不是 99）",
    async () => {
      const client = makeClient(durationDoc());
      const { container } = renderDurationView(<DurationCanvas client={client} />);
      await waitForControl(container);
      const input = container.querySelector(INPUT_SELECTOR) as HTMLInputElement;

      fireEvent.change(input, { target: { value: "99" } });
      // 99 不是合法档位 ⇒ 那一下不提交（也不落盘）。
      expect(client.saveCanvas).not.toHaveBeenCalled();
      // ⚠️ `focusOut` 不是 `blur`（React 的 onBlur 委托给冒泡的 focusout）。
      fireEvent.focusOut(input);

      await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
      const params = nodeInFile(client.savedFiles.at(-1) as CanvasFile, CARD_ID)?.data
        ?.params as Record<string, unknown>;
      expect(params.duration).toBe("15");
    },
    HARNESS_TIMEOUT_MS,
  );

  it(
    "★ 初始卡只有旧键 ⇒ 显示旧值；改完落盘只剩 `duration`（端到端双键清零）",
    async () => {
      const client = makeClient(
        durationDoc({ "140:131.prompt": "雨后的城市", "140:133.value": "8" }),
      );
      const { container } = renderDurationView(<DurationCanvas client={client} />);
      await waitForControl(container);
      const input = container.querySelector(INPUT_SELECTOR) as HTMLInputElement;
      // 旧键读时回落：显示 8，不是缺省 5。
      expect(input.value).toBe("8");

      fireEvent.change(input, { target: { value: "12" } });

      await waitFor(() => expect(client.saveCanvas).toHaveBeenCalled());
      const params = nodeInFile(client.savedFiles.at(-1) as CanvasFile, CARD_ID)?.data
        ?.params as Record<string, unknown>;
      expect(params.duration).toBe("12");
      // 旧键必须被删掉：同一落点两个键时，`inject` 按 dict 序后写的静默赢。
      expect("140:133.value" in params).toBe(false);
      expect(params["140:131.prompt"]).toBe("雨后的城市");
    },
    HARNESS_TIMEOUT_MS,
  );
});
