/** 应用外壳 —— 侧边栏 ＋ 内容区两栏。
 *
 * ★ **本仓不动顶栏**：顶栏 19 钮先保持不变，保证随时可回退。
 * 所以外壳**不含顶栏**——顶栏仍由 `App.tsx` 画在外壳之上；撤顶栏另议。
 * 这条是"随时可回退"的保证：外壳出问题，把 `App.tsx` 里那一行拿掉就回到没有外壳的样子。
 *
 * ## 错误边界挂在这里
 *
 * **挂在内容区那格里**（`<main>` 之内、`<ShellContent>` 之外），复位键＝`pageId`。
 *
 * ### 为什么是这一格，而不是再往上/再往下
 * 本仓故意没有路由库（理由见 `useHashRoute.ts` 头注）。
 * 落点取其**可用的一格**：包住"当前页"这一格，理由是
 * **复位契约靠导航**（复位键随每次导航更新）——复位要能用，导航就得**还够得着**。
 * 包住整个外壳的话，一崩连侧边栏一起被兜底顶掉，那条复位路当场成死代码。
 *
 * ### 覆盖面的**差额**（记录，不粉饰）
 * 这个边界**不盖顶栏**——本仓顶栏画在 `App.tsx`（外壳之上），**不在**这个边界之内。
 * ⇒ 顶栏自己崩（如 `TopbarLanguageMenu` 的取数）仍会白屏。这条**没补**：补它要么把边界
 * 提到 `App.tsx`（复位路断，见上），要么在两处各挂一个（`#1` 不许加）。
 *
 * ### `onCatch` 接了一条日志——★ **本仓主动加严**
 * 挂载处接上 `reportShellError`，依据＝工程底线第 7 条
 * 「禁止静默失败」；通道只落 console，理由见那个函数的注释。
 */

import type { ErrorInfo, ReactNode } from "react";

import type { ProjectsClientLike } from "../projects/projectsApi";
import { AppSidebar } from "./AppSidebar";
import { CatchBoundary } from "./CatchBoundary";
import { ShellContent } from "./ShellContent";
import { isHiddenShellPageId } from "./shellConstants";
import { useHashRoute } from "./useHashRoute";
// P-310：暗色 token 映射（同一套变量名的暗值）+ 本机主题偏好的全局落点。
// Why 在壳层：偏好页只是入口之一；刷新后落在任何页都要先按记住的主题上屏。
import "./preferences/theme-dark.css";
import { useThemePreference } from "./preferences/themePreference";
import { CanvasSearchOverlay } from "../search/CanvasSearchOverlay";

/** 错误边界接住错时留下的可查记录（挂载处把它交给 `CatchBoundary` 的 `onCatch` 转交）。
 *
 * ★ **本仓主动加严**（规矩 #59 的定档界线）：
 * 没有这条记录的话，边界接住的错不落任何痕迹。
 * Why 加：工程底线第 7 条「禁止静默失败」——兜底卡一刷新、一换页，现场就没了。
 *
 * Why 落 console、不"上报"到别处：这是**纯前端**，本仓今天没有任何真有读方的
 * 错误上报端点；现造一条"看起来上报了、其实没人收"的空管道，与那句空头文案同类。
 * console 是这条路上真有读方的那一个通道（开发调试 / Electron devtools）。
 */
export function reportShellError(error: Error, errorInfo: ErrorInfo): void {
  console.error(
    "[shell] 错误边界接住了一个渲染错误：当前页已换成兜底卡（壳还在，换页/导航即复位）",
    error,
    errorInfo.componentStack,
  );
}

export function AppShell({
  workspace,
  projectsClient,
}: {
  /** 画布本体由 `App.tsx` 传进来 —— 外壳不认识画布，只负责把它放进工作台那一页。 */
  readonly workspace: ReactNode;
  /** P-270：「当前项目」名要的客户端（侧栏那一格）。不传＝侧栏不摆那一格；
   *  生产由 `App.tsx` 与画布客户端同一条网关基址建一份。 */
  readonly projectsClient?: ProjectsClientLike;
}) {
  // 主题：壳层挂载即按本机存储上屏；偏好页改主题时经 `stardust:theme-change`
  // 同窗同步（本 hook 内部监听），不需要刷新。返回值本层不用——只借它的副作用。
  useThemePreference();
  const { pageId, navigate } = useHashRoute();
  // 人在隐藏页（登录／我的账号／订阅）时侧栏没有当前项——隐藏页不在侧栏表里。
  const sidebarPageId = isHiddenShellPageId(pageId) ? null : pageId;

  return (
    <div className="flex min-h-0 flex-1 overflow-hidden">
      <AppSidebar
        activePageId={sidebarPageId}
        onNavigate={navigate}
        projectsClient={projectsClient}
      />
      <main
        data-testid="shell-content"
        className="flex min-h-0 flex-1 flex-col overflow-hidden"
      >
        {/* Why 边界在 `<main>` **之内**：`data-testid="shell-content"` 是既有契约，
            边界放外面的话一崩这枚 testid 连壳一起没了；放里面则崩的只是页、壳还在。
            无错时 `CatchBoundary` 直接返回 `props.children`（不套壳元素），DOM 与从前一致。 */}
        <CatchBoundary getResetKey={() => pageId} onCatch={reportShellError}>
          <ShellContent pageId={pageId} workspace={workspace} />
          {/* 全局搜索面（P-25）：**挂在壳层、全应用只此一个实例**。
              Why 是这一层：
              - 顶栏搜索钮在所有页都显示，监听者若只住在画布层（原挂点
                `canvas/CanvasView.tsx`），首页/项目页上那颗钮就"看得见、点了没反应"；
              - 本层已经拿着 hash 路由（`pageId` / `navigate`），搜索结果的"跳页"动作
                正需要它；
              - 放在错误边界之内：它崩了走与页同一张兜底卡（壳还在，换页即复位）。
              它已不依赖 `<ReactFlowProvider>`——画布定位走
              `search/canvasFocusChannel.ts` 的跨层通道，收件方是画布侧的
              `CanvasFocusBridge`。**不许再往画布层加第二份**（双监听/双对话框）。 */}
          <CanvasSearchOverlay />
        </CatchBoundary>
      </main>
    </div>
  );
}
