/** shadcn/ui Slider —— 拷贝式手写（new-york v4 官方源码裁剪版）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. `cn` 走相对路径 `../../lib/utils`（官方写 `from "cn"`，理由同 ui/dialog.tsx 头注）；
 * 2. 官方整族 1 个导出，本仓只消费 `Slider` 一件（`canvas/CardDurationControl` 用）；
 * 3. **底与指示条改走 token**：官方 `bg-muted` / `bg-primary` / `bg-white` 在本
 *    token 表里对应的语义不对（`--primary` 在本仓是墨黑实心按钮底、`bg-white` 是写死
 *    颜色）——本仓口径是"配色零 hex 全走 token"（规矩 #67③），所以轨道取
 *    `bg-foreground/10`、指示段取 `bg-foreground/60`、拇指取 `bg-background`
 *    ＋`border-foreground/15`（与 `GroupCoachMark` 那类浮层件的取法同源）。
 *    形状（圆角 / 尺寸 / 焦点环 / 竖向档）照官方一字不动。
 * 4. **新增 `thumbProps` 透传**（官方 Thumb 是 Root 内部渲染、不收参数）：理由与
 *    ui/dialog.tsx 头注第 6 条**同一格**——这颗拇指上要挂埋点锚
 *    `data-action-ui-id="canvas.params.duration-slider"` 与 `aria-label`，
 *    要求这些锚留在 DOM 上（规矩 #67①）。这是唯一不破坏官方结构的眼。
 */

import type { ComponentProps } from "react";
import { cn } from "../../lib/utils";
import { Slider as SliderPrimitive } from "radix-ui";

function Slider({
  className,
  defaultValue,
  value,
  min = 0,
  max = 100,
  thumbProps,
  ...props
}: ComponentProps<typeof SliderPrimitive.Root> & {
  /** 透传给每一颗拇指（见头注第 4 条）。
   *  `data-*` 要显式放行：Radix 的 Thumb props 是从 `span` 的 React 类型来的，
   *  那里面**没有**索引签名（JSX 对**内置元素**才自动放行连字符属性）——不写这一条，
   *  `data-action-ui-id` 会当场 TS2353（本文件第一版就是这么红的）。 */
  thumbProps?: ComponentProps<typeof SliderPrimitive.Thumb> &
    Record<`data-${string}`, string | undefined>;
}) {
  const _values = Array.isArray(value)
    ? value
    : Array.isArray(defaultValue)
      ? defaultValue
      : [min, max];

  return (
    <SliderPrimitive.Root
      data-slot="slider"
      defaultValue={defaultValue}
      value={value}
      min={min}
      max={max}
      className={cn(
        "relative flex w-full touch-none items-center select-none data-[disabled]:opacity-50 data-[orientation=vertical]:h-full data-[orientation=vertical]:min-h-44 data-[orientation=vertical]:w-auto data-[orientation=vertical]:flex-col",
        className,
      )}
      {...props}
    >
      <SliderPrimitive.Track
        data-slot="slider-track"
        className={cn(
          "relative grow overflow-hidden rounded-full bg-foreground/10 data-[orientation=horizontal]:h-1.5 data-[orientation=horizontal]:w-full data-[orientation=vertical]:h-full data-[orientation=vertical]:w-1.5",
        )}
      >
        <SliderPrimitive.Range
          data-slot="slider-range"
          className={cn(
            "absolute bg-foreground/60 data-[orientation=horizontal]:h-full data-[orientation=vertical]:w-full",
          )}
        />
      </SliderPrimitive.Track>
      {Array.from({ length: _values.length }, (_, index) => (
        <SliderPrimitive.Thumb
          data-slot="slider-thumb"
          key={index}
          {...thumbProps}
          className={cn(
            "block size-3.5 shrink-0 rounded-full border border-foreground/15 bg-background shadow-sm outline-none transition-[box-shadow] hover:ring-2 hover:ring-ring focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50",
            thumbProps?.className,
          )}
        />
      ))}
    </SliderPrimitive.Root>
  );
}

export { Slider };
