/** 顶栏「支持」那两块弹出面板（使用说明 / 更新日志）的**对外开口** ——
 * 让面板之外的入口也能把某一块摊开。今天这条通道只有一个消费者：
 * 全局搜索里「更新日志」那条静态结果（`search/searchStatic.ts` 的 `help:changelog`）。
 *
 * ## 为什么需要它（卡点的事实，先读这段）
 *
 * 面板的开关状态住在 `TopbarSupportMenu` 里（`helpOpen` / `changelogOpen` 两个 `useState`，
 * 组件内闭包），而搜索面**挂在另一棵子树上**（`App.tsx` 渲染 `<TopbarSupportMenu/>`，
 * 搜索面挂在壳层 `shell/AppShell.tsx`；P-25 前它挂在 `canvas/CanvasView.tsx`）——
 * 两者之间除祖先外没有共享状态，组件内那两个 `useState` 对外没有任何开口。
 *
 * ## 为什么走 window 事件（选它的理由 ＋ 被否掉的替代）
 *
 * 1. **仓内已有同例**：顶栏按钮唤起全局搜索走的就是 window 事件——
 *    本仓已有 `requestGlobalSearch()` ＋
 *    `useGlobalSearchTrigger()`（`search/useGlobalSearchTrigger.ts`）——本文件与它**同形**。
 * 2. **被否掉的替代①「把开关状态提到 `App`」**：那要新开一条
 *    `App → AppShell → ShellContent → … → CanvasView → CanvasSearchOverlay` 的 prop 链。
 *    这条链已经被本仓记为**不能再走**（`canvas/AddNodeMenu.tsx` 的 `onImport` 注写着：
 *    「这条链不能再走"App → CanvasView → 菜单"那条 prop 链（同例＝`CanvasSearchOverlay`
 *    自解析基址）」）。
 * 3. **被否掉的替代②「模块级小 store（订阅/发布）」**：本仓没有状态库，为一个开关
 *    引入一层模块级订阅 ＝ 多一件要维护、要测、要按序销毁的机制；而事件这条口
 *    在仓里有现成同例（上面那条）。收益不抵成本。
 *
 * ## ⚠️ 这是本仓自造的口
 *
 * 本仓按既定方案把更新日志落成**顶栏弹出面板**（不是页，见
 * `search/searchStatic.ts` 的 `help:changelog` 条注）。于是"搜索选中它之后
 * 打开的是哪一块"这条通路是**本仓新造**的——对齐的只是**机制形状**（window 事件）。
 *
 * ## 收件方的契约（不变量）
 *
 * `TopbarSupportMenu` 的 `openSupportPanel` 是**唯一**决定"谁开谁关"的函数
 * （两块几何逐像素重合，同时只许摊一块——来路见该件头注 F1 那条）：
 * 本通道的监听口必须调**同一个函数**，不许另开一条 `setChangelogOpen(true)`
 * ——那正是 F1 事故的来路。
 */

import { useEffect } from "react";

/** 事件名。命名照用仓内既有的 `stardust:` 族（`stardust:open-global-search`）。 */
export const SUPPORT_PANEL_EVENT = "stardust:open-support-panel";

/** 能摊开的那两块（与 `TopbarSupportMenu` 内部那组开关一一对应）。 */
export type SupportPanelId = "help" | "changelog";

/** 外部事件是不可信输入（任何脚本都能派同名事件）——先验再收。 */
function isSupportPanelId(value: unknown): value is SupportPanelId {
  return value === "help" || value === "changelog";
}

/** 派发"打开支持面板"。用法同 `requestGlobalSearch()`（`search/useGlobalSearchTrigger.ts`）。 */
export function requestSupportPanel(panel: SupportPanelId): void {
  window.dispatchEvent(new CustomEvent(SUPPORT_PANEL_EVENT, { detail: panel }));
}

/** 监听"打开支持面板"的请求（收件方挂它，把请求转给那条唯一的口）。 */
export function useSupportPanelRequests(onRequest: (panel: SupportPanelId) => void): void {
  useEffect(() => {
    const handler = (event: Event): void => {
      const detail: unknown = (event as CustomEvent<unknown>).detail;
      if (!isSupportPanelId(detail)) {
        // 不静默（工程底线 7）：收到看不懂的明细，说清是什么、从哪儿进不来——
        // 否则这一格表现为"派了没反应"，排查要从两头猜。
        console.error("support-panel: 收到无法识别的面板名（期待 help 或 changelog）", detail);
        return;
      }
      onRequest(detail);
    };
    window.addEventListener(SUPPORT_PANEL_EVENT, handler);
    return () => window.removeEventListener(SUPPORT_PANEL_EVENT, handler);
  }, [onRequest]);
}
