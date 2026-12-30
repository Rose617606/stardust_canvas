/** shadcn/ui Progress —— 拷贝式手写（new-york v4 官方源码）。
 *
 * 素坯出处＝`RegistryItem name: "progress"`（`files[0].content` 取）。
 * 与官方源码的差别（记录）：
 * 1. `cn` 走相对路径 `../../lib/utils`；
 * 2. 去掉 `"use client"`（Vite 单页应用没有 RSC 边界）。
 *
 * ★ 本页只用它画**已知量占比**（生成中/合计），不画没有分母的完成度。
 */

import * as React from "react"
import { Progress as ProgressPrimitive } from "radix-ui"

import { cn } from "../../lib/utils"

function Progress({
  className,
  value,
  ...props
}: React.ComponentProps<typeof ProgressPrimitive.Root>) {
  return (
    <ProgressPrimitive.Root
      data-slot="progress"
      // ★ 与官方源码的差别（记录）：官方把 `value` 只用于 indicator 的位移，
      // 没有传给 Root ⇒ Radix 的 `data-state` 恒为 indeterminate、也没有
      // `aria-valuenow`（读屏读不到进度）。这里把 `value` 交回 Root，补上无障碍语义。
      value={value}
      className={cn(
        "relative h-2 w-full overflow-hidden rounded-full bg-primary/20",
        className
      )}
      {...props}
    >
      <ProgressPrimitive.Indicator
        data-slot="progress-indicator"
        className="h-full w-full flex-1 bg-primary transition-all motion-reduce:transition-none"
        style={{ transform: `translateX(-${100 - (value || 0)}%)` }}
      />
    </ProgressPrimitive.Root>
  )
}

export { Progress }
