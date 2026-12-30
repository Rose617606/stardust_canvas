/** UX-14（2026-11-02）：生成完成「连接亮起 → 作品落卡」的**一次**反馈 —— 接缝牙。
 *
 * 验的是真行为（不是"函数被调了"）：
 * 1. 服务端推来「新增媒体卡＋指向它的新边」的增量帧 ⇒ 那条边与那张卡**当场**挂反馈类；
 * 2. `GENERATION_ARRIVAL_MS` 后类名**自动摘掉**（只播一次、不常驻）；
 * 3. `prefers-reduced-motion: reduce` ⇒ **不挂**动画类（直达终态）；
 * 4. 只新增文本卡（不是作品）⇒ 不触发。
 *
 * 注帧通道与 `CanvasView.serverChange.test.tsx` 同一条（mock `./canvasSocket` 交出
 * `onMessage`；真 WebSocket 在 jsdom 里惰性）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, waitFor } from "@testing-library/react";

import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import { GENERATION_ARRIVAL_EDGE_CLASS, GENERATION_ARRIVAL_MS, GENERATION_ARRIVAL_NODE_CLASS } from "./generationArrival";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

const socketCapture = vi.hoisted(() => {
  let onMessage: ((message: unknown) => void) | null = null;
  return {
    setOnMessage: (handler: ((message: unknown) => void) | null): void => {
      onMessage = handler;
    },
    getOnMessage: (): ((message: unknown) => void) | null => onMessage,
  };
});

vi.mock("./canvasSocket", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./canvasSocket")>();
  return {
    ...actual,
    CanvasSocket: vi.fn().mockImplementation(function CanvasSocketMock(
      this: unknown,
      options: {
        onMessage: (message: unknown) => void;
        onConnectionChange?: (connected: boolean) => void;
      },
    ) {
      socketCapture.setOnMessage(options.onMessage);
      return { connect: vi.fn(), disconnect: vi.fn() };
    }),
  };
});

const INTEGRATION_TIMEOUT_MS = 20_000;

function canvasWithSource(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "src-1",
        type: "image",
        positions: { workflow: { x: 0, y: 0 } },
        assetId: "a1",
        data: { path: "image/source.png", name: "source.png" },
      },
    ],
    edges: [],
  };
}

function canvasWithResult(): CanvasFile {
  const doc = canvasWithSource();
  doc.nodes.push({
    id: "result-1",
    type: "image",
    positions: { workflow: { x: 320, y: 0 } },
    assetId: "a9",
    data: { path: "image/result.png", name: "result.png" },
  });
  doc.edges.push({ id: "e1", source: "src-1", target: "result-1", type: "default" });
  return doc;
}

function canvasWithTextResult(): CanvasFile {
  const doc = canvasWithSource();
  doc.nodes.push({
    id: "text-1",
    type: "text",
    positions: { workflow: { x: 320, y: 0 } },
    data: { content: "不是作品" },
  });
  doc.edges.push({ id: "e1", source: "src-1", target: "text-1", type: "default" });
  return doc;
}

function makeClient(initial: CanvasFile): CanvasDocumentClient & {
  setCanvas: (next: CanvasFile) => void;
} {
  let current = initial;
  return {
    getCanvas: vi.fn(async (): Promise<CanvasFile> => structuredClone(current)),
    saveCanvas: vi.fn(async (): Promise<SaveResult> => ({ ok: true })),
    setCanvas: (next: CanvasFile) => {
      current = next;
    },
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

function renderCanvas(client: CanvasDocumentClient): HTMLElement {
  const registry = registerDefaultNodes(new NodeRegistry());
  const { container } = render(
    <CanvasView
      registry={registry}
      client={client}
      createTextNode={noopCreateTextNode()}
      generationTaskClient={noopGenerationTaskClient()}
    />,
  );
  return container;
}

/** 注一帧「生成完成」的增量：新增结果卡＋来源边。
 *
 * `changeOrigin` 缺省 `generation`（真生成）；传 `user`/`null` 造 P-387 的
 * "同样的形状、不同的来路"那一格。 */
function emitResultArrival(
  sequence: number,
  options: { textOnly?: boolean; changeOrigin?: "generation" | "user" | null } = {},
): void {
  const handler = socketCapture.getOnMessage();
  if (handler === null) throw new Error("socket 还没挂上");
  const changeOrigin =
    options.changeOrigin === undefined ? "generation" : options.changeOrigin;
  act(() => {
    handler({
      type: "canvas_updated",
      ...(changeOrigin === null ? {} : { changeOrigin }),
      sequence,
      addedNodes: [
        {
          id: options.textOnly === true ? "text-1" : "result-1",
          type: options.textOnly === true ? "text" : "image",
          positions: { workflow: { x: 320, y: 0 } },
          ...(options.textOnly === true ? {} : { assetId: "a9" }),
          data: { path: "image/result.png", name: "result.png" },
        },
      ],
      addedEdges: [
        {
          id: "e1",
          source: "src-1",
          target: options.textOnly === true ? "text-1" : "result-1",
          type: "default",
        },
      ],
      updatedNodes: [],
      removedEdgeIds: [],
    });
  });
}

describe("UX-14 生成完成反馈", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it(
    "落卡帧 ⇒ 边与卡当场挂反馈类，GENERATION_ARRIVAL_MS 后自动摘掉",
    async () => {
      const client = makeClient(canvasWithSource());
      const container = renderCanvas(client);
      await waitFor(() => expect(socketCapture.getOnMessage()).not.toBeNull());
      await waitFor(() =>
        expect(container.querySelector('[data-id="src-1"]')).not.toBeNull(),
      );

      client.setCanvas(canvasWithResult());
      emitResultArrival(1);

      await waitFor(() => {
        const edge = container.querySelector('[data-id="e1"]');
        expect(edge).not.toBeNull();
        expect(edge?.classList.contains(GENERATION_ARRIVAL_EDGE_CLASS)).toBe(true);
      });
      const nodeWrapper = container.querySelector('[data-id="result-1"]');
      expect(nodeWrapper?.classList.contains(GENERATION_ARRIVAL_NODE_CLASS)).toBe(true);

      // 只播一次：到时自动摘类（窗口给足，避免 CI 抖动）。
      await waitFor(
        () => {
          const edge = container.querySelector('[data-id="e1"]');
          expect(edge?.classList.contains(GENERATION_ARRIVAL_EDGE_CLASS) ?? false).toBe(false);
          const node = container.querySelector('[data-id="result-1"]');
          expect(node?.classList.contains(GENERATION_ARRIVAL_NODE_CLASS) ?? false).toBe(false);
        },
        { timeout: GENERATION_ARRIVAL_MS + 1500 },
      );
    },
    INTEGRATION_TIMEOUT_MS,
  );

  it(
    "prefers-reduced-motion: reduce ⇒ 不挂动画类（直达终态）",
    async () => {
      const original = window.matchMedia;
      window.matchMedia = ((query: string) =>
        ({
          matches: query.includes("prefers-reduced-motion: reduce"),
          media: query,
          onchange: null,
          addListener: () => {},
          removeListener: () => {},
          addEventListener: () => {},
          removeEventListener: () => {},
          dispatchEvent: () => false,
        }) as unknown as MediaQueryList) as unknown as typeof window.matchMedia;

      const client = makeClient(canvasWithSource());
      const container = renderCanvas(client);
      await waitFor(() => expect(socketCapture.getOnMessage()).not.toBeNull());
      await waitFor(() =>
        expect(container.querySelector('[data-id="src-1"]')).not.toBeNull(),
      );

      client.setCanvas(canvasWithResult());
      emitResultArrival(1);

      await waitFor(() => expect(container.querySelector('[data-id="e1"]')).not.toBeNull());
      const edge = container.querySelector('[data-id="e1"]');
      const node = container.querySelector('[data-id="result-1"]');
      expect(edge?.classList.contains(GENERATION_ARRIVAL_EDGE_CLASS) ?? false).toBe(false);
      expect(node?.classList.contains(GENERATION_ARRIVAL_NODE_CLASS) ?? false).toBe(false);

      if (original === undefined) {
        // @ts-expect-error jsdom 无此 API，恢复"缺失"这一档
        delete window.matchMedia;
      } else {
        window.matchMedia = original;
      }
    },
    INTEGRATION_TIMEOUT_MS,
  );

  it(
    "只新增文本卡（不是作品落卡）⇒ 不触发",
    async () => {
      const client = makeClient(canvasWithSource());
      const container = renderCanvas(client);
      await waitFor(() => expect(socketCapture.getOnMessage()).not.toBeNull());
      await waitFor(() =>
        expect(container.querySelector('[data-id="src-1"]')).not.toBeNull(),
      );
      client.setCanvas(canvasWithTextResult());
      emitResultArrival(1, { textOnly: true });
      await waitFor(() => expect(container.querySelector('[data-id="e1"]')).not.toBeNull());
      const edge = container.querySelector('[data-id="e1"]');
      expect(edge?.classList.contains(GENERATION_ARRIVAL_EDGE_CLASS) ?? false).toBe(false);
    },
    INTEGRATION_TIMEOUT_MS,
  );

  it(
    "P-387：同样形状但 changeOrigin=user（跨窗口粘贴）⇒ 卡与边照合并，但不闪",
    async () => {
      const client = makeClient(canvasWithSource());
      const container = renderCanvas(client);
      await waitFor(() => expect(socketCapture.getOnMessage()).not.toBeNull());
      await waitFor(() =>
        expect(container.querySelector('[data-id="src-1"]')).not.toBeNull(),
      );

      client.setCanvas(canvasWithResult());
      emitResultArrival(1, { changeOrigin: "user" });

      // 帧照样被就地合并（不闪 ≠ 不更新）。
      await waitFor(() => expect(container.querySelector('[data-id="e1"]')).not.toBeNull());
      const edge = container.querySelector('[data-id="e1"]');
      const node = container.querySelector('[data-id="result-1"]');
      expect(edge?.classList.contains(GENERATION_ARRIVAL_EDGE_CLASS) ?? false).toBe(false);
      expect(node?.classList.contains(GENERATION_ARRIVAL_NODE_CLASS) ?? false).toBe(false);
    },
    INTEGRATION_TIMEOUT_MS,
  );
});
