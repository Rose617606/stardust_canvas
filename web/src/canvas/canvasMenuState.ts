/** 右键菜单／工具条的**判据＋原因**单一事实源（P-409，2026-11-04 e1 接缝判据）。
 *
 * 契约（e1 点名）：
 * - 每个可点动作产出 `{ enabled, reason }`；`enabled === false` 时 `reason` 必须非空。
 * - `reason` 是**给用户看的那句话**：可点＝"这条做什么"，不可点＝"为什么是灰的"。
 * - 渲染层（`CanvasPaneMenu` / `NodeContextMenu` / `GroupToolbar`）**只显示**这两格，
 *   不许在 JSX 里另写一套 `if (!canUndo)` / `if (!canGroup)` 的判据与文案。
 *
 * 建组的可点判据只有一份：`groupNodes.ts` 的 `canGroup`。本文件只做两件事：
 * ① 把判据结果翻译成 reason；② 决定右键菜单"这一次要动手的是谁"（在选中集里 ⇒
 * 整个选中集；不在 ⇒ 只算右键的那一个）。原因的**分档**与 `canGroup` 共用同一份
 * `countGroupSelection` 分诊，避免"判据说能点、原因说不行"的脱钩。
 */

import { canGroup, countGroupSelection, type GroupSelectionCandidate } from "./groupNodes";
import {
  CANVAS_REDO_EMPTY_HINT,
  CANVAS_REDO_HINT,
  CANVAS_UNDO_EMPTY_HINT,
  CANVAS_UNDO_HINT,
} from "../undo/undoConstants";

/** 一个动作的显示状态（e1 约定的统一形状）。 */
export interface CanvasMenuActionState {
  enabled: boolean;
  /** `enabled=false` 时必有；`enabled=true` 时是"这条做什么"的悬停说明。 */
  reason: string | null;
}

/** 右键空白画布那张菜单的两条（撤销／重做）。 */
export interface CanvasPaneMenuState {
  undo: CanvasMenuActionState;
  redo: CanvasMenuActionState;
}

/** 撤销／重做：判据（canUndo/canRedo，来自撤销栈）→ 显示状态。 */
export function resolveCanvasPaneMenuState(input: {
  canUndo: boolean;
  canRedo: boolean;
}): CanvasPaneMenuState {
  return {
    undo: input.canUndo
      ? { enabled: true, reason: CANVAS_UNDO_HINT }
      : { enabled: false, reason: CANVAS_UNDO_EMPTY_HINT },
    redo: input.canRedo
      ? { enabled: true, reason: CANVAS_REDO_HINT }
      : { enabled: false, reason: CANVAS_REDO_EMPTY_HINT },
  };
}

/** 两个建组入口（工具条 / 右键菜单）——可点说明的措辞按入口分。 */
export type GroupEntrySurface = "toolbar" | "node-menu";

/** 可点时的说明：工具条要说清"它作用于当前选中集 + 两种多选手法"；右键菜单说清"作用于选中的节点"。 */
export const GROUP_TOOLBAR_ENABLED_HINT =
  "把选中的 2 个以上节点收进一组（Ctrl+点击或框选都能多选）";
export const GROUP_MENU_ENABLED_HINT = "把当前选中的节点收进一组。";

/** 不可点的四档原因（分档与 `canGroup` 共用同一份分诊，见 `disabledGroupReason`）。 */
export const GROUP_EMPTY_SELECTION_REASON =
  "先多选 2 个以上不在组里的节点（Ctrl+点击或框选都能多选），再建组。";
export const GROUP_NOT_ENOUGH_REASON =
  "建组至少要 2 个不在组里的节点（已在组里的不算）；可先用 Ctrl+点击或框选多选。";
export const GROUP_ALREADY_GROUPED_REASON = "选中的节点都已在组里，不能再建组。";
export const GROUP_NOT_IN_SELECTION_REASON =
  "右键的节点不在选中范围里：先多选 2 个以上节点（Ctrl+点击或框选），再右键其中任意一个。";

/** 不可点的原因——**只在这一处**按分诊档位翻译成一句话。
 *
 * 分档（`countGroupSelection` 与 `canGroup` 同源）：
 * - 空集 ⇒ 先多选；
 * - 有 1 个可进组、不够 2 个 ⇒ 补选；
 * - 一个可进组的都没有（全是组／已在组里的孩子）⇒ 都已在组里。
 * ★ 不含"右键节点不在选中集"那一档——那是右键入口自己的适用条件，见
 *   `resolveNodeGroupMenuState`。 */
export function disabledGroupReason(targets: readonly GroupSelectionCandidate[]): string {
  if (targets.length === 0) return GROUP_EMPTY_SELECTION_REASON;
  const { outsiders } = countGroupSelection(targets);
  // 走到这里的条件是 `canGroup === false` ⇒ 可进组的外散节点最多 1 个：
  // 0 个＝全是组／已在组里的孩子；1 个＝还差一个。
  return outsiders === 0 ? GROUP_ALREADY_GROUPED_REASON : GROUP_NOT_ENOUGH_REASON;
}

/** 工具条 / 右键菜单共用的建组判据：`canGroup` 一份。 */
export function resolveGroupActionState(
  targets: readonly GroupSelectionCandidate[],
  surface: GroupEntrySurface,
): CanvasMenuActionState {
  if (canGroup(targets)) {
    return {
      enabled: true,
      reason: surface === "toolbar" ? GROUP_TOOLBAR_ENABLED_HINT : GROUP_MENU_ENABLED_HINT,
    };
  }
  return { enabled: false, reason: disabledGroupReason(targets) };
}

/** 右键节点菜单的完整结果：显示状态 ＋ **这一次要动手的节点 id**（同源，避免两处各算一份）。 */
export interface NodeGroupMenuState extends CanvasMenuActionState {
  targetNodeIds: readonly string[];
}

/** 右键节点菜单：先在"选中集 / 只右键这一个"之间定目标，再用 `canGroup` 判。
 *
 * 适用条件（P-409 说清楚的那一格）：
 * - 右键的节点**在**选中集里 ⇒ 作用于整个选中集；
 * - **不在** ⇒ 只算它自己（单个节点 `canGroup` 必假 ⇒ 灰态并说明要先多选）。 */
export function resolveNodeGroupMenuState(input: {
  nodes: readonly GroupSelectionCandidate[];
  selectedIds: readonly string[];
  rightClickedNodeId: string;
}): NodeGroupMenuState {
  const rightClickedInSelection = input.selectedIds.includes(input.rightClickedNodeId);
  const targetIds = rightClickedInSelection ? input.selectedIds : [input.rightClickedNodeId];
  const targetIdSet = new Set(targetIds);
  const targets = input.nodes.filter((node) => targetIdSet.has(node.id));
  const targetNodeIds = targets.map((node) => node.id);

  if (canGroup(targets)) {
    return { enabled: true, reason: GROUP_MENU_ENABLED_HINT, targetNodeIds };
  }
  return {
    enabled: false,
    reason: rightClickedInSelection
      ? disabledGroupReason(targets)
      : GROUP_NOT_IN_SELECTION_REASON,
    targetNodeIds,
  };
}
