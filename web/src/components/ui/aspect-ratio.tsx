/** shadcn/ui AspectRatio —— 拷贝式手写（new-york-v4 官方源码）。
 *
 * 来源：`https://ui.shadcn.com/r/styles/new-york-v4/aspect-ratio.json`
 * （registry 官方源码；`files[0].content` 照实为下面这段）。
 *
 * 与官方源码的差别（只有一条，记录照 `ui/tooltip.tsx` 头注惯例）：
 * 1. 类型写法：官方用 `React.ComponentProps<...>`（全局命名空间），本仓 tsconfig 是
 *    `verbatimModuleSyntax`，所以改成 `import type { ComponentProps } from "react"`。
 *    行为/结构零差异。
 *
 * 组件本体是 Radix 的薄包装：只给一个比例外壳，不承担懒加载/失败兜底——
 * 那两件事归 `components/preview-slot.tsx`。
 */

import type { ComponentProps } from "react";
import { AspectRatio as AspectRatioPrimitive } from "radix-ui";

function AspectRatio({
  ...props
}: ComponentProps<typeof AspectRatioPrimitive.Root>) {
  return <AspectRatioPrimitive.Root data-slot="aspect-ratio" {...props} />;
}

export { AspectRatio };
