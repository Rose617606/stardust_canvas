/** 画布拖动对齐 —— React Flow 接线层（几何在 `alignmentGuides.ts`）。
 *
 * 本仓用的是 React Flow v12，没有内部吸附 props。
 * 这里用公开的 `onNodeDrag` 做同一件事：
 *
 * 1. 每次拖动拿被拖节点外接框 + 当前视口内的参照节点；
 * 2. `resolveNodeAlignmentSnap` 算位移与虚线；
 * 3. 有位移就经 `onNodesChange` 写回（与 React Flow 自己那条位置变化同一条路，
 *    `useCanvasDocument.onNodesChange` 负责把 mode 的 position 投影写回）；
 * 4. `onNodeDragStop` 先清虚线，再交给画布控制器做落盘/历史提交。
 *
 * ★ 不改 React Flow 内部、不另建节点 store：位置权威仍是 `controller.nodes`。
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  useStoreApi,
  type NodeChange,
  type OnNodeDrag,
} from "@xyflow/react";
import {
  getAlignmentReferenceIds,
  resolveNodeAlignmentSnap,
  unionAlignmentRect,
  type AlignmentGuide,
  type AlignmentLocks,
  type AlignmentNode,
  type AlignmentRect,
  type AlignmentReference,
} from "./alignmentGuides";
import type { CanvasFlowEdge, CanvasFlowNode } from "./useCanvasDocument";

export interface AlignmentGuideFrame {
  guides: AlignmentGuide[];
  transform: [number, number, number];
}

export interface CanvasAlignmentGuidesOptions {
  enabled: boolean;
  onNodesChange: (changes: NodeChange<CanvasFlowNode>[]) => void;
  onNodeDragStop: () => void;
}

export interface CanvasAlignmentGuides {
  frame: AlignmentGuideFrame;
  onNodeDrag: OnNodeDrag<CanvasFlowNode>;
  onNodeDragStop: () => void;
  clear: () => void;
}

const EMPTY_FRAME: AlignmentGuideFrame = {
  guides: [],
  transform: [0, 0, 1],
};

function readMeasuredSize(node: {
  measured?: { width?: number; height?: number };
  width?: number;
  height?: number;
}): { width: number; height: number } {
  return {
    width: node.measured?.width ?? node.width ?? 0,
    height: node.measured?.height ?? node.height ?? 0,
  };
}

export function useCanvasAlignmentGuides(
  options: CanvasAlignmentGuidesOptions,
): CanvasAlignmentGuides {
  const store = useStoreApi<CanvasFlowNode, CanvasFlowEdge>();
  const [frame, setFrame] = useState<AlignmentGuideFrame>(EMPTY_FRAME);
  const sessionRef = useRef<{
    draggedIdsKey: string;
    referenceIds: string[];
    locks: AlignmentLocks;
  } | null>(null);

  const clear = useCallback((): void => {
    sessionRef.current = null;
    setFrame(EMPTY_FRAME);
  }, []);

  useEffect(() => {
    if (!options.enabled) clear();
  }, [clear, options.enabled]);

  useEffect(() => {
    const onBlur = (): void => clear();
    window.addEventListener("blur", onBlur);
    const unsubscribe = store.subscribe((state, previous) => {
      // 视口一变就清虚线（transform 订阅）。
      if (state.transform !== previous.transform) clear();
    });
    return () => {
      window.removeEventListener("blur", onBlur);
      unsubscribe();
      clear();
    };
  }, [clear, store]);

  const onNodeDrag = useCallback<OnNodeDrag<CanvasFlowNode>>(
    (_event, node, draggedNodes) => {
      if (!options.enabled) {
        clear();
        return;
      }
      const state = store.getState();
      const draggedIds = (draggedNodes.length > 0 ? draggedNodes : [node]).map(
        (dragged) => dragged.id,
      );
      const draggedIdsKey = [...draggedIds].sort().join("|");
      if (sessionRef.current?.draggedIdsKey !== draggedIdsKey) {
        const allNodes: AlignmentNode[] = Array.from(state.nodeLookup.values(), (lookup) => {
          const size = readMeasuredSize(lookup);
          return {
            id: lookup.id,
            parentId: lookup.parentId,
            type: lookup.type,
            hidden: lookup.hidden,
            // 本仓目前没有“折叠组”这一态；保留字段让几何层与数据形状对齐，
            // 将来加折叠态时不用改这里。
            collapsed: false,
            data: lookup.data as { targetId?: unknown } | undefined,
            x: lookup.internals.positionAbsolute.x,
            y: lookup.internals.positionAbsolute.y,
            width: size.width,
            height: size.height,
          };
        });
        sessionRef.current = {
          draggedIdsKey,
          referenceIds: getAlignmentReferenceIds(allNodes, draggedIds),
          locks: {},
        };
      }
      const session = sessionRef.current;
      if (session === null) return;

      const [tx, ty, zoom] = state.transform;
      const viewport = {
        x: -tx / zoom,
        y: -ty / zoom,
        width: state.width / zoom,
        height: state.height / zoom,
      };
      const movingRects: AlignmentRect[] = [];
      for (const id of draggedIds) {
        const lookup = state.nodeLookup.get(id);
        if (lookup === undefined) continue;
        const size = readMeasuredSize(lookup);
        movingRects.push({
          x: lookup.internals.positionAbsolute.x,
          y: lookup.internals.positionAbsolute.y,
          width: size.width,
          height: size.height,
        });
      }
      const movingBounds = unionAlignmentRect(movingRects);
      if (movingBounds === undefined) {
        clear();
        return;
      }

      const references: AlignmentReference[] = [];
      for (const id of session.referenceIds) {
        const lookup = state.nodeLookup.get(id);
        if (lookup === undefined || lookup.hidden) continue;
        const size = readMeasuredSize(lookup);
        references.push({
          id,
          x: lookup.internals.positionAbsolute.x,
          y: lookup.internals.positionAbsolute.y,
          width: size.width,
          height: size.height,
        });
      }

      const result = resolveNodeAlignmentSnap(
        { movingBounds, references, viewport, zoom },
        session.locks,
      );
      session.locks = result.locks;
      setFrame({ guides: result.guides, transform: state.transform });

      if (result.delta.x === 0 && result.delta.y === 0) return;
      const changes: NodeChange<CanvasFlowNode>[] = [];
      for (const id of draggedIds) {
        const lookup = state.nodeLookup.get(id);
        if (lookup === undefined) continue;
        changes.push({
          type: "position",
          id,
          dragging: true,
          position: {
            x: lookup.position.x + result.delta.x,
            y: lookup.position.y + result.delta.y,
          },
        });
      }
      if (changes.length > 0) options.onNodesChange(changes);
    },
    [clear, options, store],
  );

  const onNodeDragStop = useCallback((): void => {
    clear();
    options.onNodeDragStop();
  }, [clear, options]);

  return { frame, onNodeDrag, onNodeDragStop, clear };
}
