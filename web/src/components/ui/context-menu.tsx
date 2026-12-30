/** shadcn/ui ContextMenu —— 拷贝式手写（new-york v4 官方源码裁剪版）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. 官方整族 15 个导出，本仓右键菜单只消费 Root / Trigger / Content / Item
 *    四件——其余（Checkbox/Radio/Sub/Group/Label/Separator/Shortcut）按需再加，
 *    不预铺没人用的面；
 * 2. cn 走相对路径（vitest.config.ts 的 @ 别名与组件惯例见 button.tsx 头注）；
 * 3. 焦点/高亮官方是 `focus:bg-accent focus:text-accent-foreground`——本契约
 *    accent=橙信号灯，**禁作大面积底**（MASTER 第 5 节），改走 `bg-muted` +
 *    `text-foreground`（消费方点名：hover/焦点高亮橙不出场）；
 * 4. 圆角官方 `rounded-md`（本表 --radius-md=4px 控件档）→ `rounded-lg`
 *    （12px 浮层档，MASTER 第 4 节：浮层归 12）；阴影官方 `shadow-md` →
 *    `shadow-pop`（--shadow-pop，全站唯一投影级阴影）；
 * 5. 字号官方 `text-sm`(14px) → `text-[13px]`，与 Button 基类同档（字表）；
 * 6. 官方 Item 带 destructive 变体与 dark: 分支——本仓浅色唯一主题、
 *    本次无破坏性菜单项，整块裁掉；`[&_svg]` 规则也裁（条目 asChild 到
 *    Button，svg 规则由 Button 基类承担）。
 *
 * 消费方式（本仓唯一用法，见 canvas/NodeContextMenu）：Item 用 asChild 落在
 * ui/button 上——Slot 把条目行为属性（role/tabIndex/data-*）与 Button 自身
 * props 合并，Button 内部 cn() 会做 twMerge 冲突仲裁（Item 基类压过 Button
 * 基类、消费方 className 最后胜），顺序已按此约定。
 */

import type { ComponentProps } from "react";
// Why 相对路径而非 shadcn 惯用的 @/ 别名：见 ui/button.tsx 头注同一理由。
import { cn } from "../../lib/utils";
import { ContextMenu as ContextMenuPrimitive } from "radix-ui";

function ContextMenu({
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Root>) {
  return <ContextMenuPrimitive.Root data-slot="context-menu" {...props} />;
}

function ContextMenuTrigger({
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Trigger>) {
  return (
    <ContextMenuPrimitive.Trigger data-slot="context-menu-trigger" {...props} />
  );
}

function ContextMenuContent({
  className,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Content>) {
  return (
    <ContextMenuPrimitive.Portal>
      <ContextMenuPrimitive.Content
        data-slot="context-menu-content"
        className={cn(
          // Why avoidCollisions 不在此定：视口夹取归调用方（menuPosition.ts），
          // 消费方显式传 avoidCollisions={false} 关掉 Radix 的二次避让。
          // Why border 后必须补 border-border：shadcn 官方工程靠全局
          // `@layer base { * { border-color: border-border } }` 兜底裸 border，
          // 本仓 theme.css 刻意不引 preflight/base——没有那层兜底，裸 border
          // 落 currentColor（=墨黑），不是契约的 ash-hairline 发丝灰。
          "z-50 max-h-(--radix-context-menu-content-available-height) min-w-[8rem] origin-(--radix-context-menu-content-transform-origin) overflow-x-hidden overflow-y-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-pop data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95",
          className,
        )}
        {...props}
      />
    </ContextMenuPrimitive.Portal>
  );
}

function ContextMenuItem({
  className,
  ...props
}: ComponentProps<typeof ContextMenuPrimitive.Item>) {
  return (
    <ContextMenuPrimitive.Item
      data-slot="context-menu-item"
      className={cn(
        // Why focus:bg-muted 而非官方 focus:bg-accent：见头注第 3 条（橙只作
        // 小面积信号，菜单条目的高亮面是"大面积"，归灰阶）。
        "relative flex cursor-default items-center gap-2 rounded-xs px-2 py-1.5 text-[13px] outline-hidden select-none focus:bg-muted focus:text-foreground data-[disabled]:pointer-events-none data-[disabled]:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

export { ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem };
