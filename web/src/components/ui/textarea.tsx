/** shadcn/ui Textarea —— 拷贝式手写（new-york v4 官方源码为底）。
 *
 * 来源：`npx shadcn@latest view @shadcn/textarea`
 *（`registry/new-york-v4/ui/textarea.tsx` 取回）。
 *
 * 与官方源码的差别（惯例照 ui/button.tsx 头注）：
 * 1. `cn` 走相对路径；
 * 2. 去掉 `dark:*` 三档——本仓**只有浅色一套**（见 theme.css 头注），
 *    留着暗色类会让后来者以为有第二套主题；
 * 3. `shadow-xs` 保留：本仓 `--shadow-pop` 只给浮层，输入框的轻投影用 Tailwind 自带档，
 *    不新调色。
 *
 * `field-sizing-content` 是 Tailwind v4 / Chromium 123+ 的内容自适应高度——聊天输入框
 * 靠它随多行内容长高（不用 JS 量 scrollHeight）；不支持时退回 `<textarea rows>` 的
 * UA 行为，仍可多行、可滚动。
 */

import type { ComponentProps } from "react";

import { cn } from "../../lib/utils";

function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        "flex field-sizing-content min-h-16 w-full rounded-sm border border-input bg-transparent px-3 py-2 text-[13px] shadow-xs transition-[color,box-shadow] outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive aria-invalid:ring-destructive/20",
        className,
      )}
      {...props}
    />
  );
}

export { Textarea };
