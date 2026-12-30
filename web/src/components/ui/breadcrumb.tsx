/** shadcn/ui Breadcrumb —— 拷贝式手写（new-york v4 官方源码**未裁剪**）。
 *
 * 取件法：`npx shadcn@latest add @shadcn/breadcrumb`（shadcn MCP 搜到、
 * 官方 CLI 落件）。**唯一的消费者**＝项目详情页的面包屑条
 * （`projects/ProjectDetailPanel.tsx`）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. `cn` 走相对路径 `../../lib/utils`（官方写 `from "cn"`；理由同 ui/dialog.tsx 头注）。
 *    ★ 依赖面：本仓 `package.json` 与 `package-lock.json` 均不含 `cn` 依赖（代码里用 `cn(...)` 组合类名）；
 *    （本仓这条口子只有相对路径一种走法）。
 * 2. 其余整族七个导出**一字未动**（含本次用不到的 `BreadcrumbEllipsis`：
 *    裁掉＝将来要用时再回官方取一次，留着＝官方形状完整；照 ui/tabs.tsx 的同例留着）。
 *
 * ★ 用法上的两条（消费者那头写的，这里点一下）：`BreadcrumbLink` 用 `asChild`
 * 把链接行为长在**自己的元素**上（本仓给的是 `<button>`，不是 `<a>`——详情页那一跳是
 * 应用内路由，不是新开链接）；分隔号槽给 `ChevronRight`。
 */

import * as React from "react"
import { cn } from "../../lib/utils"
import { ChevronRight, MoreHorizontal } from "lucide-react"
import { Slot } from "radix-ui"

function Breadcrumb({ ...props }: React.ComponentProps<"nav">) {
  return <nav aria-label="breadcrumb" data-slot="breadcrumb" {...props} />
}

function BreadcrumbList({ className, ...props }: React.ComponentProps<"ol">) {
  return (
    <ol
      data-slot="breadcrumb-list"
      className={cn(
        "flex flex-wrap items-center gap-1.5 text-sm break-words text-muted-foreground sm:gap-2.5",
        className
      )}
      {...props}
    />
  )
}

function BreadcrumbItem({ className, ...props }: React.ComponentProps<"li">) {
  return (
    <li
      data-slot="breadcrumb-item"
      className={cn("inline-flex items-center gap-1.5", className)}
      {...props}
    />
  )
}

function BreadcrumbLink({
  asChild,
  className,
  ...props
}: React.ComponentProps<"a"> & {
  asChild?: boolean
}) {
  const Comp = asChild ? Slot.Root : "a"

  return (
    <Comp
      data-slot="breadcrumb-link"
      className={cn("transition-colors hover:text-foreground", className)}
      {...props}
    />
  )
}

function BreadcrumbPage({ className, ...props }: React.ComponentProps<"span">) {
  return (
    <span
      data-slot="breadcrumb-page"
      role="link"
      aria-disabled="true"
      aria-current="page"
      className={cn("font-normal text-foreground", className)}
      {...props}
    />
  )
}

function BreadcrumbSeparator({
  children,
  className,
  ...props
}: React.ComponentProps<"li">) {
  return (
    <li
      data-slot="breadcrumb-separator"
      role="presentation"
      aria-hidden="true"
      className={cn("[&>svg]:size-3.5", className)}
      {...props}
    >
      {children ?? <ChevronRight />}
    </li>
  )
}

function BreadcrumbEllipsis({
  className,
  ...props
}: React.ComponentProps<"span">) {
  return (
    <span
      data-slot="breadcrumb-ellipsis"
      role="presentation"
      aria-hidden="true"
      className={cn("flex size-9 items-center justify-center", className)}
      {...props}
    >
      <MoreHorizontal className="size-4" />
      <span className="sr-only">More</span>
    </span>
  )
}

export {
  Breadcrumb,
  BreadcrumbList,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbPage,
  BreadcrumbSeparator,
  BreadcrumbEllipsis,
}
