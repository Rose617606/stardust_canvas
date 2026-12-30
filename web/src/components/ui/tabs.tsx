/** shadcn/ui Tabs —— 拷贝式手写（new-york v4 官方源码裁剪版）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. `cn` 走相对路径 `../../lib/utils`（官方写 `from "cn"`，理由同 ui/dialog.tsx 头注）；
 * 2. 官方导出一族五件，本仓**全要**（`help/HelpPanel` 用 Root / List / Trigger / Content，
 *    `tabsListVariants` 供将来换形态时用；当前只消费前四件，第五件照官方留着）；
 * 3. 官方 `variant` 只两档（default / line），本仓照官方不动——风格选择归调用方传类名；
 * 4. **官方改字一**：`TabsTrigger` 选中态（default 档）由官方 `data-[state=active]:bg-background`
 *    改为 `data-[state=active]:bg-ink-block`（字色同步 `text-ink-block-foreground`）。
 *    Why 非改不可：MASTER 设计规范第 2.6 节明文——「分段控件选中 ＝
 *    **黑块反白**，token ＝ `--ink-block` / `--ink-block-foreground`」；官方那对
 *    （纸白底 #f7f5f4 ＋ 墨字）与契约「黑＝活跃态色」相抵，真机核对选中块正是纸白
 *    （`rgb(247, 245, 244)`）。
 *    ★ **第 4 条只改 default 档的观感**：line 档的选中态另有**更高特异**的透明规则压着（本文件那条 `group-data-[variant=line]/tabs-list:bg-transparent`），
 *    真机核对它仍然赢（选中块 `rgba(0, 0, 0, 0)` ＋ `::after` 墨色下划线，
 *    见 `browser_check_tabs_ink.py`（共享 UI 取证脚本，不入本仓） 第 ④ 条护栏）。
 *    特异度数值是**问引擎要的**（Chrome `CSS.getMatchedStylesForNode` 核对）：
 *    default 档 `.data-[state=active]:bg-ink-block[data-state="active"]` = **(0,2,0)**；
 *    line 档 `.group-data-[variant=line]/tabs-list:data-[state=active]:bg-transparent:is(…)[data-state="active"]`
 *    = **(0,3,0)**。★ **别把它记成"group 变体走 `:where()` 所以计 0、两边同特异、靠源码顺序赢"**——
 *    `:where()` 确实计 0，但它外面还套着 `:is()`，而 `:is()` 取参数里**最特异**的那一个
 *    （`[data-variant="line"]` 是属性选择器，算数；Chrome 报 `:is(…)` 整块 = (0,1,0)）。
 *    顺序反写实验（把强规则写在**前**、弱规则写在**后**）核对强规则仍赢 ⇒ **赢在特异度，不在顺序**
 *    （复现脚本：`probe_order_vs_specificity.py`（取证脚本，不入本仓））。
 * 5. **官方改字二（＝"保持现状"的必需品）**：line 档选中态**补一条字色守卫**
 *    `group-data-[variant=line]/tabs-list:data-[state=active]:text-foreground`（本文件 `TabsTrigger` 的 line 档类串里）。
 *    Why：第 4 条的 `text-ink-block-foreground` 会**穿到 line 档**——line 档只覆盖了「底」
 *    没覆盖「字」⇒ 不补就是**白字（#fafafa）压透明底**（核对页底 #f7f5f4），对比度约 1.03:1、
 *    肉眼看不见。line 档**保持不变** ⇒ 该守卫是让它回到改前观感的**必需项**，
 *    不是新风格（改前/改后 line 档六项计算值相同，见 `browser_check_tabs_ink.py` 第 ④ 条护栏）。
 * 6. **官方改字三**：`TabsTrigger` 基类串**补未选中态的底色**
 *    `bg-transparent`（本文件 `TabsTrigger` 的基类串）。Why：第 2.6 节表**没有"分段控件未选中"这一格**
 *    （所以这条是**判断**，不是明文），但它原来**什么底色都没写**——本仓跳过 preflight
 *    （`theme.css` 只 import theme ＋ utilities）⇒ 未选中项吃的是 **UA `ButtonFace`
 *    `rgb(240,240,240)`**，这个值**不在本仓 token 表里**（设计规范 MASTER 的 token 表无此值），
 *    且与 `TabsList` 槽底 `--muted #f2f0f0` 只差 **1.004:1**（真机核对：
 *    未选中 `rgb(240,240,240)`／槽底 `rgb(242,240,240)`／选中黑 `rgb(2,2,2)`——一条页签带上
 *    并排三档近灰）。改后未选中＝透明 ⇒ 上屏显槽底 `#f2f0f0`（token 值），与选中黑块对比鲜明
 *    ⇒ **读得出"这是个选择控件"**（「不要全部都是一片 `#f2f0f0`」＝
 *    不是不许出现这个值，是不许**只有它**）。
 *    ★ 影响面（真机逐个核过）：**吃这个槽的 3 个消费方**＝素材库（`shell/pages/AssetsPage.tsx` 的
 *    `<TabsList aria-label="素材库分区">`）／模型台（`shell/pages/ModelsPage.tsx` 的 `<TabsList aria-label="模型台分区">`）／引用与依赖（`references/ReferencesPanel.tsx` 的 `<TabsList>`）；
 *    `help/HelpPanel.tsx` 不算（它自己把槽与 Trigger 都盖成 `bg-transparent`，改动前后相同）；
 *    `shell/pages/PreferencesPage.tsx`（`<TabsList aria-label="偏好小节" variant="line">`）是 line 档（`bg-transparent` 槽 ＋ 更高特异的 line 守卫），不动。
 *   ★ 外壳抽进 `help/panelShell.ts` 后，`HelpPanel.tsx` 的 portal `<div>` 与 `<TabsList>` 都由该件渲染。
 * 7. **官方改字四**：`TabsTrigger` 基类串补 `cursor-pointer`
 *    （本文件 `TabsTrigger` 的基类串）。Why：本仓跳过 preflight ⇒ UA 给
 *    `<button>` 的 cursor 是 `default`——可点却是箭头（读岗检索把它记成签名 S4）；家法＝
 *    `ui/button.tsx:32` 基类串里本来就有 `cursor-pointer` ⇒ 这是把已有家法补齐，不是新风格。
 *
 * ★ 配色：官方在这件里用的 `bg-muted` / `ring-ring/50` 都是本 token 表里有的语义
 * （muted＝沉底、ring＝焦点环），与 ui/slider.tsx 头注第 3 条那种"名字对不上语义"的情况
 * 不同 ⇒ **除上列第 4、5、6、7 四条外，其余照官方一字不动**。
 */

import type { ComponentProps } from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "../../lib/utils";
import { Tabs as TabsPrimitive } from "radix-ui";

function Tabs({
  className,
  orientation = "horizontal",
  ...props
}: ComponentProps<typeof TabsPrimitive.Root>) {
  return (
    <TabsPrimitive.Root
      data-slot="tabs"
      data-orientation={orientation}
      orientation={orientation}
      className={cn("group/tabs flex gap-2 data-[orientation=horizontal]:flex-col", className)}
      {...props}
    />
  );
}

const tabsListVariants = cva(
  "group/tabs-list inline-flex w-fit items-center justify-center rounded-lg p-[3px] text-muted-foreground group-data-[orientation=horizontal]/tabs:h-9 group-data-[orientation=vertical]/tabs:h-fit group-data-[orientation=vertical]/tabs:flex-col data-[variant=line]:rounded-none",
  {
    variants: {
      variant: {
        default: "bg-muted",
        line: "gap-1 bg-transparent",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

function TabsList({
  className,
  variant = "default",
  ...props
}: ComponentProps<typeof TabsPrimitive.List> & VariantProps<typeof tabsListVariants>) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      data-variant={variant}
      className={cn(tabsListVariants({ variant }), className)}
      {...props}
    />
  );
}

function TabsTrigger({
  className,
  ...props
}: ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      data-slot="tabs-trigger"
      className={cn(
        "relative inline-flex cursor-pointer h-[calc(100%-1px)] flex-1 items-center justify-center gap-1.5 rounded-md border border-transparent bg-transparent px-2 py-1 text-sm font-medium whitespace-nowrap text-foreground/60 transition-all group-data-[orientation=vertical]/tabs:w-full group-data-[orientation=vertical]/tabs:justify-start hover:text-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-1 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50 group-data-[variant=default]/tabs-list:data-[state=active]:shadow-sm group-data-[variant=line]/tabs-list:data-[state=active]:shadow-none [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
        // line 档选中的形态是「墨色下划线」（`after:*` 那一串），不是黑块 ⇒ 下面那行的
        // 「黑块反白」不穿它的身：底已经在上一行被 line 档盖回 transparent，字色必须
        // 同步盖回墨色——否则选中项＝白字（#fafafa）压透明底（核对页底 #f7f5f4），
        // 对比度约 1.03:1，**看不见**（头注差别 5 有 Why）。真机核对坐标见
        // `browser_check_tabs_ink.py`（共享 UI 取证脚本，不入本仓） 第 ④ 条护栏（三条缺一不可）。
        "group-data-[variant=line]/tabs-list:bg-transparent group-data-[variant=line]/tabs-list:data-[state=active]:bg-transparent group-data-[variant=line]/tabs-list:data-[state=active]:text-foreground",
        // 选中＝黑块反白（MASTER 第 2.6 节；头注差别 4／5 有 Why）。本仓跳过 preflight
        // （theme.css:10），不写底色的按钮会吃 UA ButtonFace —— 这里给的是实底，
        // 与那个坑无关。
        // 未选中项同理**也必须显式上底**（后续补）：基类串里的
        // `bg-transparent` 就是那一格——不吃 UA ButtonFace `rgb(240,240,240)`（不在 token 表里），
        // 改由 `TabsList` 的槽底 `--muted #f2f0f0` 显形（头注差别 6 有 Why 与影响面）。
        "data-[state=active]:bg-ink-block data-[state=active]:text-ink-block-foreground",
        // P-339 族 4（页签交互态）：hover / active 各补一档，选中与未选中都要有差。
        // - 选中项的 hover：选中项字色已被上面那条静态规则钉死，`hover:text-foreground` 对
        //   它读不出差 ⇒ 用 `data-[state=active]:hover:opacity-90` 与默认拉开。
        // - active 档：`active:scale-[0.98]` 做**不占布局**的按压反馈。
        //   ★ 项目锁的 Tailwind 4.3.3 把 `scale-*` 编译成 **`scale` 属性**（不是 `transform`；
        //   核对 `.active\:scale-\[0\.98\]:active { scale: 0.98; }`），而 P-339 巡检
        //   （`audit-interaction-states.mjs` 的 STYLE_PROPS）**只读 `transform`**
        //   ⇒ 单靠 scale 巡检读不到 active 差，必须另补 opacity 两档（巡检读 opacity）：
        //   未选中吃 `active:opacity-80`；选中项的 hover 规则特异度 (0,3,0) 会压过
        //   `active:opacity-80` (0,2,0)，需同特异度的 `data-[state=active]:active:opacity-80`
        //   （同版 Tailwind 的生成顺序里它在 hover 规则之后 ⇒ 同特异度时后者赢）。
        //   四条缺一，真机巡检就会在选中/未选中某一档记「缺 active」。
        "data-[state=active]:hover:opacity-90 active:scale-[0.98] active:opacity-80 data-[state=active]:active:opacity-80",
        "after:absolute after:bg-foreground after:opacity-0 after:transition-opacity group-data-[orientation=horizontal]/tabs:after:inset-x-0 group-data-[orientation=horizontal]/tabs:after:bottom-[-5px] group-data-[orientation=horizontal]/tabs:after:h-0.5 group-data-[orientation=vertical]/tabs:after:inset-y-0 group-data-[orientation=vertical]/tabs:after:-right-1 group-data-[orientation=vertical]/tabs:after:w-0.5 group-data-[variant=line]/tabs-list:data-[state=active]:after:opacity-100",
        className,
      )}
      {...props}
    />
  );
}

function TabsContent({
  className,
  ...props
}: ComponentProps<typeof TabsPrimitive.Content>) {
  return (
    <TabsPrimitive.Content
      data-slot="tabs-content"
      className={cn("flex-1 outline-none", className)}
      {...props}
    />
  );
}

export { Tabs, TabsList, TabsTrigger, TabsContent, tabsListVariants };
