/** shadcn/ui DropdownMenu —— 拷贝式手写（new-york v4 官方源码裁剪版）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. 官方整族 15 个导出，本仓只消费 Root / Trigger / Content / Item 四件
 *    （canvas/AddNodeMenu 用），其余按需再加；★ P-164 加第五件
 *    `DropdownMenuCheckboxItem`（资产面板的标签筛选是**多选**，需要
 *    `role="menuitemcheckbox"` + `aria-checked`；此前拿 Item 手挂 aria-checked
 *    在 menuitem 上不合法）；
 * 2. cn 走相对路径（理由同 ui/button.tsx 头注）；
 * 3. 条目焦点/高亮官方 `focus:bg-accent`（弱 hover 底的橙）→ `focus:bg-muted`
 *    `focus:text-foreground`——accent=橙信号灯禁大底（MASTER 第五节）；
 * 4. 圆角官方 `rounded-md`（本表 4px 控件档）→ `rounded-lg`（12px 浮层档）；
 *    阴影官方 `shadow-md` → `shadow-pop`（--shadow-pop）；
 * 5. 字号 `text-sm` → `text-[13px]`（字表，与 Button 基类同档）；
 * 6. 裁掉 Checkbox/Radio/Sub/Group/Label/Separator/Shortcut 与 destructive
 *    变体、dark: 分支（浅色唯一主题；无破坏性菜单项）。
 *
 * Content 的 sideOffset 沿官方默认 4px——浮层与锚点留一呼吸缝，视口夹取
 * （menuPosition.ts 的估算）仍在调用方，±4px 不改变夹取语义。
 *
 * 消费方式：Item 一律 asChild 落在 ui/button 上（理由与 Slot 合并顺序见
 * ui/context-menu.tsx 头注末段）。
 */

import type { ComponentProps } from "react";
import { CheckIcon } from "lucide-react";
import { cn } from "../../lib/utils";
import { DropdownMenu as DropdownMenuPrimitive } from "radix-ui";

function DropdownMenu({
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Root>) {
  return <DropdownMenuPrimitive.Root data-slot="dropdown-menu" {...props} />;
}

function DropdownMenuTrigger({
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Trigger>) {
  return (
    <DropdownMenuPrimitive.Trigger
      data-slot="dropdown-menu-trigger"
      {...props}
    />
  );
}

function DropdownMenuContent({
  className,
  sideOffset = 4,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Content>) {
  return (
    <DropdownMenuPrimitive.Portal>
      <DropdownMenuPrimitive.Content
        data-slot="dropdown-menu-content"
        sideOffset={sideOffset}
        className={cn(
          // Why border 后必须补 border-border：见 ui/context-menu.tsx 同注
          //（官方工程的 border-color 全局兜底，本仓不引 preflight 就没有）。
          "z-50 max-h-(--radix-dropdown-menu-content-available-height) min-w-[8rem] origin-(--radix-dropdown-menu-content-transform-origin) overflow-x-hidden overflow-y-auto rounded-lg border border-border bg-popover p-1 text-popover-foreground shadow-pop data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2 data-[side=top]:slide-in-from-bottom-2 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95",
          className,
        )}
        {...props}
      />
    </DropdownMenuPrimitive.Portal>
  );
}

function DropdownMenuItem({
  className,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.Item>) {
  return (
    <DropdownMenuPrimitive.Item
      data-slot="dropdown-menu-item"
      className={cn(
        "relative flex cursor-default items-center gap-2 rounded-xs px-2 py-1.5 text-[13px] outline-hidden select-none focus:bg-muted focus:text-foreground data-[disabled]:pointer-events-none data-[disabled]:opacity-50",
        className,
      )}
      {...props}
    />
  );
}

/** 官方 `DropdownMenuCheckboxItem`（new-york v4）。多选菜单项的唯一合法语义：
 *  `role="menuitemcheckbox"` + `aria-checked`，勾选指示器走 Radix 的 ItemIndicator。
 *  本仓只改两处观感（与上面四条同源）：焦点底走 `--muted`、圆角走浮层档。 */
function DropdownMenuCheckboxItem({
  className,
  children,
  checked,
  ...props
}: ComponentProps<typeof DropdownMenuPrimitive.CheckboxItem>) {
  return (
    <DropdownMenuPrimitive.CheckboxItem
      data-slot="dropdown-menu-checkbox-item"
      className={cn(
        "relative flex cursor-default items-center gap-2 rounded-xs py-1.5 pr-2 pl-8 text-[13px] outline-hidden select-none focus:bg-muted focus:text-foreground data-[disabled]:pointer-events-none data-[disabled]:opacity-50",
        className,
      )}
      checked={checked}
      {...props}
    >
      <span className="pointer-events-none absolute left-2 flex size-3.5 items-center justify-center">
        <DropdownMenuPrimitive.ItemIndicator>
          <CheckIcon className="size-4" aria-hidden="true" />
        </DropdownMenuPrimitive.ItemIndicator>
      </span>
      {children}
    </DropdownMenuPrimitive.CheckboxItem>
  );
}

export {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuCheckboxItem,
};
