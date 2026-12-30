/** 贴纸卡的**真画布集成测**（2026-10-17 注册贴纸节点） —— 最强的那一层：
 * 注册进 `NodeRegistry` 之后，盘上一张 `type: "sticker"` 的节点要真的以**贴纸卡**
 * 上屏，而不是 React Flow 的默认节点框。
 *
 * 判据六条（缺一条都不算"注册成功"）：
 * 1. `.react-flow__node-sticker` 存在（`type` 进到了 React Flow 且 `nodeTypes` 命中）；
 * 2. 内部有 `[data-testid="canvas-sticker-node"]`（命中的是**我方组件**，不是默认框）；
 * 3. `role="img"` 的可访问名是 `"Sticker sticker-approved"`（读得到 brandId）；
 * 4. 内部 `<img>` 的 src 等于 `getStickerAsset(...).src`、`draggable="false"`；
 * 5. 内部没有 emoji 文本（资产支不画兜底字）；
 * 6. ★ **不出现 `react-flow__node-default`**——这才是"不是回落默认框"的真判据。
 *
 * 与 `CanvasView.group.test.tsx` 同一套环境垫片（`canvasTestkit.ts`）：jsdom 没有
 * 排版引擎，React Flow 要的测量/矩阵能力全靠它。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { getStickerAsset } from "../nodes/stickerAssets";
import { installLayoutShim } from "./canvasTestkit";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

/** 一张贴纸（`brandId` 命中内建资产；尺寸 56×56）。 */
function stickerCanvas(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "s1",
        type: "sticker",
        positions: { workflow: { x: 40, y: 40 } },
        size: { width: 56, height: 56 },
        data: { brandId: "sticker-approved", rotation: 0 },
      },
    ],
    edges: [],
  };
}

function makeClient(initial: CanvasFile): CanvasDocumentClient & {
  saveCanvas: ReturnType<typeof vi.fn>;
} {
  return {
    getCanvas: vi.fn(async () => structuredClone(initial)),
    saveCanvas: vi.fn(async (_file: CanvasFile): Promise<SaveResult> => ({ ok: true })),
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

/** 真 React Flow 挂载 + 测量 + 水合；全量并行跑时 jsdom 会吃几十秒（先例＝建组集成测）。 */
const INTEGRATION_TIMEOUT_MS = 20_000;

describe("CanvasView · 贴纸卡上屏（注册 sticker 节点）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it(
    "盘上一张 sticker 节点 ⇒ 以贴纸卡上屏（不是 React Flow 默认框）",
    async () => {
      const client = makeClient(stickerCanvas());
      const { container } = renderCanvas(client);

      // ① type 进到了 React Flow 且 nodeTypes 命中。
      await waitFor(
        () => expect(container.querySelector(".react-flow__node-sticker")).not.toBeNull(),
        { timeout: INTEGRATION_TIMEOUT_MS },
      );

      const nodeElement = container.querySelector<HTMLElement>(".react-flow__node-sticker")!;

      // ② 内部是**我方组件**。
      const sticker = nodeElement.querySelector<HTMLElement>(
        '[data-testid="canvas-sticker-node"]',
      );
      expect(sticker).not.toBeNull();
      expect(sticker!.getAttribute("data-action-ui-id")).toBe("canvas.sticker-node");

      // ③ 可访问名读得到 brandId。
      expect(screenGetSticker(nodeElement)).toBe(sticker);

      // ④ 资产图：src 指向内建资产、draggable=false。
      const img = sticker!.querySelector("img");
      expect(img).not.toBeNull();
      expect(img!.getAttribute("src")).toBe(getStickerAsset("sticker-approved")!.src);
      expect(img!.getAttribute("draggable")).toBe("false");

      // ⑤ 资产支不画 emoji 兜底文本。
      expect(sticker!.textContent).toBe("");

      // ⑥ ★ 真判据：整块画布上不出现默认节点框。
      expect(container.querySelector(".react-flow__node-default")).toBeNull();
    },
    INTEGRATION_TIMEOUT_MS,
  );
});

/** `role="img"` + 可访问名的查询（单独抽出来，断言点读起来就是"读屏读到了什么"）。 */
function screenGetSticker(scope: HTMLElement): HTMLElement | null {
  return (
    [...scope.querySelectorAll<HTMLElement>('[role="img"]')].find(
      (element) => element.getAttribute("aria-label") === "Sticker sticker-approved",
    ) ?? null
  );
}
