/** shadcn/ui NativeSelect —— 拷贝式手写（new-york v4 官方源码）。
 *
 * 素坯出处＝`RegistryItem name: "native-select"`（`files[0].content` 取自
 * `npx shadcn@latest view native-select`）。
 *
 * 与官方源码的差别（记录，惯例照 `ui/button.tsx`／`ui/slider.tsx` 头注）：
 * 1. `cn` 走相对路径 `../../lib/utils`（官方写 `from "cn"`，理由同 `ui/dialog.tsx` 头注）；
 * 2. **尺寸走本仓 token 档**：官方 `h-9/text-sm/shadow-xs/rounded-md` 是它自己的档位，
 *    本仓面板行高是 `h-7/text-xs`（与既有 `input`／`textarea` 的写法一致）——调用方
 *    用 `className` 覆盖即可，本文件不改官方形状；
 * 3. `ChevronDownIcon` 官方从 `lucide-react` 直取（本仓同款依赖，未改）。
 *
 * Why 用它（而不是 Radix `Select`）：本仓这三处下拉（文档选择／作用域过滤／类型过滤）
 * 是**表单控件**，不是带键盘导航的菜单组件；原生 select 的交互模型更省、也更贴
 * `MemoryEditDialog` 的语义（编辑态锁定＝`disabled`）。Radix 版 `select` 仍在
 * 注册表里，将来要做带搜索/分组的选单再取。
 */

import * as React from "react";
import { ChevronDownIcon } from "lucide-react";
import { cn } from "../../lib/utils";

function NativeSelect({
  className,
  size = "default",
  ...props
}: Omit<React.ComponentProps<"select">, "size"> & { size?: "sm" | "default" }) {
  return (
    <div
      className="group/native-select relative w-fit has-[select:disabled]:opacity-50"
      data-slot="native-select-wrapper"
    >
      <select
        data-slot="native-select"
        data-size={size}
        className={cn(
          "h-9 w-full min-w-0 appearance-none rounded-md border border-input bg-transparent px-3 py-2 pr-9 text-sm shadow-xs transition-[color,box-shadow] outline-none selection:bg-primary selection:text-primary-foreground placeholder:text-muted-foreground disabled:pointer-events-none disabled:cursor-not-allowed data-[size=sm]:h-8 data-[size=sm]:py-1 dark:bg-input/30 dark:hover:bg-input/50",
          "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
          "aria-invalid:border-destructive aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40",
          className,
        )}
        {...props}
      />
      <ChevronDownIcon
        className="pointer-events-none absolute top-1/2 right-3.5 size-4 -translate-y-1/2 text-muted-foreground opacity-50 select-none"
        aria-hidden="true"
        data-slot="native-select-icon"
      />
    </div>
  );
}

function NativeSelectOption({ className, ...props }: React.ComponentProps<"option">) {
  return (
    <option
      data-slot="native-select-option"
      className={cn("bg-[Canvas] text-[CanvasText]", className)}
      {...props}
    />
  );
}

function NativeSelectOptGroup({ className, ...props }: React.ComponentProps<"optgroup">) {
  return (
    <optgroup
      data-slot="native-select-optgroup"
      className={cn("bg-[Canvas] text-[CanvasText]", className)}
      {...props}
    />
  );
}

export { NativeSelect, NativeSelectOptGroup, NativeSelectOption };
