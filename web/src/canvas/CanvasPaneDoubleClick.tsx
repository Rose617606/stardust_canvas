/**
 * 画布空白双击层：包住 ReactFlow 的外壳 div。
 *
 * React Flow v12 没有 pane 级双击回调，所以由这一层统一收 `dblclick`，把事件
 * 目标分成三类：画布空白（交给回调）、节点与框选层（忽略）、画布外元素（忽略）。
 * 画布上存在选中节点时，空白双击同样忽略——避免与选中态的交互互相踩。
 *
 * 本组件必须渲染在 `ReactFlowProvider` 之内：`getNodes` 与
 * `screenToFlowPosition` 都来自 `useReactFlow()`，而 `CanvasView` 的顶层在
 * provider 之外，因此这里独立成件。
 */

import { useCallback, type ReactNode } from "react";
import { useReactFlow } from "@xyflow/react";

export interface CanvasPaneDoubleClickProps {
  children: ReactNode;
  /** 双击空白画布（且没有选中节点）时回调：画布坐标（节点落点）+ 屏幕坐标（菜单位置）。 */
  onPaneDoubleClick: (
    flowPosition: { x: number; y: number },
    screenPosition: { x: number; y: number },
  ) => void;
}

/** 判定双击目标时用到的 React Flow 类名，取值与库渲染出的 DOM 一致。 */
const TARGET_CLASS_NAMES = {
  pane: ".react-flow__pane",
  node: ".react-flow__node",
  nodeSelection: ".react-flow__nodesselection",
} as const;

/** 选中闸只关心这一位状态，无需依赖完整的节点类型。 */
type NodeSelectionFlag = { readonly selected?: boolean };

/**
 * 判断目标是否落在"画布空白"上。
 *
 * 次序固定：先确认在 pane 内，再依次排除节点与框选层。先验 pane 能尽早挡掉
 * 画布外的元素；`closest` 只存在于 Element，非 DOM 目标（document 等）直接
 * 判否，避免抛错。
 */
function isBlankCanvasTarget(target: unknown): boolean {
  if (!(target instanceof Element)) return false;
  if (target.closest(TARGET_CLASS_NAMES.pane) === null) return false;
  if (target.closest(TARGET_CLASS_NAMES.node) !== null) return false;
  if (target.closest(TARGET_CLASS_NAMES.nodeSelection) !== null) return false;
  return true;
}

/** 画布上是否至少有一个节点处于选中态。 */
function hasSelectedNode(nodes: readonly NodeSelectionFlag[]): boolean {
  return nodes.some((node) => node.selected === true);
}

/** 双击会顺带选中文字；开菜单前先清掉，免得页面上残留一块高亮。 */
function discardDoubleClickSelection(): void {
  const selection = window.getSelection();
  if (selection !== null) {
    selection.removeAllRanges();
  }
}

export function CanvasPaneDoubleClick({
  children,
  onPaneDoubleClick,
}: CanvasPaneDoubleClickProps): React.JSX.Element {
  const reactFlowInstance = useReactFlow();

  const handleDoubleClick = useCallback(
    (event: React.MouseEvent<HTMLDivElement>): void => {
      if (!isBlankCanvasTarget(event.target)) return;
      if (hasSelectedNode(reactFlowInstance.getNodes())) return;

      event.preventDefault.call(event);
      discardDoubleClickSelection();

      const screenPosition = { x: event.clientX, y: event.clientY };
      onPaneDoubleClick(
        reactFlowInstance.screenToFlowPosition(screenPosition),
        screenPosition,
      );
    },
    [onPaneDoubleClick, reactFlowInstance],
  );

  return (
    <div className="canvas-pane-double-click-layer" onDoubleClick={handleDoubleClick}>
      {children}
    </div>
  );
}
