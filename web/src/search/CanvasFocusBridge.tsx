/** 跨层焦点请求的收件方 —— 必须挂在 `<ReactFlowProvider>` 里面（P-25）。
 *
 * ## 为什么需要这一小件
 *
 * `useCanvasFocus()` 要 `useReactFlow()`，因此只能在画布 Provider 里调；而搜索面
 * 已经从画布层提到壳层（`shell/AppShell.tsx`）、拿不到这个上下文。两边由
 * `search/canvasFocusChannel.ts` 的 window 事件 ＋ pending 槽连接
 * （与 `shell/supportPanelChannel.ts` 同形）——本组件是画布侧的收件方。
 *
 * ## 契约
 *
 * - **挂载即消费挂起槽**：从首页/项目页点搜索结果时，事件先于画布挂载
 *   （画布随 `#/workspace` 才挂），请求不许丢；
 * - 收下后直接交给既有 `useCanvasFocus()`（`createCanvasFocusScheduler` → `fitView`）：
 *   **只挪视口、不选中节点**（`search/useCanvasFocus.ts` 头注第 1 条的既有事实）。
 *
 * 挂载点只有一个：`canvas/CanvasView.tsx` 的 `<ReactFlowProvider>` 里、画布的兄弟位。
 */

import { useCanvasFocusRequests } from "./canvasFocusChannel";
import { useCanvasFocus } from "./useCanvasFocus";

export function CanvasFocusBridge(): null {
  const focusNode = useCanvasFocus();
  useCanvasFocusRequests(focusNode);
  return null;
}
