/** 「按节点改尺寸」那一口的注入点 —— 用户**拖角缩放卡片**之后的写回缝。
 *
 * 与 `nodeDataWrite.ts` 完全同一条理由：媒体节点由 React Flow 按 nodeTypes 渲染，
 * 拿不到 `CanvasView` 手里的 controller，只能走 context 注入。实现是
 * `useCanvasDocument` 的 `updateNodeSize`（改本地 → 80ms 防抖 → 队列 ＋ 撤销条目）。
 *
 * 契约：
 * - 回 `true` = 命中那个节点，`size` 与 RF 的 `width/height` 已改，且已入队落盘；
 * - 回 `false` = **一格没动**（节点不在，或尺寸不是有限正数）。
 *
 * 缺省 `null` ⇒ 调用方（`MediaNode` 的 `NodeResizer`）整件不画——降级，不是撒谎：
 * 画一个拖完存不上的缩放框比不画更坏（同 `nodeDataWrite` 的 Why）。
 */

import { createContext, useContext } from "react";

/** 写回尺寸：`true` = 落上了（且已入队落盘），`false` = 一格没动。 */
export type UpdateNodeSizeFn = (
  nodeId: string,
  size: { width: number; height: number },
) => boolean;

const NodeSizeWriteContext = createContext<UpdateNodeSizeFn | null>(null);

export const NodeSizeWriteProvider = NodeSizeWriteContext.Provider;

export function useUpdateNodeSize(): UpdateNodeSizeFn | null {
  return useContext(NodeSizeWriteContext);
}
