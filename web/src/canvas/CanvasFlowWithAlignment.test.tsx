/**
 * `CanvasFlowWithAlignment` 的装配单测（整改单 A-2 ＋ 增量复核接线断言）。
 *
 * 这层做三件事：把 `enabled` 与两个回调交给 hook、把 hook 的 frame 交给 overlay、
 * 把 hook 返回的 `onNodeDrag/onNodeDragStop` 接到 `<ReactFlow>` 上。
 * 拖动逻辑本身由 `useCanvasAlignmentGuides.test.tsx` 与真机脚本各管一段；
 * 这里用 mock 的 hook ＋ mock 的 `ReactFlow` 钉住这三条接线（删任一条即红）。
 */

import { render } from "@testing-library/react";
import { ReactFlowProvider } from "@xyflow/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { CanvasFlowWithAlignment } from "./CanvasFlowWithAlignment";
import type { CanvasAlignmentGuidesOptions } from "./useCanvasAlignmentGuides";

const flowMock = vi.hoisted(() => ({
  /** `<ReactFlow>` 收到的最终 props（含 wrapper 覆盖后的三个回调）。 */
  props: null as null | Record<string, unknown>,
}));

const mock = vi.hoisted(() => ({
  frame: {
    guides: [] as Array<{
      kind: "alignment";
      x1: number;
      y1: number;
      x2: number;
      y2: number;
    }>,
    transform: [0, 0, 1] as [number, number, number],
  },
  options: null as null | {
    enabled: boolean;
    onNodesChange?: unknown;
    onNodeDragStop?: unknown;
  },
  onNodeDrag: vi.fn(),
  onNodeDragStop: vi.fn(),
  clear: vi.fn(),
}));

vi.mock("./useCanvasAlignmentGuides", () => ({
  useCanvasAlignmentGuides: (options: CanvasAlignmentGuidesOptions) => {
    mock.options = options;
    return {
      frame: mock.frame,
      onNodeDrag: mock.onNodeDrag,
      onNodeDragStop: mock.onNodeDragStop,
      clear: mock.clear,
    };
  },
}));

vi.mock("@xyflow/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@xyflow/react")>();
  return {
    ...actual,
    // 捕获 wrapper 传给 ReactFlow 的最终 props（ReactFlowProvider 等仍用真件）。
    ReactFlow: (props: Record<string, unknown>) => {
      flowMock.props = props;
      return <div data-testid="mock-reactflow" />;
    },
  };
});

function renderWrapper(enabled: boolean) {
  const onNodesChange = vi.fn();
  const onNodeDragStop = vi.fn();
  const view = render(
    <ReactFlowProvider>
      <CanvasFlowWithAlignment
        enabled={enabled}
        flowProps={{ nodes: [], edges: [] }}
        onNodesChange={onNodesChange}
        onNodeDragStop={onNodeDragStop}
      />
    </ReactFlowProvider>,
  );
  return { ...view, onNodesChange, onNodeDragStop };
}

describe("CanvasFlowWithAlignment：hook → overlay 的装配", () => {
  beforeEach(() => {
    mock.frame = { guides: [], transform: [0, 0, 1] };
    mock.options = null;
    mock.onNodeDrag.mockClear();
    mock.onNodeDragStop.mockClear();
    mock.clear.mockClear();
    flowMock.props = null;
  });

  it("frame 有虚线 ⇒ overlay 上屏；enabled 与两个回调原样接线（identity）", () => {
    mock.frame = {
      guides: [{ kind: "alignment", x1: 100, x2: 100, y1: 0, y2: 200 }],
      transform: [0, 0, 1],
    };
    const { queryByTestId, onNodesChange, onNodeDragStop } = renderWrapper(true);
    expect(queryByTestId("canvas-alignment-guides")).not.toBeNull();
    expect(mock.options?.enabled).toBe(true);

    const props = flowMock.props;
    expect(props).not.toBeNull();
    // ① wrapper 把 hook 返回的 onNodeDrag/onNodeDragStop 接到 <ReactFlow>
    //    （删 `onNodeDrag={alignment.onNodeDrag}` 或 `onNodeDragStop=…` 任一条，这里红）。
    expect(props?.onNodeDrag).toBe(mock.onNodeDrag);
    expect(props?.onNodeDragStop).toBe(mock.onNodeDragStop);
    // ② 画布的 onNodesChange 原样接给 <ReactFlow>
    expect(props?.onNodesChange).toBe(onNodesChange);
    // ③ 画布的两个回调原样交给 hook（identity，不是包一层新函数）。
    expect(mock.options?.onNodesChange).toBe(onNodesChange);
    expect(mock.options?.onNodeDragStop).toBe(onNodeDragStop);
  });

  it("enabled=false ⇒ 仍把 false 传下去；frame 空时 overlay 不画", () => {
    const { queryByTestId } = renderWrapper(false);
    expect(mock.options?.enabled).toBe(false);
    expect(queryByTestId("canvas-alignment-guides")).toBeNull();
  });
});
