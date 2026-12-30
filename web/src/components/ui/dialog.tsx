/** shadcn/ui Dialog —— 拷贝式手写（new-york v4 官方源码裁剪版）。
 *
 * 与官方源码的差别（记录，惯例照 ui/button.tsx 头注）：
 * 1. 官方整族 10 个导出，本仓只消费 Root / Portal / Overlay / Content 四件
 *    （search/CanvasSearchDialog 用）；Header/Footer/Title/Description、Close
 *    钮（含 showCloseButton）整块裁掉——搜索面没有关闭钮、也不给对话框命名
 *    （理由见 CanvasSearchDialog 模块头：避免无障碍树同名节点）；
 * 2. cn 走相对路径（理由同 ui/button.tsx 头注）；
 * 3. 遮罩官方 `bg-black/50` → `bg-background/70`（换壳口径：遮罩取
 *    页面底色半透明，不是压黑）；
 * 4. Content 底官方 `bg-background` → `bg-popover text-popover-foreground`
 *    （浮层皮＝纸白，样张 .float-panel）；阴影 `shadow-lg` → `shadow-pop`
 *    （--shadow-pop，全站唯一投影级）；圆角 `rounded-lg` 在本 token 表
 *    恰落 12px 浮层档，与官方类名一致，不动；
 * 5. 裁掉官方 Content 基类里的 `sm:max-w-lg` 宽度档——宽度归调用方
 *    （搜索面 640px 自持），不替所有对话框预设 512px 上限；
 * 6. 新增 overlayProps 透传（官方 Overlay 是 Content 内部渲染、不收参数）：
 *    搜索面的遮罩要挂 `data-action-ui-id="global-search.backdrop"` 埋点锚，
 *    锚必须留在 DOM 上（契约红线），这是唯一不破坏官方结构的眼。
 */

import type { ComponentProps } from "react";
import { cn } from "../../lib/utils";
import { Dialog as DialogPrimitive } from "radix-ui";

function Dialog({
  ...props
}: ComponentProps<typeof DialogPrimitive.Root>) {
  return <DialogPrimitive.Root data-slot="dialog" {...props} />;
}

function DialogPortal({
  ...props
}: ComponentProps<typeof DialogPrimitive.Portal>) {
  return <DialogPrimitive.Portal data-slot="dialog-portal" {...props} />;
}

function DialogOverlay({
  className,
  ...props
}: ComponentProps<typeof DialogPrimitive.Overlay>) {
  return (
    <DialogPrimitive.Overlay
      data-slot="dialog-overlay"
      className={cn(
        "fixed inset-0 z-50 bg-background/70 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=open]:animate-in data-[state=open]:fade-in-0",
        className,
      )}
      {...props}
    />
  );
}

/** 关闭时焦点的归还目标；不传＝不接管（保持 Radix 原状）。
 *
 * Why 需要这一格：Radix 的模态 Content 在 `onCloseAutoFocus` 里**无条件**
 * `preventDefault()`，随后只把焦点还给 `<DialogTrigger>`（`triggerRef`）。本仓
 * 对话框全是受控开合、没有 trigger ⇒ `triggerRef.current` 为 null 时它仍
 * preventDefault，把 FocusScope 自带的"还给打开前元素"一并吞掉，焦点掉到 body
 *（实测：删除确认框／LUT 库关闭后 activeElement=body）。
 *
 * Why 目标不由本文件自己记：打开对话框的常是菜单项（随菜单卸载），且 Radix 的
 * Content 在受控宿主的每次渲染都会跑——"首渲染记 activeElement"抓到的未必是
 * 打开前那一刻。只有调用方知道该回到哪一件仍在场的锚上。
 */
export type DialogReturnFocus = () => HTMLElement | null;

function DialogContent({
  className,
  children,
  overlayProps,
  returnFocus,
  onCloseAutoFocus,
  ...props
}: ComponentProps<typeof DialogPrimitive.Content> & {
  /** 透传给内置遮罩（见头注第 6 条：埋点锚要走它留在 DOM 上）。
   *  Why 带 index signature：埋点是 `data-action-ui-id` 这类连字符自定义属性，
   *  React 的 HTMLAttributes 类型没有 data-* 的索引位，字面量传参会撞
   *  TS 的多余属性检查——遮罩上的属性本就是任意透传，索引签名是诚实形状。 */
  overlayProps?: ComponentProps<typeof DialogPrimitive.Overlay> & Record<string, unknown>;
  /** 关闭时的焦点归还目标；不传＝不接管（见 `DialogReturnFocus`）。 */
  returnFocus?: DialogReturnFocus;
}) {
  const handleCloseAutoFocus = (event: Event): void => {
    if (event.defaultPrevented || returnFocus === undefined) return;
    const target = returnFocus();
    // Why 目标不在了就不抢：行/菜单项可能已随关闭卸载，没有落点就保持 Radix 原状。
    if (target === null || !target.isConnected || target === document.body) return;
    // Why preventDefault：Radix 的 triggerRef 分支与 FocusScope 的回退都看这个标记
    //（composeEventHandlers 默认 checkForDefaultPrevented）；不拦会在我们归还后
    // 再被拉回 null trigger / body。
    event.preventDefault();
    target.focus();
  };

  return (
    <DialogPortal data-slot="dialog-portal">
      <DialogOverlay {...overlayProps} />
      <DialogPrimitive.Content
        data-slot="dialog-content"
        className={cn(
          // Why border 后必须补 border-border：见 ui/context-menu.tsx 同注
          //（官方工程的 border-color 全局兜底，本仓不引 preflight 就没有）。
          "fixed top-[50%] left-[50%] z-50 grid w-full max-w-[calc(100%-2rem)] translate-x-[-50%] translate-y-[-50%] gap-4 rounded-lg border border-border bg-popover text-popover-foreground p-6 shadow-pop duration-200 outline-none data-[state=closed]:animate-out data-[state=closed]:fade-out-0 data-[state=closed]:zoom-out-95 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95",
          className,
        )}
        {...props}
        onCloseAutoFocus={(event) => {
          // 调用方自己的 onCloseAutoFocus 优先（它若 preventDefault，我们不再抢）。
          onCloseAutoFocus?.(event);
          handleCloseAutoFocus(event);
        }}
      >
        {children}
      </DialogPrimitive.Content>
    </DialogPortal>
  );
}

export { Dialog, DialogPortal, DialogOverlay, DialogContent };
