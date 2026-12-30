/**
 * P-124 回归（第 1 格）：媒体卡 201 后到 GET 之间**不许**发全量 `POST /api/canvas`。
 *
 * 现场（E 盘记录-16 §一，后端逐字）：
 *
 *     19:46:57,652  POST /api/canvas/media-node 201
 *     19:46:57,671  POST /api/canvas            409   ← 页面手里那份落后
 *
 * ★ P-162（2026-10-22）：两块导入入口已从 UI 撤下，本件改走剩下的**用户真实入口**：
 * 双击画布空白 → 「图片」→ 点资产行。`CanvasView.handleCreateMediaNode` 建完媒体卡后
 * 走 `pullForUserAction`（GET-only、从不 POST）；本测试先把 `saveCanvas` 做成
 * 「一被调用就 409」，再断言它**一次都没被调用**。
 *
 * 判据：
 * - `saveCanvas` 调用 0 次（＝没有全量 POST，也就没有 409）；
 * - 媒体卡 `rf__node-media-1` 上屏；
 * - 不出现冲突横幅。
 *
 * 第二格（own-card 上下文）：建卡后这一拉没读回来时，本页压着的那笔改动随后保存 409，
 * own-card 上下文保留在 `data-conflict-context` 上；★ P-440 第三笔起：own-card 这一档
 * **有判定字段**，保留专属说明（「已建卡：画布已被这次建卡更新过…」）；其他/未知来源
 * 用事实口径两行。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, waitFor, within } from "@testing-library/react";
import { createEvent } from "@testing-library/dom";

import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { CanvasSaveError } from "../api/canvasClient";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import { installLayoutShim } from "./canvasTestkit";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { MediaLibrary } from "../upload/mediaLibrary";
import type { MediaAssetOption } from "../upload/mediaKinds";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";

const INTEGRATION_TIMEOUT_MS = 20_000;
const MENU_SELECTOR = '[data-action-ui-id="canvas.add-node-menu"]';
const SAVE_ERROR_SELECTOR = '[data-testid="canvas-save-error"]';

/** 菜单媒体那屏唯一可点的一行（P-162 之后建媒体卡只剩这个 UI 入口）。 */
const PICKABLE_ASSET: MediaAssetOption = {
  assetId: "a9",
  path: "image/photo.png",
  name: "photo.png",
};

function canvasWithTextNode(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
    ],
    edges: [],
  };
}

function canvasWithMediaCard(): CanvasFile {
  const doc = canvasWithTextNode();
  doc.nodes.push({
    id: "media-1",
    type: "image",
    positions: { workflow: { x: 300, y: 300 } },
    assetId: "a1",
    data: { path: "image/imported.png", name: "imported.png" },
  });
  return doc;
}

function makeClient(initial: CanvasFile): CanvasDocumentClient & {
  getCanvas: ReturnType<typeof vi.fn>;
  saveCanvas: ReturnType<typeof vi.fn>;
  setCanvas: (next: CanvasFile) => void;
} {
  let current = initial;
  const getCanvas = vi.fn(async (): Promise<CanvasFile> => structuredClone(current));
  const saveCanvas = vi.fn(async (): Promise<SaveResult> => ({ ok: true }));
  return {
    getCanvas,
    saveCanvas,
    setCanvas: (next: CanvasFile) => {
      current = next;
    },
  };
}

function destructiveRejection(): CanvasSaveError {
  return new CanvasSaveError(
    409,
    "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
    "Canvas save was rejected because graph elements disappeared without an authorized deletion operation.",
  );
}

function makeMediaLibrary(overrides: Partial<MediaLibrary> = {}): MediaLibrary {
  return {
    listAssets: vi.fn(async () => [PICKABLE_ASSET]),
    uploadFile: vi.fn(async () => ({
      relative: "photo.png",
      path: "photo.png",
      staged: false,
      assetId: "a9",
    })),
    createMediaNode: vi.fn(async () => ({
      nodeId: "media-1",
      assetId: "a1",
      assetType: "image",
      reused: false,
    })),
    importExternal: vi.fn(async () => ({
      imported: [{ assetId: "a1", path: "image/imported.png" }],
      errors: [],
    })),
    importUrls: vi.fn(async () => ({ imported: [], errors: [] })),
    ...overrides,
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

function renderCanvas(client: CanvasDocumentClient, mediaLibrary: MediaLibrary): HTMLElement {
  const registry = registerDefaultNodes(new NodeRegistry());
  const { container } = render(
    <CanvasView
      registry={registry}
      client={client}
      createTextNode={noopCreateTextNode()}
      generationTaskClient={noopGenerationTaskClient()}
      mediaLibrary={mediaLibrary}
    />,
  );
  return container;
}

/** 真·别的写者那一档的控制组：两个文本节点 → 选中 → 工具条「分组」→ 保存 409。 */
function groupableCanvas(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      { id: "t1", type: "text", positions: { workflow: { x: 0, y: 0 } }, data: { name: "甲" } },
      { id: "t2", type: "text", positions: { workflow: { x: 400, y: 0 } }, data: { name: "乙" } },
    ],
    edges: [],
  };
}

function mouseEventWithView(
  type: "mousedown" | "mouseup",
  element: HTMLElement,
  init: MouseEventInit,
): MouseEvent {
  const event = (
    type === "mousedown" ? createEvent.mouseDown(element, init) : createEvent.mouseUp(element, init)
  ) as MouseEvent;
  // jsdom 的 `MouseEventInit` 不收 `view`（见 `CanvasView.group.test.tsx` 模块头），
  // 而 d3-drag 要它两回 ⇒ 造完事件再遮只读 getter。
  Object.defineProperty(event, "view", { value: window, configurable: true });
  return event;
}

function pressNode(container: HTMLElement, id: string, multi = false): void {
  if (multi) fireEvent.keyDown(document, { key: "Control", ctrlKey: true });
  const element = container.querySelector(`[data-testid="rf__node-${id}"]`);
  if (!(element instanceof HTMLElement)) throw new Error(`没找到节点元素：${id}`);
  const init = { button: 0, ctrlKey: multi };
  fireEvent(element, mouseEventWithView("mousedown", element, init));
  fireEvent(window, mouseEventWithView("mouseup", element, init));
  fireEvent.click(element, { ctrlKey: multi });
}

function toolbarButton(): HTMLButtonElement | null {
  return document.querySelector('[data-action-ui-id="canvas.group-button"]');
}

/** ★ 2026-10-27：剩下的建媒体卡入口——底栏「图片」→ 菜单直达媒体屏 → 点资产行。 */
async function pickMediaAsset(container: HTMLElement): Promise<void> {
  // 就绪前工具栏在禁用支（另一组 DOM 元素）——先等整条就绪，再重新取按钮。
  await waitFor(() =>
    expect(
      container
        .querySelector('[data-action-ui-id="canvas.toolbar"]')
        ?.getAttribute("data-canvas-ready"),
    ).toBe("true"),
  );
  const button = container.querySelector('[data-action-ui-id="canvas.toolbar-add-image"]');
  if (!(button instanceof HTMLElement)) throw new Error("底栏「图片」钮不在");
  fireEvent.click(button);
  const menu = await waitFor(() => {
    const element = document.querySelector(MENU_SELECTOR);
    if (!(element instanceof HTMLElement)) throw new Error("添加节点菜单没出现");
    return element;
  });
  fireEvent.click(await within(menu).findByText(PICKABLE_ASSET.name));
}

beforeEach(() => {
  installLayoutShim();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("P-124 · 第 1 格：媒体卡建卡链不许先发全量 POST", () => {
  it("选资产建卡 201 后只 GET、不 POST；无 409；卡上屏", async () => {
    const client = makeClient(canvasWithTextNode());
    let conflicts = 0;
    client.saveCanvas.mockImplementation(async () => {
      conflicts += 1;
      throw destructiveRejection();
    });
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => {
        client.setCanvas(canvasWithMediaCard());
        return { nodeId: "media-1", assetId: "a1", assetType: "image", reused: false };
      }),
    });

    const container = renderCanvas(client, mediaLibrary);
    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );
    // 让真 React Flow 把尺寸量回来（与 `useCanvasDocument.conflict.test.tsx` 同一条
    // 承重前提：没有这一格，页面那份与基线相同，`buildAndEnqueue` 会是 noop）。
    await new Promise((resolve) => setTimeout(resolve, 0));

    await pickMediaAsset(container);

    await waitFor(() => expect(mediaLibrary.createMediaNode).toHaveBeenCalledTimes(1));
    // 走的是点中的那一行（不是别的资产）；落点必须是取整后的画布坐标（写侧 `@IsInt()`）。
    const createArgs = vi.mocked(mediaLibrary.createMediaNode).mock.calls[0]?.[0];
    expect(createArgs?.assetPath).toBe(PICKABLE_ASSET.path);
    // `position` 在协议里可选（不给就由后端自己算），但本链**必须**带落点——
    // 显式守卫：既让类型收窄，也在「没传落点」时给出比 TypeError 更清楚的失败原因。
    const createPosition = createArgs?.position;
    if (createPosition === undefined) {
      throw new Error("createMediaNode 未收到 position（本轮期望带落点建卡）");
    }
    expect(Number.isInteger(createPosition.x)).toBe(true);
    expect(Number.isInteger(createPosition.y)).toBe(true);

    // 卡必须上屏（只拉不落盘那条路应把服务端建的那张卡拉回来）。
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-media-1"]')).not.toBeNull(),
    );

    // ★ 目标断言（采样点放在卡上屏之后）：201 之后到 GET 之间不许有全量 POST。
    // 当前未修产品：`refreshCanvas` 走 `refreshIfChanged`，这里会是 1 次。
    expect(
      client.saveCanvas,
      "媒体卡 201 后仍发了全量 POST /api/canvas（期望 0 次）",
    ).not.toHaveBeenCalled();
    expect(conflicts, "本链触发了 409（期望 0 次）").toBe(0);

    // 不出现冲突横幅。
    const banner = container.querySelector(SAVE_ERROR_SELECTOR);
    expect(banner).toBeNull();
  }, INTEGRATION_TIMEOUT_MS);
});

describe("P-124 · 第 4 格：上下文标记（真·其他写者控制组）", () => {
  it("真·其他写者 409 保留 other-writer 上下文（文案统一为事实口径，不冒充「已建卡」）", async () => {
    const client = makeClient(groupableCanvas());
    client.saveCanvas.mockRejectedValue(
      new CanvasSaveError(
        409,
        "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
        "Canvas save was rejected because graph elements disappeared without an authorized deletion operation.",
      ),
    );
    const mediaLibrary = makeMediaLibrary();

    const container = renderCanvas(client, mediaLibrary);
    await waitFor(() =>
      expect(container.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );
    pressNode(container, "t1");
    pressNode(container, "t2", true);
    await waitFor(() => expect(toolbarButton()).not.toBeNull());
    fireEvent.click(toolbarButton()!);

    const banner = await waitFor(() => {
      const found = container.querySelector(SAVE_ERROR_SELECTOR);
      if (!(found instanceof HTMLElement)) throw new Error("保存冲突横幅没出现");
      return found;
    });

    // ★ P-440 第二笔：文案统一为事实口径（来源三档暂不做）；
    // 「不是 own-card」这个上下文仍由 data-* 保留，供将来有判定字段时使用。
    expect(banner.getAttribute("data-conflict-context")).toBe("other-writer");
    expect(banner.textContent ?? "").toContain("服务器上有新的修改");
    expect(banner.textContent ?? "").toContain("你的修改还没有保存");
    expect(banner.textContent ?? "").not.toContain("已建卡");
    // ★ 可见出口也要有第二条腿（e1：按钮文案原本只有 p258 一条牙在守）。
    expect(within(banner).getByText("稍后处理")).not.toBeNull();
    expect(within(banner).queryByText("知道了")).toBeNull();
  }, INTEGRATION_TIMEOUT_MS);
});

describe("P-124 · 第 4 格：建卡后没读回来→队列 409→own-card 横幅", () => {
  it("建卡后这一拉失败、本页压着改动，队列 409 保留 own-card 专属说明", async () => {
    const client = makeClient(groupableCanvas());
    client.saveCanvas.mockRejectedValue(destructiveRejection());
    let container: HTMLElement | null = null;
    const mediaLibrary = makeMediaLibrary({
      createMediaNode: vi.fn(async () => {
        // 让出这一拍再动手：本 mock 是在「点资产行」那一次 React 事件派发里被调起的，
        // 同一栈里再派发选中/分组事件会被 React 的事件批处理吞掉（工具栏不出现）。
        // 真机时序上本地改动也发生在建卡回执之后，不发生在同一次点击里。
        await new Promise((resolve) => setTimeout(resolve, 0));
        // 建卡回执到达时，用户刚好在画布上做了一个未落盘的本地改动（分组）——
        // 这是 grid 3/4 的真实时序：卡已在盘上，本页压着本地改动。
        pressNode(container as HTMLElement, "t1");
        pressNode(container as HTMLElement, "t2", true);
        await waitFor(() => expect(toolbarButton()).not.toBeNull());
        fireEvent.click(toolbarButton()!);
        return { nodeId: "media-1", assetId: "a1", assetType: "image", reused: false };
      }),
    });

    container = renderCanvas(client, mediaLibrary);
    await waitFor(() =>
      expect(container!.querySelector('[data-testid="rf__node-t1"]')).not.toBeNull(),
    );
    // 让建卡后那一发 GET 没读回来（网络失败）：卡已建成、本页压着的改动原样保留
    // ⇒ own-card 上下文不被清除，随后那笔改动的 409 必须按「已建卡」报。
    await new Promise((resolve) => setTimeout(resolve, 0));
    client.getCanvas.mockRejectedValueOnce(new Error("network down"));

    await pickMediaAsset(container);
    await waitFor(() => expect(mediaLibrary.createMediaNode).toHaveBeenCalledTimes(1));

    const banner = await waitFor(() => {
      const found = container!.querySelector(SAVE_ERROR_SELECTOR);
      if (!(found instanceof HTMLElement)) throw new Error("保存冲突横幅没出现");
      return found;
    });

    // ★ P-440 第三笔：own-card 这一档**有判定字段**（`causedByOwnCardCreate`），
    // 保留专属说明，别并进中性事实口径；其他/未知来源仍说事实。
    expect(banner.getAttribute("data-conflict-context")).toBe("own-card-create");
    expect(banner.textContent ?? "").toContain(
      "已建卡：画布已被这次建卡更新过（不是别的写入者）。重新加载可对齐最新画布，未保存的修改将丢失。",
    );
    expect(banner.textContent ?? "").not.toContain("服务器上有新的修改");
  }, INTEGRATION_TIMEOUT_MS);
});
