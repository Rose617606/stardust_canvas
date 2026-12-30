/** 「定位到画布节点」的**跨层通道** —— 搜索面住在壳层、画布住在工作台页，
 * 两者之间没有共享状态；这一件是那条唯一的开口（P-25）。
 *
 * ## 为什么需要它（卡点的事实，先读这段）
 *
 * 搜索面早先挂在 `canvas/CanvasView.tsx` 里 ⇒ 只有 `#/workspace` 一页有监听者，
 * 顶栏那颗搜索钮在首页/项目页上"看得见、点了没反应"（P-25 产品红）。
 * 把搜索面提到壳层后，它**拿不到** `useReactFlow()`（`useCanvasFocus` 的依赖），
 * 所以"选中画布结果"不能再直接调 `useCanvasFocus` 的返回函数——必须跨层投递。
 *
 * ## 为什么走 window 事件（选它的理由 ＋ 被否掉的替代）
 *
 * 1. **仓里已有现成同例**：顶栏「支持」面板的对外开口走 `supportPanelChannel.ts`
 *    （`requestSupportPanel` / `useSupportPanelRequests`），机制与本文件逐条同形；
 *    本文件是这条形状的第二个消费者，不是新造第二套。
 * 2. **被否掉的替代①「prop 链」**：`App → AppShell → ShellContent → … → CanvasView`
 *    这条链已被本仓记为不能再走（见 `shell/supportPanelChannel.ts` 头注第 2 条）。
 * 3. **被否掉的替代②「模块级订阅 store」**：为一个节点 id 引一层状态库，
 *    与 `supportPanelChannel` 拒掉它的理由相同（多一件要维护、要测、要按序销毁的机制）。
 *
 * ## 时序：pending 槽（本文件的承重格）
 *
 * 从**非工作台页**点搜索结果时，次序是"先导航、再投递"——导航只是改 hash，
 * 画布要等 React 提交后才挂载 ⇒ **事件必然早于监听者**。只发事件会丢请求，
 * 表现为"跳过去了、但视口没动"。
 *
 * ⇒ 模块级保存**最新**一条请求（`pendingNodeId`，后到覆盖先到——连点两条结果时
 * 只有最后一条算数，与焦点调度器本身的 token 语义一致）；画布挂载时消费。
 * 监听者**在听**时收到事件也把槽清掉，避免下次挂载把旧请求重放一遍。
 *
 * ## 收件方的契约（不变量）
 *
 * 收件方（`canvas/CanvasView.tsx` 的 `CanvasFocusBridge`）只许调**现有**的
 * `useCanvasFocus()`（`createCanvasFocusScheduler` → `fitView`）：
 * - **只挪视口、不选中节点**（`search/useCanvasFocus.ts` 头注
 *   第 1 条：`select` 一路是 `undefined` ⇒ `applyCanvasFocusSelection` 早退），
 *   本通道不许多带"选中"这个参数。
 * - 请求的节点不存在/量不出尺寸时，调度器按既有语义**不做** fit（宁可视口不动，
 *   也不拿 0×0 包围盒去 fit）——本通道不替它兜底导航。
 */

import { useEffect } from "react";

/** 事件名。命名照用仓内既有的 `stardust:` 族（`stardust:open-global-search`）。 */
export const CANVAS_FOCUS_EVENT = "stardust:focus-canvas-node";

/** 挂起槽：只存**最新**一条（见文件头「时序：pending 槽」）。 */
let pendingNodeId: string | null = null;

/** 画布节点的 id 是外部输入（任何脚本都能派同名事件）——先验再收。 */
function isCanvasNodeId(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

/** 派发"定位到画布节点"。调用方负责先导航（若当前不在工作台）。 */
export function requestCanvasNodeFocus(nodeId: string): void {
  if (!isCanvasNodeId(nodeId)) {
    // 不静默（工程底线 7）：正常路径拿不到空 id（画布结果 `data.id` 后端必带），
    // 真走到这里＝上游塑形坏了——说清是什么，别让这一格表现为"点了没反应"。
    console.error("canvas-focus: 拒绝派发空的节点 id", nodeId);
    return;
  }
  pendingNodeId = nodeId;
  window.dispatchEvent(new CustomEvent(CANVAS_FOCUS_EVENT, { detail: nodeId }));
}

/** 取走挂起请求（画布挂载时消费；监听者收到实时事件时也用它清槽）。 */
export function consumePendingCanvasFocus(): string | null {
  const pending = pendingNodeId;
  pendingNodeId = null;
  return pending;
}

/** 监听"定位到画布节点"的请求（收件方挂它，把请求转给 `useCanvasFocus`）。 */
export function useCanvasFocusRequests(onRequest: (nodeId: string) => void): void {
  useEffect(() => {
    const handler = (event: Event): void => {
      const detail: unknown = (event as CustomEvent<unknown>).detail;
      if (!isCanvasNodeId(detail)) {
        console.error("canvas-focus: 收到无法识别的节点 id（期待非空字符串）", detail);
        return;
      }
      // 已经有人收下 ⇒ 清槽，别让下次挂载重放这条旧请求。
      consumePendingCanvasFocus();
      onRequest(detail);
    };
    window.addEventListener(CANVAS_FOCUS_EVENT, handler);
    // 事件早于挂载（从首页/项目页点结果）⇒ 挂载这一刻消费挂起槽，请求不丢。
    const pending = consumePendingCanvasFocus();
    if (pending !== null) onRequest(pending);
    return () => window.removeEventListener(CANVAS_FOCUS_EVENT, handler);
  }, [onRequest]);
}
