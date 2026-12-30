/**
 * `useCanvasAlignmentGuides` 的接线单测（整改单 A-2）。
 *
 * 为什么这样测：jsdom 没有布局，真拖 React Flow 拿不到 measured/视口尺寸；
 * 但这条链的**判据不在 DOM 布局**，而在"store 里的框 → resolveNodeAlignmentSnap →
 * frame → overlay → 松手清空"。所以这里把 store 的 `nodeLookup/width/height/transform`
 * 按 React Flow 的内部契约直接喂进去，走 hook 的真实入口 `onNodeDrag`。
 *
 * 真机那一半在 `verify-alignment-geometry.mjs`（取证脚本，不入本仓）
 *（独立 Chromium，判 SVG 尺寸与可见性）——两层各管一段，互不替代。
 */

import { useEffect, useState } from "react";
import { act, render, waitFor } from "@testing-library/react";
import {
  ReactFlowProvider,
  useStoreApi,
  type NodeChange,
} from "@xyflow/react";
import { describe, expect, it, vi } from "vitest";
import { CanvasAlignmentGuidesOverlay } from "./CanvasAlignmentGuidesOverlay";
import { useCanvasAlignmentGuides } from "./useCanvasAlignmentGuides";
import type { CanvasFlowNode } from "./useCanvasDocument";

function internalNode(
  id: string,
  rect: { x: number; y: number; width: number; height: number },
  extra: Record<string, unknown> = {},
) {
  return {
    id,
    type: "text",
    parentId: undefined,
    hidden: false,
    data: {},
    position: { x: rect.x, y: rect.y },
    internals: { positionAbsolute: { x: rect.x, y: rect.y } },
    measured: { width: rect.width, height: rect.height },
    width: rect.width,
    height: rect.height,
    ...extra,
  };
}

const MOVING = internalNode("moving", { x: 104, y: 100, width: 50, height: 50 });
const REFERENCE = internalNode("ref", { x: 100, y: 200, width: 100, height: 100 });

interface HarnessProps {
  enabled: boolean;
  onNodesChange: (changes: NodeChange<CanvasFlowNode>[]) => void;
  onNodeDragStop: () => void;
}

function Harness({ enabled, onNodesChange, onNodeDragStop }: HarnessProps) {
  const store = useStoreApi();
  const [ready, setReady] = useState(false);
  const alignment = useCanvasAlignmentGuides({
    enabled,
    onNodesChange,
    onNodeDragStop,
  });

  useEffect(() => {
    store.setState({
      width: 800,
      height: 600,
      transform: [0, 0, 1],
      nodeLookup: new Map([
        ["moving", MOVING],
        ["ref", REFERENCE],
      ]) as never,
    });
    setReady(true);
  }, [store]);

  if (!ready) return null;
  return (
    <>
      <button
        data-testid="drag"
        onClick={() =>
          alignment.onNodeDrag(
            {} as never,
            MOVING as never,
            [MOVING] as never,
          )
        }
      />
      <button data-testid="stop" onClick={() => alignment.onNodeDragStop()} />
      <button
        data-testid="move-viewport"
        onClick={() => store.setState({ transform: [10, 10, 1] })}
      />
      <CanvasAlignmentGuidesOverlay frame={alignment.frame} />
    </>
  );
}

function renderHarness(enabled: boolean) {
  const onNodesChange = vi.fn<(changes: NodeChange<CanvasFlowNode>[]) => void>();
  const onNodeDragStop = vi.fn<() => void>();
  const view = render(
    <ReactFlowProvider>
      <Harness
        enabled={enabled}
        onNodesChange={onNodesChange}
        onNodeDragStop={onNodeDragStop}
      />
    </ReactFlowProvider>,
  );
  return { ...view, onNodesChange, onNodeDragStop };
}

describe("useCanvasAlignmentGuides：拖动 → frame → overlay → 松手清空", () => {
  it("左锚点 4px 内 ⇒ 出虚线、位置写回、松手清空并回调", async () => {
    const { getByTestId, queryByTestId, onNodesChange, onNodeDragStop } =
      renderHarness(true);
    await waitFor(() => expect(getByTestId("drag")).toBeTruthy());

    act(() => {
      getByTestId("drag").click();
    });

    // frame 有虚线 ⇒ overlay 真的画出来（不是只有 state）。
    await waitFor(() =>
      expect(queryByTestId("canvas-alignment-guides")).not.toBeNull(),
    );
    const lines = queryByTestId("canvas-alignment-guides")?.querySelectorAll("line");
    expect(lines?.length).toBeGreaterThan(0);
    // 吸附位移 −4 走 onNodesChange 写回（与 React Flow 自己那条位置变化同一条路）。
    expect(onNodesChange).toHaveBeenCalledTimes(1);
    const changes = onNodesChange.mock.calls[0][0] as Array<{
      type: string;
      id: string;
      position: { x: number; y: number };
    }>;
    expect(changes).toEqual([
      { type: "position", id: "moving", dragging: true, position: { x: 100, y: 100 } },
    ]);

    // 松手：overlay 消失、画布控制器收到 onNodeDragStop。
    act(() => {
      getByTestId("stop").click();
    });
    await waitFor(() => expect(queryByTestId("canvas-alignment-guides")).toBeNull());
    expect(onNodeDragStop).toHaveBeenCalledTimes(1);
  });

  it("enabled=false ⇒ 不吸附、不画线、不写回", async () => {
    const { getByTestId, queryByTestId, onNodesChange } = renderHarness(false);
    await waitFor(() => expect(getByTestId("drag")).toBeTruthy());

    act(() => {
      getByTestId("drag").click();
    });

    expect(queryByTestId("canvas-alignment-guides")).toBeNull();
    expect(onNodesChange).not.toHaveBeenCalled();
  });

  it("视口变化 ⇒ 清掉旧虚线（transform 订阅）", async () => {
    const { getByTestId, queryByTestId } = renderHarness(true);
    await waitFor(() => expect(getByTestId("drag")).toBeTruthy());

    act(() => {
      getByTestId("drag").click();
    });
    await waitFor(() =>
      expect(queryByTestId("canvas-alignment-guides")).not.toBeNull(),
    );

    act(() => {
      getByTestId("move-viewport").click();
    });
    await waitFor(() => expect(queryByTestId("canvas-alignment-guides")).toBeNull());
  });
});
