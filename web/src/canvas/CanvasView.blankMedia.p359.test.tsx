/** CanvasView × P-359（根 P-271）：双击空白 → 媒体屏 → **新建空白卡**（不选文件）。
 *
 * 为什么单开一份（不并进 `CanvasView.test.tsx`）：本包在**独立 worktree** 上跑，
 * 这份环境没有装 `@codemirror/*`（`web/node_modules` 是残装：147 包、无 CodeMirror），
 * 而 `TextNode` → `TextFullscreen` → `CodeMirrorSourceEditor` 是静态 import ⇒
 * `CanvasView.test.tsx` 在本机**整个文件 import 期就红**，一行测不到。
 * 这里只把 `TextNode` 换成空组件（它不是本组被测物；文本节点这条链由
 * `CanvasView.test.tsx` 与 `TextNode.*` 在完整安装的机器上守），其余（真 CanvasView、
 * 真 controller、真 MediaNode、真落盘队列）都照真件跑。
 *
 * 判据三条（对应 e1「不选文件也能建节点」）：
 * ① 空卡上屏、是空卡脸（不是"路径缺失"那张错误脸）；
 * ② 随**常规落盘**进 canvas.json（type/坐标/isEmpty/无 assetId）；
 * ③ 水合前动手 ⇒ 响亮拒绝（mode 为 null 时不许拿空节点表去落盘）。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { CanvasView } from "./CanvasView";
import { NodeRegistry } from "./NodeRegistry";
import { registerDefaultNodes } from "../nodes/registerDefaultNodes";
import type { CanvasDocumentClient } from "./useCanvasDocument";
import type { CanvasFile, SaveResult } from "../types/canvas";
import type { CreateTextNodeFn } from "./createTextNodeApi";
import type { GenerationTaskClient } from "./generationTaskApi";
import type { MediaLibrary } from "../upload/mediaLibrary";

// 只为本文件摘掉 CodeMirror 的静态依赖（见文件头）。
vi.mock("../nodes/TextNode", () => ({
  TextNode: () => null,
}));

const FLOW_WIDTH = 800;
const FLOW_HEIGHT = 600;
const NODE_WIDTH = 160;
const NODE_HEIGHT = 80;
const ADD_NODE_MENU_SELECTOR = '[data-action-ui-id="canvas.add-node-menu"]';

class LayoutResizeObserver implements ResizeObserver {
  private readonly callback: ResizeObserverCallback;
  private readonly notified = new Set<Element>();

  constructor(callback: ResizeObserverCallback) {
    this.callback = callback;
  }

  observe(target: Element): void {
    if (this.notified.has(target)) return;
    this.notified.add(target);
    const rect = target.getBoundingClientRect();
    const contentRect = {
      x: rect.x,
      y: rect.y,
      top: rect.top,
      left: rect.left,
      right: rect.right,
      bottom: rect.bottom,
      width: rect.width,
      height: rect.height,
      toJSON: () => ({}),
    };
    this.callback([{ target, contentRect } as unknown as ResizeObserverEntry], this);
  }

  unobserve(target: Element): void {
    this.notified.delete(target);
  }

  disconnect(): void {
    this.notified.clear();
  }
}

class DOMMatrixReadOnlyShim {
  readonly m22: number;

  constructor(transform?: string) {
    const scale = /scale\(([-0-9.]+)\)/.exec(transform ?? "");
    const matrix = /matrix\(([^)]+)\)/.exec(transform ?? "");
    this.m22 = scale ? Number(scale[1]) : matrix ? Number(matrix[1].split(",")[3]) : 1;
  }
}

function installLayoutShim(): void {
  vi.stubGlobal("ResizeObserver", LayoutResizeObserver);
  vi.stubGlobal("DOMMatrixReadOnly", DOMMatrixReadOnlyShim);
  Element.prototype.getBoundingClientRect = function getBoundingClientRect(this: Element): DOMRect {
    const isFlow = this.classList?.contains("react-flow");
    const isNode = this.classList?.contains("react-flow__node");
    const width = isFlow ? FLOW_WIDTH : isNode ? NODE_WIDTH : 0;
    const height = isFlow ? FLOW_HEIGHT : isNode ? NODE_HEIGHT : 0;
    return {
      x: 0,
      y: 0,
      top: 0,
      left: 0,
      right: width,
      bottom: height,
      width,
      height,
      toJSON: () => ({}),
    } as DOMRect;
  };
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
    configurable: true,
    get(this: HTMLElement): number {
      const isFlow = this.classList?.contains("react-flow");
      const isNode = this.classList?.contains("react-flow__node");
      return isFlow ? FLOW_WIDTH : isNode ? NODE_WIDTH : 0;
    },
  });
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
    configurable: true,
    get(this: HTMLElement): number {
      const isFlow = this.classList?.contains("react-flow");
      const isNode = this.classList?.contains("react-flow__node");
      return isFlow ? FLOW_HEIGHT : isNode ? NODE_HEIGHT : 0;
    },
  });
}

function emptyCanvas(): CanvasFile {
  return { version: 1, mode: "workflow", nodes: [], edges: [] };
}

function makeClient(initial: CanvasFile): CanvasDocumentClient & {
  getCanvas: ReturnType<typeof vi.fn>;
  saveCanvas: ReturnType<typeof vi.fn>;
} {
  return {
    getCanvas: vi.fn(async () => initial),
    saveCanvas: vi.fn(async (): Promise<SaveResult> => ({ ok: true })),
  };
}

function noopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

function makeMediaLibrary(): MediaLibrary {
  return {
    listAssets: vi.fn(async () => [{ assetId: "a1", path: "image/alpha.png", name: "alpha.png" }]),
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
    importExternal: vi.fn(async () => ({ imported: [], errors: [] })),
    importUrls: vi.fn(async () => ({ imported: [], errors: [] })),
  };
}

async function findAddNodeMenu(): Promise<HTMLElement> {
  return waitFor(() => {
    const menu = document.querySelector(ADD_NODE_MENU_SELECTOR);
    expect(menu, "建节点菜单没出现").not.toBeNull();
    return menu as HTMLElement;
  });
}

function renderCanvas(client: CanvasDocumentClient, mediaLibrary: MediaLibrary) {
  return render(
    <CanvasView
      registry={registerDefaultNodes(new NodeRegistry())}
      client={client}
      createTextNode={vi.fn<CreateTextNodeFn>()}
      generationTaskClient={noopGenerationTaskClient()}
      mediaLibrary={mediaLibrary}
    />,
  );
}

async function openImageScreen(container: HTMLElement): Promise<HTMLElement> {
  fireEvent.dblClick(container.querySelector(".react-flow__pane") as HTMLElement, {
    clientX: 200.4,
    clientY: 150.6,
  });
  const menu = await findAddNodeMenu();
  fireEvent.click(await within(menu).findByText("图片"));
  await within(menu).findByText("alpha.png");
  return menu;
}

describe("CanvasView · P-359：双击空白建空白媒体卡（不选文件）", () => {
  beforeEach(() => {
    installLayoutShim();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("双击空白 → 图片 → 新建空白卡：空卡上屏（image/isEmpty/无 assetId）＋随常规落盘进 canvas.json", async () => {
    const client = makeClient(emptyCanvas());
    const mediaLibrary = makeMediaLibrary();
    const { container } = renderCanvas(client, mediaLibrary);

    await waitFor(() => expect(client.getCanvas).toHaveBeenCalledTimes(1));
    const menu = await openImageScreen(container);

    fireEvent.click(within(menu).getByText("新建空白卡"));

    // ① 卡上屏，且是**空卡脸**——不是"路径缺失/文件不在工作区"那张错误脸。
    await waitFor(() => expect(container.querySelectorAll(".react-flow__node")).toHaveLength(1));
    expect(screen.getByText("空白图片卡")).toBeInTheDocument();
    expect(container.querySelector('[data-testid="media-node-face-empty"]')).not.toBeNull();
    expect(container.querySelector('[data-testid="media-node-face-missing-path"]')).toBeNull();
    // 与 2→1 连线加工用的是**同一张媒体卡**：左右两个 Handle 都在（能接上游、能出下游）。
    const card = container.querySelector('[data-testid="canvas-media-node"]');
    expect(card).not.toBeNull();
    expect(card!.parentElement?.querySelectorAll(".react-flow__handle")).toHaveLength(2);

    // ② 成功即关菜单（与文本/生成任务/挑资产同一个节奏）。
    await waitFor(() => {
      expect(screen.queryByText("添加节点")).not.toBeInTheDocument();
    });

    // ③ 常规落盘：canvas.json 里多一张空白卡（坐标取整、有 isEmpty 哨兵、没有资产身份）。
    await waitFor(() => {
      const calls = (client.saveCanvas as unknown as { mock: { calls: [CanvasFile][] } }).mock.calls;
      expect(calls.length).toBeGreaterThan(0);
      const file = calls.at(-1)?.[0];
      expect(file).toBeDefined();
      const blank = file!.nodes.find((node) => node.data?.name === "空白图片卡");
      expect(blank).toBeDefined();
      expect(blank!.type).toBe("image");
      expect(blank!.id.length).toBeGreaterThan(0);
      expect(blank!.positions.workflow).toEqual({ x: 200, y: 151 });
      expect(blank!.isEmpty).toBe(true);
      expect(blank).not.toHaveProperty("assetId");
      // `size` 在 jsdom 里会被 RF 的尺寸回写改成垫片量值（160×80，见本文件的
      // `getBoundingClientRect` 垫片）——尺寸本身的判据在 `blankMediaNode.test.ts` 的
      // 单测里（350×350 那一档），这里只钉"落盘的是一张空卡、坐标对、没有资产身份"。
    });

    // ④ 选文件/建卡那两条 HTTP 链一格没动（不是拿它们冒充空卡）。
    expect(mediaLibrary.uploadFile).not.toHaveBeenCalled();
    expect(mediaLibrary.createMediaNode).not.toHaveBeenCalled();
  });

  it("画布还没读完 ⇒ 不建卡：菜单留在原地、错误写清原因（不拿空节点表去落盘）", async () => {
    const client: CanvasDocumentClient = {
      // 永不合拢：钉住"水合前 mode 为 null"那一格。
      getCanvas: vi.fn(() => new Promise<CanvasFile>(() => {})),
      saveCanvas: vi.fn(async (): Promise<SaveResult> => ({ ok: true })),
    };
    const mediaLibrary = makeMediaLibrary();
    const { container } = renderCanvas(client, mediaLibrary);

    const menu = await openImageScreen(container);
    fireEvent.click(within(menu).getByText("新建空白卡"));

    await waitFor(() => {
      expect(within(menu).getByRole("alert")).toBeInTheDocument();
    });
    expect(within(menu).getByRole("alert").textContent).toContain("画布还没读完");
    expect(container.querySelectorAll(".react-flow__node")).toHaveLength(0);
    expect(client.saveCanvas).not.toHaveBeenCalled();
    // 失败不关菜单（还能再试，或改选文件）。
    expect(screen.getByText("添加节点")).toBeInTheDocument();
  });
});
