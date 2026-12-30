/** 画布双击层的接线单测。
 *
 * 复现 `CanvasShell` 的两条判据（该段在打包产物里按函数名可搜，转述）：
 * - `isPaneClick`：目标是 `.react-flow__pane` 里的、且**不是** `.react-flow__node` /
 *   `.react-flow__nodesselection`；
 * - `handlePaneDoubleClick`：有选中节点就**不开菜单**；坐标走
 *   `screenToFlowPosition`（画布坐标给节点落点，屏幕坐标给菜单位置）。
 *
 * 测的是接线本身：真 provider、真 `screenToFlowPosition`，只把 ReactFlow 的实例换成
 * 假 DOM / 真 ReactFlow 两种（视用例而定）。
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { CanvasPaneDoubleClick } from "./CanvasPaneDoubleClick";

function renderWithProvider(children: React.ReactNode): HTMLElement {
  const { container } = render(<ReactFlowProvider>{children}</ReactFlowProvider>);
  return container;
}

describe("CanvasPaneDoubleClick", () => {
  afterEach(() => {
    cleanup();
  });

  it("双击画布空白：以屏幕坐标调 onPaneDoubleClick（identity 变换下画布坐标=屏幕坐标）", () => {
    const onPaneDoubleClick = vi.fn();
    const container = renderWithProvider(
      <CanvasPaneDoubleClick onPaneDoubleClick={onPaneDoubleClick}>
        <div className="react-flow__pane" data-testid="pane">
          pane
        </div>
      </CanvasPaneDoubleClick>,
    );
    const pane = container.querySelector('[data-testid="pane"]') as HTMLElement;

    fireEvent.dblClick(pane, { clientX: 240, clientY: 160 });

    expect(onPaneDoubleClick).toHaveBeenCalledTimes(1);
    expect(onPaneDoubleClick).toHaveBeenCalledWith(
      { x: 240, y: 160 },
      { x: 240, y: 160 },
    );
  });

  it("双击节点 / 框选层：不开菜单（isPaneClick 的两条排除）", () => {
    const onPaneDoubleClick = vi.fn();
    const container = renderWithProvider(
      <CanvasPaneDoubleClick onPaneDoubleClick={onPaneDoubleClick}>
        <div className="react-flow__pane">
          <div className="react-flow__node" data-testid="node">
            node
          </div>
          <div className="react-flow__nodesselection" data-testid="selection" />
        </div>
      </CanvasPaneDoubleClick>,
    );

    fireEvent.dblClick(container.querySelector('[data-testid="node"]') as HTMLElement);
    fireEvent.dblClick(container.querySelector('[data-testid="selection"]') as HTMLElement);

    expect(onPaneDoubleClick).not.toHaveBeenCalled();
  });

  it("画布外（菜单按钮等）双击：不开菜单", () => {
    const onPaneDoubleClick = vi.fn();
    const container = renderWithProvider(
      <CanvasPaneDoubleClick onPaneDoubleClick={onPaneDoubleClick}>
        <div className="react-flow__pane" data-testid="pane" />
        <button type="button" data-testid="outside">
          outside
        </button>
      </CanvasPaneDoubleClick>,
    );

    fireEvent.dblClick(container.querySelector('[data-testid="outside"]') as HTMLElement);

    expect(onPaneDoubleClick).not.toHaveBeenCalled();
  });

  it("有节点被选中时双击空白：不开菜单（沿用 handlePaneDoubleClick 的选中闸）", () => {
    const onPaneDoubleClick = vi.fn();
    const { container, rerender } = render(
      <ReactFlowProvider>
        <CanvasPaneDoubleClick onPaneDoubleClick={onPaneDoubleClick}>
          <ReactFlow
            nodes={[
              {
                id: "selected-node",
                type: "text",
                position: { x: 0, y: 0 },
                data: {},
                selected: true,
              },
            ]}
            edges={[]}
            // 与生产同环境：双击缩放必须关。默认 true 时 React Flow 会吞掉
            // dblclick，本用例曾因此假绿——handler 从未执行，not.toHaveBeenCalled 恒真。
            zoomOnDoubleClick={false}
          />
        </CanvasPaneDoubleClick>
      </ReactFlowProvider>,
    );
    const pane = container.querySelector(".react-flow__pane") as HTMLElement;

    fireEvent.dblClick(pane, { clientX: 240, clientY: 160 });

    expect(onPaneDoubleClick).not.toHaveBeenCalled();

    // 正向对照：同一夹具解除选中后必须走到回调——证明 handler 在本环境下确实可达。
    rerender(
      <ReactFlowProvider>
        <CanvasPaneDoubleClick onPaneDoubleClick={onPaneDoubleClick}>
          <ReactFlow nodes={[]} edges={[]} zoomOnDoubleClick={false} />
        </CanvasPaneDoubleClick>
      </ReactFlowProvider>,
    );
    fireEvent.dblClick(
      container.querySelector(".react-flow__pane") as HTMLElement,
      { clientX: 240, clientY: 160 },
    );

    expect(onPaneDoubleClick).toHaveBeenCalledTimes(1);
  });

  it("双击画布空白：清掉双击产生的文字选区（清选区接线）", () => {
    const onPaneDoubleClick = vi.fn();
    const removeAllRanges = vi.fn();
    const getSelectionSpy = vi
      .spyOn(window, "getSelection")
      .mockReturnValue({ removeAllRanges } as unknown as Selection);
    try {
      const container = renderWithProvider(
        <CanvasPaneDoubleClick onPaneDoubleClick={onPaneDoubleClick}>
          <div className="react-flow__pane" data-testid="pane">
            pane
          </div>
        </CanvasPaneDoubleClick>,
      );
      const pane = container.querySelector('[data-testid="pane"]') as HTMLElement;

      fireEvent.dblClick(pane, { clientX: 240, clientY: 160 });

      expect(onPaneDoubleClick).toHaveBeenCalledTimes(1);
      expect(removeAllRanges).toHaveBeenCalledTimes(1);
    } finally {
      getSelectionSpy.mockRestore();
    }
  });
});
