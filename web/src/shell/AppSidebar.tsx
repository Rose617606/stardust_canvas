/** 侧边栏 —— 分组 × 八页 × 可收成图标条。
 *
 * ## 分组外壳（方案第二节）
 * 本仓侧边栏**按类分组带区头**——这是外壳最一眼可辨的形态，也是"有意取舍"的落点。
 *
 * ## 用色（照 设计规范 MASTER，不自己调色）
 * ★ **当前页那一项 ＝ 墨黑块反白**（`bg-ink-block` / `text-ink-block-foreground`）——
 * （「横排页签 ＋ 左栏当前页改黑块」）。第 2.6 节表里
 * 「列表项选中 ＝ 浅灰底 `--muted`」（设计规范 MASTER 第 2.6 节「按钮语法」表的「列表项选中」行）与「面板内『当前位置』**归黑管**」
 * （同表「面板内『当前位置』」行）两行对同一处给出**相反**结论（复核 A-3 记录的判据缺口），定为**归黑**；
 * 本行即定案后的唯一口径，先前的「选中项走 `--muted`」口径作废。
 * ★ **不用橙**：MASTER 第五节定死「橙只许小面积信号」。
 * ★ 未当前项**显式 `bg-transparent`**：本仓跳过 Tailwind preflight（`web/src/theme.css` 头部注释「跳过 preflight」），
 * 裸 `<button>` 的底会落到 UA 的 `ButtonFace`——真机实际验证 `rgb(240, 240, 240)`，
 * 既不是侧栏卡底 `--card`（#fafafa）也不是当前项的黑块（`border-0` 只管边框，管不了底）。
 *
 * ## 收起态的一条硬规矩
 * 收起后页名**不渲染**，但每项**仍有 `aria-label`**——收起不等于失名（屏幕阅读器、
 * 测试、以及将来的快捷键提示都靠它）。
 */

import { PanelLeft } from "lucide-react";
import { useState } from "react";

import { cn } from "../lib/utils";
import type { ProjectsClientLike } from "../projects/projectsApi";
import { BrandMark } from "./BrandMark";
import { BRAND_NAME } from "./brandConstants";
import { SHELL_GROUPS, type ShellPageId } from "./shellConstants";
import { SidebarCurrentProject } from "./SidebarCurrentProject";

/** 收起钮的可访问名字——**说的是它这一下会做什么**，所以随状态翻。
 * Why 不写死一个"收起侧边栏"：屏幕阅读器念的是"按下去会发生什么"，收起之后名字若不翻，
 * 念出来的动作就跟实际相反（`aria-expanded` 只交代状态，救不了这个）。
 * 复核时记的 nit，同日补上。 */
const COLLAPSE_SIDEBAR_LABEL = "收起侧边栏";
const EXPAND_SIDEBAR_LABEL = "展开侧边栏";

export function AppSidebar({
  activePageId,
  onNavigate,
  projectsClient,
}: {
  /** 当前侧栏页；**人在隐藏页（登录／账号／订阅）时传 `null`**——没有当前项。 */
  readonly activePageId: ShellPageId | null;
  readonly onNavigate: (pageId: ShellPageId) => void;
  /** P-270：「当前项目」那一格的数据口（注入假实现用）。不传＝不摆那一格
   *  （单测宿主没有项目面；生产由 `App.tsx` 传）。 */
  readonly projectsClient?: ProjectsClientLike;
}) {
  const [collapsed, setCollapsed] = useState(false);

  return (
    <nav
      data-testid="shell-sidebar"
      data-collapsed={collapsed}
      aria-label="主导航"
      className={cn(
        "flex shrink-0 flex-col border-r border-border bg-card transition-[width] duration-150",
        collapsed ? "w-12" : "w-56",
      )}
    >
      <div
        className={cn(
          "flex h-11 shrink-0 items-center px-2",
          collapsed ? "justify-center" : "justify-between",
        )}
      >
        {collapsed ? null : (
          // 图标版（应用内/小尺寸）＋ Stardust 字名；品牌名已按定稿改名。
          // 「品牌标识的图片太小了 放大」：标 14→28px、字名 11.5→16px，
          // 头部行高仍是 h-11（items-center 直接收住 28px，无需额外间距补偿）。
          <div className="flex min-w-0 items-center gap-1.5 pl-2" data-testid="sidebar-brand">
            <BrandMark className="size-7 flex-none" />
            <span className="truncate font-sans text-base text-muted-foreground">
              {BRAND_NAME}
            </span>
          </div>
        )}
        <button
          type="button"
          aria-label={collapsed ? EXPAND_SIDEBAR_LABEL : COLLAPSE_SIDEBAR_LABEL}
          aria-expanded={!collapsed}
          onClick={() => setCollapsed((value) => !value)}
          // P-339 族 3：巡检判据 `activeDiff = styleDiffers(hover, active)`——按压态必须
          // 与悬停态有 computed style 差。悬停已是 `bg-secondary`（不透明），按下改取
          // 60% 透明度，两档才分得开；字色同步补一档（同 hover 的值，保按压时字不发灰）。
          className="inline-flex size-7 cursor-pointer items-center justify-center rounded-sm border-0 bg-transparent text-muted-foreground transition-colors duration-150 hover:bg-secondary hover:text-foreground active:bg-secondary/60 active:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <PanelLeft className="size-4" />
        </button>
      </div>

      {/* P-270：当前项目名（每一页都在；点它去项目页）。没有项目客户端就不摆——
          单测宿主/无项目面的宿主不因此多一格假控件。 */}
      {projectsClient ? (
        <SidebarCurrentProject
          client={projectsClient}
          collapsed={collapsed}
          onOpenProjects={() => onNavigate("projects")}
        />
      ) : null}

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {SHELL_GROUPS.map((group) => (
          <div key={group.id} className="mt-1">
            {collapsed ? null : (
              <div className="px-2 py-1 font-sans text-[11px] text-muted-foreground">
                {group.label}
              </div>
            )}
            <ul className="flex flex-col gap-0.5">
              {group.pages.map((page) => {
                const isActive = page.id === activePageId;
                const Icon = page.icon;
                return (
                  <li key={page.id}>
                    <button
                      type="button"
                      data-testid="shell-nav-item"
                      data-shell-page-id={page.id}
                      aria-current={isActive ? "page" : undefined}
                      aria-label={page.label}
                      title={collapsed ? page.label : undefined}
                      onClick={() => onNavigate(page.id)}
                      // 当前项＝墨黑块反白（头注「用色」一节有定案与缺口坐标）。
                      // 字色必须跟着翻白：黑底配墨字＝对比度≈1，看不见（同 tabs 的 line 档那个坑）。
                      //
                      // P-339 交互态（巡检判据：hover≠默认、active≠hover，读的是 computed style）：
                      // ① 当前项黑块要分两档——hover 90% 黑、active 80% 黑，否则 hover/active
                      //    都还是纯黑，巡检判「缺 hover / 缺 active」。
                      // ② 非当前项 active 走本仓既有的「黑＝活跃态」语言（Button ghost 同族），
                      //    与灰 hover 明显分层。**不用 `active:bg-muted`**：theme.css 里
                      //    `--muted` 与 `--secondary` 同为 #f2f0f0，computed 值完全相同＝白补。
                      className={cn(
                        "flex w-full cursor-pointer items-center gap-2 rounded-sm border-0 bg-transparent px-2 py-1.5 font-sans text-[13px] transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        collapsed && "justify-center px-0",
                        isActive
                          ? "bg-ink-block text-ink-block-foreground hover:bg-ink-block/90 hover:text-ink-block-foreground active:bg-ink-block/80"
                          : "text-muted-foreground hover:bg-secondary hover:text-foreground active:bg-ink-block active:text-ink-block-foreground",
                      )}
                    >
                      <Icon className="size-4 shrink-0" />
                      {collapsed ? null : <span>{page.label}</span>}
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>
    </nav>
  );
}
