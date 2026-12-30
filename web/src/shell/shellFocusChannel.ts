/** 「打开某个页的内某一格」的跨层通道 —— 素材库的**项目资产／音色页签**。
 *
 * ★ 产品决定：音色从模型台迁入素材库，**模型台页签通道整段删除**——音色已不在
 * 模型台，那条通道没有收件方，是死路，不留在仓里当诱饵。
 * ★ P-307：模型台恢复「模型包／模型目录」两页签，但**音色仍留素材库、不随本项回迁**
 * ⇒ 本通道的落点不变，旧模型台通道不复活。
 * ★ P-309：偏好页「记忆」小节按产品决定撤除（记忆是 agent 自治数据，agent 自己存
 * 自己查）；搜索面「记忆」结果同步撤下 ⇒ **“偏好小节”通道整段删除**——没有收件方
 * 的通道不留成诱饵（同上一条口径）。本文件现只服务资产页签。
 *
 * ## 为什么需要它
 *
 * P-25 把三条现成后端搜索接口接进搜索面后，"项目资产"这类结果的落点
 * **不是页**，而是页内的一格：
 * - 项目资产 → 素材库页的「项目资产」页签（默认页签是「主体库」）。
 * 「音色」也走本通道：落点是素材库页的「音色」页签（默认页签是「主体库」）。
 *
 * 这些格的开关状态住在页组件自己的 `useState` 里，搜索面挂在壳层、与它们没有共享状态。
 * 仓里对这类"没有页级落点的动作"已有两条同一口径的通道：`search/canvasFocusChannel.ts`
 * （画布定位）与 `shell/supportPanelChannel.ts`（顶栏支持面板）——本文件是第三条，
 * 机制逐条同形，不是新造第四套导航。
 *
 * ## 时序：pending 槽（承重格）
 *
 * 从**别的页**点结果时的次序是"先导航、再投递"：导航只改 hash，目标页要等 React 提交后
 * 才挂载 ⇒ 事件必然早于监听者。只发事件会丢请求，表现为"跳过去了、但停在默认页签"。
 * ⇒ 模块级保存**最新**一条请求（后到覆盖先到）；目标页挂载时消费。
 * 监听者在听时收到实时事件也把槽清掉，避免下次挂载重放旧请求。
 *
 * ## 收件方的契约（不变量）
 *
 * 收件方（`AssetsPage`）负责**认不认这个值**：本通道只保证"非空字符串"，
 * 页签白名单归收件组件（认不出就 `console.error`，不许静默不动）。
 */

import { useEffect } from "react";

import { pageHash } from "./useHashRoute";

/** 素材库页的页签 id（`AssetsPage` 的页签表用同一枚常量；`aria` 与 URL 不涉它）。 */
export const ASSETS_PROJECT_ASSETS_TAB_ID = "project-assets";
/** 素材库页的「音色」页签 id（从模型台迁入；`AssetsPage` 页签表同值）。
 *  与搜索面共用同一枚常量，避免搜索层 import 页面组件。 */
export const ASSETS_VOICES_TAB_ID = "voices";

/** 事件名。命名复用仓内既有的 `stardust:` 族（`stardust:open-global-search`／`stardust:focus-canvas-node`）。 */
export const ASSETS_TAB_EVENT = "stardust:open-assets-tab";

/** 挂起槽：每条通道只存**最新**一条（时序说明见文件头）。 */
let pendingAssetsTabId: string | null = null;

/** 外部事件是不可信输入（任何脚本都能派同名事件）——先验再收。 */
function isNonEmptyId(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

/** 派发"打开资产页某个页签"。调用方负责先导航（若当前不在资产页）。 */
export function requestAssetsTab(tabId: string): void {
  if (!isNonEmptyId(tabId)) {
    // 「资产页」＝P-303 v3 改名后的页名（旧名「素材库」）；日志跟页名走。
    console.error("shell-focus: 拒绝派发空的资产页签名", tabId);
    return;
  }
  pendingAssetsTabId = tabId;
  window.dispatchEvent(new CustomEvent(ASSETS_TAB_EVENT, { detail: tabId }));
}

/** 取走挂起的素材库页签请求（页面挂载时消费；监听者收到实时事件时也用它清槽）。 */
export function consumePendingAssetsTab(): string | null {
  const pending = pendingAssetsTabId;
  pendingAssetsTabId = null;
  return pending;
}

/** 监听"打开素材库某个页签"（收件方挂它）。 */
export function useAssetsTabRequests(onRequest: (tabId: string) => void): void {
  useEffect(() => {
    const handler = (event: Event): void => {
      const detail: unknown = (event as CustomEvent<unknown>).detail;
      if (!isNonEmptyId(detail)) {
        console.error("shell-focus: 收到无法识别的资产页签名（期待非空字符串）", detail);
        return;
      }
      consumePendingAssetsTab();
      onRequest(detail);
    };
    window.addEventListener(ASSETS_TAB_EVENT, handler);
    const pending = consumePendingAssetsTab();
    if (pending !== null) onRequest(pending);
    return () => window.removeEventListener(ASSETS_TAB_EVENT, handler);
  }, [onRequest]);
}

/**
 * 「导航到素材库的某一格」——给画布里的入口用（音频卡「管理音色」）。
 *
 * Why 两步并成一步：通道本身只管投递、导航归调用方（见上面的契约）。画布节点拿不到
 * 壳层的 `navigate`，若让每个调用方自己拼路由串，路由格式就会散成多份。这里统一：
 * 用 `pageHash("assets")` 改 hash（已在素材库则不重复改），再投递页签；目标页后挂载
 * 也不丢（pending 槽），已在页上则由实时监听接住。
 */
export function openAssetsTab(tabId: string): void {
  if (!isNonEmptyId(tabId)) {
    console.error("shell-focus: 拒绝派发空的资产页签名", tabId);
    return;
  }
  const nextHash = pageHash("assets");
  if (window.location.hash !== nextHash) window.location.hash = nextHash;
  requestAssetsTab(tabId);
}
