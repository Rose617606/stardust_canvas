/** shadcn/ui Sheet —— 拷贝式手写（new-york v4 官方源码为底，逐处差别登记）。
 *
 * 来源：`npx shadcn@latest view @shadcn/sheet`
 *（`registry/new-york-v4/ui/sheet.tsx`，2026-10-23 取回）。
 *
 * 与官方源码的差别（惯例照 ui/button.tsx / ui/dialog.tsx 头注）：
 * 1. `cn` 走相对路径（本仓既有形状）；
 * 2. 遮罩官方 `bg-black/50` → `bg-background/70`（与 ui/dialog.tsx 同一条换壳口径：
 *    遮罩取页面底色半透明，不压黑）；内容底官方 `bg-background shadow-lg` →
 *    `bg-popover text-popover-foreground shadow-pop`（浮层皮＝纸白；投影走全站唯一
 *    `--shadow-pop` 档）；边线补 `border-border`（本仓跳过 preflight，官方工程有全局
 *    border-color 兜底，这里没有）；
 * 3. **新增 `showOverlay`**（官方 Content 内部无条件画遮罩）：聊天侧栏是**非模态**
 *    抽屉——它要和画布同时可用，压一层遮罩会让画布看起来不可点（实际又可点，更糟）。
 *    非模态调用方传 `showOverlay={false}`；默认仍是官方行为。
 * 4. 关闭钮的 `sr-only` 文案改中文「关闭」，并补 `aria-label`（本仓界面全中文）；
 *    位置 16px（Ant Design Drawer 的关闭钮口径）。
 * 5. **补 `motion-reduce:animate-none!`**（`prefers-reduced-motion` 下不播进出场动画）。
 *    用重要修饰符是**故意的**：`animate-in` / `animate-out` 来自 tw-animate-css，
 *    与 `animate-none` 同特异性，靠样式表次序裁决不可靠——「尊重减弱动效」不能押在
 *    生成顺序上。
 *
 * 6. **补 `box-border`**：本仓刻意不引 Tailwind preflight（见 theme.css 头注）⇒ 没有全局
 *    `box-sizing: border-box`；官方 `w-3/4`／调用方 `w-full` 都会把 `border-l` 那 1px
 *    加在外面（375px 视口实测面板 376px）。抽屉是贴边覆盖层，尺寸必须含边。
 * 7. **新增 `portal`（默认 `true`）**：聊天侧栏挂在画布容器里（顶栏之下），传 `false`
 *    不挂 Portal，调用方用 `absolute` 定位。默认仍走官方 Portal。
 *
 * 三档圆角不漂：官方 `rounded-xs` 落在本仓 `--radius-sm` 4px 控件档，保持原类名。
 */

import type { ComponentProps } from "react";
import { XIcon } from "lucide-react";
import { Dialog as SheetPrimitive } from "radix-ui";

import { cn } from "../../lib/utils";

function Sheet({ ...props }: ComponentProps<typeof SheetPrimitive.Root>) {
  return <SheetPrimitive.Root data-slot="sheet" {...props} />;
}

function SheetTrigger({
  ...props
}: ComponentProps<typeof SheetPrimitive.Trigger>) {
  return <SheetPrimitive.Trigger data-slot="sheet-trigger" {...props} />;
}

function SheetClose({
  ...props
}: ComponentProps<typeof SheetPrimitive.Close>) {
  return <SheetPrimitive.Close data-slot="sheet-close" {...props} />;
}

function SheetPortal({
  ...props
}: ComponentProps<typeof SheetPrimitive.Portal>) {
  return <SheetPrimitive.Portal data-slot="sheet-portal" {...props} />;
}

function SheetOverlay({
  className,
  ...props
}: ComponentProps<typeof SheetPrimitive.Overlay>) {
  return (
    <SheetPrimitive.Overlay
      data-slot="sheet-overlay"
      className={cn(
        "fixed inset-0 z-[60] bg-background/70 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0",
        className,
      )}
      {...props}
    />
  );
}

function SheetContent({
  className,
  children,
  side = "right",
  showCloseButton = true,
  showOverlay = true,
  portal = true,
  ...props
}: ComponentProps<typeof SheetPrimitive.Content> & {
  side?: "top" | "right" | "bottom" | "left";
  showCloseButton?: boolean;
  /** 非模态抽屉传 false：不画遮罩（见头注第 3 条）。 */
  showOverlay?: boolean;
  /** **嵌在局部容器里的抽屉**传 false：不挂 Portal，直接渲染在当前树。
   *  调用方据此把自己定位在"画布区"里（`absolute inset-y-0`），而不是覆盖整屏——
   *  Why 需要这一档：贴 `fixed` 的抽屉会盖住应用顶栏（搜索/账号），而顶栏是全局 chrome。 */
  portal?: boolean;
}) {
  const content = (
    <SheetPrimitive.Content
      data-slot="sheet-content"
      className={cn(
        "fixed z-[60] box-border flex flex-col gap-4 bg-popover text-popover-foreground shadow-pop transition ease-in-out motion-reduce:transition-none data-[state=closed]:animate-out data-[state=closed]:duration-300 data-[state=open]:animate-in data-[state=open]:duration-500 motion-reduce:animate-none!",
        side === "right" &&
          "inset-y-0 right-0 h-full w-3/4 border-l border-border data-[state=closed]:slide-out-to-right data-[state=open]:slide-in-from-right sm:max-w-sm",
        side === "left" &&
          "inset-y-0 left-0 h-full w-3/4 border-r border-border data-[state=closed]:slide-out-to-left data-[state=open]:slide-in-from-left sm:max-w-sm",
        side === "top" &&
          "inset-x-0 top-0 h-auto border-b border-border data-[state=closed]:slide-out-to-top data-[state=open]:slide-in-from-top",
        side === "bottom" &&
          "inset-x-0 bottom-0 h-auto border-t border-border data-[state=closed]:slide-out-to-bottom data-[state=open]:slide-in-from-bottom",
        className,
      )}
      {...props}
    >
      {children}
      {showCloseButton && (
        <SheetPrimitive.Close
          aria-label="关闭"
          className="absolute top-4 right-4 inline-flex size-8 cursor-pointer items-center justify-center rounded-sm border-0 bg-transparent text-muted-foreground opacity-80 transition-opacity hover:bg-secondary hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none"
        >
          <XIcon className="size-4" />
          <span className="sr-only">关闭</span>
        </SheetPrimitive.Close>
      )}
    </SheetPrimitive.Content>
  );

  return portal ? (
    <SheetPortal>
      {showOverlay && <SheetOverlay />}
      {content}
    </SheetPortal>
  ) : (
    <>
      {showOverlay && <SheetOverlay />}
      {content}
    </>
  );
}

function SheetHeader({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="sheet-header"
      className={cn("flex flex-col gap-1.5 p-4", className)}
      {...props}
    />
  );
}

function SheetFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="sheet-footer"
      className={cn("mt-auto flex flex-col gap-2 p-4", className)}
      {...props}
    />
  );
}

function SheetTitle({
  className,
  ...props
}: ComponentProps<typeof SheetPrimitive.Title>) {
  return (
    <SheetPrimitive.Title
      data-slot="sheet-title"
      className={cn("font-semibold text-foreground", className)}
      {...props}
    />
  );
}

function SheetDescription({
  className,
  ...props
}: ComponentProps<typeof SheetPrimitive.Description>) {
  return (
    <SheetPrimitive.Description
      data-slot="sheet-description"
      className={cn("text-sm text-muted-foreground", className)}
      {...props}
    />
  );
}

export {
  Sheet,
  SheetTrigger,
  SheetClose,
  SheetContent,
  SheetHeader,
  SheetFooter,
  SheetTitle,
  SheetDescription,
};
