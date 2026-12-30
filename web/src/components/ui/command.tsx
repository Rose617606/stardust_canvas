/** shadcn/ui Command（cmdk 封装）—— 拷贝式手写（new-york v4 官方源码裁剪版）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. 官方整族 9 个导出，本仓只消费 Command / List / Group / Item 四件
 *    （search/CanvasSearchDialog 用）。裁掉的与缘由：CommandDialog（搜索面
 *    用的是自持的 Dialog 壳 + overlayProps 埋点锚，走 ui/dialog）、
 *    CommandInput（输入行自带 loading 指示与既有 aria 锚，用官方壳要逐条
 *    抵消）、CommandEmpty（空态有自己的双段文案与埋点，cmdk 的单一空态
 *    装不下）、CommandShortcut / CommandSeparator（无用例）；
 * 2. cn 走相对路径（理由同 ui/button.tsx 头注）；
 * 3. Item 选中底官方 `data-[selected=true]:bg-accent`（橙）→ `bg-secondary`
 *    `text-foreground`——橙是信号灯禁大底（MASTER 第五节，与 button.tsx 同一口径）；
 *    "选中行左侧 2px 橙指示条"由消费方 className 叠加（border-l 系）；
 * 4. Command 基类圆角官方 `rounded-md` → `rounded-lg`：它整体填进对话框
 *    （rounded-lg 浮层档），内层再走 4px 会在四角露馅；
 * 5. List 基类裁掉官方 `max-h-[300px]`——列表高度归调用方（搜索面让它
 *    flex 撑满对话框的 72vh 上限）。
 *
 * cmdk 侧供数模式：消费方 `shouldFilter={false}`（结果全部来自
 * canvasSearchClient 真接口，前端不再过滤一遍）+ 受控 `value`/
 * `onValueChange`（把 cmdk 的"选中值"桥接到 `selectedIndex` 状态）。
 */

import type { ComponentProps } from "react";
import { Command as CommandPrimitive } from "cmdk";
import { cn } from "../../lib/utils";

function Command({
  className,
  ...props
}: ComponentProps<typeof CommandPrimitive>) {
  return (
    <CommandPrimitive
      data-slot="command"
      className={cn(
        "flex h-full w-full flex-col overflow-hidden rounded-lg bg-popover text-popover-foreground",
        className,
      )}
      {...props}
    />
  );
}

function CommandList({
  className,
  ...props
}: ComponentProps<typeof CommandPrimitive.List>) {
  return (
    <CommandPrimitive.List
      data-slot="command-list"
      className={cn(
        "scroll-py-1 overflow-x-hidden overflow-y-auto",
        className,
      )}
      {...props}
    />
  );
}

function CommandGroup({
  className,
  ...props
}: ComponentProps<typeof CommandPrimitive.Group>) {
  return (
    <CommandPrimitive.Group
      data-slot="command-group"
      className={cn(
        "overflow-hidden p-1 text-foreground [&_[cmdk-group-heading]]:px-2 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-xs [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}

function CommandItem({
  className,
  ...props
}: ComponentProps<typeof CommandPrimitive.Item>) {
  return (
    <CommandPrimitive.Item
      data-slot="command-item"
      className={cn(
        // Why data-[selected=true] 走灰阶底：见头注第 3 条。选中语义
        // （aria-selected/data-selected）由 cmdk 自己挂，样式只认这根钩子。
        "relative flex cursor-default items-center gap-2 rounded-sm px-2 py-1.5 text-[13px] outline-hidden select-none data-[disabled=true]:pointer-events-none data-[disabled=true]:opacity-50 data-[selected=true]:bg-secondary data-[selected=true]:text-foreground",
        className,
      )}
      {...props}
    />
  );
}

export { Command, CommandList, CommandGroup, CommandItem };
