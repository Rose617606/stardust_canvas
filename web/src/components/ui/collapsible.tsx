/** shadcn/ui Collapsible —— 拷贝式手写（new-york v4 官方源码为底）。
 *
 * 来源：`npx shadcn@latest view @shadcn/collapsible`
 *（`registry/new-york-v4/ui/collapsible.tsx` 取回）。
 *
 * 与官方源码的差别（惯例照 ui/sheet.tsx / ui/button.tsx 头注）：
 * 1. 本仓装的是统一 `radix-ui` 包（其他 ui 件同一条 import 口径），不是
 *    `@radix-ui/react-collapsible`；
 * 2. 官方三件不做改动，不改样式——内容外观由调用方给（聊天过程行自己带 token 类）。
 *
 * 无障碍由 Radix 保证：`CollapsibleTrigger` 渲染原生 `button`，自带 `aria-expanded`
 * 与 `aria-controls`，Enter/Space 可切换。Why 不手搓：折叠状态、键盘、aria 的边界
 * 都在 Radix 里，手写一份只会少几项。
 */

import type { ComponentProps } from "react";
import { Collapsible as CollapsiblePrimitive } from "radix-ui";

function Collapsible({ ...props }: ComponentProps<typeof CollapsiblePrimitive.Root>) {
  return <CollapsiblePrimitive.Root data-slot="collapsible" {...props} />;
}

function CollapsibleTrigger({
  ...props
}: ComponentProps<typeof CollapsiblePrimitive.Trigger>) {
  return <CollapsiblePrimitive.Trigger data-slot="collapsible-trigger" {...props} />;
}

function CollapsibleContent({
  ...props
}: ComponentProps<typeof CollapsiblePrimitive.Content>) {
  return <CollapsiblePrimitive.Content data-slot="collapsible-content" {...props} />;
}

export { Collapsible, CollapsibleTrigger, CollapsibleContent };
