/**
 * 桩层哨兵 · 画布夹具（真 `CanvasView` ＋ 假 client）—— canvas 域哨兵共用。
 *
 * 形状照 src/canvas 既有测试（`CanvasView.group.test.tsx` / `useCanvasDocument.conflict.test.tsx`），
 * 精简为哨兵所需。**被测照走真代码**（纪律 #32：夹具只搭外部面，不替被测撑腰——
 * 这里搭的是"服务端那一侧"的假面，画布本体全是真的）。
 */
import { render } from "@testing-library/react";
import { vi } from "vitest";

import { CanvasView } from "@/canvas/CanvasView";
import type { CreateTextNodeFn } from "@/canvas/createTextNodeApi";
import type { GenerationTaskClient } from "@/canvas/generationTaskApi";
import { NodeRegistry } from "@/canvas/NodeRegistry";
import type { CanvasDocumentClient } from "@/canvas/useCanvasDocument";
import type { MediaLibrary } from "@/upload/mediaLibrary";
import type { NodeOpsClient } from "@/nodes/nodeOpsApi";
import { registerDefaultNodes } from "@/nodes/registerDefaultNodes";
import type { CanvasFile, SaveResult } from "@/types/canvas";

export interface HarnessCanvasClient extends CanvasDocumentClient {
  getCanvas: ReturnType<typeof vi.fn>;
  saveCanvas: ReturnType<typeof vi.fn>;
  /** 历次保存收到的文档（「保存洗数据」类判据的检查点）。 */
  savedFiles: CanvasFile[];
  /** 换掉"服务端那份"（模拟别的写者 / 服务端建卡）。 */
  setCanvas: (next: CanvasFile) => void;
}

export function makeCanvasClient(initial: CanvasFile): HarnessCanvasClient {
  const savedFiles: CanvasFile[] = [];
  let current = initial;
  const saveCanvas = vi.fn(async (file: CanvasFile): Promise<SaveResult> => {
    savedFiles.push(structuredClone(file));
    return { ok: true };
  });
  return {
    getCanvas: vi.fn(async () => structuredClone(current)),
    saveCanvas,
    savedFiles,
    setCanvas: (next: CanvasFile) => {
      current = next;
    },
  };
}

export function makeNoopCreateTextNode(): CreateTextNodeFn {
  return vi.fn<CreateTextNodeFn>(async () => ({
    nodeId: "nobody",
    assetId: "nobody",
    path: "nobody.md",
    contentLength: 1,
    created: true,
  }));
}

export function makeNoopGenerationTaskClient(): GenerationTaskClient {
  return {
    listWorkflows: vi.fn(async () => []),
    createGenerationTask: vi.fn(async () => ({ nodeId: "nobody" })),
  };
}

/** 节点操作面（7 条口）的桩：**未接的口被走到就响亮报错**——不静默回空
 *（工程底线 7；本哨兵不该走到那几条，走到了就是覆盖假设有误）。 */
export function makeNodeOpsClient(overrides: Partial<NodeOpsClient> = {}): NodeOpsClient {
  const notWired =
    (methodName: string) =>
    async (): Promise<never> => {
      throw new Error(`桩层未接 nodeOps.${methodName}（本哨兵不该走到这条口）`);
    };
  return {
    deleteNodes: notWired("deleteNodes"),
    // 占位卡清理（P0，2026-10-27）：与上面七条同一处置——本哨兵不该走到它。
    cleanupPlaceholder: notWired("cleanupPlaceholder"),
    splitSubImages: notWired("splitSubImages"),
    writeTableNode: notWired("writeTableNode"),
    createFileNode: notWired("createFileNode"),
    addNode: notWired("addNode"),
    applyEdits: notWired("applyEdits"),
    revertEdits: notWired("revertEdits"),
    ...overrides,
  };
}

export interface RenderCanvasViewOptions {
  /** 节点操作面桩（缺省＝`CanvasView` 自建的真客户端——只有走到建表/删卡等口才会用到）。 */
  nodeOpsClient?: NodeOpsClient;
  /** 媒体库三件（列资产/传文件/建媒体卡）；缺省＝CanvasView 自建（真网关基址）。 */
  mediaLibrary?: MediaLibrary;
}

export function renderCanvasView(
  client: CanvasDocumentClient,
  createTextNode: CreateTextNodeFn = makeNoopCreateTextNode(),
  options: RenderCanvasViewOptions = {},
): { container: HTMLElement; createTextNode: CreateTextNodeFn } {
  const registry = registerDefaultNodes(new NodeRegistry());
  const { container } = render(
    <CanvasView
      registry={registry}
      client={client}
      createTextNode={createTextNode}
      generationTaskClient={makeNoopGenerationTaskClient()}
      nodeOpsClient={options.nodeOpsClient}
      mediaLibrary={options.mediaLibrary}
    />,
  );
  return { container, createTextNode };
}

/** 文档工厂 · 组（B-8 用）：一个已有组 g0（200×200，带 size/sizes）＋ 两个孩子。
 * 形状照 `CanvasView.group.test.tsx` 的 `groupableCanvas` 精简（去掉外散 t1/t2）。 */
export function canvasWithGroup(): CanvasFile {
  return {
    version: 1,
    mode: "workflow",
    nodes: [
      {
        id: "g0",
        type: "group",
        positions: { workflow: { x: 0, y: 0 } },
        size: { width: 200, height: 200 },
        sizes: { workflow: { width: 200, height: 200 } },
        data: {},
      },
      {
        id: "c1",
        type: "image",
        positions: { workflow: { x: 20, y: 40 } },
        parentId: "g0",
        data: { name: "丙" },
      },
    ],
    edges: [],
  };
}
