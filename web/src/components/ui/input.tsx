/** shadcn/ui Input —— 官方 `input` 注册项（new-york v4 取）。
 *
 * 素坯出处：`npx shadcn@latest view input` 的 `registry/new-york-v4/ui/input.tsx`
 * 取回。
 *
 * 与官方源码的差别（记录，惯例照 `ui/textarea.tsx` 头注）：
 * 1. `cn` 走相对路径 `../../lib/utils`（官方写 `from "cn"`）；
 * 2. 去掉 `dark:*` 两档——本仓**只有浅色一套**（见 `theme.css` 头注），
 *    留暗色类会让后来者以为有第二套主题；
 * 3. `shadow-xs` 保留：输入框的轻投影用 Tailwind 自带档，不新调色（与 textarea 同口径）。
 *
 * 尺寸归调用方：官方 `h-9/text-base` 是它自己的档位；本仓面板行高按
 * `h-7/text-xs` 覆盖（同 `native-select.tsx` 头注第 2 条）。`cn` 的 tailwind-merge
 * 会让调用方类覆盖默认档，不需要手写第二套。
 */

import type { ComponentProps } from "react";

import { cn } from "../../lib/utils";

function Input({ className, type, ...props }: ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        "h-9 w-full min-w-0 rounded-md border border-input bg-transparent px-3 py-1 text-base shadow-xs transition-[color,box-shadow] outline-none selection:bg-primary selection:text-primary-foreground file:inline-flex file:h-7 file:border-0 file:bg-transparent file:text-sm file:font-medium file:text-foreground placeholder:text-muted-foreground disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50 md:text-sm",
        "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
        "aria-invalid:border-destructive aria-invalid:ring-destructive/20",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
