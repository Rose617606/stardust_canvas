/** React Flow 的对齐吸附外壳 —— 把 `useCanvasAlignmentGuides` 接到真拖拽上。
 *
 * 为什么要这一层：React Flow v12 没有内部吸附 props，只能在
 * `<ReactFlow>` 外面包一层，用它的公开 `onNodeDrag` 做对齐吸附。
 *
 * ★ 这个组件必须住在 `<ReactFlowProvider>` **里面**：`useCanvasAlignmentGuides`
 * 要拿 store。`CanvasView` 本体在 provider 外面，所以不能直接在那里调 hook。
 */

import type { ReactNode } from "react";
import {
  ReactFlow,
  type NodeChange,
  type ReactFlowProps,
} from "@xyflow/react";
import type { CanvasFlowEdge, CanvasFlowNode } from "./useCanvasDocument";
import { useCanvasAlignmentGuides } from "./useCanvasAlignmentGuides";
import { CanvasAlignmentGuidesOverlay } from "./CanvasAlignmentGuidesOverlay";

export interface CanvasFlowWithAlignmentProps {
  enabled: boolean;
  flowProps: ReactFlowProps<CanvasFlowNode, CanvasFlowEdge>;
  onNodesChange: (changes: NodeChange<CanvasFlowNode>[]) => void;
  onNodeDragStop: () => void;
  children?: ReactNode;
}

export function CanvasFlowWithAlignment({
  enabled,
  flowProps,
  onNodesChange,
  onNodeDragStop,
  children,
}: CanvasFlowWithAlignmentProps) {
  const alignment = useCanvasAlignmentGuides({
    enabled,
    onNodesChange,
    onNodeDragStop,
  });
  return (
    <>
      <ReactFlow<CanvasFlowNode, CanvasFlowEdge>
        {...flowProps}
        onNodesChange={onNodesChange}
        onNodeDrag={alignment.onNodeDrag}
        onNodeDragStop={alignment.onNodeDragStop}
      >
        {children}
      </ReactFlow>
      <CanvasAlignmentGuidesOverlay frame={alignment.frame} />
    </>
  );
}
