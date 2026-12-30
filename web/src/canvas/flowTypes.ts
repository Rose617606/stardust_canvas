/** 画布流类型 —— React Flow 节点/边与画布文档持久化字段的合体。
 *
 * 独立成模块的原因：NodeRegistry（组件注册表）与 useCanvasDocument（接线）
 * 都要用这两个类型；放任何一边都会成环。RF 层多带的只有 `position`（当前视图
 * 坐标），持久化权威始终是 `positions` 全 mode 表。
 */

import type { Edge, Node } from "@xyflow/react";
import type { Position, Size } from "../types/canvas";

export type CanvasFlowNode = Node<Record<string, unknown>> & {
  /** 全 mode 位置表——落盘的权威（sanitize 后按原值写回）。 */
  positions: Record<string, Position>;
  size?: Size;
  sizes?: Record<string, Size>;
  assetId?: string;
  groupId?: string;
  round?: number;
  isEmpty?: boolean;
  meta?: Record<string, unknown>;
};

export type CanvasFlowEdge = Omit<Edge, "type"> & {
  /** 本应用生成的边永远带 type（载入兜底 default，新建恒 default）。 */
  type: string;
  /** Edge 的 data 是必填键；本应用统一给 {}（persist 剪枝后空对象不出网）。 */
  data: Record<string, unknown>;
};
