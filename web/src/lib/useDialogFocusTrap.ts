/** 对话框焦点陷阱（P-121 家族：移物对话框／新建项目／全屏编辑壳共用一份判据）。
 *
 * 行为与 `components/ui/dialog.tsx`（Radix Dialog）的默认可访问性对齐：
 * - 打开即聚焦（调用方指定目标，否则对话框内第一个可聚焦元素）；
 * - Tab/Shift+Tab 在对话框内环回，不跑出对话框；
 * - 关闭/卸载时把焦点还给打开前的元素。
 *
 * Escape 只在调用方传 `onEscape` 时由本模块消费。全屏壳不传——它的 Escape 归
 * document 上的 `useEscapeClose`（P-44 的 flush-and-close 链路不能在这里被截断）。
 *
 * Why 独立成 hook 而不在三处各写一份：焦点判据必须同源（同一份可聚焦选择器、
 * 同一条"只在首/尾环回"规则），否则三个对话框的键盘行为会各错各的。
 */
import { useEffect, useRef, type KeyboardEvent, type RefObject } from "react";

/** 可聚焦候选：与 Radix 的默认集合同义；`[contenteditable]` 是代码编辑面那一格。
 *  `:not([disabled])` 让提交中禁用的控件自动退出 Tab 环。 */
export const FOCUSABLE_ELEMENTS_SELECTOR = [
  "textarea:not([disabled])",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "a[href]",
  "[contenteditable='true']",
  "[tabindex]:not([tabindex='-1'])",
].join(", ");

/** 对话框层节点：`ui/dialog` 的 Content（data-slot）与全屏壳（role=dialog）。
 *  Why 要单独认这一族：嵌套对话框经 React portal 渲染在宿主 DOM 之外，键盘事件却
 *  仍顺着 React 树冒到宿主——宿主不能把它们当成"焦点跑出本层"。 */
export const DIALOG_LAYER_SELECTOR = '[data-slot="dialog-content"], [role="dialog"]';

/** 给定容器内的可聚焦元素，文档序（首/尾即 Tab 环的两个端点）。 */
export function findFocusableElements(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_ELEMENTS_SELECTOR));
}

/** 这个元素**或它的最近可聚焦祖先**是否可聚焦。
 *
 * Why 用 `closest`：真实点中的常是按钮里的 `<span>`/图标，只判 `matches` 会把
 * “点到了按钮”误判成“点了空白”。P-125 的边界判据就用这一条。
 */
export function isFocusableElement(element: Element | null): boolean {
  return element !== null && element.closest(FOCUSABLE_ELEMENTS_SELECTOR) !== null;
}

export interface DialogFocusTrapOptions {
  /** Escape 关闭回调；不传＝Escape 放行给别处（如 document 上的 `useEscapeClose`）。 */
  onEscape?: () => void;
  /** 打开后优先聚焦的目标；不传＝对话框内第一个可聚焦元素。 */
  initialFocus?: () => HTMLElement | null;
  /** 关闭/卸载时把焦点还给打开前的元素（默认 true）。 */
  restoreFocus?: boolean;
  /** 对话框是否打开；默认 true（组件本身即对话框）。
   *  条件渲染的宿主（如 `ProjectsPanel` 的 `createOpen`）必须传这个开关——
   *  否则"打开时捕捉焦点／关闭时归还"会绑在**宿主**的生灭上，而不是对话框的生灭。 */
  active?: boolean;
}

export interface DialogFocusTrap {
  dialogRef: RefObject<HTMLDivElement | null>;
  handleKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void;
}

export function useDialogFocusTrap(options: DialogFocusTrapOptions = {}): DialogFocusTrap {
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const previouslyFocusedRef = useRef<HTMLElement | null>(null);
  // Why 回调走 ref 而不进依赖表：调用方大多内联箭头函数；进依赖表会让"挂载时
  // 聚焦一次"的 effect 每次渲染重跑，反复从用户手里抢焦点。
  const optionsRef = useRef(options);
  optionsRef.current = options;
  const active = options.active ?? true;

  useEffect(() => {
    if (!active) return;
    const dialog = dialogRef.current;
    const previouslyActive = document.activeElement;
    previouslyFocusedRef.current =
      previouslyActive instanceof HTMLElement ? previouslyActive : null;

    const explicitTarget = optionsRef.current.initialFocus?.() ?? null;
    const fallbackTarget =
      dialog === null ? null : (findFocusableElements(dialog)[0] ?? dialog);
    (explicitTarget ?? fallbackTarget)?.focus();

    return () => {
      if (optionsRef.current.restoreFocus === false) return;
      const previous = previouslyFocusedRef.current;
      const current = document.activeElement;
      // Why 只在「焦点掉了／还在对话框里」时归还：用户若已主动把焦点移到别处，
      // 抢回来反而打断他（这几个对话框在卡片内是非模态的）。
      const shouldRestore =
        current === null ||
        current === document.body ||
        dialog?.contains(current) === true;
      if (previous !== null && previous.isConnected && shouldRestore) {
        previous.focus();
      }
    };
  }, [active]);

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    const dialog = dialogRef.current;
    // Why 先让最内层对话框自己处理：Tab 属于它的焦点环，Escape 只许关它。宿主若把
    // 来自 portal 的按键当成"焦点跑到外面"，会 preventDefault 后把焦点拉回本层，
    // 内层 FocusScope 再拽回去——表现就是 Tab 卡死在第一件上（实测）。
    const eventTarget = event.target;
    if (dialog !== null && eventTarget instanceof Element) {
      const owningLayer = eventTarget.closest(DIALOG_LAYER_SELECTOR);
      if (owningLayer !== null && owningLayer !== dialog && !dialog.contains(owningLayer)) {
        return;
      }
    }
    if (event.key === "Escape") {
      const onEscape = optionsRef.current.onEscape;
      if (onEscape === undefined) return; // 放行：不归本陷阱关的，别拦
      // Escape 由对话框消费：别让它继续冒泡去触发画布/宿主的全局快捷键。
      event.preventDefault();
      event.stopPropagation();
      onEscape();
      return;
    }
    if (event.key !== "Tab") return;
    // Why 已 defaultPrevented 就不接：CodeMirror 的 `indentWithTab` 在编辑面里
    // 已经把 Tab 用作缩进——焦点陷阱不能再把它改成"换焦点"。
    if (event.defaultPrevented) return;
    if (dialog === null) return;
    const focusable = findFocusableElements(dialog);
    if (focusable.length === 0) {
      event.preventDefault();
      dialog.focus();
      return;
    }
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const active = document.activeElement;
    if (!dialog.contains(active)) {
      // 焦点不在对话框里（例如脚本派发事件）——把它拉回环内，别让 Tab 从外面走。
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
      return;
    }
    if (event.shiftKey) {
      if (active === first) {
        event.preventDefault();
        last.focus();
      }
      return;
    }
    if (active === last) {
      event.preventDefault();
      first.focus();
    }
  };

  return { dialogRef, handleKeyDown };
}
