/** 页内弹出面板的共用外壳：几何串、开合类名、隐藏属性、Escape 关闭与焦点释放。
 *
 * 顶栏「支持」下挂着两个同款弹出位（使用说明、更新日志）。外壳只留一份，
 * 两块面板共用同一串类名、同一条开合与焦点逻辑——分成两份迟早各走各的。
 *
 * 面板是非模态的：关着时只把位移移出视口并停掉指针事件，不拦底层。
 * 同时挂 `aria-hidden`（读屏语义）与 `inert`（键盘/点击面）：前者告诉读屏
 * 「这块不在场」，后者把整棵子树移出 Tab 序与点击面；两者各管一面，不能互相顶替。
 */

import { useEffect, useState, type RefObject } from "react";

/** 外壳几何：定位、排布、表面、动效压成一条串。
 * 冻结测试按整串断言，token 顺序与空格都是契约，改一个字都会红。 */
const PANEL_GEOMETRY_CLASS =
  "fixed bottom-16 left-1/2 z-30 flex h-[min(320px,calc(100vh-96px))] w-[min(680px,calc(100vw-24px))] -translate-x-1/2 overflow-hidden rounded-lg border border-border bg-popover text-popover-foreground shadow-lg transition-transform duration-200 ease-out";

/** 开态可见性尾串：归位。 */
const PANEL_OPEN_VISIBILITY_CLASS = "translate-y-0";

/** 关态可见性尾串：下移出视口，并停掉指针事件。 */
const PANEL_CLOSED_VISIBILITY_CLASS =
  "pointer-events-none translate-y-[calc(100%+80px)]";

/** 外壳的完整类名：几何串 ＋ 一个空格 ＋ 开合档。 */
export function floatingPanelClass(open: boolean): string {
  const visibilityClass = open
    ? PANEL_OPEN_VISIBILITY_CLASS
    : PANEL_CLOSED_VISIBILITY_CLASS;
  return `${PANEL_GEOMETRY_CLASS} ${visibilityClass}`;
}

/** 关着时藏起面板的那一对属性：`aria-hidden`（读屏）与 `inert`（键盘/点击面）同进同出。
 * 两块弹出位都从这里取；只写在某一处的话，另一块仍会留在 Tab 序里。 */
export function floatingPanelHiddenProps(open: boolean): {
  "aria-hidden": boolean;
  inert: boolean;
} {
  const hidden = !open;
  return { "aria-hidden": hidden, inert: hidden };
}

/** Escape 键名：文档级 keydown 只认它。 */
const ESCAPE_KEY = "Escape";

/**
 * 外壳的两条行为：
 * 1. portal 挂载闸——首帧返回 false，提交后的下一次渲染才是 true；
 * 2. Escape 关闭——只在开着时给 window 挂 `keydown`；关着时不截任何键，
 *    卸载或关掉后监听随 effect 清理移除。
 */
export function useFloatingPanelShell(
  open: boolean,
  onOpenChange: (open: boolean) => void,
): boolean {
  const [portalMounted, setPortalMounted] = useState(false);

  useEffect(() => {
    setPortalMounted(true);
  }, []);

  useEffect(() => {
    if (open === false) return undefined;
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === ESCAPE_KEY) onOpenChange(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [open, onOpenChange]);

  return portalMounted;
}

/** 活动焦点是否落在面板内（只有 HTMLElement 才谈得上 blur）。 */
function isActiveElementInsidePanel(
  active: Element | null,
  panel: HTMLElement | null,
): active is HTMLElement {
  if (panel === null) return false;
  return active instanceof HTMLElement && panel.contains(active);
}

/**
 * 面板关合时把焦点从面板里挪开。
 *
 * 病根：`aria-hidden` 只摘无障碍名，不摘 Tab 序。焦点若还留在面板内的钮上，
 * Chromium 会拒绝应用 `aria-hidden`，控制台报 "Blocked aria-hidden on an
 * element because its descendant retained focus"——面板「关」不干净。
 *
 * 处置：`open` 不为真时（含首次挂载即关态），活动焦点若仍在本面板内就 blur
 * 掉。面板是非模态的，触发钮在已关的菜单里，没有「该回哪颗钮」的天然答案，
 * blur 回文档是此刻最不坏的去处。
 */
export function usePanelFocusRelease(
  open: boolean,
  panelRef: RefObject<HTMLElement | null>,
): void {
  useEffect(() => {
    if (open === true) return;
    const active = document.activeElement;
    if (isActiveElementInsidePanel(active, panelRef.current)) active.blur();
  }, [open, panelRef]);
}
