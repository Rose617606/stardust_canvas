/** shadcn/ui Tooltip —— 拷贝式手写（new-york v4 官方源码，一处差别）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. cn 走相对路径（理由同 ui/button.tsx 头注）；
 * 2. Why Tooltip 自带 Provider：Radix 的 Tooltip.Root 必须有 Provider 祖先，
 *    而本仓 GroupToolbar 会在 CanvasView 的组件单测里**脱离 App 独立渲染**
 *    ——若 Provider 只挂在 App 层，那些用例当场崩。故包装层里自备一个
 *    Provider（Radix 的 Provider 可嵌套、开销可忽略），导出仍保留
 *    TooltipProvider 供全局统一调 delay 之类的将来用法。
 *    delayDuration 按官方默认 0（口径：默认即用，不自定延迟）。
 *
 * 配色不写死：Content 的 `bg-foreground text-background` 经 @theme inline
 * 直连 token（墨黑块 + 纸白字），与官方完全同形。
 */

import type { ComponentProps } from "react";
import { cn } from "../../lib/utils";
import { Tooltip as TooltipPrimitive } from "radix-ui";

function TooltipProvider({
  delayDuration = 0,
  ...props
}: ComponentProps<typeof TooltipPrimitive.Provider>) {
  return (
    <TooltipPrimitive.Provider
      data-slot="tooltip-provider"
      delayDuration={delayDuration}
      {...props}
    />
  );
}

function Tooltip({
  ...props
}: ComponentProps<typeof TooltipPrimitive.Root>) {
  // Why 自备 Provider：见头注第 2 条（独立渲染的用例没有 App 层 Provider）。
  return (
    <TooltipProvider delayDuration={0}>
      <TooltipPrimitive.Root data-slot="tooltip" {...props} />
    </TooltipProvider>
  );
}

function TooltipTrigger({
  ...props
}: ComponentProps<typeof TooltipPrimitive.Trigger>) {
  return <TooltipPrimitive.Trigger data-slot="tooltip-trigger" {...props} />;
}

function TooltipContent({
  className,
  sideOffset = 0,
  children,
  ...props
}: ComponentProps<typeof TooltipPrimitive.Content>) {
  return (
    <TooltipPrimitive.Portal>
      <TooltipPrimitive.Content
        data-slot="tooltip-content"
        sideOffset={sideOffset}
        className={cn(
          "z-50 w-fit origin-(--radix-tooltip-content-transform-origin) animate-in rounded-md bg-foreground px-3 py-1.5 text-xs text-balance text-background fade-in-0 zoom-in-95 data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95",
          className,
        )}
        {...props}
      >
        {children}
        <TooltipPrimitive.Arrow className="z-50 size-2.5 translate-y-[calc(-50%_-_2px)] rotate-45 rounded-[2px] bg-foreground fill-foreground" />
      </TooltipPrimitive.Content>
    </TooltipPrimitive.Portal>
  );
}

export { Tooltip, TooltipTrigger, TooltipContent, TooltipProvider };
