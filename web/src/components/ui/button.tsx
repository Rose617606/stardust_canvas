/** shadcn/ui Button —— 拷贝式手写（new-york 风格裁剪版）。
 *
 * 与官方源码的两处差别（记录）：
 * 1. 本仓未装 @radix-ui/react-slot，故不含 asChild/Slot 分支，其余形状照官方；
 * 2. icon 是 size 档不是 variant 档（官方即如此）；variants 保留 default / secondary /
 *    ghost / destructive 四档（secondary 为 apimart 按钮语法新增）。
 *
 * apimart 按钮语法（黑＝活跃态色）：
 *   主 CTA（default）＝墨黑实心白字（--primary 已翻 #020202），active 反转墨黑白字；
 *   次级钮（secondary）＝paper-white 底 + ash-hairline 细边 + 黑字，hover 轻灰 frost，
 *   active 反转墨黑白字；ghost 同走 active 反转（destructive 不参与）。
 *
 * 配色规矩（设计规范 MASTER 第一节、第五节）：一律走 theme.css 的 token 工具类，
 * 不写死任何 hex。主按钮＝浅色底深字（--primary 暗版暖白底黑字）；
 * **ghost 的 hover 底用 --secondary 而非官方默认的 --accent**——本契约里
 * accent=橙信号灯，只许小面积信号（选中/focus/进行中），禁作大面积 hover 底。
 */

import { cva, type VariantProps } from "class-variance-authority";
import type { ComponentProps } from "react";

// Why 相对路径而非 shadcn 惯用的 @/ 别名：写这条注释时 vitest.config.ts 还没配
// resolve.alias——现已补（vitest.config.ts:8），@/ 现在测试也能解析
//（AddNodeMenu.tsx 在用）。本文件保持相对路径只是历史形状，不是约束。
import { cn } from "../../lib/utils";

const buttonVariants = cva(
  // Why 手工 reset：theme.css 刻意不引 Tailwind preflight（见其头注，防打爆存量
  // 手写 CSS），裸 <button> 会带 UA 默认边框/底色/字体/光标，基类里逐项压掉。
  // Why ring 不带 offset 色：样张 :focus-visible 是橙 ring + 偏移、无偏移底色
  // （MASTER 第五节.3），ring-offset 默认白圈在黑顶栏上会穿帮，故不用 offset。
  "inline-flex cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap rounded-sm border-0 font-sans text-[13px] font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        // 主按钮：墨黑实心白字（「主CTA静止即黑」，
        // --primary 翻 #020202）；active 反转走墨黑块白字（黑＝活跃态色，与静止同色系加深语义位）。
        default:
          "bg-primary text-primary-foreground hover:bg-primary/90 active:bg-ink-block active:text-ink-block-foreground",
        // 次级钮（新增）：token 组合出处全可追、不新调色——底 bg-card #fafafa [锚
        // paper-white]、边 border-border #d8d4d2 [锚 ash-hairline]、字 text-foreground
        // #020202 [锚 ink]、hover 底 bg-muted #f2f0f0 [锚 frost]、active 反转墨黑白字。
        // （variant 串在基类之后，twMerge 裁决 border 压过基类 border-0。）
        secondary:
          "border border-border bg-card text-foreground hover:bg-muted active:bg-ink-block active:text-ink-block-foreground",
        ghost:
          "bg-transparent text-secondary-foreground hover:bg-secondary hover:text-foreground active:bg-ink-block active:text-ink-block-foreground",
        destructive:
          "bg-destructive text-destructive-foreground hover:bg-destructive/90 active:bg-destructive/80",
      },
      size: {
        default: "h-[30px] px-3",
        sm: "h-6 px-2 text-[12px]",
        icon: "size-[30px]",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

export interface ButtonProps
  extends ComponentProps<"button">,
    VariantProps<typeof buttonVariants> {}

function Button({ className, variant, size, ...props }: ButtonProps) {
  return (
    <button
      data-slot="button"
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  );
}

export { Button, buttonVariants };
